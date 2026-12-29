"""The reports about clusters, nodes, guests, Ceph and backups. They only say what was read; what is an estimate is called one."""
from collections import Counter

from . import cephread, protect, reports, virtplan, virtview
from .core import UserError
from .localtime import lasting
from .permissions import allowed
from .proxmox import bad_task
from .reporting import Span, kind
from .reportnet import coverage, numbers, times
from .summaries import percent
from .uptime import join, length

NEED = "devices"
NOW = dict(asks=(), need=NEED, here=True)                          # reports about the present state
WHEN = ("last-week", "week", "7d", "last-month", "month", "30d", "90d", "custom")
VIRTUAL = ("vcluster", "vnode", "vguest", "vstore", "vceph", "vbackup")
yes = lambda v: "-" if v is None else "Yes" if v else "No"          # noqa: E731
share = lambda v: "-" if v is None else "%g%%" % round(v, 1)          # noqa: E731
when = lambda t: reports.when(t) if t else "-"          # noqa: E731


def size(n):
    if n is None:
        return "-"
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if abs(n) < 1024 or unit == "TiB":
            return "%d B" % n if unit == "B" else "%.1f %s" % (n / 1.0, unit)
        n = n / 1024.0


def usable(app, who):
    """Is there something that these reports can be about, and may this person see it?"""
    return app.links.virtual.used() and allowed(who, "technical details")


def view(p):
    v = virtview.View(p.r.app, p.now)
    if not v.db or not allowed(p.r.who, "technical details"):
        raise UserError("no Proxmox VE and no Proxmox Backup Server is connected")
    for s, x in v.on.items():
        if x.on and v.stale(s):
            worked = v.state(s)["worked"]
            p.finding("attention", "%s could not be read lately. %s" % (x.title, "What is said about it is from %s." % when(worked) if worked else "Nothing is known about it."), "Look at the connection to %s." % x.title)
    p.cover("NetMedic reads this from Proxmox VE and Proxmox Backup Server. It changes nothing there.")
    return v


def pve(v):
    return [v.cluster(c) for c in v.parts("cluster") if c["service"].startswith("pve-")]


def none_of(p, text):
    p.status, p.headline, p.empty = "untested", text, True


def happened(p, v, kinds=None, bad=False):
    """The events of the period, the newest first."""
    return [e for e in v.events(5000, kinds=kinds, since=p.span.start) if e["time"] < p.span.until and (not bad or e["expected"] == 0)]


def event_table(p, title, rows, most=40):
    p.table(title, ["When", "What", "Name", "Cluster", "Details"], [[when(e["time"]), e["what"], e["name"], e["cluster"] or "-", e["text"]] for e in rows[:most]], note="The latest %d of %d." % (most, len(rows)) if len(rows) > most else None)


def failed_tasks(p, v, service="%"):
    rows = v.db.all("SELECT * FROM task WHERE service LIKE ? AND start >= ? AND start < ? AND status IS NOT NULL AND status != 'OK' ORDER BY start DESC", service, p.span.start, p.span.until)
    return [v.task(t) for t in rows if bad_task(t["status"]) and t["service"] in v.on]


def means(p, v, metric):
    """{part: (mean, highest)} in the period."""
    return {k: (m, top) for k, (m, top, _) in v.db.means(metric, p.span.start, p.span.until).items()}


