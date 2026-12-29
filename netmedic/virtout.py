"""What an incident means for clusters and their guests: which stopped, which High Availability has started elsewhere, which are still down, and what it does to storage and backups."""
from . import protect, virtwatch
from .cephread import explain
from .virtview import View

BEFORE, AFTER, MOST = 600, 1800, 200                       # seconds around an incident in which something may belong to it
FATE = {"down": ("problem", "Still down"), "unknown": ("untested", "Not known, its node does not answer"), "recovered": ("healthy", "Started elsewhere by High Availability"), "moved": ("healthy", "Runs on another node now"), "back": ("healthy", "Runs again"), "untouched": ("healthy", "It went on running"),
        "off": ("untested", "Stopped on purpose")}
RANK = {k: n for n, k in enumerate(("down", "unknown", "recovered", "moved", "back", "off", "untouched"))}


def about(app, d, cause, affected, now):
    """d: the incident; cause: its place in the map, or None; affected: what the dependencies say, as [{"id", ...}]. None: it has nothing to do with a cluster."""
    v = app.links.virtual
    if not v.used() or not v.all():
        return None
    view, back = View(app, now), {device: part for part, device in virtwatch.devices(v).items()}
    parts = {p["id"]: p for kind in ("cluster", "node", "guest", "storage", "ceph", "ds") for p in view.parts(kind)}

    def part_of(place):
        head, _, rest = (place or "").partition(":")
        n = int(rest.split(":")[0]) if rest.split(":")[0].isdigit() else None
        return parts.get(n if head == "v" or head in virtwatch.VIRTUAL else back.get(n) if head == "device" else None)
    failed = [(p, part_of(p.get("key"))) for p in d["affected"] if p.get("key") and p["kind"] == "down"]
    root, end = part_of(cause), d["end"]
    core = {p["id"]: p for p in [root] + [p for _, p in failed] if p and p["kind"] != "guest"}
    ours = {p["id"]: p for p in [p for _, p in failed] + [part_of(a["id"]) for a in affected] if p and p["kind"] == "guest" and not p["data"].get("template")}
    if root and root["kind"] == "guest":
        ours[root["id"]] = root
    if not core and not ours:
        return None
    services, nodes = {p["service"] for p in list(core.values()) + list(ours.values())}, [p for p in core.values() if p["kind"] == "node"]
    events = view.events(1000, services=sorted(services), since=d["start"] - BEFORE)
    events = [e for e in events if e["time"] <= (end or now) + AFTER]
    for e in events:                                       # who left a failed node, also if the map shows the guest elsewhere by now
        p = parts.get(e["part"])
        if p and p["kind"] == "guest" and e["kind"] == "recovered" and nodes:
            ours[p["id"]] = p
    dead, rows = {(n["service"], n["name"]) for n in nodes if n["live"].get("status") != "online"}, []
    for g in ours.values():
        stop, moves = next((f for f, p in failed if p is g), None), [e for e in events if e["part"] == g["id"] and e["kind"] in ("recovered", "moved")]
        q, on = g["live"], g["data"].get("node")
        if q.get("status") == "running" or end:
            fate = moves[0]["kind"] if moves else "back" if stop or any(n["name"] == on and n["service"] == g["service"] for n in nodes) or g is root else "untouched"
        else:
            fate = "unknown" if q.get("status") == "unknown" and not stop and not (q.get("wanted") and (g["service"], on) in dead) else "down" if q.get("wanted") or stop else "off"
        rows.append({"id": g["id"], "name": g["name"], "type": g["data"]["type"], "vmid": g["data"]["vmid"], "cluster": view.names().get(g["service"], ""), "node": on, "before": g["data"].get("before_node") if moves else None, "ha": bool(g["data"].get("ha")), "fate": fate, "status": FATE[fate][0], "text": FATE[fate][1], "since": stop["start"] if stop else d["start"] if fate == "down" else None, "end": stop["end"] if stop else None})
    rows.sort(key=lambda r: (RANK[r["fate"]], r["name"].lower()))
    count = {k: sum(r["fate"] == k for r in rows) for k in RANK}
    return {"guests": rows[:MOST], "total": len(rows), "count": count, "vms": sum(r["type"] == "qemu" for r in rows), "lxcs": sum(r["type"] == "lxc" for r in rows), "nodes": [{"id": n["id"], "name": n["name"], "maintenance": bool(n["live"].get("maintenance"))} for n in nodes],
            "storage": stored(view, core, services, nodes, bool(end)), "backup": backed(view, ours, core, bool(end)), "events": [e for e in events if e["part"] in core or e["part"] in ours or e["severity"] in ("problem", "attention")][:30],
            "alerts": alerts(app, d["start"] - BEFORE, (end or now) + AFTER, set(core) | set(ours) | {p["id"] for kind in ("osd", "ha") for p in view.parts(kind) if p["service"] in services})}


