"""Widgets about clusters, nodes, guests, Ceph and backups. They read what the pages under "Virtualization" read, and ask no cluster themselves."""
from . import protect, virtplan
from .monitoring import PERIODS
from .reportvirt import size
from .virtview import View
from .widgets import RANK, off, widget, worst
from .widgetsnet import MINUTE_TEXT

SECTION, DETAILS = "Virtualization", "technical details"
ONE = {"key": "cluster", "label": "Only this cluster (its name; empty: all of them)", "kind": "text", "default": ""}
CHOICE = lambda key, label, *choices: {"key": key, "label": label, "kind": "choice", "choices": [list(c) for c in choices], "default": choices[0][0]}          # noqa: E731


def view(r, o, kind="pve"):
    """(what is known, the filter, None), or (None, None, what to show instead)."""
    v, link = r.links.virtual, "#/settings/connections" if r.may("connections") else None
    if "kinds" not in r.who and not r.may("devices"):
        return None, None, off("Your account does not show this.")
    if not v.all(kind) or not v.used():
        return None, None, off("No %s is connected." % ("Proxmox Backup Server" if kind == "pbs" else "Proxmox VE cluster"), link, "Set it up")
    d, name = r.once("virtual", lambda: View(r.app, r.now)), o.get("cluster", "").strip().lower()
    if not name:
        return d, {}, None
    service = next((k for k, n in d.names().items() if n.lower() == name and k.startswith("pve-")), None)
    return (d, {"cluster": service}, None) if service else (None, None, off("There is no cluster with the name %s." % o["cluster"].strip()[:60]))


def aged(d, f, kind="pve-"):
    """How old the values are: the age of the oldest answer, and which system does not answer."""
    names = [k for k in d.on if k.startswith(kind) and d.on[k].on and f.get("cluster") in (None, k)]
    lost = [d.on[k].title for k in names if d.state(k)["error"]]
    return {"asof": min((d.state(k)["worked"] or 0 for k in names), default=0) or None, "trouble": "%s cannot be read." % ", ".join(lost[:3]) if lost else ""}


def of(f, rows):
    return [x for x in rows if f.get("cluster") in (None, x["service"])]


@widget("virtual", "Clusters", SECTION, "Each Proxmox cluster with its nodes, guests and load.", need=DETAILS, size=(8, 4), options=[ONE], icon="server")
def clusters(r, f, o):
    d, only, no = view(r, o)
    if no:
        return no
    tiles = [{"name": c["name"], "status": c["status"], "words": c["state"], "text": c["place"], "link": "#/virtual/clusters/%d" % c["id"], "old": c["stale"], "asof": d.state(c["service"])["worked"],
              "facts": [["Nodes online", "%s of %s" % (c["online"], c["nodes"])], ["Guests running", "%s of %s" % (c["running"] or 0, (c["running"] or 0) + (c["stopped"] or 0))], ["Processor", {"v": c["cpu"], "unit": "%"}], ["Memory", {"v": c["memory"], "unit": "%"}], ["Storage", {"v": c["storage"], "unit": "%"}]]}
             for c in d.overview(only)["clusters"]]
    return dict({"shape": "tiles", "tiles": sorted(tiles, key=lambda t: (RANK.get(t["status"], 2), t["name"].lower())), "empty": "Nothing was read from a cluster yet.", "link": "#/virtual"}, **aged(d, only))


@widget("vnodes", "Load of the nodes", SECTION, "The Proxmox nodes with the highest load.", need=DETAILS, size=(4, 4), icon="chart",
        options=[CHOICE("what", "Show", ("cpu", "Processor"), ("memory", "Memory"), ("root", "System disk")), ONE])
def nodes(r, f, o):
    d, only, no = view(r, o)
    if no:
        return no
    limit, rows = {"cpu": r.s["virt_cpu"], "memory": r.s["virt_memory"], "root": r.s["virt_storage"]}[o["what"]], of(only, [d.node(p) for p in d.parts("node")])
    bars = [{"name": n["name"], "value": n[o["what"]] or 0, "status": "problem" if n["status"] == "problem" else "attention" if (n[o["what"]] or 0) >= limit else n["status"], "text": n["state"] if n["status"] != "healthy" else n["cluster"], "link": "#/virtual/nodes/%d" % n["id"]} for n in rows]
    down = sum(n["status"] == "problem" for n in rows)
    return dict({"shape": "bars", "unit": "%", "max": 100, "limit": limit, "figures": [{"label": "Online", "value": len(rows) - down, "status": "healthy"}] + [{"label": "Offline", "value": down, "status": "problem"}] * bool(down),
                 "rows": sorted(bars, key=lambda b: (b["status"] != "problem", -b["value"], b["name"]))[:24], "empty": "No node is known yet.", "link": "#/virtual/nodes"}, **aged(d, only))