@kind("virt-cluster", "Proxmox cluster health", "The state of each cluster and its nodes: quorum, versions, load and failed tasks.", "app", **NOW)
def clusters(p):
    v = view(p)
    rows, nodes = pve(v), [v.node(n) for n in v.parts("node")]
    if not rows:
        return none_of(p, "No cluster is connected.")
    bad = [r for r in rows if r["status"] in ("problem", "attention")]
    p.headline = "All clusters work." if not bad else "%d of %d clusters need attention." % (len(bad), len(rows)) if len(rows) > 1 else "The cluster needs attention."
    p.figures(("Clusters", str(len(rows))), ("Nodes online", "%d of %d" % (sum(n["status"] != "problem" for n in nodes), len(nodes))), ("Guests running", "%d" % sum(r["running"] or 0 for r in rows)), ("Failed tasks", str(sum(r["failed"] for r in rows)), "in the last 24 hours"))
    for r in bad:
        p.finding(r["status"], "%s: %s." % (r["name"], r["state"]))
    for r in rows:
        if r["quorate"] is False:
            p.finding("problem", "%s has no quorum. Nothing can be started or changed there." % r["name"], "Bring back enough nodes of %s, or check the network between them." % r["name"])
        if len(r["versions"]) > 1:
            p.finding("attention", "The nodes of %s have different versions: %s." % (r["name"], ", ".join(r["versions"])), "Update the nodes of %s to the same version, one after the other." % r["name"])
    for n in nodes:
        if n["status"] == "problem":
            p.finding("problem", "The node %s of %s is offline." % (n["name"], n["cluster"]), "Check the power, the network and the log of %s." % n["name"])
        elif n["newer"]:
            p.finding("attention", "%s runs an older kernel than the newest one that is installed. It becomes active with the next restart." % n["name"], "Plan a restart of %s in a maintenance window." % n["name"])
    p.table("Clusters", ["Cluster", "State", "Quorum", "Nodes", "Processor", "Memory", "Storage", "Guests"], [[r["name"], r["state"], yes(r["quorate"]) if not r["alone"] else "Single server", "%s of %s" % (r["online"], r["nodes"]), share(r["cpu"]), share(r["memory"]), share(r["storage"]), "%s running, %s stopped" % (r["running"], r["stopped"])] for r in rows])
    p.table("Nodes", ["Node", "Cluster", "State", "Version", "Kernel", "Running for"], [[n["name"], n["cluster"], n["state"], n["version"] or "-", n["kernel"] or "-", lasting(n["uptime"]) if n["uptime"] else "-"] for n in nodes])
    p.table_of_values(["Node", "Cluster", "State", "Version", "Kernel", "Processor %", "Memory %", "I/O delay %", "Uptime seconds", "Running guests"], [[n["name"], n["cluster"], n["state"], n["version"], n["kernel"], n["cpu"], n["memory"], n["wait"], n["uptime"], n["running"]] for n in nodes])


@kind("virt-nodes", "Node performance", "How busy the processors, the memory and the disks of each node were.", "gauge", periods=WHEN, need=NEED, here=True)
def nodes(p):
    v = view(p)
    cpu, memory, wait = means(p, v, "cpu"), means(p, v, "memory"), means(p, v, "wait")
    rows = [n for n in (v.node(x) for x in v.parts("node")) if n["id"] in cpu]
    if not rows:
        return none_of(p, "No values of nodes are known for this period.")
    rows.sort(key=lambda n: -cpu[n["id"]][0])
    p.headline = "The busiest node was %s, with %s on average." % (rows[0]["name"], share(cpu[rows[0]["id"]][0]))
    for n in rows:
        c, m, w = cpu[n["id"]], memory.get(n["id"]), wait.get(n["id"])
        if c[0] >= 80:
            p.finding("attention", "The processors of %s were %s busy on average." % (n["name"], share(c[0])), "Move guests from %s to nodes with less to do." % n["name"])
        if m and m[0] >= 90:
            p.finding("attention", "The memory of %s was %s full on average." % (n["name"], share(m[0])), "Give %s more memory, or move guests away." % n["name"])
        if w and w[0] >= 10:
            p.finding("attention", "The processors of %s waited for disks for %s of the time." % (n["name"], share(w[0])), "Look for the guest that writes most on %s, and at the health of its disks." % n["name"])
    for title, d in (("Processor, on average", cpu), ("Memory, on average", memory)):
        p.chart(title, {"shape": "bars", "unit": "%", "max": 100, "rows": [{"name": "%s (%s)" % (n["name"], n["cluster"]), "value": round(d[n["id"]][0], 1), "text": "highest %s" % share(d[n["id"]][1])} for n in rows[:30] if n["id"] in d]})
    cell = lambda d, n: "%s, %s" % (share(d[n["id"]][0]), share(d[n["id"]][1])) if n["id"] in d else "-"          # noqa: E731
    p.table("The nodes", ["Node", "Cluster", "Processor (mean, highest)", "Memory (mean, highest)", "I/O delay (mean, highest)"], [[n["name"], n["cluster"], cell(cpu, n), cell(memory, n), cell(wait, n)] for n in rows])
    p.table_of_values(["Node", "Cluster", "Processor mean %", "Processor highest %", "Memory mean %", "Memory highest %", "I/O delay mean %", "I/O delay highest %"], [[n["name"], n["cluster"]] + [round(x, 2) if x is not None else None for d in (cpu, memory, wait) for x in d.get(n["id"], (None, None))] for n in rows])
    p.cover("A value is the mean of an hour or of a day. Short peaks between two readings are not seen.")


