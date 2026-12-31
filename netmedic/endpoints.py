"""The addresses under /api/ of incidents, notifications, warnings, devices, locations, backups and the system page.

web.py has checked who asks before anything here runs. Each function gets a Call, checks the role that the action needs,
and returns what is sent as JSON; None means that it has answered already, and MISSING that the address does not exist.
"""
import os
import re
import time
from urllib.parse import unquote

from . import backup, bell, daybook, depends, devices, early, incidents, inventory, journal, linkroutes, lookroutes, notices, outagebook, permissions, profile, settings, sites, system, totp, trail, wizard
from .access import NUMBERS, SECOND
from .core import UserError
from .permissions import Names, allowed
from .reports import when

MISSING = linkroutes.MISSING


class Call:
    """One request of somebody who is signed in."""

    def __init__(self, handler, app, who, path, query):
        self.handler, self.app, self.who, self.path, self.query, self.method = handler, app, who, path, query, "GET" if handler.command == "HEAD" else handler.command
        self.monitor, self.now = app.monitor, time.time()
        self.technical = allowed(who, "technical details")
        self.names = Names.of(app.monitor.names(), who)

    def need(self, what):
        if not allowed(self.who, what):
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
    store, names, m = c.store(), c.names, re.match(r"^/(\d{1,12})(?:/notes/(\d{1,12}))?$", rest)
    if c.method == "GET" and not rest:
        found = incidents.search(store, names, c.technical, c.get("q"), c.get("state"), c.number("site"), c.get("part"), c.number("days", None, 1, 5000), c.number("page", 0), c.now)
        return dict(found, now=c.now, states=incidents.STATES, recurring=incidents.recurring(store, names, c.now), sites=[{"id": k, "name": v} for k, v in names.items()])
    if not m:
        return MISSING
    cid = int(m.group(1))
    if c.method == "GET" and not m.group(2):
        d = outagebook.detail(c.app, c.who, incidents.load(store, cid, names, c.technical, c.now), c.now)
        if c.get("format") in ("", "json") and not c.get("download"):
            return d
        paper = incidents.report(d, c.technical)
        paper["sections"][2:2] = outagebook.report(d, c.app, c.now)
        return c.handler.send_report(paper, c.get("format", "json"), c.get("download") == "1")
    c.need("incidents")
    incidents.visible(store, cid, names)
    if c.method == "POST" and not m.group(2):
        outagebook.act(c.app, cid, c.who, c.body(), c.now)
    elif c.method == "DELETE" and m.group(2):
        note = store.one("SELECT author FROM case_note WHERE id = ?", int(m.group(2)))
        if note and note["author"] != c.who["name"]:
            c.need("accounts")                             # what others wrote is only for administrators to delete
        incidents.delete_note(store, cid, int(m.group(2)))
    else:
        return MISSING
    if not store.one("SELECT 1 AS x FROM cases WHERE id = ?", cid):
        return {"moved": True}                             # everything of it was put into another incident
    return outagebook.detail(c.app, c.who, incidents.load(store, cid, names, c.technical, time.time()), time.time())


def _outages(c, rest):
    """The page Outages, and what was changed before an incident."""
    c.need("incidents")
    store, m = c.store(), re.match(r"^/(\d{1,12})/changes$", rest)
    if c.method != "GET":
        return MISSING
    if m:
        c.need("technical details")
        incidents.visible(store, int(m.group(1)), c.names)
        return dict(outagebook.changes(c.app, int(m.group(1)), c.number("minutes", 60, 1, 60 * 24 * 90) * 60, c.now), now=c.now)
    f = {k: c.get(k) for k in ("q", "view", "location", "department", "category", "severity", "assignee", "sort")}
    f.update(start=c.number("from"), end=c.number("to"))
    if rest == "/export":
        c.need("technical details")
        _, found = outagebook.rows(c.app, c.names, f, c.now, 0, 5000)
        return c.handler.send_file("outages.csv", "text/csv; charset=utf-8", outagebook.export(found, c.now).encode())
    return outagebook.overview(c.app, c.who, c.names, f, c.number("page", 0, 0, 100000), c.now) if not rest else MISSING


def _here(c, what):
    """This is about the network of this installation, not for somebody who may only see others."""
    c.need(what)
    if not c.who.get("here", True):
        raise c.handler.reply(403, {"error": "Your account may not do this."})


