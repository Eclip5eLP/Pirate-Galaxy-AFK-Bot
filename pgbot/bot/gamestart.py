"""Start the game and log in (docs/ROADMAP.md 8), so the bot can run when the game is not open or has crashed.

Steps, each checked in memory before the next (the login screens are game windows read by game/ui.py):
1. Run Launcher.exe from the game folder (the official launcher; it updates files if needed, then starts the client).
2. Put its windows on virtual desktop 2: moved there as they appear (Windows' internal desktop interface, the user's
   view never changes); if that interface does not work on this Windows build, the user's view is switched to
   desktop 2 for the start (Win+Ctrl+Right) and back once the game window is open. One desktop only: the game opens
   where the user is.
3. Login screen: click Login (LoginWindow -> "login"; the game remembers the account: "Remember me"; nothing is
   typed, no password is stored by the bot). A fresh game process shows the login form directly; every later login
   of the same process (after being logged out, e.g. by a login elsewhere) shows the LOGIN / REGISTER / EXIT menu
   first (client class_777: static flag field_2380; MainMenuWindow, LOGIN is "ContinueButton").
4. Select Pilot: click the pilot in the row set in Settings (1 = top): PilotSelectionWindow's
   "<prefix>PilotSelectionItemButton" rows in list order. "Create new pilot" is another layout
   (PilotSelectionCreateNewButton), so it is never counted as a pilot row.
5. Wait until memory shows the ship in the world.
Clicks are posted to the game window (background input), like all of the bot's input.
"""
import subprocess
import time

from ..game import location
from ..game.ui import Ui
from ..input import vdesktop_move
from ..input.real import game_input
from ..input.window import windows_of
from ..mem.jvm import JVM
from ..mem.process import Process

TARGET_DESKTOP = 1           # desktop 2
LAUNCH_TIMEOUT_S = 900       # the launcher may download an update first
LOGIN_TIMEOUT_S = 180        # from the game window to the ship in the world
CLICK_GAP_S = 4.0            # after a click, the screen gets this long to change before clicking again
MAX_CLICKS = 6               # per screen
PILOT_RANK_TOLERANCE = 5     # a logged-in rank this far from the last run's is another pilot


class StartFailed(Exception):
    """final: trying again will not help (a blocked account); no_screen: the game showed no login screen."""

    def __init__(self, text, final=False, no_screen=False):
        super().__init__(text)
        self.final, self.no_screen = final, no_screen


LOGIN_SCREENS = (("PilotSelectionWindow", "the pilot list"), ("LoginWindow", "the login form"),
                 ("MainMenuWindow", "the first menu"))


def login_screen(ui):
    """Name of the login screen the game shows ("the first menu", "the login form", "the pilot list"), or None. The
    session in memory alone cannot tell: after a logout (a login elsewhere) the old session stays with the ship in
    orbit, and the bot took over a game showing the LOGIN menu and pressed F6 into it (server 2026-12-01 23:41)."""
    shown = {w.name for w in ui.roots() if w.shown}  # top-level widgets of their layouts
    return next((label for name, label in LOGIN_SCREENS if name in shown), None)


