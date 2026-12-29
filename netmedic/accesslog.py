"""The access log: who signed in, who was refused, and who changed what, in access.db.

It is a file of its own, so that it does not depend on the history of the monitoring. It holds no passwords, and no name
that nobody has: people sometimes type their password where the name belongs.
"""
import csv
import io
import os
import re
import sqlite3
import threading
import time
from urllib.parse import unquote

from . import journal
from .core import UserError

ACTIONS = [("signin", "Signed in"), ("refused", "Refused"), ("signout", "Signed out"), ("ended", "Session ended"), ("account", "Account changed"), ("access", "Role or sign-in changed"), ("settings", "Settings changed"),
           ("data", "Data changed or deleted"), ("backup", "Backup"), ("export", "Export")]
WAYS = {"main": "Main password", "own": "Account of NetMedic", "directory": "Directory", "sso": "Single sign-on", "": ""}
# (method, address, action, text) of what people change. The first that fits counts. No action: it is not worth an entry, or it writes one itself.
CHANGES = [(m, re.compile("^/api/" + p + "$"), a, t) for m, p, a, t in (
    ("POST", "(terminal|login.*|logout|sso/.*|solve|favorites|alerts/test|backup/check|sites/report|setup/test|me/second/begin|notices/.*|access/(directory|sso)/test|jobs(/\\w+/(stop|again|note))?|jobs|incidents/\\d+|warnings/\\d+|devices/import/check|connections/\\w+/(test|try|now|preview|import)|zabbix/\\d+|netbox/[0-9a-f]+|tickets(/link|/\\d+)?|ports/\\d+/read)", "", ""),
    ("POST", "settings", "settings", "Settings changed"), ("POST", "alerts", "settings", "Email or webhook changed"), ("POST", "mailings/\\d+/send", "settings", "Regular report sent now"), ("POST", "mailings.*", "settings", "Regular report entered or changed"), ("DELETE", "mailings/.*", "settings", "Regular report removed"), ("POST", "alerts/windows", "settings", "Maintenance window saved"), ("DELETE", "alerts/windows/.*", "settings", "Maintenance window deleted"),
    ("POST", "sites/reporting", "settings", "Connected to a main NetMedic"), ("DELETE", "sites/reporting", "settings", "Disconnected from the main NetMedic"), ("POST", "sites.*", "settings", "Location saved"), ("DELETE", "sites/.*", "settings", "Location removed"),
    ("POST", "connections/snmp/profiles.*", "settings", "SNMP access saved"), ("DELETE", "connections/snmp/profiles/.*", "settings", "SNMP access deleted"), ("POST", "connections/try/.*", None, ""), ("POST", "connections/new/.*", "settings", "Connection added"), ("POST", "virtual/protection/.*", "settings", "Backup protection changed"), ("POST", "virtual/guests/\\d+/policy", "data", "Backup policy of a guest changed"), ("POST", "virtual/(guests|nodes)/\\d+/device", "data", "Guest or node joined with a device"), ("POST", "virtual/review/import", None, ""), ("POST", "meraki/devices/\\d+/device", "data", "Meraki device joined with a device"), ("POST", "meraki/review/import", None, ""), ("POST", "connections/.*", "settings", "Connection changed"), ("DELETE", "connections/.*", "settings", "Connection and its settings deleted"),
    ("POST", "ports/\\d+", "settings", "SNMP of a device set up"), ("DELETE", "ports/\\d+", "settings", "SNMP of a device turned off"), ("POST", "ports/.*", "data", "Settings of a switch port changed"),
    ("POST", "setup.*", "settings", "Setup assistant"), ("POST", "accounts", "account", "Account saved"), ("DELETE", "accounts/.*", "account", "Account deleted"), ("POST", "me/password", "account", "Changed their own password"), ("POST", "me/second/confirm", "account", "Turned on the second step"), ("POST", "me/second/off", "account", "Turned off the second step"),
    ("POST", "me/second/codes", "account", "Made new recovery codes"),
    ("DELETE", "me/sessions/.*", "ended", "Ended a session of their own"), ("DELETE", "access/sessions/.*", "ended", "Ended a session"), ("POST", "access/block", "account", "Name blocked or released"),
    ("POST", "access/roles", "access", "Role saved"), ("DELETE", "access/roles/.*", "access", "Role deleted"), ("POST", "access/rules", "access", "Rules for signing in changed"), ("POST", "access/directory", "access", "Settings of the directory changed"), ("POST", "access/sso", "access", "Settings of single sign-on changed"),
    ("POST", "widgets|boards/default|boards/\\d+", None, ""), ("POST", "boards/\\d+/share", "data", "Dashboard shared, or not any more"), ("POST", "boards.*", "data", "Dashboard changed"), ("DELETE", "boards/.*", "data", "Dashboard deleted"),
    ("POST", "device/\\d+/notes", None, ""), ("DELETE", "device/\\d+/notes/.*", "data", "Note about a device deleted"), ("POST", "dependencies/refresh", None, ""), ("POST", "dependencies.*", "data", "Dependency entered or changed"), ("DELETE", "dependencies/.*", "data", "Dependency deleted"), ("POST", "map/layout", None, ""), ("POST", "map/.*", "data", "Network map changed"), ("DELETE", "map/.*", "data", "Taken off the network map"), ("POST", "walls/\\d+/screens", "settings", "Screen connected to a wallboard"), ("POST", "walls/\\d+/here", "settings", "This browser became a screen of a wallboard"), ("DELETE", "walls/\\d+/screens/.*", "settings", "Screen of a wallboard removed"), ("POST", "walls.*", "settings", "Wallboard saved"), ("DELETE", "walls/.*", "settings", "Wallboard deleted"),
    ("POST", "page/offers.*", "settings", "Status page: service changed"), ("DELETE", "page/offers/.*", "settings", "Status page: service removed"), ("POST", "page/news.*", "settings", "Status page: announcement posted or changed"), ("DELETE", "page/news/.*", "settings", "Status page: announcement deleted"), ("POST", "page", "settings", "Status page: settings changed"),
    ("POST", "brand/try", None, ""), ("POST", "brand", "settings", "Branding changed"), ("POST", "brand/.*", "settings", "Picture of the branding uploaded"), ("DELETE", "brand", "settings", "Branding set back"), ("DELETE", "brand/.*", "settings", "Picture of the branding removed"),
    ("POST", "services", "data", "Saved service changed"), ("DELETE", "services/.*", "data", "Saved service deleted"), ("DELETE", "history", "data", "All stored runs deleted"), ("DELETE", "jobs/.*", "data", "Stored run deleted"),
    ("DELETE", "monitor", "data", "The history of the monitoring was deleted"), ("POST", "baselines", "data", "Baseline saved"), ("DELETE", "baselines/.*", "data", "Baseline deleted"), ("DELETE", "files/.*", "data", "File deleted"),
    ("POST", "files/.*", "data", "File uploaded"), ("DELETE", "incidents/.*", "data", "Note of an incident deleted"), ("DELETE", "system/journal", "data", "The list of errors was emptied"), ("POST", "about/\\d+", "data", "Device joined with an entry of another system, or separated from it"), ("POST", "devices.*", "data", "Device saved"), ("DELETE", "devices.*", "data", "Device or entry deleted"),
    ("POST", "backup", "backup", "Backup made"), ("POST", "backup/upload", "backup", "Backup uploaded"), ("POST", "backup/restore", "backup", "Backup restored"), ("DELETE", "backup/.*", "backup", "Backup deleted"),
    ("POST", ".*", "data", "Changed something"), ("DELETE", ".*", "data", "Deleted something"))]
