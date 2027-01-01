"""What the connections to other systems have in common: their settings, their data, and the way NetMedic talks to them.

Every connection is off until an administrator turns it on, and only reads until writing is allowed as well. Its settings are
a file of their own that only the owner can read. Passwords and tokens are never sent back to the browser, logged or put into
an error text, and a stored one never goes to another address than the one it was entered for.

What is read from other systems is kept in connect.db, apart from the history of the monitoring: that file stays as it was in
version 1.6.0, so that a step back loses nothing.
"""
import http.client
import json
import os
import re
import socket
import threading
import time
from urllib.parse import urlencode, urlsplit

from . import journal, ldap, linkhealth, settings
from .core import VERSION, UserError
from .privacy import HIDDEN, safe_note
from .store import Database
from .timelimit import Whole
from .workers import Workers

FILE = "connect.db"
TABLES = ["""
CREATE TABLE service (name TEXT PRIMARY KEY, tried REAL, worked REAL, error TEXT, fails INTEGER NOT NULL DEFAULT 0, next REAL, info TEXT);
CREATE TABLE link (service TEXT NOT NULL, ref TEXT NOT NULL, device INTEGER NOT NULL, born REAL NOT NULL, how TEXT NOT NULL, time REAL NOT NULL, PRIMARY KEY (service, ref));
CREATE UNIQUE INDEX link_device ON link (service, device);
CREATE TABLE remote (service TEXT NOT NULL, kind TEXT NOT NULL, ref TEXT NOT NULL, name TEXT NOT NULL, data TEXT NOT NULL, seen REAL NOT NULL, PRIMARY KEY (service, kind, ref));
CREATE TABLE problem (event TEXT PRIMARY KEY, trigger TEXT, host TEXT, name TEXT NOT NULL, severity INTEGER NOT NULL, start REAL NOT NULL, end REAL, acked INTEGER NOT NULL DEFAULT 0, suppressed INTEGER NOT NULL DEFAULT 0, data TEXT, seen REAL NOT NULL);
CREATE INDEX problem_start ON problem (start);
CREATE INDEX problem_host ON problem (host);
CREATE TABLE finding (key TEXT PRIMARY KEY, kind TEXT NOT NULL, device INTEGER, ref TEXT, name TEXT NOT NULL, field TEXT, ours TEXT, theirs TEXT, text TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'open', first REAL NOT NULL, last REAL NOT NULL, decided REAL, decided_by TEXT, result TEXT);
CREATE TABLE change (id INTEGER PRIMARY KEY, time REAL NOT NULL, service TEXT NOT NULL, who TEXT NOT NULL, action TEXT NOT NULL, target TEXT NOT NULL, before TEXT, after TEXT, ok INTEGER NOT NULL, detail TEXT);
CREATE INDEX change_time ON change (time);
CREATE TABLE ticket (id INTEGER PRIMARY KEY, ref TEXT UNIQUE, mark TEXT NOT NULL UNIQUE, number TEXT, url TEXT, subject TEXT NOT NULL, status TEXT, closed INTEGER NOT NULL DEFAULT 0, priority TEXT, assignee TEXT, state TEXT NOT NULL, auto INTEGER NOT NULL DEFAULT 0,
  created REAL NOT NULL, changed REAL, checked REAL, who TEXT NOT NULL, data TEXT, tries INTEGER NOT NULL DEFAULT 0, next REAL, error TEXT);
CREATE TABLE ticket_about (ticket INTEGER NOT NULL, kind TEXT NOT NULL, ref TEXT NOT NULL, noted REAL, PRIMARY KEY (ticket, kind, ref)) WITHOUT ROWID;
CREATE INDEX ticket_about_ref ON ticket_about (kind, ref);
CREATE TABLE ticket_log (id INTEGER PRIMARY KEY, ticket INTEGER NOT NULL, time REAL NOT NULL, who TEXT NOT NULL, action TEXT NOT NULL, text TEXT NOT NULL);
CREATE TABLE agent (device INTEGER PRIMARY KEY, born REAL NOT NULL, setup TEXT NOT NULL, tried REAL, worked REAL, error TEXT, kind TEXT, fails INTEGER NOT NULL DEFAULT 0, up REAL, state TEXT);
CREATE TABLE nic (id INTEGER PRIMARY KEY, device INTEGER NOT NULL, name TEXT NOT NULL, ifindex INTEGER NOT NULL, role TEXT NOT NULL DEFAULT '', watch INTEGER NOT NULL DEFAULT 0, important INTEGER NOT NULL DEFAULT 0, note TEXT NOT NULL DEFAULT '', setup TEXT, state TEXT, seen REAL NOT NULL, UNIQUE (device, name));
CREATE TABLE traffic (nic INTEGER NOT NULL, time REAL NOT NULL, secs REAL NOT NULL, input REAL, output REAL, errors REAL, discards REAL, speed REAL, up INTEGER, PRIMARY KEY (nic, time)) WITHOUT ROWID;
CREATE TABLE traffic_slot (nic INTEGER NOT NULL, start INTEGER NOT NULL, secs REAL NOT NULL, input REAL NOT NULL, output REAL NOT NULL, top_in REAL, top_out REAL, errors REAL NOT NULL, discards REAL NOT NULL, speed REAL, down REAL NOT NULL, PRIMARY KEY (nic, start)) WITHOUT ROWID;
CREATE TABLE nic_event (id INTEGER PRIMARY KEY, device INTEGER NOT NULL, nic INTEGER, time REAL NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL);
CREATE INDEX nic_event_nic ON nic_event (nic, time);
CREATE INDEX nic_event_device ON nic_event (device, time);
CREATE TABLE trap (id INTEGER PRIMARY KEY, time REAL NOT NULL, last REAL NOT NULL, count INTEGER NOT NULL DEFAULT 1, source TEXT NOT NULL, device INTEGER, oid TEXT NOT NULL, title TEXT NOT NULL, text TEXT NOT NULL, category TEXT NOT NULL, severity TEXT NOT NULL, version TEXT NOT NULL, detail TEXT, mark TEXT NOT NULL,
  planned INTEGER NOT NULL DEFAULT 0, incident INTEGER);
CREATE INDEX trap_last ON trap (last);
"""]
# Came with the connection to GLPI. The number of the schema stays, so that version 1.7 can still open the file; it does not look at these tables.
PEOPLE = ("user", "text")                              # what GLPI says about a device and may name a person
MORE = """
CREATE TABLE IF NOT EXISTS wazuh_issue (id INTEGER PRIMARY KEY AUTOINCREMENT, signature TEXT UNIQUE, last REAL, level INTEGER, payload TEXT, quiet INTEGER, ack TEXT, muted REAL, current INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS wazuh_extra (kind TEXT PRIMARY KEY, payload TEXT);
CREATE TABLE IF NOT EXISTS sync_round (id INTEGER PRIMARY KEY, service TEXT NOT NULL, time REAL NOT NULL, seconds REAL NOT NULL, got INTEGER, changed INTEGER, problem TEXT, error TEXT);
CREATE INDEX IF NOT EXISTS sync_round_service ON sync_round (service, id);
CREATE TABLE IF NOT EXISTS certificate (service TEXT PRIMARY KEY, url TEXT NOT NULL, time REAL NOT NULL, end REAL, issuer TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS phone_rule (id INTEGER PRIMARY KEY, url TEXT NOT NULL, subnet TEXT NOT NULL, since REAL NOT NULL);
CREATE TABLE IF NOT EXISTS net_rule (id INTEGER PRIMARY KEY, data TEXT NOT NULL, who TEXT NOT NULL, since REAL NOT NULL, last REAL, matches INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS fact (device INTEGER NOT NULL, born REAL NOT NULL, field TEXT NOT NULL, value TEXT NOT NULL, source TEXT NOT NULL, ref TEXT NOT NULL, time REAL NOT NULL, synced REAL NOT NULL, who TEXT NOT NULL, chosen INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (device, field)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS enrich (id INTEGER PRIMARY KEY, batch TEXT NOT NULL, time REAL NOT NULL, who TEXT NOT NULL, device INTEGER NOT NULL, born REAL NOT NULL, name TEXT NOT NULL, field TEXT NOT NULL, before TEXT NOT NULL, fact TEXT, after TEXT NOT NULL, source TEXT NOT NULL, ref TEXT NOT NULL, undone REAL, undone_by TEXT);
CREATE INDEX IF NOT EXISTS enrich_batch ON enrich (batch);
CREATE INDEX IF NOT EXISTS enrich_device ON enrich (device, time);
CREATE TABLE IF NOT EXISTS ignored (device INTEGER NOT NULL, born REAL NOT NULL, field TEXT NOT NULL, ours TEXT NOT NULL, theirs TEXT NOT NULL, who TEXT NOT NULL, time REAL NOT NULL, PRIMARY KEY (device, field)) WITHOUT ROWID;
"""
MISSING = object()                                     # an address under /api/ that does not exist
LIMIT, TIMEOUT = 32 << 20, 20                          # bytes of an answer; seconds
WHOLE = 3                                              # so many times TIMEOUT may one answer take from its beginning to its end
WAITS = [60, 120, 300, 600, 1800, 3600]                # seconds until the next try after failures in a row
LOCAL = ("localhost", "127.0.0.1", "::1")


