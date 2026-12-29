"""The addresses under /api/virtual/: the pages about clusters, guests and backups. Nothing here changes anything on a cluster or a backup server."""
import re

from . import protect, settings, unify, virtplan, virtview, virtwatch
from .core import UserError
from .linkroutes import MISSING
from .permissions import allowed

FILTERS = ("q", "cluster", "node", "place", "health", "tag", "power", "backup", "guard", "policy", "template", "failed", "open")
SORTS = {"nodes": ("name", "cluster", "status", "cpu", "memory", "wait", "root", "uptime", "version", "running", "place"), "guests": ("name", "vmid", "cluster", "node", "status", "cpu", "memory", "cores", "maxmem", "maxdisk", "uptime", "os", "backup", "snapshots", "place"),
         "storage": ("name", "cluster", "status", "used", "maxdisk", "type"), "protection": ("name", "vmid", "cluster", "node", "guard", "last", "checked", "policy", "server", "store"), "clusters": ("name", "status", "cpu", "memory", "storage", "running", "nodes", "place")}


def _filters(c):
    f = {k: c.get(k)[:120] for k in FILTERS if c.get(k)}
    f["page"] = c.number("page", 0, 0, 100000)
    return f


def _ready(c):
    """Is there anything to show? The pages explain what is missing."""
    v = c.app.links.virtual
    return {"now": c.now, "pve": len(v.all("pve")), "pbs": len(v.all("pbs")), "on": sum(x.on for x in v.all()), "may": allowed(c.who, "connections"), "edit": allowed(c.who, "devices"),
            "stale": [{"name": x.set["label"] or x.title, "id": x.name, "error": s["error"], "worked": s["worked"]} for x in v.all() if x.on for s in [x.state()] if s["error"] or not s["worked"] or c.now - s["worked"] > 3 * x.every() + 120]}


def _list(c, view, kind, rows, known):
    sort = c.get("sort") or "name"
    return dict(virtview.page(virtview.order(rows, sort, known), c.number("page", 0, 0, 100000)), choices=view.choices())


def _virtual(c, rest):
    c.need("technical details")
    c.need("devices")
    v = c.app.links.virtual
    view, f, m = virtview.View(c.app, c.now), _filters(c), re.match(r"^/([a-z]+)(?:/(\d{1,11}|[a-z]+))?(?:/([a-z]+))?$", rest)
    what, key, more = m.groups() if m else (rest, None, None)
    if c.method == "GET":
        d = _get(c, view, f, what, key) if not more else MISSING
        return d if d is MISSING or d is None or not isinstance(d, dict) else dict(_ready(c), **d)
    if c.method != "POST":
        return MISSING
    return _post(c, v, view, what, key, more)


def _get(c, view, f, what, key):
    if not what:
        return dict(view.overview(f), choices=view.choices())
    if key and key.isdigit():
        n = int(key)
        make = {"clusters": view.one_cluster, "nodes": view.one_node, "guests": view.one_guest, "part": view.where, "impact": lambda k: {"impact": view.impact(view.part(k)), "name": view.part(k)["name"]}}.get(what)
        return make(n) if make else MISSING
    if key == "export" and what in ("guests", "protection"):
        if what == "guests":
            return c.handler.send_file("netmedic-guests.csv", "text/csv; charset=utf-8", virtview.guests_csv(virtview.order(view.guests(f, c.get("type") or None), c.get("sort") or "name", SORTS["guests"])).encode())
        return c.handler.send_file("netmedic-backup-protection.csv", "text/csv; charset=utf-8", virtview.protection_csv(view.protection(f)["rows"]).encode())
    if key:
        return MISSING
    if what == "clusters":
        return _list(c, view, what, [r for r in (view.cluster(p) for p in view.parts("cluster") if p["service"].startswith("pve-")) if virtview.fits(r, f)], SORTS[what])
    if what == "nodes":
        return _list(c, view, what, view.rows_of("node", f, view.node), SORTS[what])
    if what == "guests":
        kind = c.get("type")
        if kind not in ("", "qemu", "lxc"):
            raise UserError("bad request")
        return dict(_list(c, view, what, view.guests(f, kind or None), SORTS[what]), kinds=[(k, protect.STATUS[k][0]) for k in protect.ORDER] if view.guard() else [])
    if what == "ha":
        return dict(view.ha(f), choices=view.choices())
    if what == "storage":
        return _list(c, view, what, view.rows_of("storage", f, view.store), SORTS[what])
    if what == "ceph":
        return dict(view.ceph(f), choices=view.choices())
    if what == "backups":
        return view.backups()
    if what == "protection":
        d = view.protection(f)
        sort = c.get("sort")
        rows = virtview.order(d["rows"], sort, SORTS[what]) if sort else d["rows"]
        return dict(d, **virtview.page(rows, f["page"]), choices=view.choices())
    if what == "tasks":
        return dict(view.tasks(f), choices=view.choices())
    if what == "alerts":
        return dict(view.alerts(), limits=virtwatch.limits(settings.current()))
    if what == "history":
        if c.get("part"):
            return view.curve(c.number("part"), c.get("metric"), c.get("range") or "7d")
        return view.history()
    if what == "capacity":
        span = c.get("range") or "30d"
        if span not in virtplan.SPANS:
            raise UserError("bad request")
        return virtplan.look(view, span)
    if what == "review":
        return {"rows": virtview.review(view)}
    return MISSING


def _post(c, v, view, what, key, more):
    """What people decide here: policies, which backups and which device belong to a guest. It is only written down in NetMedic."""
    who, body = c.who["name"], c.body(1 << 18)
    if not isinstance(body, dict):
        raise UserError("bad request")
    if what == "protection" and key == "rules" and not more:
        c.need("connections")
        v.rules.save(body)
    elif what == "protection" and key == "pair" and not more:
        c.need("connections")
        if set(body) != {"guest", "group", "yes"} or not all(isinstance(body[k], int) and not isinstance(body[k], bool) for k in ("guest", "group")):
            raise UserError("bad request")
        protect.choose_pair(v.db, body["guest"], body["group"], body["yes"], who, c.now)
    elif what == "guests" and key and key.isdigit() and more == "policy":
        c.need("connections")
        if set(body) != {"policy"} or not (body["policy"] is None or isinstance(body["policy"], str)):
            raise UserError("bad request")
        protect.choose_policy(v.db, v.rules, int(key), body["policy"], who, c.now)
    elif what in ("guests", "nodes") and key and key.isdigit() and more == "device":
        c.need("devices")
        p = view.part(int(key), "guest", "node")
        if set(body) != {"device"} or not (body["device"] is None or isinstance(body["device"], int) and not isinstance(body["device"], bool)):
            raise UserError("bad request")
        unify.choose(c.app.links, p["service"], str(p["id"]), body["device"], c.now)
        v.watch.pairs = (0.0, {})
        c.app.depends.dirty()
    elif what == "review" and key == "import" and not more:
        c.need("devices")
        x = next((x for x in v.all("pve") if x.name == body.get("service")), None)
        if not x or set(body) - {"service", "rows", "location", "department"}:
            raise UserError("bad request")
        rows = unify.plan(c.app.links, x.name, virtwatch.things(v, x.name))["rows"]
        out = unify.bring(c.app.links, x.name, x.title, who, rows, body, c.now)
        v.watch.pairs = (0.0, {})
        c.app.depends.dirty()
        return out
    else:
        return MISSING
    return {"ok": True}


ROUTES = {"virtual": _virtual}
