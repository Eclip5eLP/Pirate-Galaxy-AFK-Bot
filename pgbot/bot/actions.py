"""Keys, skills and hotkeys, clicks and UI steps (widgets read from memory, game/ui.py).

A mixin of Bot (core.py): its methods use the bot's state and each other's methods."""
import math
import time

import cv2

from ..game import assets
from ..input import window
from ..input.capture import capture
from .constants import *  # noqa: F401,F403
from .util import _load_state, _save_state, StopBot


class ActionsMixin:
    # Actions ------------------------------------------------------------------------------------------------

    def _key(self, key):
        self._debug(f"key {key}")
        self.input.key(key)

    def _running(self, item):
        """True while a skill is really running. Some items report isActive while idle and ready, like the
        blaster: the Mizar rocket on the level-35 hybrid did (2026-11-19, Technatoria). The fight wanted the rocket,
        the press refused it as running, and the blaster was held for it: no shot for minutes. A flag that stays on
        longer than the skill's effect could last (STUCK_ACTIVE_S at least) is taken as stuck and ignored."""
        key = getattr(item, "desc", None) or getattr(item, "hotkey", None)
        since = self.__dict__.setdefault("active_since", {})
        if not item.is_active:
            since.pop(key, None)
            return False
        started = since.setdefault(key, time.monotonic())
        limit = max(STUCK_ACTIVE_S, (getattr(item, "active_time", 0.0) or 0.0) + 3.0)
        if time.monotonic() - started < limit:
            return True
        if key not in self.__dict__.setdefault("stuck_noted", set()):
            self.stuck_noted.add(key)
            self._debug(f"{key}: shows as active for over {limit:.0f} s; taking the flag as stuck")
        return False

    def _skill(self, item):
        """Press a skill key. After a press the skill is in its warm-up and does not show as cooling down yet;
        pressing again then cancels it (2026-11-11: the Atomic Repair Droid, 0.5 s warm-up, was pressed six times in
        3 s and never repaired; the ship died with repair ready). So the same key waits for the warm-up plus 1 s
        (at most 80% of the cooldown), and a skill that is running is never pressed."""
        # The blaster reports isActive permanently (seen live 2026-11-11: status 0, isActive True while idle), so the
        # "running" rule would block it completely; it only applies to the other skills.
        desc = getattr(item, "desc", None) or ""
        if not item.hotkey:
            return False  # not on the action bar
        if item.energy_cost and self.energy_now is not None and self.energy_now < item.energy_cost:
            # The client refuses it (not enough energy). A refused repair press still locked every other skill for
            # its cast time, every 3 s, so at 0% the collector was never pressed (Terasa 2026-12-14 20:51; the
            # collector costs 0, repair 157).
            return False
        if "blaster" not in desc and self._running(item):
            return False
        now = time.monotonic()
        if now < self.cast_until or self.repair_cast is not None:
            # Another skill is in its warm-up: pressing anything now cancels it (2026-11-11: the repair was pressed
            # seven times in a fight, each cancelled by the next blaster or rocket press, until the hull was at 4%).
            return False
        wait = max(0.5, (item.warmup or 0.0) + 1.0)
        if item.cooldown:
            wait = min(wait, 0.8 * item.cooldown)
        if now - self.last_skill.get(item.hotkey, 0.0) < wait:
            return False
        if now < self.skill_paused.get(item.hotkey, 0.0):
            return False
        # Global cooldown (read from memory each tick, and counted from our own last press until the next read): no
        # other item can be used during it. The blaster is exempt from the check.
        if "blaster" not in desc and now < self.gcd_until:
            return False
        self.last_skill[item.hotkey] = now
        self.last_any_skill = now
        self.gcd_until = max(self.gcd_until, now + GLOBAL_COOLDOWN_S / max(self.cooldown_factor, 0.1) + GCD_MARGIN_S)
        self._key(item.hotkey)
        if "blaster" not in desc:  # the blaster's flags are unreliable (isActive stuck), its presses are not judged
            self.skill_pending.setdefault(item.hotkey, now)
            # Which items were ready at the press: if another one goes off instead, the key belongs to that one.
            self.press_ready[item.hotkey] = {i.desc: i.ready for i in self.last_items}
        warmup = getattr(item, "warmup", None) or 0.0
        if warmup >= 0.2:
            self.cast_until = now + warmup + CAST_MARGIN_S
        if "repair" in desc:
            # The repair holds every other key until it reads as used (not ready / running): a lock of warm-up
            # + 0.3 s was not enough, and Thermo-blast or blaster presses 1-2 s later cancelled it seven times in a
            # row (run 20:55:56-20:56:05, dead with repair "ready").
            self.repair_cast = (item.hotkey, now)
            self.repair_tries = [t for t in self.repair_tries if now - t < REPAIR_TRY_WINDOW_S] + [now]
        return True

    def _check_presses(self, items):
        """Each tick: a skill pressed SKILL_CONFIRM_S ago that still reads ready did not take. After SKILL_FAILS such
        presses in a row it is paused for SKILL_PAUSE_S (2026-11-11: Orbital Strike was pressed every second for
        15 s and never left "ready")."""
        now = time.monotonic()
        self.last_items = list(items)
        by_key = {i.hotkey: i for i in items}
        for key, since in list(self.skill_pending.items()):
            item = by_key.get(key)
            if item is None:
                del self.skill_pending[key]
            elif not item.ready or item.is_active:
                del self.skill_pending[key]
                self.skill_fails[key] = 0
                self._learn_key(item, key)  # checked against the game: this key is this item's
            elif now - since > SKILL_CONFIRM_S:
                del self.skill_pending[key]
                # Did another item go off instead? Then the key is that item's (keys are fixed slots per ship and
                # the layout is not in memory; user: the bot must check, e.g. storm ships have the rocket on key 3).
                before = self.press_ready.pop(key, {})
                # Never the blaster: its flags are unreliable (isActive stuck), it "went off" after every press and
                # took keys 2, 6, 1 and 8 from the collector in 30 s (07:02:16-07:02:38, 2026-11-17).
                # "Went off" = no longer ready, or really running: a stuck isActive does not count. The Gemini rocket
                # reads ready and active at once, all the time; it "went off" after collector presses, took key 2
                # (23:09:59) and the bot then pressed the collector for the rocket, held the blaster for it and died
                # (2026-11-19 23:11, Lustra).
                other = next((i for i in items if i is not item and before.get(i.desc) and (not i.ready or self._running(i))
                              and "blaster" not in (i.desc or "")
                              and now - self.last_skill.get(i.hotkey, -math.inf) > SKILL_CONFIRM_S + 1.0), None)
                # Only a press with no other key pressed until now counts (01:53:43: a key 5 press came in between and
                # the blaster's cooldown was taken for key 7's; every cooldown in a 13 min recording followed its own
                # key's press, nothing goes off by itself - user).
                if other is not None and any(k != key and since < t <= now for k, t in self.last_skill.items()):
                    other = None
                if getattr(self, "keys_from_memory", False):
                    other = None  # keys read from the ship's slot list are right: nothing to learn
                crossed = self.key_crossed
                if other is not None and crossed.get(key) != other.desc:
                    crossed[key] = other.desc  # seen once: learned only when the same key does it again
                    other = None
                if other is not None:
                    self._learn_key(other, key)
                    self._log("info", f"Key {key} is {assets.display_name(other.desc)}, not "
                                      f"{assets.display_name(item.desc)}; learned")
                    self._try_other_key(item, by_key)
                    continue
                self.skill_fails[key] = self.skill_fails.get(key, 0) + 1
                if self.skill_fails[key] >= SKILL_FAILS and not getattr(self, "keys_from_memory", False)                         and self._try_other_key(item, by_key):
                    self.skill_fails[key] = 0
                    continue
                if self.skill_fails[key] >= SKILL_FAILS and "repair" not in (item.desc or ""):
                    self.skill_fails[key] = 0
                    self.skill_paused[key] = now + SKILL_PAUSE_S
                    self._warn_once(f"skill-fails-{key}", f"{assets.display_name(item.desc)} (key {key}) presses do "
                                                         f"not take; pausing it for {SKILL_PAUSE_S} s at a time")

    def _try_other_key(self, item, by_key):
        """An item whose presses never take may sit on another key than assumed (fixed slots per ship; a ship that mixes
        item classes has no known layout): try the keys no other item uses, one at a time, and keep the one that
        works for this ship (state.json "hotkeys"). True if another key is tried now."""
        ship = self.ship_type_now
        if not ship or not item.desc:
            return False
        tried = self.hotkey_tried.setdefault((ship, item.desc), {item.hotkey})
        free = [str(k) for k in range(1, 9) if str(k) not in by_key and str(k) not in tried]
        if not free:
            return False
        key = free[0]
        tried.add(key)
        saved = _load_state().get("hotkeys") or {}
        saved.setdefault(ship, {})[item.desc] = key
        _save_state({"hotkeys": saved})
        self._log("info", f"{assets.display_name(item.desc)}: key {item.hotkey} does not work, trying key {key}")
        return True

    def _learn_key(self, item, key):
        """Save a key checked against the game for this ship and item (state.json "hotkeys")."""
        ship = self.ship_type_now
        if not ship or not item.desc:
            return
        saved = _load_state().get("hotkeys") or {}
        if saved.get(ship, {}).get(item.desc) == key:
            return
        saved.setdefault(ship, {})[item.desc] = key
        _save_state({"hotkeys": saved})
        self._hotkey_cache = (None,)
        item.hotkey = key

    def _apply_hotkeys(self, world):
        """Keys learned per ship (checked against the game) override the first guess (state.py)."""
        self.ship_type_now = world.ship_type
        self.keys_from_memory = world.slots_known
        if not world.ship_type or not world.items:
            return
        now = time.monotonic()
        cache = self._hotkey_cache
        if not cache or len(cache) < 3 or cache[0] != world.ship_type or now - cache[1] > 10:
            learned = (_load_state().get("hotkeys") or {}).get(world.ship_type, {})
            self._hotkey_cache = cache = (world.ship_type, now, learned)
        # The keys come from the ship's slot list in memory (state.py); learned keys only fill in when that is
        # missing. Learning by testing put the rocket on the collector's key and got the ship killed (2026-11-19).
        if world.slots_known:
            return
        for item in world.items:
            if item.desc in cache[2]:
                item.hotkey = cache[2][item.desc]

    def _update_repair_cast(self, repair):
        """Each tick: end the repair key lock once the repair reads as used, or after REPAIR_CAST_S."""
        now = time.monotonic()
        used = repair is not None and (not repair.ready or repair.is_active)
        if used:
            self.repair_tries = []
        if self.repair_cast is not None and (used or repair is None or now - self.repair_cast[1] > REPAIR_CAST_S):
            if not used and repair is not None:
                self._debug("repair press did not take")
            self.repair_cast = None

    def _snapshot(self, label):
        """Save a screenshot of the game window to logs/ as evidence for a later look ("stuck", "crash"). Never used
        to decide anything; sends nothing to the game."""
        try:
            game = window.game_window(self.pid)
            image = capture(game.hwnd) if game else None
            if image is not None:
                LOG_DIR.mkdir(exist_ok=True)
                path = LOG_DIR / f"shot-{time.strftime('%Y%m%d-%H%M%S')}-{label}.png"
                cv2.imwrite(str(path), image)
                self._debug(f"screenshot {path.name}")
        except Exception as error:
            self._debug(f"screenshot failed: {error}")

    def _click_widget(self, widget):
        """Click a widget's centre, its position read from memory (game/ui.py) once it has stopped moving: panels slide
        in (the CONFIGURATION tab read at x 929 was at 813 a moment later; a starmap row was clicked outside itself,
        2026-12-14 21:41). UI elements react to the cursor resting on them first (HUD buttons do; a move 0.02 s before
        a 0.05 s press was often not taken): rest, then a longer press. False if it went away instead."""
        widget = self._settled(widget)
        if widget is None:
            self._debug("click skipped: the widget is gone")
            return False
        x, y = widget.centre
        self._debug(f"click {widget.name} {widget.caption[:30]!r} at ({x}, {y})")
        self.input.hover(x, y)
        time.sleep(UI_HOVER_S)
        self.input.click(x, y, "left", hold_s=UI_HOLD_S)
        return True

    def _settled(self, widget):
        """The widget read again until its place and size are the same twice in a row (at most UI_SETTLE_S), or None
        once it is no longer shown."""
        deadline = time.monotonic() + UI_SETTLE_S
        while True:
            time.sleep(UI_SETTLE_STEP_S)
            now = self.ui.reread(widget)
            if now is None or not now.shown:
                return None
            if (now.x, now.y, now.w, now.h) == (widget.x, widget.y, widget.w, widget.h) \
                    or time.monotonic() >= deadline:
                return now
            widget = now

    def _ui_wait(self, find, timeout=UI_WAIT_S):
        """Poll find() (a memory read of the UI) until it returns something: that, or None after `timeout`."""
        deadline = time.monotonic() + timeout
        while True:
            try:
                found = find()
            except Exception as error:  # widgets being rebuilt (zone change): read again
                self._debug(f"UI read failed: {type(error).__name__}: {error}")
                found = None
            if found or time.monotonic() >= deadline:
                return found or None
            time.sleep(0.25)

    def _ui_dump(self, why):
        """Write the shown widgets to the debug log (name, place, caption), so a step that found nothing can be looked
        at later. Nothing is clicked blindly instead."""
        try:
            shown = [f"{w.name} [{w.x},{w.y} {w.w}x{w.h}] {w.caption[:40]!r}" for w in self.ui.walk()]
            self._debug("%s; UI shown (%d widgets):\n  %s" % (why, len(shown), "\n  ".join(shown[:UI_DUMP_MAX])))
        except Exception as error:
            self._debug(f"{why}; UI dump failed: {error}")

    def _ui_fail(self, message):
        """A StopBot for a UI step whose widget was not found in memory, with the shown widgets in the debug log."""
        self._ui_dump(message)
        return StopBot(f"{message} (shown widgets in the debug log)")

    def _close_window(self, window):
        """Close a game window (Drone Setup, ...) by its title-bar close button; True once it is gone (memory)."""
        button = self.ui.close_button(window)
        if button is None:
            return False
        self._click_widget(button)
        return bool(self._ui_wait(lambda: self.ui.find(window.name) is None, 1.5))

    def _context_tabs(self):
        """{caption: tab button} of the right-hand panel (ContextPanel: hangar CONFIGURATION / MAINTENANCE / HANGAR,
        starmap DESTINATIONS, gate STARGATE); {} while it is closed."""
        panel = self.ui.find("ContextPanel")
        if panel is None:
            return {}
        return {w.caption.strip(): w for w in self.ui.walk(panel)
                if w.name.endswith("_Button") and w.caption.strip().isupper()}

    def _close_message(self):
        """Close a message box that only informs (one button) and return its text; None without one. A question (two
        buttons) is left to the step that asked it."""
        box = self.ui.dialog()
        if box is None or len(box[1]) != 1:
            return None
        self._debug(f"the game says '{box[0]}'")
        self._click_widget(box[1][0])
        return box[0]

    def _close_context_panel(self):
        """Close the right-hand panel (Space toggles it) if it is open."""
        if not self._side_panel(False):
            self._debug("the right-hand panel did not close")
        time.sleep(0.6)  # the game hides it 0.5 s after the flag drops

    def _side_panel(self, want_open):
        """Open or close the right-hand panel with Space, judged by the game's own flag (Ui.side_panel_open), not by
        what shows: Space flips the flag, so a flag left set while the panel is hidden takes two presses to show it.
        True once the flag is as wanted (and the panel shows when opening). A press that does not flip the flag is
        logged with what holds the keyboard focus."""
        for _ in range(3):
            flag = self.ui.side_panel_open()
            shown = self.ui.find("ContextPanel") is not None
            if flag is None:
                flag = shown
            if flag == want_open and (shown or not want_open):
                return True
            if flag and not shown:
                self._debug("the game counts the right-hand panel as open while it is hidden: Space twice")
            self._key("SPACE")
            if self._ui_wait(lambda: self.ui.side_panel_open() is (not flag), 1.5) is None:
                focus = self.ui.key_focus()
                self._debug(f"Space did not toggle the right-hand panel (keyboard focus: "
                            f"{focus.name if focus else 'none'})")
        flag = self.ui.side_panel_open()
        return flag is want_open and (self.ui.find("ContextPanel") is not None or not want_open)

    def _panel_tab(self, caption, ready):
        """Show the right-hand panel's tab `caption` and return ready() (a memory read of the tab's content) once it
        is there. StopBot if the tab or its content does not show."""
        found = ready()
        if found:
            return found
        for _ in range(2):
            self._side_panel(True)
            tab = self._ui_wait(lambda: self._context_tabs().get(caption))
            if tab is None:
                continue
            self._click_widget(tab)
            found = self._ui_wait(ready)
            if found:
                return found
        raise self._ui_fail(f"the {caption} tab did not show")

    def _scroll_into_view(self, view, find):
        """Scroll a list (a ScrollView widget) until the click point of find() (re-read after every step) lies well
        inside the list; the widget, or None. Not the whole widget: the last row can stick out at the end of the list
        (Aurora by 2 px after 80 clicks, 2026-12-17 19:42).
        The VScroll's children (hangar ship list, 2026-12-18): an arrow button at each end (15 x 17), the thumb, and
        the track in two buttons split at the thumb's middle. An arrow moves 16 px, a click on the track beside the
        thumb a page (370 px measured): the far rows of a 55-ship list (2,145 px) took more than 80 arrow clicks
        (16:17:27 paused). So the track pages while the row is more than half a list height away, the arrows do the
        rest (live: the last of 55 ships in view after 25 clicks with a full list height, first-to-last)."""
        view = self._settled(view) or view
        bar = next((c for c in self.ui.children(view) if c.shown and c.name.endswith("_VScroll")), None)
        for _ in range(SCROLL_CLICKS_MAX):
            widget = find()
            if widget is None:
                return None
            y = widget.centre[1]
            top, bottom = view.y + SCROLL_MARGIN, view.y + view.h - SCROLL_MARGIN
            if top <= y <= bottom:
                return widget
            if bar is None:
                return None
            down = y > bottom
            point = self._scroll_point(bar, down, far=(y - bottom if down else top - y) > view.h // 2)
            if point is None:
                return None
            self.input.click(*point, "left", hold_s=UI_HOLD_S)
            time.sleep(SCROLL_STEP_S)
        return None

    def _scroll_point(self, bar, down, far):
        """Where to click a VScroll: on the track beside the thumb (a page) when `far` and there is track left in
        that direction, else on the arrow at that end; None without one."""
        parts = [c for c in self.ui.children(bar) if c.shown and c.name.endswith("_Button")]
        arrows = [b for b in parts if b.h < bar.h // 2
                  and (b.y + b.h == bar.y + bar.h if down else b.y == bar.y)]
        if not arrows:
            return None
        arrow = min(arrows, key=lambda b: b.h)
        if far:
            # The track's two buttons meet at the thumb's middle (live: 80-277, 277-373, thumb 255-299).
            inner = [b for b in parts if b not in arrows and b.h < bar.h - 1]
            thumb = next((c for c in inner if any(o is not c and abs(o.y + o.h - c.centre[1]) <= 1 for o in inner)),
                         None)
            if thumb is not None:
                lo, hi = (thumb.y + thumb.h, arrow.y) if down else (arrow.y + arrow.h, thumb.y)
                if hi - lo >= 6:
                    return bar.x + bar.w // 2, (lo + hi) // 2
        return arrow.centre

    def _load_color_patterns(self):
        """In a hangar: CONFIGURATION -> Color Pattern, so the client loads the color pattern item data (ids of
        "Ink", "Crossed Strings", ... are in memory nowhere else; user: identify them). Closes the panel again."""
        def entry():
            names = [w for w in self.ui.find_end("ItemName") if w.caption == "Color Pattern"]
            return self.ui.sibling(names[0], "ItemName", "ItemButton") if names else None
        try:
            button = self._panel_tab("CONFIGURATION", entry)
            self._click_widget(button)
            time.sleep(2.0)
        except StopBot as error:
            self._debug(f"color patterns: {error}")
        self._close_context_panel()

    def _warn_once(self, key, text):
        if key not in self.warned:
            self.warned.add(key)
            self._log("warning", text)
