"""The addresses under /api/meraki/. Nothing here changes anything at Cisco Meraki; what people decide is only written down in NetMedic."""
import re

from . import merakifail, merakifind, merakiha, merakisync, merakiview, merakiwatch, unify, virtview
from .core import UserError
from .linkroutes import MISSING
from .permissions import allowed
from .virtview import order, page

FILTERS = ("q", "org", "net", "place", "health", "type", "look", "vlan", "way", "at", "state", "severity", "category", "kind", "source", "device", "days")
KINDS = {"appliances": "appliance", "switches": "switch", "aps": "wireless", "devices": None}
COMMON = ("name", "status", "model", "ip", "firmware", "net", "place", "since", "type", "serial")
SORTS = {"devices": COMMON, "switches": COMMON + ("used", "free", "errors", "watts"), "aps": COMMON + ("clients", "busy", "failed", "delay"), "appliances": COMMON, "networks": ("name", "status", "org", "devices", "clients", "offline"), "organizations": ("name", "status", "devices", "networks"),
         "uplinks": ("name", "status", "port", "loss", "delay", "down", "up", "net"), "vpn": ("name", "status", "mode"), "vlans": ("vlan", "name", "subnet", "ports", "clients", "net")}
MAC = r"[0-9a-f]{2}(?::[0-9a-f]{2}){5}"


def _ready(c, view):
    x = view.x
    s = merakisync.standing(x, c.now)
    return {"now": c.now, "on": x.on, "ready": bool(view.db and view.parts("org")), "may": allowed(c.who, "connections"), "edit": allowed(c.who, "devices"), "decide": allowed(c.who, "incidents"), "people": view.people, "worked": s["worked"], "busy": x.busy, "sync": s,
            "stale": [{"name": x.title, "id": x.name, "error": s["error"], "worked": s["worked"], "title": s["text"], "about": s["about"]}] if s["broken"] else []}


def _meraki(c, rest):
    c.need("technical details")
    c.need("devices")
    x = c.app.links.services["meraki"]
    view = merakiview.View(c.app, c.now, allowed(c.who, "people"))
    m = re.match(r"^/([a-z]+)(?:/(\d{1,11}|[a-z]+))?(?:/([a-z]+))?$", rest)
    what, key, more = m.groups() if m else (rest, None, None)
    if what == "config":
        return _config(c, x, view, key, more)
    if c.method == "POST":
        return _post(c, x, view, what, key, more)
    if c.method != "GET":
        return MISSING
    f = {k: c.get(k)[:120] for k in FILTERS if c.get(k)}
    d = _get(c, view, f, what, key and int(key) if key and key.isdigit() else key, more)
    return dict(_ready(c, view), **d) if isinstance(d, dict) else d


def _config(c, x, view, key, more):
    """Copies of the configuration. What they say about the protection of a network is only for those who have this permission."""
    c.need("configurations")
    if more or c.method == "POST" and key != "now" or c.method not in ("GET", "POST"):
        return MISSING
    if c.method == "POST":
        if c.body() != {}:
            raise UserError("bad request")
        x.conf.again(c.now)
        try:
            x.order(c.now)
        except UserError:                                  # one has just ended, or Meraki wants to be left alone: the next one reads it
            pass
        return {"ok": True}
    if key:
        return dict(_ready(c, view), **x.conf.one(int(key), c.number("against", None, 1))) if key.isdigit() else MISSING
    return dict(_ready(c, view), **x.conf.view(c.now, c.get("place")[:80], c.number("days", 30, 1, 3650), c.number("page", 0, 0, 1000)))