def _trail(c, rest):
    """The history of changes."""
    _here(c, "devices")
    store = c.store()
    if c.method != "GET":
        return MISSING
    f = {k: c.get(k) for k in ("q", "kind", "basis", "source", "severity", "location", "department", "sort")}
    f.update(start=c.number("from"), end=c.number("to"), device=c.number("device"))
    if not rest:
        return dict(trail.search(store, f, c.now, c.number("page", 0, 0, 1000000)), choices=trail.choices(store))
    if rest == "/export":
        kind = c.get("format", "csv")
        if kind not in ("csv", "json"):
            raise UserError("bad request")
        found = trail.search(store, f, c.now, 0, 20000)["rows"]
        return c.handler.send_file("changes." + kind, {"csv": "text/csv; charset=utf-8", "json": "application/json"}[kind], trail.export(found, kind).encode())
    return MISSING


def _mailings(c, rest):
    """Reports that are sent regularly."""
    _here(c, "alerts")
    c.store()
    m, app = re.match(r"^/(\d{1,12})(/send)?$", rest), c.app
    if c.method == "GET" and not rest:
        return app.mailing.view(c.now)
    if c.method == "POST" and m and m.group(2):
        c.body()
        app.mailing.now(int(m.group(1)), c.now)
    elif c.method == "POST" and (m or not rest):
        app.mailing.save(c.body(), c.now, int(m.group(1)) if m else None)
    elif c.method == "DELETE" and m and not m.group(2):
        app.mailing.remove(int(m.group(1)))
    else:
        return MISSING
    return app.mailing.view(c.now)


def _dependencies(c, rest):
    """What depends on what."""
    _here(c, "devices")
    c.store()
    if not c.app.look.usable():
        raise UserError(c.app.look.problem or "this cannot be shown at the moment")
    m = re.match(r"^/(\d{1,12})$", rest)
    if c.method == "GET":
        if not rest:
            return dict(depends.listing(c.app, c.get("q")[:200], c.number("page", 0, 0, 100000), by_hand=c.get("hand") == "1"), now=c.now, may=allowed(c.who, "map"))
        return dict(depends.look(c.app, rest[1:]), now=c.now, may=allowed(c.who, "map"))
    c.need("map")
    if c.method == "POST" and rest == "/refresh":
        c.body()
        c.app.look.shelf.clear()
        c.app.depends.renew(c.now)
    elif c.method == "POST" and (not rest or m):
        depends.save(c.app, c.who, c.body(), c.now, int(m.group(1)) if m else None)
    elif c.method == "DELETE" and m:
        depends.remove(c.app, int(m.group(1)), c.now)
    else:
        return MISSING
    return {"ok": True}


def _notices(c, rest):
    store, user, names, m = c.store(), c.who["name"], c.names, re.match(r"^/(\d{1,12})/ack$", rest)
    new = lambda: bell.count(c.app, store, c.who, names, c.now)
    if c.method == "GET" and rest == "/count":
        return new()
    if c.method == "GET" and rest == "/matters":
        f = {k: c.get(k) for k in ("kind", "severity", "place", "department")}
        f.update({k: c.get(k) == "1" for k in ("unread", "open", "snoozed", "all")}, device=c.number("device"), start=c.number("from"), end=c.number("to"), page=c.number("page", 0, 0, 100000))
        return dict(bell.search(c.app, store, c.who, names, f, c.now), now=c.now, held=bell.held(store, names, c.now), wishes=bell.wishes(c.app, user), choices=bell.choices(store, c.who, names), sites=[{"id": k, "name": v} for k, v in names.items()], **new())
    if c.method == "POST" and rest in ("/snooze", "/wishes", "/ack"):
        body = c.body()
        if rest == "/ack":
            c.need("incidents")
            if not isinstance(body, dict) or set(body) != {"matter"}:
                raise UserError("bad request")
            bell.acknowledge(store, c.who, names, body["matter"], c.now)
        elif not c.app.look.usable():
            raise UserError(c.app.look.problem or "this cannot be saved at the moment")
        elif rest == "/snooze":
            bell.snooze(c.app, store, c.who, names, body, c.now)
        else:
            chosen = bell.wish(c.app, user, names, body)
            return dict(new(), wishes=chosen)
        return new()
    if c.method == "GET" and not rest:
        found = notices.search(store, user, c.technical, names, c.get("kind"), c.get("severity"), c.number("site"), c.number("device"), c.number("from"), c.number("to"), c.get("unread") == "1", c.number("page", 0, 0, 100000))
        about = store.all("SELECT id, name FROM device WHERE id IN (SELECT device FROM notice) ORDER BY name COLLATE NOCASE") if c.technical else []
        return dict(found, now=c.now, sites=[{"id": k, "name": v} for k, v in names.items()], devices=about, **new())
    if c.method == "POST" and rest == "/read":
        body = c.body()
        if isinstance(body, dict) and "matters" in body:
            bell.mark(store, c.who, names, body)
        else:
            notices.mark(store, user, body, names)
        return new()
    if c.method == "POST" and m:
        c.need("incidents")
        c.body()
        notices.acknowledge(store, user, int(m.group(1)), c.now, names)
        return new()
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
    store, s, may_scan, m = c.store(), settings.current(), allowed(c.who, "monitoring"), re.match(r"^/(\d{1,12})(?:/(log|state|look)(?:/(\d{1,12}))?)?$", rest)

    def page(part=False):
        people = allowed(c.who, "people")

        def make():
            out = devices.view(c.monitor, s, c.now, False)
            inventory.decorate(c.app.links, out["devices"], people, c.now)
            return out
        out = c.app.look.shelf.get(("inventory", people), 15, make) if part else make()          # everybody who has the list open shares one
        out = dict(out, now=c.now, watching=c.monitor.on, scan=devices.scan_state(c.monitor, s, may_scan))
        return devices.narrow(out, c.get) if part else out
    if c.method == "GET" and rest == "/export":
        return c.handler.send_file("devices.csv", "text/csv; charset=utf-8", devices.export(store).encode())
    if c.method == "GET" and not rest:
        return devices.brief(store) if c.get("brief") else page(bool(c.get("page")))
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
        return page()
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
            profile.forget(c.app, key)
            if c.app.terminal.store:
                c.app.terminal.store.forget_device(key)
            c.monitor.refresh()
            return {"ok": True}
        elif c.method == "POST" and what == "state" and not entry:
            devices.set_state(store, key, c.body().get("state"))
        elif c.method == "POST" and what == "look" and not entry:
            c.body()
            words = devices.look_now(c.monitor, key, c.now)
            return dict(devices.load(c.monitor, key, s, c.now), said=words)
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
    if not c.names:
        raise UserError("your account is limited to a location that no longer exists; ask an administrator")
    site = c.number("site", 0 if 0 in c.names else min(c.names))         # without a wish: this location, or the first one that this person may see
    found = daybook.month(c.store(), c.names, site, c.get("month"), c.now) if not rest else daybook.one_day(c.store(), c.names, site, rest[1:], c.technical, c.now)
    return dict(found, reporting=sites.state_of(c.monitor, site, settings.current(), c.now))