def inventory(p, type, word):
    v = view(p)
    rows = sorted(v.guests({}, type), key=lambda g: (g["cluster"].lower(), g["name"].lower(), g["vmid"]))
    if not rows:
        return none_of(p, "There are no %ss." % word)
    up = sum(g["power"] == "running" for g in rows)
    p.wide = True
    p.headline = "%s, %d of them running." % (times(len(rows), word), up)
    p.figures(("Running", str(up)), ("Not running", str(len(rows) - up)), ("Threads given", str(sum(g["cores"] or 0 for g in rows))), ("Memory given", size(sum(g["maxmem"] or 0 for g in rows))), ("Disks given", size(sum(g["maxdisk"] or 0 for g in rows))))
    old = [g for g in rows if (g["snapshots"] or 0) >= 5]
    if old:
        p.finding("attention", "%s has 5 snapshots or more: %s." % (times(len(old), word), ", ".join(g["name"] for g in old[:6])), "Delete snapshots that nobody needs. They make a guest slower and need space.")
    p.table("All of them", ["Number", "Name", "Cluster", "Node", "State", "System", "Threads", "Memory", "Disk", "Addresses", "Storage"], [[g["vmid"], g["name"], g["cluster"], g["node"] or "-", g["state"], g["os"] or "-", g["cores"] or "-", size(g["maxmem"]), size(g["maxdisk"]), ", ".join(g["ips"][:2]) or "-", ", ".join(g["stores"]) or "-"] for g in rows])
    p.table_of_values(["Number", "Name", "Cluster", "Location", "Node", "State", "System", "Threads", "Memory bytes", "Disk bytes", "Addresses", "Hardware addresses", "Storage", "VLANs", "Tags", "Pool", "Snapshots", "High Availability", "Starts with the node", "Backup"],
                      [[g["vmid"], g["name"], g["cluster"], g["place"], g["node"], g["power"], g["os"], g["cores"], g["maxmem"], g["maxdisk"], " ".join(g["ips"]), " ".join(g["macs"]), " ".join(g["stores"]), " ".join(map(str, g["vlans"])), " ".join(g["tags"]), g["pool"], g["snapshots"], g["ha"], yes(g["onboot"]), protect.STATUS[g["backup"]["status"]][0] if g["backup"] else ""] for g in rows])
    p.cover("Addresses and the system are only known where the guest agent runs, or where the configuration names them.")


@kind("virt-vms", "Virtual machine inventory", "Every virtual machine with its node, system, size, addresses and storage.", "cube", **NOW)
def vms(p):
    inventory(p, "qemu", "virtual machine")


@kind("virt-lxc", "Container inventory", "Every LXC container with its node, size, addresses and storage.", "archive", **NOW)
def containers(p):
    inventory(p, "lxc", "container")


@kind("virt-ha", "High Availability stability", "Once a week: which guests moved without an order, what was recovered, and what did not work.", "heart", periods=WHEN, need=NEED, here=True)
def ha(p):
    v = view(p)
    d = v.ha({})
    rows = happened(p, v, ("moved", "recovered", "ha-error", "ha-state", "manager", "quorum-lost", "node-off", "maintenance"))
    count = Counter(e["kind"] for e in rows)
    alone = [e for e in rows if e["kind"] in ("moved", "recovered") and e["expected"] == 0]
    if not d["rows"] and not rows:
        return none_of(p, "No guest uses High Availability.")
    p.headline = "Nothing moved without an order." if not alone else "%d times, a guest moved or was started elsewhere without an order." % len(alone) if len(alone) > 1 else "Once, a guest moved or was started elsewhere without an order."
    p.figures(("Guests with High Availability", str(d["sums"]["all"]), "%d run as they should now" % d["sums"]["good"]), ("Moves", str(count["moved"])), ("Recovered after a failure", str(count["recovered"])), ("Gave up", str(count["ha-error"])), ("Quorum lost", str(count["quorum-lost"])))
    for r in d["rows"]:
        if r["status"] == "problem":
            p.finding("problem", "High Availability has given up on %s." % r["name"], "Find out why %s does not start. Then turn High Availability for it off and on again in Proxmox." % r["name"])
    for m in d["managers"]:
        if m["status"] != "healthy":
            p.finding("problem", "The manager of High Availability of %s: %s." % (m["cluster"], m["text"][0].lower() + m["text"][1:]))
    if count["quorum-lost"]:
        p.finding("problem", "The quorum was lost %s." % times(count["quorum-lost"], "time"), "Check the network between the nodes. Corosync needs a short and steady delay.")
    for name, n in Counter(e["name"] for e in alone).most_common(5):
        if n >= 3:
            p.finding("attention", "%s moved %d times without an order." % (name, n), "Look at the logs of the nodes at these times.")
    if count["recovered"]:
        p.finding("healthy", "High Availability started a guest again %s after a failure." % times(count["recovered"], "time"))
    if d["rows"]:
        p.table("The guests now", ["Guest", "Cluster", "Node", "State", "Wanted"], [[r["name"], r["cluster"], r["node"] or "-", r["state"] or "-", r["wanted"] or "-"] for r in d["rows"]])
    event_table(p, "What happened", rows)
    p.table_of_values(["Time", "What", "Name", "Cluster", "Without an order", "Details"], [[when(e["time"]), e["what"], e["name"], e["cluster"], {0: "Yes", 1: "No"}.get(e["expected"], ""), e["text"]] for e in rows])
    p.cover("NetMedic compares the node of each guest between two readings. Two moves between them look like one.", "A move counts as ordered if Proxmox lists a task for it that a person or their tool started.")