def _get(c, view, f, what, key, more):
    if not what:
        return view.overview(f)
    if not view.db and what != "review":
        return {"rows": [], "total": 0, "page": 0, "pages": 0, "choices": view.choices()}
    if what == "sync" and not key:
        x = view.x
        if c.get("brief"):
            return {}
        return {"log": merakisync.log(x, c.now), "abilities": merakisync.abilities(x), "usage": x.usage(c.now)}
    if what == "alerts" and isinstance(key, int) and not more:
        return view.alarms().one(key)
    if isinstance(key, int):
        return _one(c, view, what, key, more)
    if more:
        return MISSING
    at, sort = c.number("page", 0, 0, 100000), c.get("sort") or ("vlan" if what == "vlans" else "name")
    if key == "export":
        return _file(c, view, f, what, sort)
    if what == "clients" and key == "one":
        net, mac = c.get("net")[:80], c.get("mac")
        if not re.match("^%s$" % MAC, mac):
            raise UserError("bad request")
        return view.wireless(net, mac) if c.get("wireless") else view.one_client(net, mac)
    if what == "about" and not key:
        d = c.get("device")
        return {"rows": merakifind.about(c.app.links, int(d) if re.match(r"^\d{1,12}$", d or "") else None, unify.plain_ip(c.get("address")[:60]) or None)}
    if what == "failures" and key in ("single", "one", "text"):
        q, mac = {k: c.get(k)[:120] for k in merakifail.KEYS if c.get(k)}, unify.clean_mac(c.get("mac")[:40]) or ""
        if key == "single":
            return view.fails().single(q)
        if not mac:
            raise UserError("bad request")
        return view.fails().one(q.get("net") or "", mac) if key == "one" else c.handler.send_file("netmedic-client-%s.txt" % mac.replace(":", ""), "text/plain; charset=utf-8", view.fails().text(q.get("net") or "", mac).encode())
    if key:
        return MISSING
    if what in KINDS:
        rows = view.devices(f, KINDS[what])
        if what == "devices" and f.get("type"):
            rows = [r for r in rows if r["type"] == f["type"]]
        extra = {"pairs": view.pairs()} if what == "appliances" else {"types": sorted({p["data"]["type"] for p in view.parts("dev")})} if what == "devices" else {}
        return dict(page(order(rows, sort, SORTS[what]), at), choices=view.choices(), **extra)
    if what == "ports":
        return dict(_ports(view, f, sort, at), choices=view.choices())
    if what == "clients":
        return dict(view.client_page(f, sort, at), choices=view.choices())
    make = {"networks": view.networks, "organizations": view.organizations, "uplinks": view.uplinks, "vpn": view.tunnels, "vlans": view.vlans}.get(what)
    if make:
        rows = make(f)
        return dict(page(order([dict(r, vlan=r["vlan"]) for r in rows] if what == "vlans" else rows, sort, SORTS[what]), at), choices=view.choices())
    if what == "firmware":
        return dict(view.firmware(f), choices=view.choices())
    if what == "portlog":
        return dict(view.port_log(f, c.get("kind"), c.number("days", 30, 1, 730), at), choices=view.choices())
    if what == "events":
        return dict(view.net_events(f["net"], c.get("kind"), f.get("q")) if f.get("net") else {"rows": [], "kinds": []}, choices=view.choices(), own=view.events(60))
    if what == "failures":
        return dict(view.fails().page({k: c.get(k)[:120] for k in merakifail.KEYS if c.get(k)}, at), choices=view.choices())
    if what == "history":
        if c.get("part"):
            return view.curve(c.number("part"), c.get("metric"), c.get("range") or "7d")
        return {"parts": [{"id": p["id"], "name": p["name"], "type": p["data"]["type"], "net": view.net(p["data"]["net"])["name"], "metrics": ms} for p in view.parts("dev") for ms in [[m for m in merakiview.METRICS.get(p["data"]["type"], []) if view.db.one("SELECT 1 AS x FROM series WHERE part = ? AND metric = ?", p["id"], m[0])]] if ms]}
    if what == "alerts":
        return dict(view.alarms().page(f, at, virtview.PAGE), choices=view.choices())
    if what == "review":
        return view.review()
    return MISSING


