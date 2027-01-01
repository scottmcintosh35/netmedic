"""The monitoring history: one SQLite file, monitor.db, in the data folder.

Every single test is kept for two days. Each one is also added to a value for its quarter of an hour, and those are kept
as long as the settings say, so that 90 days of ten targets need about ten megabytes. The ordinary rollback journal is
used and not WAL, because the data folder of a container may be on a network drive, where WAL does not work.

The file also holds incidents, notifications, early warnings, the devices and the other locations. A file of an older
version is upgraded in one transaction, after a copy of it was made.
"""
import json
import os
import shutil
import threading
import time

from .core import UserError
from .parts import VIRTUAL

try:
    import sqlite3
except ImportError:                                    # some very small Python installations leave it out
    sqlite3 = None

FILE = "monitor.db"
SCHEMA = 2
OLD_COPY = "monitor-before-1.5.0.db"                       # the file as it was before the upgrade; deleted after 30 days
SLOT, RAW_SECONDS = 900, 2 * 86400
MISSING = "This Python was installed without SQLite, so nothing can be recorded. Install the package python3-sqlite3 (or libsqlite3) and restart NetMedic."
# One entry for each version of the file: what it added.
TABLES = ["""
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
""", """
ALTER TABLE incident ADD COLUMN cid INTEGER;
ALTER TABLE incident ADD COLUMN noticed REAL;
ALTER TABLE incident ADD COLUMN cleared REAL;
CREATE INDEX incident_case ON incident (cid);
CREATE INDEX incident_news ON incident (id) WHERE cleared IS NULL;
CREATE TABLE cases (id INTEGER PRIMARY KEY, site INTEGER NOT NULL DEFAULT 0, rid INTEGER, root TEXT NOT NULL, name TEXT NOT NULL, part TEXT NOT NULL, start REAL NOT NULL, end REAL, planned INTEGER NOT NULL DEFAULT 0,
  cut INTEGER NOT NULL DEFAULT 0, parts TEXT, acked REAL, acked_by TEXT, resolution TEXT, resolved REAL, resolved_by TEXT);
CREATE INDEX cases_start ON cases (start);
CREATE UNIQUE INDEX cases_remote ON cases (site, rid);
CREATE TABLE case_note (id INTEGER PRIMARY KEY, cid INTEGER NOT NULL, time REAL NOT NULL, author TEXT NOT NULL, text TEXT NOT NULL);
CREATE INDEX case_note_case ON case_note (cid);
CREATE TABLE notice (id INTEGER PRIMARY KEY, time REAL NOT NULL, last REAL NOT NULL, count INTEGER NOT NULL DEFAULT 1, kind TEXT NOT NULL, severity TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL, detail TEXT,
  site INTEGER NOT NULL DEFAULT 0, device INTEGER, link TEXT, tag TEXT, technical INTEGER NOT NULL DEFAULT 0, acked REAL, acked_by TEXT);
CREATE INDEX notice_last ON notice (last);
CREATE TABLE notice_read (notice INTEGER NOT NULL, user TEXT NOT NULL, PRIMARY KEY (notice, user)) WITHOUT ROWID;
CREATE TABLE warning (id INTEGER PRIMARY KEY, key TEXT NOT NULL, kind TEXT NOT NULL, severity TEXT NOT NULL, basis TEXT NOT NULL, title TEXT NOT NULL, text TEXT NOT NULL, forecast TEXT, detail TEXT, link TEXT,
  level INTEGER NOT NULL DEFAULT 0, first REAL NOT NULL, last REAL NOT NULL, ended REAL, dismissed REAL, dismissed_by TEXT);
CREATE INDEX warning_key ON warning (key, ended);
CREATE TABLE certificate (key TEXT PRIMARY KEY, name TEXT NOT NULL, expires REAL, issuer TEXT, checked REAL NOT NULL, error TEXT);
CREATE TABLE port (iface TEXT NOT NULL, time REAL NOT NULL, speed INTEGER, duplex TEXT, errors INTEGER NOT NULL, packets INTEGER NOT NULL, PRIMARY KEY (iface, time)) WITHOUT ROWID;
CREATE TABLE speed (time REAL PRIMARY KEY, mbit REAL, ms REAL, bytes INTEGER, error TEXT);
CREATE TABLE device (id INTEGER PRIMARY KEY, name TEXT NOT NULL, text TEXT NOT NULL DEFAULT '', category TEXT NOT NULL, address TEXT NOT NULL DEFAULT '', mac TEXT UNIQUE, ip TEXT, location TEXT NOT NULL DEFAULT '',
  department TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '', important INTEGER NOT NULL DEFAULT 0, tell INTEGER NOT NULL DEFAULT 1, schedule TEXT, state TEXT NOT NULL DEFAULT 'known', source TEXT NOT NULL, created REAL NOT NULL, first REAL, last REAL, checked REAL);
CREATE TABLE device_log (id INTEGER PRIMARY KEY, device INTEGER NOT NULL, time REAL NOT NULL, author TEXT NOT NULL, text TEXT NOT NULL);
CREATE INDEX device_log_device ON device_log (device);
CREATE TABLE site (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, text TEXT NOT NULL DEFAULT '', department TEXT NOT NULL DEFAULT '', key TEXT NOT NULL, created REAL NOT NULL, seen REAL, stamp INTEGER NOT NULL DEFAULT 0, report TEXT);
CREATE TABLE day (site INTEGER NOT NULL, date TEXT NOT NULL, status TEXT NOT NULL, data TEXT NOT NULL, PRIMARY KEY (site, date)) WITHOUT ROWID;
CREATE TABLE log (id INTEGER PRIMARY KEY, time REAL NOT NULL, last REAL NOT NULL, count INTEGER NOT NULL, level TEXT NOT NULL, source TEXT NOT NULL, text TEXT NOT NULL);
"""]
# Delete the old values of each target. The first part jumps from target to target in the index; without it, SQLite reads the whole table every hour.
OLD = """WITH RECURSIVE every(id) AS (SELECT min(target) FROM %s UNION ALL SELECT (SELECT min(target) FROM %s WHERE target > id) FROM every WHERE id IS NOT NULL)
DELETE FROM %s WHERE target IN (SELECT id FROM every WHERE id IS NOT NULL) AND %s < ?"""
# What "delete the history" deletes. The devices, the locations and the journal stay.
DATA_TABLES = ("sample", "slot", "span", "incident", "message", "report", "target", "cases", "case_note", "notice", "notice_read", "warning", "certificate", "port", "speed", "day", "outage", "outage_hand", "case_event", "trail", "phone_slot")

