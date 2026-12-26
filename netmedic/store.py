"""The monitoring history: one SQLite file, monitor.db, in the data folder.

Every single test is kept for two days. Each one is also added to a value for its quarter of an hour, and those are kept
as long as the settings say, so that 90 days of ten targets need about ten megabytes. The ordinary rollback journal is
used and not WAL, because the data folder of a container may be on a network drive, where WAL does not work.
"""
import os
import threading
import time

from .core import UserError

try:
    import sqlite3
except ImportError:                                    # some very small Python installations leave it out
    sqlite3 = None

FILE = "monitor.db"
SCHEMA = 1
SLOT, RAW_SECONDS = 900, 2 * 86400
MISSING = "This Python was installed without SQLite, so nothing can be recorded. Install the package python3-sqlite3 (or libsqlite3) and restart NetMedic."
TABLES = """
CREATE TABLE target (id INTEGER PRIMARY KEY, key TEXT NOT NULL UNIQUE, name TEXT NOT NULL, kind TEXT NOT NULL, icon TEXT, created REAL NOT NULL, removed REAL);
CREATE TABLE sample (target INTEGER NOT NULL, time REAL NOT NULL, ok INTEGER NOT NULL, ms REAL, loss REAL, jitter REAL, PRIMARY KEY (target, time)) WITHOUT ROWID;
CREATE TABLE slot (target INTEGER NOT NULL, start INTEGER NOT NULL, tests INTEGER NOT NULL, failed INTEGER NOT NULL, ms_count INTEGER NOT NULL, ms_sum REAL NOT NULL, ms_min REAL, ms_max REAL,
  loss_count INTEGER NOT NULL, loss_sum REAL NOT NULL, jitter_count INTEGER NOT NULL, jitter_sum REAL NOT NULL, PRIMARY KEY (target, start)) WITHOUT ROWID;
CREATE TABLE span (id INTEGER PRIMARY KEY, target INTEGER NOT NULL, planned INTEGER NOT NULL, start REAL NOT NULL, end REAL NOT NULL);
CREATE INDEX span_end ON span (target, end);
CREATE TABLE incident (id INTEGER PRIMARY KEY, target INTEGER NOT NULL, kind TEXT NOT NULL, start REAL NOT NULL, end REAL, seen REAL NOT NULL, detail TEXT, cause TEXT, planned INTEGER NOT NULL DEFAULT 0,
  cut INTEGER NOT NULL DEFAULT 0, alerted REAL, reminded REAL, recovered REAL);
CREATE INDEX incident_start ON incident (start);
CREATE TABLE message (id INTEGER PRIMARY KEY, created REAL NOT NULL, channel TEXT NOT NULL, kind TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL, tries INTEGER NOT NULL DEFAULT 0, next REAL, sent REAL, error TEXT);
CREATE TABLE report (id TEXT PRIMARY KEY, kind TEXT NOT NULL, start REAL NOT NULL, end REAL NOT NULL, created REAL NOT NULL, data TEXT NOT NULL);
"""
DATA_TABLES = ("sample", "slot", "span", "incident", "message", "report", "target")


class StoreError(UserError):
    """The history cannot be read or written. Tests go on; the page says what is wrong."""


def explain(e):
    text = str(e)
    if "full" in text:
        return "The disk of the NetMedic server is full, so nothing new can be recorded."
    if "readonly" in text or "unable to open" in text:
        return "NetMedic may not write to its data folder, so nothing can be recorded."
    if "locked" in text:
        return "The history is in use by another program. NetMedic tries again by itself."
    if "malformed" in text or "not a database" in text:
        return "The history file is damaged. Restart NetMedic: it keeps the damaged file under another name and begins a new one."
    return "The history cannot be used: %s" % text


