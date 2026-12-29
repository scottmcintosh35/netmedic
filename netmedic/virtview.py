"""The pages about the virtualization: what was read from the clusters and the backup servers, in the form that the browser shows.

Nothing here asks a cluster. The pages also work while one does not answer, and then they say how old the values are.
"""
import csv
import io
import re

from . import cephread, protect, unify, virtevents, virtwatch
from .core import UserError
from .localtime import lasting, parts
from .proxmox import bad_task
from .virtstore import DAY, HOUR

PAGE = 50
RANGES = {"24h": DAY, "7d": 7 * DAY, "30d": 30 * DAY, "90d": 90 * DAY, "1y": 365 * DAY}
HEALTH = [("problem", "Problem"), ("attention", "Warning"), ("healthy", "Works"), ("maintenance", "Maintenance"), ("untested", "Off or not known")]
RANK = {k: n for n, (k, _) in enumerate(HEALTH)}
# What can be shown over time: kind: [(metric, name, unit)]
METRICS = {"cluster": [("cpu", "Processor", "%"), ("memory", "Memory", "%"), ("storage", "Storage", "%"), ("running", "Running guests", ""), ("wait", "Waiting for disks", "%"), ("root", "System disk", "%")],
           "node": [("cpu", "Processor", "%"), ("memory", "Memory", "%"), ("wait", "Waiting for disks (I/O delay)", "%"), ("load", "Load", ""), ("root", "System disk", "%"), ("up", "Online", "%")],
           "guest": [("cpu", "Processor", "%"), ("memory", "Memory", "%"), ("netin", "Network in", "B/s"), ("netout", "Network out", "B/s"), ("read", "Disk read", "B/s"), ("write", "Disk written", "B/s"), ("up", "Running", "%")],
           "storage": [("used", "Used", "%"), ("disk", "Used", "B")], "ds": [("used", "Used", "%"), ("disk", "Used", "B"), ("dedup", "Deduplication", "x")],
           "ceph": [("used", "Used", "%"), ("read", "Read", "B/s"), ("write", "Written", "B/s"), ("rops", "Read operations", "/s"), ("wops", "Write operations", "/s"), ("latency", "Delay of the disks", "ms"), ("degraded", "Objects with too few copies", "%"), ("misplaced", "Objects in the wrong place", "%"), ("health", "Health (0 good, 1 warning, 2 error)", "")],
           "osd": [("used", "Used", "%"), ("latency", "Delay", "ms"), ("up", "Up", "%")], "pool": [("used", "Used", "%"), ("disk", "Used", "B")], "bgroup": [("size", "Size of the last backup", "B")]}


