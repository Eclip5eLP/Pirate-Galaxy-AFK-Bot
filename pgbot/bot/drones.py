"""Drones: when they are needed, toggling and recharging them in the UI.

A mixin of Bot (core.py): its methods use the bot's state and each other's methods."""
import math
import time

from ..game import assets
from .constants import *  # noqa: F401,F403


class DronesMixin:
    def _drone_role(self, drone):
        """locator (Stash Finder), energy (energy collection / cap), cryonite, blueprint, combat (stats), or None for a
        drone the bot leaves alone."""
        if drone.desc == LOCATOR_DRONE:
            return "locator" if self.config.mode == "stash" else None
        if not self.config.use_drones:
            return None
        boosts = drone.boosts
        if "energyboost" in boosts or "energycapboost" in boosts:
            return "energy"
        if "cryoniteboost" in boosts:
            return "cryonite"
        if "blueprintboost" in boosts:
            return "blueprint"
        if any(b in boosts for b in COMBAT_BOOSTS):
            return "combat"
        return None

    def _drone_needed(self, world, role, hull):
        """Is this kind of drone's effect needed right now?"""
        if role == "locator":
            return self.energy_trip is None  # every scan counts; not while away to refill
        attackers = sum(1 for u in world.units if self._attacking(world, u))
        if role == "energy":
            # While collecting energy at a field, or picking up a completed blueprint / energy (user). Energy above
            # the cap stays when the drone goes off (user).
            return self.at_field or time.monotonic() < self.energy_pickup_until
        if role == "cryonite":
            return time.monotonic() < self.cryonite_pickup_until
        if role == "blueprint":
            # Also while fighting a target that does not shoot back: drops are rolled on the kill, and the sought
            # Menders (Mizar Magnet Sticky Bomb) and Harvesters never attack (2026-11-20).
            return self.seek is not None and (attackers > 0 or self.target_id is not None)
        if role == "combat":
            return attackers > 0 and (attackers >= DEFENSE_ATTACKERS[self.caution] or hull < DEFENSE_HULL[self.caution])
        return False

    def _manage_drones(self, world, hull):
        """Each drone on only while its effect is needed (plus DRONE_HOLD_S), checked by the drone's state in
        memory; recharge only when safe. Every click is preceded by a memory check of the HUD drone panel (open, and
        where its slots are) and of stray Drone Setup windows; when something is not as expected, drones pause for a
        while (DRONE_BACKOFF_S, growing) instead of clicking blindly."""
        now = time.monotonic()
        if now < self.drones_paused_until:
            return
        for drone in world.drones:  # a toggle that shows in memory ends the failure count
            if self.drone_toggle_want.get(drone.index) == drone.active:
                self.drone_toggle_want.pop(drone.index)
                self.drone_toggle_fails = 0
                self.drone_backoff = DRONE_BACKOFF_S
        for drone in world.drones:
            role = self._drone_role(drone)
            if role is None:
                continue
            if role != "locator" and drone.desc and self._learn(lambda l: l.drone_ok(drone.desc), area="drones",
                                                                entry=drone.desc) is False:
                self._learn_note(f"drone-{drone.desc}", f"learning: {assets.display_name(drone.desc)} has not been "
                                                        f"worth its recharge; not turning it on", every=600)
                if drone.active and now - self.drone_toggled_at.get(drone.index, -math.inf) >= DRONE_MIN_TOGGLE_S:
                    self._toggle_drone(world, drone, False)
                    return
                continue
            if drone.charge > 0.0 and self._drone_needed(world, role, hull):
                self.drone_wanted_at[drone.index] = now
            # Pickup drones (cryonite, energy) only for the moment of the pickup; the others keep the long hold: with
            # the short one the combat drone flickered on and off 19 times in 23 min (Vénar 13:28-13:51).
            pickup = role in ("cryonite", "energy")
            hold = DRONE_HOLD_S if pickup else DRONE_COMBAT_HOLD_S
            gap = DRONE_MIN_TOGGLE_S if pickup else DRONE_COMBAT_MIN_TOGGLE_S
            want = drone.charge > 0.0 and now - self.drone_wanted_at.get(drone.index, -math.inf) < hold
            if want == drone.active or now - self.drone_toggled_at.get(drone.index, -math.inf) < gap:
                continue
            self._toggle_drone(world, drone, want)
            return  # one click per tick; the next tick checks the result
        if self._recharge_safe(world):
            self._recharge_drones(world)

    def _move_cursor_away(self):
        """Hover the middle of the sky (top centre), away from the HUD, so no tooltip stays over it."""
        try:
            game = self.input.game
            self.input.hover(game.width // 2, game.height // 6)
        except Exception as error:
            self._debug(f"cursor move failed: {error}")

    def _pause_drones(self, reason):
        """Leave drones alone for a while (growing up to DRONE_BACKOFF_MAX_S), then try again. Right after a zone
        change the HUD may not be drawn yet (panel "not found" on landing, Vénar 21:13:55): a short quiet retry."""
        if time.monotonic() - self.zone_since < 20:
            self.drones_paused_until = time.monotonic() + 8
            self._debug(f"drones: {reason} right after the zone change; retrying in 8 s")
            return
        self._log("info", f"Drones: {reason}; trying again in {self.drone_backoff / 60:.0f} min")
        self.drones_paused_until = time.monotonic() + self.drone_backoff
        self.drone_backoff = min(self.drone_backoff * 2, DRONE_BACKOFF_MAX_S)
        self.drone_toggle_want.clear()
        self.drone_toggle_fails = 0

    def _drone_ui_ready(self):
        """Before any drone click, all read from memory: no Drone Setup window left open (closed by its own close
        button) and the HUD drone panel open (its arrow PanelButtonRight toggles it). True when ready."""
        window = self.ui.find("DroneWindow")
        if window is not None and not self._close_window(window):
            self._pause_drones("a Drone Setup window is open and did not close")
            return False
        if self._drone_panel_open():
            return True
        arrow = self.ui.find("PanelButtonRight")
        if arrow is None:
            self._pause_drones("the drone panel was not found on the HUD")
            return False
        self._debug("drone panel closed; opening it")
        self._click_widget(arrow)
        if not self._ui_wait(self._drone_panel_open, 1.5):
            self._pause_drones("the drone panel did not open")
            return False
        return True

    def _drone_slot(self, index):
        """The HUD button of drone slot `index` ("gamepanel_dronelist_item_<n>HudDroneItemButton": n is the slot's
        place in the client's sorted slot list, class_921), or None."""
        return self.ui.find(f"gamepanel_dronelist_item_{index}HudDroneItemButton")

    def _drone_panel_open(self):
        """The HUD drone panel is open: its slots sit right of the middle panel, closed they slide under it
        (HudDroneInjectPanel x 807 open, 750 closed, BottomRightPanel at 804; 2026-12-14)."""
        inject, right = self.ui.find("HudDroneInjectPanel"), self.ui.find("BottomRightPanel")
        return inject is not None and right is not None and inject.x >= right.x

    def _toggle_drone(self, world, drone, want):
        now = time.monotonic()
        if drone.index in self.drone_toggle_want:
            # The last click on this drone did not change it.
            self.drone_toggle_fails += 1
            if self.drone_toggle_fails >= 3:
                self._pause_drones("clicks on the drone icons had no effect")
                return
        if not self._drone_ui_ready():
            return
        slot = self._drone_slot(drone.index)
        if slot is None:
            self._pause_drones(f"drone slot {drone.index} is not on the HUD")
            return
        x, y = slot.centre
        self._debug(f"drone {drone.index} ({drone.desc}) {'on' if want else 'off'}, charge {drone.charge:.0%}")
        # Hover first, then click, then check in memory and retry once at once: two of five plain right-clicks did
        # not register (2026-11-12 Terasa).
        for attempt in range(2):
            self.input.hover(x, y)
            time.sleep(0.15)
            self.input.click(x, y, "right")
            done = self._wait(lambda w: any(d.index == drone.index and d.active == want for d in w.drones), 1.5,
                              "drone toggle")
            if done is not None:
                break
            self._debug(f"drone {drone.index} click did not register; {'retrying' if attempt == 0 else 'giving up'}")
        self._move_cursor_away()  # no tooltip left over the HUD
        self.drone_toggled_at[drone.index] = now
        self.drone_toggle_want[drone.index] = want

    def _recharge_safe(self, world):
        """Recharging opens a window that hides part of the view: only with nothing attacking, no enemy within
        DRONE_RECHARGE_CLEAR or its aggro range + 1,500, not refilling, not in a gold blueprint run. (No enemy within
        8,000 almost never happened on Mantis Hive: drones ran down to 41% without a recharge, 2026-11-12.)"""
        # A refill only blocks recharging until energy is nearly full: in Collect Energy mode the refill flag stays
        # set, and with full energy at the field no drone was ever recharged (Vénar 21:16, user).
        filling = self.refilling and (world.energy or 0) < 0.98 * (world.energy_cap or 1)
        if filling or self.gold_progress is not None or any(self._attacking(world, u) for u in world.units):
            return False
        return not any(u.distance < max(DRONE_RECHARGE_CLEAR, self._aggro_reach(u, margin=False) + 1500)
                       for u in self._enemy_units(world))

    def _recharge_drones(self, world):
        """Recharge one drone below "Recharge drones below charge" when energy stays above "Recharge drones only
        above energy" afterwards (user: never when low on energy). A short sequence, every step found in memory
        (game/ui.py): the slot's HUD button (left click) opens the Drone Setup window (DroneWindow), the drone's row
        by its name ("dronelist_item_<n>ItemName" -> "...ItemButtonMain"), Charge (moreinfo_DroneLoadButton; the
        charge is confirmed in memory), then the window's close button. Aborted, with the window closed, as soon as
        anything attacks."""
        cfg = self.config
        now = time.monotonic()
        cap = world.energy_cap or 1
        # Collect Energy refills the whole ship: every drone that is not full (user); else the "below" setting.
        below = 0.99 if cfg.mode == "energy" else cfg.drone_recharge_below
        due = [d for d in world.drones if d.charge < below and self._drone_role(d) is not None
               and now - self.drone_recharge_at.get(d.index, -math.inf) >= DRONE_RECHARGE_RETRY_S
               and (world.energy or 0) - d.recharge_cost(world.rank_raw) >= cfg.drone_recharge_min_energy * cap]
        if not due:
            return
        drone = min(due, key=lambda d: d.charge)
        self.drone_recharge_at[drone.index] = now
        if not self._drone_ui_ready():
            return
        name = assets.display_name(drone.desc)
        cost = drone.recharge_cost(world.rank_raw)

        def safe():
            w = self._read()
            return w is not None and self._recharge_safe(w)

        def row(window):
            for label in self.ui.find_end("ItemName", window):
                if label.name.startswith("dronelist_item_") and label.caption == name:
                    return self.ui.sibling(label, "ItemName", "ItemButtonMain")
            return None

        slot = self._drone_slot(drone.index)
        if slot is None:
            self._pause_drones(f"drone slot {drone.index} is not on the HUD")
            return
        opened = False
        try:
            self._click_widget(slot)
            opened = True
            window = self._ui_wait(lambda: self.ui.find("DroneWindow"))
            if window is None:
                self._pause_drones("the Drone Setup window did not open")
                return
            button = self._ui_wait(lambda: row(window))
            if button is None:
                self._pause_drones(f"{name} is not in the Drone Setup list")
                return
            self._click_widget(button)
            if not safe():
                self._debug("drone recharge aborted: enemies near")
                return
            charge = self._ui_wait(lambda: self.ui.find("moreinfo_DroneLoadButton"))
            if charge is None:
                self._pause_drones("no Charge button in the Drone Setup window")
                return
            self._click_widget(charge)
            after = self._wait(lambda w: any(d.index == drone.index and d.charge > drone.charge + 0.01
                                             for d in w.drones), 3, "drone recharge")
            if after is None:
                self._log("warning", f"Recharge of {name} did not show; trying again in "
                                     f"{DRONE_RECHARGE_RETRY_S / 60:.0f} min")
            else:
                self._log("info", f"Recharged drone {name} ({drone.charge:.0%} -> 100%, {cost:,} energy)")
        finally:
            if opened:
                window = self.ui.find("DroneWindow")
                if window is not None and not self._close_window(window):
                    self._pause_drones("the Drone Setup window did not close")