def _ports(view, f, sort, at, size=virtview.PAGE):
    key, keys = sort.lstrip("-"), {"name": lambda r: r["order"], "status": lambda r: virtview.RANK.get(r["status"], 9), "speed": lambda r: r["speed"], "used": lambda r: r["used"], "traffic": lambda r: r["traffic"], "watts": lambda r: r["watts"], "since": lambda r: r["since"]}
    if key not in keys:
        raise UserError("bad request")
    rows = sorted(view.ports(f), key=lambda r: r["order"])
    there = [r for r in rows if keys[key](r) is not None]
    rows = sorted(there, key=keys[key], reverse=sort.startswith("-")) + [r for r in rows if keys[key](r) is None]
    d = page(rows, at, size)
    return dict(d, rows=[view.port(r["part"]) for r in d["rows"]])


def _file(c, view, f, what, sort):
    if what in KINDS:
        name, text = what, merakiview.devices_csv(order(view.devices(f, KINDS[what]), sort, SORTS[what]))
    elif what == "clients":
        name, text = what, merakiview.clients_csv(view.client_page(f, sort, 0, 100000)["rows"], view.people)
    elif what == "ports":
        name, text = what, merakiview.ports_csv(_ports(view, f, sort, 0, 100000)["rows"])
    else:
        return MISSING
    return c.handler.send_file("netmedic-meraki-%s.csv" % name, "text/csv; charset=utf-8", text.encode())


def _one(c, view, what, key, more):
    port = c.get("port")[:80]
    if what != "devices":
        return MISSING
    if not more:
        return view.one(key)
    if more == "port":
        return view.one_port(key, port, c.number("days", 30, 1, 730))
    if more == "use":
        return view.port_use(key, port, c.get("range") or "24h")
    make = {"packets": lambda: view.packets(key, port), "signals": lambda: view.signals(key), "direct": lambda: view.direct(key)}.get(more)
    return make() if make else MISSING


def _post(c, x, view, what, key, more):
    c.need("incidents" if what == "alerts" else "connections" if what == "pairs" else "devices")
    body = c.body(1 << 18)
    if not isinstance(body, dict):
        raise UserError("bad request")
    if what == "sync" and not key and not body:            # it changes nothing, and x.order takes care that it does not come too often
        x.order(c.now)
        return {"ok": True, "sync": merakisync.standing(x, c.now)}
    if what == "alerts" and key and key.isdigit() and more:
        view.alarms().decide(int(key), more, c.who["name"], body)
        view.kept.clear()
        return dict(_ready(c, view), **view.alarms().one(int(key)))
    if what == "pairs" and key and key.isdigit() and more:
        merakiha.decide(view, int(key), more, c.who["name"], body)
        view.kept.clear()
        x.watch.looked = 0.0
        return dict(_ready(c, view), pairs=view.pairs())
    if what == "who" and key in ("name", "asset", "note") and not more:
        mac = unify.clean_mac(str(body.pop("mac", ""))[:40])
        if not mac or not view.db:
            raise UserError("bad request")
        view.who_is().decide(mac, key, c.who["name"], body)
        x.watch.looked = 0.0
        return {"ok": True}
    if what == "devices" and key and key.isdigit() and more == "device":
        p = view.part(int(key), "dev")
        if set(body) != {"device"} or not (body["device"] is None or isinstance(body["device"], int) and not isinstance(body["device"], bool)):
            raise UserError("bad request")
        unify.choose(c.app.links, x.name, p["ref"], body["device"], c.now)
        out = {"ok": True}
    elif what == "review" and key == "import" and not more:
        if set(body) - {"rows", "location", "department"}:
            raise UserError("bad request")
        out = unify.bring(c.app.links, x.name, x.title, c.who["name"], unify.plan(c.app.links, x.name, merakiwatch.things(x))["rows"], body, c.now)
    else:
        return MISSING
    x.watch.pairs, x.watch.stale = (0.0, {}), True
    c.app.depends.dirty()
    return out


ROUTES = {"meraki": _meraki}
