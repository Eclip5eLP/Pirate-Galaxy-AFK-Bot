"""Death and travel: rescue, hangar, star gates, orbit, starmap.

A mixin of Bot (core.py): its methods use the bot's state and each other's methods."""

import time

from ..game import assets, toasts
from ..data import myzen
from .constants import *  # noqa: F401,F403
from .util import _save_state, _same_place, StopBot


class TravelMixin:
    # Death and travel ---------------------------------------------------------------------------------------

    def _rescue(self, world):
        """The rescue toast only reacts about 10 s after the ship was shot down (user, 2026-11-11). The toast and the
        Ship Rescue window's Starbase option are found in memory (game/toasts.py, game/ui.py)."""
        self.orbs.save()
        if self.dead_since is None:
            self.dead_since = time.monotonic()
        wait = RESCUE_UNLOCK_S - (time.monotonic() - self.dead_since)
        if wait > 0:
            self.status = "Dead - waiting for the rescue popup"
            self._stop.wait(wait)
        def rescued(w):
            # A zone load reads the old, still "down" ship (zone "loading"): 2026-12-18 14:57 and 12-17 22:21 the
            # Starbase click had worked, the wait took the loading read as done, the next step read the ship as dead
            # again and this rescue found no toast (the ship was on its way to the hangar) -> game restart.
            return w.zone not in ("planet", "loading", "unknown") or not w.dead
        # No game restart: the rescue is a normal game step (user, 2026-12-19: "a restart isnt needed to suddenly make
        # a normal game mechanic work"). Every failure so far had a cause in the bot (a zone load read as done, a toast
        # still queued). It keeps trying in the game; a ship still down after RESCUE_GIVE_UP_S pauses the bot with the
        # game's state in the debug log, so the cause can be found.
        deadline = time.monotonic() + RESCUE_GIVE_UP_S
        attempt = 0
        while time.monotonic() < deadline and not self._stop.is_set():
            time.sleep(1.5)
            # Already rescued or on the way (an earlier click worked): wait for the new zone, never click again.
            world = self._read()
            if world is not None and (rescued(world) or world.zone == "loading"):
                if self._wait(rescued, 25, "rescue"):
                    self._rescue_done()
                    return
            attempt += 1
            loud = attempt <= 2 or attempt % 10 == 0
            if self._rescue_to_starbase(dump=loud) and self._wait(rescued, 25, "rescue"):
                self._rescue_done()
                return
            if loud:
                self._log("warning", f"Rescue attempt {attempt} had no effect; trying again")
        self._ui_dump("rescue: the ship is still down")
        raise StopBot(f"the ship is still down after {attempt} rescue attempts in {RESCUE_GIVE_UP_S // 60} min "
                      f"(the game's state is in the debug log)")

    def _rescue_done(self):
        self.target_id = None
        self.dead_since = None

    def _leave_to_collect(self, world, why):
        """Not enough energy to repair: leave the hangar damaged and collect energy as usual (user, 2026-12-14); the
        next hangar visit repairs."""
        hull = (world.hitpoints / world.max_hitpoints * 100) if world.hitpoints and world.max_hitpoints else 0
        self.refilling = True
        text = f"Not enough energy to repair ({why}; {hull:.0f}% hull)"
        self._log("warning", f"{text}; leaving to collect energy first")
        self._energy_trip_first(world, "in the hangar")
        self.status = "Leaving the hangar"
        self._zone_key("F5", "orbit")

    def _rescue_to_starbase(self, dump=True):
        """Click the rescue toast (unless the Ship Rescue window is open already), then the window's Starbase option.
        Seen 2026-12-14 23:57: the window's widgets carry a prefix ("178ML_RescueWindow"); option n is
        "...RescueWindowOption_n" with its name in an unnamed child ("Starbase", "Instant Materialization"),
        "...RescueWindowText_n" is its state ("Ready"), "...RescueWindowButton_n" the click area. False when a step's
        widget does not show (the shown widgets go to the debug log)."""
        def starbase():
            window = next(iter(self.ui.find_end("RescueWindow")), None)
            inside = self.ui.walk(window) if window is not None else []
            for n in range(RESCUE_OPTIONS):
                option = next((w for w in inside if w.name.endswith(f"RescueWindowOption_{n}")), None)
                if option is not None and any(w.caption.strip().lower().startswith("starbase")
                                              for w in self.ui.walk(option)):
                    return next((w for w in inside if w.name.endswith(f"RescueWindowButton_{n}")), None)
            return None
        button = starbase()
        if button is None:
            panel = self._ui_wait(lambda: toasts.rescue_panel(self.jvm, self.ui))
            if panel is None and toasts.rescue_queued(self.jvm):
                # Still in the game's toast queue behind other messages: the game shows it in its turn.
                self._debug(f"rescue: the rescue toast is queued behind {len(toasts.queued(self.jvm))} message(s)")
                panel = self._ui_wait(lambda: toasts.rescue_panel(self.jvm, self.ui), RESCUE_QUEUE_WAIT_S)
            if panel is None:
                text = (f"rescue: no rescue toast (shown: {[t['key'] for t in toasts.shown(self.jvm)]}, "
                        f"queued: {toasts.queued(self.jvm)})")
                self._ui_dump(text) if dump else self._debug(text)
                return False
            self._click_widget(panel)
            button = self._ui_wait(starbase)
        if button is None:
            self._ui_dump("rescue: no Starbase option") if dump else self._debug("rescue: no Starbase option")
            return False
        self._click_widget(button)
        return True

    def _repair_in_hangar(self, full):
        """MAINTENANCE tab -> Repair ("<prefix>ShipStatusRestoreHitpoints") -> the message box: "Use N energy to
        repair your ship?" (OK, Cancel) is answered OK; "You need N energy ..." without the question means the client
        found too little energy (left to collect, as the memory check above does). All from memory (game/ui.py).
        "repaired", "left" (out of the hangar to collect energy) or "failed"; the panel is closed again."""
        need = assets.text("status.restore.failed").split("%1")[0].strip().lower()  # "you need"
        try:
            for attempt in range(2):
                button = self._panel_tab(
                    "MAINTENANCE", lambda: next(iter(self.ui.find_end("ShipStatusRestoreHitpoints")), None))
                self._click_widget(button)
                box = self._ui_wait(self.ui.dialog)
                if box is None:
                    self._debug(f"hangar: no message box after Repair (try {attempt + 1})")
                    continue
                text, buttons = box
                if not buttons:
                    raise self._ui_fail(f"hangar: the message box '{text}' has no button")
                self._click_widget(buttons[0])
                if need and text.lower().startswith(need):
                    self._close_context_panel()
                    now = self._read()
                    self._leave_to_collect(now, f"{now.energy or 0:,} energy, the game's message")
                    return "left"
                if self._wait(full, 8, "repair"):
                    return "repaired"
                refusal = self._ui_wait(self.ui.dialog, 2.0)  # the server said no: "You need N energy ..." with OK
                if refusal and refusal[1]:
                    self._debug(f"hangar: after OK the game said '{refusal[0]}'")
                    self._click_widget(refusal[1][0])
            return "failed"
        finally:
            self._close_context_panel()

    def _leave_hangar(self, world):
        # "Full" allows for rounding: the computed maximum (base x armor factor, 525,617) is a little above what a
        # fully repaired ship reads (525,606), so an exact comparison never matched.
        def full(w):
            return w.hitpoints is not None and w.max_hitpoints and w.hitpoints >= w.max_hitpoints * HULL_FULL_SHARE
        if not full(world):
            # As the client decides it: energy below the repair cost (int(uselevel * 3.5), client aju.do(rk,
            # PropertyMap); a membership only lowers it) -> collect energy first, nothing clicked (user, 2026-12-14).
            cost = int(world.use_level * 3.5) if world.use_level else None
            if cost and world.energy is not None and world.energy < cost:
                self._leave_to_collect(world, f"{world.energy:,} energy, repair costs {cost:,}")
                return
            self.status = "Repairing in the hangar"
            result = self._repair_in_hangar(full)
            if result == "left":
                return
            if result != "repaired":
                # Never leave with a damaged ship (user: on the main account the bot left at 5% hull three times).
                # No game restart (user, 2026-12-19). 2026-11-30 06:57: the server's repairShip() answered false twice
                # and the client said "You need 210 energy" (its text for any refusal, class_903), yet the hull read
                # 100% after a fresh login: the repair had most likely gone through and the hull was read too early.
                # So: read the hull again for a while, then one more repair; still damaged -> pause in the hangar.
                result = "repaired" if self._wait(full, REPAIR_SETTLE_S, "repair") else self._repair_in_hangar(full)
                if result == "left":
                    return
                if result != "repaired" and not self._wait(full, REPAIR_SETTLE_S, "repair"):
                    now = self._read()
                    hull = (now.hitpoints / now.max_hitpoints * 100) if now and now.hitpoints and now.max_hitpoints \
                        else 0
                    self._ui_dump("repair: the hull is still not full")
                    raise StopBot(f"the hangar repair did not work twice ({hull:.0f}% hull); waiting in the hangar")
        self.status = "Leaving the hangar"
        self._zone_key("F5", "orbit")

    @staticmethod
    def _system_of(zone):
        """Star system of a planet, gate or starbase zone name ("Draconis2", "DraconisGate", "GeminiStarbase")."""
        if not zone:
            return None
        system = myzen.planet_system(assets.display_name(zone))
        if system:
            return system
        name = myzen.normalize(zone)
        for system, _, _ in sorted(myzen.SYSTEM_LEVELS, key=lambda t: -len(t[0])):
            if name.startswith(myzen.normalize(system)):
                return system
        return None

    def _target_system(self):
        # Places without site data (the Gemini Starbase, a fallback hangar) by their name ("Gemini Starbase").
        name = self._home_name()
        system = myzen.planet_system(name)
        if system is None and self.destination:
            system = self._system_of(name)  # only for a chosen destination (a start at a gate keeps its old ways)
        return system

    @staticmethod
    def _location(world):
        """Where the ship is: the orbit's own name in an orbit (the current planet lags after a gate jump), else the
        current planet."""
        if world.zone == "orbit" and world.orbit_place:
            return world.orbit_place
        return world.current_planet

    def _other_system(self, world):
        """The target planet is in another star system than the ship (gate travel needed)."""
        here, there = self._system_of(self._location(world)), self._target_system()
        return bool(here and there and here != there)

    def _is_gate_name(self, name, system, starbase_ok=None):
        """A zone that is this system's gate: "<System>Gate", or its starbase where the starbase is the gate
        (Gemini; learned when a starmap has no Gate entry). starbase_ok overrides that knowledge."""
        n = myzen.normalize(name or "")
        if not n.startswith(myzen.normalize(system)):
            return False
        if "gate" in n:
            return True
        if starbase_ok is None:
            starbase_ok = system in GATE_AT_STARBASE or system in self.gate_starbases
        return starbase_ok and "starbase" in n

    def _gate_jump(self, world):
        """At a gate orbit: the STARGATE tab (Space opens it), the target system's row by its name
        ("<prefix>StargateListItemName", clicked by its "...StargateListItemButton"), then StargateJump; all found in
        memory (game/ui.py). Arrival is checked in memory (the skybox or the orbit's system)."""
        target = self._target_system()
        self.status = f"Jumping to {target}"
        self._panel_tab("STARGATE", lambda: self.ui.find("StargatePanel"))

        # A row is "chip_<system key>StargateListItemName" ("chip_antares", "chip_tauceti"); most rows' captions were
        # still empty right after the tab opened (2026-12-14 22:00: only Draconis and Tau Ceti had theirs), so the
        # row's name decides, its caption only as well.
        def row():
            for name in self.ui.find_end("StargateListItemName"):
                key = name.name[:-len("StargateListItemName")].rsplit("chip_", 1)[-1]
                if myzen.normalize(target) in (myzen.normalize(key), myzen.normalize(name.caption)):
                    return self.ui.sibling(name, "StargateListItemName", "StargateListItemButton")
            return None
        view = self.ui.find("StargateList")
        button = self._ui_wait(lambda: self._scroll_into_view(view, row) if view is not None else row())
        if button is None:
            raise self._ui_fail(f"{target} is not in the star gate list (locked?)")
        self._click_widget(button)
        jump = self._ui_wait(lambda: self.ui.find("StargateJump"))
        if jump is None:
            raise self._ui_fail("no Jump button in the star gate list")
        self._click_widget(jump)

        def there(w):
            if w.zone != "orbit":
                return False
            if w.skybox:  # the skybox names the system (orbit names differ: "$antaresgate.orbit.msg", "$draconisgate")
                return myzen.normalize(w.skybox) == myzen.normalize(target)
            return self._system_of(self._location(w)) == target
        arrived = self._wait(there, GATE_JUMP_TIMEOUT_S, "gate jump")
        if arrived is None:
            raise self._ui_fail(f"the jump to {target} did not arrive")
        self._log("info", f"Jumped to {target} ({self._location(arrived)})")
        self.zone_since = time.monotonic()

    def _from_orbit(self, world):
        if self.config.mode == "fly" and self.destination is None:
            self._setup_fly()  # started off a planet with Fly to Planet set
        if not self.bp_hangar_wanted:
            self._energy_trip_first(world, "in orbit")  # also after a restart, which forgets a trip
        if self.bp_hangar_wanted and not self.bp_hangar_target and self.destination is None:
            # A mode change clears the destination, and "home" is then the old farm planet, maybe in another system:
            # set to Antares at Lyris (Vega), the bot flew through the Vega gate to Commerce Central (Gemini) for a
            # hangar, found none, then Iga (2026-11-19, user: "makes no sense"). The hangar comes first: this orbit's
            # (F7), else the nearest one of this system (_enter_hangar picks it when there is none here).
            self._enter_hangar(world)
            return
        if self._other_system(world):
            # The destination is in another star system: through this system's gate (user, 2026-11-12).
            here = self._system_of(self._location(world))
            if self._is_gate_name(self._location(world), here):
                self._gate_jump(world)
            else:
                self.status = f"Opening the starmap (to the {here} gate)"
                self._zone_key("F8", "starmap")
            return
        # At a starbase the player's current planet still names the planet left before, and after a gate jump the
        # old gate: land only where the orbit is a planet's (F6 at the Antares gate did nothing three times).
        here = self._location(world)
        at_planet = not (world.at_starbase or "gate" in (here or "").lower() or "starbase" in (here or "").lower())
        if self.config.mode == "fly" and self._is_home(world.current_planet, orbit=True) and at_planet:
            self.status = f"Arrived in orbit of {self._home_name()}"
            self._log("info", f"Arrived in orbit of {self._home_name()}; stopping (Fly to Planet)")
            self.stop()
            return
        target_here = self.bp_hangar_target and _same_place(self._location(world), self.bp_hangar_target)
        if self.bp_hangar_wanted and (at_planet or target_here):
            target = self.bp_hangar_target
            if not target or target_here or _same_place(world.current_planet, target):
                # Always end the step here: after F7 the ship is in the hangar (the old world still says orbit; it
                # went on to "fly to Ob" and pressed F8 in the hangar, paused at Ob 01:17), or a next hangar was
                # chosen; the next tick decides from the new state.
                self._enter_hangar(world)
                return
            if self.bp_hangar_target:
                self.status = f"Flying to {self.bp_hangar_target} for its hangar"
                self._zone_key("F8", "starmap")
                return
        if self._is_home(world.current_planet, orbit=True) and at_planet:
            why = self._landing_refused(world)
            if why:
                # Never land somewhere by mistake (user, 2026-11-17: "if it fails it should stay safe in orbit instead
                # of randomly landing and possibly dying"): stop here in orbit instead.
                self._log("warning", f"Not landing on {self._home_name()}: {why}; stopping in orbit")
                self.status = "Stopped in orbit"
                self.stop()
                return
            self.status = f"Landing on {self._home_name()}"
            self._land()
        else:
            self.status = "Opening the starmap"
            self._zone_key("F8", "starmap")

    def _landing_refused(self, world):
        """Why landing here would be a mistake, or None. BP Completion lands only on the planned planet (a hangar
        trip's destination stayed set once and the bot tried to land on Ob, L34-43, 2026-11-17 19:07)."""
        if self.energy_trip is not None and ENERGY_PLANET.lower() in self._home_name().lower():
            return None  # the energy refill trip lands on its own planet
        if self.config.mode == "bp_completion":
            planet = (self.bp or {}).get("planet")
            if not planet:
                return "no blueprint plan yet"
            if myzen.place_key(self._home_name()) != myzen.place_key(planet):
                return f"the plan is {planet}"
        return None

    def _zone_key(self, key, zone):
        for attempt in range(3):
            self._close_message()
            self._key(key)
            if self._wait(lambda w: w.zone in (zone, "loading"), 10, zone):
                self._wait(lambda w: w.zone == zone, self.config.zone_timeout_s, zone)
                self.zone_since = time.monotonic()
                return
        raise self._ui_fail(f"{key} did not lead to {zone}")

    def _hyperjump(self, world):
        """While travelling between planets: skip the flight with the travel panel's Hyperjump button (user,
        2026-11-19) when the jump leaves energy at or above 'Refill below energy'. At most two tries per trip (the second after
        Space opened the panel).

        The price, from the client (class_1355.method_6690, shown as TravelPrice): max(1000, 250 x rank) /
        clamp(2.5 - rank / 99, 1.5, 2.5) x (share of the trip left, in 5 % steps, rounded down) x trip seconds / 900,
        times a membership factor (at most 1, 0 in battle mode). With the time left counted from when the bot first
        saw the trip (the whole trip when that was mid-way) and no membership discount, the estimate is never below
        the real price. The Hyperjump button (TravelHyperjump) is found in memory; the jump ends the travel flag."""
        now = time.monotonic()
        if self.travel_seen is None:
            self.travel_seen = (now, world.travel_s)
        if not self.config.hyperjump or self.hyperjump_tries >= 2 or now < self.hyperjump_next:
            return
        started, trip = self.travel_seen
        # The panel opens with the trip and is still fading in for a moment: read at once (13:42:08) it was not there
        # yet, and the Space press meant to open it closed it instead.
        if not trip or world.rank_raw is None or world.energy is None or now - started < HYPERJUMP_SETTLE_S:
            return
        left = trip + 2 - (now - started)
        if left < HYPERJUMP_MIN_LEFT_S:
            return
        self.hyperjump_tries += 1
        self.hyperjump_next = now + 3.0
        rank = world.rank_raw
        factor = min(2.5, max(1.5, 2.5 - rank / 99))
        cost = max(1000, 250 * rank) / factor * left / 900
        cap = max(world.energy_cap or 0, getattr(self, "energy_seen", 0) or 0) or 1
        after = world.energy - cost
        if after < self.config.refill_below * cap:
            self._debug(f"hyperjump: about {cost:,.0f} energy would leave {after:,.0f} of {cap:,} "
                        f"(below {self.config.refill_below:.0%}); flying")
            return
        button = self.ui.find("TravelHyperjump")
        if button is None:
            if self.hyperjump_tries == 1:
                self._side_panel(True)  # opens the travel panel; checked again on the next try
            else:
                self._debug("hyperjump: no Hyperjump button in the travel panel; flying")
            return
        energy = world.energy
        self._click_widget(button)
        arrived = self._wait(lambda w: not w.travelling, 15, "hyperjump")
        if arrived is None:
            self._log("warning", "Hyperjump clicked, but the trip went on; flying")
            return
        used = energy - (arrived.energy if arrived.energy is not None else energy)
        self._log("info", f"Hyperjump: {left:.0f} s of flight skipped for {used:,} energy (estimated {cost:,.0f})")

    def _starmap(self, world):
        if self.config.mode == "fly" and self.destination is None:
            self._setup_fly()
        if not self.bp_hangar_wanted:
            self._energy_trip_first(world, "on the starmap")  # a start on the starmap skips the orbit step
        gate_system = self._system_of(world.current_planet) if self._other_system(world) else None
        if gate_system:
            # Another system: fly to this system's gate ("<System>Gate"; a "<System>Starbase" entry only if no
            # Gate entry is listed, as in Gemini).
            self.status = f"Choosing the {gate_system} gate"
            if self._starmap_pick(lambda name: self._is_gate_name(name, gate_system, starbase_ok=False)):
                return
            if self._starmap_pick(lambda name: self._is_gate_name(name, gate_system, starbase_ok=True)):
                self.gate_starbases.add(gate_system)  # no Gate entry: the starbase is the gate here
                _save_state({"gate_starbases": sorted(self.gate_starbases)})
                return
            raise StopBot(f"no star gate of {gate_system} found in the destination list")
        self.status = "Choosing the destination"
        target = self.bp_hangar_target
        if self.bp_hangar_wanted and target:
            if self._starmap_pick(lambda name: self._is_home(name, orbit=True)):
                return  # travelling (picking again here opened the map mid-travel: "Ob not found", 2026-11-17 01:40)
            # A hangar candidate this pilot cannot travel to (the game knows a "Tau Ceti Starbase", the Tau Ceti
            # starmap has none): learned as no hangar, the next candidate is chosen.
            self._log("info", f"{target} is not in the destination list; trying the next hangar")
            zone = next((z for z in self._zone_ids()
                         if _same_place(z, target)), None)
            self._learn_hangar(zone or target, False)
            self.bp_hangar_target = None
            self._choose_hangar(self._location(world) or world.current_planet,
                                self._system_of(self._location(world) or world.current_planet), None)
            return
        if not self._starmap_pick(lambda name: self._is_home(name, orbit=True)):
            raise StopBot(f"{self._home_name()} not found in the destination list")

    def _starmap_pick(self, wanted):
        """Travel to the first destination `wanted` accepts (it takes a display name or a zone id). The destination
        list (Space) is read from memory (ExploreLocationList: "<prefix>ExploreItemName" captions, every row at once,
        scrolled out or not); a row is clicked by its own "...ExploreItemButton", the choice confirmed by the selected
        target's zone id, then TravelPlanet. False if no row is wanted (the list is left open for the next try);
        StopBot when a step's widget does not show or a click has no effect."""
        view = self.ui.find("ExploreLocationList")
        if view is None:
            self._side_panel(True)
            view = self._ui_wait(lambda: self.ui.find("ExploreLocationList"))
        if view is None:
            raise self._ui_fail("the starmap's destination list did not open")
        # The rows and their captions are filled a moment after the list shows (2026-12-14 21:48: read at once, no
        # rows; 22:00 the gate list's rows had no captions yet). An empty caption would read as "not in the list".
        def filled():
            rows = self.ui.rows(view, "ExploreItemName")
            return rows if rows and all(n.caption for n in rows) else None
        names = self._ui_wait(filled) or self.ui.rows(view, "ExploreItemName")
        if not names:
            raise self._ui_fail("the starmap's destination list stayed empty")
        self._debug(f"starmap destinations: {', '.join(n.caption for n in names)}")
        for name in names:
            if not wanted(name.caption):
                continue
            button = self._scroll_into_view(
                view, lambda: self.ui.sibling(name, "ExploreItemName", "ExploreItemButton"))
            if button is None:
                raise self._ui_fail(f"the starmap row '{name.caption}' could not be brought into view")
            self._click_widget(button)
            chosen = self._wait(lambda w: w.selected_target is not None and wanted(w.selected_target.name), 3,
                                "destination")
            if chosen is None:  # a UI failure, not "not in the list" (that marked Terasa unreachable, 21:41)
                raise self._ui_fail(f"the starmap row '{name.caption}' did not select it")
            self.travel_to = chosen.selected_target.name
            travel = self._ui_wait(lambda: self.ui.find("TravelPlanet"))
            if travel is None:
                raise self._ui_fail("no Travel button for the destination")
            self._click_widget(travel)
            if self._wait(lambda w: w.travelling or w.zone != "starmap", 10, "travel"):
                return True
            raise StopBot("the Travel button had no effect")
        return False

