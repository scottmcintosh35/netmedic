"""The status page for everybody: does the email work, what is known already, and what is planned.

It says nothing about how the network is built. An administrator chooses the services, names them, and says which watched parts
belong to each one; the parts, their addresses and the numbers of incidents are never sent to the page. It is private until an
administrator opens it for everybody who can sign in, or for everybody in the network.
"""
import datetime
import ipaddress
import json
import re
import time

from . import alerts, branding, daybook, localtime, settings, sites
from .core import UserError
from .dashstore import among, flag, line, only, whole, words
from .permissions import allowed
from .profiles import ICONS
from .uptime import common, join, length, percent

AUDIENCES = [("private", "Only those who may change this page"), ("people", "Everybody who can sign in"), ("everyone", "Everybody who can open the address, without signing in")]
STATES = {"operational": "Operational", "slow": "Performance Issues", "partial": "Partial Outage", "major": "Major Outage", "maintenance": "Scheduled Maintenance", "unknown": "Unknown"}
WORST = ["major", "partial", "slow", "maintenance", "unknown", "operational"]                 # what the whole page says
IMPACT = [("slow", "It is slow, but it works"), ("partial", "It works only for some people or in part"), ("major", "It does not work at all")]
BASICS = [("internet", "Internet connection"), ("dns", "Name lookup"), ("gateway", "Router")]
KINDS = [("incident", "Problem"), ("maintenance", "Planned maintenance"), ("information", "Information")]
DEFAULTS = {"audience": "private", "title": "Service status", "intro": "", "days": 30, "uptime": True, "history": True, "planned": True}
MAX_OFFERS, MAX_PARTS, MAX_ANNOUNCEMENTS, MAX_UPDATES, AHEAD = 50, 100, 200, 50, 14 * 86400
PICTURES = ICONS + ["internet", "wifi"]
# What the editor suggests: (name, description, icon, the icons and types of the saved services and the watched parts that fit)
SUGGESTED = [("Internet", "Websites and everything else outside the company.", "globe", ("internet", "dns")), ("Email", "Sending and receiving messages.", "mail", ("icon:mail",)),
             ("File Servers", "The shared folders and drives.", "folder", ("type:share",)), ("Accounting Software", "Invoices and bookkeeping.", "calculator", ("icon:calculator",)),
             ("Phone System", "Calls inside the company and to the outside.", "phone", ("type:phone",)), ("VPN", "Working from home or on the way.", "vpn", ("type:vpn",)),
             ("Internal Applications", "The programs that run in the company.", "app", ("icon:app", "icon:server")), ("Printing Services", "The network printers.", "printer", ("type:printer",))]
_ADDRESS = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")


# --- what an administrator enters -----------------------------------------------------------------------------------------

def conf(db):
    return dict(DEFAULTS, **db.get("status page", {}))


def _harmless(*texts):
    """Everybody may read these words, so an address of the internal network in them is refused."""
    for t in texts:
        for a in _ADDRESS.findall(t):
            try:
                if not ipaddress.ip_address(a).is_global:
                    raise UserError("\"%s\" is an address of the internal network. It does not belong on a page that everybody reads" % a)
            except ValueError:
                pass


def clean(d):
    """The settings of the page, checked."""
    only(d, *DEFAULTS)
    out = {"audience": among(d, "audience", [a[0] for a in AUDIENCES]), "title": line(d, "title", 60, True, "The heading"), "intro": words(d, "intro", 500, "The introduction"), "days": among(d, "days", (7, 30, 90)),
           **{k: flag(d, k) for k in ("uptime", "history", "planned")}}
    _harmless(out["title"], out["intro"])
    return out


def save(db, data):
    db.put("status page", clean(dict(conf(db), **only(data, *DEFAULTS))))


def _keys(value, limit, form, what):
    if not isinstance(value, list) or len(value) > limit or not all(form(v) for v in value):
        raise UserError("%s are not right" % what)
    return list(dict.fromkeys(value))