@widget("vguests", "Virtual machines and containers", SECTION, "How many guests run, and which ones should run but do not.", need=DETAILS, size=(4, 4), options=[ONE], icon="app")
def guests(r, f, o):
    d, only, no = view(r, o)
    if no:
        return no
    rows = of(only, [g for g in d.parts("guest") if not g["data"].get("template")])
    up = lambda kind: [g for g in rows if g["data"]["type"] == kind and g["live"].get("status") == "running"]          # noqa: E731
    some = lambda kind: sum(g["data"]["type"] == kind for g in rows)          # noqa: E731
    bad = [g for g in map(d.guest, rows) if g["status"] in ("problem", "attention")]
    return dict({"shape": "list", "figures": [{"label": "Virtual machines", "value": "%d of %d" % (len(up("qemu")), some("qemu"))}, {"label": "Containers", "value": "%d of %d" % (len(up("lxc")), some("lxc"))}, {"label": "Down unexpectedly", "value": len(bad), "status": "problem" if bad else "healthy"}],
                 "rows": [{"status": g["status"], "title": g["name"], "text": g["state"], "note": g["cluster"], "link": "#/virtual/guests/%d" % g["id"]} for g in sorted(bad, key=lambda g: g["name"].lower())[:20]], "total": len(bad), "good": True, "empty": "Every guest that should run is running.", "link": "#/virtual/vms"}, **aged(d, only))


@widget("vload", "Load of the clusters", SECTION, "Processor or memory of each cluster over time.", need=DETAILS, size=(6, 4), filters=("range",), icon="chart",
        options=[CHOICE("what", "Show", ("cpu", "Processor"), ("memory", "Memory"), ("storage", "Storage")), ONE])
def load(r, f, o):
    d, only, no = view(r, o)
    if no:
        return no
    period = f.get("range", "24h")
    start, series = r.now - PERIODS[period][1], []
    for p in of(only, [p for p in d.parts("cluster") if p["service"].startswith("pve-")])[:4]:
        series.append({"name": p["name"], "points": [[t, round(v, 2)] for t, v, _ in d.db.curve(p["id"], o["what"], start, r.now + 1)]})
    if not any(s["points"] for s in series):
        return off("Nothing was measured in %s." % MINUTE_TEXT[period])
    times = sorted({t for s in series for t, _ in s["points"]})
    gap = max(3 * min((b - a for a, b in zip(times, times[1:])), default=3600), 900)
    return {"shape": "lines", "unit": "%", "label": "Load", "series": series, "start": start, "end": r.now, "gap": gap, "limit": {"cpu": r.s["virt_cpu"], "memory": r.s["virt_memory"], "storage": r.s["virt_storage"]}[o["what"]], "note": "In %s." % MINUTE_TEXT[period], "link": "#/virtual/history"}


@widget("vha", "High Availability", SECTION, "Whether High Availability works, what it cares for, and what it moved.", need=DETAILS, size=(4, 4), options=[ONE], icon="heart")
def ha(r, f, o):
    d, only, no = view(r, o)
    if no:
        return no
    h = d.ha(only)
    if not h["managers"] and not h["rows"]:
        return off("High Availability is not used.")
    rows = [{"status": m["status"], "title": m["cluster"], "text": m["text"], "note": "Manager on %s" % m["node"] if m["node"] else "", "link": "#/virtual/ha"} for m in h["managers"]]
    rows += [{"status": x["status"], "title": x["name"], "text": x["state"], "note": x["node"] or "", "link": "#/virtual/guests/%d" % x["guest"] if x["guest"] else "#/virtual/ha"} for x in h["rows"] if x["status"] in ("problem", "attention")]
    moved = h["sums"]["unplanned"]
    return dict({"shape": "list", "figures": [{"label": "In order", "value": "%d of %d" % (h["sums"]["good"], h["sums"]["all"])}, {"label": "Unplanned moves, 30 days", "value": moved, "status": "attention" if moved else "healthy"}], "rows": sorted(rows, key=lambda x: RANK.get(x["status"], 2))[:20], "total": len(rows), "empty": "", "link": "#/virtual/ha"}, **aged(d, only))


@widget("vceph", "Ceph", SECTION, "The health of Ceph, its disks, and how full it is.", need=DETAILS, size=(4, 4), options=[ONE], icon="storage")
def ceph(r, f, o):
    d, only, no = view(r, o)
    if no:
        return no
    rows = d.ceph(only)["rows"]
    if not rows:
        return off("No cluster uses Ceph.")
    out = []
    for c in rows:
        out.append({"status": c["status"], "title": c["cluster"], "text": c["state"], "note": "%s of %s used%s" % (size(c["disk"]), size(c["maxdisk"]), ", raw" if c["maxdisk"] else "") if c["disk"] is not None and c["maxdisk"] else "", "link": "#/virtual/ceph"})
        out += [{"status": "problem" if k.get("severity") == "HEALTH_ERR" else "attention", "title": k.get("title") or k["key"], "text": c["cluster"] if len(rows) > 1 else "", "link": "#/virtual/ceph"} for k in c["checks"]]
    disks = [x for c in rows for x in c["osds"]]
    up = sum(x["up"] for x in disks)
    return dict({"shape": "list", "status": worst([c["status"] for c in rows]), "figures": [{"label": "Disks up", "value": "%d of %d" % (up, len(disks)), "status": "problem" if up < len(disks) else "healthy"}] + ([{"label": "Used", "value": max(c["used"] for c in rows if c["used"] is not None), "unit": "%"}] if any(c["used"] is not None for c in rows) else []),
                 "rows": out[:20], "total": len(out), "empty": "", "link": "#/virtual/ceph"}, **aged(d, only))


