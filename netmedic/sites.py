"""Several locations: each NetMedic can send a short report about itself to one main NetMedic, once a minute.

The report goes out from the location, so nothing there has to be opened to the internet. It is signed with a key that only
the two know (HMAC-SHA256 over the location, the time and the whole text), and so is the answer. A report that was changed,
is older than the last one, or comes with another key is refused. The key travels only in the connection code that an
administrator copies from one to the other. Without HTTPS the reports cannot be forged either, but they can be read on the
way; that has to be allowed on purpose.

A report holds names, states, times and counts. It holds no addresses, no notes, no accounts and no error texts.
"""
import base64
import binascii
import hashlib
import hmac
import http.client
import ipaddress
import json
import os
import re
import secrets
import ssl
import time
from urllib.parse import urlsplit

from . import daybook, devices, health, incidents, journal, localtime, notices, probe
from .cmd_app import http_error
from .core import VERSION, UserError
from .parts import ORDER, plain
from .reports import when
from .settings import web_url, write_json
from .store import stored
from .timelimit import Whole
from .uptime import availability, share

EVERY = 60                                             # seconds between two reports
FULL = 3600                                            # how often a report also holds the days and the older incidents
MAX_SITES, MAX_REPORT, CLOCK = 100, 1 << 20, 600       # CLOCK: seconds that two clocks may differ
STATES = ("healthy", "attention", "problem", "untested")
# online, degraded: it reports, and everything there works or not. delayed: its reports are late, so its values are old. offline: they
# have stopped for so long that this is an outage. unknown: it has never reported, or has no results. disabled: nobody watches there.
STATUS = {"online": "Online", "degraded": "Degraded", "delayed": "Delayed reporting", "offline": "Offline", "unknown": "Unknown", "disabled": "Monitoring disabled", "maintenance": "Maintenance"}
LIVE = ("online", "degraded", "maintenance")           # states in which the values can be those of now
PARTS = ("gateway", "internet", "dns", "service", "device")
KEPT = {"on": False, "address": "", "id": 0, "key": "", "fingerprint": "", "plain": False}


# --- signing -----------------------------------------------------------------------------------------------------------

def sign(key, what, site, stamp, body):
    return "sha256=" + hmac.new(bytes.fromhex(key), ("netmedic-%s-1\n%s\n%s\n" % (what, site, stamp)).encode() + body, hashlib.sha256).hexdigest()


def genuine(key, what, site, stamp, body, signature):
    return hmac.compare_digest(sign(key, what, site, stamp, body).encode(), str(signature).encode("utf-8", "replace"))


def make_code(address, site, key, fingerprint=""):
    data = json.dumps({"a": address, "i": site, "k": key, "f": fingerprint}, separators=(",", ":")).encode()
    return "NM1-" + base64.urlsafe_b64encode(data + hashlib.sha256(data).digest()[:4]).decode().rstrip("=")


def read_code(text):
    """{"address", "id", "key", "fingerprint"} of a connection code."""
    text = re.sub(r"\s+", "", text) if isinstance(text, str) else ""
    try:
        raw = base64.urlsafe_b64decode(text[4:] + "=" * (-len(text[4:]) % 4)) if text.startswith("NM1-") and len(text) < 3000 else b""
        if len(raw) < 8 or hashlib.sha256(raw[:-4]).digest()[:4] != raw[-4:]:
            raise ValueError
        d = json.loads(raw[:-4].decode())
        if not re.match(r"^[0-9a-f]{64}$", d["k"]) or not re.match(r"^([0-9a-f]{64})?$", d["f"]) or isinstance(d["i"], bool) or not 0 < d["i"] < 10 ** 9:
            raise ValueError
        return {"address": web_url(d["a"]), "id": int(d["i"]), "key": d["k"], "fingerprint": d["f"]}
    except (ValueError, KeyError, TypeError, binascii.Error):
        raise UserError("This is not a complete connection code. Copy all of it; it begins with NM1-.")


# --- what a location tells about itself ----------------------------------------------------------------------------------------