OTHERS = ("port",) + VIRTUAL                           # kinds that older versions do not know


def stored(kind):
    """The kind as it is written into the file: see Store.all."""
    return "device" if kind in OTHERS else kind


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


class Database:
    """One SQLite file of the data folder: opened, checked, brought up to date, read and written."""
    file, schema, tables, words = "", 1, [], "The file"

    def __init__(self, folder, readonly=False):
        """Open the file, or make it. Raises StoreError; never deletes a file that it cannot read."""
        if not sqlite3:
            raise StoreError(MISSING)
        self.path, self.lock, self.note_text = os.path.join(folder, self.file), threading.RLock(), None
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
            self.note_text = "%s was damaged. It was kept as %s, and a new one was begun." % (self.words, os.path.basename(aside))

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
            version = self._version()
            if not version:
                self.db.execute("PRAGMA auto_vacuum = INCREMENTAL")
            if version < self.schema:
                self._upgrade(version)
        except (sqlite3.Error, StoreError):
            self.db.close()
            raise

    def _upgrade(self, version):
        """Bring an empty file or one of an older version up to date: completely, or not at all."""
        if version:
            self._before_upgrade()
        self.db.execute("BEGIN IMMEDIATE")
        try:
            for step in self.tables[version:]:
                for sql in step.split(";\n"):
                    if sql.strip():
                        self.db.execute(sql)
            self._after_upgrade(version)
            self.db.execute("PRAGMA user_version = %d" % self.schema)
            self.db.execute("COMMIT")
        except sqlite3.Error:
            if self.db.in_transaction:
                self.db.execute("ROLLBACK")
            raise

    def _before_upgrade(self):
        pass

    def _after_upgrade(self, version):
        """Inside the transaction, when the new tables are there. version: the one before."""

    def copy(self, where):
        """A complete copy of the file, also while it is in use."""
        os.close(os.open(where, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600))
        out = sqlite3.connect(where)
        try:
            with self.lock:
                self.db.backup(out)
        finally:
            out.close()

    def _version(self):
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version > self.schema:
            raise StoreError("%s was written by a newer version of NetMedic. It is left untouched; update NetMedic to use it." % self.words)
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

    def size(self):
        """Bytes in use, without the free pages that SQLite will fill again."""
        with self.lock:
            get = lambda name: self.all("PRAGMA " + name)[0][name]
            return (get("page_count") - get("freelist_count")) * get("page_size")


