"""Read the in-game quick chat in its display order (read-only, from a separate process like every other read).

Found 2026-11-19 (docs/NOTES.md, decompiled client class_1114 "aob" / class_651 "byte"):
- The HUD's chat object (com/splitscreen/aob) has the quick chat panel in field aWi (class
  com/splitscreen/client/tools/chat/byte). Its ArrayList AC holds the shown lines, oldest first, exactly as on screen
  (new lines are appended, expired ones removed from the front). Each entry (byte$if) has the name of its MyGUI Edit
  widget (AU), a timer (AS, com/splitscreen/py, AtomicLong Xa = game clock ms + 300,000 when the line came in;
  reset to +500 ms while it fades out, flag AT) and its height.
- Each line's Edit widget is found by name and its text read by game/ui.py (the client's widget cache by name hash;
  the text is the native MyGUI widget's caption).
- Line text: optional channel tag ("#b750ff[clan] "), optional sender place ("#888888[Gazica] ", only when the sender
  is in another zone, redrawn as they move), then "#DDDDFFsender: #FFFFFFmessage". No channel tag: Global.
- The heap holds several old chat objects (one per HUD). The live one is reached directly (2026-11-26, live_chat):
  registry atp.cL -> component dh (class_1441) -> qV (dl, class_599) -> ArrayList rh of dj (class_600) -> qY, the
  last com/splitscreen/atp (the game screen, class_921; what atp.cX(ee) returns) -> bHK (aob). The heap scan it
  replaced needed chat lines on screen (~6 s, at most every 30 s): with none shown it found nothing and sending
  failed with "the chat bar is not found in memory" about 4 times in 5 (user).
Earlier attempts (UTF-8 copies of the lines found by their format) had no order: stale copies, no list.
"""
import re
import threading
import time
import collections

from ..mem import java
from ..mem.jvm import JVM
from ..mem.process import Process
from .ui import Ui

CHAT_CLASS = "com/splitscreen/aob"
SCAN_S = 3.0           # how often the chat list is read
KEEP = 60              # lines kept
LIFETIME_MS = 300_000  # quick chat lines stay this long (the timer is arrival + this)
BAR_TRIES = 6          # chat bar reads before giving up (bar_state)
BAR_RETRY_S = 0.5
CHANNEL_NAMES = {"clan": "Clan", "alliance": "Alliance", "global": "Global"}
# The chat bar's channel list (aob.aWl, in the drop-down's order; aob.selectedChat is the shown one), by class:
# qq Alliance (#5050FF), yr Global, abq Clan (#b750ff), abe a private chat (#f68812), titled with the other player's
# name in properties "chat" -> properties "title" (decompiled class_1693, class_1499, class_1706, class_1682).
CHANNEL_CLASSES = {"com/splitscreen/qq": "Alliance", "com/splitscreen/yr": "Global", "com/splitscreen/abq": "Clan",
                   "com/splitscreen/abe": "Private"}
TAG = re.compile(r"#([0-9A-Fa-f]{6}) ?\[([^\]]{1,60})\] ?")
BODY = re.compile(r"#[0-9A-Fa-f]{6}([^:#]{1,40}?): ?#[0-9A-Fa-f]{6}(.*)", re.S)
COLOUR = re.compile(r"#[0-9A-Fa-f]{6}")


def parse(raw):
    """{"channel", "where", "sender", "text"} of a quick chat line's display text."""
    rest, channel, where = raw, None, None
    while True:
        m = TAG.match(rest)
        if not m:
            break
        if m.group(1).upper() == "888888":
            where = m.group(2)
        elif channel is None:
            channel = m.group(2)
        rest = rest[m.end():]
    body = BODY.match(rest)
    if body:
        sender, text = body.group(1).strip(), body.group(2)
    else:
        sender, text = "", COLOUR.sub("", rest)
    if channel is None:
        name = "Global"
    else:
        name = CHANNEL_NAMES.get(channel.lower(), "Private")
    return {"channel": name, "with": channel if name == "Private" else None, "where": where, "sender": sender,
            "text": text.replace("##", "#").strip()[:300]}


def _key(line):
    return line["channel"], line["sender"], line["text"]


