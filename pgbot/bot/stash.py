"""Stash Finder mode: hunt Santa's hidden stashes with the A036 Locator Drone (winter event).

A mixin of Bot (core.py): its methods use the bot's state and each other's methods.

Recorded 2026-12-17 (the user's run on Aurora, tools/record_play.py): the active drone scans every Drone.scan_s seconds
(by its level) and reports in the message log. On the stash's planet "Distance to target: 4.668" is the ship's distance
in units of 10 world units, rounded down (46,682 -> 4.668). Within 500 such units it says "Target found at coordinates
47 / 29!" (percent of the map) and the stash appears: unit class rj, "$christmas2012.stash", 40 HP, harmless. Shot down
it drops its loot; the next scan reports the next stash.
Always on Aurora with the current ship (user, 2026-12-17): the drone picks the planet by the ship it is equipped to, and
players equip it to a Vega ship. A ship of another level gets another planet named ("Target located on the surface of
planet %1."); the bot then stops."""
import math
import re
import time

import numpy as np

from ..data import myzen
from ..game import assets, messages
from .constants import *  # noqa: F401,F403
from .util import _is_orb, _same_place

TO_PLANET = re.compile(r"^Target located on the surface of planet (.+?)\.?$")
DISTANCE = re.compile(r"^Distance to target: ([\d.,]+)")
FOUND = re.compile(r"^Target found at coordinates (-?[\d.,]+) / (-?[\d.,]+)")
NO_TARGET = re.compile(r"^No target found matching")


def parse(text):
    """A drone message as ("planet", name), ("distance", world units), ("found", (x, y)) or ("none", None); None for
    any other message."""
    match = TO_PLANET.match(text)
    if match:
        return "planet", match.group(1).strip()
    match = DISTANCE.match(text)
    if match:
        return "distance", int(re.sub(r"\D", "", match.group(1))) * STASH_UNIT
    match = FOUND.match(text)
    if match:
        x, y = (int(re.sub(r"[^\d-]", "", value)) * assets.MAP_SPAN / 100 - assets.MAP_OFFSET
                for value in match.groups())
        return "found", (x, y)
    return ("none", None) if NO_TARGET.match(text) else None