@kind("virt-ceph", "Ceph health", "The state of Ceph, its warnings in plain words, its disks and its pools.", "archive", **NOW)
def ceph(p):
    v = view(p)
    rows = v.ceph({})["rows"]
    if not rows:
        return none_of(p, "No cluster uses Ceph, or it may not be read.")
    bad = [r for r in rows if r["health"] != "HEALTH_OK"]
    p.headline = "Ceph is healthy." if not bad else "Ceph reports %s." % ", ".join("%s (%s)" % (r["health"], r["cluster"]) for r in bad)
    for r in rows:
        u = r["usable"]
        p.figures(("Ceph of", r["cluster"]), ("Really usable", "%s of %s" % (size(u["used"]), size(u["total"])) if u else None, "estimated, with %d copies" % u["copies"] if u else ""), ("Raw space", share(r["used"]), "%s of %s" % (size(r["disk"]), size(r["maxdisk"]))), ("Disks up", "%s of %s" % (r["up"], len(r["osds"]))), ("Delay of the disks", "%s ms" % r["latency"] if r["latency"] is not None else None))
        for c in r["checks"]:
            if not c.get("muted"):
                p.finding("problem" if c["severity"] == "HEALTH_ERR" else "attention", "%s: %s. %s" % (r["cluster"], c["title"], c["meaning"]), c["look"][0] if c["look"] else None)
        for o in r["osds"]:
            if o["used"] is not None and o["used"] >= cephread.NEAR:
                p.finding("problem" if o["used"] >= cephread.FULL else "attention", "%s on %s is %s full." % (o["name"], o["host"], share(o["used"])), "Add disks, or spread the data more evenly. A single full disk stops writing.")
    p.table("Disks (OSDs)", ["Disk", "Node", "Cluster", "State", "Used", "Size", "Up in 30 days"], [[o["name"], o["host"] or "-", r["cluster"], o["state"], share(o["used"]), size(o["size"]), share(o["availability"])] for r in rows for o in r["osds"]])
    p.table("Pools", ["Pool", "Cluster", "Used", "Data", "Still free", "Copies", "Growth a day"], [[x["name"], r["cluster"], share(x["used"]), size(x["stored"]), size(x["free"]), "%s, works with %s" % (x["size"], x["min"]) if x["size"] else "-", size(x["growth"])] for r in rows for x in r["pools"]])
    p.table_of_values(["Disk", "Node", "Cluster", "Up", "In use", "Used %", "Size bytes", "Delay ms", "Up in 30 days %"], [[o["name"], o["host"], r["cluster"], yes(o["up"]), yes(o["inside"]), o["used"], o["size"], o["latency"], o["availability"]] for r in rows for o in r["osds"]])


def storages(v):
    rows = [dict(v.store(x), growth=v.growth(x["id"]), kind="Storage (%s)" % x["data"].get("type", "")) for x in v.parts("storage")] + [dict(v.ds(x), growth=v.growth(x["id"]), kind="Datastore", nodes=[]) for x in v.parts("ds")]
    return sorted(rows, key=lambda r: -(r["used"] or 0))


