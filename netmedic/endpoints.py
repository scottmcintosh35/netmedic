"""The addresses under /api/ of incidents, notifications, warnings, devices, locations, backups and the system page.

web.py has checked who asks before anything here runs. Each function gets a Call, checks the role that the action needs,
and returns what is sent as JSON; None means that it has answered already, and MISSING that the address does not exist.
"""
import os
import re
import time
from urllib.parse import unquote

from . import backup, daybook, devices, early, incidents, journal, notices, settings, sites, system, wizard
from .core import UserError
from .permissions import allowed

MISSING = object()


class Call:
    """One request of somebody who is signed in."""

    def __init__(self, handler, app, who, path, query):
        self.handler, self.app, self.who, self.path, self.query, self.method = handler, app, who, path, query, "GET" if handler.command == "HEAD" else handler.command
        self.monitor, self.now = app.monitor, time.time()
        self.technical = allowed(who["role"], "technical details")

    def need(self, what):
        if not allowed(self.who["role"], what):
            raise self.handler.reply(403, {"error": "Your account may not do this."})

    def store(self):
        if not self.monitor.store:
            raise UserError(self.monitor.problem or "there is no monitoring history")
        return self.monitor.store

    def body(self, limit=65536):
        return self.handler._request_json(limit)

    def get(self, key, default=""):
        return self.query.get(key, [default])[0]

    def number(self, key, default=None, low=0, high=10 ** 10):
        text = self.get(key)
        if text == "":
            return default
        if not re.match(r"^\d{1,10}$", text) or not low <= int(text) <= high:
            raise UserError("bad request")
        return int(text)


def _incidents(c, rest):
    store, names, m = c.store(), c.monitor.names(), re.match(r"^/(\d{1,12})(?:/notes/(\d{1,12}))?$", rest)
    if c.method == "GET" and not rest:
        found = incidents.search(store, names, c.technical, c.get("q"), c.get("state"), c.number("site"), c.get("part"), c.number("days", None, 1, 5000), c.number("page", 0), c.now)
        return dict(found, now=c.now, states=incidents.STATES, recurring=incidents.recurring(store, names, c.now), sites=[{"id": k, "name": v} for k, v in names.items()])
    if not m:
        return MISSING
    cid = int(m.group(1))
    if c.method == "GET" and not m.group(2):
        d = incidents.load(store, cid, names, c.technical, c.now)
        if c.get("format") in ("", "json") and not c.get("download"):
            return d
        return c.handler.send_report(incidents.report(d, c.technical), c.get("format", "json"), c.get("download") == "1")
    c.need("incidents")
    if c.method == "POST" and not m.group(2):
        incidents.change(store, cid, c.who["name"], c.body())
    elif c.method == "DELETE" and m.group(2):
        note = store.one("SELECT author FROM case_note WHERE id = ?", int(m.group(2)))
        if note and note["author"] != c.who["name"]:
            c.need("accounts")                             # what others wrote is only for administrators to delete
        incidents.delete_note(store, cid, int(m.group(2)))
    else:
        return MISSING
    return incidents.load(store, cid, names, c.technical, time.time())


def _notices(c, rest):
    store, user, names, m = c.store(), c.who["name"], c.monitor.names(), re.match(r"^/(\d{1,12})/ack$", rest)
    if c.method == "GET" and rest == "/count":
        return notices.count(store, user, c.technical)
    if c.method == "GET" and not rest:
        found = notices.search(store, user, c.technical, names, c.get("kind"), c.get("severity"), c.number("site"), c.number("device"), c.number("from"), c.number("to"), c.get("unread") == "1", c.number("page", 0, 0, 100000))
        about = store.all("SELECT id, name FROM device WHERE id IN (SELECT device FROM notice) ORDER BY name COLLATE NOCASE") if c.technical else []
        return dict(found, now=c.now, sites=[{"id": k, "name": v} for k, v in names.items()], devices=about, **notices.count(store, user, c.technical))
    if c.method == "POST" and rest == "/read":
        notices.mark(store, user, c.body())
        return notices.count(store, user, c.technical)
    if c.method == "POST" and m:
        c.need("incidents")
        c.body()
        notices.acknowledge(store, user, int(m.group(1)), c.now)
        return notices.count(store, user, c.technical)
    return MISSING


