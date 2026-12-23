"""The game's own "Routine Server Maintenance" countdown, read from memory (read-only).

The HUD's list of running events (atp.bIc, class_1814, base list `dj`) holds one entry (ahk, class_1652) per event with
its `name` and `endTime`; the maintenance is the one named "serverRestart", whatever the game's language. endTime
(py.Xa, an AtomicLong) is on the client's clock, which is System.currentTimeMillis (pw.WU), so it compares with
time.time(). The time shown on screen can lag it by over a minute (98 s on 2026-12-19), so it is not used.
"""
from ..mem import java
from .chat import game_screen

RESTART = "serverRestart"


def restart_time(jvm):
    """When the server goes down for the announced maintenance (time.time() seconds); None when none is announced.
    Raises LookupError while the game shows no HUD to read it from (hangar, zone change). Call inside
    jvm.consistent()."""
    screen = game_screen(jvm)
    panel = jvm.get(screen, "bIc") if screen else 0
    if not panel:
        raise LookupError("no event list (no game screen)")
    for entry in java.array_list(jvm, jvm.get(panel, "dj")):
        if entry and java.string(jvm, jvm.get(entry, "name")) == RESTART:
            end = jvm.get(entry, "endTime")
            stamp = jvm.get(jvm.get(end, "Xa"), "value") if end else 0
            if stamp and stamp > 0:
                return stamp / 1000.0
    return None