@widget("vstorage", "Storage of clusters and backups", SECTION, "How full storages, Ceph pools and datastores are.", need=DETAILS, size=(4, 4), icon="storage")
def storage(r, f, o):
    kind = "pve" if r.links.virtual.all("pve") else "pbs"
    d, only, no = view(r, o, kind)
    if no:
        return no
    rows = [dict(d.store(p), link="#/virtual/storage") for p in d.parts("storage")] + [dict(d.ds(p), link="#/virtual/backups") for p in d.parts("ds")]
    bars = [{"name": x["name"], "value": x["used"], "status": "problem" if x["status"] == "problem" else "attention" if x["used"] >= r.s["virt_storage"] else "healthy", "text": " · ".join(t for t in (x["cluster"], "%s of %s" % (size(x["disk"]), size(x["maxdisk"])) if x["maxdisk"] else "") if t), "link": x["link"]} for x in rows if x["used"] is not None]
    return dict({"shape": "bars", "unit": "%", "max": 100, "limit": r.s["virt_storage"], "rows": sorted(bars, key=lambda b: (-b["value"], b["name"]))[:24], "empty": "No storage has told how full it is.", "link": "#/virtual/storage"}, **aged(d, only, "p"))


@widget("vbackups", "Backups of guests", SECTION, "Which guests are protected by a backup, and which are not.", need=DETAILS, size=(4, 4), options=[ONE], icon="history")
def backups(r, f, o):
    d, only, no = view(r, {}, "pbs")
    if not no:
        d, only, no = view(r, o)
    if no:
        return no
    rows = d.protection(only)["rows"]
    count = {k: sum(x["guard"] == k for x in rows) for k in protect.ORDER}
    bad = [x for x in rows if x["status"] in ("problem", "attention")]
    return dict({"shape": "list", "figures": [{"label": protect.STATUS[k][0], "value": count[k], "status": protect.STATUS[k][1]} for k in ("protected",) + tuple(k for k in protect.ORDER if k not in ("protected", "excluded") and count[k])][:5],
                 "rows": [{"status": x["status"], "title": x["name"], "text": x["label"], "note": x["cluster"], "time": x["last"], "link": "#/virtual/guests/%d" % x["id"]} for x in sorted(bad, key=lambda x: (protect.ORDER.index(x["guard"]), x["name"].lower()))[:20]], "total": len(bad), "good": True, "empty": "Every guest has the backups that its policy asks for.", "link": "#/virtual/protection"}, **aged(d, {}, "pbs-"))


@widget("vevents", "Changes in the clusters", SECTION, "What happened lately: moved guests, failed nodes, failed tasks, warnings.", need=DETAILS, size=(6, 4), options=[ONE], icon="clock")
def events(r, f, o):
    d, only, no = view(r, o)
    if no:
        return no
    rows = d.events(20, services=[only["cluster"]] if only else None)
    return dict({"shape": "list", "rows": [{"status": e["severity"] if e["severity"] in RANK else "untested", "title": e["name"], "text": e["text"] or e["what"], "note": e["cluster"], "time": e["time"], "link": "#/virtual/part/%d" % e["part"] if e["part"] else "#/virtual/alerts"} for e in rows], "empty": "Nothing has happened yet.", "link": "#/virtual/alerts"}, **aged(d, only))


@widget("vcapacity", "Capacity forecast", SECTION, "What will be full first, as an estimate.", need=DETAILS, size=(6, 4), icon="chart",
        options=[CHOICE("span", "Estimated from", *((k, "The last %s" % t) for k, t in (("30d", "30 days"), ("7d", "7 days"), ("90d", "90 days"), ("1y", "year")) if k in virtplan.SPANS))])
def capacity(r, f, o):
    d, only, no = view(r, o, "pve" if r.links.virtual.all("pve") else "pbs")
    if no:
        return no
    rows = d.once(("plan", o["span"]), lambda: virtplan.look(d, o["span"]))["rows"]
    soon = [x for x in rows if x["state"] in ("reached", "enough")]
    say = lambda x: "The limit of %g%% is reached" % x["limit"] if x["state"] == "reached" else "%g%% in about %d days" % (x["limit"], x["days"])          # noqa: E731
    return {"shape": "list", "rows": [{"status": "problem" if x["state"] == "reached" else "attention" if x["days"] < 90 else "healthy", "title": "%s: %s" % (x["kind"], x["name"]), "text": say(x), "note": x["cluster"] if x["cluster"] != x["name"] else "", "link": "#/virtual/capacity"} for x in soon[:20]], "total": len(soon),
            "good": not any(x["state"] == "few" for x in rows), "empty": "There is not enough history for an estimate yet." if rows and all(x["state"] == "few" for x in rows) else "Nothing is expected to become full.", "note": "An estimate from the growth so far.", "link": "#/virtual/capacity"}