def read_channels(jvm, chat, errors=None):
    """[{"row", "channel", "name"}] of the chat bar's drop-down (aob.aWl), in its order: "Global", "Alliance", "Clan",
    or "Private: <player>" for a private chat (name: the player). A private chat whose name cannot be read is listed
    as "Private: None" (its reason appended to errors)."""
    out = []
    for row, oop in enumerate(java.array_list(jvm, jvm.get(chat, "aWl"))):
        kind = CHANNEL_CLASSES.get(jvm.class_name(oop))
        name = None
        if kind == "Private":
            try:
                inner = java.Properties(jvm, jvm.get(oop, "properties")).raw("chat")
                name = java.Properties(jvm, jvm.get(inner, "properties")).get("title") if inner else None
                name = java.string(jvm, name) if isinstance(name, int) else name
            except Exception as error:
                name = None
                if errors is not None:
                    errors.append(f"{type(error).__name__}: {error}"[:200])
        out.append({"row": row, "channel": f"Private: {name}" if kind == "Private" else (kind or "?"), "name": name})
    return out


def game_screen(jvm):
    """Address of the live game screen (atp, class_921) through the registry (module docstring), or None (e.g. during
    a zone change). Read fresh on every call: the garbage collector moves objects, a zone change builds a new screen.
    Also used for the toasts (game/toasts.py)."""
    from .state import GameReader
    components = GameReader(jvm)._components(jvm.get_static("com/splitscreen/atp", "cL"))
    lister = components.get("com/splitscreen/dh")
    if not lister:
        return None
    screen = None
    for entry in java.array_list(jvm, jvm.get(jvm.get(lister, "qV"), "rh")):
        obj = jvm.get(entry, "qY") if entry else 0
        if obj and jvm.class_name(obj) == "com/splitscreen/atp":
            screen = obj  # the client returns the last one (dl.do(Class, list) walks the list backwards)
    return screen


def live_chat(jvm):
    """Address of the live chat object (aob) on the game screen, or None. Read fresh on every call."""
    screen = game_screen(jvm)
    chat = jvm.get(screen, "bHK") if screen else 0
    return chat if chat and jvm.class_name(chat) == CHAT_CLASS else None


def bar_state(jvm, tries=BAR_TRIES):
    """(channels, selected index) of the chat bar, from memory (aob.aWl and aob.selectedChat; the Up / Down keys
    move selectedChat, see bot/chatsend.py). The chat object is looked up fresh each time (live_chat). A read that
    fails (an object moved mid-read, a screen being rebuilt) is tried again a few times before LookupError."""
    last = None
    for attempt in range(tries):
        if attempt:
            time.sleep(BAR_RETRY_S)
        try:
            current = live_chat(jvm)
            if current is None:
                last = "the chat bar is not found in memory (no game screen)"
                continue
            selected = jvm.get(current, "selectedChat")
            if not isinstance(selected, int):
                last = "the chat bar's selected channel is not readable"
                continue
            return read_channels(jvm, current), selected
        except Exception as error:
            last = f"chat bar read failed: {type(error).__name__}: {error}"[:200]
    raise LookupError(last)


