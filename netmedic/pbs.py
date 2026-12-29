"""Proxmox Backup Server: datastores, backups, verification and jobs, read through its API. See virtual.py.

The list of all backups is long, so it is read less often than the state of the server.
"""
import re

from .proxmox import dump, from_when, keep_tasks, pct, share
from .virtual import ACCESS, Virtual, exact, number, record, rows, text
from .virtevents import task_words
from .virtstore import DAY

RIGHTS = {"Datastore.Audit": "Without it, datastores and backups cannot be seen.", "Sys.Audit": "Without it, the load of the server and the tasks of others cannot be read."}
GROUP = re.compile(r"(?:^|[:/])(vm|ct|host)/([A-Za-z0-9_][A-Za-z0-9._-]*)")
JOBS = [("verify", "Verification"), ("sync", "Sync"), ("prune", "Prune"), ("gc", "Garbage collection")]
SNAPS = 40                                                 # backups of each group that are kept with their size and verification


def name_of(store, ns, kind, key):
    return "%s|%s|%s/%s" % (store, ns, kind, key)


def split(ref):
    store, ns, group = ref.split("|", 2)
    return store, ns, group


class Pbs(Virtual):
    kind, scheme, port, sort = "pbs", "PBSAPIToken", 8007, "Proxmox Backup Server"
    groups = [("read", "Connection", "One backup server. NetMedic only reads."), ("how", "What is read, and how often", "")]
    fields = [tuple(f[:5]) + ({"urls": "For example https://backup.example.net:8007. Several lines only if the same server has several addresses.", "user": "For example netmedic@pbs!monitoring. The guide shows how to make it, step by step.",
                              "ca": "Only if the server does not have a certificate of a public authority. Proxmox Backup Server makes its own: paste the content of /etc/proxmox-backup/proxy.pem."}.get(f[1], f[5]), f[6]) for f in ACCESS] + [
        ("how", "every", "number", 5, "Read the state every (minutes)", "", (1, 60)),
        ("how", "details", "number", 20, "Read the list of backups every (minutes)", "The list is long if there are many backups.", (5, 1440)),
        ("how", "only", "text", "", "Only these datastores", "One name in each line. Empty means all that the token may see.", None),
        ("how", "incidents", "flag", True, "Open incidents for this server", "Without it, everything is shown, but nothing sends a message.", None)]

    def token(self, s):
        return "%s=%s:%s" % (self.scheme, s["user"], s["secret"])

    def try_more(self, s, say):
        self.rights(s, say, RIGHTS, lambda p: p.endswith((".Audit", ".Read")))
        found = [text(x.get("store"), 60) for x in rows(self.ask("/admin/datastore", s=s))]
        say(True if found else None, "It sees %d datastore%s%s." % (len(found), "s"[:len(found) != 1], ": " + ", ".join(found[:10]) if found else ""))
        missing = [x for x in self.chosen(s) if x not in found]
        if missing:
            say(None, "It does not see: %s." % ", ".join(missing[:10]))

    def chosen(self, s=None):
        return [x.strip() for x in (s or self.set)["only"].split("\n") if x.strip()]

    def round(self, now):
        self.lost, db = 0, self.store
        if len(self.hidden) > 40:
            self.hidden = []
        version = record(self.ask("/version"))
        found, usage = rows(self.ask("/admin/datastore")), {text(x.get("store"), 60): x for x in rows(self.maybe("/status/datastore-usage"))}
        only = self.chosen()
        found = [x for x in found if not only or text(x.get("store"), 60) in only]
        names = sorted(text(x.get("store"), 60) for x in found)
        self.same_system(self.set["label"], names, now)
        old = {k: {p["ref"]: p for p in db.parts(k, self.name)} for k in ("cluster", "ds", "job")}
        before = old["cluster"].get("cluster", {}).get("live", {})

        s = record(self.maybe("/nodes/localhost/status"))
        mem, swap, root, cpu = (record(s.get(k)) for k in ("memory", "swap", "root", "cpuinfo"))
        live = {"time": now, "online": 1, "cpu": pct(s.get("cpu")), "wait": pct(s.get("wait")), "mem": number(mem.get("used")), "maxmem": number(mem.get("total")), "swap": number(swap.get("used")), "maxswap": number(swap.get("total")), "disk": number(root.get("used")), "maxdisk": number(root.get("total")),
                "load": [number(x) for x in s.get("loadavg") or []][:3], "uptime": number(s.get("uptime")), "tasks_since": now, "listed": before.get("listed")}
        live["memory"], live["root"] = share(live["mem"], live["maxmem"]), share(live["disk"], live["maxdisk"])
        data = {"names": names, "version": ".".join(text(version.get(k), 20) for k in ("version", "release") if version.get(k)), "kernel": text(record(s.get("current-kernel")).get("release") or s.get("kversion"), 100), "model": text(cpu.get("model"), 100), "cores": number(cpu.get("cpus"))}
        ids, _, _ = db.keep(self.name, "cluster", {"cluster": (self.set["label"], data, live)}, now)
        values = {(ids["cluster"], k): live[k] for k in ("cpu", "memory", "wait", "root")}

        stores = {}
        for x in found:
            name, u = text(x.get("store"), 60), usage.get(text(x.get("store"), 60), {})
            was = old["ds"].get(name, {}).get("live", {})
            gc = record(u.get("gc-status")) or record(self.maybe("/admin/datastore/%s/gc" % self.part_of(name)))
            total, used, avail = (number(u.get(k)) for k in ("total", "used", "avail"))
            error, care, mount = text(u.get("error"), 300), text(x.get("maintenance"), 200), text(x.get("mount-status") or u.get("mount-status"), 30)
            kept, disk = number(gc.get("index-data-bytes")), number(gc.get("disk-bytes"))
            state = "maintenance" if care else "error" if error else "unmounted" if mount in ("notmounted", "not-mounted") else "available" if u else "unknown"
            stores[name] = (name, {"text": text(x.get("comment"), 200), "maintenance": care}, {"status": state, "error": error, "disk": used, "maxdisk": total, "avail": avail, "used": share(used, total), "full": number(u.get("estimated-full-date")), "dedup": round(kept / disk, 2) if kept and disk else was.get("dedup"),
                            "bad": number(gc.get("still-bad"), 0), "pending": number(gc.get("pending-bytes")), "removed": number(gc.get("removed-bytes")), "backups": was.get("backups"), "groups": was.get("groups")})
        ids, _, _ = db.keep(self.name, "ds", stores, now)
        for name, (_, _, x) in stores.items():
            values.update({(ids[name], k): x[k] for k in ("used", "disk", "dedup") if x["status"] == "available"})
        self.read_tasks(before, old["job"], now)
        self.read_jobs(now)
        listed = before.get("listed")
        if not listed or now - listed >= self.set["details"] * 60 - 30 or now < listed:
            if self.backups(names, values, now):
                live["listed"] = now
                me = db.parts("cluster", self.name)[0]
                db.write(("UPDATE part SET live = ? WHERE id = ?", (dump(live), me["id"])))
        db.measure(values, now)
        self.links.virtual.changed(self, now)
        return {"version": data["version"], "stores": len(names), "hidden": self.hidden[:10]}

    def read_tasks(self, before, jobs, now):
        db, since = self.store, before.get("tasks_since") or now - 30 * DAY
        got = {}
        for q in ({"running": 1, "limit": 200}, {"since": from_when(db, self.name, since, now), "limit": 5000}):
            for x in rows(self.maybe("/nodes/localhost/tasks", q)):
                got[exact(x.get("upid"))] = x
        new = keep_tasks(db, self.name, got, now)
        if before.get("time"):
            for t in new:
                if t["end"] and now - t["end"] < DAY and t["status"] != "OK" and not (t["status"] or "").upper().startswith("WARNING"):
                    db.happened(self.name, now, "task", task_words(t), t["status"] or "", "attention")

    def read_jobs(self, now):
        out, whole = {}, True
        for kind, label in JOBS:
            got = self.maybe("/admin/" + kind)
            if got is None:
                whole = False
                continue
            for x in rows(got):
                store = text(x.get("store"), 60)
                key = text(x.get("id"), 60) or store
                last, end = text(x.get("last-run-state") or (x.get("status") if kind == "gc" and isinstance(x.get("status"), str) else ""), 300), number(x.get("last-run-endtime"))
                schedule = text(x.get("schedule"), 80)
                next_ = number(x.get("next-run"))
                out["%s/%s" % (kind, key)] = ("%s of %s" % (label, store), {"type": kind, "id": key, "store": store, "ns": text(x.get("ns"), 200), "schedule": schedule, "off": bool(number(x.get("disable"), 0)) or not schedule, "comment": text(x.get("comment"), 200), "outdated": number(x.get("outdated-after")),
                                                    "keep": {k[5:]: number(x[k]) for k in sorted(x) if k.startswith("keep-") and number(x[k]) is not None}, "from": text(x.get("remote-store"), 60)},
                                              {"state": last, "end": end, "next": next_, "duration": number(x.get("duration")), "late": bool(next_ and schedule and now - next_ > 6 * 3600)})
        self.store.keep(self.name, "job", out, now, whole)

    def backups(self, stores, values, now):
        """The groups of every namespace with what is known about their backups. False: it was not complete."""
        db, out, whole, count = self.store, {}, True, {}
        for store in stores:
            at = "/admin/datastore/" + self.part_of(store)
            got = self.maybe(at + "/namespace")
            spaces = [text(x.get("ns"), 250) for x in rows(got)] or [""]
            for ns in spaces:
                q = {"ns": ns} if ns else {}
                groups, snaps = self.maybe(at + "/groups", q), self.maybe(at + "/snapshots", q)
                if groups is None or snaps is None:
                    whole = False
                    continue
                mine = {}
                for x in rows(snaps):
                    mine.setdefault((text(x.get("backup-type"), 10), text(x.get("backup-id"), 120)), []).append(x)
                for g in rows(groups):
                    kind, key = text(g.get("backup-type"), 10), text(g.get("backup-id"), 120)
                    ref = name_of(store, ns, kind, key)
                    out[ref] = self.group(store, ns, kind, key, g, mine.get((kind, key), []))
                    count.setdefault(store, [0, 0])
                    count[store][0] += 1
                    count[store][1] += out[ref][2]["count"]
        ids, _, _ = db.keep(self.name, "bgroup", out, now, whole, patience=2)
        for ref, (_, _, x) in out.items():
            values[(ids[ref], "size")] = x["size"]
        for p in db.parts("ds", self.name):
            if p["ref"] in count or whole:
                n = count.get(p["ref"], [0, 0])
                db.write(("UPDATE part SET live = ? WHERE id = ?", (dump(dict(p["live"], groups=n[0], backups=n[1])), p["id"])))
        return whole

    @staticmethod
    def group(store, ns, kind, key, g, snaps):
        done = []
        for x in snaps:
            when, v = number(x.get("backup-time")), record(x.get("verification"))
            if when is not None:
                done.append({"time": when, "size": number(x.get("size")), "ok": {"ok": True, "failed": False}.get(v.get("state")), "protected": bool(x.get("protected")), "text": text(x.get("comment"), 120), "whole": x.get("size") is not None, "upid": exact(v.get("upid"))})
        done.sort(key=lambda x: -x["time"])
        full = [x for x in done if x["whole"]]
        said = next((x["text"] for x in full if x["text"]), "")
        checked = next((x for x in full if x["ok"] is not None), None)
        upids = checked["upid"].split(":") if checked else []
        # UPID:node:pid:pstart:task:starttime:type:id:user: - the time of the check is in it, in hexadecimal
        at = next((int(p, 16) for p in upids[5:6] if re.match(r"^[0-9A-Fa-f]{8,}$", p)), None)
        live = {"last": full[0]["time"] if full else None, "count": len(full) if snaps else number(g.get("backup-count"), 0), "size": full[0]["size"] if full else None, "open": [x["time"] for x in done if not x["whole"]][:5], "ok": checked and checked["ok"], "checked": checked and checked["time"], "checked_at": at,
                "good": next((x["time"] for x in full if x["ok"]), None), "bad": sum(x["ok"] is False for x in full), "unchecked": sum(x["ok"] is None for x in full), "first": full[-1]["time"] if full else None}
        data = {"store": store, "ns": ns, "type": kind, "id": key, "said": said, "owner": text(g.get("owner"), 100), "text": text(g.get("comment"), 200), "snaps": [{k: x[k] for k in ("time", "size", "ok", "protected", "whole")} for x in done[:SNAPS]]}
        return "%s/%s" % (kind, key), data, live
