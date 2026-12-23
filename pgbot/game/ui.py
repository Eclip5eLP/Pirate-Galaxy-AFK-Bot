"""The game's UI (MyGUI widgets) read from memory, read-only: which windows, dialogs and buttons are shown, where they
are on screen and what they say. Replaces every screenshot check (user, 2026-12-14: memory only).

Found 2026-12-14 (client controller com/splitscreen/switch, MyGui.dll of build 1002133, checked live on 171 widgets):
- The controller is found through the current screen's registry (Ui._controller), also at the login screen. It keeps
  a cache of the widgets the game looked up by name: switch.as.cE.dT (SoftReference) -> referent, a TIntObjectHashMap
  of String.hashCode(name) -> org/mygui widget. A widget object's int field dnf points to a small block whose +0x8 is
  the native MyGUI::Widget.
- switch.at is the Gui wrapper; the native MyGUI::Gui keeps its top-level widgets in a std::vector at +0x24 (windows
  and dialogs appear there).
- MyGUI::Widget: children std::vector at +0xf4; position on screen +0x28/+0x2c, size +0x20/+0x24 (ICroppedRectangle);
  shown = byte +0x34 (ICroppedRectangle::isShow is `mov al,[ecx+34h]`) and byte +0x11e for the parents
  (Widget::_isInheritedShow is `mov al,[ecx+11Eh]`), as the mod loader checks it; name std::string at +0x130
  (length +0x140, capacity +0x144: inline up to 15 characters, else a pointer).
- Caption: the text object at +0x110 holds a UTF-16 std::wstring at +0x64, with colour codes ("#FFFFFF45"): length +0x74,
  capacity +0x78, up to 7 characters inline, else a pointer. (Until 2026-12-22 always read as a pointer: the landing
  card "Earth" read as empty, "Earth (in unrest)" did not. A text that was longer once keeps its pointer.)
  Some buttons have none readable (message box buttons, some list entries): those are told apart by place.
Widgets created per instance (pilot rows, gate rows, drone slots, toasts) carry a prefix before the layout name; they
are found by walking the tree and matching the name's end.
"""
import re
import struct

from ..mem import java
from .state import GameReader

APP_CLASS = "com/splitscreen/client/core/if"
GUI_ROOTS = 0x24
CHILDREN = 0xF4
SIZE = 0x20
SCREEN_POS = 0x28
SHOWN = 0x34
CAPTION = 0x110
CAPTION_TEXT = 0x64
INHERITED_SHOWN = 0x11E
ENABLED = 0x11C  # Widget::isEnabled is `mov al,[ecx+11Ch]` (MyGui.dll build 1002133)
NAME = 0x130
# MyGUI::InputManager (MyGui.dll build 1002133): getInstancePtr is `mov eax,[10130C14h]` (image base 0x10000000),
# getKeyFocusWidget `mov eax,[ecx+14h]`, isFocusMouse reads +0x10.
INPUT_MANAGER = 0x130C14
KEY_FOCUS = 0x14
MAX_CHILDREN = 500
MAX_TEXT = 600
MAX_CAPACITY = 1 << 20  # more is no text length: a widget without a text part
COLOUR = re.compile(r"#[0-9A-Fa-f]{6}")


class Widget:
    """One native widget, read when created: name, shown, rectangle; the caption is read on demand."""

    def __init__(self, ui, native):
        self.ui = ui
        self.native = native
        data = ui.process.read(native, NAME + 0x18)
        self.name = ui._name(native, data)
        self.w, self.h = struct.unpack_from("<2i", data, SIZE)
        self.x, self.y = struct.unpack_from("<2i", data, SCREEN_POS)
        self.shown = bool(data[SHOWN] and data[INHERITED_SHOWN])
        self.enabled = bool(data[ENABLED])

    @property
    def centre(self):
        return self.x + self.w // 2, self.y + self.h // 2

    @property
    def caption(self):
        """The text shown on the widget, colour codes removed ("" without text)."""
        return COLOUR.sub("", self.raw_caption).replace("##", "#")

    @property
    def raw_caption(self):
        """The text with the game's colour codes ("#b750ff[clan] ..."), "" without text."""
        return self.ui._caption(self.native)

    def contains(self, x, y, margin=0):
        return self.x - margin <= x < self.x + self.w + margin and self.y - margin <= y < self.y + self.h + margin

    def __repr__(self):
        return f"Widget({self.name!r}, shown={self.shown}, at=({self.x}, {self.y}) {self.w}x{self.h})"


