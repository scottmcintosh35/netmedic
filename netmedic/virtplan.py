"""Capacity planning: how the use has developed, when a limit would be reached if it goes on like that, and what fits when a node fails.

All of this is an estimate, and it says so: a straight line through the values of each day. Too few or too scattered values
give no forecast at all instead of a wrong one.
"""
from . import settings
from .cephread import NEAR
from .virtstore import DAY

SPANS = {"7d": 7, "30d": 30, "90d": 90, "1y": 365}
LEAST = {"7d": 5, "30d": 10, "90d": 21, "1y": 60}          # days with values that a forecast needs
FAR = 3 * 365                                              # beyond that, nobody can say anything
IDLE_CPU, IDLE_MEMORY, LEAST_DAYS = 5.0, 30.0, 7
ASSUMPTIONS = ["Every forecast is a straight line through the mean values of each day. It supposes that the use goes on growing as it did in the chosen time.",
               "One-time events, such as a large new guest or a big cleanup, shift the line until they are older than the chosen time.",
               "What happens after the failure of a node counts the memory that is used now, not the memory that is assigned. Overhead of Proxmox and rules of High Availability are not included.",
               "Suggestions for smaller guests only look at the processor and the memory. Some guests need a reserve for rare peaks. Decide that yourself."]


def line(points):
    """A straight line through [(time, mean, highest)]: {"day": growth for each day, "now": where the line is at the last point, "fit": 0 to 1, "days"}."""
    byday = {}
    for t, v, _ in points:
        byday.setdefault(int(t // DAY), []).append(v)
    rows = [(d, sum(v) / len(v)) for d, v in sorted(byday.items())]
    n = len(rows)
    if n < 3:
        return None
    mx, my = sum(r[0] for r in rows) / n, sum(r[1] for r in rows) / n
    sxx = sum((x - mx) ** 2 for x, _ in rows)
    slope = sum((x - mx) * (y - my) for x, y in rows) / sxx
    left, whole = sum((y - my - slope * (x - mx)) ** 2 for x, y in rows), sum((y - my) ** 2 for _, y in rows)
    return {"day": slope, "now": my + slope * (rows[-1][0] - mx), "fit": 1 - left / whole if whole > 1e-12 else 1.0, "days": n}


def forecast(points, limit, least):
    """{"state": "enough" or why there is no forecast, "days": until the limit, "day": growth, "count"}"""
    r = line(points)
    n = len({int(p[0] // DAY) for p in points})
    out = {"count": n, "need": least, "day": r and r["day"], "days": None, "fit": r and round(r["fit"], 2)}
    if n < least or not r:
        return dict(out, state="few")
    if r["now"] >= limit:
        return dict(out, state="reached", days=0)
    if r["day"] <= 0 or (limit - r["now"]) / r["day"] > FAR:
        return dict(out, state="calm")
    if r["fit"] < 0.3:
        return dict(out, state="scattered")
    return dict(out, state="enough", days=round((limit - r["now"]) / r["day"]))


def look(view, span):
    s, db, now = settings.current(), view.db, view.now
    days, least = SPANS[span], LEAST[span]
    start, rows = now - days * DAY, []

    def add(p, kind, name, metric, limit, page, cluster, size=None, now_=None):
        points = db.curve(p["id"], metric, start, now + 1)
        rows.append(dict(forecast(points, limit, least), id=p["id"], service=p["service"], name=name, kind=kind, metric=metric, limit=limit, now=now_, size=size, cluster=cluster, link=page, trend=[[t, round(v, 2)] for t, v, _ in points][-120:]))
    names = view.names()
    for p in view.parts("cluster"):
        if p["service"].startswith("pve-"):
            link = "#/virtual/clusters/%d" % p["id"]
            add(p, "Processor", p["name"], "cpu", s["virt_cpu"], link, p["name"], now_=p["live"].get("cpu"))
            add(p, "Memory", p["name"], "memory", s["virt_memory"], link, p["name"], p["live"].get("maxmem"), p["live"].get("memory"))
    for kind, label, page, limit in (("storage", "Storage", "storage", s["virt_storage"]), ("ceph", "Ceph (raw)", "ceph", min(NEAR, s["virt_storage"])), ("pool", "Ceph pool", "ceph", s["virt_storage"]), ("ds", "Datastore", "backups", s["virt_storage"])):
        for p in view.parts(kind):
            add(p, label, p["name"], "used", limit, "#/virtual/" + page, names.get(p["service"], ""), p["live"].get("maxdisk") or p["live"].get("raw"), p["live"].get("used"))
    urgent = {"reached": 0, "enough": 1, "scattered": 2, "calm": 3, "few": 4}
    rows.sort(key=lambda r: (urgent[r["state"]], r["days"] if r["days"] is not None else 9e9, -(r["now"] or 0)))
    return {"range": span, "rows": rows, "failure": failures(view), "guests": sizes(view, start, days), "assumptions": ASSUMPTIONS, "least": least}


def failures(view):
    """For each cluster: do its guests still fit when its largest node fails?"""
    out = []
    for c in view.parts("cluster"):
        if not c["service"].startswith("pve-") or c["data"].get("standalone"):
            continue
        nodes = [n for n in view.parts("node") if n["service"] == c["service"] and n["live"].get("status") == "online" and n["live"].get("maxmem")]
        if len(nodes) < 2:
            continue
        used, whole = sum(n["live"].get("mem") or 0 for n in nodes), sum(n["live"]["maxmem"] for n in nodes)
        cores = sum(n["live"].get("maxcpu") or 0 for n in nodes)
        busy = sum((n["live"].get("cpu") or 0) / 100.0 * (n["live"].get("maxcpu") or 0) for n in nodes)
        worst = max(nodes, key=lambda n: n["live"]["maxmem"])
        rest, left = whole - worst["live"]["maxmem"], cores - (worst["live"].get("maxcpu") or 0)
        given = sum(g["data"].get("maxmem") or 0 for g in view.parts("guest") if g["service"] == c["service"] and g["live"].get("status") == "running")
        vcpus = sum(g["data"].get("maxcpu") or 0 for g in view.parts("guest") if g["service"] == c["service"] and g["live"].get("status") == "running")
        after, cpu = 100.0 * used / rest, 100.0 * busy / left if left else None
        votes = c["live"].get("total") or len(nodes)
        fits = after <= 90
        out.append({"id": c["id"], "service": c["service"], "cluster": c["name"], "node": worst["name"], "memory": round(100.0 * used / whole, 1), "after": round(after, 1), "cpu_after": cpu and round(cpu, 1), "fits": fits, "status": "healthy" if after <= 80 else "attention" if fits else "problem", "reserve": round(worst["live"]["maxmem"]), "free": round(whole - used), "missing": max(0, round(used - 0.9 * rest)),
                    "assigned": round(100.0 * given / whole, 1), "cpus": round(vcpus / cores, 2) if cores else None, "quorum": len(nodes) - 1 > votes / 2.0, "nodes": len(nodes)})
    return out


def sizes(view, start, days):
    """Guests that got much more than they use, and guests that use all that they have."""
    db, now = view.db, view.now
    if not db:
        return {"large": [], "small": [], "least": LEAST_DAYS}
    cpu, memory, large, small = db.means("cpu", start, now + 1), db.means("memory", start, now + 1), [], []
    for g in view.parts("guest"):
        d = g["data"]
        if d.get("template") or g["live"].get("status") != "running" or g["id"] not in cpu or g["id"] not in memory or min(cpu[g["id"]][2], memory[g["id"]][2]) < min(LEAST_DAYS, days):
            continue
        (c, ctop, n), (m, mtop, _) = cpu[g["id"]], memory[g["id"]]
        row = {"id": g["id"], "service": g["service"], "name": g["name"], "vmid": d["vmid"], "cluster": view.names().get(g["service"], ""), "node": d.get("node"), "cores": d.get("maxcpu"), "maxmem": d.get("maxmem"), "cpu": round(c, 1), "cpu_top": round(ctop, 1), "memory": round(m, 1), "memory_top": round(mtop, 1), "days": n}
        if c >= 80 or m >= 92:
            small.append(dict(row, text="%s nearly all the time." % ("Its processors are busy" if c >= 80 else "Its memory is full")))
        elif (d.get("maxcpu") or 0) >= 4 and c <= IDLE_CPU and ctop <= 30 or (d.get("maxmem") or 0) >= 4 << 30 and mtop <= IDLE_MEMORY:
            words = (["processors"] if (d.get("maxcpu") or 0) >= 4 and c <= IDLE_CPU and ctop <= 30 else []) + (["memory"] if (d.get("maxmem") or 0) >= 4 << 30 and mtop <= IDLE_MEMORY else [])
            large.append(dict(row, text="It hardly uses its %s." % " and ".join(words)))
    large.sort(key=lambda r: -(r["maxmem"] or 0))
    small.sort(key=lambda r: -max(r["cpu"], r["memory"]))
    return {"large": large[:100], "small": small[:100], "least": min(LEAST_DAYS, days)}