@kind("virt-storage", "Storage capacity", "How full each storage and datastore is, and how fast it grows.", "archive", **NOW)
def storage(p):
    v = view(p)
    rows = storages(v)
    if not rows:
        return none_of(p, "No storage is known.")
    limit = p.r.s["virt_storage"]
    full = [r for r in rows if (r["used"] or 0) >= limit]
    p.headline = "Every storage has room." if not full else "%s %s more than %d%% full." % (times(len(full), "storage"), "are" if len(full) > 1 else "is", limit)
    for r in full[:10]:
        p.finding("problem" if r["used"] >= 95 else "attention", "%s (%s) is %s full." % (r["name"], r["cluster"], share(r["used"])), "Make room on %s, or make it larger." % r["name"])
    for r in rows:
        if r["status"] == "problem":
            p.finding("problem", "%s (%s): %s." % (r["name"], r["cluster"], r["state"]))
    p.chart("The fullest", {"shape": "bars", "unit": "%", "max": 100, "rows": [{"name": "%s (%s)" % (r["name"], ", ".join(r["nodes"]) if len(r["nodes"]) == 1 else r["cluster"]), "value": round(r["used"] or 0, 1), "text": "%s of %s" % (size(r["disk"]), size(r["maxdisk"]))} for r in rows[:15]]})
    p.table("All of them", ["Name", "Where", "Kind", "State", "Used", "Size", "Growth a day"], [[r["name"], "%s, %s" % (r["cluster"], r["nodes"][0]) if len(r["nodes"]) == 1 else r["cluster"], r["kind"], r["state"], share(r["used"]), size(r["maxdisk"]), size(r["growth"])] for r in rows])
    p.table_of_values(["Name", "Cluster or server", "Nodes", "Kind", "State", "Used %", "Used bytes", "Size bytes", "Growth bytes a day"], [[r["name"], r["cluster"], " ".join(r["nodes"]), r["kind"], r["state"], r["used"], r["disk"], r["maxdisk"], r["growth"]] for r in rows])
    p.cover("The growth is a straight line through the mean values of the last 30 days. It is an estimate.")


@kind("virt-backup", "Backup compliance", "Which guests are protected by a backup as their policy demands, and which are not.", "history", **NOW)
def compliance(p):
    v = view(p)
    d = v.protection({})
    if d.get("none"):
        return none_of(p, "No Proxmox Backup Server is connected.")
    c, rows = d["counts"], d["rows"]
    bad = [r for r in rows if r["health"] == "problem"]
    p.headline = "%s of the guests that need a backup have one that fits their policy." % share(d["share"]) if d["share"] is not None else "No guest needs a backup."
    p.figures(*[(protect.STATUS[k][0], str(c.get(k, 0))) for k in protect.ORDER])
    for k, text, todo in (("never", "%s without any backup", "Add these guests to a backup job in Proxmox VE, or choose the policy \"Excluded\" for them."), ("failed", "%s whose last backup failed", "Read the log of the failed backups, and start them again."),
                          ("bad", "%s with a damaged backup", "Make a new backup of these guests now, and check the disks of the backup server."), ("overdue", "%s whose last backup is too old", "Check whether the backup job still runs and still contains these guests."), ("unverified", "%s whose backups were not verified in time", "Add a verification job on the backup server.")):
        names = [r["name"] for r in rows if r["guard"] == k]
        if names:
            p.finding("attention" if k == "unverified" else "problem", "%s: %s%s." % (text % times(len(names), "guest"), ", ".join(names[:8]), " and %d more" % (len(names) - 8) if len(names) > 8 else ""), todo)
    if d["unsure"]:
        p.finding("attention", "For %s of backups it is not certain to which guest they belong." % times(len(d["unsure"]), "group"), "Say on the page Backup protection which guest they are of.")
    p.table("Not as their policy demands", ["Guest", "Number", "Cluster", "Policy", "State", "Why"], [[r["name"], r["vmid"], r["cluster"], r["policy_name"], r["label"], r["text"]] for r in rows if r["health"] in ("problem", "attention")])
    p.table("All guests", ["Guest", "Number", "Cluster", "Policy", "State", "Last backup", "Verified", "Datastore"], [[r["name"], r["vmid"], r["cluster"], r["policy_name"], r["label"], when(r["last"]), when(r["checked"]) if r["checked"] else "Never", "%s, %s" % (r["server"], r["store"]) if r["store"] else "-"] for r in rows], deep=False)
    p.table("The policies", ["Policy", "A backup may be", "Verified at least every"], [[x["name"], lasting(x["hours"] * 3600) + " old" if x["hours"] else "Not needed", times(x["verify"], "day") if x["verify"] else "Not wanted"] for x in d["policies"].values()])
    p.table_of_values(["Guest", "Number", "Kind", "Cluster", "Node", "Policy", "State", "Last backup", "Hours old", "Verification", "Verified on", "Backup server", "Datastore", "Namespace", "Why"], [[r["name"], r["vmid"], r["type"], r["cluster"], r["node"], r["policy_name"], r["label"], when(r["last"]) if r["last"] else "", round(r["age"] / 3600.0, 1) if r["age"] is not None else None, "" if r["verified"] is None else "Intact" if r["verified"] else "Damaged", when(r["checked"]) if r["checked"] else "", r["server"], r["store"], r["ns"], r["text"]] for r in rows])
    p.cover(protect.RESTORE, "Only backups on the connected Proxmox Backup Servers are known. Backups in other places are not counted.")
    if bad and not d["listed"]:
        p.cover("No backup server could be read completely lately.")