class View:
    """One request. What several parts of a page need is read once."""

    def __init__(self, app, now):
        self.app, self.links, self.v, self.now, self.kept = app, app.links, app.links.virtual, now, {}
        self.db = self.v.db if self.v.used() else None
        self.on = {x.name: x for x in self.v.all()}

    def once(self, key, make):
        if key not in self.kept:
            self.kept[key] = make()
        return self.kept[key]

    def parts(self, kind):
        return self.once(("parts", kind), lambda: [p for p in self.db.parts(kind) if p["service"] in self.on] if self.db else [])

    def part(self, key, *kinds):
        p = self.db.part(key) if self.db and key else None
        if not p or p["service"] not in self.on or kinds and p["kind"] not in kinds:
            raise UserError("that does not exist any more")
        return p

    def state(self, service):
        return self.once(("state", service), lambda: self.on[service].state())

    def stale(self, service):
        x, s = self.on[service], self.state(service)
        return not s["worked"] or self.now - s["worked"] > 3 * x.every() + 120

    def names(self):
        return self.once("names", lambda: {p["service"]: p["name"] for p in self.parts("cluster")})

    def devices(self):
        return self.once("devices", lambda: virtwatch.devices(self.v))

    def guard(self):
        """The backups of all guests, or None without a backup server."""
        return self.once("guard", lambda: protect.look(self.v, self.now) if self.v.all("pbs") and self.db else None)

    def guarded(self):
        return self.once("guarded", lambda: {r["id"]: r for r in (self.guard() or {"rows": []})["rows"]})

    def base(self, p):
        """What every row has."""
        status, words = virtwatch.health(p["kind"], p["live"])
        stale = self.stale(p["service"])
        return {"id": p["id"], "name": p["name"], "service": p["service"], "cluster": self.names().get(p["service"], ""), "place": self.on[p["service"]].set["place"], "status": "untested" if stale and status == "healthy" else status, "state": words, "stale": stale, "device": self.devices().get(p["id"])}

    def link(self, service, path="", node=""):
        """The page of Proxmox itself."""
        base = self.on[service].address_now()
        return "%s/#v1:0:=%s" % (base, path.replace("/", "%2F")) if base and path else base

    # --- rows

    def cluster(self, p):
        d, q, x = p["data"], p["live"], self.on[p["service"]]
        s = self.state(p["service"])
        ceph = next((c for c in self.parts("ceph") if c["service"] == p["service"]), None)
        failed = self.failed().get(p["service"], 0)
        out = dict(self.base(p), label=x.set["label"], alone=bool(d.get("standalone")), quorate=q.get("quorate"), nodes=q.get("total"), online=q.get("online"), cpu=q.get("cpu"), cores=q.get("maxcpu"), memory=q.get("memory"), mem=q.get("mem"), maxmem=q.get("maxmem"), storage=pct(q.get("disk"), q.get("maxdisk")), disk=q.get("disk"), maxdisk=q.get("maxdisk"),
                   running=q.get("running"), stopped=q.get("stopped"), vms=q.get("vms"), lxcs=q.get("lxcs"), ha=q.get("ha"), versions=d.get("versions", []), kernels=d.get("kernels", []), ceph=ceph and dict(zip(("status", "state"), virtwatch.health("ceph", ceph["live"]))), failed=failed, worked=s["worked"], error=s["error"], url=self.link(p["service"]), on=x.on)
        if s["error"] and out["stale"]:
            out.update(status="problem", state="It cannot be read")
        elif out["status"] == "healthy" and (ceph and ceph["live"].get("status") != "HEALTH_OK" or len(d.get("versions", [])) > 1):
            out.update(status="attention", state="Ceph reports a warning" if ceph and ceph["live"].get("status") != "HEALTH_OK" else "The nodes have different versions")
        return out

    def failed(self):
        return self.once("failed", lambda: self.count_failed(self.now - DAY))

    def count_failed(self, since):
        out = {}
        for t in self.db.all("SELECT service, status FROM task WHERE start > ? AND status IS NOT NULL AND status != 'OK'", since) if self.db else ():
            out[t["service"]] = out.get(t["service"], 0) + bad_task(t["status"])
        return out

    def node(self, p):
        d, q = p["data"], p["live"]
        running = sum(g["live"].get("status") == "running" for g in self.on_node(p))
        return dict(self.base(p), ip=d.get("ip", ""), cpu=q.get("cpu"), cores=q.get("maxcpu"), model=d.get("model", ""), memory=q.get("memory"), mem=q.get("mem"), maxmem=q.get("maxmem"), wait=q.get("wait"), load=q.get("load"), root=q.get("root"), uptime=q.get("uptime"), version=d.get("version", ""), kernel=d.get("kernel", ""), newer=d.get("newer", ""), running=running, guests=len(self.on_node(p)), maintenance=bool(q.get("maintenance")))

    def on_node(self, p):
        by = self.once("by node", self.by_node)
        return by.get((p["service"], p["name"]), [])

    def by_node(self):
        out = {}
        for g in self.parts("guest"):
            if not g["data"].get("template"):
                out.setdefault((g["service"], g["data"].get("node")), []).append(g)
        return out

    def guest(self, p):
        d, q, r = p["data"], p["live"], self.guarded().get(p["id"])
        return dict(self.base(p), vmid=d["vmid"], type=d["type"], node=d.get("node"), power=q.get("status"), ips=d.get("ips", []), macs=[n["mac"] for n in d.get("nics", []) if n["mac"]], os=d.get("osname") or d.get("os", ""), cores=d.get("maxcpu"), cpu=q.get("cpu"), maxmem=d.get("maxmem"), memory=q.get("memory"), maxdisk=d.get("maxdisk"), stores=sorted({v["storage"] for v in d.get("disks", []) if v.get("storage")}),
                    vlans=sorted({n["vlan"] for n in d.get("nics", []) if n.get("vlan")}), uptime=q.get("uptime"), tags=d.get("tags", []), pool=d.get("pool", ""), snapshots=None if d.get("snapshots") is None else len(d["snapshots"]), ha=q.get("hastate") or ("on" if d.get("ha") else ""), agent=None if d["type"] == "lxc" else False if not d.get("agent") else q.get("agent"), onboot=d.get("onboot"), moved=d.get("moved"), template=bool(d.get("template")),
                    backup=r and {"status": r["status"], "last": r["last"]})

    def store(self, p):
        d, q = p["data"], p["live"]
        return dict(self.base(p), type=d.get("type", ""), shared=bool(d.get("shared")), nodes=d.get("nodes", []), content=d.get("content", []), disk=q.get("disk"), maxdisk=q.get("maxdisk"), used=q.get("used"))

    def ds(self, p):
        q = p["live"]
        return dict(self.base(p), disk=q.get("disk"), maxdisk=q.get("maxdisk"), avail=q.get("avail"), used=q.get("used"), dedup=q.get("dedup"), backups=q.get("backups"), groups=q.get("groups"), full=q.get("full"), error=q.get("error", ""), bad=q.get("bad"), text=p["data"].get("text", ""), maintenance=p["data"].get("maintenance", ""))

    # --- pages

    def choices(self):
        """What can be chosen above the lists."""
        nodes = sorted({(p["name"], p["name"]) for p in self.parts("node")})
        return {"clusters": sorted(((p["service"], p["name"]) for p in self.parts("cluster") if p["service"].startswith("pve-")), key=lambda c: c[1].lower()), "servers": sorted(((p["service"], p["name"]) for p in self.parts("cluster") if p["service"].startswith("pbs-")), key=lambda c: c[1].lower()),
                "nodes": nodes, "places": sorted({x.set["place"] for x in self.on.values()} - {""}), "health": HEALTH, "tags": sorted({t for g in self.parts("guest") for t in g["data"].get("tags", [])})[:200]}

    def overview(self, f):
        rows = [self.cluster(p) for p in self.parts("cluster") if p["service"].startswith("pve-")]
        rows = [r for r in rows if fits(r, f)]
        mine = {r["service"] for r in rows}
        nodes = [n for n in (self.node(p) for p in self.parts("node")) if n["service"] in mine]
        guests = [g for g in self.parts("guest") if g["service"] in mine and not g["data"].get("template")]
        kinds = {k: [g for g in guests if g["data"]["type"] == k] for k in ("qemu", "lxc")}
        up = lambda l: sum(g["live"].get("status") == "running" for g in l)          # noqa: E731, E741
        add = lambda k: sum(r[k] or 0 for r in rows)          # noqa: E731
        busy = sum((r["cpu"] or 0) * (r["cores"] or 0) for r in rows)
        d, osds = self.guard(), [o for o in self.parts("osd") if o["service"] in mine]
        counts = {}
        for r in (d or {"rows": []})["rows"]:
            if r["cluster"] in mine:
                counts[r["status"]] = counts.get(r["status"], 0) + 1
        return {"clusters": rows, "sums": {"nodes": len(nodes), "online": sum(n["status"] != "problem" for n in nodes), "cpu": round(busy / add("cores"), 1) if add("cores") else None, "cores": add("cores"), "mem": add("mem"), "maxmem": add("maxmem"), "memory": pct(add("mem"), add("maxmem")), "disk": add("disk"), "maxdisk": add("maxdisk"), "storage": pct(add("disk"), add("maxdisk")),
                                           "vms": len(kinds["qemu"]), "vms_up": up(kinds["qemu"]), "lxcs": len(kinds["lxc"]), "lxcs_up": up(kinds["lxc"]), "osds": len(osds), "osds_up": sum(o["live"].get("status") == "up" for o in osds), "failed": add("failed")},
                "guard": counts if d else None, "busy": sorted((n for n in nodes if n["cpu"] is not None), key=lambda n: -max(n["cpu"], n["memory"] or 0))[:5], "events": self.events(8, services=mine), "warnings": [w for w in self.warnings()][:8], "servers": [self.server(p) for p in self.parts("cluster") if p["service"].startswith("pbs-")]}

    def server(self, p):
        q, s = p["live"], self.state(p["service"])
        away = bool(s["error"]) and self.stale(p["service"])
        return dict(self.base(p), status="problem" if away else "untested" if self.stale(p["service"]) else "healthy", state="It cannot be read" if away else "It answers", cpu=q.get("cpu"), memory=q.get("memory"), mem=q.get("mem"), maxmem=q.get("maxmem"), root=q.get("root"), uptime=q.get("uptime"), version=p["data"].get("version", ""), kernel=p["data"].get("kernel", ""), worked=s["worked"], error=s["error"], listed=q.get("listed"), url=self.link(p["service"]))

    def events(self, n=30, part=None, services=None, kinds=None, since=0):
        if not self.db:
            return []
        cond, values = ["time > ?"], [since]
        for k, v in (("part", [part] if part else None), ("service", services), ("kind", kinds)):
            if v is not None:
                cond.append("%s IN (%s)" % (k, ",".join("?" * len(v))))
                values += list(v)
        return [{"id": e["id"], "time": e["time"], "kind": e["kind"], "what": virtevents.WORDS.get(e["kind"], e["kind"]), "name": e["name"], "text": e["text"], "severity": e["severity"], "expected": e["expected"], "cluster": self.names().get(e["service"], ""), "part": e["part"]} for e in self.db.all("SELECT * FROM event WHERE %s ORDER BY time DESC, id DESC LIMIT ?" % " AND ".join(cond), *values, n)]

    def warnings(self):
        store = self.app.monitor.store
        rows = store.all("SELECT * FROM warning WHERE ended IS NULL AND key LIKE 'virt:%' ORDER BY first DESC") if store else []
        return sorted(({"title": r["title"], "text": r["text"], "severity": r["severity"], "link": r["link"], "time": r["first"]} for r in rows), key=lambda w: (RANK.get(w["severity"], 9), -w["time"]))

    def alerts(self):
        """What is wrong now: incidents of the monitoring, early warnings, and what happened without an order."""
        store, cases = self.app.monitor.store, []
        if store:
            for c in store.all("SELECT * FROM cases WHERE end IS NULL AND (root LIKE 'v%:%') ORDER BY start DESC LIMIT 200"):
                from .outages import titles
                title, text = titles(c, store.one("SELECT * FROM outage WHERE cid = ?", c["id"]))
                cases.append({"id": c["id"], "title": title, "text": text, "time": c["start"], "planned": bool(c["planned"])})
        return {"cases": cases, "warnings": self.warnings(), "events": [e for e in self.events(100, since=self.now - 7 * DAY) if e["expected"] == 0 or e["severity"] in ("problem", "attention")], "watching": self.app.monitor.store is not None and _watching()}

    def rows_of(self, kind, f, make):
        return [r for r in (make(p) for p in self.parts(kind)) if fits(r, f)]

    def guests(self, f, kind=None):
        rows = [r for r in self.rows_of("guest", f, self.guest) if (kind is None or r["type"] == kind) and (f.get("template") or not r["template"])]
        if f.get("tag"):
            rows = [r for r in rows if f["tag"] in r["tags"]]
        if f.get("power"):
            rows = [r for r in rows if r["power"] == f["power"]]
        if f.get("backup"):
            rows = [r for r in rows if r["backup"] and r["backup"]["status"] == f["backup"]]
        return rows

    # --- details

    def one_cluster(self, key):
        p = self.part(key, "cluster")
        d, s = p["data"], p["service"]
        out = dict(self.cluster(p), manager=p["live"].get("manager") or {}, rules=d.get("rules", []), jobs=d.get("jobs") or [], targets=d.get("targets") or [], hidden=self.on[s].hidden[:20], ends=self.on[s].view()["ends"],
                   members=[self.node(n) for n in self.parts("node") if n["service"] == s], stores=[self.store(x) for x in self.parts("storage") if x["service"] == s], events=self.events(20, services=[s]), tasks=self.tasks({"cluster": s, "failed": "1"}, 10)["rows"], metrics=METRICS["cluster"][:4])
        out["differ"] = {k: {v: sorted(n["name"] for n in out["members"] if n[k] == v) for v in {n[k] for n in out["members"]} - {""}} for k in ("version", "kernel")}
        out["pending"] = [n["name"] for n in out["members"] if n["newer"]]
        return out

    def one_node(self, key):
        p = self.part(key, "node")
        d, q = p["data"], p["live"]
        where = "WHERE service = ? AND node = ? AND start > ? AND status IS NOT NULL AND status != 'OK' ORDER BY start DESC LIMIT 60"
        temps = self.facts(self.devices().get(p["id"]))
        return dict(self.node(p), swap=q.get("swap"), maxswap=q.get("maxswap"), disk=q.get("disk"), maxdisk=q.get("maxdisk"), sockets=d.get("sockets"), real=d.get("cores"), threads=d.get("threads"), networks=d.get("networks"), disks=d.get("disks"), ha=q.get("ha") or {}, url=self.link(p["service"], "node/" + p["name"]), members=[self.guest(g) for g in sorted(self.on_node(p), key=lambda g: g["name"].lower())],
                    stores=[s for s in (self.store(x) for x in self.parts("storage") if x["service"] == p["service"]) if p["name"] in s["nodes"]], osds=[self.osd(o) for o in self.parts("osd") if o["service"] == p["service"] and o["data"].get("host") == p["name"]], failures=[self.task(t) for t in self.db.all("SELECT * FROM task " + where, p["service"], p["name"], self.now - 30 * DAY) if bad_task(t["status"])][:15],
                    events=self.events(20, part=p["id"]), metrics=METRICS["node"], linked=temps, impact=self.impact(p))

    def where(self, key):
        """The page of a part, for a link from an event."""
        p = self.db.part(key) if self.db else None
        if not p:
            raise UserError("that does not exist any more")
        own = {"cluster": "clusters", "node": "nodes", "guest": "guests"}.get(p["kind"])
        return {"link": "#/virtual/%s/%d" % (own, key) if own and not (p["kind"] == "cluster" and p["service"].startswith("pbs-")) else "#/virtual/" + {"storage": "storage", "ha": "ha", "ceph": "ceph", "osd": "ceph", "pool": "ceph"}.get(p["kind"], "backups")}

    def facts(self, device):
        """What NetMedic knows about the joined device: who made it, its health, and where else it is recorded."""
        store = self.app.monitor.store
        d = store.one("SELECT * FROM device WHERE id = ? AND state = 'known'", device) if device and store else None
        if not d:
            return None
        out, links = {"id": d["id"], "name": d["name"], "address": d["address"] or d["ip"] or "", "location": d["location"], "department": d["department"], "elsewhere": []}, self.links
        born = links.born()
        for name in ("glpi", "netbox", "zabbix"):
            x = links.services.get(name)
            ref = next((r for r, k in links.db.device_links(name, born).items() if k == d["id"]), None) if x and links.used() else None
            if ref:
                try:
                    url = x.link(ref)
                except Exception:                          # a link is only convenient
                    url = ""
                out["elsewhere"].append({"name": {"glpi": "GLPI", "netbox": "NetBox", "zabbix": "Zabbix"}[name], "url": url or ""})
        return out

    def one_guest(self, key):
        p = self.part(key, "guest")
        d, q, r = p["data"], p["live"], self.guarded().get(p["id"])
        groups = {b["id"]: b for b in self.parts("bgroup")}
        mine = [g for i, g in groups.items() if r and i in (r.get("sizes") or [])]
        rules = [x for x in next((c["data"].get("rules", []) for c in self.parts("cluster") if c["service"] == p["service"]), []) if d.get("ha") and (d["ha"] in (x.get("for") or "") or x["kind"] == "group" and x["name"] == next((h["data"].get("group") for h in self.parts("ha") if h["service"] == p["service"] and h["name"] == d["ha"]), None))]
        refs = [str(d["vmid"]), "vm:%d" % d["vmid"], "ct:%d" % d["vmid"]]
        last = self.db.all("SELECT * FROM task WHERE service = ? AND ref IN (?, ?, ?) AND start >= ? ORDER BY start DESC LIMIT 20", p["service"], *refs, p["first"] - DAY)
        return dict(self.guest(p), gone=p["gone"], first=p["first"], nics=d.get("nics"), disks=d.get("disks"), snaps=d.get("snapshots"), order=d.get("order"), uuid=d.get("uuid", ""), made=d.get("made"), lock=q.get("lock", ""), wanted=q.get("wanted"), since=q.get("since"), before_node=d.get("before_node"), why=d.get("why", ""), read=d.get("read"), guard=r, rules=rules,
                    groups=[dict(group(b), server=self.names().get(b["service"], "")) for b in mine], ha_part=next(({"wanted": h["data"].get("wanted"), "state": h["live"].get("state"), "group": h["data"].get("group"), "restart": h["data"].get("restart"), "relocate": h["data"].get("relocate")} for h in self.parts("ha") if h["service"] == p["service"] and h["name"] == d.get("ha")), None),
                    host=next((n["id"] for n in self.parts("node") if n["service"] == p["service"] and n["name"] == d.get("node")), None), url=self.link(p["service"], "%s/%d" % (d["type"], d["vmid"])), tasks=[self.task(t) for t in last], events=self.events(30, part=p["id"]), metrics=METRICS["guest"], linked=self.facts(self.devices().get(p["id"])), policies=self.v.rules.policies())

    def impact(self, p):
        """What would be affected if this part failed now. It is worked out from the dependencies, and nothing is tried."""
        g, node = self.app.depends.graph, virtwatch.node_of(self.v, "v:%d" % p["id"])
        if not g or node not in g.nodes:
            return None
        lost = g.lost((node,))
        names, extra = {p_["id"]: p_ for p_ in self.parts("guest")}, {}
        for n in lost:
            extra[g.nodes[n]["kind"]] = extra.get(g.nodes[n]["kind"], 0) + 1
        back = {k: d for d, k in self.devices().items()}
        guests = [names[i] for i in (int(n[2:]) if n.startswith("v:") else back.get(int(n.split(":")[1])) if n.startswith("device:") else None for n in lost) if i in names]
        moved = [x for x in guests if x["data"].get("ha")]
        return {"total": len(lost), "kinds": extra, "guests": len(guests), "ha": len(moved), "names": sorted((g.nodes[n]["name"] for n in lost), key=str.lower)[:60]}

    # --- High Availability

    def ha(self, f):
        nodes, rows = [], []
        guests = {(g["service"], "%s:%d" % ("vm" if g["data"]["type"] == "qemu" else "ct", g["data"]["vmid"])): g for g in self.parts("guest")}
        for p in self.parts("ha"):
            g, q, d = guests.get((p["service"], p["name"])), p["live"], p["data"]
            state = q.get("state", "")
            bad = "problem" if state == "error" else "attention" if state in virtevents.STUCK else "untested" if state in ("stopped", "disabled", "ignored") else "healthy" if state == "started" else "attention"
            rows.append(dict(self.base(p), sid=p["name"], name=g["name"] if g else p["name"], guest=g and g["id"], node=d.get("node"), wanted=d.get("wanted"), state=state, status=bad, since=q.get("since"), group=d.get("group"), restart=d.get("restart"), relocate=d.get("relocate"), moves=0, unplanned=0))
        since = self.now - 30 * DAY
        moves = self.events(2000, kinds=("moved", "recovered", "ha-error", "ha-state"), since=since)
        for e in moves:
            for r in rows:
                if r["guest"] and r["guest"] == e["part"] and e["kind"] in ("moved", "recovered"):
                    r["moves"] += 1
                    r["unplanned"] += e["expected"] == 0
        rows = [r for r in rows if fits(r, f)]
        managers = []
        for c in self.parts("cluster"):
            if not c["service"].startswith("pve-") or f.get("cluster") and c["service"] != f["cluster"]:
                continue
            m = c["live"].get("manager") or {}
            if c["live"].get("ha"):
                late = not m.get("node") or m.get("time") and c["live"]["time"] - m["time"] > 600
                managers.append({"id": c["id"], "cluster": c["name"], "node": m.get("node", ""), "time": m.get("time"), "status": "problem" if late or c["live"].get("quorate") is False else "healthy", "text": "No quorum" if c["live"].get("quorate") is False else "It does not report" if late else "It works", "rules": c["data"].get("rules", [])})
        for p in self.parts("node"):
            h = p["live"].get("ha") or {}
            if h and (not f.get("cluster") or p["service"] == f["cluster"]):
                nodes.append(dict(self.base(p), ha=h.get("state") or h.get("status", ""), maintenance=bool(p["live"].get("maintenance")), left=sum(g["live"].get("status") == "running" for g in self.on_node(p)), time=h.get("time")))
        return {"rows": rows, "managers": managers, "nodes": nodes, "events": moves[:40], "sums": {"all": len(rows), "good": sum(r["status"] == "healthy" for r in rows), "bad": sum(r["status"] in ("problem", "attention") for r in rows), "moves": sum(e["kind"] in ("moved", "recovered") for e in moves), "unplanned": sum(e["kind"] in ("moved", "recovered") and e["expected"] == 0 for e in moves), "recovered": sum(e["kind"] == "recovered" for e in moves)}}

    # --- Ceph

    def osd(self, p):
        d, q = p["data"], p["live"]
        used = q.get("used")
        row = dict(self.base(p), osd=d.get("id"), host=d.get("host"), type=d.get("class", ""), size=d.get("size"), up=q.get("status") == "up", inside=bool(q.get("in")), used=used, disk=q.get("disk"), groups=q.get("groups"), latency=q.get("latency"), since=q.get("since"), version=d.get("version", ""))
        if row["status"] == "healthy" and used is not None and used >= cephread.NEAR:
            row.update(status="problem" if used >= cephread.FULL else "attention", state="Full" if used >= cephread.FULL else "Almost full")
        return row

    def ceph(self, f):
        out = []
        for p in self.parts("ceph"):
            if f.get("cluster") and p["service"] != f["cluster"]:
                continue
            q, osds = p["live"], sorted((self.osd(o) for o in self.parts("osd") if o["service"] == p["service"]), key=lambda o: (o["host"] or "", o["osd"] or 0))
            fill = [o["used"] for o in osds if o["inside"] and o["used"] is not None]
            mean = sum(fill) / len(fill) if fill else None
            for o in osds:
                o["uneven"] = bool(mean and len(fill) > 3 and o["inside"] and o["used"] is not None and abs(o["used"] - mean) > max(10, mean * 0.25))
            shares = self.db.means("up", self.now - 30 * DAY, self.now)
            for o in osds:
                o["availability"] = round(shares[o["id"]][0], 2) if o["id"] in shares else None
            row = dict(self.base(p), cluster=self.names().get(p["service"], ""), health=q.get("status"), checks=[dict(c, **cephread.explain(c["key"])) for c in q.get("checks", [])], monitors=p["data"].get("monitors", []), quorum=q.get("quorum", []), manager=q.get("manager", ""), standby=q.get("standby"), flags=p["data"].get("flags", []), versions=p["data"].get("versions", []), groups=cephread.groups(q.get("states") or {}), total_groups=q.get("groups"),
                       osds=osds, mean=round(mean, 1) if mean is not None else None, pools=[dict(self.base(x), status="healthy", **{k: x["data"].get(k) for k in ("size", "min", "groups", "autoscale", "type", "rule")}, **{k: x["live"].get(k) for k in ("disk", "used", "usable", "stored", "free")}, growth=self.growth(x["id"])) for x in self.parts("pool") if x["service"] == p["service"]], metrics=METRICS["ceph"])
            row.update({k: q.get(k) for k in ("disk", "maxdisk", "used", "stored", "usable", "read", "write", "rops", "wops", "latency", "degraded", "misplaced", "degraded_objects", "misplaced_objects", "objects", "recovery", "progress", "up", "in", "spread", "asked")})
            out.append(row)
        return {"rows": out}

    def growth(self, part, days=30):
        from .virtplan import line
        r = line(self.db.curve(part, "disk", self.now - days * DAY, self.now + DAY))
        return r and round(r["day"])

    # --- backups

    def backups(self):
        d = self.guard()
        jobs = []
        for p in self.parts("job"):
            q, x = p["live"], p["data"]
            state = q.get("state") or ""
            status, words = ("untested", "No schedule, or turned off") if x.get("off") else ("problem", state) if bad_task(state) else ("attention", "It should have run %s ago" % lasting(self.now - q["next"])) if q.get("late") else ("healthy", "It worked") if state else ("untested", "It has not run yet")
            jobs.append(dict(self.base(p), status=status, state=words, type=x["type"], store=x["store"], ns=x["ns"], schedule=x["schedule"], keep=x.get("keep") or {}, end=q.get("end"), next=q.get("next"), duration=q.get("duration"), source=x.get("from", ""), help=self.job_help(x["type"], status, state)))
        groups = self.parts("bgroup")
        running = [self.task(t) for t in self.db.all("SELECT * FROM task WHERE service LIKE 'pbs-%' AND end IS NULL AND start > ? ORDER BY start DESC LIMIT 50", self.now - 3 * DAY)] if self.db else []
        return {"servers": [self.server(p) for p in self.parts("cluster") if p["service"].startswith("pbs-")], "stores": [dict(self.ds(p), growth=self.growth(p["id"])) for p in self.parts("ds")], "jobs": sorted(jobs, key=lambda j: (RANK.get(j["status"], 9), j["name"])), "running": running, "groups": len(groups), "snapshots": sum(g["live"].get("count") or 0 for g in groups),
                "failed": [self.task(t) for t in self.db.all("SELECT * FROM task WHERE service LIKE 'pbs-%' AND start > ? AND status IS NOT NULL AND status != 'OK' ORDER BY start DESC LIMIT 200", self.now - 7 * DAY) if bad_task(t["status"])][:30] if self.db else [], "odd": [dict(x, server=self.names().get(x["service"], "")) for x in protect.odd(self.db, groups, self.now)] if self.db else [], "counts": d and d["counts"]}

    @staticmethod
    def job_help(kind, status, state):
        if status not in ("problem", "attention"):
            return ""
        why = {"verify": "A backup may be damaged. Look at the log of the task on the backup server: it names the backups that are not intact. A new backup of those guests helps at once.", "sync": "The copy on the other server gets old. Is the other server reachable, and is its token still valid?", "prune": "Old backups are not deleted, so the datastore fills up.", "gc": "The space of deleted backups is not freed, so the datastore fills up."}[kind]
        if status == "attention":
            return "Jobs may wait for each other, or the server was off at that time. " + why
        return ("The datastore may be in maintenance or not connected. " if re.search(r"maintenance|unmount|offline", state, re.I) else "The disk may be full. " if re.search(r"no space|ENOSPC", state, re.I) else "") + why

    def protection(self, f):
        d = self.guard()
        if d is None:
            return {"none": True, "rows": [], "counts": {}, "policies": self.v.rules.policies(), "rules": self.v.rules.set, "restore": protect.RESTORE}
        places, names = {k: x.set["place"] for k, x in self.on.items()}, self.names()
        rows = [dict(r, service=r["cluster"], cluster=names.get(r["cluster"], ""), place=places.get(r["cluster"], ""), server=names.get(r["server"], "") if r["server"] else "", label=protect.STATUS[r["status"]][0], health=protect.STATUS[r["status"]][1]) for r in d["rows"]]
        for r in rows:
            r["guard"], r["status"] = r["status"], r["health"]
        rows = [r for r in rows if fits(r, dict(f, health="")) and (not f.get("guard") or r["guard"] == f["guard"]) and (not f.get("policy") or r["policy"] == f["policy"])]
        guests = {g["id"]: g for g in self.parts("guest")}
        return {"rows": rows, "counts": d["counts"], "share": d["share"], "listed": d["listed"], "policies": d["policies"], "rules": self.v.rules.set, "restore": protect.RESTORE, "kinds": [(k, protect.STATUS[k][0]) for k in protect.ORDER],
                "unsure": [dict(group(b), server=names.get(b["service"], ""), maybe=[{"id": i, "name": guests[i]["name"], "cluster": names.get(guests[i]["service"], "")} for i in ids if i in guests]) for b, ids in d["unsure"]][:200], "orphans": [dict(group(b), server=names.get(b["service"], "")) for b in d["orphans"]][:300], "odd": [dict(x, server=names.get(x["service"], "")) for x in protect.odd(self.db, self.parts("bgroup"), self.now)]}

    # --- tasks and history

    def task(self, t):
        words = t["ref"]
        return {"id": t["upid"], "service": t["service"], "cluster": self.names().get(t["service"], ""), "node": t["node"], "type": t["type"], "what": virtevents.task_words(t), "ref": words, "user": t["user"], "start": t["start"], "end": t["end"], "seconds": t["end"] - t["start"] if t["end"] else None, "text": t["status"] or "", "status": "running" if not t["status"] else "problem" if bad_task(t["status"]) else "attention" if t["status"] != "OK" else "healthy"}

    def tasks(self, f, size=PAGE):
        if not self.db:
            return page([], 0, size)
        cond, values = ["1"], []
        for k, field in (("cluster", "service"), ("node", "node")):
            if f.get(k):
                cond.append(field + " = ?")
                values.append(f[k])
        if f.get("failed"):
            cond.append("status IS NOT NULL AND status != 'OK' AND upper(status) NOT LIKE 'WARNING%'")
        if f.get("open"):
            cond.append("status IS NULL")
        if f.get("q"):
            like = "%" + re.sub(r"([\\%_])", r"\\\1", f["q"]) + "%"
            cond.append("(type LIKE ? ESCAPE '\\' OR ref LIKE ? ESCAPE '\\' OR user LIKE ? ESCAPE '\\' OR status LIKE ? ESCAPE '\\')")
            values += [like] * 4
        where = " AND ".join(cond)
        n, at = self.db.one("SELECT count(*) AS n FROM task WHERE " + where, *values)["n"], int(f.get("page") or 0)
        rows = self.db.all("SELECT * FROM task WHERE %s ORDER BY start DESC, upid LIMIT ? OFFSET ?" % where, *values, size, at * size)
        return {"rows": [self.task(t) for t in rows if t["service"] in self.on], "total": n, "page": at, "pages": -(-n // size)}

    def curve(self, key, metric, span):
        p = self.part(key)
        known = {m: (n, u) for m, n, u in METRICS.get(p["kind"], [])}
        if metric not in known or span not in RANGES:
            raise UserError("bad request")
        start = self.now - RANGES[span]
        points = self.db.curve(p["id"], metric, start - HOUR, self.now + 1)
        return {"part": p["id"], "name": p["name"], "metric": metric, "label": known[metric][0], "unit": known[metric][1], "range": span, "points": [{"t": t, "v": round(m, 3), "top": round(x, 3)} for t, m, x in points], "first": p["first"], "step": HOUR if RANGES[span] <= 14 * DAY else DAY}

    def history(self):
        """What can be shown over time, for the page with the long curves."""
        out = []
        for kind, label in (("cluster", "Cluster or backup server"), ("node", "Node"), ("guest", "Guest"), ("storage", "Storage"), ("ceph", "Ceph"), ("osd", "Ceph disk"), ("pool", "Ceph pool"), ("ds", "Datastore")):
            rows = [[p["id"], "%s (%s)" % (p["name"], self.names().get(p["service"], "")) if kind != "cluster" else p["name"]] for p in self.parts(kind) if not p["data"].get("template")]
            if rows:
                out.append({"kind": kind, "label": label, "parts": rows, "metrics": METRICS[kind]})
        return {"kinds": out, "ranges": list(RANGES)}


def _watching():
    from . import settings
    return settings.current()["monitor"]


def size(n):
    if n is None:
        return "-"
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if abs(n) < 1024 or unit == "TiB":
            return "%d B" % n if unit == "B" else "%.1f %s" % (n / 1.0, unit)
        n = n / 1024.0


def pct(a, b):
    return round(100.0 * a / b, 1) if a is not None and b else None


def group(b):
    d, q = b["data"], b["live"]
    return {"id": b["id"], "store": d["store"], "ns": d["ns"], "type": d["type"], "number": d["id"], "said": d["said"], "owner": d["owner"], "last": q.get("last"), "count": q.get("count"), "size": q.get("size"), "ok": q.get("ok"), "checked": q.get("checked_at") or q.get("checked"), "bad": q.get("bad"), "unchecked": q.get("unchecked"), "snaps": d.get("snaps", [])[:30]}


def fits(r, f):
    """Does a row fit what was chosen above the list?"""
    q = (f.get("q") or "").lower()
    if q and not any(q in str(v).lower() for v in (r["name"], r.get("vmid", ""), r.get("node", ""), r.get("host", ""), r.get("cluster", ""), r.get("ip", ""), r.get("os", ""), r.get("model", ""), r.get("sid", ""), " ".join(r.get("ips") or []), " ".join(r.get("macs") or []), " ".join(r.get("tags") or []), " ".join(r.get("stores") or []))):
        return False
    node = f.get("node")
    return not (f.get("cluster") and r["service"] != f["cluster"] or f.get("place") and r.get("place") != f["place"] or f.get("health") and r["status"] != f["health"] or node and node != r.get("node") and node not in (r.get("nodes") if isinstance(r.get("nodes"), list) else []) and not (r.get("host") == node or "kernel" in r and r["name"] == node))


def order(rows, sort, known):
    """Sort by a column: "name" or "-name". What is not known comes last, both ways."""
    key = sort.lstrip("-") or "name"
    if key not in known:
        raise UserError("bad request")

    def value(r):
        v = r.get(key)
        if key == "status":
            return RANK.get(v, 9)
        if key == "backup":
            return (v or {}).get("last")
        return v.lower() if isinstance(v, str) else v
    rows = sorted(rows, key=lambda r: r["name"].lower())
    there = [r for r in rows if value(r) not in (None, "")]
    return sorted(there, key=value, reverse=sort.startswith("-")) + [r for r in rows if value(r) in (None, "")]


def page(rows, at, size=PAGE):
    return {"rows": rows[at * size:(at + 1) * size], "total": len(rows), "page": at, "pages": -(-len(rows) // size)}


def table(headers, rows):
    """A file for spreadsheets. What begins like a formula is made harmless."""
    out = io.StringIO()
    w = csv.writer(out)
    safe = lambda v: "" if v is None else "'" + v if isinstance(v, str) and v[:1] in "=+-@\t\r" else v          # noqa: E731
    w.writerow(headers)
    w.writerows([[safe(v) for v in r] for r in rows])
    return "\ufeff" + out.getvalue()


def stamp(t):
    return parts(t).strftime("%Y-%m-%d %H:%M") if t else ""


def guests_csv(rows):
    return table(["Name", "Number", "Kind", "Cluster", "Node", "State", "Addresses", "Hardware addresses", "Operating system", "Cores", "Processor %", "Memory (bytes)", "Memory %", "Disk (bytes)", "Storage", "VLANs", "Tags", "High Availability", "Backup", "Last backup"],
                 [[r["name"], r["vmid"], "VM" if r["type"] == "qemu" else "Container", r["cluster"], r["node"], r["power"], " ".join(r["ips"]), " ".join(r["macs"]), r["os"], r["cores"], r["cpu"], r["maxmem"], r["memory"], r["maxdisk"], " ".join(r["stores"]), " ".join(map(str, r["vlans"])), " ".join(r["tags"]), r["ha"], protect.STATUS[r["backup"]["status"]][0] if r["backup"] else "", stamp(r["backup"]["last"]) if r["backup"] else ""] for r in rows])


def protection_csv(rows):
    return table(["Guest", "Number", "Kind", "Cluster", "Node", "Backup server", "Datastore", "Namespace", "Last backup", "Age in hours", "Last verification", "Verification", "Policy", "Status", "Explanation"],
                 [[r["name"], r["vmid"], "VM" if r["type"] == "qemu" else "Container", r["cluster"], r["node"], r["server"], r["store"], r["ns"], stamp(r["last"]), round(r["age"] / HOUR, 1) if r["age"] is not None else None, stamp(r["checked"]), {True: "intact", False: "damaged"}.get(r["verified"], "never"), r["policy_name"], r["label"], r["text"]] for r in rows] + [[], [protect.RESTORE]])


def review(v):
    """Nodes and guests, and which device each of them is: what an import would do."""
    out = []
    for x in v.v.all("pve"):
        if v.app.monitor.store and v.db:
            plan = unify.plan(v.links, x.name, virtwatch.things(v.v, x.name))
            refused = {r["ref"] for r in v.links.db.all("SELECT ref FROM link WHERE service = ? AND device < 0", x.name)} if v.links.used() else set()
            out += [dict(r, service=x.name, cluster=v.names().get(x.name, ""), refused=r["ref"] in refused) for r in plan["rows"]]
    return out


