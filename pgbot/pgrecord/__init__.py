"""pgrecord: a drop-in Pirate Galaxy data recorder (user, 2026-11-22).

Copy this folder into any project (Windows, Python 3.10+, standard library only) and start it:

    import pgrecord
    pgrecord.start()          # finds the running game, records in a background thread
    ...
    pgrecord.stop()           # optional; also done at exit

It attaches to the game client read-only from its own thread, reads a snapshot every few seconds and records every
enemy type and level (with all its memory properties), where enemies are seen, drops, the ship's items, the ship and
the planet, each once (records.py). Files: one JSON Lines file per kind in `folder` (default
%LOCALAPPDATA%\\pgbot\\records). It never writes to the game, never sends input, and never records other players.

A program that already reads snapshots itself (like pgbot) can skip the thread and feed them in:
GameRecords().see(world). The parts: mem/ (read-only JVM memory access), state.py (snapshot reader), store.py (the
generic record-once store, usable on its own for anything), records.py (what to record from a snapshot).
"""
import threading
import time

from .records import FOLDER, GameRecords
from .store import Recorder

__all__ = ["start", "stop", "running", "Recorder", "GameRecords"]

GAME_EXE = "javaw.exe"
RETRY_S = 15.0  # no game yet, or it went away: look again this often

_thread = None
_stop = threading.Event()
_records = None


def start(folder=FOLDER, scan_s=2.0, pid=None, log=None):
    """Start recording in the background (once; later calls do nothing). pid: the game's process id, else the first
    game client found (and found again after a game restart). log: a function taking a text line, for status lines.
    Returns the GameRecords in use (its .recorder has seen(), count(), entries())."""
    global _thread, _records
    if _thread is not None and _thread.is_alive():
        return _records
    _stop.clear()
    _records = GameRecords(folder)
    _records.scan_s = scan_s
    _thread = threading.Thread(target=_run, args=(_records, scan_s, pid, log or (lambda text: None)),
                               name="pgrecord", daemon=True)
    _thread.start()
    return _records


def stop():
    """Stop the thread and write what is pending."""
    _stop.set()
    if _thread is not None:
        _thread.join(timeout=10)
    if _records is not None:
        _records.close()


def running():
    return _thread is not None and _thread.is_alive()


def _attach(pid):
    """(Process, GameReader) of the game, or None. Without a pid: the first javaw.exe that reads as the game."""
    from .mem.jvm import JVM
    from .mem.process import Process, find_pids
    from .state import GameReader
    for candidate in ([pid] if pid else find_pids(GAME_EXE)):
        process = None
        try:
            process = Process(candidate)
            reader = GameReader(JVM(process))
            reader.read()
            return process, reader
        except Exception:
            if process is not None:
                try:
                    process.close()
                except Exception:
                    pass
    return None


def _run(records, scan_s, pid, log):
    attached, failures = None, 0
    while not _stop.is_set():
        if attached is None:
            try:
                attached = _attach(pid)
            except Exception as error:
                log(f"pgrecord: {type(error).__name__}: {error}")
            if attached is None:
                _stop.wait(RETRY_S)
                continue
            log("pgrecord: recording")
        started = time.monotonic()
        try:
            records.next_scan = 0.0  # this thread sets the pace
            records.see(attached[1].read())
            failures = 0
        except Exception:
            failures += 1
            if failures >= 5:  # the game closed or restarted: attach again
                try:
                    attached[0].close()
                except Exception:
                    pass
                attached, failures = None, 0
                log("pgrecord: game lost, looking again")
        _stop.wait(max(0.5, scan_s - (time.monotonic() - started)))
    if attached is not None:
        try:
            attached[0].close()
        except Exception:
            pass