def describe(monitor, s, now, full=False):
    """The report about this installation. The page of the main NetMedic shows its own location from the same data."""
    store, start = monitor.store, now - 86400
    with monitor.lock:
        status, headline, text = monitor.overall()
        live = [(t.id, t.key, t.name, t.kind, t.state(), (t.down or t.slow or {}).get("start")) for t in monitor.targets.values() if t.kind != "site"]
        states = {d["id"]: devices.status(d, monitor.targets.get("device:%d" % d["id"]), s, now) for d in store.all("SELECT * FROM device WHERE state = 'known'")}
    live.sort(key=lambda t: (ORDER[t[3]], t[2].lower()))
    parts, periods = [], []
    for length in (1, 7):
        since = now - length * 86400
        downs, means = {}, store.averages(since, now)
        for i in store.incidents(since, now):
            if i["kind"] == "down":
                downs.setdefault(i["target"], []).append((i["start"], i["end"] or now))
        spans = store.spans(since, now)
        periods.append({t[0]: (availability(spans.get(t[0], ([], []))[0], downs.get(t[0], [])), means.get(t[0], {})) for t in live})
    for key, name, label, kind, state, since in live[:200]:
        mean = periods[0][key][1]
        parts.append({"key": name, "name": label, "part": stored(kind), "status": state, "since": since, "day": periods[0][key][0][0], "week": periods[1][key][0][0], "share": share(periods[1][key][0][1], 7 * 86400), "ms": mean.get("ms") and round(mean["ms"], 2), "loss": mean.get("loss") and round(mean["loss"], 3)})
    cases = store.all("SELECT * FROM cases WHERE site = 0 AND part != 'site' AND (end IS NULL OR end > ?) ORDER BY end IS NOT NULL, start DESC LIMIT 200", now - 30 * 86400 if full else start)
    window = monitor.alerts.maintenance("site:0", now)
    out = {"format": 1, "version": VERSION, "time": now, "watching": monitor.on, "maintenance": window and window["until"], "status": status, "headline": headline, "text": text, "parts": parts,
           "devices": dict({k: sum(1 for x in states.values() if x[0] == k) for k in ("online", "offline", "resting")}, unknown=sum(1 for x in states.values() if x[0] in ("unknown",) + devices.UNSEEN)),
           "warnings": store.all("SELECT kind, severity, title FROM warning WHERE ended IS NULL AND dismissed IS NULL ORDER BY severity = 'problem' DESC, first DESC LIMIT 20"),
           "incidents": [{"id": c["id"], "root": c["root"], "name": c["name"], "part": stored(c["part"]), "start": c["start"], "end": c["end"], "planned": bool(c["planned"]), "cut": bool(c["cut"]),
                          "parts": [dict({k: p[k] for k in ("name", "kind", "start", "end")}, part=stored(p["part"])) for p in incidents.parts_of(store, c)[:30]]} for c in cases]}
    # today belongs to every report: the main NetMedic counts with it
    out["days"] = [dict(data, date=date, status=state) for date, (state, data) in sorted(daybook.days(store, 0, daybook.date_of(now - 40 * 86400 if full else now), daybook.date_of(now), now).items())]
    return out


# --- reading the report of another location ----------------------------------------------------------------------------------------------

def _bad(what):
    raise UserError("the report is not valid (%s)" % what)


def _text(d, key, limit, needed=True):
    v = d.get(key)
    if v is None and not needed:
        return None
    if not isinstance(v, str) or len(v) > limit:
        _bad(key)
    return "".join(c if c >= " " and c != "\x7f" else " " for c in v)


def _number(d, key, low, high, needed=False):
    v = d.get(key)
    if v is None and not needed:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not low <= v <= high:
        _bad(key)
    return v


def _one_of(d, key, choices):
    if d.get(key) not in choices or not isinstance(d.get(key), str):
        _bad(key)
    return d[key]


def _list(d, key, limit):
    v = d.get(key, [])
    if not isinstance(v, list) or len(v) > limit or any(not isinstance(x, dict) for x in v):
        _bad(key)
    return v