def _sites(c, rest):
    store, s, m, job = c.store(), settings.current(), re.match(r"^/(\d{1,9})$", rest), c.monitor.sites
    page = lambda: sites.view(c.monitor, settings.current(), c.technical, allowed(c.who, "sites"), time.time(), c.who.get("sites"))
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


def _me(c, rest):
    """What everybody may do with their own account."""
    own, m = c.who.get("session", ""), re.match(r"^/sessions/([0-9a-f]{16})$", rest)
    if c.method == "GET" and rest == "/sessions":
        rows = c.app.signin.list(c.who["name"], own)
        return {"sessions": rows if c.technical else [dict(s, address="") for s in rows], "now": c.now}         # standard users see no addresses, not even these
    if c.method == "DELETE" and m:
        if not c.app.signin.end(m.group(1), c.who["name"]):
            raise UserError("that session has ended already")
        return {"ok": True}
    if c.method == "POST" and rest == "/password":
        r, name = c.body(), c.who["name"]
        if c.who.get("how") != "own":
            raise UserError("the password of this account is not kept in NetMedic")
        wait = c.app.signin.confirm(c.handler.visitor(), name, r.get("old"))
        if wait:
            raise UserError(wait)
        if r.get("new") == r.get("old"):
            raise UserError("choose a password that is different from the present one")
        a = c.app.accounts.all[name.lower()]
        if not r.get("new"):
            raise UserError("the new password is missing")
        c.app.accounts.save(name, a["role"], r["new"], {k: v for k, v in a.items() if k in ("sites", "until", "blocked")}, lambda role: True, c.app.access.rules["password_min"])
        c.app.signin.end_all(name, own)
        return {"ok": True}
    if rest.startswith("/second"):
        return _my_second_step(c, rest[7:], own)
    return MISSING


def _my_second_step(c, rest, own):
    """An authenticator app for the own account. Everything that weakens it, or shows something secret, needs the password once more."""
    name, app = c.who["name"], c.app
    if c.who.get("how") != "own":
        raise UserError("a second step for this way of signing in is not a matter of NetMedic")
    a = app.accounts.all[name.lower()]
    needed = app.access.rules["second"] == "everybody" or app.access.rules["second"] == "administrators" and a["role"] == permissions.ADMINISTRATOR
    if c.method == "GET" and not rest:
        return {"on": "second" in a, "codes": len(a["second"]["codes"]) if "second" in a else 0, "needed": needed}
    if c.method != "POST":
        return MISSING
    r = c.body()
    if rest == "/confirm":
        codes = app.signin.connected(name, r.get("code"))
        app.signin.end_all(name, own)
        return {"codes": codes}
    if rest not in ("/begin", "/codes", "/off"):
        return MISSING
    if c.who.get("must") != "second":                      # whoever has to set it up has just entered the password
        wrong = app.signin.confirm(c.handler.visitor(), name, r.get("password"))
        if wrong:
            raise UserError(wrong)
    if rest == "/begin":
        if "second" in a:
            raise UserError("the second step is on already; turn it off first to connect another phone")
        secret = app.signin.connect(name)
        title = settings.current()["site_name"]
        return {"secret": secret, "address": totp.address(secret, name, "NetMedic" + (" " + title if title else ""))}
    if rest == "/codes":
        return {"codes": app.accounts.new_codes(name)}
    if needed:
        raise UserError("the rules of this NetMedic demand a second step for your account")
    app.accounts.set_second(name)
    return {"ok": True}