def offer(app, body, key=None):
    """Save one service of the page."""
    db = app.look.db
    only(body, "name", "text", "icon", "parts", "state", "hours", "slow")
    old = db.one("SELECT * FROM offer WHERE id = ?", key) if key else None
    if key and not old:
        raise UserError("that service is not on the status page any more")
    d = dict({"name": old["name"], "text": old["text"], "icon": old["icon"], "parts": json.loads(old["parts"]), "slow": bool(old["slow"])} if old else {"icon": "app", "parts": [], "slow": True}, **body)
    name, text = line(d, "name", 60, True, "The name"), line(d, "text", 200, False, "The description")
    _harmless(name, text)
    if db.one("SELECT 1 AS x FROM offer WHERE lower(name) = ? AND id != ?", name.lower(), key or 0):
        raise UserError("there is already a service with this name")
    there = dict(choices(app))
    before = json.loads(old["parts"]) if old else []
    parts = _keys(d["parts"], MAX_PARTS, lambda v: isinstance(v, str) and (v in there or v in before), "the watched parts")
    state, until = (old["state"], old["state_until"]) if old else ("", None)
    if "state" in body:
        state = among(d, "state", ["", *STATES])
        hours = whole(d, "hours", 0, 24 * 30, 0)
        until = time.time() + hours * 3600 if state and hours else None
    values = (name, text, among(d, "icon", PICTURES), json.dumps(parts), state, until, int(flag(d, "slow")))
    if old:
        db.write(("UPDATE offer SET name = ?, text = ?, icon = ?, parts = ?, state = ?, state_until = ?, slow = ? WHERE id = ?", values + (key,)))
    else:
        if db.one("SELECT count(*) AS n FROM offer")["n"] >= MAX_OFFERS:
            raise UserError("the status page has room for %d services" % MAX_OFFERS)
        db.write(("INSERT INTO offer (name, text, icon, parts, state, state_until, slow, position) VALUES (?, ?, ?, ?, ?, ?, ?, (SELECT ifnull(max(position), 0) + 1 FROM offer))", values))


def arrange(db, body):
    ids = _keys(only(body, "ids").get("ids"), MAX_OFFERS, lambda v: isinstance(v, int) and not isinstance(v, bool), "the services")
    if set(ids) != {r["id"] for r in db.all("SELECT id FROM offer")}:
        raise UserError("the services have changed in the meantime; load the page again")
    db.write(*[("UPDATE offer SET position = ? WHERE id = ?", (n, i)) for n, i in enumerate(ids, 1)])


def take_away(db, key):
    if not db.one("SELECT 1 AS x FROM offer WHERE id = ?", key):
        raise UserError("that service is not on the status page any more")
    changes = [("DELETE FROM offer WHERE id = ?", (key,))]
    for a in db.all("SELECT id, offers FROM announcement"):
        left = [i for i in json.loads(a["offers"]) if i != key]
        if len(left) != len(json.loads(a["offers"])):
            changes.append(("UPDATE announcement SET offers = ? WHERE id = ?", (json.dumps(left), a["id"])))
    db.write(*changes)


def _moment(data, key, label, needed=False):
    """A time that the page sends as seconds, or None."""
    v = data.get(key)
    if v is None and not needed:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not 1e9 < v < 4e9:
        raise UserError("%s is not a time" % label)
    return float(v)