# Came with version 1.11. The number of the schema stays, so an older version can still open the file; it does not look at these tables.
# outage: what is known about an incident of this installation besides the plain facts. outage_hand: failures that somebody has put into another incident (into), or into one of their own.
# trail: what has changed in the network. basis: observed, or administrative if somebody has done it here.
# Came with version 1.12.1. device_net: the address that GLPI has supplied for a device (given), which stays a hint until the device was seen there, and the address of its web page if somebody has entered one.
# Came with version 1.17. address_plan: what an administrator has written down about the addresses of a network.
# Came with version 1.18. phone_set: the rules for extensions, and the voice networks. phone_ext: an extension that somebody has entered by hand ("" for none).
# phone_slot: what the pings to a phone have shown, in half hours.
# address_log: every address that a device had, and why it changed. It stays when the device is deleted, so that an old address can still be found.
MORE = """
CREATE TABLE IF NOT EXISTS outage (cid INTEGER PRIMARY KEY, detected REAL, updated REAL NOT NULL, suspect TEXT, said TEXT, root_name TEXT, root_kind TEXT, confirmed INTEGER NOT NULL DEFAULT 0, confidence INTEGER NOT NULL DEFAULT 0, severity TEXT, severity_by TEXT,
    assignee TEXT, assigned REAL, flaps INTEGER NOT NULL DEFAULT 0, level INTEGER NOT NULL DEFAULT 0, after INTEGER, total INTEGER NOT NULL DEFAULT 0, places TEXT NOT NULL DEFAULT '', departments TEXT NOT NULL DEFAULT '', kinds TEXT NOT NULL DEFAULT '', data TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS outage_hand (incident INTEGER PRIMARY KEY, into_case INTEGER, who TEXT NOT NULL, time REAL NOT NULL);
CREATE TABLE IF NOT EXISTS case_event (id INTEGER PRIMARY KEY, cid INTEGER NOT NULL, time REAL NOT NULL, kind TEXT NOT NULL, who TEXT NOT NULL DEFAULT '', text TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS case_event_case ON case_event (cid, time);
CREATE TABLE IF NOT EXISTS trail (id INTEGER PRIMARY KEY, time REAL NOT NULL, kind TEXT NOT NULL, basis TEXT NOT NULL, source TEXT NOT NULL, device INTEGER, born REAL, name TEXT NOT NULL DEFAULT '', part TEXT NOT NULL DEFAULT '', before TEXT, after TEXT,
    who TEXT NOT NULL DEFAULT '', location TEXT NOT NULL DEFAULT '', department TEXT NOT NULL DEFAULT '', severity TEXT NOT NULL DEFAULT 'information', text TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS trail_time ON trail (time);
CREATE INDEX IF NOT EXISTS trail_device ON trail (device, time);
CREATE TABLE IF NOT EXISTS mailing (id INTEGER PRIMARY KEY, data TEXT NOT NULL, last REAL, sent REAL, error TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS trail_state (source TEXT NOT NULL, ref TEXT NOT NULL, data TEXT NOT NULL, seen REAL NOT NULL, missing INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (source, ref)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS device_net (device INTEGER PRIMARY KEY, born REAL NOT NULL, given TEXT NOT NULL DEFAULT '', time REAL, url TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS address_log (id INTEGER PRIMARY KEY, time REAL NOT NULL, device INTEGER NOT NULL, born REAL NOT NULL, name TEXT NOT NULL, ip_before TEXT NOT NULL DEFAULT '', ip_after TEXT NOT NULL DEFAULT '', mac_before TEXT NOT NULL DEFAULT '', mac_after TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL, who TEXT NOT NULL DEFAULT '', reason TEXT NOT NULL DEFAULT '', batch TEXT NOT NULL DEFAULT '', verified INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS address_log_device ON address_log (device, time);
CREATE INDEX IF NOT EXISTS address_log_ip ON address_log (ip_after);
CREATE TABLE IF NOT EXISTS address_plan (net TEXT PRIMARY KEY, data TEXT NOT NULL, who TEXT NOT NULL, since REAL NOT NULL);
CREATE TABLE IF NOT EXISTS phone_set (key TEXT PRIMARY KEY, data TEXT NOT NULL, who TEXT NOT NULL, since REAL NOT NULL);
CREATE TABLE IF NOT EXISTS phone_ext (device INTEGER PRIMARY KEY, born REAL NOT NULL, ext TEXT NOT NULL, who TEXT NOT NULL, time REAL NOT NULL);
CREATE TABLE IF NOT EXISTS phone_slot (device INTEGER NOT NULL, born REAL NOT NULL, start INTEGER NOT NULL, tests INTEGER NOT NULL, answered INTEGER NOT NULL, gone INTEGER NOT NULL, pings INTEGER NOT NULL, lost INTEGER NOT NULL, ms_sum REAL NOT NULL, ms_max REAL, var_sum REAL NOT NULL, PRIMARY KEY (device, start)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS device_ip ON device (ip);
CREATE INDEX IF NOT EXISTS device_address ON device (address);
"""


