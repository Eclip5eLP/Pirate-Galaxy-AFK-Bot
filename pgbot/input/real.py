"""Input under Wine, and the choice of input for the game.

Posted window messages (background.py) do not work under Wine: tested on the server (Wine 10, 2026-11-18), and a
user's run under Wine 11 (2026-12-19) had drone clicks without effect, camera turns that changed nothing and the ship
flying to places the bot had not clicked. Real input (SendInput with the game in front) works there.
"""
import ctypes
import time
from ctypes import wintypes

from . import keyboard, mouse, window
from .background import BackgroundInput, GameWindowGone

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.SetForegroundWindow.argtypes = [wintypes.HWND]
_user32.GetForegroundWindow.restype = wintypes.HWND
MOUSEEVENTF_WHEEL = 0x0800


def under_wine():
    """True if this Python runs under Wine (ntdll exports wine_get_version there, never on Windows)."""
    try:
        return hasattr(ctypes.WinDLL("ntdll"), "wine_get_version")
    except OSError:
        return False


def game_input(pid):
    """The input for the game of this process: background messages on Windows, real input under Wine."""
    return RealInput(pid) if under_wine() else BackgroundInput(pid)


class RealInput:
    """Same interface as background.BackgroundInput, with real input: the game window is put in front,
    then SendInput moves, clicks, keys and the wheel."""

    def __init__(self, pid):
        self.pid = pid
        self.last_action = ("none", 0.0)
        self.game = None
        self.canvas = None
        self._marked = None  # read and reset by the bot's guard; meaningless here
        self.refresh()

    def refresh(self):
        game = window.game_window(self.pid)
        if game is None:
            raise GameWindowGone(f"no visible window for pid {self.pid}")
        self.game = game
        self.canvas = game.children[0] if game.children else game

    def _front(self):
        if _user32.GetForegroundWindow() != self.game.hwnd:
            _user32.SetForegroundWindow(self.game.hwnd)
            time.sleep(0.08)

    def _screen(self, x, y):
        return self.game.left + x, self.game.top + y

    def _act(self, kind):
        self.refresh()
        self._front()
        self.last_action = (kind, time.monotonic())

    def click(self, x, y, button="left", hold_s=0.05):
        self._act(f"{button} click")
        down, up = mouse.SEND_FLAGS[button]
        mouse._send_move(*self._screen(x, y))
        time.sleep(0.05)
        mouse._send_button(down)
        time.sleep(hold_s)
        mouse._send_button(up)
        time.sleep(0.1)

    def hover(self, x, y):
        self._act("hover")
        mouse._send_move(*self._screen(x, y))

    def drag(self, x0, y0, x1, y1, button="right", steps=12):
        self._act("drag")
        down, up = mouse.SEND_FLAGS[button]
        mouse._send_move(*self._screen(x0, y0))
        mouse._send_button(down)
        try:
            for i in range(1, steps + 1):
                x = x0 + (x1 - x0) * i / steps
                y = y0 + (y1 - y0) * i / steps
                mouse._send_move(*self._screen(x, y), steps=1)
                time.sleep(0.015)
        finally:
            mouse._send_button(up)
        time.sleep(0.1)

    def wheel(self, notches):
        self._act("wheel")
        mouse._send_move(*self._screen(self.game.width // 2, self.game.height // 2))
        for _ in range(abs(int(notches))):
            delta = 120 if notches > 0 else -120
            event = mouse._Input(type=0)
            event.mi = mouse._MouseInput(0, 0, ctypes.c_ulong(delta & 0xFFFFFFFF).value, MOUSEEVENTF_WHEEL, 0, 0)
            _user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(mouse._Input))
            time.sleep(0.08)
        time.sleep(0.1)

    def key(self, key, hold_s=0.06):
        self._act(f"key {key}")
        keyboard._send(key, False)
        try:
            time.sleep(hold_s)
        finally:
            keyboard._send(key, True)
        time.sleep(0.1)

    def type_text(self, text):
        """Type text into the focused text box (the chat): Unicode key events (Wine turns them into WM_CHAR)."""
        self._act("text")
        keyboard.send_text(text)
        time.sleep(0.1)

    def mark_active(self):
        pass

    def mark_inactive(self):
        pass

    def release(self):
        pass