def _warnings(c, rest):
    store, m = c.store(), re.match(r"^/(\d{1,12})$", rest)
    if c.method == "GET" and not rest:
        return early.view(c.monitor, c.technical, c.now)
    if c.method == "POST" and m:
        c.need("incidents")
        r = c.body()
        if set(r) != {"dismissed"}:
            raise UserError("bad request")
        early.dismiss(store, int(m.group(1)), c.who["name"], r["dismissed"], c.now)
        return early.view(c.monitor, c.technical, c.now)
    return MISSING


def _devices(c, rest):
    c.need("devices")
    store, s, may_scan, m = c.store(), settings.current(), allowed(c.who["role"], "monitoring"), re.match(r"^/(\d{1,12})(?:/(log|state)(?:/(\d{1,12}))?)?$", rest)
    if c.method == "GET" and rest == "/export":
        return c.handler.send_file("devices.csv", "text/csv; charset=utf-8", devices.export(store).encode())
    if c.method == "GET" and not rest:
        return devices.view(c.monitor, s, c.now, may_scan)
    if c.method == "POST" and rest == "/import":
        r = c.body(2 << 20)
        out = devices.import_csv(store, r.get("csv"), r.get("apply") is True, c.now)
        c.monitor.refresh()
        return out
    if c.method == "POST" and rest == "/scan":
        c.need("monitoring")                               # it sends something to every address of a network
        c.body()
        if not s["device_networks"]:
            raise UserError("Enter the networks that may be scanned in the settings first.")
        if not c.monitor.on:
            raise UserError("Turn on the monitoring first.")
        c.monitor.devices.start("scan", s)
        return devices.view(c.monitor, s, c.now, may_scan)
    if c.method == "POST" and not rest:
        key = devices.save(store, c.body(), now=c.now)
    elif not m:
        return MISSING
    else:
        key, what, entry = int(m.group(1)), m.group(2), m.group(3)
        if c.method == "POST" and not what:
            devices.save(store, c.body(), key, now=c.now)
        elif c.method == "DELETE" and not what:
            devices.delete(store, key)
            c.monitor.refresh()
            return {"ok": True}
        elif c.method == "POST" and what == "state" and not entry:
            devices.set_state(store, key, c.body().get("state"))
        elif c.method == "POST" and what == "log" and not entry:
            devices.add_log(store, key, c.who["name"], c.body(), c.now)
        elif c.method == "DELETE" and what == "log" and entry:
            old = store.one("SELECT author FROM device_log WHERE id = ? AND device = ?", int(entry), key)
            if old and old["author"] != c.who["name"]:
                c.need("accounts")
            store.write(("DELETE FROM device_log WHERE id = ? AND device = ?", (int(entry), key)))
        elif c.method != "GET" or what:
            return MISSING
    if c.method != "GET":
        c.monitor.refresh()
    return devices.load(c.monitor, key, s, c.now)


def _calendar(c, rest):
    if c.method != "GET":
        return MISSING
    site = c.number("site", 0)
    if not rest:
        return daybook.month(c.store(), c.monitor.names(), site, c.get("month"), c.now)
    return daybook.one_day(c.store(), c.monitor.names(), site, rest[1:], c.technical, c.now)