class Store(Database):
    """The history of the monitoring."""
    file, schema, tables, words = FILE, SCHEMA, TABLES, "The history"

    def _open(self):
        super()._open()
        for sql in MORE.split(";\n"):
            if sql.strip():
                self.db.execute(sql)

    @property
    def note(self):
        return self.note_text

    def _before_upgrade(self):
        self._keep_copy()

    def _after_upgrade(self, version):
        if version == 1:
            self._old_incidents()

    def _keep_copy(self):
        """The upgrade cannot lose anything, but only a copy lets somebody return to the version before."""
        where = os.path.join(os.path.dirname(self.path), OLD_COPY)
        if os.path.exists(where) or shutil.disk_usage(os.path.dirname(self.path)).free < 2 * os.path.getsize(self.path) + (20 << 20):
            return
        try:
            self.copy(where)
        except (OSError, sqlite3.Error):
            if os.path.exists(where):
                os.unlink(where)

    def _old_incidents(self):
        """Interruptions from before there were incidents: each becomes one, together with those that it caused."""
        rows = [dict(r) for r in self.db.execute("SELECT i.id, i.start, i.end, i.planned, i.cut, i.cause, t.key, t.name, t.kind FROM incident i JOIN target t ON t.id = i.target WHERE i.kind = 'down' ORDER BY i.cause IS NOT NULL, i.start")]
        roots = []
        for r in rows:
            first = next((x for x in roots if r["cause"] == x["key"] and x["start"] - 900 <= r["start"] <= (x["end"] or 9e18) + 900), None)
            if not first:
                r["cid"] = self.db.execute("INSERT INTO cases (root, name, part, start, end, planned, cut) VALUES (?, ?, ?, ?, ?, ?, ?)", (r["key"], r["name"], r["kind"], r["start"], r["end"], r["planned"], r["cut"])).lastrowid
                first = r
                roots.append(r)
            else:
                self.db.execute("UPDATE cases SET start = min(start, ?), end = CASE WHEN end IS NULL OR ? IS NULL THEN NULL ELSE max(end, ?) END WHERE id = ?", (r["start"], r["end"], r["end"], first["cid"]))
            self.db.execute("UPDATE incident SET cid = ? WHERE id = ?", (first["cid"], r["id"]))
        self.db.execute("UPDATE incident SET noticed = ifnull(alerted, start), cleared = end WHERE end IS NOT NULL")      # nothing old appears as news

    def all(self, sql, *values):
        """The ports of switches are written as devices, because version 1.6.0 knows no other kind; their keys tell them apart."""
        rows = super().all(sql, *values)
        for r in rows:
            kind = str(r.get("key") or r.get("root") or "").partition(":")[0]
            if kind in OTHERS:
                for field in ("kind", "part"):
                    if r.get(field) == "device":
                        r[field] = kind
        return rows

    # --- what is watched, and what each test found ------------------------------------------------------

    def target(self, key, name, kind, icon, now):
        """The number of a target; a new one is added, and one that was watched before goes on."""
        row = self.one("SELECT * FROM target WHERE key = ?", key)
        if not row:
            return self.write(("INSERT INTO target (key, name, kind, icon, created) VALUES (?, ?, ?, ?, ?)", (key, name, stored(kind), icon, now)))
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
        for r in self.all("SELECT s.target, s.planned, s.start, s.end FROM target t CROSS JOIN span s ON s.target = t.id AND s.end >= ? AND s.start <= ? ORDER BY s.start", start, end):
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
        """{target: {"ms", "loss", "jitter", "tests", "failed"}} from the quarter-hour values. CROSS JOIN: first the targets, then of each only the wanted time; otherwise SQLite reads the whole table."""
        return {r["target"]: r for r in self.all("SELECT s.target, sum(ms_sum) / nullif(sum(ms_count), 0) AS ms, sum(loss_sum) / nullif(sum(loss_count), 0) AS loss, sum(jitter_sum) / nullif(sum(jitter_count), 0) AS jitter, "
                                                 "sum(tests) AS tests, sum(failed) AS failed FROM target t CROSS JOIN slot s ON s.target = t.id AND s.start > ? AND s.start < ? GROUP BY t.id", start - SLOT, end)}

    # --- size and age ---------------------------------------------------------------------------------------

    def oldest(self):
        return self.one("SELECT min(start) AS t FROM span")["t"]

    def clean_up(self, now, days, max_mb, report_months):
        """Delete what is older than the settings allow; then the oldest part of the rest until the file is small enough."""
        def cut(limit):
            self._seal(limit)
            self.write((OLD % ("slot", "slot", "slot", "start"), (limit,)), ("DELETE FROM span WHERE end < ?", (limit,)), ("UPDATE span SET start = ? WHERE start < ?", (limit, limit)),
                       ("DELETE FROM incident WHERE end < ?", (limit,)), (OLD % ("sample", "sample", "sample", "time"), (max(limit, now - RAW_SECONDS),)))
        cut(now - days * 86400)
        months, history = now - report_months * 30.5 * 86400, now - days * 86400
        self.write(("DELETE FROM address_log WHERE time < ? AND id NOT IN (SELECT max(id) FROM address_log GROUP BY device)", (now - max(days, 730) * 86400,)), ("DELETE FROM device_net WHERE device NOT IN (SELECT id FROM device)", ()))
        self.write(("DELETE FROM message WHERE created < ? AND next IS NULL", (now - 30 * 86400,)), ("DELETE FROM report WHERE end < ?", (months,)), ("DELETE FROM cases WHERE end < ?", (min(months, history),)),
                   ("DELETE FROM case_note WHERE cid NOT IN (SELECT id FROM cases)", ()),
                   ("DELETE FROM case_event WHERE cid NOT IN (SELECT id FROM cases)", ()), ("DELETE FROM outage WHERE cid NOT IN (SELECT id FROM cases)", ()), ("DELETE FROM outage_hand WHERE incident NOT IN (SELECT id FROM incident)", ()), ("DELETE FROM day WHERE date < ?", (time.strftime("%Y-%m-%d", time.gmtime(months)),)), ("DELETE FROM warning WHERE ended < ?", (min(months, history),)),
                   ("DELETE FROM notice WHERE last < ?", (history,)), ("DELETE FROM notice_read WHERE notice NOT IN (SELECT id FROM notice)", ()), ("DELETE FROM port WHERE time < ?", (history,)), ("DELETE FROM speed WHERE time < ?", (history,)),
                   ("DELETE FROM log WHERE last < ? OR id NOT IN (SELECT id FROM log ORDER BY last DESC LIMIT 300)", (now - 60 * 86400,)),
                   ("DELETE FROM target WHERE removed IS NOT NULL AND id NOT IN (SELECT target FROM span) AND id NOT IN (SELECT target FROM incident)", ()))
        for _ in range(60):
            oldest = self.oldest()
            if self.size() <= max_mb << 20 or not oldest or now - oldest < 86400:
                break
            cut(oldest + (now - oldest) / 10.0)
        old = os.path.join(os.path.dirname(self.path), OLD_COPY)
        if os.path.exists(old) and os.path.getmtime(old) < now - 30 * 86400:
            os.unlink(old)
        with self.lock:
            self.db.execute("PRAGMA incremental_vacuum").fetchall()

    def _seal(self, limit):
        """Before the single interruptions of an incident are deleted, write into it what was affected: incidents are kept longer."""
        for c in self.all("SELECT DISTINCT cid FROM incident WHERE end < ? AND cid IS NOT NULL", limit):
            self.write(("UPDATE cases SET parts = ? WHERE id = ? AND parts IS NULL", (json.dumps(self.parts(c["cid"])), c["cid"])))

    def parts(self, case):
        """What belonged to an incident of this installation, the oldest first."""
        return self.all("SELECT t.key, t.name, t.kind AS part, i.kind, i.start, i.end, i.detail, i.cut FROM incident i JOIN target t ON t.id = i.target WHERE i.cid = ? ORDER BY i.start, i.id", case)

    def clear(self):
        """Forget everything that was recorded."""
        self.write(*[("DELETE FROM " + t, ()) for t in DATA_TABLES])
        with self.lock:
            self.db.execute("PRAGMA incremental_vacuum").fetchall()