def announce(app, who, body, now, key=None):
    """Post an announcement, or change one."""
    db = app.look.db
    only(body, "kind", "impact", "title", "text", "offers", "start", "end", "expected", "incident")
    old = db.one("SELECT * FROM announcement WHERE id = ?", key) if key else None
    if key and not old:
        raise UserError("that announcement does not exist any more")
    d = dict({k: old[k] for k in ("kind", "title", "text", "start", "end", "expected", "incident")}, impact=old["impact"] or "partial", offers=json.loads(old["offers"])) if old else {"kind": "incident", "impact": "partial", "offers": [], "start": now}
    d.update(body)
    title, text, there = line(d, "title", 120, True, "The heading"), words(d, "text", 2000, "The text"), {r["id"] for r in db.all("SELECT id FROM offer")}
    _harmless(title, text)
    kind, offers = among(d, "kind", [k[0] for k in KINDS]), _keys(d["offers"], MAX_OFFERS, lambda v: isinstance(v, int) and not isinstance(v, bool) and v in there, "the services")
    start, end, expected = _moment(d, "start", "The beginning", True), _moment(d, "end", "The end"), _moment(d, "expected", "The expected time")
    if end is not None and end < start or expected is not None and expected < start:
        raise UserError("it ends before it begins")
    if kind == "maintenance" and end is None:
        raise UserError("say when the maintenance ends")
    incident = d.get("incident")
    if incident is not None and (isinstance(incident, bool) or not isinstance(incident, int) or incident != (old or {}).get("incident") and not app.monitor.store.one("SELECT 1 AS x FROM cases WHERE id = ?", incident)):
        raise UserError("that incident does not exist")
    values = (kind, among(d, "impact", [i[0] for i in IMPACT]) if kind == "incident" else "", title, text, json.dumps(offers), start, end, expected if kind == "incident" else None, incident, now)
    if old:
        db.write(("UPDATE announcement SET kind = ?, impact = ?, title = ?, text = ?, offers = ?, start = ?, end = ?, expected = ?, incident = ?, changed = ? WHERE id = ?", values + (key,)))
        return key
    if db.one("SELECT count(*) AS n FROM announcement")["n"] >= MAX_ANNOUNCEMENTS:
        db.write(("DELETE FROM announcement WHERE id = (SELECT id FROM announcement WHERE end IS NOT NULL AND end < ? ORDER BY end LIMIT 1)", (now,)))
        if db.one("SELECT count(*) AS n FROM announcement")["n"] >= MAX_ANNOUNCEMENTS:
            raise UserError("there are too many announcements; delete old ones first")
    return db.write(("INSERT INTO announcement (kind, impact, title, text, offers, start, end, expected, incident, changed, who, created) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", values + (who["name"], now)))


def add_update(db, key, body, now):
    """What is new about an announcement. done: with it, the matter is over."""
    only(body, "text", "done")
    a, text = db.one("SELECT * FROM announcement WHERE id = ?", key), words(body, "text", 1000, "The text")
    if not a:
        raise UserError("that announcement does not exist any more")
    done = flag(body, "done")
    if not text and not done:
        raise UserError("write what is new")
    _harmless(text)
    rows = json.loads(a["updates"]) + ([{"time": now, "text": text}] if text else [])
    if len(rows) > MAX_UPDATES:
        raise UserError("this announcement has too many updates; begin a new one")
    db.write(("UPDATE announcement SET updates = ?, changed = ?, end = ? WHERE id = ?", (json.dumps(rows), now, max(now, a["start"]) if done else a["end"], key)))


def withdraw(db, key):
    if not db.one("SELECT 1 AS x FROM announcement WHERE id = ?", key):
        raise UserError("that announcement does not exist any more")
    db.write(("DELETE FROM announcement WHERE id = ?", (key,)))


def choices(app):
    """[(key, name)] of everything that is watched and could belong to a service of the page."""
    m = app.monitor
    with m.lock:
        live = [(t.key, t.name) for t in m.targets.values() if t.kind != "site" and t.key not in dict(BASICS)]
    order = {"service": 0, "device": 1}
    out = BASICS + sorted(live, key=lambda x: (order.get(x[0].partition(":")[0], 2), x[1].lower()))
    known = {k for k, _ in out}
    for s in app.services().values():                                   # saved, but not watched at the moment
        if "service:" + s["id"] not in known:
            out.append(("service:" + s["id"], s["name"]))
    if m.store:
        out += [("device:%d" % r["id"], r["name"]) for r in m.store.all("SELECT id, name FROM device WHERE important = 1 AND state = 'known' ORDER BY name COLLATE NOCASE") if "device:%d" % r["id"] not in known]
        out += [("site:%d" % r["id"], "Location: " + r["name"]) for r in m.store.all("SELECT id, name FROM site ORDER BY name COLLATE NOCASE")]
    return out


