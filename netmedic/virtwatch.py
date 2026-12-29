"""What the clusters and backup servers mean for the rest of NetMedic: watched parts, early warnings, devices and the network map.

A watched part is judged by what Proxmox says, like the port of a switch. Incidents, grouping, messages, maintenance windows
and escalation are those of all other parts. A guest is only watched while something is wrong with it, or was until lately:
hundreds of guests that run do not have to be written down every minute a second time.
"""
import time

from . import cephread, merakiwatch, protect, settings, unify
from .localtime import lasting
from .parts import CISCO, VIRTUAL
from .virtevents import FLAP_TIME, STUCK

CALM = 3600                                                # seconds for which a guest is still watched after it came back
LATE = 3                                                   # failed readings in a row after which a whole system counts as away
EVERY = 300                                                # seconds between two looks for early warnings


class Watch:
    def __init__(self, virtual):
        self.virtual, self.links = virtual, virtual.links
        self.targets, self.states, self.said, self.recent, self.looked = [], {}, {}, {}, 0.0
        self.stale, self.pairs = True, (0.0, {})
        before = self.links.monitor.virtual
        self.links.monitor.virtual = lambda: before() + self.targets

    # --- watched parts

    def gather(self, now):
        """Which parts there are, and how each of them is: {key: (works, since, words, what is poor or "", planned, seconds until it counts as not read)}."""
        db, targets, states, warned = self.virtual.db, [], {}, []
        self.stale = False
        for x in self.virtual.all():
            if not x.on or not x.set.get("incidents", True):
                continue
            s = self.links.db.one("SELECT * FROM service WHERE name = ?", x.name) or {}
            whole = next(iter(db.parts("cluster", x.name)), None)
            if not whole:
                continue
            gap = 4 * x.every() + 300
            away = (s.get("fails") or 0) >= LATE and s.get("worked") and not refused(s.get("error"))
            add = lambda kind, p, name, icon, *state: (targets.append(("%s:%d" % (kind, p["id"]), name, kind, icon, None)), states.__setitem__("%s:%d" % (kind, p["id"]), state + (gap,)))          # noqa: B023, E731
            live = whole["live"]
            if x.kind == "pbs":
                add("vbackup", whole, x.set["label"], "backup", not away, s.get("worked") or now, "It does not answer: %s" % s["error"] if away else "It answers.", "", False)
                for p in db.parts("ds", x.name) if not away else ():
                    state = p["live"].get("status")
                    add("vstore", p, "Datastore %s" % p["name"], "storage", state not in ("error", "unmounted"), now, p["live"].get("error") or {"unmounted": "It is not mounted."}.get(state, "It is available."), "", state == "maintenance")
                continue
            lost = live.get("quorate") is False
            add("vcluster", whole, whole["name"], "server", not (away or lost), (s.get("worked") or now) if away else now, "None of its addresses answers: %s" % s["error"] if away else "Fewer than half of its nodes see each other." if lost else "It has quorum.", "", False)
            if away:
                continue                                   # what its parts do now, nobody knows
            nodes = {p["name"]: p for p in db.parts("node", x.name)}
            for p in nodes.values():
                q = p["live"]
                add("vnode", p, p["name"], "server", q.get("status") == "online", q.get("gone") or now, "Proxmox says that it is part of the cluster." if q.get("status") == "online" else "The other nodes do not reach it." if len(nodes) > 1 else "It does not answer.", "", bool(q.get("maintenance") or q.get("ordered")))
            for p in db.parts("guest", x.name):
                d, q, key = p["data"], p["live"], "vguest:%d" % p["id"]
                if d.get("template") or x.set["watch"] == "none" or x.set["watch"] == "auto" and not (d.get("onboot") or d.get("ha")):
                    continue
                node = nodes.get(d.get("node"), {}).get("live", {})
                off = bool(q.get("wanted")) and q.get("status") != "running"
                planned = bool(node.get("maintenance") or node.get("ordered")) or bool(q.get("lock")) and q.get("lock") not in ("", "suspended")
                if off:
                    self.recent[key] = now
                if now - self.recent.get(key, 0) <= CALM or key in self.links.monitor.targets:
                    add("vguest", p, p["name"], "server", not off, q.get("since") or now, "It runs on %s." % d.get("node") if not off else "Its node %s does not answer." % d["node"] if q.get("status") == "unknown" else "It has stopped, and nobody ordered it in Proxmox.", "", planned)
            for p in db.parts("storage", x.name):
                q, there = p["live"], [n for n in p["data"].get("nodes", []) if nodes.get(n, {}).get("live", {}).get("status") == "online"]
                bad = [n for n in there if q.get("states", {}).get(n) not in ("available", None, "unknown")]
                if p["data"].get("shared") or bad:
                    add("vstore", p, "Storage %s" % p["name"], "storage", not (there and len(bad) == len(there)), now, "Not available on %s." % ", ".join(bad) if bad else "It is available.", "Not available on %s." % ", ".join(bad) if bad and len(bad) < len(there) else "", False)
            for p in db.parts("ceph", x.name):
                q = p["live"]
                status, checks = q.get("status"), [c for c in q.get("checks", []) if not c.get("muted")]
                words = "; ".join(cephread.explain(c["key"])["title"] for c in checks[:5]) or "It reports %s." % status
                add("vceph", p, "Ceph of %s" % whole["name"], "storage", status not in ("HEALTH_ERR", "unread"), now, "Proxmox cannot read its state." if status == "unread" else words, words if status == "HEALTH_WARN" and checks else "", any(n["live"].get("maintenance") for n in nodes.values()))
        self.recent = {k: t for k, t in self.recent.items() if now - t <= CALM}
        self.targets, self.states = targets, states
        self.links.monitor.refresh()

    def tick(self, s, now):
        """Called every few seconds. Tells the monitoring what was read, each reading once."""
        if not self.virtual.used() or not self.virtual.all():
            self.targets, self.states = [], {}
            return
        m = self.links.monitor
        fails = tuple(sorted((r["name"], r["fails"] >= LATE) for r in self.links.db.all("SELECT name, fails FROM service WHERE name LIKE 'p%-%'")))
        if self.stale or fails != self.said.get("fails"):
            self.gather(now)
            self.said = {"fails": fails}
        with m.lock:
            rank = {k: n for n, k in enumerate(VIRTUAL)}   # the cause before what hangs on it, so that both become one incident
            for key, (ok, since, words, poor, planned, gap) in sorted(self.states.items(), key=lambda i: rank[i[0].partition(":")[0]]):
                t = m.targets.get(key)
                if t and not self.said.get(key):
                    self.said[key] = True
                    m.heard(t, ok, now, min(since, now), words, gap, poor, planned)
        if now - self.looked >= EVERY or now < self.looked:
            self.looked = now
            self.links.submit(self.warn, s, now)

    # --- early warnings

    def warn(self, s, now):
        try:
            self.links.monitor.early.put(("virt:",), self.found(s, now), s, now, patience=600)
        except Exception:                                  # what is only a warning never stops anything
            from . import journal
            journal.trouble("virtualization")

    def found(self, s, now):
        db, out = self.virtual.db, {}
        on = {x.name: x for x in self.virtual.all() if x.on and x.set.get("incidents", True)}
        names = {p["service"]: p["name"] for p in db.parts("cluster")}

        def say(key, severity, title, text, link, level=0, basis="read"):
            out["virt:" + key] = {"kind": "virtual", "severity": severity, "basis": basis, "title": title[:200], "text": text[:500], "link": link, "level": level, "technical": True}
        for p in db.parts("node"):
            if p["service"] in on and p["live"].get("status") == "online":
                for metric, limit, what, text in (("cpu", s["virt_cpu"], "processor is very busy", "Its guests get less than they ask for."), ("memory", s["virt_memory"], "memory is almost full", "If it runs full, Linux ends guests to survive."), ("wait", s["virt_wait"], "disks are too slow", "Processors wait for disks. Everything on this node may feel slow.")):
                    mean = steady(db, p["id"], metric, now)
                    if mean is not None and mean >= limit:
                        say("%s:%d" % (metric, p["id"]), "attention", "%s: the %s" % (p["name"], what), "%.0f%% on average for more than an hour. %s" % (mean, text), "#/virtual/nodes/%d" % p["id"])
                bad = [d for d in p["data"].get("disks") or [] if d["health"] and d["health"].upper() not in ("PASSED", "OK", "UNKNOWN")]
                if bad:
                    say("smart:%d" % p["id"], "problem", "%s: a disk reports a fault" % p["name"], "%s (%s) says %s. Plan to replace it." % (bad[0]["path"], bad[0]["model"], bad[0]["health"]), "#/virtual/nodes/%d" % p["id"])
        for kind, what, page in (("storage", "Storage", "storage"), ("ds", "Datastore", "backups"), ("pool", "Ceph pool", "ceph")):
            for p in db.parts(kind):
                used = p["live"].get("used")
                if p["service"] in on and used is not None and used >= s["virt_storage"]:
                    level = 1 if used >= max(95, s["virt_storage"]) else 0
                    say("full:%d" % p["id"], "problem" if level else "attention", "%s %s is %s" % (what, p["name"], "full" if used >= 99 else "almost full"), "%.0f%% of it is used. When it is full, %s" % (used, "no backup can be made any more." if kind == "ds" else "guests on it cannot write any more."), "#/virtual/" + page, level)
        for p in db.parts("osd"):
            q = p["live"]
            if p["service"] in on and q.get("in") and (q.get("used") or 0) >= s["virt_osd"]:
                say("osd:%d" % p["id"], "problem" if q["used"] >= cephread.NEAR else "attention", "Ceph disk %s is filling up" % p["name"], "%.0f%% of it is used. A single full disk stops writing for every pool on it." % q["used"], "#/virtual/ceph", int(q["used"] >= cephread.NEAR))
        for p in db.parts("ha"):
            q = p["live"]
            if p["service"] not in on:
                continue
            name = guest_name(db, p)
            if q.get("state") == "error":
                say("ha:%d" % p["id"], "problem", "High Availability has given up on %s" % name, "It could neither be started nor moved. Look at the last tasks of this guest, solve the reason, and then disable its High Availability once to clear the error.", "#/virtual/ha")
            elif q.get("state") in STUCK and now - (q.get("since") or now) >= s["virt_stuck"] * 60:
                say("stuck:%d" % p["id"], "attention", "%s is stuck in the state \"%s\"" % (name, q["state"]), "For %s now. High Availability usually needs a few minutes at most." % lasting(now - q["since"]), "#/virtual/ha")
        for p in db.parts("cluster"):
            m = p["live"].get("manager") or {}
            if p["service"] in on and p["live"].get("ha") and (not m.get("node") or m.get("time") and p["live"]["time"] - m["time"] > 600):
                say("manager:%d" % p["id"], "problem", "%s: High Availability has no manager" % p["name"], "Nobody would start guests elsewhere if a node failed now. Is there quorum, and does the service pve-ha-crm run?", "#/virtual/ha")
        for r in db.all("SELECT part, service, name, count(*) AS n FROM event WHERE kind IN ('moved', 'recovered') AND expected = 0 AND time > ? GROUP BY part HAVING n >= ?", now - FLAP_TIME, s["virt_flaps"]):
            if r["service"] in on:
                say("flaps:%s" % r["part"], "problem", "%s is moved again and again" % r["name"], "%d times in the last 24 hours without an order. Usually a node is unstable, or the guest does not start properly." % r["n"], "#/virtual/ha", r["n"] // s["virt_flaps"], "measured")
        if s["virt_backup"] and self.virtual.all("pbs"):
            d = protect.look(self.virtual, now)
            for r in d["rows"]:
                if r["cluster"] in on and r["status"] in ("never", "failed", "bad", "overdue"):
                    say("guard:%d" % r["id"], "problem" if r["policy"] == "critical" or r["status"] == "bad" else "attention", "%s: %s" % (r["name"], {"never": "there is no backup", "failed": "the last backup failed", "bad": "a backup is damaged", "overdue": "the backup is overdue"}[r["status"]]), r["text"], "#/virtual/protection")
            for p in db.parts("job"):
                if p["service"] in on and not p["data"].get("off") and p["live"].get("state") and p["live"]["state"] != "OK" and not p["live"]["state"].upper().startswith("WARNING"):
                    say("job:%d" % p["id"], "attention", "The last run of a job failed: %s" % p["name"], "%s: %s" % (names.get(p["service"], ""), p["live"]["state"]), "#/virtual/backups")
            groups = db.parts("bgroup")
            for x in protect.odd(db, groups, now):
                if x["service"] in on:
                    say("odd:%s:%s:%s" % (x["kind"], x["service"], x["group"] or x["name"]), "attention", "Unusual backup: %s" % x["name"], x["text"], "#/virtual/protection", basis="measured")
        return out


def refused(error):
    """The other side answered, and said no: that is a matter of the settings, not an outage."""
    from .linkhealth import kind_of
    return kind_of(error or "") in ("refused", "permission", "certificate", "address", "limit")


def steady(db, part, metric, now):
    """The mean of the last hour that is complete, and of the present one, if both are known."""
    rows = db.curve(part, metric, now - 3600, now + 1)[-2:]
    return min(r[1] for r in rows) if len(rows) == 2 else None


def guest_name(db, ha):
    kind, _, vmid = ha["name"].partition(":")
    g = db.one("SELECT name FROM part WHERE service = ? AND kind = 'guest' AND ref = ?", ha["service"], "%s/%s" % ("qemu" if kind == "vm" else "lxc", vmid))
    return g["name"] if g else ha["name"]


# --- devices of NetMedic ----------------------------------------------------------------------------------------------------------

def things(virtual, service):
    """Nodes and guests, as unify.py wants them, to find the devices that they are."""
    db, x = virtual.db, virtual.links.services[service]
    out = []
    for p in db.parts("node", service) + db.parts("guest", service):
        d, node = p["data"], p["kind"] == "node"
        if d.get("template"):
            continue
        ips = [d["ip"]] if node and d.get("ip") else d.get("ips", [])
        names = [n for n in (p["name"], d.get("hostname")) if n]
        out.append({"ref": str(p["id"]), "name": p["name"], "names": names, "addresses": ips, "macs": [n["mac"] for n in d.get("nics", []) if n["mac"]], "address": next((a for a in ips if ":" not in a), ips[0] if ips else ""), "about": "Node" if node else "%s %d on %s" % ("VM" if d["type"] == "qemu" else "Container", d["vmid"], d.get("node")),
                    "off": p["live"].get("status") not in ("online", "running"), "location": x.set["place"], "department": "", "category": "server"})
    return out


def join(virtual, service, now):
    """Connect nodes and guests with the devices that they clearly are."""
    if virtual.links.monitor.store:
        unify.join(virtual.links, service, things(virtual, service), now)
    virtual.watch.pairs = (0.0, {})


def devices(virtual):
    """{number of a node or guest: number of its device}. Asked very often, so the answer is kept for a moment."""
    until, out = virtual.watch.pairs
    if time.monotonic() >= until:
        out = _devices(virtual)
        virtual.watch.pairs = (time.monotonic() + 5, out)
    return out


def _devices(virtual):
    out = {}
    if virtual.used() and virtual.links.used():
        born = virtual.links.born()
        for x in virtual.all("pve"):
            out.update({int(ref): d for ref, d in virtual.links.db.device_links(x.name, born).items() if ref.isdigit()})
    return out


# --- the map -----------------------------------------------------------------------------------------------------------------------

def health(kind, live):
    """(status, words) of a part, for the map and the pages."""
    state = live.get("status")
    if kind == "node":
        return ("maintenance", "Maintenance") if live.get("maintenance") else ("healthy", "Online") if state == "online" else ("problem", "Offline")
    if kind == "guest":
        return ("healthy", "Running") if state == "running" else ("problem" if live.get("wanted") else "untested", "Not known, its node does not answer" if state == "unknown" else "Paused" if state == "paused" else "Stopped")
    if kind == "ceph":
        return {"HEALTH_OK": ("healthy", "Healthy"), "HEALTH_WARN": ("attention", "Warning"), "HEALTH_ERR": ("problem", "Error")}.get(state, ("problem", "It cannot be read"))
    if kind == "osd":
        return ("healthy", "Up") if state == "up" and live.get("in") else ("attention", "Up, but not used") if state == "up" else ("problem", "Down")
    if kind == "ds":
        return {"available": ("healthy", "Available"), "maintenance": ("maintenance", "Maintenance"), "unknown": ("untested", "Not known")}.get(state, ("problem", "Not available"))
    if kind == "storage":
        states = set((live.get("states") or {}).values())
        return ("healthy", "Available") if states == {"available"} else ("attention", "Not available everywhere") if state == "available" else ("untested", "Not known") if state == "unknown" else ("problem", "Not available")
    if kind == "cluster":
        return ("problem", "No quorum") if live.get("quorate") is False else ("attention", "%d of %d nodes online" % (live["online"], live["total"])) if live.get("total") and live["online"] < live["total"] else ("healthy", "It works")
    return "untested", ""


def on_map(virtual, nodes, found):
    """Add clusters, nodes, guests, storage, Ceph and backup servers to the map. What is a device already keeps its place there."""
    if not virtual or not virtual.used() or not virtual.all():
        return
    db, here, shown = virtual.db, {n["id"]: n for n in nodes}, devices(virtual)
    live = {x.name: x for x in virtual.all() if x.on}

    def put(p, kind, text="", layer="", status=None):
        d = shown.get(p["id"])
        key = "device:%d" % d if "device:%s" % d in here else "v:%d" % p["id"]
        state = status or health(p["kind"], p["live"])
        if key in here:
            here[key].update(layer=layer, part=p["id"], virtual=state[1])
            if here[key]["kind"] in ("server", "other") and not here[key].get("chosen"):
                here[key]["kind"] = kind
        else:
            n = {"id": key, "name": p["name"], "kind": kind, "location": live[p["service"]].set["place"], "department": "", "status": state[0], "state": state[1] + ".", "address": (p["data"].get("ip") or next(iter(p["data"].get("ips") or []), "")), "text": text, "fixed": True, "layer": layer, "part": p["id"]}
            nodes.append(n)
            here[key] = n
        return key
    for name, x in live.items():
        whole = next(iter(db.parts("cluster", name)), None)
        if not whole:
            continue
        if x.kind == "pbs":
            top = put(whole, "backup", "Proxmox Backup Server", "", ("healthy", "It answers"))
            for p in db.parts("ds", name):
                found.add(top, put(dict(p, name="Datastore " + p["name"]), "storage", "Datastore", "guests"), "verified", "The backup server reports it.", way="service")
            continue
        alone = whole["data"].get("standalone")
        top = None if alone else put(whole, "cluster", "Proxmox VE cluster")
        hosts, stores = {}, {}
        for p in db.parts("node", name):
            hosts[p["name"]] = put(p, "hypervisor", "Proxmox VE %s" % (p["data"].get("version") or ""))
            if top:
                found.add(top, hosts[p["name"]], "verified", "It is a node of this cluster.", way="member")
        ceph = [put(dict(p, name="Ceph of " + whole["name"]), "storage", "Ceph") for p in db.parts("ceph", name)]
        for k in ceph:
            for h in hosts.values():
                found.add(h, k, "verified", "Ceph runs on the nodes of this cluster.", way="member")
        for p in db.parts("storage", name):
            if p["data"].get("shared"):
                stores[p["name"]] = put(dict(p, name="Storage " + p["name"]), "storage", "Shared storage (%s)" % p["data"]["type"])
                if ceph and p["data"]["type"] in ("rbd", "cephfs"):
                    found.add(ceph[0], stores[p["name"]], "inferred", "This storage is of the type %s, and this cluster has a Ceph of its own." % p["data"]["type"], way="storage")
        for p in db.parts("guest", name):
            d = p["data"]
            if d.get("template"):
                continue
            key = put(p, "vm" if d["type"] == "qemu" else "container", "VM %d" % d["vmid"] if d["type"] == "qemu" else "Container %d" % d["vmid"], "guests")
            if d.get("node") in hosts:
                net = sorted({"%s%s" % (n["bridge"], ", VLAN %d" % n["vlan"] if n["vlan"] else "") for n in d.get("nics", []) if n["bridge"]})
                for old in [k for k, e in found.edges.items() if key in k and e.get("way") == "host" and hosts[d["node"]] not in k]:
                    del found.edges[old]                   # NetBox still names the node from before
                found.add(hosts[d["node"]], key, "verified", "Proxmox says that it runs there now.", label="; ".join(net)[:60], way="host")
            for name_ in sorted({v["storage"] for v in d.get("disks", []) if not v.get("unused")}):
                if name_ in stores:
                    found.add(stores[name_], key, "verified", "A disk of this guest is on this storage.", way="storage")


def node_of(virtual, target):
    """The part of the map that a watched part is: "vnode:12" -> "device:5" or "v:12"."""
    if target.partition(":")[0] in CISCO:
        return merakiwatch.node_of(virtual.links, target)
    number = int(target.partition(":")[2])
    d = devices(virtual).get(number)
    return "device:%d" % d if d else "v:%d" % number


def on_the_map(target):
    """The same for a part that is no device of the list: "vnode:12" -> "v:12", "mdevice:7" -> "m:7"."""
    kind, _, number = target.partition(":")
    return ("m:" if kind in CISCO else "v:") + number


def limits(s=None):
    s = s or settings.current()
    return {k: v for k, v in s.items() if k.startswith("virt_")}


def clean_up(virtual, s, now):
    if virtual.used():
        virtual.db.clean_up(now, s["virt_hours"], s["virt_long"], s["virt_tasks"])


