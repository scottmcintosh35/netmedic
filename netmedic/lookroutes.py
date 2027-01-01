"""The addresses under /api/ of what version 1.8 has added: branding, search, dashboards and their widgets."""
import hashlib
import json
import re
import time

from . import addresslog, addressplan, boards, branding, finder, known, linkroutes, makers, merakiroutes, netinfo, profile, reporting, settings, statuspage, topology, tracing, virtroutes, voip, voipdiag, voipvendor, voipwatch, wallboards, widgets
from .core import UserError
from .dashstore import only
from .permissions import allowed

MISSING = linkroutes.MISSING


def _brand(c, rest):
    """What is set, for whoever may change it. What everybody sees comes with /api/session."""
    c.need("branding")
    db, m = c.app.look.db, re.match(r"^/(logo(?:-light|-dark)?|favicon)$", rest)
    if c.method == "POST" and not rest:
        branding.save(db, c.body())
    elif c.method == "POST" and rest == "/try":                              # the preview: checked in the same way, but not kept
        d = branding.clean(c.body())
        return {"values": d, "colors": branding.shades(d["accent"]) if d["accent"] else None}
    elif c.method == "DELETE" and not rest:
        branding.remove(db)
    elif m and c.method == "POST":
        branding.upload(db, m.group(1), c.handler.rfile.read(c.handler._body(branding.MAX_PICTURE)))
    elif m and c.method == "DELETE":
        branding.remove(db, m.group(1))
    elif c.method != "GET" or rest:
        return MISSING
    return branding.view(db)


def _search(c, rest):
    return finder.search(c, c.get("q")) if c.method == "GET" and not rest else MISSING


def _boards(c, rest):
    """The dashboards of this person, those that are shared, and the templates."""
    db, m = c.app.look.db, re.match(r"^/(\d{1,11}|[a-z]{3,20})(?:/(reset|lock|share|export))?$", rest)
    if c.method == "GET" and not rest:
        return dict(boards.listing(db, c.who), catalog=widgets.catalog(c.who))
    if c.method == "GET" and rest == "/choices":
        return _choices(c)
    if c.method == "POST" and rest in ("", "/import", "/default"):
        if rest == "/default":
            boards.choose(db, c.who, c.body())
            return boards.listing(db, c.who)
        key, lost = boards.bring(db, c.who, c.body(1 << 20)) if rest else (boards.create(db, c.who, c.body(), c.now), [])
        return dict(boards.load(db, c.who, key), lost=lost)
    if not m:
        return MISSING
    key, what = m.groups()
    if c.method == "GET" and what == "export":
        name = re.sub(r"[^A-Za-z0-9]+", "-", boards.load(db, c.who, key)["name"]).strip("-").lower() or "dashboard"
        return c.handler.send_file("netmedic-%s.json" % name, "application/json", json.dumps(boards.export(db, c.who, key), indent=2).encode())
    if c.method == "GET" and not what:
        return boards.load(db, c.who, key)
    if c.method == "DELETE" and not what:
        boards.delete(db, c.who, key)
        return boards.listing(db, c.who)
    if c.method != "POST" or what == "export":
        return MISSING
    if what == "share":
        boards.share(db, c.who, key, c.body(), c.now)
        return boards.listing(db, c.who)
    try:
        if what == "reset":
            c.body()
            boards.reset(db, c.who, key, c.now)
        elif what == "lock":
            boards.lock(db, c.who, key, c.body())
        else:
            boards.save(db, c.who, key, c.body(1 << 18), c.now)
    except boards.Changed as e:
        raise c.handler.reply(409, {"error": str(e)})
    return boards.load(db, c.who, key)


def _choices(c):
    """What the filters of a widget can be set to, as far as this person sees it."""
    out = {"sites": [[k, v] for k, v in c.names.items()], "services": [], "devices": [], "places": [], "departments": []}
    if c.who.get("here", True):
        out["services"] = [[s["id"], s["name"]] for s in sorted(c.app.services().values(), key=lambda s: s["name"].lower())]
    found = {r["department"] for r in c.store().all("SELECT DISTINCT department FROM site") if c.names.only is None}
    if allowed(c.who, "devices"):
        rows = c.monitor.store.all("SELECT id, name, location, department FROM device WHERE state = 'known' ORDER BY name COLLATE NOCASE")
        out["devices"], out["places"] = [[d["id"], d["name"]] for d in rows], sorted({d["location"] for d in rows if d["location"]}, key=str.lower)
        found |= {d["department"] for d in rows}
    out["departments"] = sorted({d for d in found if d}, key=str.lower)
    return out