def suggestions(app):
    """The usual services that this installation could show, with the watched parts that fit each of them."""
    there, taken, out = dict(choices(app)), {r["name"].lower() for r in app.look.db.all("SELECT name FROM offer")}, []
    for name, text, picture, fits in SUGGESTED:
        parts = [f for f in fits if f in there] + ["service:" + s["id"] for s in app.services().values() if "icon:" + s["icon"] in fits or "type:" + s["type"] in fits]
        if parts and name.lower() not in taken:
            out.append({"name": name, "text": text, "icon": picture, "parts": parts})
    return out


# --- how it is now --------------------------------------------------------------------------------------------------------

def _parts_now(app, now):
    """{key: "ok", "slow", "down", "maintenance" or "unknown"} of everything that is watched."""
    m = app.monitor
    with m.lock:
        live = {t.key: (bool(t.down), bool(t.slow), t.state()) for t in m.targets.values() if t.kind != "site"} if m.on and not m.problem else {}
    out = {k: "maintenance" if m.alerts.maintenance(k, now) else "down" if down else "slow" if slow else "unknown" if state == "untested" else "ok" for k, (down, slow, state) in live.items()}
    if m.store and m.store.one("SELECT 1 AS x FROM site"):
        for r in sites.view(m, settings.current(), False, False, now)["sites"]:
            if r["id"]:
                bad = [p for p in r["parts"] if p["part"] in ("gateway", "internet") and p["status"] == "problem"]
                out["site:%d" % r["id"]] = "maintenance" if m.alerts.maintenance("site:%d" % r["id"], now) else "down" if r["status"] == "offline" or bad else "unknown" if not r["current"] else "ok"
    return out


def _state(o, live, news, now):
    """What the page says about one service: what was set by hand, or the worse of what the monitoring sees and what IT has announced."""
    mine = [a for a in news if o["id"] in a["ids"] and a["start"] <= now and (a["end"] is None or a["end"] > now)]
    seen, told = _seen(o, live, any(a["kind"] == "maintenance" for a in mine), now), [a["impact"] for a in mine if a["kind"] == "incident"]
    by_hand = o["state"] and (o["state_until"] is None or o["state_until"] > now)
    return seen if by_hand else min([seen] + told, key=WORST.index)


def _seen(o, live, planned, now):
    if o["state"] and (o["state_until"] is None or o["state_until"] > now):
        return o["state"]
    parts = [live.get(k, "unknown") for k in json.loads(o["parts"])]
    if planned or parts and all(p == "maintenance" for p in parts):
        return "maintenance"
    tested = [p for p in parts if p not in ("unknown", "maintenance")]
    if not tested:
        return "unknown"
    down = tested.count("down")
    return "major" if down == len(parts) else "partial" if down else "slow" if "slow" in tested and o["slow"] else "operational"


def _announcements(db, since, names):
    """[{...}] as the page shows them, the newest first. names: {number: name} of the services."""
    out = []
    for a in db.all("SELECT * FROM announcement WHERE end IS NULL OR end > ? ORDER BY start DESC, id DESC", since):
        out.append({"id": a["id"], "kind": a["kind"], "impact": a["impact"], "title": a["title"], "text": a["text"], "offers": [names[i] for i in json.loads(a["offers"]) if i in names], "ids": json.loads(a["offers"]), "start": a["start"], "end": a["end"],
                    "expected": a["expected"], "incident": a["incident"], "updates": list(reversed(json.loads(a["updates"]))), "changed": a["changed"], "who": a["who"]})
    return out


def _windows(app, offers, now):
    """Planned maintenance of the parts behind the services, which is written down for the monitoring. The page says when, and never what exactly."""
    a, out = app.monitor.alerts, []
    with a.lock:
        found = [(w, alerts.occurrences(w, now)) for w in a.windows]
    for w, o in found:
        hit = [x["name"] for x in offers if json.loads(x["parts"]) and (not w["targets"] or set(w["targets"]) & set(json.loads(x["parts"])))]
        if o and hit and o[0] < now + AHEAD:
            out.append({"start": o[0], "end": o[1], "offers": hit})
    return sorted(out, key=lambda x: x["start"])