@kind("virt-failed", "Failed backup and verification jobs", "Every backup, verification, copy and cleanup that failed, with its message.", "attention", periods=WHEN, need=NEED, here=True)
def failed(p):
    v = view(p)
    rows = [t for t in failed_tasks(p, v) if t["service"].startswith("pbs-") or t["type"] == "vzdump"]
    jobs = [j for j in v.backups()["jobs"] if j["status"] in ("problem", "attention")]
    p.headline = "No job failed." if not rows else "%s failed." % times(len(rows), "job")
    for j in jobs:
        p.finding(j["status"], "%s on %s: %s." % (j["name"], j["cluster"], j["state"].rstrip(".")), j["help"] or None)
    for what, n in Counter((t["what"], t["cluster"]) for t in rows).most_common(5):
        if n >= 3:
            p.finding("attention", "%s on %s failed %d times." % (what + (n,)))
    if rows and not jobs:
        p.finding("attention", "The latest failure: %s, %s: %s" % (rows[0]["what"], when(rows[0]["start"]), rows[0]["text"]), "Read the log of the task on its server.")
    p.table("What failed", ["When", "Task", "Where", "Message"], [[when(t["start"]), t["what"], "%s, %s" % (t["cluster"], t["node"]) if t["node"] else t["cluster"], t["text"]] for t in rows[:150]], note="The latest 150 of %d." % len(rows) if len(rows) > 150 else None)
    p.table_of_values(["Began", "Task", "Cluster or server", "Node", "By", "Seconds", "Message"], [[when(t["start"]), t["what"], t["cluster"], t["node"], "" if p.hide else t["user"], t["seconds"], t["text"]] for t in rows])
    p.cover("Tasks are kept for %d days." % p.r.s["virt_tasks"])


def availability(p):
    """[(incident root, name, kind, number of incidents, seconds down)], the worst first, and all incidents."""
    cases = [c for c in p.cases(0) if c["root"].partition(":")[0] in VIRTUAL]
    groups = {}
    for c in cases:
        groups.setdefault(c["root"], []).append(c)
    rows = [(root, g[0]["name"], root.partition(":")[0], len(g), length(join([(max(c["start"], p.span.start), min(c["end"] or p.span.until, p.span.until)) for c in g]))) for root, g in groups.items()]
    return sorted(rows, key=lambda r: -r[4]), cases


KINDS = {"vcluster": "Cluster", "vnode": "Node", "vguest": "Guest", "vstore": "Storage", "vceph": "Ceph", "vbackup": "Backup server"}


@kind("virt-uptime", "Virtualization availability", "How long nodes, guests, storage and backup servers were not available.", "pulse", periods=WHEN, need=NEED, here=True)
def uptime(p):
    view(p)
    rows, cases = availability(p)
    d = numbers(p)
    watched = [t for t in (d or {"targets": []})["targets"] if t["kind"] in VIRTUAL]
    same = Counter((t["kind"], t["name"]) for t in watched)
    up = {k: percent(t["uptime"]) for t in watched for k in [(t["kind"], t["name"])] if same[k] == 1 and t["uptime"] is not None}          # two guests may have the same name
    if not watched and not cases:
        none_of(p, "Nothing of the virtualization was watched in this period.")
        return coverage(p, d)
    known = [t for t in watched if t["uptime"] is not None]
    mean = sum(t["uptime"] for t in known) / len(known) if known else None
    p.headline = "Everything was available the whole time." if not rows else "%s, %s was the longest unavailable." % (times(len(cases), "failure"), rows[0][1])
    p.figures(("Available", percent(mean) if mean is not None else None, "average of %s" % times(len(known), "part")), ("Failures", str(len(cases))), ("Something was down for", lasting(p.together(cases))))
    p.judge(cases, 5)
    p.table("Not always available", ["What", "Kind", "Failures", "Down for", "Available"], [[n, KINDS[k], c, lasting(t), up.get((k, n), "-")] for _, n, k, c, t in rows[:60]])
    p.case_table(cases)
    p.table_of_values(["What", "Kind", "Failures", "Seconds down", "Available"], [[n, KINDS[k], c, round(t), up.get((k, n), "")] for _, n, k, c, t in rows])
    p.cover("Guests that were stopped by somebody, moves that were ordered, and maintenance do not count as failures.")
    coverage(p, d)