class StashSearch:
    """Where the current stash can be: the open ground that fits every distance reading. One reading leaves a ring,
    two leave two spots, a third from another direction one."""

    def __init__(self):
        self.ground = None    # (planet map, open cells reachable for the ship as an n x 2 array)
        self.reset()

    def reset(self):
        self.readings = []    # (x, y, distance, error)
        self.found = None     # the drone's own coordinates
        self.target = None    # where to fly now
        self.unreachable = []  # targets given up for this stash

    def set_ground(self, planet_map, nav, ship):
        if self.ground is None or self.ground[0] != planet_map:
            cells = nav.reachable(ship, math.inf)
            self.ground = planet_map, np.array([nav.to_world(cell) for cell in cells]).reshape(-1, 2)

    def add(self, x, y, distance, error):
        """A distance reading taken at (x, y), known to +-error. One that does not fit the earlier ones is about
        another stash: it starts the search afresh."""
        if self.found is not None and abs(math.dist((x, y), self.found) - distance) > error + STASH_FOUND_ERROR:
            self.reset()
        self.readings = (self.readings + [(x, y, distance, error)])[-STASH_READINGS_MAX:]
        if not self._fitting().any() and len(self.readings) > 1:
            self.reset()
            self.readings = [(x, y, distance, error)]
        self.choose(x, y)

    def set_found(self, spot):
        self.found = self.target = spot

    def choose(self, x, y):
        """Set the target: the nearest place that fits (with a pull to the map's middle, which picks the side of a
        first ring), or the middle of the places around it."""
        if self.found is not None:
            return
        if not self.readings:
            self.target = None
            return
        points, fits = self.ground[1], self._fitting()
        if not fits.any():  # the stash lies off the ground the ship can reach: the closest match
            fits = self._misfit() <= self._misfit().min() if len(points) else fits
        for ux, uy in self.unreachable:
            fits = fits & (np.hypot(points[:, 0] - ux, points[:, 1] - uy) > STASH_SPOT)
        if not fits.any():
            self.target = None
            return
        places = points[fits]
        order = np.hypot(places[:, 0] - x, places[:, 1] - y) + STASH_MIDDLE_PULL * np.hypot(places[:, 0], places[:, 1])
        best = places[order.argmin()]
        near = places[np.hypot(places[:, 0] - best[0], places[:, 1] - best[1]) < STASH_SPOT]
        self.target = float(near[:, 0].mean()), float(near[:, 1].mean())

    def give_up_target(self, x, y):
        """The target cannot be reached: the next place that fits. False when none is left."""
        if self.target is not None:
            self.unreachable.append(self.target)
        self.found = None
        self.choose(x, y)
        return self.target is not None

    def run_spot(self, here, enemies):
        """Open ground STASH_RUN away from `here`, as far from the enemies (and the way past them) as it gets."""
        points = self.ground[1]
        away = np.hypot(points[:, 0] - here[0], points[:, 1] - here[1])
        points = points[(away > STASH_RUN[0]) & (away < STASH_RUN[1])][::7]
        if not len(points) or not enemies:
            return None
        clear = np.full(len(points), math.inf)
        for share in (0.3, 0.6, 1.0):  # along the straight way there
            x, y = here[0] + (points[:, 0] - here[0]) * share, here[1] + (points[:, 1] - here[1]) * share
            for ex, ey in enemies:
                clear = np.minimum(clear, np.hypot(x - ex, y - ey))
        return tuple(float(v) for v in points[clear.argmax()])

    def _misfit(self):
        """Per open cell, how far the worst reading is off, beyond its error."""
        points = self.ground[1]
        worst = np.full(len(points), -math.inf)
        for x, y, distance, error in self.readings:
            off = np.abs(np.hypot(points[:, 0] - x, points[:, 1] - y) - distance) - error - STASH_CELL_ERROR
            worst = np.maximum(worst, off)
        return worst

    def _fitting(self):
        return self._misfit() <= 0