def stored(view, core, services, nodes, over):
    """[{"status", "text"}] about storage and Ceph. What was the case during an incident that is over, only the course can say."""
    out = []
    if over:
        return out
    names = {(n["service"], n["name"]) for n in nodes}
    for p in core.values():
        if p["kind"] in ("storage", "ds"):
            status, words = virtwatch.health(p["kind"], p["live"])
            out.append({"status": status, "text": "%s %s: %s." % ("Datastore" if p["kind"] == "ds" else "Storage", p["name"], words)})
    for p in view.parts("ceph"):
        if p["service"] not in services:
            continue
        lost = [o for o in view.parts("osd") if o["service"] == p["service"] and o["live"].get("status") != "up"]
        here, q = [o for o in lost if (o["service"], o["data"].get("host")) in names], p["live"]
        if q.get("status") == "HEALTH_OK" and not lost:
            out.append({"status": "healthy", "text": "Ceph is healthy, all of its disks work."})
            continue
        if lost:
            out.append({"status": "attention", "text": "Ceph: %d disk%s not running%s." % (len(lost), " is" if len(lost) == 1 else "s are", ", all of them on the failed node" if len(here) == len(lost) > 1 else ", %d of them on the failed node" % len(here) if here else "")})
        if q.get("degraded"):
            out.append({"status": "attention", "text": "Ceph: %.1f%% of the data has fewer copies than it should. It is still there, but another failure would weigh more." % q["degraded"]})
        out += [{"status": "problem" if c.get("severity") == "HEALTH_ERR" else "attention", "text": "Ceph: %s." % explain(c["key"])["title"]} for c in q.get("checks", []) if not c.get("muted") and c["key"] != "OSD_DOWN"][:4]
    return out


def backed(view, ours, core, over):
    """[{"status", "text"}] about backups: what could be restored, and what cannot be backed up now."""
    guard, out = view.guarded(), []
    if not view.v.all("pbs"):
        return [{"status": "untested", "text": "No Proxmox Backup Server is connected, so NetMedic does not know whether these guests have a backup."}] if ours else []
    if any(p["kind"] in ("cluster", "ds") and p["service"].startswith("pbs-") for p in core.values()) and not over:
        out.append({"status": "problem", "text": "Backups to this server or datastore fail until it works again."})
    bad = [ours[k]["name"] for k in ours if k in guard and protect.STATUS[guard[k]["status"]][1] in ("problem", "attention")]
    good = [guard[k]["last"] for k in ours if k in guard and guard[k]["status"] == "protected" and guard[k]["last"]]
    if good:
        out.append({"status": "healthy", "text": "%d of the %d guests %s a backup that is recent enough." % (len(good), len(ours), "has" if len(good) == 1 else "have"), "oldest": min(good)})
    if bad:
        out.append({"status": "attention", "text": "%d without a good recent backup: %s%s." % (len(bad), ", ".join(sorted(bad, key=str.lower)[:8]), " and more" if len(bad) > 8 else "")})
    if not over and any(p["kind"] == "node" and p["live"].get("status") != "online" for p in core.values()):
        out.append({"status": "attention", "text": "Guests that are down are not backed up until they run again or their node is back."})
    return out


def alerts(app, start, end, about):
    """Early warnings that began at about the same time, about these parts. That a guest has no backup is said above."""
    store = app.monitor.store
    mine = lambda key: key.split(":")[1] != "guard" and any(x.isdigit() and int(x) in about for x in key.split(":")[2:])          # noqa: E731
    return [{"title": w["title"], "text": w["text"], "severity": w["severity"], "link": w["link"], "time": w["first"]} for w in store.all("SELECT * FROM warning WHERE key LIKE 'virt:%' AND first BETWEEN ? AND ? ORDER BY first LIMIT 500", start, end) if mine(w["key"])][:20]
