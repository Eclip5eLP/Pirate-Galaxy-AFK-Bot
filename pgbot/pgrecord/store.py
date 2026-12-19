"""Recorder: keep everything once. A small, general, background data recorder (stdlib only, no project imports).

Made to fill what other sources miss (user, 2026-11-22): whatever a program comes across is recorded once per key,
with all its details at that moment, and never again. Example: enemy X at level Y -> one record with its stats.

    rec = Recorder("records")                      # a folder; one JSON Lines file per kind
    rec.record("enemy", ("$alien.pyro", 57), lambda: {...})  # info: a dict, or a function called only if new
    rec.seen("enemy", ("$alien.pyro", 57))         # True
    rec.close()                                    # also done at exit

Cost: a known key is one set lookup (no lock, no I/O); info functions run only for new keys; files are written by
one daemon thread every `flush_s` seconds, append-only (a crash loses at most the last interval, never a file).
Each file line: {"key": ..., "t": "2026-11-22 22:50:01", "info": {...}}. Keys are strings, numbers or tuples
(stored as JSON lists, read back as tuples). Values that JSON cannot hold are stored as text.
To reuse elsewhere: copy this file; nothing else is needed.
"""
import atexit
import json
import os
import re
import threading
import time

__all__ = ["Recorder"]


def _key(value):
    """Hashable form of a key read back from JSON: lists -> tuples (nested)."""
    if isinstance(value, list):
        return tuple(_key(v) for v in value)
    return value


def _plain(value):
    """JSON fallback: sets and tuples as lists, objects with fields as dicts, the rest as text."""
    if isinstance(value, (set, frozenset, tuple)):
        return list(value)
    if isinstance(value, bytes):
        return value.hex()
    fields = getattr(value, "__dict__", None)
    if isinstance(fields, dict):
        return {k: v for k, v in fields.items() if not k.startswith("_")}
    return str(value)


class Recorder:
    """Records each (kind, key) once, in the background. Thread-safe; record() never raises."""

    def __init__(self, folder, flush_s=30.0, max_per_kind=200_000, clock=time.time):
        self.folder = os.fspath(folder)
        self.flush_s = flush_s
        self.max_per_kind = max_per_kind
        self.clock = clock
        self._known = {}        # kind -> set of keys (loaded from its file on first use)
        self._pending = []      # (kind, line) waiting for the writer
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._closed = False
        self.errors = 0         # info functions or writes that failed (kept count only; the program goes on)
        self._thread = threading.Thread(target=self._run, name="recorder", daemon=True)
        self._thread.start()
        atexit.register(self.close)

    # Recording --------------------------------------------------------------------------------------------------

    def record(self, kind, key, info=None):
        """Record `info` for (kind, key) if this key was never recorded. info: a dict, a function returning one (called
        only for a new key), or None. Returns True if it was new."""
        known = self._known.get(kind)
        if known is None:
            known = self._load(kind)
        if key in known or self._closed:
            return False
        if len(known) >= self.max_per_kind:
            return False
        if callable(info):
            try:
                info = info()
            except Exception as error:  # a broken info function must not stop the caller
                self.errors += 1
                info = {"error": f"{type(error).__name__}: {error}"}
        try:
            line = json.dumps({"key": key, "t": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.clock())),
                               "info": info}, default=_plain, ensure_ascii=False)
        except (TypeError, ValueError) as error:
            self.errors += 1
            line = json.dumps({"key": str(key), "info": {"error": str(error)}})
        with self._lock:
            if key in known:
                return False
            known.add(key)
            self._pending.append((kind, line))
        return True

    def seen(self, kind, key):
        known = self._known.get(kind)
        if known is None:
            known = self._load(kind)
        return key in known

    def count(self, kind=None):
        """Records of a kind (or of all kinds loaded so far)."""
        if kind is not None:
            return len(self._known.get(kind) or self._load(kind))
        return sum(len(k) for k in self._known.values())

    def kinds(self):
        """Kinds with a file in the folder."""
        try:
            return sorted(n[:-6] for n in os.listdir(self.folder) if n.endswith(".jsonl"))
        except OSError:
            return []

    def entries(self, kind):
        """All records of a kind as dicts (reads the file; pending records are flushed first)."""
        self.flush()
        try:
            with open(self._path(kind), encoding="utf-8") as handle:
                for text in handle:
                    try:
                        entry = json.loads(text)
                    except ValueError:
                        continue  # a line cut off by a crash
                    entry["key"] = _key(entry.get("key"))
                    yield entry
        except OSError:
            return

    # Files ------------------------------------------------------------------------------------------------------

    def _path(self, kind):
        return os.path.join(self.folder, re.sub(r"[^A-Za-z0-9_.-]", "_", str(kind)) + ".jsonl")

    def _load(self, kind):
        with self._lock:
            known = self._known.get(kind)
            if known is not None:
                return known
            known = set()
            try:
                with open(self._path(kind), encoding="utf-8") as handle:
                    for text in handle:
                        try:
                            known.add(_key(json.loads(text).get("key")))
                        except (ValueError, TypeError, AttributeError):
                            continue
            except OSError:
                pass
            self._known[kind] = known
            return known

    def move(self, source, target, which, new_key=None):
        """Move the records of kind `source` for which which(entry) is true to kind `target` (key: new_key(entry), else
        the same), for records filed under the wrong kind. Rewrites the source file safely (temp file + replace); a
        key the target already has is dropped. Returns the number moved."""
        self.flush()
        path = self._path(source)
        keep, moved = [], []
        try:
            with open(path, encoding="utf-8") as handle:
                lines = handle.read().splitlines()
        except OSError:
            return 0
        for text in lines:
            try:
                entry = json.loads(text)
                entry["key"] = _key(entry.get("key"))
                chosen = which(entry)
            except Exception:
                keep.append(text)
                continue
            if chosen:
                moved.append(entry)
            else:
                keep.append(text)
        if not moved:
            return 0
        target_known = self._load(target)
        with self._lock:
            out = []
            for entry in moved:
                key = _key(new_key(entry)) if new_key else entry["key"]
                if key in target_known:
                    continue
                target_known.add(key)
                out.append(json.dumps(dict(entry, key=key), default=_plain, ensure_ascii=False))
            temp = path + ".tmp"
            with open(temp, "w", encoding="utf-8") as handle:
                handle.write("".join(t + "\n" for t in keep))
            if out:
                with open(self._path(target), "a", encoding="utf-8") as handle:
                    handle.write("\n".join(out) + "\n")
            os.replace(temp, path)
            if source in self._known:
                self._known[source] -= {e["key"] for e in moved}
        return len(moved)

    def flush(self):
        """Write pending records now (the writer thread does this every flush_s seconds)."""
        with self._lock:
            pending, self._pending = self._pending, []
        if not pending:
            return
        by_kind = {}
        for kind, line in pending:
            by_kind.setdefault(kind, []).append(line)
        try:
            os.makedirs(self.folder, exist_ok=True)
        except OSError:
            self.errors += 1
            return
        for kind, lines in by_kind.items():
            try:
                with open(self._path(kind), "a", encoding="utf-8") as handle:
                    handle.write("\n".join(lines) + "\n")
            except OSError:
                self.errors += 1

    def _run(self):
        while not self._closed:
            self._wake.wait(self.flush_s)
            self._wake.clear()
            try:
                self.flush()
            except Exception:
                self.errors += 1

    def close(self):
        """Flush and stop the writer. Safe to call more than once."""
        if self._closed:
            return
        self._closed = True
        self._wake.set()
        self._thread.join(timeout=5)
        self.flush()