MAX_ROWS, PAGE, TOGETHER = 200000, 50, 600             # the same refusal within ten minutes is one entry with a number
TABLE = """CREATE TABLE IF NOT EXISTS event (id INTEGER PRIMARY KEY, time REAL NOT NULL, last REAL NOT NULL, count INTEGER NOT NULL DEFAULT 1, name TEXT NOT NULL, how TEXT NOT NULL, address TEXT NOT NULL,
    action TEXT NOT NULL, text TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS event_time ON event (last)"""


def change_of(method, path, sent):
    """(action, text, detail) for a request that has changed something, or None. sent: the JSON that came with it; only names and the keys of settings are taken from it, never a value that could be secret."""
    action, text = next((a, t) for m, p, a, t in CHANGES if m == method and p.match(path))
    if not action:
        return None
    rest, detail = path.split("/")[3:], []
    if text in ("Changed something", "Deleted something"):
        detail.append(path)
    elif method == "DELETE" and rest:
        detail.append(unquote(rest[-1]))
    for k in ("name", "id"):
        if isinstance(sent.get(k), (str, int)) and not isinstance(sent.get(k), bool) and str(sent[k]) not in detail:
            detail.append(str(sent[k])[:100])
            break
    if path.startswith(("/api/ports/", "/api/about/", "/api/virtual/")):
        detail.append("/".join(rest))
    if method == "POST" and path.startswith("/api/connections/") and "/profiles" not in path:
        detail.append(rest[0])
    if path in ("/api/settings", "/api/alerts", "/api/access/rules", "/api/access/directory", "/api/access/sso") or path.startswith("/api/connections/") and "/profiles" not in path:
        detail.append(", ".join(sorted("%s.%s" % (k, x) if isinstance(v, dict) else k for k, v in sent.items() for x in (v if isinstance(v, dict) else [0]))))
    elif path == "/api/accounts":
        for k, words in (("role", "role %s"), ("password", "new password"), ("blocked", "blocked"), ("change", "has to choose a new password"), ("until", "until %s"), ("sites", "only the locations %s")):
            if sent.get(k):
                detail.append(words % (sent[k],) if "%s" in words else words)
        detail += ["the second step was removed"] * (sent.get("second") is False)
    elif path == "/api/access/block":
        detail.append("blocked" if sent.get("on") else "released")
    elif path == "/api/backup/restore":
        detail.append(", ".join(str(p) for p in sent.get("parts") or []))
    return action, text, ", ".join(d for d in detail if d)[:1000]