SPAN = {"30d": 30, "90d": 90, "7d": 7}
SAID = {"reached": "Already reached", "few": "Not enough data", "calm": "Not within three years", "scattered": "The values go up and down too much"}


def outlook(r):
    return SAID.get(r["state"]) or "In about %s%s" % (times(r["days"], "day"), "" if r["fit"] >= 0.8 else " (rough)")


@kind("virt-capacity", "Capacity planning", "When memory and storage get tight, and whether all guests still fit when a node fails.", "gauge", periods=("30d", "90d", "7d"), need=NEED, here=True)
def capacity(p):
    v = view(p)
    d = virtplan.look(v, p.span.key)
    soon = [r for r in d["rows"] if r["state"] == "reached" or r["state"] == "enough" and r["days"] <= 90]
    p.headline = "No limit is expected to be reached within 90 days." if not soon else "%s reached or will probably be reached within 90 days." % ("%d limits are" % len(soon) if len(soon) > 1 else "One limit is")
    for r in soon[:10]:
        p.finding("problem" if r["state"] == "reached" and (r["now"] or 0) >= 95 else "attention", "%s %s (%s): %s." % (r["kind"], r["name"], r["cluster"], outlook(r).lower()), "Plan more room for %s." % r["name"])
    for f in d["failure"]:
        if not f["fits"]:
            p.finding("problem", "If %s fails, the guests of %s do not fit on the other nodes. %s of memory are missing." % (f["node"], f["cluster"], size(f["missing"])), "Add memory to %s, or decide which guests stay off." % f["cluster"])
        elif f["status"] == "attention":
            p.finding("attention", "If %s fails, the memory of %s is %s full." % (f["node"], f["cluster"], share(f["after"])))
        if not f["quorum"]:
            p.finding("attention", "If %s fails, the rest of %s has no majority." % (f["node"], f["cluster"]), "Add a third vote, for example a QDevice.")
    p.table("If the largest node fails", ["Cluster", "Node", "Memory now", "Memory then", "Processor then", "Keep free", "All guests fit"], [[f["cluster"], f["node"], share(f["memory"]), share(f["after"]), share(f["cpu_after"]), size(f["reserve"]), yes(f["fits"])] for f in d["failure"]], first=True)
    p.table("When limits are reached (estimates)", ["What", "Kind", "Where", "Now", "Limit", "Reached"], [[r["name"], r["kind"], r["cluster"], share(r["now"]), share(r["limit"]), outlook(r)] for r in d["rows"]])
    for key, title in (("large", "Guests that may have too much"), ("small", "Guests that may have too little")):
        p.table(title, ["Guest", "Cluster", "Threads", "Processor (mean, highest)", "Memory", "Memory used (mean, highest)", "What stands out"], [[g["name"], g["cluster"], g["cores"], "%s, %s" % (share(g["cpu"]), share(g["cpu_top"])), size(g["maxmem"]), "%s, %s" % (share(g["memory"]), share(g["memory_top"])), g["text"]] for g in d["guests"][key]])
    p.table_of_values(["What", "Kind", "Where", "Now %", "Limit %", "State", "Days until the limit", "Growth in points a day", "Fit of the line", "Days with values"], [[r["name"], r["kind"], r["cluster"], r["now"], r["limit"], r["state"], r["days"], r["day"] and round(r["day"], 4), r["fit"], r["count"]] for r in d["rows"]])
    p.cover(*d["assumptions"])


def before(p):
    """The time of the same length directly before."""
    s = p.span
    return Span(s.key, s.start - (s.end - s.start), s.start, p.now, "time", "")


