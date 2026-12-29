"""A simulated Proxmox VE cluster with Ceph, and a simulated Proxmox Backup Server. Nothing leaves this computer.

Addresses, fields and rights follow the source code of Proxmox VE and Proxmox Backup Server. Everything named here is made up.
"""
import re
import time

from sim_services import Site

GB = 1 << 30
USER, SECRET = "netmedic@pve!monitoring", "00000000-1111-2222-3333-444444444444"
AUDIT = ("Sys.Audit", "VM.Audit", "Datastore.Audit", "VM.GuestAgent.Audit", "Pool.Audit", "SDN.Audit")


class End(Site):
    """One node that answers for the whole cluster."""

    def __init__(self, whole, cert=None):
        self.whole = whole
        super().__init__(cert=cert)

    def answer(self, method, path, query, headers, body):
        w = self.whole
        if method != "GET":
            w.written.append((method, path))
            return 501, None, {}
        if headers.get("Authorization") != w.head:
            return 401, {"message": "authentication failure"}, {}
        q = {k: v[0] for k, v in query.items()}
        status, data = w.get(path.replace("/api2/json", "", 1), q)
        return status, {"data": data} if status == 200 else {"data": None, "message": data}, {}


class Whole:
    head = ""

    def __init__(self, ends=1, cert=None):
        self.written, self.broken = [], {}                 # broken: {pattern of a path: (status, message)}
        self.ends = [End(self, cert) for _ in range(ends)]

    @property
    def urls(self):
        return "\n".join(e.url for e in self.ends)

    def close(self):
        for e in self.ends:
            e.close()

    def get(self, path, q):
        for pattern, answer in self.broken.items():
            if re.search(pattern, path):
                return answer
        for pattern, name in self.places:
            m = re.match("^%s$" % pattern, path)
            if m:
                got = getattr(self, "do_" + name)(q, *m.groups())
                return got if isinstance(got, tuple) else (200, got)
        return 501, "Method 'GET %s' not implemented" % path


