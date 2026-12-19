"""What the game has under the mouse pointer in the 3D view, read from memory.

Client (class_358, com/splitscreen/pirategalaxy/client/tools/try; checked 2026-12-17): the tool keeps the unit the pointer
was last over (field aLH) for another 430 ms after the pointer left it, and its click handlers use that unit, not the
place clicked. A left click while one is remembered selects it and FOLLOWs it (flies up to ~100 units plus twice both
radii); the fly-to-ground handler (class_775, axp) does nothing then. A right click selects it; with no unit remembered a
right click flies to the ground there, like a left one."""
from ..mem import java

APP_CLASS = "com/splitscreen/client/core/if"
PLANET_SCREEN = "com/splitscreen/axp"
REMEMBER_S = 0.43  # how long the game still takes the pointer to be over a unit it left


def unit_under(jvm):
    """Address of the unit the game takes to be under the pointer, 0 for none; None if it cannot be read (not on a
    planet, another client build)."""
    try:
        screen = jvm.get(jvm.get(jvm.get_static(APP_CLASS, "private"), "b"), "sQ")
        if not screen or jvm.class_name(screen) != PLANET_SCREEN:
            return None
        return jvm.get(jvm.get(screen, "cMW"), "aLH")
    except Exception:
        return None


def click_mode(jvm):
    """The tool's mode by name ("FOLLOW" while the ship follows the selected unit), None if it cannot be read."""
    try:
        screen = jvm.get(jvm.get(jvm.get_static(APP_CLASS, "private"), "b"), "sQ")
        return java.string(jvm, jvm.get(jvm.get(jvm.get(screen, "cMW"), "cSa"), "name"))
    except Exception:
        return None


def unit_id(jvm, unit):
    """The id (Unit.unit_id) of a unit address from unit_under, None if it cannot be read."""
    try:
        return jvm.get(unit, "aae")
    except Exception:
        return None