class AccessLog:
    def __init__(self, folder):
        self.path, self.lock, self.db, self.cleaned = os.path.join(folder, "access.db"), threading.Lock(), None, 0.0
        try:
            self._open()
        except sqlite3.DatabaseError as e:
            if isinstance(e, sqlite3.OperationalError):
                journal.note("access", "The access log cannot be opened: %s" % e)
                return
            aside = "%s.damaged-%s" % (self.path, time.strftime("%Y%m%d-%H%M%S"))
            try:
                os.replace(self.path, aside)
                self._open()
                journal.note("access", "The access log was damaged. It was kept as %s, and a new one was begun." % os.path.basename(aside))
            except (OSError, sqlite3.Error) as e:
                journal.note("access", "The access log cannot be opened: %s" % e)
        except OSError as e:
            journal.note("access", "The access log cannot be opened: %s" % e.strerror)

    def _open(self):
        os.close(os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600))
        self.db = sqlite3.connect(self.path, timeout=10, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        if self.db.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok":
            self.db.close()
            raise sqlite3.DatabaseError("malformed")
        for sql in TABLE.split(";\n"):
            self.db.execute(sql)

    def close(self):
        with self.lock:
            if self.db:
                self.db.close()
                self.db = None

    def add(self, action, text, name="", how="", address="", detail="", now=None):
        """Add an entry. A log that cannot be written is reported, but keeps nobody out: otherwise a full disk would."""
        now = now or time.time()
        name, text, detail = str(name)[:200], str(text)[:300], str(detail)[:1000]
        with self.lock:
            if not self.db:
                return
            try:
                if action == "refused":
                    same = self.db.execute("SELECT id FROM event WHERE action = 'refused' AND name = ? AND how = ? AND address = ? AND text = ? AND detail = ? AND time > ? ORDER BY id DESC LIMIT 1", (name, how, address, text, detail, now - TOGETHER)).fetchone()
                    if same:
                        self.db.execute("UPDATE event SET count = count + 1, last = ? WHERE id = ?", (now, same["id"]))
                        return
                self.db.execute("INSERT INTO event (time, last, name, how, address, action, text, detail) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (now, now, name, how, address, action, text, detail))
            except sqlite3.Error as e:
                journal.note("access", "The access log cannot be written: %s" % e)

    def clean(self, days, now=None):
        """Once an hour: forget what is older than wanted."""
        now = now or time.time()
        with self.lock:
            if not self.db or 0 <= now - self.cleaned < 3600:
                return
            self.cleaned = now
            try:
                self.db.execute("DELETE FROM event WHERE last < ?", (now - days * 86400,))
                self.db.execute("DELETE FROM event WHERE id <= (SELECT max(id) FROM event) - ?", (MAX_ROWS,))
            except sqlite3.Error as e:
                journal.note("access", "The access log cannot be cleaned up: %s" % e)

    def _where(self, text, action, name, start, end):
        if action not in [""] + [a for a, _ in ACTIONS] or len(text) > 200 or len(name) > 200:
            raise UserError("bad request")
        where, values = ["1"], []
        for word in text.split()[:8]:
            like = "%" + word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            where.append("(" + " OR ".join("%s LIKE ? ESCAPE '\\'" % f for f in ("name", "address", "text", "detail")) + ")")
            values += [like] * 4
        for field, value in (("action = ?", action or None), ("name = ? COLLATE NOCASE", name or None), ("last >= ?", start), ("time < ?", end)):
            if value is not None:
                where.append(field)
                values.append(value)
        return " AND ".join(where), values

    def _rows(self, sql, values):
        with self.lock:
            if not self.db:
                raise UserError("the access log cannot be opened; System Health says why")
            try:
                return [dict(r) for r in self.db.execute(sql, values)]
            except sqlite3.Error as e:
                raise UserError("the access log cannot be read: %s" % e)

    def search(self, text="", action="", name="", start=None, end=None, page=0):
        where, values = self._where(text, action, name, start, end)
        total = self._rows("SELECT count(*) AS n FROM event WHERE " + where, values)[0]["n"]
        rows = self._rows("SELECT * FROM event WHERE %s ORDER BY last DESC, id DESC LIMIT %d OFFSET %d" % (where, PAGE, max(0, page) * PAGE), values)
        return {"total": total, "page": max(0, page), "pages": (total + PAGE - 1) // PAGE, "events": [dict(r, how_text=WAYS.get(r["how"], r["how"])) for r in rows], "actions": ACTIONS}

    def table(self, when, **filters):
        """Everything that fits as a table for a spreadsheet, the newest first. when: how to write a time."""
        where, values = self._where(filters.get("text", ""), filters.get("action", ""), filters.get("name", ""), filters.get("start"), filters.get("end"))
        out, names = io.StringIO(), dict(ACTIONS)
        w = csv.writer(out)
        w.writerow(["Time", "Last time", "Number", "Name", "Way", "Address", "What", "Text", "Details"])
        safe = lambda v: "'" + v if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v          # a spreadsheet must not run it as a formula
        for r in self._rows("SELECT * FROM event WHERE %s ORDER BY last DESC, id DESC" % where, values):
            w.writerow([when(r["time"]), when(r["last"]), r["count"]] + [safe(str(v)) for v in (r["name"], WAYS.get(r["how"], r["how"]), r["address"], names.get(r["action"], r["action"]), r["text"], r["detail"])])
        return out.getvalue()