def _widgets(c, rest):
    """The values of all widgets of a page with one request. The page says what it shows already, and gets only what is new."""
    if c.method != "POST" or rest:
        return MISSING
    r = c.body(1 << 18)
    if set(r) - {"widgets", "filter", "have"} or not isinstance(r.get("widgets"), list) or len(r["widgets"]) > widgets.MOST or not isinstance(r.get("have", {}), dict):
        raise UserError("bad request")
    wanted = [widgets.clean_widget(w, n) for n, w in enumerate(r["widgets"], 1)]
    made = widgets.answer(widgets.Round(c.app, c.who, c.now), wanted, widgets.clean_filter(r.get("filter") or {}), r.get("have"))
    return {"now": time.time(), "widgets": made}


def _walls(c, rest):
    """Setting up wallboards and their screens. What the screens themselves ask for is under /api/wall."""
    c.need("wallboards")
    app, m = c.app, re.match(r"^/(\d{1,11})(?:/(screens|here)(?:/(\d{1,11}))?)?$", rest)
    key, what, screen = m.groups() if m else (None, None, None)
    if c.method == "POST" and not rest:
        wallboards.save(app, c.who, c.body())
    elif c.method == "POST" and m and not what:
        wallboards.save(app, c.who, c.body(), key)
    elif c.method == "DELETE" and m and not what:
        wallboards.delete(app, key)
    elif c.method == "POST" and what == "screens" and not screen:
        wallboards.connect(app, key, c.body())
    elif c.method == "DELETE" and what == "screens" and screen:
        wallboards.disconnect(app, key, screen)
    elif c.method == "POST" and what == "here" and not screen:
        extra = (wallboards.here(app, c.handler, key, c.body()),)
        return c.handler.send_json(wallboards.listing(app, c.who), extra)
    elif c.method != "GET" or rest:
        return MISSING
    return wallboards.listing(app, c.who)


def _map(c, rest):
    """The network map. have: the mark of what the page shows; while nothing has changed, only that is said."""
    c.need("devices")
    db, m = c.app.look.db, re.match(r"^/nodes/(\d{1,11})$", rest)
    if c.method == "GET" and not rest:
        d = topology.cached(c.app, c.who, c.now)
        d["mark"] = d.get("mark") or hashlib.sha256(json.dumps(d, sort_keys=True, default=str).encode()).hexdigest()[:16]
        if c.get("have") == d["mark"]:
            return {"now": c.now, "mark": d["mark"]}
        group = c.get("group") if c.get("group") in dict(topology.GROUPS) else ""
        at, whose = topology.places(db, c.who, group)
        # On first visit choose the layout before sending hundreds of nodes over the wire.
        if c.get("group") == "auto" and not whose and len(d["nodes"]) > 150:
            if 2 < len({n.get("location") for n in d["nodes"]}) <= 40:
                group = "location"
                at, whose = topology.places(db, c.who, group)
        return dict(d, now=c.now, group=group, places=at, arranged=whose, may=allowed(c.who, "map"))
    if c.method == "POST" and rest == "/layout":
        topology.arrange(db, c.who, c.body(1 << 20))
        return {"ok": True}
    c.need("map")
    if c.method == "POST" and rest == "/edges":
        topology.connect(c.app, c.who, c.body(), c.now)
    elif c.method == "POST" and rest == "/edges/delete":
        body = only(c.body(), "a", "b")
        topology.disconnect(c.app, str(body.get("a")), str(body.get("b")))
    elif c.method == "POST" and rest == "/kind":
        topology.call_it(c.app, c.who, c.body(), c.now)
    elif c.method == "POST" and rest == "/nodes":
        topology.node(c.app, c.who, c.body(), c.now)
    elif c.method == "POST" and m:
        topology.node(c.app, c.who, c.body(), c.now, int(m.group(1)))
    elif c.method == "DELETE" and m:
        topology.remove(c.app, int(m.group(1)))
    else:
        return MISSING
    return {"ok": True}