def clean_report(d, now):
    """The report with exactly the fields that are expected, each of the right kind and size, or UserError. Whoever has the key of one location must not be able to disturb the others."""
    if not isinstance(d, dict) or d.get("format") != 1:
        raise UserError("the report has a format that this version does not know; update the older NetMedic")
    time_of = lambda x, key, needed=False: _number(x, key, 0, now + CLOCK, needed)
    percent, flag = lambda x, key: _number(x, key, 0, 100), lambda x, key: x.get(key) is True
    devices = d.get("devices") if isinstance(d.get("devices"), dict) else {}
    out = {"version": _text(d, "version", 20), "time": time_of(d, "time", True), "watching": flag(d, "watching"), "maintenance": _number(d, "maintenance", 0, now + 366 * 86400), "status": _one_of(d, "status", STATES), "headline": _text(d, "headline", 200), "text": _text(d, "text", 1000),
           "parts": [{"key": _text(p, "key", 40), "name": _text(p, "name", 100), "part": _one_of(p, "part", PARTS), "status": _one_of(p, "status", STATES), "since": time_of(p, "since"), "day": percent(p, "day"), "week": percent(p, "week"), "share": _number(p, "share", 0, 1),
                      "ms": _number(p, "ms", 0, 1e6), "loss": percent(p, "loss")} for p in _list(d, "parts", 200)],
           "devices": {k: _number(devices, k, 0, 1e5) or 0 for k in ("online", "offline", "resting", "unknown")},
           "warnings": [{"kind": _text(w, "kind", 20), "severity": _one_of(w, "severity", STATES), "title": _text(w, "title", 200)} for w in _list(d, "warnings", 20)],
           "incidents": [{"id": _number(i, "id", 1, 2 ** 53, True), "root": _text(i, "root", 40), "name": _text(i, "name", 100), "part": _one_of(i, "part", PARTS), "start": time_of(i, "start", True), "end": time_of(i, "end"), "planned": flag(i, "planned"), "cut": flag(i, "cut"),
                          "parts": [{"name": _text(p, "name", 100), "part": _one_of(p, "part", PARTS), "kind": _one_of(p, "kind", ("down", "slow")), "start": time_of(p, "start", True), "end": time_of(p, "end")} for p in _list(i, "parts", 30)]} for i in _list(d, "incidents", 200)]}
    if any(not isinstance(i["id"], int) or i["end"] is not None and i["end"] < i["start"] for i in out["incidents"]) or len({i["id"] for i in out["incidents"]}) < len(out["incidents"]):
        _bad("incidents")
    if "days" in d:
        out["days"] = [{"date": x["date"] if re.match(r"^\d{4}-\d\d-\d\d$", str(x.get("date"))) else _bad("date"), "status": _one_of(x, "status", STATES),
                        "data": dict({k: _number(x, k, 0, 1e6) or 0 for k in ("watched", "down", "outages", "slow", "warnings")}, **{k: _number(x, k, 0, limit) for k, limit in (("possible", 1e6), ("begun", 1e6), ("start", now + CLOCK)) if x.get(k) is not None}, uptime=percent(x, "uptime"),
                                     parts=[{"name": _text(p, "name", 100), "part": _one_of(p, "part", PARTS), "watched": _number(p, "watched", 0, 1e6), "down": _number(p, "down", 0, 1e6), "uptime": percent(p, "uptime"), "ms": _number(p, "ms", 0, 1e6), "loss": percent(p, "loss")} for p in _list(x, "parts", 60)])}
                       for x in _list(d, "days", 60)]
    return out


# --- both sides ---------------------------------------------------------------------------------------------------------------------------------