def infrastructure(p, words):
    """What the weekly and the monthly report have in common."""
    v = view(p)
    rows, cases = availability(p)
    everything, d = p.cases(0), v.protection({})
    clusters_, n = pve(v), [v.node(x) for x in v.parts("node")]
    events, jobs = happened(p, v, ("moved", "recovered", "ha-error", "node-off", "quorum-lost", "osd-down", "ceph")), failed_tasks(p, v)
    now, own = p.span, len(everything)
    p.span = before(p)
    earlier = len(p.cases(0))
    p.span = now
    bad = [c for c in clusters_ if c["status"] == "problem"]
    p.headline = "The infrastructure worked without an outage this %s." % words if not everything else "%s this %s, compared with %d in the %s before." % (times(own, "outage"), words, earlier, words)
    if bad:
        p.say("%s needs attention now." % " and ".join(c["name"] for c in bad))
    store = max(storages(v), key=lambda r: r["used"] or 0, default=None)
    p.figures(("Outages", str(own), "%d in the time before" % earlier), ("Down for", lasting(p.together(everything)) if everything else "-"), ("Nodes online now", "%d of %d" % (sum(x["status"] != "problem" for x in n), len(n))), ("Protected by a backup", share(d["share"]) if d.get("share") is not None else None), ("Failed tasks", str(len(jobs))), ("Fullest storage", share(store["used"]) if store else None, store["name"] if store else ""))
    p.judge(everything, 4)
    for c in bad:
        p.finding("problem", "%s: %s." % (c["name"], c["state"]))
    for c in v.ceph({})["rows"]:
        if c["health"] != "HEALTH_OK":
            p.finding("problem" if c["health"] == "HEALTH_ERR" else "attention", "Ceph of %s: %s." % (c["cluster"], ", ".join(x["title"] for x in c["checks"]) or c["state"]))
    if not d.get("none"):
        n = sum(d["counts"].get(k, 0) for k in ("never", "failed", "bad", "overdue"))
        if n:
            p.finding("attention", "%s without a good backup." % times(n, "guest"), "Read the report about backup compliance.")
    if store and (store["used"] or 0) >= p.r.s["virt_storage"]:
        p.finding("attention", "%s (%s) is %s full." % (store["name"], store["cluster"], share(store["used"])), "Make room on %s, or make it larger." % store["name"])
    p.table("Clusters", ["Cluster", "State now", "Nodes", "Processor", "Memory", "Storage", "Guests running"], [[r["name"], r["state"], "%s of %s" % (r["online"], r["nodes"]), share(r["cpu"]), share(r["memory"]), share(r["storage"]), r["running"]] for r in clusters_], first=True)
    p.case_table(everything, most=15)
    p.cover("Outages are those of the period. The state of clusters, storage and backups is that of the moment when the report was made.")
    return v, rows, cases, events, jobs


@kind("virt-week", "Weekly infrastructure summary", "One page a week for whoever is responsible: outages, clusters, storage and backups.", "calendar", periods=("last-week", "week", "7d"), need=NEED, here=True, csv=False)
def week(p):
    v, _, _, events, _ = infrastructure(p, "week")
    loud = [e for e in events if e["expected"] == 0]
    event_table(p, "What the clusters did without an order", loud, 15)


@kind("virt-month", "Monthly virtualization health", "Once a month: availability, load, High Availability, storage, backups and what to plan for.", "heart", periods=("last-month", "month", "30d"), need=NEED, here=True)
def month(p):
    v, rows, cases, events, jobs = infrastructure(p, "month")
    cpu, memory = means(p, v, "cpu"), means(p, v, "memory")
    n = [v.node(x) for x in v.parts("node")]
    p.table("Load of the nodes", ["Node", "Cluster", "Processor (mean, highest)", "Memory (mean, highest)"], [[x["name"], x["cluster"]] + ["%s, %s" % (share(q[x["id"]][0]), share(q[x["id"]][1])) if x["id"] in q else "-" for q in (cpu, memory)] for x in n])
    p.table("Not always available", ["What", "Kind", "Failures", "Down for"], [[a, KINDS[k], c, lasting(t)] for _, a, k, c, t in rows[:20]])
    event_table(p, "Moves, recoveries and failures", [e for e in events if e["expected"] == 0], 25)
    plan = virtplan.look(v, "30d")
    p.table("What to plan for (estimates)", ["What", "Kind", "Where", "Now", "Limit is reached"], [[r["name"], r["kind"], r["cluster"], share(r["now"]), outlook(r)] for r in plan["rows"] if r["state"] in ("reached", "enough")][:15])
    count = Counter(t["what"] for t in jobs)
    p.table("Failed tasks", ["Task", "How often"], [[k, c] for k, c in count.most_common(15)])
    p.table_of_values(["Node", "Cluster", "Processor mean %", "Memory mean %"], [[x["name"], x["cluster"]] + [round(q[x["id"]][0], 2) if x["id"] in q else None for q in (cpu, memory)] for x in n])
    p.cover("Forecasts are straight lines through the values of the past. They are estimates.")