def _device(c, rest):
    """The page of one device."""
    c.need("devices")
    c.store()
    m = re.match(r"^/(\d{1,12})(?:/(performance|history|notes|addresses|primary|web)(?:/(\d{1,12}))?)?$", rest)
    if not m or (c.method == "GET") != (m.group(2) not in ("notes", "primary", "web")) or m.group(3) and c.method != "DELETE":
        return MISSING
    key, what = int(m.group(1)), m.group(2)
    if what == "notes":
        if c.method == "POST":
            profile.remark(c.app, c.who, key, c.body(), c.now)
        elif m.group(3):
            profile.unremark(c.app, c.who, key, int(m.group(3)))
        else:
            return MISSING
    if what == "addresses":
        return dict(addresslog.of(c.app.monitor.store, key, c.number("page", 0, 0, 100000)), now=c.now)
    if what in ("primary", "web"):
        (netinfo.primary if what == "primary" else netinfo.web_address)(c.app.links, c.who["name"], key, c.body(), c.now)
    if what == "performance":
        return profile.performance(c.app, c.who, key, c.get("period", "24h"), c.now)
    if what == "history":
        return profile.history(c.app, c.who, key, c.now, c.get("kind"), min(int(c.get("page") or 0), 200) if (c.get("page") or "0").isdigit() else 0)
    return profile.build(c.app, c.who, key, c.now)


def _addresses(c, rest):
    """Which device had an address, now or before."""
    c.need("devices")
    if c.method != "GET" or rest:
        return MISSING
    return dict(addresslog.search(c.store(), c.get("q"), c.number("page", 0, 0, 100000)), now=c.now)


def _plan(c, rest):
    """How full the networks are. Only whoever may change the settings writes something down about them."""
    c.need("devices")
    store, s, may = c.store(), settings.current(), allowed(c.who, "settings")
    if c.method == "POST" and not rest:
        c.need("settings")
        addressplan.save(store, c.body(), c.who["name"], c.now)
    elif c.method == "DELETE" and not rest:
        c.need("settings")
        addressplan.remove(store, c.get("net"))
    elif c.method != "GET" or rest:
        return MISSING
    elif c.get("net"):
        return addressplan.one(c.app, s, c.get("net"), c.number("block", 0, 0, 255), c.now, may)
    return addressplan.view(c.app, s, c.now, may)


def _phones(c, rest):
    """The telephones, their extensions and the voice networks. Who uses a phone is only told to those who may see the names of people."""
    c.need("technical details")
    store, people = c.store(), allowed(c.who, "people")
    if c.method == "GET" and not rest:
        some = voip.phones(c.app, c.now, people)
        found = voip.find(some, c.get("q")) if c.get("q") else some
        return {"now": c.now, "phones": found, "total": len(some), "extensions": voip.directory(some), "flaws": voip.FLAWS, "unknown": voip.UNKNOWN, "vendor": voip.vendor(store), "may": {"devices": allowed(c.who, "devices"), "settings": allowed(c.who, "settings")}}
    if c.method == "GET" and rest == "/quality":
        return voipwatch.quality(store, c.number("device", 0, 0, 10 ** 11), c.get("span") or "24h", c.now)
    if c.method == "GET" and rest == "/settings":
        c.need("settings")
    elif c.method == "POST" and rest == "/extension":
        c.need("devices")
        body = c.body()
        if set(body) != {"device", "extension"} or isinstance(body["device"], bool) or not isinstance(body["device"], int):
            raise UserError("bad request")
        voip.assign(store, body["device"], body["extension"], c.who["name"], c.now)
        return {"ok": True}
    elif c.method == "POST" and rest == "/diagnose":
        c.need("devices")                                  # it sends pings
        body = c.body()
        if set(body) != {"device"} or isinstance(body["device"], bool) or not isinstance(body["device"], int):
            raise UserError("bad request")
        return voipdiag.diagnose(c.app, body["device"], c.now, people)
    elif c.method == "POST" and rest == "/support":
        c.need("devices")
        return voipvendor.report(c.app, c.body(), c.who["name"], c.now, people)
    elif c.method == "POST" and rest == "/vendor":
        c.need("settings")
        voip.save_vendor(store, c.body(), c.who["name"], c.now)
        c.app.links.audit("phones", "The provider of the telephone service was changed", c.who["name"])
    elif c.method == "POST" and rest == "/rules":
        c.need("settings")
        voip.save_rules(store, c.body(), c.who["name"], c.now)
        c.app.links.audit("phones", "The rules for telephone extensions were changed", c.who["name"])
    elif c.method == "POST" and rest == "/net":
        c.need("settings")
        n = voip.save_net(store, c.body(), c.get("net"), c.who["name"], c.now)
        c.app.links.audit("phones", "The voice network %s was saved" % n["name"], c.who["name"], n["subnet"])
    elif c.method == "DELETE" and rest == "/net":
        c.need("settings")
        voip.remove_net(store, c.get("net"), c.who["name"], c.now)
        c.app.links.audit("phones", "A voice network was removed", c.who["name"], c.get("net"))
    else:
        return MISSING
    return {"vendor": voip.vendor(store), "rules": voip.rules(store), "nets": voip.nets(store), "fields": voip.FIELDS, "every": voip.EVERY, "empty": voip.NET, "day": voipwatch.networks(store, c.now), "watching": bool(settings.current()["monitor"])}


