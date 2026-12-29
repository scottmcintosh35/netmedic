"""dash.db: everything that belongs to the look of the pages. Branding, dashboards, wallboards, the network map and the status page.

It is a file of its own, so that the monitoring history and the connections stay as version 1.7 knows them: after a step back
these pages are missing, and nothing else is.
"""
import json
import re
import secrets
import threading
import time

from . import journal
from .core import UserError
from .store import Database

FILE = "dash.db"
LETTERS, WAIT = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789", 600          # of a code: none that can be mistaken for another; how many seconds it is good
TABLES = ["""
CREATE TABLE kept (name TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE asset (name TEXT PRIMARY KEY, kind TEXT NOT NULL, mark TEXT NOT NULL, data BLOB NOT NULL);
CREATE TABLE person (user TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, PRIMARY KEY (user, key)) WITHOUT ROWID;
CREATE TABLE board (id INTEGER PRIMARY KEY, owner TEXT NOT NULL, name TEXT NOT NULL, template TEXT NOT NULL DEFAULT '', shared TEXT NOT NULL DEFAULT '', audience TEXT NOT NULL DEFAULT 'everybody', locked INTEGER NOT NULL DEFAULT 0, data TEXT NOT NULL, first TEXT NOT NULL,
  created REAL NOT NULL, changed REAL NOT NULL, version INTEGER NOT NULL DEFAULT 1, approved_by TEXT);
CREATE INDEX board_owner ON board (owner);
CREATE TABLE wall (id INTEGER PRIMARY KEY, name TEXT NOT NULL, data TEXT NOT NULL, created REAL NOT NULL, changed REAL NOT NULL, quiet TEXT NOT NULL DEFAULT '[]');
CREATE TABLE display (id INTEGER PRIMARY KEY, wall INTEGER NOT NULL, mark TEXT NOT NULL UNIQUE, name TEXT NOT NULL DEFAULT '', browser TEXT NOT NULL DEFAULT '', created REAL NOT NULL, seen REAL NOT NULL);
CREATE TABLE node (id INTEGER PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, site TEXT NOT NULL DEFAULT '', department TEXT NOT NULL DEFAULT '', text TEXT NOT NULL DEFAULT '', target TEXT NOT NULL DEFAULT '', who TEXT NOT NULL, time REAL NOT NULL);
CREATE TABLE edge (id INTEGER PRIMARY KEY, a TEXT NOT NULL, b TEXT NOT NULL, born_a REAL, born_b REAL, label TEXT NOT NULL DEFAULT '', speed REAL, off INTEGER NOT NULL DEFAULT 0, who TEXT NOT NULL, time REAL NOT NULL, UNIQUE (a, b));
CREATE TABLE place (layout TEXT NOT NULL, node TEXT NOT NULL, x REAL NOT NULL, y REAL NOT NULL, PRIMARY KEY (layout, node)) WITHOUT ROWID;
CREATE TABLE offer (id INTEGER PRIMARY KEY, position INTEGER NOT NULL, name TEXT NOT NULL, text TEXT NOT NULL DEFAULT '', icon TEXT NOT NULL, parts TEXT NOT NULL, state TEXT NOT NULL DEFAULT '', state_until REAL, slow INTEGER NOT NULL DEFAULT 1);
CREATE TABLE announcement (id INTEGER PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL, text TEXT NOT NULL DEFAULT '', offers TEXT NOT NULL DEFAULT '[]', start REAL NOT NULL, end REAL, expected REAL, incident INTEGER, updates TEXT NOT NULL DEFAULT '[]', impact TEXT NOT NULL DEFAULT '', who TEXT NOT NULL, created REAL NOT NULL, changed REAL NOT NULL);
CREATE TABLE gauge (device INTEGER NOT NULL, part TEXT NOT NULL, start INTEGER NOT NULL, born REAL NOT NULL, n INTEGER NOT NULL, total REAL NOT NULL, top REAL NOT NULL, PRIMARY KEY (device, part, start)) WITHOUT ROWID;
CREATE TABLE remark (id INTEGER PRIMARY KEY, device INTEGER NOT NULL, born REAL NOT NULL, time REAL NOT NULL, who TEXT NOT NULL, text TEXT NOT NULL);
CREATE TABLE snooze (user TEXT NOT NULL, tag TEXT NOT NULL, until REAL NOT NULL, PRIMARY KEY (user, tag)) WITHOUT ROWID;
"""]
# Came with version 1.11. The number of the schema stays, so that an older version can still open the file; it does not look at these tables.
# dependency: what somebody has entered or turned off. trace: how a device was connected when a switch saw it last, because a switch forgets a device that is off.
MORE = """
CREATE TABLE IF NOT EXISTS dependency (id INTEGER PRIMARY KEY, child TEXT NOT NULL, parent TEXT NOT NULL, way TEXT NOT NULL, need TEXT NOT NULL DEFAULT 'all', off INTEGER NOT NULL DEFAULT 0, note TEXT NOT NULL DEFAULT '', born_child REAL, born_parent REAL, who TEXT NOT NULL, time REAL NOT NULL, UNIQUE (child, parent, way));
CREATE TABLE IF NOT EXISTS trace (node TEXT PRIMARY KEY, born REAL, last REAL NOT NULL, data TEXT NOT NULL) WITHOUT ROWID;
"""