class Ui:
    """Reads the game's widgets. Everything is read fresh on every call (widgets come and go with each screen)."""

    def __init__(self, jvm):
        self.jvm = jvm
        self.process = jvm.process

    # Finding -------------------------------------------------------------------------------------------------

    def find(self, name, shown=True):
        """The widget with this exact name (from the game's cache, else by walking the tree), or None. With
        shown=True only if it is on screen."""
        widget = self.cached(name)
        if widget is None:
            widget = next((w for w in self.walk() if w.name == name), None)
        return widget if widget is not None and (widget.shown or not shown) else None

    def cached(self, name):
        """The widget with this name from the game's widget cache only (no tree walk), shown or not, or None."""
        native = self._cached(name)
        widget = self._widget(native) if native else None
        return widget if widget is not None and widget.name == name else None

    def side_panel_open(self):
        """The game screen's own "right-hand panel open" flag (atp.bIA, class_921.method_5158), or None without a
        game screen. Space and several panel buttons flip this flag, not what shows: closing keeps the ContextPanel
        shown for 0.5 s more, and a flag left set while the panel is hidden makes the next Space close it (nothing
        shows). 2026-12-18: the starmap's list "did not open" 3 times, then opened on one Space in the same game."""
        from .chat import game_screen
        screen = game_screen(self.jvm)
        flag = self.jvm.get(screen, "bIA") if screen else 0
        return bool(self.jvm.get(flag, "value")) if flag else None

    def key_focus(self):
        """The widget holding the keyboard focus (a text box), or None. The game ignores hotkeys like Space while
        one has it (switch.this.acI() in the key handlers)."""
        base = self.process.modules().get("mygui.dll", (0,))[0]
        manager = self.process.u32(base + INPUT_MANAGER) if base else 0
        native = self.process.u32(manager + KEY_FOCUS) if manager else 0
        return self._widget(native) if native else None

    def reread(self, widget):
        """The same native widget read again (its place now), or None if it was freed."""
        return self._widget(widget.native)

    def rows(self, start, suffix):
        """Per-instance rows below `start` whose name ends with `suffix`, top to bottom (list order: the names carry
        offsets, not indexes, e.g. "ship_39_Item")."""
        return sorted(self.find_end(suffix, start), key=lambda w: (w.y, w.x))

    def find_end(self, suffix, start=None):
        """Shown widgets whose name ends with `suffix` (per-instance widgets: "<prefix>StargateListItemName"), in tree
        order, below `start` (a Widget) or anywhere."""
        return [w for w in self.walk(start) if w.name and w.name.endswith(suffix)]

    def find_caption(self, text, start=None):
        """Shown widgets whose caption contains `text` (case ignored), in tree order."""
        text = text.lower()
        return [w for w in self.walk(start) if text in w.caption.lower()]

    def sibling(self, widget, own_suffix, suffix):
        """The widget of the same per-instance layout as `widget` (its name ends with own_suffix) whose name ends with
        `suffix`: the row button next to a row's name ("...ExploreItemName" -> "...ExploreItemButton")."""
        if not widget.name.endswith(own_suffix):
            return None
        return self.find(widget.name[:-len(own_suffix)] + suffix)

    def dialog(self):
        """The game's message box (client class_549: a MyGUI Message named "singlemessage"), or None: (text, answer
        buttons left to right). Its buttons have no readable caption: the title bar is the Button as wide as the box,
        the answers sit below the text, OK (or Yes) first (hangar 2026-12-14: "You need 245 energy ..." with one
        100 x 26 OK; the repair question has OK and Cancel)."""
        box = self.find("singlemessage")
        if box is None:
            return None
        widgets = list(self.walk(box))
        text = " ".join(w.caption for w in widgets if w.caption)
        buttons = sorted((w for w in widgets if w.name.endswith("_Button") and w.w < box.w), key=lambda w: w.x)
        return text, buttons

    def close_button(self, window):
        """A window's title-bar close button: its unnamed square Button in the top-right corner (Drone Setup:
        "9712_Button", 22 x 22 at the window's corner), or None."""
        corner = [c for c in self.children(window) if c.shown and c.name.endswith("_Button") and c.w == c.h
                  and c.x + c.w == window.x + window.w and c.y == window.y]
        return corner[0] if len(corner) == 1 else None

    def walk(self, start=None):
        """Shown widgets depth first: below `start`, or every top-level widget and below. Hidden widgets and their
        children are skipped."""
        stack = list(reversed(self.children(start) if start is not None else self.roots()))
        while stack:
            widget = stack.pop()
            if widget.shown:
                yield widget
                stack.extend(reversed(self.children(widget)))

    def roots(self):
        """The top-level widgets (windows, panels, dialogs)."""
        gui = self._native(self.jvm.get(self._controller(), "at"))
        return self._vector(gui + GUI_ROOTS) if gui else []

    def window(self, name):
        """The shown top-level widget with this name (a layout's outer widget: login screens, dialogs), or None. Not
        every window is in the game's name cache (the pilot list was not, 2026-12-14 23:57)."""
        return next((w for w in self.roots() if w.shown and w.name == name), None)

    def children(self, widget):
        return self._vector(widget.native + CHILDREN)

    # Memory --------------------------------------------------------------------------------------------------

    def _controller(self):
        """The UI controller (switch) from the current screen's service registry: the application singleton
        client.core.if.private -> b (screen manager, client.screens.byte) -> sQ (current screen) -> sF (its registry,
        whose parents are searched too). atp.cL gives the same object in the game, but atp is not loaded yet at the
        login screen of a freshly started game (2026-12-14)."""
        screen = self.jvm.get(self.jvm.get(self.jvm.get_static(APP_CLASS, "private"), "b"), "sQ")
        components = GameReader(self.jvm)._components(self.jvm.get(screen, "sF")) if screen else {}
        controller = components.get("com/splitscreen/switch")
        if not controller:
            raise LookupError("no UI controller (no current screen)")
        return controller

    def _cached(self, name):
        holder = self.jvm.get(self.jvm.get(self._controller(), "as"), "cE")
        ref = self.jvm.get(holder, "dT")
        referent = self.jvm.get(ref, "referent") if ref else 0
        if not referent:
            return None
        oop = java.tint_object_map(self.jvm, referent).get(java.java_hash(name))
        return self._native(oop) if oop else None

    def _native(self, oop):
        block = self.jvm.get(oop, "dnf")
        return self.process.u32(block + 8) if block else 0

    def _widget(self, native):
        try:
            return Widget(self, native)
        except Exception:  # freed while it was read (a screen being rebuilt)
            return None

    def _vector(self, address):
        begin, end = struct.unpack("<II", self.process.read(address, 8))
        count = (end - begin) // 4 if end > begin else 0
        if not count or count > MAX_CHILDREN:
            return []
        natives = struct.unpack(f"<{count}I", self.process.read(begin, count * 4))
        return [w for w in (self._widget(n) for n in natives if n) if w is not None]

    def _name(self, native, data):
        """The widget's name from its std::string (`data`: the widget's first NAME + 0x18 bytes)."""
        length, capacity = struct.unpack_from("<II", data, NAME + 0x10)
        if length > MAX_TEXT:
            return ""  # not a widget's name: freed memory
        if capacity <= 15:
            return data[NAME:NAME + length].decode("latin-1")
        return self.process.read(struct.unpack_from("<I", data, NAME)[0], length).decode("latin-1")

    def _caption(self, native):
        try:
            text_object = self.process.u32(native + CAPTION)
            if not text_object:
                return ""
            data = self.process.read(text_object + CAPTION_TEXT, 0x18)
            length, capacity = struct.unpack_from("<2I", data, 0x10)
            if not 0 < length <= capacity or capacity > MAX_CAPACITY:
                return ""  # no text, or a widget without a text part
            length = min(length, MAX_TEXT)
            if capacity > 7:
                data = self.process.read(struct.unpack_from("<I", data)[0], length * 2)
        except Exception:
            return ""
        text = data[:length * 2].decode("utf-16-le", "replace").split("\0", 1)[0]
        # Widgets without a text part point elsewhere: such "text" has control characters or CJK-range code units
        # (ExplorePlanetTitle read as 촶ɀ...); real captions never do.
        if any(not c.isprintable() and c not in "\n\r\t" or ord(c) >= 0x2E80 for c in text):
            return ""
        return text