class GameStarter:
    def __init__(self, log, debug, stop_event, read_world, pilot_row=1):
        """log(level, text), debug(text); stop_event: the bot's stop flag; read_world(pid) -> World or None;
        pilot_row: which pilot of the Select Pilot list to log in with (1 = top)."""
        self.log, self.debug, self.stop, self.read_world = log, debug, stop_event, read_world
        self.pilot_row = max(1, int(pilot_row))
        self.uis = {}  # pid -> (Process, Ui)

    # Desktop handling ------------------------------------------------------------------------------------------

    def _desktop_mode(self):
        desktops, current = vdesktop_move.registry_desktops()
        if len(desktops) <= TARGET_DESKTOP:
            self.log("info", "Only one virtual desktop: the game opens on this one")
            return None, None
        try:
            internal = vdesktop_move.InternalDesktops()
            self.debug(f"virtual desktops: internal interface works ({internal.build}); windows are moved to "
                       f"desktop {TARGET_DESKTOP + 1}")
            return "move", internal
        except OSError as error:
            self.debug(f"virtual desktops: internal interface not usable ({error})")
        if current == desktops[TARGET_DESKTOP]:
            return "here", None  # the user is on desktop 2 already: the game opens there
        if current != desktops[0]:
            self.log("warning", "Not on desktop 1: the game opens on the current desktop")
            return None, None
        self.log("info", f"Switching to desktop {TARGET_DESKTOP + 1} while the game starts")
        vdesktop_move.switch_by_keys(+1)
        if not vdesktop_move.wait_current(desktops[TARGET_DESKTOP]):
            self.log("warning", "The desktop switch did not happen; the game opens on the current desktop")
            return None, None
        return "switch", desktops

    def _switch_back(self, desktops):
        vdesktop_move.switch_by_keys(-1)
        if not vdesktop_move.wait_current(desktops[0]):
            self.log("warning", "Could not switch back to desktop 1")

    # Steps -----------------------------------------------------------------------------------------------------

    def _ui(self, pid):
        """The game's UI read from memory (game/ui.py), or None while the client is not far enough to be read."""
        if pid not in self.uis:
            try:
                process = Process(pid)
                self.uis[pid] = (process, Ui(JVM(process)))
            except Exception as error:
                self.debug(f"start: the game is not readable yet ({type(error).__name__}: {error})")
                return None
        return self.uis[pid][1]

    def _screen(self, pid):
        """login_screen() of the game, None also while it cannot be read."""
        ui = self._ui(pid)
        try:
            return login_screen(ui) if ui is not None else None
        except Exception:
            return None

    def _close(self):
        for process, _ in self.uis.values():
            try:
                process.close()
            except Exception:
                pass
        self.uis.clear()

    def _check_pilot(self, world):
        """The logged-in pilot is the one the bot farms with: its rank close to the last run's. Another pilot of the
        account (a rank 2 alt, 2026-11-20) stops the start instead of running the bot on it."""
        from .util import _load_state, _save_state
        rank = world.rank_raw
        if rank is None:
            return
        # Per row of the pilot list (Settings: Pilot to log in): another row is another pilot with its own rank (user,
        # 2026-11-20). A first login on a row only records its rank.
        ranks = _load_state().get("pilot_rank")
        if not isinstance(ranks, dict):
            ranks = {"1": ranks} if isinstance(ranks, int) else {}  # first version: one rank, saved with row 1
        row = str(self.pilot_row)
        last = ranks.get(row)
        if last is not None and abs(rank - last) > PILOT_RANK_TOLERANCE:
            raise StartFailed(f"logged in with another pilot (rank {rank}; the pilot in row {row} was rank {last} "
                              f"last time); check Settings: Pilot to log in")
        if last != rank:
            ranks[row] = rank
            _save_state({"pilot_rank": ranks})

    @staticmethod
    def _game_pid():
        """The client (not the launcher's own Java process): the one with the 'PirateGalaxy Version' window."""
        for pid in location.game_pids():
            if any(w.visible and w.title.startswith("PirateGalaxy") for w in windows_of(pid)):
                return pid
        return None

    def _sleep(self, seconds):
        if self.stop.wait(seconds):
            raise StartFailed("stopped")

    def start(self, logged_out=False):
        """Starts the game and logs in. Returns the game's process id; raises StartFailed. logged_out: the open game
        is known to be logged out, whatever its memory says (the old session stays there), so never take it over."""
        try:
            return self._start(logged_out)
        finally:
            self._close()

    def _start(self, logged_out=False):
        pid = self._game_pid()
        if pid:
            # Server mode keeps the game when only the bot restarts (tools/server/session.sh): logged in, the bot takes
            # it over; still at the login screen or the pilot list, it logs in from there.
            world = None if logged_out else self.read_world(pid)
            if world is not None and world.zone in ("planet", "orbit", "hangar", "starmap") and \
                    (world.hitpoints or world.dead) and self._screen(pid) is None:
                self._check_pilot(world)
                return pid
            self.log("info", "The game is open but not logged in; logging in")
            return self._login(pid, None, set())
        launcher = location.launcher()
        if not launcher.exists():
            raise StartFailed(f"Launcher.exe not found in {location.folder()} (Settings: Game folder)")
        mode, data = self._desktop_mode()
        switched_back = mode != "switch"
        moved = set()
        try:
            self.log("info", "Starting the game")
            subprocess.Popen([str(launcher)], cwd=str(location.folder()))
            started = time.monotonic()
            pid = None
            while pid is None:
                if mode == "move":
                    self._move_new_windows(data, moved)
                pid = self._game_pid()
                if pid is None:
                    if time.monotonic() - started > LAUNCH_TIMEOUT_S:
                        raise StartFailed("the game window did not open (launcher update stuck?)")
                    self._sleep(0.2)
            if mode == "move":
                self._move_new_windows(data, moved)
            elif mode == "switch":
                self._sleep(1.0)  # let the window settle on this desktop before leaving it
                self._switch_back(data)
                switched_back = True
            self.debug(f"game window open after {time.monotonic() - started:.0f} s (pid {pid})")
            return self._login(pid, data if mode == "move" else None, moved)
        finally:
            if not switched_back:
                self._switch_back(data)

    def _move_new_windows(self, internal, moved):
        pids = set(location.game_pids()) | set(location.launcher_pids())
        for pid in pids:
            for w in windows_of(pid):
                if w.visible and w.hwnd not in moved:
                    try:
                        internal.move(w.hwnd, TARGET_DESKTOP)
                        moved.add(w.hwnd)
                        self.debug(f"moved window '{w.title}' to desktop {TARGET_DESKTOP + 1}")
                    except OSError:
                        pass  # not ready yet (no view): next round

    def _login(self, pid, internal, moved):
        inp = game_input(pid)
        started = time.monotonic()
        clicks = {"login": 0, "pilot": 0, "menu": 0}
        rows_seen = None
        last_click = -1e9
        waiting_since = 0.0
        last_read = 0.0
        # The session in memory before logging in: after a logout the old one stays and reads as logged in (with the
        # ship in orbit); between the login screens (loading) no login screen shows either, and the bot took that for
        # a login (2026-12-02 13:48:20, then the pilot list came up). Only a new player object counts.
        before = self.read_world(pid)
        stale = before.player_ref if before is not None else None
        while True:
            if not self._game_pid():
                raise StartFailed("the game closed during login")
            if internal is not None:
                self._move_new_windows(internal, moved)
            if time.monotonic() - last_read > 2.0:
                last_read = time.monotonic()
                world = self.read_world(pid)
                # A shot-down ship reads hull 0 (2026-11-17 23:59: the login wait never ended after a restart while
                # dead); "dead" is read from the same ship properties, so it also means the ship is loaded.
                if world is not None and world.zone in ("planet", "orbit", "hangar", "starmap") and \
                        (world.hitpoints or world.dead) and (stale is None or world.player_ref != stale) and \
                        self._screen(pid) is None:
                    self._check_pilot(world)
                    self.log("info", f"Game started and logged in ({time.monotonic() - started:.0f} s)")
                    return pid
            if time.monotonic() - started > LOGIN_TIMEOUT_S:
                screen = self._screen(pid)
                raise StartFailed(f"login did not finish in {LOGIN_TIMEOUT_S} s (the game shows "
                                  f"{screen or 'no login screen'})", no_screen=screen is None)
            if time.monotonic() - last_click < CLICK_GAP_S:
                self._sleep(0.3)
                continue
            ui = self._ui(pid)
            try:
                if ui is not None:
                    self._check_refused(ui, inp)
                button, what, rows_seen = self._login_step(ui, rows_seen) if ui is not None else (None, None, None)
            except StartFailed:
                raise
            except Exception as error:  # the login screens being built
                self.debug(f"start: UI read failed ({type(error).__name__}: {error})")
                button, what = None, None
            if button is None:
                self._sleep(0.5)  # loading, a list still filling, or no login screen yet
                continue
            if not button.enabled:
                # The client disables Login while it waits for the server's answer (class_777: setEnabled(false), then
                # the login); clicks then do nothing. 2026-12-19 08:30: six clicks in 23 s on a disabled button ->
                # "the login click does not take", then the game went back to its menu (the server had not let the
                # killed game's session go yet). Wait for the answer instead.
                if what == "login" and not waiting_since:
                    waiting_since = time.monotonic()
                    self.debug("start: Login is disabled: the game is waiting for the server")
                self._sleep(0.5)
                continue
            if waiting_since:
                self.debug(f"start: the login screen took clicks again after {time.monotonic() - waiting_since:.0f} s")
                waiting_since = 0.0
            clicks[what] += 1
            if clicks[what] > MAX_CLICKS:
                raise StartFailed(f"the {what} click does not take")
            self.debug(f"start: clicking {what} ({button.name}) at {button.centre}")
            inp.click(*button.centre)  # marks the game active itself (once per window)
            last_click = time.monotonic()

    def _check_refused(self, ui, inp):
        """Raises StartFailed with the server's words when the game shows its login error box (loginerrormessage.layout,
        class_1454.method_7164: maintenance, timeout, wrong password, blocked). Its right button closes it and brings
        the login form back; on a blocked account that button opens the support page, so it is left alone."""
        button = next(iter(ui.find_end("LoginErrorContactSupportButton")), None)
        if button is None:
            return
        text = " ".join(" ".join(w.caption for w in ui.find_end("LoginErrorText")).split()) or "no text"
        label = button.caption
        if any(word in label.lower() for word in ("support", "conduct", "rules")):
            raise StartFailed(f"the login was refused: {text}", final=True)
        self.debug(f"start: closing the login error box ({label!r}) at {button.centre}")
        inp.click(*button.centre)
        raise StartFailed(f"the login was refused: {text}")

    def _login_step(self, ui, rows_seen):
        """(button to click, which, pilot rows seen) for the login screen shown; (None, None, rows) when nothing is to
        be clicked yet. The pilot list counts as filled once two reads show the same rows (a click while it was being
        drawn logged into another pilot: rank 2 instead of 90, 2026-11-20 14:19)."""
        pilots = ui.window("PilotSelectionWindow")
        if pilots is not None:
            rows = ui.rows(pilots, "PilotSelectionItemButton")
            if [r.name for r in rows] != rows_seen:
                return None, None, [r.name for r in rows]
            if len(rows) < self.pilot_row:
                raise StartFailed(f"no pilot in row {self.pilot_row} of the pilot list ({len(rows)} pilots; Settings: "
                                  f"Pilot to log in)")
            return rows[self.pilot_row - 1], "pilot", rows_seen
        form = ui.window("LoginWindow")
        if form is not None:
            return next((w for w in ui.walk(form) if w.name == "login"), None), "login", None
        menu = ui.window("MainMenuWindow")
        if menu is not None:
            return next((w for w in ui.walk(menu) if w.name == "ContinueButton"), None), "menu", None
        return None, None, None