# --- how it was -------------------------------------------------------------------------------------------------------------

def _times(app, start, now, wanted):
    """{key: (when it was watched, when it was down)} of the parts that are needed, without planned maintenance."""
    store = app.monitor.store
    rows = {r["key"]: r["id"] for r in store.all("SELECT id, key FROM target") if r["key"] in wanted}
    spans, downs = store.spans(start, now), {}
    for i in store.incidents(start, now):
        if i["kind"] == "down" and not i["planned"]:
            downs.setdefault(i["target"], []).append((max(start, i["start"]), i["end"] or now))
    return {k: (join(spans.get(t, ([], []))[0]), join(sorted(downs.get(t, [])))) for k, t in rows.items()}


def past(app, offers, days, now):
    """{number of a service: {"uptime": percent or None, "days": [[date, percent or None]]}}. The parts of a service count alike."""
    today = localtime.parts(now).date()
    dates = [(today - datetime.timedelta(days=n)).isoformat() for n in range(days - 1, -1, -1)]
    edges = [daybook.bounds(d) for d in dates]
    wanted = {k for o in offers for k in json.loads(o["parts"])}
    times, store = _times(app, edges[0][0], now, wanted), app.monitor.store
    daily = {}
    for k in wanted:
        if k.startswith("site:"):
            known = daybook.days(store, int(k[5:]), dates[0], dates[-1], now)
            daily[k] = [((known[d][1].get("watched") or 0), (known[d][1].get("down") or 0)) if d in known else (0, 0) for d in dates]
        else:
            watched, down = times.get(k, ([], []))
            lost = join(common(watched, down))
            daily[k] = [(length(common(watched, [e])), length(common(lost, [e]))) for e in edges]
    out = {}
    for o in offers:
        rows = [daily[k] for k in json.loads(o["parts"])]
        sums = [(sum(r[n][0] for r in rows), sum(r[n][1] for r in rows)) for n in range(len(dates))]
        out[o["id"]] = {"uptime": percent(sum(s[0] for s in sums), sum(s[1] for s in sums)), "days": [[d, percent(*s)] for d, s in zip(dates, sums)]}
    return out


def interruptions(app, offers, start, now):
    """What has failed lately, in words for everybody: which service, from when to when. Failures with the same cause are one."""
    owner, out = {}, {}
    for o in offers:
        for k in json.loads(o["parts"]):
            owner.setdefault(k, []).append(o)
    if not owner:
        return []
    for i in app.monitor.store.incidents(start, now):
        if i["kind"] == "down" and not i["planned"] and i["key"] in owner:
            r = out.setdefault(i["cid"] or -i["id"], {"start": i["start"], "end": i["end"], "offers": [], "keys": set(), "cid": i["cid"]})
            r["start"], r["end"] = min(r["start"], i["start"]), None if r["end"] is None or i["end"] is None else max(r["end"], i["end"])
            r["keys"].add(i["key"])
            r["offers"] += [o["name"] for o in owner[i["key"]] if o["name"] not in r["offers"]]
    for c in app.monitor.store.all("SELECT id, site, start, end, part FROM cases WHERE site > 0 AND planned = 0 AND part IN ('gateway', 'internet') AND ifnull(end, 9e15) > ?", start):
        if "site:%d" % c["site"] in owner:
            out.setdefault("c%d" % c["id"], {"start": c["start"], "end": c["end"], "offers": [o["name"] for o in owner["site:%d" % c["site"]]], "keys": {"site:%d" % c["site"]}, "cid": c["id"]})
    parts = {o["name"]: json.loads(o["parts"]) for o in offers}
    rows = [{"start": r["start"], "end": r["end"], "offers": r["offers"], "whole": all(set(parts[n]) <= r["keys"] for n in r["offers"]), "incident": r["cid"]} for r in out.values()]
    return sorted(rows, key=lambda r: -r["start"])[:30]


