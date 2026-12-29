"""Proxmox VE: clusters, nodes, virtual machines, containers, storage, High Availability and Ceph, read through its API.

One round asks for what changes all the time. What changes rarely (the configuration of guests, snapshots, disks of the
nodes) is read in turns, so that a big cluster is never asked hundreds of things at once. See virtual.py.
"""
import json
import re
import time

from . import cephread, virtevents
from .virtual import ACCESS, Virtual, exact, number, record, rows, text
from .virtstore import DAY

RIGHTS = {"Sys.Audit": "Without it, the state of the nodes, High Availability, Ceph and most tasks cannot be read.",
          "VM.Audit": "Without it, virtual machines and containers cannot be seen.",
          "Datastore.Audit": "Without it, storage cannot be seen."}
AGENT = ("VM.GuestAgent.Audit", "VM.Monitor")
READING = ("Sys.Audit", "VM.Audit", "Datastore.Audit", "SDN.Audit", "Pool.Audit", "Mapping.Audit", "VM.GuestAgent.Audit", "Sys.Syslog")
WATCH = [("auto", "Those that start with their node, and those under High Availability"), ("all", "Every guest that was running"), ("none", "No guest")]
OS = {"l26": "Linux", "l24": "Linux (2.4)", "win11": "Windows 11 / Server 2022 or newer", "win10": "Windows 10 / Server 2016 or 2019", "win8": "Windows 8 / Server 2012", "win7": "Windows 7 / Server 2008 R2", "wvista": "Windows Vista", "w2k8": "Windows Server 2008",
      "wxp": "Windows XP", "w2k": "Windows 2000", "w2k3": "Windows Server 2003", "solaris": "Solaris", "other": "Other"}
MAC = re.compile(r"\b((?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2})\b")
DISK = re.compile(r"^(?:scsi|sata|ide|virtio|efidisk|tpmstate|mp|unused)\d+$|^rootfs$")
SECONDS_FOR_DETAILS, GUESTS_PER_ROUND = 40, 120
GONE_TASKS, TASK_DAYS = 500, 7


def options(v):
    """{"": first, key: value} of a line such as "virtio=AA:BB:..,bridge=vmbr0,tag=20"."""
    out = {}
    for n, p in enumerate(str(v or "").split(",")):
        k, eq, value = p.partition("=")
        out[k.strip() if eq else "" if not n else k.strip()] = value.strip() if eq else p.strip()
    return out


def size_of(v):
    m = re.match(r"^(\d+(?:\.\d+)?)([KMGT]?)$", str(v or ""))
    return int(float(m.group(1)) * 1024 ** " KMGT".index(m.group(2) or " ")) if m else None


def share(a, b):
    return round(100.0 * a / b, 2) if isinstance(a, (int, float)) and isinstance(b, (int, float)) and b > 0 else None


def config(kind, c):
    """What NetMedic keeps of the configuration of a guest. Never passwords, keys or notes."""
    nics, disks = [], []
    for key in sorted(c):
        v = c[key]
        if re.match(r"^net\d+$", key):
            o, mac = options(v), MAC.search(str(v))
            vlan = number(o.get("tag"))
            nics.append({"key": key, "mac": mac.group(1).lower() if mac else "", "bridge": text(o.get("bridge"), 40), "vlan": vlan if isinstance(vlan, int) else None, "trunks": text(o.get("trunks"), 60), "name": text(o.get("name"), 40),
                         "model": "" if kind == "lxc" else text(str(v).split("=")[0], 20), "off": o.get("link_down") == "1", "ip": text(o.get("ip"), 60) if kind == "lxc" else ""})
        elif DISK.match(key):
            o = options(v)
            volume = o.get("file") or o.get("volume") or o.get("") or ""
            if o.get("media") == "cdrom" or volume in ("none", "cdrom"):
                continue
            disks.append({"key": key, "storage": text(volume.split(":")[0], 60) if ":" in volume else "", "volume": text(volume.split(":")[-1], 120), "size": size_of(o.get("size")), "backup": o.get("backup") != "0", "unused": key.startswith("unused"), "path": text(o.get("mp"), 80)})
    smbios, meta, start = options(c.get("smbios1")), options(c.get("meta")), options(c.get("startup"))
    agent = options(c.get("agent"))
    os_ = text(c.get("ostype"), 30)
    return {"nics": nics[:32], "disks": disks[:64], "os": OS.get(os_, os_.capitalize()), "onboot": str(c.get("onboot", "0")) == "1", "order": text(start.get("order") or start.get(""), 10), "agent": kind == "qemu" and "1" in (agent.get(""), agent.get("enabled")),
            "uuid": text(smbios.get("uuid"), 40).lower(), "made": number(meta.get("ctime")), "cores": number(c.get("cores")), "sockets": number(c.get("sockets")), "cputype": text(options(c.get("cpu")).get("") or options(c.get("cpu")).get("cputype"), 40), "balloon": number(c.get("balloon")),
            "hostname": text(c.get("hostname"), 100), "protected": str(c.get("protection", "0")) == "1", "privileged": kind == "lxc" and str(c.get("unprivileged", "0")) != "1"}


