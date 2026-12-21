"""Replacements for the PC-only parts of the bot, applied in place before the bot starts (see __init__.py)."""
import itertools
import os
import time

import cv2

from pgbot.input.real import under_wine

GAMESCOPECTL = os.environ.get("PGBOT_GAMESCOPECTL") or "/usr/games/gamescopectl"
SHOT_DIR_UNIX = "/tmp"
SHOT_DIR_WIN = "Z:\\tmp"
SHOT_TIMEOUT_S = 5.0
_counter = itertools.count()


# Screenshots ----------------------------------------------------------------------------------------------------

def capture(hwnd):
    """BGR image of the game, or None. gamescope's screenshot shows the game (the bot's own window is hidden), at
    the game's client size. Wine runs the Linux program, but gives back no valid process handle: subprocess.Popen
    failed on it (with redirected output at once, otherwise when cleaning up), so os.spawnv starts it and the file is
    waited for instead of the process (about 0.3-0.6 s)."""
    name = f"pgbot-shot-{os.getpid()}-{next(_counter)}.png"
    unix, win = f"{SHOT_DIR_UNIX}/{name}", f"{SHOT_DIR_WIN}\\{name}"
    try:
        os.spawnv(os.P_NOWAIT, GAMESCOPECTL, ["gamescopectl", "screenshot", unix])
    except OSError:
        return None
    started = time.monotonic()
    image = None
    while time.monotonic() - started < SHOT_TIMEOUT_S:
        if os.path.exists(win):
            time.sleep(0.15)  # being written
            image = cv2.imread(win)
            if image is not None:
                break
        time.sleep(0.05)
    try:
        os.remove(win)
    except OSError:
        pass
    return image


# PC-only parts --------------------------------------------------------------------------------------------------

class NoDesktops:
    """Stands in for pgbot.input.vdesktop.VirtualDesktops: no virtual desktops under Wine."""

    def is_on_current(self, hwnd):
        return False


def _no_desktop_mode(self):
    return None, None  # GameStarter: the game opens where it is (gamescope's display)


def apply():
    """Swap the replacements into the already imported bot modules. Raises if not under Wine."""
    if not under_wine():
        raise RuntimeError("pgbot_server is only for the bot under Wine")
    from pgbot.input import capture as capture_module
    from pgbot.bot import actions, chatsend, core, drones, gamestart
    capture_module.capture = capture
    for module in (actions, chatsend, drones, gamestart):
        module.capture = capture
    core.VirtualDesktops = NoDesktops
    gamestart.GameStarter._desktop_mode = _no_desktop_mode