# --- the page ---------------------------------------------------------------------------------------------------------------

def make(app):
    """The page as an administrator sees it. visitor() takes out what is not for everybody."""
    db, now, s = app.look.db, time.time(), conf(app.look.db)
    offers = db.all("SELECT * FROM offer ORDER BY position, id")
    names, since = {o["id"]: o["name"] for o in offers}, now - s["days"] * 86400
    news = _announcements(db, since, names)
    live, watched = _parts_now(app, now), bool(app.monitor.store)
    old = app.look.shelf.get(("status past", json.dumps([[o["id"], o["parts"]] for o in offers]), s["days"], localtime.parts(now).date().isoformat()), 300, lambda: past(app, offers, s["days"], now)) if s["uptime"] and watched and offers else {}
    rows = [{"id": o["id"], "name": o["name"], "text": o["text"], "icon": o["icon"], "state": _state(o, live, news, now), "uptime": old.get(o["id"], {}).get("uptime"), "days": old.get(o["id"], {}).get("days", []),
             "parts": [[k, live.get(k, "unknown")] for k in json.loads(o["parts"])], "set": o["state"] if o["state"] and (o["state_until"] is None or o["state_until"] > now) else "", "until": o["state_until"], "slow": bool(o["slow"])} for o in offers]
    return {"now": now, "title": s["title"], "intro": s["intro"], "audience": s["audience"], "period": s["days"], "state": min((r["state"] for r in rows), key=WORST.index) if rows else "unknown", "offers": rows,
            "news": [a for a in news if a["end"] is None or a["end"] > now], "over": [a for a in news if a["end"] is not None and a["end"] <= now and a["kind"] == "incident"],
            "planned": _windows(app, offers, now) if s["planned"] else [], "past": interruptions(app, offers, since, now) if s["history"] and watched else [], "states": STATES}


def shown(app):
    """The same page for everybody who asks within ten seconds."""
    return app.look.shelf.get(("status page",), 10, lambda: make(app))


def changed(app):
    app.look.shelf.drop("status page")
    app.look.shelf.drop("status past")


def visitor(app, links=False):
    """What everybody may read. links: this person is signed in and may open incidents."""
    d = shown(app)
    news = lambda a: {k: a[k] for k in ("id", "kind", "title", "text", "offers", "start", "end", "expected", "updates", "changed")}
    joined = lambda a: dict(news(a), **({"link": "#/incidents/%d" % a["incident"]} if links and a["incident"] else {}))
    return {**{k: d[k] for k in ("now", "title", "intro", "period", "state", "planned", "states")}, "offers": [{k: o[k] for k in ("id", "name", "text", "icon", "state", "uptime", "days")} for o in d["offers"]],
            "news": [joined(a) for a in d["news"]], "over": [joined(a) for a in d["over"]],
            "past": [dict({k: r[k] for k in ("start", "end", "offers", "whole")}, **({"link": "#/incidents/%d" % r["incident"]} if links and r["incident"] else {})) for r in d["past"]], "contact": branding.public(app.look.db)["contact"]}


def open_to(app, who):
    """May this person read the page? who: None for somebody who has not signed in."""
    if not app.look.usable():
        return False
    a = conf(app.look.db)["audience"]
    return a == "everyone" or bool(who) and (a == "people" or allowed(who, "status page"))


def editor(app):
    """Everything that the page for administrators needs."""
    d, db = make(app), app.look.db
    return dict(d, conf=conf(db), audiences=AUDIENCES, kinds=KINDS, impacts=IMPACT, choices=choices(app), suggested=suggestions(app), pictures=PICTURES, monitored=app.monitor.on,
                over=_announcements(db, 0, {o["id"]: o["name"] for o in d["offers"]})[:100], cases=[{"id": c["id"], "name": c["name"], "start": c["start"]} for c in (app.monitor.store.all("SELECT id, name, start FROM cases WHERE end IS NULL AND planned = 0 ORDER BY start DESC LIMIT 30") if app.monitor.store else [])])
