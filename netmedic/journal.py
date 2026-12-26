"""What went wrong inside NetMedic itself. It is shown on the page System Health and printed to the log of the server.

The entries are kept in the history file. While that cannot be written, they stay in memory, so that the reason can still
be read. The same entry again is counted and not repeated.
"""
import collections
import os
import sys
import threading
import time
import traceback

from .core import UserError
from .privacy import safe_note

KEEP, DAYS = 300, 60
LEVELS = {"error": "problem", "warning": "attention", "info": "healthy"}
_lock, _memory, _store = threading.Lock(), collections.deque(maxlen=KEEP), None


def use(store):
    """Entries go into this history file from now on (None: only into memory)."""
    global _store
    _store = store


def note(source, text, level="error", now=None):
    """Add one entry. It never raises: a problem with the journal must not stop what it reports about."""
    now, text = now or time.time(), safe_note(str(text))[:500]
    print("netmedic: %s: %s" % (source, text), file=sys.stderr, flush=True)
    with _lock:
        last = next((e for e in _memory if (e["source"], e["text"], e["level"]) == (source, text, level)), None)
        if last:
            last.update(last=now, count=last["count"] + 1)
        else:
            _memory.appendleft({"time": now, "last": now, "count": 1, "level": level, "source": source, "text": text})
        store = _store
    if store:
        try:
            row = store.one("SELECT id FROM log WHERE source = ? AND text = ? AND level = ? AND last > ?", source, text, level, now - 86400)
            store.write(("UPDATE log SET last = ?, count = count + 1 WHERE id = ?", (now, row["id"])) if row else
                        ("INSERT INTO log (time, last, count, level, source, text) VALUES (?, ?, 1, ?, ?, ?)", (now, now, level, source, text)))
        except UserError:
            pass


def trouble(source):
    """Inside `except`: note an error that nobody expected, with the place where it happened."""
    kind, value, where = sys.exc_info()
    traceback.print_exc(file=sys.stderr)
    last = traceback.extract_tb(where)[-1] if where else None
    note(source, "%s: %s%s" % (kind.__name__, value, " (%s line %d)" % (os.path.basename(last.filename), last.lineno) if last else ""))


def entries(limit=100):
    """Newest first."""
    with _lock:
        store, memory = _store, [dict(e) for e in _memory]
    if store:
        try:
            return store.all("SELECT time, last, count, level, source, text FROM log ORDER BY last DESC, id DESC LIMIT ?", limit)
        except UserError:
            pass
    return sorted(memory, key=lambda e: -e["last"])[:limit]


def forget():
    with _lock:
        _memory.clear()
        store = _store
    if store:
        store.write(("DELETE FROM log", ()))