class Sites:
    """The main NetMedic: receives reports and notices when they stop. A location: sends them."""

    def __init__(self, monitor):
        self.monitor, self.path = monitor, os.path.join(monitor.data, "reporting.json")
        self.since, self.refused = time.time(), 0.0        # nobody could reach this NetMedic before it was started
        self.busy = False
        self.load()

    def load(self):
        """Read to whom this installation reports."""
        self.last, self.tried, self.error, self.full, self.due = None, None, None, 0.0, 0.0
        self.reporting, self.damaged = dict(KEPT), False
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            self.reporting = dict(KEPT, on=d["on"] is True, address=web_url(d["address"]), id=int(d["id"]), key=d["key"], fingerprint=d["fingerprint"], plain=d["plain"] is True)
            bytes.fromhex(self.reporting["key"])
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, UserError):
            self.reporting, self.damaged = dict(KEPT), True

    # --- the main NetMedic -----------------------------------------------------------------------------------------------------------------------

    def add(self, request, now):
        store = self.monitor.store
        if store.one("SELECT count(*) AS n FROM site")["n"] >= MAX_SITES:
            raise UserError("there are already %d locations" % MAX_SITES)
        values = self._clean(request, 0)
        return store.write(("INSERT INTO site (name, text, department, key, created) VALUES (?, ?, ?, ?, ?)", values + (secrets.token_hex(32), now)))

    def change(self, key, request):
        self._row(key)
        self.monitor.store.write(("UPDATE site SET name = ?, text = ?, department = ? WHERE id = ?", self._clean(request, key) + (key,)))

    def _row(self, key):
        r = self.monitor.store.one("SELECT * FROM site WHERE id = ?", key)
        if not r:
            raise UserError("that location no longer exists")
        return r

    def _clean(self, request, key):
        out = []
        for field, limit, label in (("name", 60, "the name"), ("text", 200, "the description"), ("department", 60, "the department")):
            v = request.get(field) or ""
            if not isinstance(v, str) or len(v.strip()) > limit or re.search(r"[\x00-\x1f\x7f]", v):
                raise UserError("%s must be one line of at most %d characters" % (label, limit))
            out.append(v.strip())
        if not out[0]:
            raise UserError("the location needs a name")
        if set(request) - {"name", "text", "department", "address"}:
            raise UserError("bad request")
        if self.monitor.store.one("SELECT 1 AS x FROM site WHERE name = ? COLLATE NOCASE AND id != ?", out[0], key):
            raise UserError("there is already a location with this name")
        return tuple(out)

    def code(self, key, address, fingerprint, renew=False):
        """The connection code. A new key makes the old code worthless at once."""
        address = web_url(address if isinstance(address, str) else "").rstrip("/")
        u = urlsplit(address)
        if u.query or u.fragment:
            raise UserError("enter only the beginning of the address, such as https://netmedic.example.com")
        if renew:
            self.monitor.store.write(("UPDATE site SET key = ? WHERE id = ?", (secrets.token_hex(32), key)))
        return make_code(address, key, self._row(key)["key"], fingerprint if u.scheme.lower() == "https" else "")

    def remove(self, key):
        self._row(key)
        with self.monitor.lock:
            t = self.monitor.targets.pop("site:%d" % key, None)
            self.monitor.store.write(("UPDATE incident SET end = ?, cut = 1, cleared = ? WHERE end IS NULL AND target IN (SELECT id FROM target WHERE key = ?)", (time.time(), time.time(), "site:%d" % key)),
                                     ("UPDATE cases SET end = ifnull(end, ?) WHERE root = ?", (time.time(), "site:%d" % key)), ("DELETE FROM case_note WHERE cid IN (SELECT id FROM cases WHERE site = ?)", (key,)), ("DELETE FROM cases WHERE site = ?", (key,)),
                                     ("DELETE FROM day WHERE site = ?", (key,)), ("DELETE FROM notice WHERE site = ?", (key,)), ("DELETE FROM site WHERE id = ?", (key,)))
            if t:
                self.monitor.store.remove(t.id, time.time())

    def receive(self, site, stamp, signature, body, s, now):
        """One report. Returns (answer, signature of the answer), or None if whoever sent it does not know the key."""
        store = self.monitor.store
        row = store.one("SELECT * FROM site WHERE id = ?", int(site)) if re.match(r"^\d{1,9}$", site) and re.match(r"^\d{1,15}$", stamp) else None
        if not genuine(row["key"] if row else "00" * 32, "report", site, stamp, body, signature) or not row:
            if row and now - self.refused > 600:
                self.refused = now
                journal.note("locations", "a report for %s was refused, because its key is not the right one" % row["name"], "warning")
            return None
        with self.monitor.lock:
            row, answer = self._row(row["id"]), {"ok": True, "now": now}
            try:
                if abs(now - int(stamp) / 1000.0) > CLOCK:
                    raise UserError("The clocks of the two servers differ by %s. Correct the clock of the one that is wrong." % localtime.lasting(abs(now - int(stamp) / 1000.0)))
                if int(stamp) <= row["stamp"]:
                    raise UserError("this report arrived before")
                try:
                    d = clean_report(json.loads(body.decode()), now)
                except ValueError:
                    raise UserError("the report cannot be read")
                self._keep(row, d, int(stamp), s, now)
            except UserError as e:
                answer = {"ok": False, "now": now, "error": str(e)}
        data = json.dumps(answer).encode()
        return data, sign(row["key"], "answer", site, stamp, data)

    def _keep(self, row, d, stamp, s, now):
        store, site = self.monitor.store, row["id"]
        days = d.pop("days", None)
        report = json.dumps({k: v for k, v in d.items() if k != "incidents"})
        steps = [("UPDATE site SET seen = ?, stamp = ?, report = ? WHERE id = ?", (now, stamp, report, site))]
        steps += [("INSERT OR REPLACE INTO day VALUES (?, ?, ?, ?)", (site, x["date"], x["status"], json.dumps(x["data"]))) for x in days or ()]
        store.write(*steps)
        t = self.monitor.targets.get("site:%d" % site)
        if t:
            self.monitor.heard(t, True, now, now, "reports arrive")
        planned = bool(self.monitor.alerts.maintenance("site:%d" % site, now))
        known = {c["rid"]: c for c in store.all("SELECT * FROM cases WHERE site = ?", site)}
        for i in reversed(d["incidents"]):
            old, i["planned"] = known.pop(i["id"], None), i["planned"] or planned
            parts = json.dumps(i["parts"])
            if not old:
                cid = store.write(("INSERT INTO cases (site, rid, root, name, part, start, end, planned, cut, parts) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (site, i["id"], i["root"], i["name"], i["part"], i["start"], i["end"], int(i["planned"]), int(i["cut"]), parts)))
                if row["seen"] and (not i["end"] or i["end"] > now - 86400) or not i["end"]:       # what happened before the first report is no news
                    self._tell(row, dict(i, cid=cid), s, now)
            else:
                store.write(("UPDATE cases SET name = ?, start = ?, end = ?, cut = ?, parts = ? WHERE id = ?", (i["name"], i["start"], i["end"], int(i["cut"]), parts, old["id"])))
                if old["end"] is None and i["end"] and not i["cut"] and not old["planned"]:
                    self._tell(row, dict(i, cid=old["id"]), s, now, True)
        for c in known.values():
            if c["end"] is not None:
                continue
            # The location does not know this one any more: it became part of another incident there.
            if store.one("SELECT 1 AS x FROM case_note WHERE cid = ?", c["id"]) or c["resolution"]:
                store.write(("UPDATE cases SET end = ?, cut = 1 WHERE id = ?", (row["seen"] or now, c["id"])))
            else:
                store.write(("DELETE FROM cases WHERE id = ?", (c["id"],)), ("UPDATE notice SET link = '#/incidents' WHERE link = ?", ("#/incidents/%d" % c["id"],)))

    def _tell(self, row, i, s, now, over=False):
        """Say that something happened at another location: in the notification center, and as a message if wanted."""
        from .alerts import again
        if i["planned"]:
            return
        store, alerts, name = self.monitor.store, self.monitor.alerts, row["name"]
        words = {"gateway": "the router", "internet": "the internet connection", "dns": "name lookup"}.get(i["part"], i["name"])
        silent = store.one("SELECT 1 AS x FROM cases WHERE site = 0 AND root = ? AND start <= ? AND ifnull(end, ?) >= ?", "site:%d" % row["id"], (i["end"] or now) + 300, now, i["start"] - 300)
        if over:
            head, text = again(dict(i, kind="down"))
            kind, severity, title = "recovered", "healthy", "%s: %s" % (name, head)
        elif i["end"]:
            kind, severity, title = "outage", "attention", "%s: %s was down for %s" % (name, words, localtime.lasting(i["end"] - i["start"]))
            text = "From %s to %s. %s" % (when(i["start"]), when(i["end"]), "This may be why the location did not report at that time." if silent else "It is over.")
        else:
            head, meaning = plain("down", i["part"], i["name"])
            kind, severity, title, text = "outage", "problem", "%s: %s" % (name, head), "%s Since %s." % (meaning, when(i["start"]))
        notices.add(store, now, kind, severity, title, text, site=row["id"], link="#/incidents/%d" % i["cid"], tag="site:%d:%s:%s" % (row["id"], i["root"], "end" if over else "down"))
        often = store.one("SELECT count(*) AS n FROM cases WHERE site = ? AND root = ? AND start > ?", row["id"], i["root"], now - 3600)["n"] > s["alert_max"]
        if s["alert_sites"] and s["alert_recovery" if over else "alert_down"] and alerts.channels() and not (silent and i["end"]) and not often:
            alerts.queue("recovered" if over else "problem", "NetMedic: " + title, "%s.\n%s%s" % (title, text, alerts.signature()), now,
                         [{"event": "recovered" if over else "problem", "kind": "down", "location": name, "target": i["name"], "part": i["part"], "start": i["start"], "end": i["end"]}], quiet=None if s["quiet_urgent"] else s)

    # --- every few seconds --------------------------------------------------------------------------------------------------------------------------

    def tick(self, s, now):
        """Notice locations that went silent, and send the own report. The monitor holds its lock."""
        limit = s["site_offline_after"] * 60
        for r in self.monitor.store.all("SELECT id, name, seen FROM site WHERE seen IS NOT NULL"):
            t = self.monitor.targets.get("site:%d" % r["id"])
            if t and now - max(r["seen"], self.since) > limit and now - (t.time or 0) >= EVERY:
                self.monitor.heard(t, False, now, r["seen"], "no report since %s" % when(r["seen"]))
        if self.reporting["on"] and now >= self.due and not self.busy:
            self.busy, self.due = True, now + EVERY
            self.monitor.side.submit(self._report, s)

    # --- a location that reports ---------------------------------------------------------------------------------------------------------------------------

    def _report(self, s):
        now = time.time()
        full = now - self.full >= FULL
        try:
            self.send(describe(self.monitor, s, now, full), s, now)
            if full:
                self.full = now
            if self.error:
                self.full = 0.0                            # after a silence, everything that was missed
            self.last, self.error = now, None
        except Exception as e:
            text = str(e) if isinstance(e, UserError) else http_error(e) if isinstance(e, OSError) else type(e).__name__
            if text != self.error:
                journal.note("reports to the main NetMedic", text, "warning")
            self.error = text
        finally:
            self.tried, self.busy = now, False

    def _connect(self, c, context):
        u = urlsplit(c["address"])
        if u.scheme.lower() != "https":
            return http.client.HTTPConnection(u.hostname, u.port, timeout=20)
        con = http.client.HTTPSConnection(u.hostname, u.port, timeout=20, context=context)
        con.connect()
        return con

    def send(self, d, s, now, c=None):
        """Send one report and check the answer. Raises UserError or OSError."""
        c = c or self.reporting
        u = urlsplit(c["address"])
        if u.scheme.lower() != "https" and not c["plain"]:
            raise UserError("the address of the main NetMedic does not begin with https://")
        if s["offline"] and ipaddress.ip_address(probe.lookup(u.hostname).split("%")[0]).is_global:
            raise UserError("offline mode is on, and the main NetMedic is on the internet")
        body, stamp = json.dumps(d, separators=(",", ":")).encode(), str(int(now * 1000))
        try:
            con = self._connect(c, ssl.create_default_context())
        except ssl.SSLCertVerificationError as e:
            if not c["fingerprint"]:
                raise UserError("the certificate of the main NetMedic is not trusted: %s" % e.verify_message)
            loose = ssl.create_default_context()           # a certificate that its owner made: the code says which one it is
            loose.check_hostname, loose.verify_mode = False, ssl.CERT_NONE
            con = self._connect(c, loose)
            if not hmac.compare_digest(hashlib.sha256(con.sock.getpeercert(True) or b"").hexdigest(), c["fingerprint"]):
                con.close()
                raise UserError("the certificate of the main NetMedic is not the one in the connection code. If it was renewed, make a new code there")
        try:
            with Whole(con, 60):
                con.request("POST", u.path.rstrip("/") + "/api/sites/report", body, {"Content-Type": "application/json", "User-Agent": "netmedic", "X-Netmedic": "1", "X-Netmedic-Site": str(c["id"]), "X-Netmedic-Time": stamp, "X-Netmedic-Signature": sign(c["key"], "report", c["id"], stamp, body)})
                r = con.getresponse()
                status, answer, signature = r.status, r.read(65536), r.getheader("X-Netmedic-Signature", "")
        except http.client.HTTPException:
            raise UserError("there is no web server at the address of the main NetMedic")
        if status == 401:
            raise UserError("the main NetMedic does not accept this connection code any more. Make a new one there")
        if not genuine(c["key"], "answer", c["id"], stamp, answer, signature):
            raise UserError("no NetMedic with the right key answers there (status %d)" % status)
        got = json.loads(answer.decode())
        if not got.get("ok"):
            raise UserError(str(got.get("error"))[:300])
        return got

    def connect(self, request, s, now):
        """Begin to report with a connection code, after one report was accepted."""
        if set(request) - {"code", "plain"} or not isinstance(request.get("plain", False), bool):
            raise UserError("bad request")
        c = dict(read_code(request.get("code")), on=True, plain=request.get("plain", False))
        if urlsplit(c["address"]).scheme.lower() != "https" and not c["plain"]:
            raise UserError("The address in this code begins with http://. Reports cannot be forged there, but others in the network could read them. Allow that, or use an address with https://.")
        store = self.monitor.store
        if store and store.one("SELECT 1 AS x FROM site WHERE id = ? AND key = ?", c["id"], c["key"]):
            raise UserError("This code was made here. Enter it in the NetMedic of the other location.")
        try:
            self.send(describe(self.monitor, s, now, True), s, now, c)
        except (OSError, ValueError) as e:
            raise UserError("The main NetMedic cannot be reached: %s." % (http_error(e) if isinstance(e, OSError) else e))
        write_json(self.path, {k: c[k] for k in KEPT})
        self.reporting, self.last, self.tried, self.error, self.full, self.due, self.damaged = c, now, now, None, now, now + EVERY, False

    def disconnect(self):
        if os.path.exists(self.path):
            os.unlink(self.path)
        self.reporting, self.last, self.tried, self.error, self.damaged = dict(KEPT), None, None, None, False

    def state(self):
        """What an administrator sees about the own reports. Never the key."""
        c = self.reporting
        return {"on": c["on"], "address": c["address"], "encrypted": c["address"].lower().startswith("https:"), "last": self.last, "tried": self.tried, "error": self.error, "damaged": self.damaged, "every": EVERY}


# --- the page --------------------------------------------------------------------------------------------------------------------------------------------------------

def judge(d, seen, s, now, since=0.0, until=None):
    """(one of STATUS, what it means in words, are the values those of now?) of a location.

    seen: when its last report arrived. since: when this NetMedic was started; nobody could report to it before. until: the end of the maintenance that is going on."""
    if d is None or not seen:
        return "unknown", "It has never reported", False
    age, fresh = now - seen, now - seen <= s["site_late_after"] * 60
    if now - max(seen, since) > s["site_offline_after"] * 60:
        found = "offline", "No report for %s" % localtime.lasting(age)
    elif not fresh:
        found = "delayed", "No report for %s" % localtime.lasting(age) + (". This NetMedic was started %s ago, and nothing has arrived since" % localtime.lasting(now - since) if seen < since else "")
    elif not d["watching"]:
        found = "disabled", "Monitoring is turned off there"
    elif d["status"] == "untested":
        found = "unknown", d["headline"] or "There are no results yet"
    else:
        found = "online" if d["status"] == "healthy" else "degraded", d["headline"]
    if until:
        found = "maintenance", "Planned maintenance until %s. %s" % (when(until), found[1])
    return found + (fresh,)


def brief(monitor, key, d, seen, s, now):
    """The state of one location, the same on every page. key 0: this installation, which is always up to date."""
    window = monitor.alerts.maintenance("site:%d" % key, now)
    until = max([x for x in (window and window["until"], d and d.get("maintenance")) if x and x > now] or [0]) or None
    status, words, fresh = judge(d, seen, s, now, monitor.sites.since if key else 0.0, until)
    return {"status": status, "status_text": STATUS[status], "words": words, "seen": seen, "stale": bool(key and seen and not fresh), "current": fresh and status in LIVE and d["watching"] and d["status"] != "untested"}


def read(row):
    try:
        return json.loads(row["report"]) if row["report"] else None
    except ValueError:
        return None


def state_of(monitor, key, s, now):
    """The state of another location for the calendar, or None."""
    r = key and monitor.store.one("SELECT * FROM site WHERE id = ?", key)
    return dict(brief(monitor, key, read(r), r["seen"], s, now), name=r["name"]) if r else None


def _row(monitor, key, name, text, department, d, seen, s, technical, now):
    store, about = monitor.store, brief(monitor, key, d, seen, s, now)
    live, month = about["current"], daybook.last_days(store, key, 30, now)
    found = store.all("SELECT * FROM cases WHERE site = ? AND planned = 0 AND part != 'site' AND ifnull(end, ?) > ? ORDER BY start DESC", key, now, now - 30 * 86400)
    out = dict(about, id=key, name=name, text=text, department=department, own=not key, month=month["uptime"], month_down=month["down"], month_share=month["share"],
               incidents=len(found), open=[{"id": c["id"], "title": plain("down", c["part"], c["name"])[0], "start": c["start"]} for c in found if not c["end"]] if about["status"] not in ("unknown", "disabled") else [],
               score=health.watched_score(d["parts"], now) if live else {"score": None, "why": about["words"]}, parts=[], devices=None, warnings=[])
    if d:
        out.update(parts=[{k: p.get(k) for k in ("name", "part", "status", "since", "day", "week", "share", "ms", "loss")} for p in d["parts"]], devices=d["devices"], warnings=[w["title"] for w in d["warnings"] if technical or w["kind"] not in ("links", "baseline")])
        if technical:
            out["version"] = d["version"]
    return out


def view(monitor, s, technical, may_manage, now, only=None):
    """All locations, this one first, and whether what is wrong now concerns one of them or several."""
    store, names = monitor.store, monitor.names()
    rows = [_row(monitor, 0, names[0] or "This location", s["site_text"], s["site_department"], describe(monitor, s, now), now, s, technical, now)] if only is None or 0 in only else []
    rows += [_row(monitor, r["id"], r["name"], r["text"], r["department"], read(r), r["seen"], s, technical, now) for r in store.all("SELECT * FROM site ORDER BY name COLLATE NOCASE") if only is None or r["id"] in only]
    return {"now": now, "sites": rows, "spread": spread(store, rows, now), "late_after": s["site_late_after"], "offline_after": s["site_offline_after"], "manage": may_manage}


def spread(store, rows, now):
    """Does an outage affect one location or several? One line for each kind of open problem."""
    names, out = {r["id"]: r["name"] for r in rows}, []
    talking = [r for r in rows if r["current"]]
    silent = [r["name"] for r in rows if r["status"] == "offline"]
    if silent:
        own = next((r for r in rows if r["own"]), None)
        here = own and any(p["part"] in ("internet", "gateway") and p["status"] == "problem" for p in own["parts"])
        out.append({"title": "%s not report" % ("%s does" % silent[0] if len(silent) == 1 else "%d locations do" % len(silent)), "sites": silent, "several": len(silent) > 1,
                    "text": "The connection of this NetMedic is down, so nothing can be said about the others." if here else "Several locations at once: look for something that they share, such as the provider, a VPN, or the connection of this NetMedic." if len(silent) > 1
                    else "Its network, its internet connection, or only the NetMedic there may have failed."})
    groups = {}
    for c in store.all("SELECT * FROM cases WHERE end IS NULL AND planned = 0 AND part NOT IN ('site', 'device') ORDER BY start"):
        if any(r["id"] == c["site"] for r in talking):
            groups.setdefault((c["part"], c["name"].lower() if c["part"] == "service" else ""), []).append(c)
    for (part, _), cases in sorted(groups.items(), key=lambda g: ORDER[g[0][0]]):
        where = list(dict.fromkeys(names[c["site"]] for c in cases))
        out.append({"title": plain("down", part, cases[0]["name"])[0], "sites": where, "several": len(where) > 1, "text": "It affects %d of %d locations that report. The cause is probably something that they share." % (len(where), len(talking)) if len(where) > 1
                    else "Only %s is affected. The cause is probably there." % where[0] if len(talking) > 1 else ""})
    return out