def _sites(c, rest):
    store, s, m, job = c.store(), settings.current(), re.match(r"^/(\d{1,9})$", rest), c.monitor.sites
    page = lambda: sites.view(c.monitor, settings.current(), c.technical, allowed(c.who["role"], "sites"), time.time())
    if c.method == "GET" and not rest:
        return page()
    c.need("sites")
    if rest == "/reporting":
        if c.method == "POST":
            job.connect(c.body(), s, c.now)
        elif c.method == "DELETE":
            job.disconnect()
        if c.method != "GET":
            c.monitor.refresh()
        return job.state()
    if c.method == "POST" and not rest:
        r = c.body()
        sites.make_code(settings.web_url(str(r.get("address", ""))), 1, "00")          # a wrong address must not leave a location without a code
        key = job.add(r, c.now)
        c.monitor.refresh()
        return {"id": key, "code": job.code(key, r["address"], c.app.fingerprint)}
    if not m:
        return MISSING
    key = int(m.group(1))
    if c.method == "POST":
        r = c.body()
        if "renew" in r:
            return {"id": key, "code": job.code(key, r.get("address"), c.app.fingerprint, True)}
        job.change(key, r)
    elif c.method == "DELETE":
        job.remove(key)
    else:
        return MISSING
    c.monitor.refresh()
    return page()


def site_report(handler, app):
    """The report of another location. Nobody is signed in here: the signature of the report is what counts."""
    head, monitor = handler.headers, app.monitor
    body = handler.rfile.read(handler._body(sites.MAX_REPORT))
    got = None
    if monitor.store:
        site, stamp = head.get("X-Netmedic-Site", ""), head.get("X-Netmedic-Time", "")
        got = monitor.sites.receive(site, stamp, head.get("X-Netmedic-Signature", ""), body, settings.current(), time.time())
    if not got:
        raise handler.reply(401, {"error": "unknown location or wrong key"})
    handler._head(200, "application/json", len(got[0]), (("X-Netmedic-Signature", got[1]),))
    handler.wfile.write(got[0])


def _backup(c, rest):
    c.need("backup")
    job, m = c.app.backups, re.match(r"^/files/([\w.-]{1,80})$", rest)
    if c.method == "GET" and not rest:
        return job.view()
    if c.method == "POST" and not rest:
        r = c.body()
        if set(r) - {"history", "private", "password"} or not all(isinstance(r.get(k, False), bool) for k in ("history", "private")):
            raise UserError("bad request")
        name = job.make("manual", r.get("history", False), r.get("private", False), r.get("password") or None)
        return dict(job.view(), made=name)
    if c.method == "POST" and rest == "/upload":
        name = job.upload(c.handler.rfile, c.handler._body(backup.MAX_TOTAL))
        return dict(job.view(), made=name)
    if c.method == "POST" and rest in ("/check", "/restore"):
        r = c.body()
        if rest == "/check":
            return job.preview(r.get("name"), r.get("password") or None)
        done = job.restore(r.get("name"), r.get("parts"), r.get("password") or None, c.who["name"])
        return dict(job.view(), restored=done)
    if m and c.method == "GET":
        path = job.path(m.group(1))
        if m.group(1).startswith("netmedic-safety-"):
            raise c.handler.reply(409, {"error": "A safety backup contains passwords and stays on the server. Make a backup by hand to download one."})
        return c.handler.send_path(path)
    if m and c.method == "DELETE":
        os.unlink(job.path(m.group(1)))
        return job.view()
    return MISSING


def _system(c, rest):
    c.need("system")
    if c.method == "GET" and not rest:
        return system.view(c.app, c.now)
    if c.method == "DELETE" and rest == "/journal":
        c.need("settings")
        journal.forget()
        return system.view(c.app, c.now)
    return MISSING


def _setup(c, rest):
    c.need("setup")
    if c.method == "POST" and not rest:
        c.app.wizard.set(c.body().get("state"))
    elif c.method == "POST" and rest == "/test":
        c.body()
        return wizard.test(c.app)
    elif c.method != "GET" or rest:
        return MISSING
    return c.app.wizard.view()


ROUTES = {"incidents": _incidents, "notices": _notices, "warnings": _warnings, "devices": _devices, "calendar": _calendar, "sites": _sites, "backup": _backup, "system": _system, "setup": _setup}


def route(handler, app, who, path, query):
    """The answer for a path below /api/, or MISSING."""
    m = re.match(r"^/api/([a-z]+)(/.*)?$", path)
    if not m or m.group(1) not in ROUTES:
        return MISSING
    return ROUTES[m.group(1)](Call(handler, app, who, path, query), unquote(m.group(2) or ""))