class Dash(Database):
    file, schema, tables, words = FILE, 1, TABLES, "The file with the dashboards"

    def __init__(self, folder):
        super().__init__(folder)
        self.cache = {}
        if self.note_text:
            journal.note("dashboards", self.note_text, "warning")

    def _open(self):
        super()._open()
        for sql in MORE.split(";\n"):
            if sql.strip():
                self.db.execute(sql)

    def get(self, name, default):
        """A value that is kept as JSON. It is read from the file once."""
        with self.lock:
            if name not in self.cache:
                r = self.one("SELECT value FROM kept WHERE name = ?", name)
                self.cache[name] = r and r["value"]
            text = self.cache[name]
        return json.loads(text) if text else default

    def put(self, name, value):
        with self.lock:
            text = json.dumps(value)
            self.write(("INSERT OR REPLACE INTO kept VALUES (?, ?)", (name, text)))
            self.cache[name] = text

    def renew(self, *steps):
        """Change more than one value at once, for a restore."""
        with self.lock:
            self.write(*steps)
            self.cache.clear()

    def mine(self, user, key, default=None):
        """What one person has chosen."""
        r = self.one("SELECT value FROM person WHERE user = ? AND key = ?", user.lower(), key)
        return json.loads(r["value"]) if r else default

    def choose(self, user, key, value):
        if value is None:
            self.write(("DELETE FROM person WHERE user = ? AND key = ?", (user.lower(), key)))
        else:
            self.write(("INSERT OR REPLACE INTO person VALUES (?, ?, ?)", (user.lower(), key, json.dumps(value))))


class Shelf:
    """What several people ask for at the same time is made once and kept for a few seconds."""

    def __init__(self):
        self.lock, self.rows = threading.Lock(), {}

    def get(self, key, seconds, make):
        with self.lock:
            now = time.monotonic()
            for k in [k for k, r in self.rows.items() if r[1] and now - r[1] > 60]:
                del self.rows[k]
            r = self.rows.setdefault(key, [threading.Lock(), 0.0, None])
        with r[0]:
            if not r[1] or time.monotonic() - r[1] > seconds:
                r[2] = make()
                r[1] = time.monotonic()
            return r[2]

    def clear(self):
        """Something has changed: all is made anew when somebody asks the next time. What is just being made still reaches those who wait for it, and nobody else."""
        with self.lock:
            self.rows = {}


class Codes:
    """Screens for a wallboard that show a code and wait. They are only in memory: after a restart they show a new one."""

    def __init__(self):
        self.lock, self.rows = threading.Lock(), {}    # {code: (hash of the token, until, address, browser)}

    def make(self, mark, address, browser):
        now = time.time()
        with self.lock:
            self.rows = {c: r for c, r in self.rows.items() if r[1] > now}
            for c in [c for c, r in self.rows.items() if r[2] == address][:-5]:
                del self.rows[c]
            if len(self.rows) >= 200:
                raise UserError("too many screens are waiting; try again in a few minutes")
            code = "".join(secrets.choice(LETTERS) for _ in range(8))
            self.rows[code] = (mark, now + WAIT, address, browser)
        return code, now + WAIT

    def take(self, code):
        with self.lock:
            r = self.rows.pop(re.sub(r"[^A-Z0-9]", "", code.upper()), None)
        if not r or r[1] < time.time():
            raise UserError("no screen shows this code; compare the letters, or load the page on the screen again")
        return r


class Desk:
    """Opens the file when it is first needed. If it cannot be used, the other pages work, and these say why."""

    def __init__(self, data):
        self.data, self.lock, self._db, self.problem, self.shelf, self.codes = data, threading.RLock(), None, None, Shelf(), Codes()

    @property
    def db(self):
        with self.lock:
            if not self._db:
                try:
                    self._db, self.problem = Dash(self.data), None
                except (UserError, OSError) as e:
                    self.problem = str(e)
                    raise UserError(str(e)) if isinstance(e, OSError) else e
            return self._db

    def usable(self):
        """Can the file be used? Pages that only want to look nicer with it must work without it."""
        try:
            return bool(self.db)
        except UserError:
            return False

    def close(self):
        with self.lock:
            if self._db:
                self._db.close()
                self._db = None


def line(data, key, limit=100, needed=False, label=None):
    """One line of text from a request."""
    v = data.get(key, "")
    if not isinstance(v, str) or len(v) > limit or any(ord(c) < 32 or ord(c) == 127 for c in v):
        raise UserError("%s must be one line of text with at most %d characters" % (label or key, limit))
    if needed and not v.strip():
        raise UserError("%s is missing" % (label or key))
    return v.strip()


def words(data, key, limit=2000, label=None):
    """Several lines of text."""
    v = data.get(key, "")
    if not isinstance(v, str) or len(v) > limit or any(ord(c) < 32 and c not in "\n\r\t" or ord(c) == 127 for c in v):
        raise UserError("%s must be text with at most %d characters" % (label or key, limit))
    return v.replace("\r\n", "\n").strip()


def flag(data, key, default=False):
    v = data.get(key, default)
    if not isinstance(v, bool):
        raise UserError("%s must be on or off" % key)
    return v


def whole(data, key, low, high, default=None):
    v = data.get(key, default)
    if v is None or isinstance(v, bool) or not isinstance(v, int) or not low <= v <= high:
        raise UserError("%s must be a whole number from %d to %d" % (key, low, high))
    return v


def among(data, key, choices, default=None):
    v = data.get(key, default)
    if v not in choices:
        raise UserError("bad choice for %s" % key)
    return v


def only(data, *keys):
    if not isinstance(data, dict) or set(data) - set(keys):
        raise UserError("bad request")
    return data