def another(old, new):
    """Is this another guest that got the number of one that was deleted? Only if every sign says so."""
    if old.get("uuid") and new.get("uuid"):
        if old["uuid"] == new["uuid"]:
            return False
    elif old.get("hostname") == new.get("hostname"):
        return False
    a, b = ({n["mac"] for n in x.get("nics", []) if n["mac"]} for x in (old, new))
    return bool(a or b) and not a & b


class Pve(Virtual):
    kind, scheme, port, sort = "pve", "PVEAPIToken", 8006, "Proxmox VE"
    groups = [("read", "Connection", "One cluster, or one server without a cluster. NetMedic only reads."), ("how", "What is read, and how often", ""), ("watch", "What is watched", "")]
    fields = [tuple(f[:5]) + ({"urls": "One address for each node, each in a line of its own, for example https://192.0.2.11:8006. If one does not answer, NetMedic uses the next one. One is enough, but then NetMedic is blind while that node is down.",
                              "ca": "Only if the servers do not have a certificate of a public authority. Proxmox makes its own: paste the content of /etc/pve/pve-root-ca.pem, which the page \"Datacenter > (node) > Certificates\" also shows."}.get(f[1], f[5]), f[6]) for f in ACCESS] + [
        ("how", "every", "number", 2, "Read the state every (minutes)", "", (1, 60)),
        ("how", "details", "number", 30, "Read configurations, snapshots and disks every (minutes)", "In turns, so that a big cluster is not asked for everything at once.", (5, 1440)),
        ("how", "agent", "flag", True, "Ask the QEMU Guest Agent for addresses and the operating system", "Only for guests in which the agent is turned on. It only reads.", None),
        ("watch", "watch", "choice", "auto", "Guests that may not stop on their own", "NetMedic opens an incident when such a guest stops and nobody ordered it in Proxmox. A shutdown from inside the guest looks the same.", WATCH),
        ("watch", "incidents", "flag", True, "Open incidents for this cluster", "Without it, everything is shown, but nothing sends a message. Useful for a test cluster.", None)]

    def token(self, s):
        return "%s=%s=%s" % (self.scheme, s["user"], s["secret"])

    def try_more(self, s, say):
        self.rights(s, say, RIGHTS, lambda p: p in READING)
        got = record(self.ask("/access/permissions", s=s, needed=False))
        if s["agent"] and not any(a in record(p) for p in got.values() for a in AGENT):
            say(None, "The right VM.GuestAgent.Audit (VM.Monitor before Proxmox VE 9) is missing. Addresses inside of virtual machines stay unknown.")
        found = rows(self.ask("/cluster/resources", s=s))
        n = {k: sum(x.get("type") == k for x in found) for k in ("node", "qemu", "lxc", "storage")}
        say(True if n["node"] else None, "It sees %d node%s, %d virtual machine%s, %d container%s and %d storage entries." % (n["node"], "s"[:n["node"] != 1], n["qemu"], "s"[:n["qemu"] != 1], n["lxc"], "s"[:n["lxc"] != 1], n["storage"]))
        for x in self.links.virtual.all("pve"):
            if x is not self and x.on and set(self.addresses(s)) & set(x.addresses()):
                say(None, "%s uses the same address. Every cluster needs only one connection." % x.title)

    # --- one round

    def round(self, now):
        self.lost, db = 0, self.store
        if len(self.hidden) > 40:
            self.hidden = []
        version, status, found = record(self.ask("/version")), rows(self.ask("/cluster/status", needed=False)), rows(self.ask("/cluster/resources"))
        head = next((x for x in status if x.get("type") == "cluster"), None)
        members = {text(x.get("name"), 100): x for x in status if x.get("type") == "node"}
        nodes = {text(x.get("node"), 100): x for x in found if x.get("type") == "node"}
        names = sorted(set(members) | set(nodes))
        name = text(head.get("name"), 100) if head else (names[0] if names else self.set["label"])
        self.same_system(name, names, now)
        old = {k: {p["ref"]: p for p in db.parts(k, self.name)} for k in ("cluster", "node", "guest", "storage", "ha", "osd", "pool", "ceph")}
        last = record(old["cluster"].get("cluster", {}).get("live"))
        since = last.get("time")
        gap = now - since if since and 0 < now - since < 3600 else None

        ha = self.high_availability(now)
        node_rows = self.nodes(names, members, nodes, ha, old["node"], now)
        guest_rows = self.guests(found, ha, old["guest"], gap, now)
        store_rows = self.storage(found)
        ceph = cephread.read(self, [n for n in names if node_rows[n][2]["status"] == "online"], old, now)
        tasks = self.tasks(names, node_rows, last, now)

        online = sum(r[2]["status"] == "online" for r in node_rows.values())
        guests = [r for r in guest_rows.values() if not r[1]["template"]]
        up = [r[2] for r in node_rows.values() if r[2]["status"] == "online"]
        add = lambda k: sum(x.get(k) or 0 for x in up)          # noqa: E731
        cores = add("maxcpu")
        shared = [r[2] for r in store_rows.values() if r[2]["status"] == "available"]
        live = {"time": now, "quorate": None if not head else bool(number(head.get("quorate"), 0)), "online": online, "total": len(names), "maxcpu": cores, "cpu": share(sum((x.get("cpu") or 0) / 100.0 * (x.get("maxcpu") or 0) for x in up), cores), "mem": add("mem"), "maxmem": add("maxmem"),
                "running": sum(r[2]["status"] == "running" for r in guests), "stopped": sum(r[2]["status"] == "stopped" for r in guests), "vms": sum(r[1]["type"] == "qemu" for r in guests), "lxcs": sum(r[1]["type"] == "lxc" for r in guests),
                "disk": sum(x["disk"] or 0 for x in shared), "maxdisk": sum(x["maxdisk"] or 0 for x in shared), "ha": len(ha["services"]), "manager": ha["manager"], "tasks_since": tasks["since"]}
        live["memory"] = share(live["mem"], live["maxmem"])
        data = {"standalone": head is None, "names": names, "version": text(version.get("version"), 30), "ceph": bool(ceph), "versions": sorted({r[1].get("version") or "" for r in node_rows.values()} - {""}), "kernels": sorted({r[1].get("kernel") or "" for r in node_rows.values()} - {""}),
                "rules": ha["rules"], "jobs": last_or(self.jobs(), record(old["cluster"].get("cluster", {}).get("data")).get("jobs")), "targets": last_or(self.targets(), record(old["cluster"].get("cluster", {}).get("data")).get("targets"))}

        virtevents.compare(self, old, {"cluster": live, "node": node_rows, "guest": guest_rows, "ha": ha["services"], "osd": ceph.get("osd", {}), "ceph": ceph.get("ceph", {})}, tasks, now, first=since is None)
        ids = {}
        for kind, got, complete in [("cluster", {"cluster": (name, data, live)}, True), ("node", node_rows, True), ("guest", guest_rows, True), ("storage", store_rows, True),
                                    ("ha", ha["services"], ha["known"])] + [(k, ceph.get(k, {}), bool(ceph) or bool(up)) for k in ("ceph", "osd", "pool")]:
            ids[kind], _, _ = db.keep(self.name, kind, got, now, complete)
        self.measure(ids, live, node_rows, guest_rows, store_rows, ceph, now)
        virtevents.tell(self, now)
        self.more(now)
        self.links.virtual.changed(self, now)
        return {"version": data["version"], "nodes": len(names), "guests": len(guests), "hidden": self.hidden[:10]}

    def nodes(self, names, members, found, ha, old, now):
        out = {}
        for n in names:
            m, x, before = members.get(n, {}), found.get(n, {}), old.get(n)
            up = number(m.get("online"), 0) if m else x.get("status") == "online"
            data, live = dict(before["data"]) if before else {}, {}
            data["ip"] = text(m.get("ip"), 60) or data.get("ip", "")
            live = {"status": "online" if up else "offline", "uptime": number(x.get("uptime")), "maxcpu": number(x.get("maxcpu")), "cpu": pct(x.get("cpu")), "mem": number(x.get("mem")), "maxmem": number(x.get("maxmem")), "disk": number(x.get("disk")), "maxdisk": number(x.get("maxdisk")),
                    "ha": ha["nodes"].get(n, {}), "maintenance": ha["nodes"].get(n, {}).get("mode") == "maintenance", "level": text(x.get("level") or m.get("level"), 5)}
            s = record(self.maybe("/nodes/%s/status" % self.part_of(n))) if up else {}
            if s:
                cpu, mem, swap, root, load = (record(s.get(k)) for k in ("cpuinfo", "memory", "swap", "rootfs", "loadavg"))
                load = [number(v) for v in s["loadavg"][:3]] if isinstance(s.get("loadavg"), list) else []
                live.update(cpu=pct(s.get("cpu")) if s.get("cpu") is not None else live["cpu"], wait=pct(s.get("wait")), load=load, mem=number(mem.get("used"), live["mem"]), maxmem=number(mem.get("total"), live["maxmem"]), swap=number(swap.get("used")), maxswap=number(swap.get("total")),
                            disk=number(root.get("used"), live["disk"]), maxdisk=number(root.get("total"), live["maxdisk"]), uptime=number(s.get("uptime"), live["uptime"]), ksm=number(record(s.get("ksm")).get("shared")))
                kernel = text(record(s.get("current-kernel")).get("release") or (re.search(r"\d+\.\d+\S*", str(s.get("kversion"))) or [""])[0], 60)
                if kernel != data.get("kernel"):
                    data.pop("newer", None)
                data.update(version=text(s.get("pveversion"), 60).split("/")[1] if str(s.get("pveversion")).count("/") else text(s.get("pveversion"), 60), kernel=kernel, model=text(cpu.get("model"), 100), cores=number(cpu.get("cores")), sockets=number(cpu.get("sockets")), threads=number(cpu.get("cpus")))
            live["memory"] = share(live["mem"], live["maxmem"])
            live["root"] = share(live["disk"], live["maxdisk"])
            if up and live["uptime"] is None and before:
                live["uptime"] = before["live"].get("uptime")
            out[n] = (n, data, live)
        return out

    def guests(self, found, ha, old, gap, now):
        out = {}
        for x in found:
            kind, vmid = x.get("type"), number(x.get("vmid"))
            if kind not in ("qemu", "lxc") or not isinstance(vmid, int):
                continue
            ref = "%s/%d" % (kind, vmid)
            before = old.get(ref)
            data, was = dict(before["data"]) if before else {}, before["live"] if before else {}
            node, sid = text(x.get("node"), 100), "%s:%d" % ("vm" if kind == "qemu" else "ct", vmid)
            tags = sorted({text(t, 40) for t in re.split(r"[;, ]+", str(x.get("tags") or "")) if t})[:30]
            if data.get("node") and data["node"] != node:
                data.update(before_node=data["node"], moved=now)
            data.update(vmid=vmid, type=kind, node=node, template=bool(number(x.get("template"), 0)), ha=sid if sid in ha["services"] or not ha["known"] and data.get("ha") else "")
            if x.get("name") or not before:                # of a guest on a node that does not answer, Proxmox only knows the number
                data.update(maxcpu=number(x.get("maxcpu")), maxmem=number(x.get("maxmem")), maxdisk=number(x.get("maxdisk")), tags=tags, pool=text(x.get("pool"), 60))
            state = text(x.get("status"), 20) or "unknown"
            live = {"status": state, "cpu": pct(x.get("cpu")), "mem": number(x.get("mem")), "disk": number(x.get("disk")), "uptime": number(x.get("uptime")), "lock": text(x.get("lock"), 30), "hastate": text(x.get("hastate"), 30),
                    "counters": [number(x.get(k)) for k in ("netin", "netout", "diskread", "diskwrite")], "wanted": True if state == "running" else was.get("wanted", False), "agent": was.get("agent"), "since": was.get("since", now) if was.get("status") == state else now}
            live["memory"] = share(live["mem"], data["maxmem"]) if state == "running" else None
            for k, a, b in zip(("netin", "netout", "read", "write"), live["counters"], was.get("counters") or [None] * 4):
                live[k] = round((a - b) / gap, 1) if gap and a is not None and b is not None and a >= b and state == "running" == was.get("status") and data.get("moved") != now else None
            out[ref] = (text(x.get("name"), 120) or before and before["name"] or "%s %d" % ("VM" if kind == "qemu" else "CT", vmid), data, live)
        return out

    def storage(self, found):
        out = {}
        for x in found:
            if x.get("type") != "storage" or not x.get("storage"):
                continue
            name, node, shared = text(x["storage"], 100), text(x.get("node"), 100), bool(number(x.get("shared"), 0))
            ref, state = name if shared else "%s/%s" % (node, name), text(x.get("status"), 20) or "unknown"
            used, total = number(x.get("disk")), number(x.get("maxdisk"))
            if ref in out:
                _, data, live = out[ref]
                data["nodes"].append(node)
                live["states"][node] = state
                if live["status"] != "available" and state == "available":
                    live.update(status=state, disk=used, maxdisk=total)
            else:
                out[ref] = (name, {"node": "" if shared else node, "nodes": [node], "shared": shared, "type": text(x.get("plugintype"), 30), "content": sorted(text(x.get("content"), 200).split(","))}, {"status": state, "states": {node: state}, "disk": used, "maxdisk": total})
        for _, data, live in out.values():
            data["nodes"].sort()
            live["used"] = share(live["disk"], live["maxdisk"])
        return out

    # --- High Availability

    def high_availability(self, now):
        """{"known", "services": {sid: (name, data, live)}, "nodes": {node: {...}}, "manager": {...}, "rules": [...]}"""
        got, told = self.maybe("/cluster/ha/status/current"), record(self.maybe("/cluster/ha/status/manager_status"))
        out = {"known": got is not None, "services": {}, "nodes": {}, "manager": {}, "rules": []}
        manager = record(told.get("manager_status"))
        for x in rows(got):
            if x.get("type") == "service" and x.get("sid"):
                sid = text(x["sid"], 60)
                out["services"][sid] = (sid, {"node": text(x.get("node"), 100), "group": text(x.get("group"), 100), "restart": number(x.get("max_restart")), "relocate": number(x.get("max_relocate")), "wanted": text(x.get("request_state"), 30)},
                                        {"state": text(x.get("state"), 30), "crm": text(x.get("crm_state"), 30), "status": text(x.get("status"), 200)})
            elif x.get("type") == "master":
                out["manager"].update(node=text(x.get("node"), 100), time=number(x.get("timestamp")), status=text(x.get("status"), 200))
            elif x.get("type") == "lrm":
                asked = bool(number(x.get("maintenance-requested"), 0))
                out["nodes"][text(x.get("node"), 100)] = {"time": number(x.get("timestamp")), "status": text(x.get("status"), 200), "mode": "maintenance" if asked or "maintenance" in str(x.get("status")) else "", "asked": asked}
        for n, state in record(manager.get("node_status")).items():
            mine = out["nodes"].setdefault(text(n, 100), {"time": None, "status": "", "mode": ""})
            mine["state"] = text(state, 30)
            if state == "maintenance":
                mine["mode"] = "maintenance"
        if got is not None and out["services"]:
            for x in rows(self.maybe("/cluster/ha/groups")):
                out["rules"].append({"kind": "group", "name": text(x.get("group"), 100), "text": "Nodes: %s%s%s" % (text(x.get("nodes"), 300), ", only these" if number(x.get("restricted"), 0) else "", ", without going back" if number(x.get("nofailback"), 0) else "")})
            for x in rows(self.maybe("/cluster/ha/rules")):
                words = "%s: %s" % ("Nodes" if x.get("type") == "node-affinity" else {"positive": "Keep together", "negative": "Keep apart"}.get(x.get("affinity"), "Guests"), text(x.get("nodes") if x.get("type") == "node-affinity" else x.get("resources"), 300))
                out["rules"].append({"kind": text(x.get("type"), 40), "name": text(x.get("rule"), 100), "text": words, "for": text(x.get("resources"), 400), "off": bool(number(x.get("disable"), 0))})
            out["rules"] = out["rules"][:200]
        return out

    # --- tasks and jobs

    def tasks(self, names, nodes, last, now):
        """Store the tasks that are new or have ended. {"new": [...], "since": the time from which to ask next}"""
        db, since = self.store, last.get("tasks_since") or now - TASK_DAYS * DAY
        got = {}
        for x in rows(self.maybe("/cluster/tasks")):
            got[exact(x.get("upid"))] = x
        for n in names:
            if nodes[n][2]["status"] == "online":
                for source in ("active", "archive"):
                    q = {"source": source, "limit": GONE_TASKS}
                    if source == "archive":
                        q["since"] = from_when(db, self.name, since, now)
                    for x in rows(self.maybe("/nodes/%s/tasks" % self.part_of(n), q)):
                        got[exact(x.get("upid"))] = x
        return {"new": keep_tasks(db, self.name, got, now), "since": now}

    def jobs(self):
        got = self.maybe("/cluster/backup")
        return None if got is None else [{"id": text(x.get("id"), 60), "on": str(x.get("enabled", "1")) != "0", "schedule": text(x.get("schedule") or x.get("starttime"), 60), "storage": text(x.get("storage"), 60), "all": bool(number(x.get("all"), 0)), "vmids": text(x.get("vmid"), 1000),
                                          "not": text(x.get("exclude"), 1000), "pool": text(x.get("pool"), 60), "node": text(x.get("node"), 60), "comment": text(x.get("comment"), 100), "next": number(x.get("next-run"))} for x in rows(got)][:200]

    def targets(self):
        """The backup servers that this cluster uses: this tells which backups belong to it."""
        got = self.maybe("/storage", {"type": "pbs"})
        return None if got is None else [{"storage": text(x.get("storage"), 60), "server": text(x.get("server"), 200).lower(), "store": text(x.get("datastore"), 60), "ns": text(x.get("namespace"), 250), "off": bool(number(x.get("disable"), 0))} for x in rows(got) if x.get("type") == "pbs"][:50]

    # --- values over time

    def measure(self, ids, cluster, nodes, guests, storage, ceph, now):
        v, c = {}, ids["cluster"]["cluster"]
        v.update({(c, "cpu"): cluster["cpu"], (c, "memory"): cluster["memory"], (c, "running"): cluster["running"], (c, "storage"): share(cluster["disk"], cluster["maxdisk"]), (c, "disk"): cluster["disk"], (c, "mem"): cluster["mem"]})
        for ref, (_, _, x) in nodes.items():
            if x["status"] == "online":
                v.update({(ids["node"][ref], k): x.get(k) for k in ("cpu", "memory", "wait", "root", "mem")})
                v[(ids["node"][ref], "load")] = (x.get("load") or [None])[0]
            v[(ids["node"][ref], "up")] = 100.0 if x["status"] == "online" else 0.0
        for ref, (_, d, x) in guests.items():
            if x["status"] == "running" and not d["template"]:
                v.update({(ids["guest"][ref], k): x.get(k) for k in ("cpu", "memory", "netin", "netout", "read", "write")})
            if not d["template"] and x["status"] != "unknown":
                v[(ids["guest"][ref], "up")] = 100.0 if x["status"] == "running" else 0.0
        for ref, (_, _, x) in storage.items():
            if x["status"] == "available":
                v.update({(ids["storage"][ref], "used"): x["used"], (ids["storage"][ref], "disk"): x["disk"]})
        for kind in ("ceph", "osd", "pool"):
            for ref, (_, _, x) in ceph.get(kind, {}).items():
                v.update({(ids[kind][ref], k): x.get(k) for k in cephread.MEASURED[kind]})
        self.store.measure(v, now)

    # --- what changes rarely, in turns

    def more(self, now):
        begun, db, wait = time.monotonic(), self.store, self.set["details"] * 60
        for p in db.parts("node", self.name):
            if p["live"].get("status") == "online" and now - (p["data"].get("read") or 0) >= wait:
                self.node_details(p, now)
            if time.monotonic() - begun > SECONDS_FOR_DETAILS or self.lost > 3:
                return
        due = [p for p in db.parts("guest", self.name) if now - (p["data"].get("read") or 0) >= wait]
        up = {p["ref"] for p in db.parts("node", self.name) if p["live"].get("status") == "online"}
        due.sort(key=lambda p: p["data"].get("read") or 0)
        for p in due[:GUESTS_PER_ROUND]:
            if p["data"]["node"] in up:
                self.guest_details(p, now)
            if time.monotonic() - begun > SECONDS_FOR_DETAILS or self.lost > 3:
                return

    def node_details(self, p, now):
        at, d = "/nodes/%s" % self.part_of(p["ref"]), dict(p["data"], read=now)
        got = self.maybe(at + "/network")
        if got is not None:
            d["networks"] = [{"name": text(x.get("iface"), 40), "type": text(x.get("type"), 30), "ports": text(x.get("bridge_ports") or x.get("slaves") or x.get("ovs_ports"), 200).split(), "address": text(x.get("cidr") or x.get("address"), 60), "vlan": number(x.get("vlan-id")), "over": text(x.get("vlan-raw-device"), 40),
                              "aware": bool(number(x.get("bridge_vlan_aware"), 0)), "active": bool(number(x.get("active"), 0))} for x in rows(got)][:100]
        got = self.maybe(at + "/disks/list")
        if got is not None:
            d["disks"] = [{"path": text(x.get("devpath"), 60), "model": text(x.get("model"), 80), "serial": text(x.get("serial"), 60), "size": number(x.get("size")), "health": text(x.get("health"), 30), "wear": number(x.get("wearout")), "used": text(x.get("used"), 40), "type": text(x.get("type"), 20),
                           "osds": [int(number(n)) for n in (x.get("osdid-list") or []) if number(n) is not None]} for x in rows(got)][:200]
        got = self.maybe(at + "/apt/versions")
        if got is not None:
            d["newer"] = newer_kernel(rows(got), d.get("kernel"))
        self.store.write(("UPDATE part SET data = ? WHERE id = ?", (dump(d), p["id"])))

    def guest_details(self, p, now):
        kind, vmid = p["data"]["type"], p["data"]["vmid"]
        at, d, live = "/nodes/%s/%s/%d" % (self.part_of(p["data"]["node"]), kind, vmid), dict(p["data"], read=now), dict(p["live"])
        c = self.maybe(at + "/config")
        if isinstance(c, dict):
            new = config(kind, c)
            if d.get("nics") is not None and another(d, new):
                self.reused(p, new, now)
                return
            d.update(new)
        shots = self.maybe(at + "/snapshot")
        if shots is not None:
            d["snapshots"] = [{"name": text(x.get("name"), 60), "time": number(x.get("snaptime")), "text": text(x.get("description"), 100), "memory": bool(number(x.get("vmstate"), 0))} for x in rows(shots) if x.get("name") != "current"][:100]
        if p["live"].get("status") == "running" and not d.get("template"):
            if kind == "lxc":
                got = self.maybe(at + "/interfaces")
                if got is not None:
                    d["ips"] = addresses(a for x in rows(got) if x.get("name") != "lo" for a in ([x.get("inet"), x.get("inet6")] + [i.get("ip-address") for i in rows(x.get("ip-addresses"))]))
            elif self.set["agent"] and d.get("agent"):
                got = record(self.maybe(at + "/agent/network-get-interfaces")).get("result")
                live["agent"] = got is not None
                if got is not None:
                    d["ips"] = addresses(i.get("ip-address") for x in rows(got) if x.get("name") != "lo" for i in rows(x.get("ip-addresses")))
                    d["osname"] = text(record(record(self.maybe(at + "/agent/get-osinfo")).get("result")).get("pretty-name"), 100)
            else:
                live["agent"] = None
        self.store.write(("UPDATE part SET data = ?, live = ? WHERE id = ?", (dump(d), dump(live), p["id"])))

    def reused(self, p, new, now):
        """Another guest has got the number of a deleted one. The old one keeps its history, and the new one begins its own."""
        self.store.write(("UPDATE part SET ref = ?, gone = ? WHERE id = ?", ("%s~%d" % (p["ref"], p["id"]), now, p["id"])))
        if self.links.used():
            self.links.db.write(("DELETE FROM link WHERE service = ? AND ref = ?", (self.name, str(p["id"]))))
        d = {k: v for k, v in p["data"].items() if k in ("vmid", "type", "node", "template", "maxcpu", "maxmem", "maxdisk", "tags", "pool", "ha")}
        self.store.write(("INSERT INTO part (service, kind, ref, name, data, live, first, last) VALUES (?, 'guest', ?, ?, ?, ?, ?, ?)", (self.name, p["ref"], p["name"], dump(dict(d, read=now, **new)), dump(p["live"]), now, now)))
        self.store.happened(self.name, now, "new", p["name"], "The number %d belongs to another guest now." % p["data"]["vmid"], part=p["id"])


