"""The game's message toasts above the action bar ("Click To Rescue", "Check out the news", ...), read-only.

Found 2026-11-27 (decompiled client class_921 "atp", class_1103 "aoh", class_1035 "apo"; names checked with javap in the
live jar):
- The game screen (atp, see chat.game_screen) holds the toast manager in bHF (aoh). Its ArrayList bak holds the toasts
  shown, bottom first.
- Each toast (apo) keeps its original text key in bsl ("$player.dead.openmenu" for the rescue toast; the shown text
  changes with the countdown) and its widget name prefix in bsk ("<n>#gamemessage#"). The client registers the toast's
  click on "<prefix>GameMessagePanel" (class_1103), whose place on screen game/ui.py reads; a second toast ("check out
  the news") moves the rescue toast up (user, 2026-11-27).
"""
from ..mem import java
from .chat import game_screen

RESCUE_KEY = "$player.dead.openmenu"


def shown(jvm):
    """[{"key", "prefix"}] of the toasts on screen, bottom first; [] without a game screen."""
    screen = game_screen(jvm)
    manager = jvm.get(screen, "bHF") if screen else 0
    if not manager:
        return []
    out = []
    for toast in java.array_list(jvm, jvm.get(manager, "bak")):
        if toast:
            out.append({"key": _text(jvm, jvm.get(toast, "bsl")), "prefix": _text(jvm, jvm.get(toast, "bsk"))})
    return out


def queued(jvm):
    """Text keys of the toasts waiting to be shown (aoh.baj), oldest first; [] without a game screen. The client
    shows one of them every 2 s at most (class_1103.method_6040, timer baq), so after a burst of messages the rescue
    toast can wait there a while (2026-12-19 08:29: not on screen for 25 s after the death, the game restarted)."""
    screen = game_screen(jvm)
    manager = jvm.get(screen, "bHF") if screen else 0
    if not manager:
        return []
    return [_text(jvm, jvm.get(t, "bsl")) for t in java.array_list(jvm, jvm.get(manager, "baj")) if t]


def rescue_queued(jvm):
    return RESCUE_KEY in queued(jvm)


def rescue_panel(jvm, ui):
    """The rescue toast's clickable panel (a game/ui.py Widget), or None while it is not shown."""
    toast = next((t for t in shown(jvm) if t["key"] == RESCUE_KEY and t["prefix"]), None)
    return ui.find(toast["prefix"] + "GameMessagePanel") if toast else None


def _text(jvm, value):
    return java.string(jvm, value) if isinstance(value, int) and value else value