def _access(c, rest):
    """Roles, rules, sessions and the access log."""
    c.need("accounts")
    access, m = c.app.access, re.match(r"^/(sessions|roles)/([\w-]{1,40})$", rest)
    page = lambda: {"roles": access.describe_roles(), "permissions": [{"id": k, "label": permissions.LABELS[k], "own": k not in permissions.RESERVED, "always": k in permissions.ALWAYS, "needs": list(permissions.IMPLIED.get(k, ()))} for k in permissions.NEEDS],
                    "rules": access.rules, "limits": {k: v[1:] for k, v in NUMBERS.items()}, "second": SECOND, "blocked": access.blocked, "directory": access.view_directory(), "sso": access.view_sso(), "damaged": access.damaged, "locations": [{"id": k, "name": v or "This location"} for k, v in c.names.items()]}
    if c.method == "GET" and not rest:
        return page()
    if c.method == "GET" and rest == "/sessions":
        return {"sessions": c.app.signin.list(None, c.who.get("session", "")), "now": c.now}
    if c.method == "GET" and rest == "/log":
        wanted = {"text": c.get("q"), "action": c.get("action"), "name": c.get("name"), "start": c.number("from"), "end": c.number("to")}
        if c.get("format") == "csv":
            body = c.app.log.table(when, **wanted)
            c.app.log.add("export", "The access log was exported", c.who["name"], c.who.get("how", ""), c.handler.visitor())
            return c.handler.send_file("netmedic-access-log.csv", "text/csv; charset=utf-8", ("\ufeff" + body).encode())
        return dict(c.app.log.search(page=c.number("page", 0, 0, 100000), **wanted), now=c.now, days=access.rules["log_days"])
    if c.method == "POST" and rest == "/roles":
        key = access.save_role(c.body())
        return dict(page(), id=key)
    if c.method == "POST" and rest == "/rules":
        access.save_rules(c.body())
        return page()
    if c.method == "POST" and rest == "/directory":
        access.save_directory(c.body(200000))
        c.app.signin.look_again_soon()
        return page()
    if c.method == "POST" and rest == "/directory/test":
        r = c.body(200000)
        return {"steps": [dict(s, **({"role_text": access.label(s["role"])} if "role" in s else {})) for s in access.try_directory(r.get("directory") or {}, r.get("name"))]}
    if c.method == "POST" and rest == "/sso":
        access.save_sso(c.body(200000))
        return page()
    if c.method == "POST" and rest == "/sso/test":
        return {"steps": access.try_sso(c.body(200000).get("sso") or {})}
    if c.method == "POST" and rest == "/block":
        r = c.body()
        if not isinstance(r.get("on"), bool):
            raise UserError("bad request")
        access.block(r.get("name"), r["on"])
        return page()
    if c.method == "DELETE" and m and m.group(1) == "roles":
        access.delete_role(m.group(2), [a["name"] for a in c.app.accounts.list() if a["role"] == m.group(2)] + access.users_of(m.group(2)))
        return page()
    if c.method == "DELETE" and m:
        name = c.app.signin.end(m.group(2))
        if not name:
            raise UserError("that session has ended already")
        c.handler.sent = {"name": name}
        return {"ok": True}
    return MISSING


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


ROUTES = {"incidents": _incidents, "outages": _outages, "trail": _trail, "dependencies": _dependencies, "mailings": _mailings, "notices": _notices, "warnings": _warnings, "devices": _devices, "calendar": _calendar, "sites": _sites, "backup": _backup, "system": _system, "setup": _setup, "access": _access, "me": _me}
ROUTES.update(linkroutes.ROUTES)
ROUTES.update(lookroutes.ROUTES)


def route(handler, app, who, path, query):
    """The answer for a path below /api/, or MISSING."""
    m = re.match(r"^/api/([a-z]+)(/.*)?$", path)
    if not m or m.group(1) not in ROUTES:
        return MISSING
    return ROUTES[m.group(1)](Call(handler, app, who, path, query), unquote(m.group(2) or ""))