def dump(d):
    return json.dumps(d, sort_keys=True)


def last_or(new, old):
    return new if new is not None else old


def pct(v):
    v = number(v)
    return None if v is None else round(100.0 * v, 2)


def addresses(found):
    """Usable addresses, without those that every host has for itself."""
    out = []
    for a in found:
        a = text(a, 60).split("/")[0].lower()
        if a and not a.startswith(("127.", "169.254.", "fe80:")) and a not in ("::1",) and a not in out:
            out.append(a)
    return out[:30]


def kernel_key(name):
    m = re.search(r"(\d+)\.(\d+)\.(\d+)-(\d+)", name or "")
    return tuple(int(x) for x in m.groups()) if m else None


def newer_kernel(packages, running):
    """The newest installed kernel, if it is newer than the running one: the node starts it with its next restart. An older one may be pinned on purpose."""
    have = [k for k in (kernel_key(x.get("Package")) for x in packages if re.match(r"^(?:pve|proxmox)-kernel-\d+\.\d+\.\d+-\d+-pve", str(x.get("Package"))) and x.get("CurrentState", "Installed") == "Installed") if k]
    now = kernel_key(running)
    return "%d.%d.%d-%d-pve" % max(have) if have and now and max(have) > now else ""


def from_when(db, service, since, now):
    """From which start on to ask for tasks: those that were still running the last time have to be seen again."""
    r = db.one("SELECT min(start) AS t FROM task WHERE service = ? AND end IS NULL AND start > ?", service, now - 7 * DAY)
    return int(max(0, min(since - 3600, (r["t"] or since) - 1)))