class Cluster(Whole):
    head = "PVEAPIToken=%s=%s" % (USER, SECRET)
    places = [("/version", "version"), ("/access/permissions", "rights"), ("/cluster/status", "status"), ("/cluster/resources", "resources"), ("/cluster/tasks", "tasks"), ("/cluster/backup", "jobs"), ("/storage", "stores"),
              ("/cluster/ha/status/current", "ha"), ("/cluster/ha/status/manager_status", "manager"), ("/cluster/ha/groups", "ha_groups"), ("/cluster/ha/rules", "ha_rules"), ("/cluster/ceph/status", "ceph"),
              (r"/nodes/([^/]+)/status", "node"), (r"/nodes/([^/]+)/tasks", "node_tasks"), (r"/nodes/([^/]+)/network", "network"), (r"/nodes/([^/]+)/disks/list", "disks"), (r"/nodes/([^/]+)/apt/versions", "packages"), (r"/nodes/([^/]+)/rrddata", "curve"),
              (r"/nodes/([^/]+)/ceph/osd", "osds"), (r"/nodes/([^/]+)/ceph/pool", "pools"), (r"/nodes/([^/]+)/(qemu|lxc)/(\d+)/config", "config"), (r"/nodes/([^/]+)/(qemu|lxc)/(\d+)/snapshot", "snapshots"), (r"/nodes/([^/]+)/(qemu|lxc)/(\d+)/rrddata", "guest_curve"),
              (r"/nodes/([^/]+)/qemu/(\d+)/agent/network-get-interfaces", "agent"), (r"/nodes/([^/]+)/qemu/(\d+)/agent/get-osinfo", "os"), (r"/nodes/([^/]+)/lxc/(\d+)/interfaces", "interfaces")]

    def __init__(self, name="sample", nodes=3, ends=1, version="9.0.3", osds=0, cert=None):
        super().__init__(ends, cert)
        self.name, self.release, self.quorate, self.rights = name, version, 1, {"/": {k: 1 for k in AUDIT}}
        self.nodes, self.guests, self.stores, self.log, self.backups = {}, {}, {}, [], []
        self.services, self.asked_care, self.rules, self.master, self.counter = {}, set(), [], None, 0
        for n in range(nodes):
            self.node("%s%d" % ("node", n + 1), "192.0.2.%d" % (11 + n))
        self.osd, self.health, self.checks, self.states, self.no_ceph = {}, "HEALTH_OK", {}, {"active+clean": 128}, not osds
        names = sorted(self.nodes)
        for n in range(osds):
            self.osd[n] = {"host": names[n % len(names)], "up": True, "in": 1, "used": 40.0 + n % 5, "size": 1000 * GB}
        self.pool = {"vm-pool": {"size": 3, "min": 2, "used": 0.4}}

    def node(self, name, ip):
        self.nodes[name] = {"ip": ip, "online": 1, "up": time.time() - 40 * 86400, "cpu": 0.12, "mem": 48 * GB, "maxmem": 128 * GB, "cores": 32, "kernel": "6.14.8-2-pve", "installed": ["6.14.8-2"], "version": self.release, "wait": 0.004}
        self.storage("local", name, 30, 100, "dir", "iso,vztmpl")

    def storage(self, name, node="", used=30, total=100, kind="dir", content="images", shared=0):
        self.stores[(name, node)] = {"storage": name, "node": node, "used": used * GB, "total": total * GB, "type": kind, "content": content, "shared": shared, "status": "available"}

    def guest(self, vmid, name, node="node1", kind="qemu", status="running", mac=None, uuid=None, **more):
        self.guests[vmid] = dict({"name": name, "node": node, "kind": kind, "status": status, "up": time.time() - 86400, "cpu": 0.05, "cores": 4, "mem": 3 * GB, "maxmem": 8 * GB, "mac": mac or "BC:24:11:00:%02X:%02X" % (vmid // 256, vmid % 256), "uuid": uuid or "00000000-0000-4000-8000-%012d" % vmid, "bridge": "vmbr0", "vlan": 20,
                                  "onboot": 1, "agent": kind == "qemu", "ip": "192.0.2.%d" % (100 + vmid % 100), "snaps": [], "net": 1000000, "tags": ""}, **more)
        return self.guests[vmid]

    def ha(self, vmid, state="started", wanted="started"):
        self.services[vmid] = {"state": state, "wanted": wanted}
        self.master = self.master or "node1"

    def task(self, kind, ref="", node="node1", user="root@pam", ago=5.0, status="OK", lasted=2.0):
        self.counter += 1
        start = int(time.time() - ago)
        t = {"upid": "UPID:%s:%08X:%08X:%08X:%s:%s:%s:" % (node, self.counter, self.counter, start, kind, ref, user), "node": node, "pid": self.counter, "pstart": self.counter, "starttime": start, "type": kind, "id": str(ref), "user": user}
        if status is not None:
            t.update(endtime=int(start + lasted), status=status)
        self.log.append(t)
        return t

    def move(self, vmid, node):
        self.guests[vmid]["node"] = node

    def fail(self, node):
        """A node without power: Proxmox does not know anything about its guests any more."""
        self.nodes[node]["online"] = 0

    # --- what the API answers

    def do_version(self, q):
        return {"version": self.release, "release": self.release[:3], "repoid": "0123456789abcdef"}

    def do_rights(self, q):
        return self.rights

    def do_status(self, q):
        rows = [{"type": "node", "id": "node/" + n, "name": n, "nodeid": i + 1, "ip": x["ip"], "local": int(not i), "online": x["online"], "level": ""} for i, (n, x) in enumerate(sorted(self.nodes.items()))]
        return rows if len(self.nodes) == 1 else [{"type": "cluster", "id": "cluster", "name": self.name, "nodes": len(rows), "version": 7, "quorate": self.quorate}] + rows

    def do_resources(self, q):
        out = []
        for n, x in self.nodes.items():
            r = {"id": "node/" + n, "type": "node", "node": n, "status": "online" if x["online"] else "offline"}
            out.append(dict(r, uptime=int(time.time() - x["up"]), cpu=x["cpu"], maxcpu=x["cores"], mem=x["mem"], maxmem=x["maxmem"], disk=20 * GB, maxdisk=90 * GB, level="") if x["online"] else r)
        for i, g in self.guests.items():
            on = self.nodes[g["node"]]["online"]
            r = {"id": "%s/%d" % (g["kind"], i), "type": g["kind"], "vmid": i, "node": g["node"], "status": g["status"] if on else "unknown", "template": g.get("template", 0)}
            if on:
                live = g["status"] == "running"
                r.update(name=g["name"], maxcpu=g["cores"], maxmem=g["maxmem"], maxdisk=32 * GB, cpu=g["cpu"] if live else 0, mem=g["mem"] if live else 0, disk=0, uptime=int(time.time() - g["up"]) if live else 0, netin=g["net"], netout=g["net"], diskread=g["net"], diskwrite=g["net"])
                if g["tags"]:
                    r["tags"] = g["tags"]
                if i in self.services:
                    r["hastate"] = self.services[i]["state"]
            out.append(r)
        for (name, node), s in self.stores.items():
            for n in [node] if node else sorted(self.nodes):
                out.append({"id": "storage/%s/%s" % (n, name), "type": "storage", "storage": name, "node": n, "plugintype": s["type"], "content": s["content"], "shared": s["shared"], "status": s["status"] if self.nodes[n]["online"] else "unknown", "disk": s["used"], "maxdisk": s["total"]})
        return out

    def do_tasks(self, q):
        return self.log[-50:]

    def do_node_tasks(self, q, node):
        since = int(q.get("since", 0))
        return [t for t in self.log if t["node"] == node and t["starttime"] >= since and ("status" in t) == (q.get("source") != "active")]

    def do_jobs(self, q):
        return self.backups

    def do_stores(self, q):
        return [s for s in getattr(self, "targets", []) if q.get("type") in (None, s["type"])]

    def sid(self, vmid):
        return "%s:%d" % ("vm" if self.guests[vmid]["kind"] == "qemu" else "ct", vmid)

    def do_ha(self, q):
        now, rows = int(time.time()), [{"id": "quorum", "type": "quorum", "node": "node1", "quorate": self.quorate, "status": "OK" if self.quorate else "No quorum"}]
        if self.master:
            rows.append({"id": "master", "type": "master", "node": self.master, "status": "%s (active)" % self.master, "timestamp": now})
            for n, x in self.nodes.items():
                rows.append({"id": "lrm:" + n, "type": "lrm", "node": n, "status": "%s (%s)" % (n, "maintenance mode" if n in self.asked_care else "active" if x["online"] else "old timestamp - dead?"), "timestamp": now})
        for i, s in self.services.items():
            rows.append({"id": "service:" + self.sid(i), "type": "service", "sid": self.sid(i), "node": self.guests[i]["node"], "state": s["state"], "crm_state": s["state"], "request_state": s["wanted"], "max_restart": 1, "max_relocate": 1, "status": "%s (%s, %s)" % (self.sid(i), self.guests[i]["node"], s["state"])})
        return rows

    def do_manager(self, q):
        return {"manager_status": {"master_node": self.master, "timestamp": int(time.time()), "node_status": {n: "maintenance" if n in self.asked_care else "online" if x["online"] else "unknown" for n, x in self.nodes.items()}}, "lrm_status": {}, "quorum": {"quorate": str(self.quorate)}} if self.master else {}

    def do_ha_groups(self, q):
        return (500, "ha groups have been migrated to rules") if self.release >= "9" else [{"group": "all", "nodes": ",".join(sorted(self.nodes)), "type": "group"}]

    def do_ha_rules(self, q):
        return self.rules if self.release >= "9" else (501, "Method 'GET /cluster/ha/rules' not implemented")

    def do_node(self, q, node):
        x = self.nodes[node]
        if not x["online"]:
            return 595, "No route to host"
        return {"uptime": int(time.time() - x["up"]), "loadavg": ["1.10", "1.05", "0.98"], "kversion": "Linux %s #1 SMP" % x["kernel"], "current-kernel": {"sysname": "Linux", "release": x["kernel"], "machine": "x86_64"}, "cpuinfo": {"model": "Example CPU 9000", "cores": x["cores"] // 2, "sockets": 1, "cpus": x["cores"]}, "cpu": x["cpu"], "wait": x["wait"],
                "memory": {"total": x["maxmem"], "used": x["mem"], "free": x["maxmem"] - x["mem"]}, "swap": {"total": 8 * GB, "used": 0, "free": 8 * GB}, "rootfs": {"total": 90 * GB, "used": 20 * GB, "avail": 70 * GB, "free": 70 * GB}, "ksm": {"shared": 0}, "pveversion": "pve-manager/%s/0123456789abcdef" % x["version"]}

    def do_network(self, q, node):
        return [{"iface": "eno1", "type": "eth", "active": 1}, {"iface": "vmbr0", "type": "bridge", "bridge_ports": "eno1", "cidr": self.nodes[node]["ip"] + "/24", "bridge_vlan_aware": 1, "active": 1}]

    def do_disks(self, q, node):
        return [{"devpath": "/dev/sda", "model": "EXAMPLE_SSD", "serial": "S-%s" % node, "size": 1000 * GB, "health": self.nodes[node].get("smart", "PASSED"), "wearout": 97, "used": "LVM", "type": "ssd"}]

    def do_packages(self, q, node):
        x = self.nodes[node]
        return [{"Package": "proxmox-ve", "OldVersion": "9.0.0", "CurrentState": "Installed", "RunningKernel": x["kernel"]}] + [{"Package": "proxmox-kernel-%s-pve-signed" % k, "OldVersion": k, "CurrentState": "Installed"} for k in x["installed"]]

    def do_curve(self, q, node):
        now = int(time.time()) // 60 * 60
        return [{"time": now - 60 * i, "cpu": 0.1, "iowait": 0.01, "memused": 48 * GB, "memtotal": 128 * GB, "netin": 1e6, "netout": 2e6, "loadavg": 1.0} for i in range(70, 0, -1)]

    def do_guest_curve(self, q, node, kind, vmid):
        now = int(time.time()) // 60 * 60
        return [{"time": now - 60 * i, "cpu": 0.05, "mem": 3 * GB, "maxmem": 8 * GB, "netin": 1e5, "netout": 2e5, "diskread": 0, "diskwrite": 1e5} for i in range(70, 0, -1)]

    def _guest(self, node, vmid):
        g = self.guests.get(int(vmid))
        return g if g and g["node"] == node and self.nodes[node]["online"] else None

    def do_config(self, q, node, kind, vmid):
        g = self._guest(node, vmid)
        if not g:
            return 500, "Configuration file 'nodes/%s/%s/%s.conf' does not exist" % (node, kind, vmid)
        if kind == "lxc":
            return {"hostname": g["name"], "ostype": "debian", "cores": g["cores"], "memory": g["maxmem"] >> 20, "onboot": g["onboot"], "unprivileged": 1, "net0": "name=eth0,bridge=%s,hwaddr=%s,ip=dhcp,tag=%d,type=veth" % (g["bridge"], g["mac"], g["vlan"]), "rootfs": "ceph-vm:vm-%s-disk-0,size=8G" % vmid, "digest": "0"}
        return {"name": g["name"], "ostype": "l26", "cores": g["cores"], "sockets": 1, "memory": str(g["maxmem"] >> 20), "onboot": g["onboot"], "agent": "1" if g["agent"] else "0", "smbios1": "uuid=" + g["uuid"], "meta": "creation-qemu=9.0.2,ctime=%d" % g.get("made", time.time() - 90 * 86400), "cipassword": "**********", "description": "made up",
                "net0": "virtio=%s,bridge=%s,firewall=1,tag=%d" % (g["mac"], g["bridge"], g["vlan"]), "scsi0": "ceph-vm:vm-%s-disk-0,iothread=1,size=32G" % vmid, "ide2": "none,media=cdrom", "digest": "0"}

    def do_snapshots(self, q, node, kind, vmid):
        g = self._guest(node, vmid)
        return [dict(name=n, snaptime=t, description="") for n, t in g["snaps"]] + [{"name": "current", "digest": "0", "running": 1}] if g else (500, "no such guest")

    def do_agent(self, q, node, vmid):
        g = self._guest(node, vmid)
        if not g or not g["agent"] or g["status"] != "running":
            return 500, "QEMU guest agent is not running"
        return {"result": [{"name": "lo", "ip-addresses": [{"ip-address": "127.0.0.1", "ip-address-type": "ipv4", "prefix": 8}]}, {"name": "eth0", "hardware-address": g["mac"].lower(), "ip-addresses": [{"ip-address": g["ip"], "ip-address-type": "ipv4", "prefix": 24}, {"ip-address": "fe80::1", "ip-address-type": "ipv6", "prefix": 64}]}]}

    def do_os(self, q, node, vmid):
        return {"result": {"id": "debian", "pretty-name": "Debian GNU/Linux 13 (trixie)", "kernel-release": "6.12"}}

    def do_interfaces(self, q, node, vmid):
        g = self._guest(node, vmid)
        return [{"name": "lo", "inet": "127.0.0.1/8", "hwaddr": "00:00:00:00:00:00"}, {"name": "eth0", "inet": g["ip"] + "/24", "hwaddr": g["mac"].lower()}] if g else (500, "no such guest")

    # --- Ceph

    def do_ceph(self, q):
        if self.no_ceph:
            return 500, "binary not installed: /usr/bin/ceph-mon"
        total, used = sum(o["size"] for o in self.osd.values()), sum(o["size"] * o["used"] / 100 for o in self.osd.values())
        return {"fsid": "00000000-0000-4000-8000-00000000ceff", "health": {"status": self.health, "checks": self.checks}, "quorum_names": sorted(self.nodes)[:3], "monmap": {"num_mons": 3, "mons": [{"name": n, "rank": i} for i, n in enumerate(sorted(self.nodes)[:3])]}, "mgrmap": {"active_name": "node1", "standbys": [{"name": "node2"}]},
                "osdmap": {"num_osds": len(self.osd), "num_up_osds": sum(o["up"] for o in self.osd.values()), "num_in_osds": sum(o["in"] for o in self.osd.values())}, "pgmap": {"pgs_by_state": [{"state_name": k, "count": v} for k, v in self.states.items()], "num_pgs": sum(self.states.values()), "num_objects": 5000,
                "data_bytes": int(used / 3), "bytes_used": int(used), "bytes_avail": int(total - used), "bytes_total": total, "read_bytes_sec": 5000000, "write_bytes_sec": 9000000, "read_op_per_sec": 300, "write_op_per_sec": 700}, "progress_events": {}}

    def do_osds(self, q, node):
        if self.no_ceph:
            return 500, "binary not installed: /usr/bin/ceph-osd"
        hosts = [{"id": -2 - i, "name": n, "type": "host", "leaf": 0, "children": [{"id": k, "name": "osd.%d" % k, "type": "osd", "leaf": 1, "host": n, "status": "up" if o["up"] else "down", "in": o["in"], "crush_weight": 0.97, "reweight": 1, "device_class": "ssd", "pgs": 40, "total_space": o["size"], "bytes_used": int(o["size"] * o["used"] / 100),
                  "percent_used": o["used"], "commit_latency_ms": 2, "apply_latency_ms": 2, "ceph_version_short": "19.2.3", "osdtype": "bluestore"} for k, o in self.osd.items() if o["host"] == n]} for i, n in enumerate(sorted(self.nodes))]
        return {"flags": "sortbitwise,recovery_deletes,purged_snapdirs", "root": {"leaf": 0, "children": [{"id": -1, "name": "default", "type": "root", "leaf": 0, "children": hosts}]}}

    def do_pools(self, q, node):
        total = sum(o["size"] for o in self.osd.values())
        return [{"pool": i + 1, "pool_name": n, "size": p["size"], "min_size": p["min"], "type": "replicated", "pg_num": 128, "pg_autoscale_mode": "on", "crush_rule": 0, "crush_rule_name": "replicated_rule", "bytes_used": int(total * p["used"]), "percent_used": p["used"], "application_metadata": {"rbd": {}}} for i, (n, p) in enumerate(self.pool.items())]


class Backup(Whole):
    user = "netmedic@pbs!monitoring"
    head = "PBSAPIToken=%s:%s" % (user, SECRET)
    places = [("/version", "version"), ("/access/permissions", "rights"), ("/admin/datastore", "stores"), ("/status/datastore-usage", "usage"), ("/nodes/localhost/status", "node"), ("/nodes/localhost/tasks", "tasks"), (r"/admin/(verify|sync|prune|gc)", "jobs"),
              (r"/admin/datastore/([^/]+)/namespace", "spaces"), (r"/admin/datastore/([^/]+)/groups", "groups"), (r"/admin/datastore/([^/]+)/snapshots", "snapshots"), (r"/admin/datastore/([^/]+)/gc", "gc")]

    def __init__(self, cert=None):
        super().__init__(1, cert)
        self.rights, self.stores, self.spaces, self.snaps, self.log, self.jobs, self.counter = {"/": {"Datastore.Audit": 1, "Sys.Audit": 1}}, {}, {}, [], [], {"verify": [], "sync": [], "prune": [], "gc": []}, 0

    def store(self, name, used=40, total=100, **more):
        self.stores[name] = dict({"used": used * GB, "total": total * GB, "maintenance": "", "error": ""}, **more)
        self.spaces[name] = [""]

    def snap(self, store, kind, key, ago, size=5 * GB, ok=None, ns="", text="", checked=3600.0):
        """A backup that was made some seconds ago. ok: what its verification found, if there was one."""
        if ns not in self.spaces[store]:
            self.spaces[store].append(ns)
        t = {"store": store, "ns": ns, "backup-type": kind, "backup-id": str(key), "backup-time": int(time.time() - ago), "protected": False, "owner": "sync@pbs", "comment": text, "files": []}
        if size is not None:
            t["size"] = size
        if ok is not None:
            t["verification"] = {"state": "ok" if ok else "failed", "upid": "UPID:backup:00000001:00000001:00000001:%08X:verificationjob:%s:root@pam:" % (int(time.time() - checked), store)}
        self.snaps.append(t)
        return t

    def task(self, kind, ref="", ago=5.0, status="OK", lasted=60.0, user="sync@pbs"):
        self.counter += 1
        start = int(time.time() - ago)
        t = {"upid": "UPID:backup:%08X:%08X:%08X:%08X:%s:%s:%s:" % (self.counter, self.counter, self.counter, start, kind, ref, user), "node": "backup", "pid": self.counter, "pstart": self.counter, "starttime": start, "worker_type": kind, "worker_id": ref, "user": user}
        if status is not None:
            t.update(endtime=int(start + lasted), status=status)
        self.log.append(t)
        return t

    def do_version(self, q):
        return {"version": "4.0", "release": "11", "repoid": "0123456789abcdef"}

    def do_rights(self, q):
        return self.rights

    def do_stores(self, q):
        return [dict({"store": n, "comment": ""}, **({"maintenance": x["maintenance"]} if x["maintenance"] else {})) for n, x in self.stores.items()]

    def do_usage(self, q):
        return [dict({"store": n, "total": x["total"], "used": x["used"], "avail": x["total"] - x["used"], "gc-status": self.do_gc(q, n)}, **({"error": x["error"]} if x["error"] else {})) for n, x in self.stores.items()]

    def do_gc(self, q, store):
        used = self.stores[store]["used"]
        return {"index-file-count": 10, "index-data-bytes": used * 12, "disk-bytes": used, "disk-chunks": 1000, "removed-bytes": GB, "pending-bytes": 0, "still-bad": self.stores[store].get("bad", 0), "removed-bad": 0}

    def do_node(self, q):
        return {"cpu": 0.08, "wait": 0.01, "loadavg": [0.5, 0.4, 0.3], "uptime": 900000, "memory": {"total": 32 * GB, "used": 9 * GB, "free": 23 * GB}, "swap": {"total": 0, "used": 0, "free": 0}, "root": {"total": 90 * GB, "used": 10 * GB, "avail": 80 * GB}, "cpuinfo": {"model": "Example CPU 100", "sockets": 1, "cpus": 8}, "kversion": "Linux 6.14.8-2-pve"}

    def do_tasks(self, q):
        since = int(q.get("since", 0))
        return [t for t in self.log if t["starttime"] >= since and (not q.get("running") or "status" not in t)]

    def do_jobs(self, q, kind):
        return self.jobs[kind]

    def do_spaces(self, q, store):
        return [{"ns": n, "comment": ""} for n in self.spaces[store]]

    def _mine(self, q, store):
        return [t for t in self.snaps if t["store"] == store and t["ns"] == q.get("ns", "")]

    def do_groups(self, q, store):
        out = {}
        for t in self._mine(q, store):
            g = out.setdefault((t["backup-type"], t["backup-id"]), {"backup-type": t["backup-type"], "backup-id": t["backup-id"], "last-backup": 0, "backup-count": 0, "files": [], "owner": t["owner"]})
            g["last-backup"], g["backup-count"] = max(g["last-backup"], t["backup-time"]), g["backup-count"] + 1
        return list(out.values())

    def do_snapshots(self, q, store):
        return [{k: v for k, v in t.items() if k not in ("store", "ns")} for t in self._mine(q, store)]