class StashMixin:
    def _setup_stash(self):
        """Mode start: nothing but the stash is hunted (attackers and aggressive enemies close by are still fought, as
        in the seek modes)."""
        self.seek = {"names": [assets.display_name(STASH_DESC)], "levels": None}
        self.destination = self._stash_planet()

    def _stash_planet(self):
        """The planet chosen for Stash Finder (the Planet box it shares with Fly to Planet; user, 2026-12-19), or
        Aurora, where the stashes of a Vega ship are."""
        info = myzen.planet_info(self.config.fly_planet.strip()) if self.config.fly_planet.strip() else None
        return info["label"] if info else STASH_PLANET

    @staticmethod
    def _locator(world):
        return next((d for d in world.drones if d.desc == LOCATOR_DRONE), None)

    def _stash_tick(self, world):
        """Every tick in Stash Finder mode, in any zone: the drone's new messages, and whether the stash is gone."""
        self._stash_messages(world)
        if world.zone != "planet":
            return
        for unit in world.units:
            if unit.desc == STASH_DESC and (unit.exploded or unit.hitpoints == 0) \
                    and unit.unit_id not in self.stash_done:
                self.stash_done.add(unit.unit_id)
                self.stash_search.reset()
                self.stash_lost = 0
                self.stash_site = unit.x, unit.y, time.monotonic()
                self._log("info", f"Stash destroyed at ({unit.x:.0f}, {unit.y:.0f}); {len(self.stash_done)} this run")
        if self._locator(world) is None and time.monotonic() - self.zone_since > self.config.settle_s:
            self._stash_stop("the A036 Locator Drone is not equipped on this ship")

    def _stash_stop(self, why):
        """Stash Finder cannot go on: to orbit and stop there (never left standing on a planet)."""
        if not self.stop_in_orbit:
            self._log("error", f"Stash Finder: {why}; going to orbit to stop")
            self.stop_in_orbit = True

    def _stash_died(self):
        """Every death drops cryonite and a stash earns little: stop after the set number of them (user, 2026-12-17)."""
        if self.config.mode != "stash":
            return
        self.stash_died += 1
        self._log("info", f"Stash Finder: death {self.stash_died}, {len(self.stash_done)} stash(es) destroyed this run")
        if self.config.stash_deaths and self.stash_died >= self.config.stash_deaths:
            self._stash_stop(f"{self.stash_died} death(s) (Settings: stop after deaths)")

    def _stash_messages(self, world):
        now = time.monotonic()
        before = self.stash_position
        self.stash_position = (world.x, world.y) if world.zone == "planet" and world.x is not None else None
        try:
            texts = self.jvm.consistent(lambda: messages.read_log(self.jvm))
        except Exception as error:
            self._debug(f"stash: message log not read ({type(error).__name__}: {error})")
            return
        if self.stash_watcher is None:
            self.stash_watcher = messages.MessageWatcher()  # its first read only notes the old messages
        for kind, value in filter(None, (parse(m.text) for m in self.stash_watcher.new_messages(texts))):
            self.stash_heard, self.locator_restarts = now, 0
            if kind == "planet":
                planet = self._stash_planet()
                if not _same_place(value, planet):
                    self._stash_stop(f"the drone points to {value}, not {planet}: choose {value} as the planet, or "
                                     f"the ship whose stashes are on {planet}")
            elif kind == "none":
                self._stash_stop("the drone finds no stash for this ship")
            elif world.zone == "planet" and world.x is not None and self._stash_ground(world):
                if kind == "found":
                    self._debug(f"stash: the drone found it near ({value[0]:.0f}, {value[1]:.0f})")
                    self.stash_search.set_found(value)
                    continue
                # Read somewhere between the last tick and this one, on the move.
                x, y = world.x, world.y
                if before is not None:
                    x, y = (x + before[0]) / 2, (y + before[1]) / 2
                self.stash_search.add(x, y, value, math.dist((x, y), (world.x, world.y)))
                target = self.stash_search.target
                self._debug(f"stash: {value} away from ({x:.0f}, {y:.0f}), reading {len(self.stash_search.readings)}"
                            + (f"; flying to ({target[0]:.0f}, {target[1]:.0f})" if target else ""))

    def _stash_ground(self, world):
        nav = self._nav(world)
        if nav is None:
            self._stash_stop("this planet has no terrain map")
            return False
        self.stash_search.set_ground(world.planet_map, nav, (world.x, world.y))
        return True

    def _stash_dash(self, world, enemies, hull, repair, blaster, collector):
        """The way real players do it (user, 2026-12-17): tunnel to the stash, outrun enemies with speed and the
        afterburner, shoot them only on the move (blaster only: the stun charge did not take in flight, and each press
        cost a shot). Turning back to fight two Avengers 4,800 behind brought two more and
        killed the ship from 100% hull in 18 s. False when there is nowhere to fly: then the ordinary farm tick fights
        off what attacks and _stash_roam waits for the next scan."""
        now = time.monotonic()
        search = self.stash_search
        stash = min((u for u in world.units if u.desc == STASH_DESC and not u.exploded and (u.hitpoints or 0) > 0
                     and self.ignored.get(u.unit_id, 0) <= now), key=lambda u: u.distance, default=None)
        attackers = [u for u in enemies if self._attacking(world, u)]
        loot = self._stash_loot(world, now, len(attackers)) if collector else None
        goal = self._stash_goal(world, now, attackers)
        if stash is None and loot is None and goal is None:
            return False
        self.retreating = False
        pursued = bool(attackers) or any(
            u.distance < (self.config.danger_radius if self._is_danger_name(u) else self._aggro_reach(u, margin=False))
            for u in self._enemy_units(world))
        # A Custodian that caught the ship holds it with its stun: it goes first (2026-12-17 20:09: 133 units in 8 s,
        # the shots spread over three enemies).
        targets = [u for u in attackers if self._is_danger_name(u) and u.distance <= self.weapon_range] or attackers
        if hull < STASH_HEAL_BELOW and not pursued and now - self.last_hit > STASH_CALM_S \
                and repair is not None and not repair.ready and not repair.is_active:
            self.status = f"Waiting for repair ({hull * 100:.0f}% hull)"
            self.target_id = None
            return True
        if pursued and not self.repair_wanted:
            left = (loot or stash).distance if loot or stash else math.dist((world.x, world.y), goal)
            afterburner = next((i for i in world.items if i.desc and "afterburner" in i.desc), None)
            boosted = left > STASH_BOOST_MIN and afterburner is not None and afterburner.ready \
                and not afterburner.is_active and self._skill(afterburner)
            if not boosted:
                self._defend(world)
        if loot is not None:
            self.target_id = None
            self._collect(world, loot, collector, "Collecting the stash's loot", gold=True)
        elif stash is not None:
            self._shoot_stash(world, stash, blaster)
        elif goal != search.target:
            self.target_id = None
            self.status = "Outrunning enemies until the next scan" if attackers else "Waiting for the stash's loot"
            if not self._move_toward(world, *goal, STASH_LABEL):
                self.stash_run_to = None
            self._shoot_back(world, targets, blaster, [])
        else:
            self.target_id = None
            self.status = "Flying to the stash"
            if not self._move_toward(world, *search.target, STASH_LABEL) \
                    and not search.give_up_target(world.x, world.y):
                # No place left (or the way was blocked too long): the same places again, a few times.
                self.stash_lost += 1
                self._debug(f"stash: no reachable place fits the readings ({self.stash_lost})")
                search.unreachable.clear()
                search.choose(world.x, world.y)
                if self.stash_lost >= STASH_LOST_MAX:
                    self._stash_stop("the stash cannot be reached from this part of the planet")
            self._shoot_back(world, targets, blaster, [])
        return True

    def _danger_zones(self, world, exclude=()):
        """The "Dangerous enemies" in view (Settings) with their keep-away distance, for routes (user, 2026-12-17: died
        to a listed Custodian Commander)."""
        return [(u.x, u.y, self.config.danger_radius) for u in self._enemy_units(world)
                if u.unit_id not in exclude and self._is_danger_name(u)]

    def _stash_route(self, nav, start, goal, marks, zones):
        """The direct way, or the way around the dangerous enemies on it unless that is much longer (they roam, and a
        detour of minutes meets more of them)."""
        direct = nav.path(start, goal, marks) or nav.path(start, goal)
        if direct is None or not zones or not self._zones_crossed(direct, zones):
            return direct
        around = nav.path(start, goal, marks, zones) or nav.path(start, goal, (), zones)

        def length(route):
            return sum(math.dist(a, b) for a, b in zip(route, route[1:]))
        if around is not None and length(around) <= length(direct) * STASH_DETOUR_SHARE + STASH_DETOUR:
            return around
        return direct

    def _stash_goal(self, world, now, attackers):
        """Where to fly now, without a stash or its loot in view: the searched spot; right after a kill the place it
        stood (the loot shows a second later); chased while waiting for a scan, a far spot away from enemies. Standing
        to fight there killed the ship from 100% (2026-12-17 19:55). None: nowhere, wait."""
        here, search = (world.x, world.y), self.stash_search
        if search.target is not None and math.dist(here, search.target) > STASH_ARRIVED:
            self.stash_run_to = None
            return search.target
        if self.stash_site is not None and now - self.stash_site[2] < STASH_DROP_S \
                and math.dist(here, self.stash_site[:2]) > STASH_CLOSE:
            return self.stash_site[:2]
        if not attackers or search.ground is None or search.ground[0] != world.planet_map:
            self.stash_run_to = None
            return None
        if self.stash_run_to is None or math.dist(here, self.stash_run_to) < STASH_ARRIVED:
            self.stash_run_to = search.run_spot(here, [(u.x, u.y) for u in self._enemy_units(world)])
        return self.stash_run_to

    def _shoot_stash(self, world, stash, blaster):
        """Shoot the stash while flying up to it, whatever attacks."""
        self.status = "Shooting the stash"
        self.target_id = stash.unit_id
        if stash.distance > STASH_CLOSE:
            # To a point in front of it: a click on the stash itself is no move click (game/pointer.py).
            share = STASH_FRONT / stash.distance
            spot = stash.x + (world.x - stash.x) * share, stash.y + (world.y - stash.y) * share
            if not self._move_toward(world, *spot, STASH_LABEL):
                self.ignored[stash.unit_id] = time.monotonic() + 60
                return
        if blaster is None or stash.distance > (blaster.range or 3000) * 0.95:
            return
        selected = world.selected_target
        if selected is None or selected.unit_id != stash.unit_id:
            self._select(world, stash, button="right", move_if_hidden=False)
        else:
            self._fire(world, stash, blaster, [])

    def _stash_heal(self, world, hull):
        """On a stash trip the repair goes early once several enemies shoot: it heals over 16 s (about 12% a second on
        the L10 Vega ship). Pressed at 51% with six Marauders on the ship it came too late (2026-12-17 20:40:49)."""
        return self.config.mode == "stash" and hull < STASH_REPAIR_BELOW and sum(
            1 for u in world.units if self._attacking(world, u)) >= STASH_REPAIR_ATTACKERS

    def _stash_loot(self, world, now, attackers):
        """The nearest drop of the stash destroyed last, or None. A completed blueprint (only a little energy) is left
        when enemies are on the ship: it stayed 5 s for one with six of them and died (2026-12-17 20:40:49)."""
        if self.stash_site is None or now - self.stash_site[2] > STASH_LOOT_S:
            return None
        return min((u for u in world.units if u.is_item and not _is_orb(u)
                    and math.dist((u.x, u.y), self.stash_site[:2]) < STASH_LOOT_RADIUS
                    and (round(u.x), round(u.y)) not in self.ignored
                    and not (attackers and self._completed_blueprint(u))), key=lambda u: u.distance, default=None)

    def _stash_roam(self, world):
        """At the place that fits best, or none known yet: wait for the next scan."""
        now = time.monotonic()
        search = self.stash_search
        if self.stash_site is not None and now - self.stash_site[2] > STASH_DROP_S:
            near = [f"{assets.display_name(u.desc or u.name)} {math.dist((u.x, u.y), self.stash_site[:2]):.0f} away"
                    for u in world.units if u.is_item and not _is_orb(u)]
            self._debug(f"stash: nothing (left) to collect there; other drops in view: {', '.join(near) or 'none'}")
            self.stash_site = None
        locator = self._locator(world)
        if locator is None:
            return  # _stash_tick stops the run
        if locator.charge <= 0:
            # Empty, it finds nothing: recharged like the other drones (_recharge_drones), which needs energy first.
            self.status = "Waiting for the Locator Drone's recharge"
            needed = self.config.drone_recharge_min_energy * (world.energy_cap or 1) \
                + locator.recharge_cost(world.rank_raw)
            if (world.energy or 0) < needed:
                self.refilling = True
            return
        heard = max(self.stash_heard, self.zone_since,
                    self.drone_toggled_at.get(locator.index, -math.inf))
        if locator.active and now - heard > STASH_SILENT_SCANS * locator.scan_s:
            if self.locator_restarts >= STASH_RESTARTS_MAX:
                self._stash_stop("the Locator Drone reports nothing")
                return
            self.locator_restarts += 1
            self._debug(f"stash: no drone report for {now - heard:.0f} s; switching the drone off and on")
            search.reset()
            self._toggle_drone(world, locator, False)  # _manage_drones turns it on again
            return
        self.status = f"Waiting for the Locator Drone's scan (every {locator.scan_s:.0f} s)"