def keep_tasks(db, service, got, now):
    """Write tasks down. Returns those that are new or have ended since the last time, the oldest first."""
    out, steps = [], []
    if not got:
        return out
    known = {r["upid"]: r for r in db.all("SELECT upid, end FROM task WHERE service = ? AND start > ?", service, now - 400 * DAY)}
    for upid, x in got.items():
        start = number(x.get("starttime"))
        if not upid or start is None or upid in known and (known[upid]["end"] or not x.get("endtime") and not x.get("status")):
            continue
        end, status = number(x.get("endtime")), text(x.get("status"), 300)
        if status.upper() == "RUNNING":
            status = ""
        r = {"upid": upid, "node": text(x.get("node"), 100), "type": text(x.get("type") or x.get("worker_type"), 60), "ref": text(x.get("id") or x.get("worker_id"), 200), "user": text(x.get("user"), 100), "start": start, "end": end or (now if status else None), "status": status or None}
        steps.append(("INSERT OR REPLACE INTO task (service, upid, node, type, ref, user, start, end, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (service, upid, r["node"], r["type"], r["ref"], r["user"], r["start"], r["end"], r["status"])))
        out.append(r)
    if steps:
        db.write(*steps)
    return sorted(out, key=lambda r: r["start"])


def bad_task(status):
    """Did a task fail? Warnings are none."""
    return bool(status) and status != "OK" and not status.upper().startswith("WARNING")