class Store:
    def __init__(self, folder, readonly=False):
        """Open the history, or make it. Raises StoreError; never deletes a file that it cannot read."""
        if not sqlite3:
            raise StoreError(MISSING)
        self.path, self.lock, self.note = os.path.join(folder, FILE), threading.RLock(), None
        if readonly:
            if not os.path.exists(self.path):
                raise StoreError("there is no monitoring history in %s" % folder)
            self.db = self._connect("file:%s?mode=ro" % self.path.replace("%", "%25").replace("?", "%3f").replace("#", "%23"), uri=True)
            self._version()
            return
        try:
            self._open()
        except sqlite3.DatabaseError as e:
            if isinstance(e, sqlite3.OperationalError):    # no permission, a full disk, locked: the file itself may be fine
                raise StoreError(explain(e))
            aside = "%s.damaged-%s" % (self.path, time.strftime("%Y%m%d-%H%M%S"))
            os.replace(self.path, aside)
            self._open()
            self.note = "The history file was damaged. It was kept as %s, and a new one was begun." % os.path.basename(aside)

    def _connect(self, where, uri=False):
        db = sqlite3.connect(where, timeout=10, check_same_thread=False, isolation_level=None, uri=uri)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA temp_store = MEMORY")
        return db

    def _open(self):
        os.close(os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600))          # SQLite gives its journal the same permissions
        self.db = self._connect(self.path)
        try:
            if self.db.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok":
                raise sqlite3.DatabaseError("malformed")
            if not self._version():
                self.db.execute("PRAGMA auto_vacuum = INCREMENTAL")
                self.db.executescript("BEGIN;" + TABLES + "PRAGMA user_version = %d; COMMIT;" % SCHEMA)
        except (sqlite3.Error, StoreError):
            self.db.close()
            raise

    def _version(self):
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA:
            raise StoreError("The history was written by a newer version of NetMedic. It is left untouched; update NetMedic to use it.")
        return version

    def close(self):
        with self.lock:
            self.db.close()

    def all(self, sql, *values):
        with self.lock:
            try:
                return [dict(r) for r in self.db.execute(sql, values)]
            except sqlite3.Error as e:
                raise StoreError(explain(e))

    def one(self, sql, *values):
        rows = self.all(sql, *values)
        return rows[0] if rows else None

    def write(self, *steps):
        """Several (sql, values) in one transaction: all of them or none. Returns the id of the last new row."""
        with self.lock:
            try:
                self.db.execute("BEGIN IMMEDIATE")
                try:
                    last = None
                    for sql, values in steps:
                        last = self.db.execute(sql, values).lastrowid
                    self.db.execute("COMMIT")
                    return last
                except sqlite3.Error:
                    if self.db.in_transaction:
                        self.db.execute("ROLLBACK")
                    raise
            except sqlite3.Error as e:
                raise StoreError(explain(e))

    # --- what is watched, and what each test found ------------------------------------------------------

    def target(self, key, name, kind, icon, now):
        """The number of a target; a new one is added, and one that was watched before goes on."""
        row = self.one("SELECT * FROM target WHERE key = ?", key)
        if not row:
            return self.write(("INSERT INTO target (key, name, kind, icon, created) VALUES (?, ?, ?, ?, ?)", (key, name, kind, icon, now)))
        if (row["name"], row["icon"], row["removed"]) != (name, icon, None):
            self.write(("UPDATE target SET name = ?, icon = ?, removed = NULL WHERE id = ?", (name, icon, row["id"])))
        return row["id"]

    def remove(self, target, now):
        self.write(("UPDATE target SET removed = ? WHERE id = ? AND removed IS NULL", (now, target)))

    def add(self, target, now, ok, ms=None, loss=None, jitter=None, planned=False, gap=180):
        """One finished test. `gap`: a longer silence before it is time that nobody watched."""
        start, failed = int(now // SLOT * SLOT), int(not ok)
        last = self.one("SELECT id, planned, end FROM span WHERE target = ? ORDER BY end DESC LIMIT 1", target)
        steps = [("INSERT OR REPLACE INTO sample VALUES (?, ?, ?, ?, ?, ?)", (target, now, int(ok), ms, loss, jitter)),
                 ("INSERT OR IGNORE INTO slot VALUES (?, ?, 0, 0, 0, 0, NULL, NULL, 0, 0, 0, 0)", (target, start)),
                 ("UPDATE slot SET tests = tests + 1, failed = failed + ? WHERE target = ? AND start = ?", (failed, target, start))]
        if ms is not None:
            steps.append(("UPDATE slot SET ms_count = ms_count + 1, ms_sum = ms_sum + ?, ms_min = min(ifnull(ms_min, ?), ?), ms_max = max(ifnull(ms_max, ?), ?) WHERE target = ? AND start = ?", (ms, ms, ms, ms, ms, target, start)))
        if loss is not None:
            steps.append(("UPDATE slot SET loss_count = loss_count + 1, loss_sum = loss_sum + ? WHERE target = ? AND start = ?", (loss, target, start)))
        if jitter is not None:
            steps.append(("UPDATE slot SET jitter_count = jitter_count + 1, jitter_sum = jitter_sum + ? WHERE target = ? AND start = ?", (jitter, target, start)))
        if last and last["end"] <= now <= last["end"] + gap:
            if last["planned"] == int(planned):
                steps.append(("UPDATE span SET end = ? WHERE id = ?", (now, last["id"])))
            else:                                          # maintenance begins or ends: no hole between the two
                steps.append(("INSERT INTO span (target, planned, start, end) VALUES (?, ?, ?, ?)", (target, int(planned), last["end"], now)))
        else:
            steps.append(("INSERT INTO span (target, planned, start, end) VALUES (?, ?, ?, ?)", (target, int(planned), now, now)))
        self.write(*steps)

    def spans(self, start, end):
        """When each target was watched: {target: ([(from, to)], [(from, to) in maintenance])}."""
        out = {}
        for r in self.all("SELECT target, planned, start, end FROM span WHERE end >= ? AND start <= ? ORDER BY start", start, end):
            out.setdefault(r["target"], ([], []))[r["planned"]].append((max(start, r["start"]), min(end, r["end"])))
        return out

    def incidents(self, start, end, target=None):
        return self.all("SELECT i.*, t.key, t.name, t.kind AS part, t.icon FROM incident i JOIN target t ON t.id = i.target WHERE i.start <= ? AND ifnull(i.end, ?) >= ?" + (" AND i.target = ?" if target else "") +
                        " ORDER BY i.start DESC, i.id DESC", *([end, end, start] + ([target] if target else [])))

    def series(self, target, start, end, step):
        """Points for a graph: [{"t", "ms", "low", "high", "loss", "jitter", "tests", "failed"}]. step 0: every single test."""
        if not step:
            return [{"t": r["time"], "ms": r["ms"], "low": r["ms"], "high": r["ms"], "loss": r["loss"], "jitter": r["jitter"], "tests": 1, "failed": 1 - r["ok"]}
                    for r in self.all("SELECT * FROM sample WHERE target = ? AND time BETWEEN ? AND ? ORDER BY time", target, start, end)]
        if step < SLOT:
            return self.all("SELECT CAST(time / ? AS INTEGER) * ? AS t, avg(ms) AS ms, min(ms) AS low, max(ms) AS high, avg(loss) AS loss, avg(jitter) AS jitter, count(*) AS tests, sum(1 - ok) AS failed "
                            "FROM sample WHERE target = ? AND time BETWEEN ? AND ? GROUP BY 1 ORDER BY 1", step, step, target, start, end)
        return self.all("SELECT start / ? * ? AS t, sum(ms_sum) / nullif(sum(ms_count), 0) AS ms, min(ms_min) AS low, max(ms_max) AS high, sum(loss_sum) / nullif(sum(loss_count), 0) AS loss, "
                        "sum(jitter_sum) / nullif(sum(jitter_count), 0) AS jitter, sum(tests) AS tests, sum(failed) AS failed FROM slot WHERE target = ? AND start > ? AND start <= ? GROUP BY 1 ORDER BY 1",
                        step, step, target, start - SLOT, end)

    def averages(self, start, end):
        """{target: {"ms", "loss", "jitter", "tests", "failed"}} from the quarter-hour values."""
        return {r["target"]: r for r in self.all("SELECT target, sum(ms_sum) / nullif(sum(ms_count), 0) AS ms, sum(loss_sum) / nullif(sum(loss_count), 0) AS loss, sum(jitter_sum) / nullif(sum(jitter_count), 0) AS jitter, "
                                                 "sum(tests) AS tests, sum(failed) AS failed FROM slot WHERE start > ? AND start < ? GROUP BY target", start - SLOT, end)}

    # --- size and age ---------------------------------------------------------------------------------------

    def size(self):
        """Bytes in use, without the free pages that SQLite will fill again."""
        with self.lock:
            get = lambda name: self.all("PRAGMA " + name)[0][name]
            return (get("page_count") - get("freelist_count")) * get("page_size")

    def oldest(self):
        return self.one("SELECT min(start) AS t FROM span")["t"]

    def clean_up(self, now, days, max_mb, report_months):
        """Delete what is older than the settings allow; then the oldest part of the rest until the file is small enough."""
        def cut(limit):
            self.write(("DELETE FROM slot WHERE start < ?", (limit,)), ("DELETE FROM span WHERE end < ?", (limit,)), ("UPDATE span SET start = ? WHERE start < ?", (limit, limit)),
                       ("DELETE FROM incident WHERE end < ?", (limit,)), ("DELETE FROM sample WHERE time < ?", (max(limit, now - RAW_SECONDS),)))
        cut(now - days * 86400)
        self.write(("DELETE FROM message WHERE created < ? AND next IS NULL", (now - 30 * 86400,)), ("DELETE FROM report WHERE end < ?", (now - report_months * 30.5 * 86400,)),
                   ("DELETE FROM target WHERE removed IS NOT NULL AND id NOT IN (SELECT target FROM span) AND id NOT IN (SELECT target FROM incident)", ()))
        for _ in range(60):
            oldest = self.oldest()
            if self.size() <= max_mb << 20 or not oldest or now - oldest < 86400:
                break
            cut(oldest + (now - oldest) / 10.0)
        with self.lock:
            self.db.execute("PRAGMA incremental_vacuum").fetchall()

    def clear(self):
        """Forget everything that was recorded."""
        self.write(*[("DELETE FROM " + t, ()) for t in DATA_TABLES])
        with self.lock:
            self.db.execute("PRAGMA incremental_vacuum").fetchall()