class Refused(UserError):
    """The other side answered, and said no. status: of HTTP; wait: seconds that it asked for; code: its own word for it."""

    def __init__(self, text, status=0, wait=None, code=""):
        super().__init__(text)
        self.status, self.wait, self.code = status, wait, code


class Unsure(UserError):
    """The connection broke after the request was sent: nobody knows whether it was carried out."""


class Links(Database):
    file, schema, tables = FILE, 1, TABLES
    words = "The data of the connections"

    def _open(self):
        super()._open()
        for sql in MORE.split(";\n"):
            if sql.strip():
                self.db.execute(sql)

    def device_links(self, service, devices):
        """{ref: device} of the links whose device still exists. devices: {id: when it was entered}; SQLite may give a number a second time."""
        return {r["ref"]: r["device"] for r in self.all("SELECT * FROM link WHERE service = ?", service) if devices.get(r["device"]) == r["born"]}

    def link(self, service, ref, device, born, how, now):
        self.write(("DELETE FROM link WHERE service = ? AND (ref = ? OR device = ?)", (service, str(ref), device)), ("INSERT INTO link VALUES (?, ?, ?, ?, ?, ?)", (service, str(ref), device, born, how, now)))

    def note(self, now, service, who, action, target, before=None, after=None, ok=True, detail=""):
        """One entry in the list of everything that NetMedic wrote to another system."""
        text = lambda v: None if v is None else safe_note(v if isinstance(v, str) else json.dumps(v, sort_keys=True))[:4000]
        return self.write(("INSERT INTO change (time, service, who, action, target, before, after, ok, detail) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (now, service, who, action, target[:300], text(before), text(after), int(ok), safe_note(detail)[:1000])))


# --- settings ----------------------------------------------------------------------------------------------------------------
# A field is (group, key, kind, default, label, help, choices or limits), as in settings.py. More kinds here: "secret", "key" (a private key: a secret of several lines), "pem", "text" (several lines), "address", "numbers" (of devices),
# "pick" and "picks" (one or several of what the other side knows, see Service.picks), "rules" (rows that the service checks itself) and "kept" (never on the page, and never taken from it).

def clean(fields, data, old):
    """The settings as they are stored. Raises UserError and changes nothing if anything is wrong."""
    known = {f[1]: f for f in fields if f[2] != "kept"}
    if not isinstance(data, dict) or set(data) - set(known):
        raise UserError("bad request")
    out = dict(old)
    for key, v in data.items():
        _, _, kind, _, label, _, extra = known[key]
        if kind == "secret":
            if v is not None and (not isinstance(v, str) or len(v) > 1000 or re.search(r"[\x00-\x1f\x7f]", v)):
                raise UserError("%s must be one line of text" % label)
            out[key] = "" if v is None else v.strip() or old[key]
        elif kind == "key":
            if v is not None and (not isinstance(v, str) or len(v) > 60000):
                raise UserError("%s must be text" % label)
            out[key] = "" if v is None else v.strip() or old[key]
        elif kind in ("pem", "text"):
            if not isinstance(v, str) or len(v) > (60000 if kind == "pem" else 4000):
                raise UserError("%s is too long" % label)
            out[key] = v.strip()
            if kind == "pem" and out[key]:
                ldap.context(out[key])
        elif kind == "address":
            out[key] = web_address(v, label)
        elif kind == "numbers":
            if not isinstance(v, list) or len(v) > 2000 or any(isinstance(n, bool) or not isinstance(n, int) for n in v):
                raise UserError("bad choice for %s" % label)
            out[key] = sorted(set(v))
        elif kind in ("pick", "picks"):
            for x in [v] if kind == "pick" else v if isinstance(v, list) and len(v) <= 1000 else [None]:
                if not isinstance(x, str) or len(x) > 200 or re.search(r"[\x00-\x1f\x7f]", x):
                    raise UserError("bad choice for %s" % label)
            out[key] = v.strip() if kind == "pick" else list(dict.fromkeys(x for x in v if x))
        elif kind == "rules":
            if not isinstance(v, list) or len(v) > 100 or any(not isinstance(r, dict) or any(not isinstance(x, str) or len(x) > 200 for x in r.values()) for r in v):
                raise UserError("bad request")
            out[key] = v
        else:
            out[key] = settings._clean(kind, v, extra, label)
    return out


def web_address(v, label):
    if not isinstance(v, str) or len(v) > 500:
        raise UserError("%s must be text" % label)
    v = v.strip().rstrip("/")
    if v:
        try:
            u = urlsplit(settings.web_url(v))
        except UserError as e:
            raise UserError("%s: %s" % (label, e))
        if u.query or u.fragment:
            raise UserError("%s has no ? or #" % label)
    return v


def form(fields, values):
    """The fields for the page, with the values that may be shown."""
    out = []
    for g, key, kind, default, label, text, extra in fields:
        if kind == "kept":
            continue
        f = {"group": g, "key": key, "kind": kind, "default": default, "label": label, "help": text, "choices": [list(c) for c in extra] if kind in ("choice", "many") else None, "range": list(extra) if kind == "number" else None, "free": extra == "free"}
        out.append(dict(f, set=bool(values[key])) if kind in ("secret", "key") else dict(f, value=values[key]))
    return out


# --- talking to other systems ----------------------------------------------------------------------------------------------------

def request(url, ca="", plain=False, method=None, form=None, data=None, headers=None, body=None, kind=None, timeout=None):
    """(status, headers, the JSON of the answer or None). A redirect is not followed. plain: http without encryption is allowed.

    Raises UserError if nothing was sent, and Unsure if the connection broke after a request that may have changed something."""
    u, timeout = urlsplit(settings.web_url(url)), timeout or TIMEOUT
    if u.scheme.lower() == "http":
        if not plain and u.hostname not in LOCAL:
            raise UserError("the address begins with http://, so the password or token could be read on the way; use https://, or allow it in the settings")
        con = http.client.HTTPConnection(u.hostname, u.port, timeout=timeout)
    else:
        con = http.client.HTTPSConnection(u.hostname, u.port, timeout=timeout, context=ldap.context(ca))
    head = dict({"Accept": "application/json", "User-Agent": "netmedic/" + VERSION}, **(headers or {}))
    if form is not None:
        body, kind = urlencode(form), "application/x-www-form-urlencoded"
    elif data is not None:
        body, kind = json.dumps(data), "application/json"
    if kind:
        head["Content-Type"] = kind
    method = method or ("GET" if body is None else "POST")
    sent = False
    try:
        with Whole(con, WHOLE * timeout):
            con.connect()
            sent = True
            con.request(method, (u.path or "/") + ("?" + u.query if u.query else ""), body.encode() if isinstance(body, str) else body, head)
            r = con.getresponse()
            got = r.read(LIMIT + 1)
            if r.length and len(got) <= LIMIT:             # it announced more than it sent
                raise http.client.IncompleteRead(b"")
    except (OSError, http.client.HTTPException) as e:
        words = "%s: %s" % (u.hostname, ldap.why_not(e) if isinstance(e, OSError) else "its answer broke off" if isinstance(e, http.client.IncompleteRead) else "it sent something that is not a web page")
        raise (Unsure if sent and method != "GET" else UserError)(words)
    if len(got) > LIMIT:
        raise UserError("%s: the answer is too large" % u.hostname)
    if 300 <= r.status < 400:
        e = Refused("%s sends us to another address (%s); enter the address where it really is" % (u.hostname, urlsplit(r.getheader("Location") or "").hostname or "without saying which"), r.status)
        e.to = r.getheader("Location") or ""                # only for a caller that knows which addresses it may follow
        raise e
    try:
        answer = json.loads(got.decode("utf-8")) if got.strip() else None
    except ValueError:
        answer = None
    return r.status, r.headers, answer


def patience(headers):
    """How many seconds the other side wants us to wait, or None."""
    text = (headers.get("Retry-After") or "").strip()
    return min(86400, int(text)) if re.match(r"^\d{1,7}$", text) else None


def without(text, *secrets):
    """An error text of another system: one line, without anything that was sent to it in secret."""
    text = str(text)
    for s in sorted({s for s in secrets if s and len(s) > 3}, key=len, reverse=True):
        text = text.replace(s, HIDDEN)
    return safe_note(re.sub(r"\s+", " ", text))[:300]


# --- one connection --------------------------------------------------------------------------------------------------------------------

class Service:
    """The part of Zabbix, NetBox and Zoho Desk that is the same: settings, state, and what runs in the background."""
    name = title = ""
    fields, where = [], ("url",)                       # where: the settings that say to whom a secret belongs
    groups = []                                        # (group, heading, text) of the fields, in their order
    writes = False                                     # can it change anything in the other system?

    def __init__(self, links):
        self.links, self.lock, self.busy, self.again, self.damaged = links, threading.RLock(), False, False, False
        self.path = os.path.join(links.data, self.name + ".json")
        self.load()

    def load(self):
        self.set, self.damaged = {f[1]: f[3] for f in self.fields}, False
        try:
            with open(self.path, encoding="utf-8") as f:
                stored = self.inward(json.load(f))
            self.set = self.check(dict(self.set, **{k: v for k, v in stored.items() if k in self.set}))
        except FileNotFoundError:
            pass
        except (OSError, ValueError, AttributeError, TypeError, UserError):
            self.damaged = True                            # as if it were off, until somebody saves it again

    def inward(self, stored):
        """What the file says, as settings. A connection may keep its secrets encrypted on the disk."""
        return stored

    def outward(self, values):
        """The settings as they are written to the file."""
        return values

    def check(self, s):
        """Raise UserError if these settings do not fit together. Returns them."""
        return s

    def secrets(self):
        return [f[1] for f in self.fields if f[2] in ("secret", "key", "kept")]

    def cleaned(self, data):
        out = clean(self.fields, data, self.set)
        if [out[k] for k in self.where] != [self.set[k] for k in self.where]:
            for k in self.secrets():
                if not (isinstance(data.get(k), str) and data[k].strip()):
                    out[k] = {f[1]: f[3] for f in self.fields}[k]            # a stored password never goes to another address
        return self.check(out)

    def save(self, data):
        with self.lock:
            self.keep(self.cleaned(data))

    def keep(self, out):
        """Store settings that were checked, and use them from now on."""
        with self.lock:
            settings.write_json(self.path, self.outward({k: v for k, v in out.items() if v != {f[1]: f[3] for f in self.fields}[k]}))
            moved = [out[k] for k in self.where] != [self.set[k] for k in self.where]
            self.set, self.damaged = out, False
        if self.links.used() or self.on:
            if moved:
                self.moved()
            self.links.db.write(("UPDATE service SET next = NULL, fails = 0, error = NULL WHERE name = ?", (self.name,)))
        self.links.wake()

    # --- backups

    needs = {}                                         # {switch: (the secrets without which it cannot be on,)}

    def for_backup(self, private):
        """What differs from the beginning. Without private, the secrets are only named, so that a restore can use those of now."""
        first = {f[1]: f[3] for f in self.fields}
        out = {k: v for k, v in self.set.items() if v != first[k]}
        if not private:
            out["left_out"] = [k for k in self.secrets() if isinstance(first[k], str) and out.pop(k, "")]
        return out

    def fitting(self, stored):
        """(the settings that a backup means, [the secrets that are missing]). A secret that was left out stays as it is now if it is for the same server; what cannot work without one is turned off."""
        first, kept, left = {f[1]: f[3] for f in self.fields}, {f[1] for f in self.fields if f[2] == "kept"}, stored.get("left_out", [])
        out = clean(self.fields, {k: v for k, v in stored.items() if k not in kept and k != "left_out"}, first)
        for k in kept & set(stored):
            if type(stored[k]) not in ((str,) if isinstance(first[k], str) else (int, float)) or len(str(stored[k])) > 2000:
                raise UserError("bad request")
            out[k] = stored[k]
        same, missing = [out[k] for k in self.where] == [self.set[k] for k in self.where], []
        for k in self.secrets():
            if k in left:
                out[k] = self.set[k] if same else ""
                missing += [k] * (not out[k])
        for k, secrets in self.needs.items():
            if set(secrets) & set(missing):
                out[k] = False
        return self.check(out), missing

    def differs(self, stored):
        """Would a restore of this change anything here?"""
        return self.fitting(stored)[0] != self.set

    def restore(self, stored):
        """Take the settings of a backup over. None: there were none."""
        if stored is None:
            return self.forget()
        self.keep(self.fitting(stored)[0])

    def moved(self):
        """It is another server now: nothing that was read from the old one is true any more."""
        db = self.links.db
        db.write(("DELETE FROM link WHERE service = ?", (self.name,)), ("DELETE FROM remote WHERE service = ?", (self.name,)), ("DELETE FROM service WHERE name = ?", (self.name,)))

    @property
    def on(self):
        return bool(self.set.get("on")) and not self.damaged

    def every(self):
        """Seconds between two rounds."""
        return self.set.get("every", 5) * 60

    def state(self):
        """How the connection is: {"on", "status", "text", "worked", "tried", "error"}."""
        r = (self.links.used() and self.links.db.one("SELECT * FROM service WHERE name = ?", self.name)) or {}
        late = self.on and r.get("worked") and time.time() - r["worked"] > 3 * self.every() + 600
        status, words = ("problem", "The settings are damaged; save them again") if self.damaged else ("untested", "Turned off") if not self.on else ("problem" if not r.get("worked") or late else "attention", "Does not work now") if r.get("error") else ("untested", "Not tried yet") if not r.get("worked") else ("healthy", "Connected")
        return {"id": self.name, "title": self.title, "on": self.on, "status": status, "text": words, "worked": r.get("worked"), "tried": r.get("tried"), "error": r.get("error"), "next": r.get("next"), "busy": self.busy, "info": json.loads(r["info"]) if r.get("info") else {}}

    def picks(self, key):
        """[[value, name]] to choose from for a field of the kind "pick", "picks" or "rules"."""
        return []

    def view(self):
        fields = [dict(f, choices=self.picks(f["key"])) if f["kind"] in ("pick", "picks", "rules") else f for f in form(self.fields, self.set)]
        return dict(self.state(), damaged=self.damaged, groups=self.groups, testable=hasattr(self, "try_settings"), syncs=self.name in self.links.services, writes=self.writes, fields=fields)

    # --- in the background

    def due(self, now):
        if not self.on or self.busy:
            return False
        r = self.links.db.one("SELECT next FROM service WHERE name = ?", self.name)
        return not r or not r["next"] or r["next"] <= now or r["next"] > now + 90000          # the clock was set back

    def also(self, now):
        """What has to be done more often than the synchronization."""

    def round(self, now):
        """One synchronization. Returns what is worth knowing about the other side, as a dictionary."""
        raise NotImplementedError

    def marks(self):
        """{record: a mark of its content}, to count what a round has changed."""
        return linkhealth.marks(self.links.db, self.name)

    def run(self):
        """One round, and what came of it. Never raises."""
        now = time.time()
        try:
            before = self.marks()
            info = self.round(now) or {}
            self.links.db.write(("INSERT OR REPLACE INTO service (name, tried, worked, error, fails, next, info) VALUES (?, ?, ?, NULL, 0, ?, ?)", (self.name, now, time.time(), now + self.every(), json.dumps(info))))
            linkhealth.wrote(self.links.db, self.name, now, time.time() - now, before, after=self.marks())
            if self.links.trail:
                self.links.trail.safely(self.links.trail.read, self.name, now, info)
        except UserError as e:
            self.failed(e, now)
        except Exception as e:
            journal.trouble(self.title)
            self.failed(UserError("internal error: %s" % type(e).__name__), now)
        finally:
            try:
                linkhealth.look(self, self.links.db, now)
            except Exception:                              # what is only for the overview never stops the synchronization
                journal.trouble(self.title)
            self.busy = False
            if self.again:                                 # something changed while it was reading
                self.again = False
                self.links.db.write(("UPDATE service SET next = NULL WHERE name = ?", (self.name,)))

    def failed(self, e, now):
        try:
            old = self.links.db.one("SELECT * FROM service WHERE name = ?", self.name) or {"worked": None, "fails": 0, "info": None}
            text, fails = without(e, *[self.set[k] for k in self.secrets()]), old["fails"] + 1
            wait = max(getattr(e, "wait", None) or 0, min(WAITS[min(fails, len(WAITS)) - 1], max(self.every(), 60) if fails == 1 else 3600))
            self.links.db.write(("INSERT OR REPLACE INTO service (name, tried, worked, error, fails, next, info) VALUES (?, ?, ?, ?, ?, ?, ?)", (self.name, now, old["worked"], text, fails, now + wait, old["info"])))
            linkhealth.wrote(self.links.db, self.name, now, time.time() - now, error=linkhealth.Trouble(e, text))
            if fails == 3:
                journal.note(self.title, text, "warning")
        except UserError as e:
            journal.note(self.title, e)

    def forget(self):
        """Turn it off and delete its settings and what was read from it."""
        with self.lock:
            if os.path.exists(self.path):
                os.unlink(self.path)
            self.load()
        if self.links.used():
            self.moved()


class Connections:
    """All connections of this installation, and the threads in which they work."""

    def __init__(self, monitor, data, log=None):
        self.monitor, self.data, self.log, self._db, self.lock, self.pool, self.cleaned = monitor, data, log, None, threading.RLock(), None, 0.0
        self.services, self.parts = {}, []                 # parts: what else has a tick(settings, now)
        self.virtual = None                                # the clusters and backup servers, see virtual.py
        self.ports = self.traps = self.logs = self.traffic = self.trail = None        # trail: writes down what has changed, see trail.py; set by web.py
        self.notes = None                                  # tells if somebody has written a note about a device; set by web.py
        self._awaited = (0.0, frozenset())

    def all(self):
        return list(self.services.values()) + self.parts

    def named(self, name):
        return next((x for x in self.all() if x.name == name), None)

    def stop(self):
        for p in self.parts:
            p.rest()
        with self.lock:
            if self.pool:
                self.pool.stop()
        if self.virtual:
            self.virtual.close()
        if "meraki" in self.services:
            self.services["meraki"].close()
        self.close()

    # --- the file

    def used(self):
        """Is there a file? Without any connection none is made."""
        return bool(self._db) or os.path.exists(os.path.join(self.data, FILE))

    @property
    def db(self):
        with self.lock:
            if not self._db:
                self._db = Links(self.data)
                if self._db.note_text:
                    journal.note("connections", self._db.note_text, "warning")
            return self._db

    def close(self):
        with self.lock:
            if self._db:
                self._db.close()
                self._db = None

    def reload(self):
        """Files were replaced by a restore."""
        self.close()
        if self.virtual:
            self.virtual.reload()
        if "meraki" in self.services:
            self.services["meraki"].close()
        for x in self.all():
            x.load()

    # --- backups

    def for_backup(self, private):
        """The settings of every connection, which devices belong to what, and how switches are read. Whether there is anything at all, the caller sees in "services" and "links"."""
        out = {"services": {x.name: x.for_backup(private) for x in self.all() if os.path.exists(x.path) and not x.damaged}, "links": [], "agents": [], "ports": []}
        if self.used():
            born = self.born()
            mine = lambda rows: [r for r in rows if r["device"] < 0 or born.get(r["device"]) == r["born"]]
            out["links"] = mine(self.db.all("SELECT service, ref, device, born, how, time FROM link ORDER BY service, ref"))
            out["agents"] = mine(self.db.all("SELECT device, born, setup FROM agent ORDER BY device"))
            out["ports"] = self.db.all("SELECT device, name, role, watch, important, note, setup FROM nic WHERE role != '' OR watch != 0 OR important != 0 OR note != '' OR ifnull(setup, '{}') NOT IN ('{}', '{\"high\": 0}') ORDER BY device, id")
            # what came from GLPI: only named when there is any, so that version 1.7 can read the backups of everybody else. Who uses a device stays out like a password does
            for table, key in (("fact", "facts"), ("ignored", "ignored")):
                rows = mine(self.db.all("SELECT * FROM %s ORDER BY device, field" % table))
                if rows:
                    out[key] = [r for r in rows if private or r["field"] not in PEOPLE]
                    if not private:
                        out["left_out"] = list(PEOPLE)
            rules = self.db.all("SELECT data, who, since, last, matches FROM net_rule ORDER BY id")
            if rules:
                out["net_rules"] = rules
        extra = self.virtual.for_backup() if self.virtual else None
        if extra:
            out["virtual"] = extra
        return out

    def meant(self, name, stored=None):
        """The connection that a backup means: that of now, or one like it if there is none."""
        return self.named(name) or (self.virtual.absent(name, stored) if self.virtual else None)

    def checked(self, content):
        """The same after a look at every value. Raises UserError, KeyError, TypeError or ValueError."""
        plain = lambda r, kinds: {k: r[k] if type(r[k]) in kind and len(str(r[k])) <= 4000 else self._bad() for k, kind in kinds.items()}
        number, text = (int,), (str,)
        out = {"services": {}, "links": [plain(r, {"service": text, "ref": text, "device": number, "born": (int, float), "how": text, "time": (int, float)}) for r in content["links"]], "agents": [plain(r, {"device": number, "born": (int, float), "setup": text}) for r in content["agents"]],
               "ports": [plain(r, {"device": number, "name": text, "role": text, "watch": number, "important": number, "note": text, "setup": (str, type(None))}) for r in content["ports"]]}
        facts = {"device": number, "born": (int, float), "field": text, "value": text, "source": text, "ref": text, "time": (int, float), "synced": (int, float), "who": text, "chosen": number}
        ignored = {"device": number, "born": (int, float), "field": text, "ours": text, "theirs": text, "who": text, "time": (int, float)}
        out.update({k: [plain(r, kinds) for r in content[k]] for k, kinds in (("facts", facts), ("ignored", ignored)) if k in content})
        if "left_out" in content:
            out["left_out"] = list(PEOPLE) if content["left_out"] == list(PEOPLE) else self._bad()
        if "net_rules" in content:
            from . import netrules
            out["net_rules"] = [plain(r, {"data": text, "who": text, "since": (int, float), "last": (int, float, type(None)), "matches": number}) for r in content["net_rules"]]
            for r in out["net_rules"]:
                netrules.clean(json.loads(r["data"]))
        for r in out["agents"]:
            if not isinstance(json.loads(r["setup"]), dict):
                self._bad()
        for name, stored in content["services"].items():
            x = self.meant(name, stored)
            if not x or not isinstance(stored, dict) or not isinstance(stored.get("left_out", []), list):
                self._bad()
            x.fitting(stored)
            out["services"][name] = stored
        if "virtual" in content:
            out["virtual"] = self.virtual.checked(content["virtual"])
        return out

    @staticmethod
    def _bad():
        raise ValueError("bad value")

    def missing(self, content):
        """{name of a connection: [the secrets that somebody has to enter again]} after a restore of this."""
        return {x.title: m for x, m in ((x, x.fitting(v)[1]) for x, v in ((self.meant(k, v), v) for k, v in content["services"].items())) if m}

    def restore(self, content):
        """Put the settings of a backup in the place of those of now. Devices that do not exist any more are left out."""
        ours = {x.name for x in self.virtual.all()} if self.virtual else set()
        for x in self.all():
            if x.name in ("meraki", "wazuh", "logs", "traffic") and x.name not in content["services"]:
                continue                                   # a backup from before 1.13.0 does not know it: it stays as it is
            if x.name not in ours and (x.name in content["services"] or os.path.exists(x.path)):
                x.restore(content["services"].get(x.name))
        if self.virtual:
            self.virtual.restore(content)
        if self.used() or content["links"] or content["agents"] or content.get("facts") or content.get("ignored") or content.get("net_rules"):
            born, db = self.born(), self.db
            if "net_rules" in content:
                db.write(("DELETE FROM net_rule", ()), *[("INSERT INTO net_rule (data, who, since, last, matches) VALUES (?, ?, ?, ?, ?)", [r[k] for k in ("data", "who", "since", "last", "matches")]) for r in content["net_rules"]])
            mine = lambda rows: [r for r in rows if born.get(r["device"]) == r["born"]]
            for table, key in (("fact", "facts"), ("ignored", "ignored")):
                if key in content:
                    db.write(("DELETE FROM %s%s" % (table, " WHERE field NOT IN ('user', 'text')" if content.get("left_out") else ""), ()), *[("INSERT OR REPLACE INTO %s (%s) VALUES (%s)" % (table, ", ".join(r), ", ".join("?" * len(r))), list(r.values())) for r in mine(content[key])])
            db.write(("DELETE FROM link", ()), *[("INSERT OR IGNORE INTO link VALUES (?, ?, ?, ?, ?, ?)", (r["service"], r["ref"], r["device"], r["born"], r["how"], r["time"])) for r in content["links"] if r["device"] < 0 or born.get(r["device"]) == r["born"]])
            agents = {r["device"]: r for r in mine(content["agents"])}
            for r in db.all("SELECT device FROM agent"):
                if r["device"] not in agents:
                    db.write(("DELETE FROM agent WHERE device = ?", (r["device"],)))
            db.write(*[("INSERT INTO agent (device, born, setup) VALUES (?, ?, ?) ON CONFLICT (device) DO UPDATE SET born = excluded.born, setup = excluded.setup", (r["device"], r["born"], r["setup"])) for r in agents.values()])
            db.write(("UPDATE nic SET role = '', watch = 0, important = 0, note = '', setup = NULL", ()),
                     *[s for r in content["ports"] if r["device"] in agents for s in (("INSERT INTO nic (device, name, ifindex, seen) SELECT ?, ?, 0, ? WHERE NOT EXISTS (SELECT 1 FROM nic WHERE device = ? AND name = ?)", (r["device"], r["name"], time.time(), r["device"], r["name"])),
                       ("UPDATE nic SET role = ?, watch = ?, important = ?, note = ?, setup = ? WHERE device = ? AND name = ?", (r["role"], r["watch"], r["important"], r["note"], r["setup"], r["device"], r["name"])))])
        if self.ports:
            self.ports.agents = None
            self.ports.live.clear()
            self.ports.follow()

    def swap(self, path):
        """The file of a backup with traffic, problems, differences and tickets takes the place of the present one. The list of what was written to other systems stays complete."""
        with self.lock:
            changes = self.db.all("SELECT * FROM change ORDER BY id") if self.used() else []
            self.close()
            new = Links(os.path.dirname(path))
            try:
                if changes:
                    new.write(("DELETE FROM change", ()), *[("INSERT INTO change (%s) VALUES (%s)" % (", ".join(r), ", ".join("?" * len(r))), list(r.values())) for r in changes])
                new.write(("UPDATE ticket SET state = 'withdrawn', next = NULL, error = 'A backup was restored before it was sent' WHERE state IN ('waiting', 'sending', 'unsure')", ()), ("UPDATE service SET next = NULL", ()))
            finally:
                new.close()
            where = os.path.join(self.data, FILE)
            for end in ("-wal", "-shm"):
                if os.path.exists(where + end):
                    os.unlink(where + end)
            os.replace(path, where)

    def other_history(self):
        """The incidents were replaced by older ones, without the file of the connections: a number may mean another incident now."""
        if self.used():
            store = self.monitor.store
            for r in self.db.all("SELECT ticket_about.ref, ticket_about.ticket, ticket.created FROM ticket_about JOIN ticket ON ticket.id = ticket_about.ticket WHERE kind = 'case'"):
                c = store.one("SELECT start FROM cases WHERE id = ?", int(r["ref"])) if store else None
                if not c or c["start"] > r["created"]:
                    self.db.write(("DELETE FROM ticket_about WHERE ticket = ? AND kind = 'case' AND ref = ?", (r["ticket"], r["ref"])))
            self.db.write(("DELETE FROM ticket_about WHERE kind = 'warning'", ()))

    # --- devices of NetMedic

    def born(self):
        """{number: when it was entered} of the devices."""
        store = self.monitor.store
        return {d["id"]: d["created"] for d in store.all("SELECT id, created FROM device")} if store else {}

    def awaited(self):
        """The numbers of imported devices that the next scan may find. Asked for every row of a list, so the answer is kept for a moment."""
        from . import glpi_import
        now, (until, out) = time.monotonic(), self._awaited
        if now >= until:
            out = glpi_import.awaited(self)
            self._awaited = (now + 10, out)
        return out

    def changed(self):
        self._awaited = (0.0, frozenset())

    def remarked(self, device):
        return bool(self.notes and self.notes(device))

    # --- in the background

    def wake(self):
        self.monitor.refresh()

    def hurry(self, x):
        """Synchronize now instead of at the next time."""
        x.again = x.busy
        self.db.write(("UPDATE service SET next = NULL WHERE name = ?", (x.name,)))
        self.tick(settings.current(), time.time())

    def submit(self, job, *args):
        with self.lock:
            self.pool = self.pool or Workers(8, "connections")
        self.pool.submit(job, *args)

    def tick(self, s, now):
        """Called every few seconds by the loop of the monitoring. Returns the seconds after which it wants to be called again, or None."""
        active = [x for x in self.services.values() if x.on]
        if "meraki" in self.services and not self.services["meraki"].on:
            self.services["meraki"].rest()
        wants = [p for p in self.parts if p.on]
        if not active and not wants:
            for p in self.parts:
                p.rest()
            if self.virtual:
                self.virtual.watch.tick(s, now)
            return None
        try:
            if not self.monitor._claim():
                return None                                # another NetMedic works with this folder
            for x in active:
                with x.lock:
                    if x.due(now):
                        x.busy = True
                        self.submit(x.run)
                x.also(now)
            if self.virtual:
                self.virtual.watch.tick(s, now)
            for p in self.parts:
                if p.on:
                    p.tick(s, now)
                else:
                    p.rest()
            if not 0 <= now - self.cleaned < 3600:
                self.cleaned = now
                self.clean_up(s, now)
        except UserError as e:
            journal.note("connections", e)
            return 60.0
        return 5.0

    def clean_up(self, s, now):
        """Forget what belongs to devices that no longer exist, and what is too old."""
        db, born, old = self.db, self.born(), now - s["monitor_days"] * 86400
        for r in db.all("SELECT service, ref, device, born FROM link"):
            if born and r["device"] > 0 and born.get(r["device"]) != r["born"]:
                db.write(("DELETE FROM link WHERE service = ? AND ref = ?", (r["service"], r["ref"])))
        db.write(("DELETE FROM problem WHERE end < ?", (old,)), ("DELETE FROM finding WHERE state != 'open' AND last < ?", (old,)), ("DELETE FROM change WHERE time < ?", (min(old, now - 730 * 86400),)))
        if self.virtual:
            self.virtual.clean_up(s, now)
        for x in self.all():
            x.clean_up(db, s, now, born) if hasattr(x, "clean_up") else None
        with db.lock:
            db.db.execute("PRAGMA incremental_vacuum").fetchall()

    def audit(self, action, text, name, detail=""):
        """What NetMedic wrote to another system also belongs into the access log. action: "data" or "settings"."""
        if self.log:
            self.log.add(action, text, name, "", "", safe_note(detail))

    def changes(self, service, limit=200):
        return self.db.all("SELECT * FROM change WHERE service = ? ORDER BY id DESC LIMIT ?", service, limit) if self.used() else []


def installed(monitor, data, log=None):
    """The connections that this version knows."""
    from .desk import Desk
    from .glpi import Glpi
    from .logs import Logs
    from .meraki import Meraki
    from .netbox import NetBox
    from .ports import Ports
    from .traffic import Traffic
    from .traps import Traps
    from .virtual import Virtuals
    from .wazuh import Wazuh
    from .zabbix import Zabbix
    links = Connections(monitor, data, log)
    links.services = {x.name: x for x in (Zabbix(links), NetBox(links), Glpi(links), Desk(links), Meraki(links), Wazuh(links))}
    links.ports = Ports(links)
    links.traps = Traps(links, links.ports)
    links.logs = Logs(links, links.ports)
    links.traffic = Traffic(links, links.ports)
    links.parts += [links.ports, links.traps, links.logs, links.traffic]
    Virtuals(links)
    monitor.awaited = links.awaited
    return links


def host_of(url):
    """The name of a server as people write it."""
    try:
        return urlsplit(url).hostname or ""
    except ValueError:
        return ""


def reachable(host, port, timeout=5.0):
    """Can a connection be opened? Raises UserError in plain words."""
    try:
        socket.create_connection((host, port), timeout).close()
    except OSError as e:
        raise UserError("%s, port %d: %s" % (host, port, ldap.why_not(e)))