class ChatReader:
    """Reads the quick chat list (call update() from a worker thread)."""

    def __init__(self, process):
        self.process = process
        self.jvm = JVM(process)
        self.ui = Ui(self.jvm)
        self.channel_error = None  # why a private chat's name could not be read (last time)
        self.lines = collections.deque(maxlen=KEEP)

    def _entries(self, chat):
        """[(timer ms, fading, Widget)] of the chat object's quick chat list, oldest first; lines whose widget is not
        in the client's widget cache (yet) are left out."""
        jvm = self.jvm
        out = []
        for entry in java.array_list(jvm, jvm.get(jvm.get(chat, "aWi"), "AC")):
            name = java.string(jvm, jvm.get(entry, "AU"))
            widget = self.ui.cached(name) if name else None
            if widget is not None:
                timer = jvm.get(jvm.get(jvm.get(entry, "AS"), "Xa"), "value")
                out.append((timer, bool(jvm.get(entry, "AT")), widget))
        return out

    def channels(self):
        """[{"row", "channel", "name"}] of the chat bar's drop-down, in its order (read_channels). [] when the chat
        object is not found."""
        try:
            chat = live_chat(self.jvm)
        except Exception:
            chat = None
        if chat is None:
            return []
        errors = []
        out = read_channels(self.jvm, chat, errors)
        if errors:
            self.channel_error = errors[-1]
        return out

    def update(self):
        """Read the list; new lines are appended to self.lines in display order. Returns them."""
        # Looked up every read (a zone change builds a new screen, the garbage collector moves objects).
        chat = live_chat(self.jvm)
        if chat is None:
            return []
        try:
            entries = self._entries(chat)
        except Exception:
            entries = []  # the object moved mid-read: next read
        now = time.time()
        shown = []
        for timer, fading, widget in entries:
            raw = widget.raw_caption
            # A fading or reused widget can point at freed memory (garbage text, 14:03 on the page): only real
            # chat lines count.
            if not raw or not raw.startswith("#") or not BODY.search(raw):
                continue
            line = parse(raw)
            line["t"] = round((timer - LIFETIME_MS) / 1000 if timer and not fading else now, 1)
            shown.append(line)
        # Each zone change builds a new HUD whose chat is refilled with the same history (new widgets, new timers,
        # the place tags redrawn): those lines came up again and again (14:03:19, 14:03:57, 14:05:15). The list on
        # screen is always some lines already known followed by new ones, so the new ones are what comes after the
        # longest overlap between the end of the known lines and the start of the list.
        known = [_key(line) for line in self.lines]
        keys = [_key(line) for line in shown]

        def overlap_of(candidate):
            for size in range(min(len(candidate), len(known)), 0, -1):
                if candidate[:size] == known[-size:]:
                    return size
            return 0
        # The list can also come rotated: the newest line in the slot of the oldest, first in the list, the older ones
        # after it (2026-11-20 15:00: each new message brought the whole list back on the page). The rotation that
        # lines up best with the known end is the real order (no rotation wins a tie).
        best_r, overlap = 0, overlap_of(keys)
        for r in range(1, len(keys)):
            size = overlap_of(keys[r:] + keys[:r])
            if size > overlap:
                best_r, overlap = r, size
        if best_r:
            shown = shown[best_r:] + shown[:best_r]
            keys = keys[best_r:] + keys[:best_r]
        if overlap == 0 and known:
            recent = set(known)
            for i, key in enumerate(keys):  # a list that starts before the known end: skip the known part
                if key not in recent:
                    overlap = i
                    break
            else:
                overlap = len(keys)
        new = shown[overlap:]
        self.lines.extend(new)
        return new


class ChatWatcher:
    """Reads the chat every SCAN_S in its own daemon thread; recent() never blocks (for the remote page)."""

    def __init__(self, pid):
        self.pid = pid
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._recent = []
        self._channels = []
        self.errors = 0
        self.last_error = None  # why the last read failed (logged once by the app)
        self.thread = threading.Thread(target=self._run, name="chat", daemon=True)
        self.thread.start()

    def stop(self):
        self._stop.set()

    def recent(self, count=30):
        with self._lock:
            return list(self._recent[-count:])

    def channels(self):
        with self._lock:
            return list(self._channels)

    def _run(self):
        try:
            process = Process(self.pid)
        except OSError:
            return
        try:
            reader = ChatReader(process)
            while not self._stop.is_set():
                try:
                    reader.update()
                    with self._lock:
                        self._recent = list(reader.lines)
                except Exception as error:
                    self.errors += 1
                    self.last_error = f"lines: {type(error).__name__}: {error}"[:200]
                try:
                    # Apart from the lines: a failing line read would keep an early channel list (names not set yet).
                    channels = reader.channels()
                    with self._lock:
                        self._channels = channels
                    if reader.channel_error:
                        self.last_error = f"channel name: {reader.channel_error}"
                        reader.channel_error = None
                except Exception as error:
                    self.errors += 1
                    self.last_error = f"channels: {type(error).__name__}: {error}"[:200]
                self._stop.wait(SCAN_S)
        except Exception:
            self.errors += 1
        finally:
            process.close()