def _reports(c, rest):
    """The kinds of reports and what can be chosen for them, or one report: for the page, or as a file."""
    m = re.match(r"^/([a-z][a-z-]{2,19})$", rest)
    if c.method != "GET" or rest and not m:
        return MISSING
    c.store()
    if not rest:
        return reporting.catalog(c.app, c.who, c.now, c.get("for"))
    k = reporting.kinds().get(m.group(1))
    if not k:
        return MISSING
    if not reporting.may(c.who, k):
        raise c.handler.reply(403, {"error": "Your account may not do this."})
    r, form, download = reporting.make(c.app, c.who, k["id"], c.get, c.now), c.get("format", "json"), c.get("download") == "1"
    return reporting.preview(r) if form == "json" and not download else c.handler.send_report(r, form, download)


def _known(c, rest):
    """What is known already about a problem, before somebody runs a test for it."""
    if c.method != "GET" or rest:
        return MISSING
    c.need("read")
    return known.answer(c.app, c.who, c.names, c.now, c.get("problem") or None, c.get("service") or None)


def _page(c, rest):
    """The status page for its administrators. What everybody reads is at /api/public/status."""
    c.need("status page")
    app, db, m = c.app, c.app.look.db, re.match(r"^/(offers|news)(?:/(\d{1,11})(/update)?)?$", rest)
    what, key, more = (m.group(1), m.group(2) and int(m.group(2)), m.group(3)) if m else (None, None, None)
    if c.method == "POST" and not rest:
        statuspage.save(db, c.body())
    elif c.method == "POST" and rest == "/offers/order":
        statuspage.arrange(db, c.body())
    elif c.method == "POST" and what == "offers" and not more:
        statuspage.offer(app, c.body(), key)
    elif c.method == "DELETE" and what == "offers" and key and not more:
        statuspage.take_away(db, key)
    elif c.method == "POST" and more and what == "news":
        statuspage.add_update(db, key, c.body(), c.now)
    elif c.method == "POST" and what == "news":
        c.store()
        statuspage.announce(app, c.who, c.body(), c.now, key)
    elif c.method == "DELETE" and what == "news" and key and not more:
        statuspage.withdraw(db, key)
    elif c.method != "GET" or rest:
        return MISSING
    return statuspage.editor(app)


def status(handler, app, who):
    """The status page as everybody reads it. who: None for somebody who has not signed in."""
    from .web import Reply
    if who and who.get("must"):
        who = None                                         # signed in only halfway
    if not statuspage.open_to(app, who):
        raise Reply(403 if who else 401, {"error": "The status page is not open yet." if who else "This page is only for people who have signed in.", "private": True})
    d = statuspage.visitor(app, bool(who) and allowed(who, "read") and who.get("here", True) and who.get("sites") is None)
    return handler._json(dict(d, brand=branding.public(app.look.db), signed=bool(who), settings={k: settings.current()[k] for k in ("timezone", "time_format", "theme")}))


ROUTES = {"reports": _reports, "addresses": _addresses, "plan": _plan, "phones": _phones, "known": _known, "page": _page, "map": _map, "device": _device, "brand": _brand, "search": _search, "boards": _boards, "widgets": _widgets, "walls": _walls}
ROUTES.update(virtroutes.ROUTES)
ROUTES.update(merakiroutes.ROUTES)
ROUTES["trace"] = tracing.route
ROUTES["makers"] = makers.route


def public(handler, app, path):
    """What is answered without signing in: the colors and pictures of the organization. True if this was the answer."""
    if path == "/brand.css":
        body, kind = branding.css(app.look.db).encode() if app.look.usable() else b"", "text/css; charset=utf-8"
    else:
        m = re.match(r"^/brand/([a-z-]{1,20})$", path)
        got = m and app.look.usable() and branding.load(app.look.db, m.group(1))
        if not got:
            return False
        kind, body = got
    handler._head(200, kind, len(body), (("Cache-Control", "no-cache" if path == "/brand.css" else "private, max-age=86400"),))
    if handler.command != "HEAD":
        handler.wfile.write(body)
    return True


def about(app, who):
    """The part of /api/session that belongs to the look."""
    if not app.look.usable():
        return {"brand": None}
    out = {"brand": branding.public(app.look.db)}
    if who:
        out["board"], out["status"] = boards.first(app.look.db, who), statuspage.open_to(app, who)
    if who and allowed(who, "branding") and app.look.problem:
        out["look_problem"] = app.look.problem
    return out
