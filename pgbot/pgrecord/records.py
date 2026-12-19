"""What is recorded from the game, once each (store.py does the storing; user, 2026-11-22).

Fills what the wiki lacks (enemy stats per level, item properties, where enemies and drops appear). Every record holds
all memory properties of the thing at first sight, named where the client's string literals name them
(prop_names.json, tools/analysis/build_prop_names.py), else "#<hash>". Other players are never recorded.

Kinds and keys:
- enemy:       (desc, level, rare, ancient)           stats and all properties (is_enemy: aliens, Tau Ceti humans)
- enemy_place: (planet, desc, level, cell x, cell y)  where it was seen (PLACE_CELL grid)
- npc:         (planet, desc)                         other non-player units: colonials, miners, story NPCs
- drop:        (planet, item name or desc)            a loot or blueprint drop lying on the planet
- item:        desc                                   the ship's equipment, all properties
- ship:        (ship type, level)                     the player's ship
- planet:      planet                                 zone data

Cost: one scan per SCAN_S at most; known keys are set lookups; properties are decoded only for new keys.
"""
import json
import math
import os
import pathlib
import time

from .mem import java
from .store import Recorder

FOLDER = pathlib.Path(os.environ.get("LOCALAPPDATA", ".")) / "pgbot" / "records"
SCAN_S = 2.0
PLACE_CELL = 5000  # world units per enemy_place cell
# Unit fields that change all the time (left out; the properties keep the value at first sight).
UNIT_FIELDS = ("class_name", "marker", "name", "desc", "level", "faction", "max_hitpoints", "hostile",
               "aggression_range", "rare", "ancient", "mesh", "engine", "value", "item_template", "item_name")
# Hostile factions (preservation notes 13): 1 aliens, 8 Tau Ceti humans ($assassin, $sniper, ...). Others are NPCs:
# 2 colonials ($vega.mentor), 3 colonial guard ($vega.colonialguard, $vegakitchener; user, 2026-11-22), 7 miners.
ENEMY_FACTIONS = (1, 8)


def is_enemy(desc, faction, marker=None):
    """An enemy unit: "$alien.*" (Imperial units included, faction 4), a hostile faction, or an enemy map marker
    ("agressive_alien", "neutral_alien"; not "friendly_alien", which player devices carry)."""
    marker = marker or ""
    return ((desc or "").startswith("$alien.") or faction in ENEMY_FACTIONS
            or ("alien" in marker and "friendly" not in marker))
ITEM_FIELDS = ("slot", "class_name", "name", "desc", "cooldown", "warmup", "active_time", "range", "energy_cost",
               "hotkey", "on_enemy", "on_self", "on_item", "offensive", "template_id", "heal_rate", "power")

_NAMES = None


def prop_names():
    """{java hash: property name} from data/prop_names.json ({} if missing)."""
    global _NAMES
    if _NAMES is None:
        try:
            path = pathlib.Path(__file__).resolve().parent / "prop_names.json"
            _NAMES = {java.java_hash(n): n for n in json.loads(path.read_text(encoding="utf-8"))}
        except (OSError, ValueError):
            _NAMES = {}
    return _NAMES


def all_props(props):
    """Every property of a PropertyMap: name (or "#hash") -> value; objects other than strings and numbers as
    "<class name>". Base values that runtime changed are kept as "<name>@base"."""
    if props is None:
        return {}
    jvm, names, out = props._jvm, prop_names(), {}

    def value(oop):
        if not oop:
            return None
        v = java.unbox(jvm, oop)
        if isinstance(v, int) and not isinstance(v, bool) and v == oop:
            return f"<{jvm.class_name(oop)}>"  # an object, not a boxed number
        return v
    for key, oop in props._values.items():
        name = names.get(key, f"#{key}")
        try:
            out[name] = value(oop)
            base = props._base.get(key)
            if base and base != oop:
                out[name + "@base"] = value(base)
        except Exception as error:  # a torn read: keep what was read
            out[name] = f"<unreadable: {type(error).__name__}>"
    return out


def _fields(obj, names):
    return {n: getattr(obj, n, None) for n in names}


class GameRecords:
    """Feed it every world snapshot; it records what is new, at most every SCAN_S."""

    def __init__(self, folder=FOLDER, recorder=None):
        self.recorder = recorder or Recorder(folder)
        self.next_scan = 0.0
        # Records from before is_enemy (2026-11-22) filed NPCs as enemies: move them to "npc" once.
        self.recorder.move("enemy", "npc", lambda e: not is_enemy(
            e["info"].get("desc"), e["info"].get("faction"), e["info"].get("marker")),
            lambda e: (e["info"].get("planet"), e["info"].get("desc")))
        enemies = {key[0] for key in self.recorder._load("enemy") if isinstance(key, tuple) and key}
        self.recorder.move("enemy_place", "npc", lambda e: e["key"][1] not in enemies,
                           lambda e: (e["key"][0], e["key"][1]))  # an NPC's place: its npc record has one already

    def see(self, world):
        now = time.monotonic()
        if world is None or now < self.next_scan:
            return
        self.next_scan = now + SCAN_S
        rec, planet = self.recorder, world.current_planet
        if planet and world.is_planet:
            rec.record("planet", planet, lambda: {"zone": world.zone, "planet_map": world.planet_map,
                                                  "skybox": world.skybox, "has_minimap": world.has_minimap})
        if world.ship_type:
            rec.record("ship", (world.ship_type, world.ship_level), lambda: {
                "ship_class": world.ship_class, "max_hitpoints": world.max_hitpoints, "armor_level": world.armor_level,
                "items": [i.desc for i in world.items], "drones": [d.desc for d in world.drones]})
        for item in world.items:
            if item.desc:
                rec.record("item", item.desc, lambda item=item: dict(_fields(item, ITEM_FIELDS),
                                                                     props=all_props(item.props)))
        if not world.is_planet:
            return
        for unit in world.units:
            if unit.is_player or not unit.desc:
                continue  # other players: never recorded
            if unit.is_item:
                rec.record("drop", (planet, unit.item_name or unit.desc), lambda unit=unit: dict(
                    _fields(unit, UNIT_FIELDS), x=round(unit.x), y=round(unit.y), props=all_props(unit.props)))
                continue
            if not is_enemy(unit.desc, unit.faction, unit.marker):
                rec.record("npc", (planet, unit.desc), lambda unit=unit: dict(
                    _fields(unit, UNIT_FIELDS), x=round(unit.x), y=round(unit.y), props=all_props(unit.props)))
                continue
            rec.record("enemy", (unit.desc, unit.level, unit.rare, unit.ancient), lambda unit=unit: dict(
                _fields(unit, UNIT_FIELDS), planet=planet, props=all_props(unit.props)))
            if planet and not math.isnan(unit.x):
                cell = (round(unit.x / PLACE_CELL), round(unit.y / PLACE_CELL))
                rec.record("enemy_place", (planet, unit.desc, unit.level) + cell,
                           lambda unit=unit: {"x": round(unit.x), "y": round(unit.y), "name": unit.name})

    def close(self):
        self.recorder.close()
