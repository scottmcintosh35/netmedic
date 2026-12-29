"""Ceph as Proxmox VE sees it: health, monitors, disks (OSDs), placement groups and pools, and what each warning means.

Nothing here repairs anything. The words say what a person can look at.
"""
import re

from .virtual import number, record, rows, text

MEASURED = {"ceph": ("used", "disk", "read", "write", "rops", "wops", "latency", "degraded", "misplaced", "health"), "osd": ("used", "latency", "up"), "pool": ("used", "disk")}
LEVEL = {"HEALTH_OK": 0, "HEALTH_WARN": 1, "HEALTH_ERR": 2}
STATUS = {"HEALTH_OK": "healthy", "HEALTH_WARN": "attention", "HEALTH_ERR": "problem"}
NEAR, FULL = 85.0, 95.0                                    # percent at which Ceph itself begins to warn, and to stop writing
KEEP_UNREAD = 7 * 86400
# States of placement groups that people should know: (state, what it means, "healthy", "attention" or "problem")
STATES = [("active", "Data can be read and written.", "healthy"), ("clean", "Every copy is where it belongs.", "healthy"), ("scrubbing", "Ceph checks the copies against each other. This is normal.", "healthy"), ("deep", "A thorough check that reads all data. This is normal.", "healthy"),
          ("degraded", "Fewer copies than wanted exist for some data. It is still there, but another failure is more dangerous now.", "attention"), ("undersized", "The group has fewer disks than the pool wants.", "attention"),
          ("remapped", "The data belongs on other disks now and is on its way.", "attention"), ("recovering", "Missing copies are being made.", "attention"), ("recovery_wait", "It waits until missing copies can be made.", "attention"), ("recovery_toofull", "Copies cannot be made because the disks are too full.", "problem"),
          ("backfilling", "Data is being moved to other disks.", "attention"), ("backfill_wait", "It waits until data can be moved.", "attention"), ("backfill_toofull", "Data cannot be moved because the target disks are too full.", "problem"), ("peering", "The disks agree on the state of the data. This should take seconds.", "attention"),
          ("inconsistent", "Copies differ from each other. One of them is damaged.", "problem"), ("stale", "The disk that is responsible has not reported. It is probably down.", "problem"), ("inactive", "Data of this group can neither be read nor written now.", "problem"), ("incomplete", "Ceph misses a part of the history of this data. It waits for a disk that is gone.", "problem"),
          ("down", "A disk that holds needed data is off.", "problem"), ("unknown", "No manager has heard of this group since it started.", "problem"), ("snaptrim", "Space of deleted snapshots is being freed. This is normal.", "healthy"), ("snaptrim_wait", "It waits to free the space of deleted snapshots.", "healthy"), ("repair", "Ceph is repairing copies.", "attention")]
# What the checks of Ceph mean: name: (in plain words, what it means for people, what to look at)
CHECKS = {
    "MON_DOWN": ("A monitor is not running", "Ceph goes on as long as more than half of the monitors work. If one more fails, everything may stop.", ["Is the node of this monitor on?", "Look at the monitor under Ceph > Monitor in Proxmox."]),
    "MON_CLOCK_SKEW": ("The clocks of the monitors differ", "The monitors may lose each other, and access can stop for moments.", ["Compare the time of all nodes.", "Do all of them use the same time server?"]),
    "MON_DISK_LOW": ("The system disk of a monitor is almost full", "A monitor stops when its disk is full.", ["Free some space on the system disk of that node."]),
    "MON_DISK_CRIT": ("The system disk of a monitor is full", "The monitor stops soon or has stopped.", ["Free some space on the system disk of that node now."]),
    "MON_DISK_BIG": ("The database of a monitor is unusually large", "This often happens while Ceph is not healthy for a long time.", ["Solve the other warnings first. It gets smaller by itself afterwards."]),
    "MGR_DOWN": ("No manager is running", "Data stays available, but numbers and some functions are missing.", ["Look at the managers under Ceph > Monitor in Proxmox."]),
    "MGR_MODULE_ERROR": ("A module of the manager has failed", "Data is not affected. A function such as the balancer may be missing.", ["The message names the module. The log of the active manager has the reason."]),
    "OSD_DOWN": ("A disk of Ceph is not running", "Its data is still on the other disks. After about ten minutes, Ceph begins to make new copies.", ["Is the node of this disk on?", "Look at the state of the disk (SMART) and at its log.", "Do not take another disk out before Ceph is healthy again."]),
    "OSD_HOST_DOWN": ("All Ceph disks of a node are down", "The data is still on the other nodes, but another failure is dangerous now.", ["Is this node on, and is its Ceph network connected?"]),
    "OSD_NEARFULL": ("A disk of Ceph is almost full", "When a single disk is full, Ceph stops writing for every pool that uses it.", ["Look at how evenly the disks are filled.", "Delete what is not needed, or add disks."]),
    "OSD_BACKFILLFULL": ("A disk is too full to take more copies", "If something fails now, Ceph cannot make all copies again.", ["Free space or add disks soon."]),
    "OSD_FULL": ("A disk of Ceph is full", "Virtual machines on it cannot write any more and may stop.", ["Free space now, for example by deleting old snapshots or disks that are not used.", "Ask someone who knows Ceph before you change a limit."]),
    "OSDMAP_FLAGS": ("A switch of Ceph is set", "For example noout or norebalance: Ceph does not react as usual. That is normal during maintenance.", ["Is somebody working on it? If not, somebody may have forgotten to take the switch back."]),
    "OSD_SLOW_PING_TIME_BACK": ("The Ceph network between nodes is slow", "Writing takes longer, and disks may be taken for failed.", ["Look at the switch ports, cables and the load of the Ceph network."]),
    "OSD_SLOW_PING_TIME_FRONT": ("The network to the Ceph disks is slow", "Reading and writing take longer.", ["Look at the switch ports, cables and the load of that network."]),
    "SLOW_OPS": ("Some requests take very long", "Virtual machines on this storage may hang for moments.", ["Look at which disk is named. One slow disk slows everybody down.", "Look at the load and at the network of Ceph."]),
    "BLUESTORE_SLOW_OP_ALERT": ("A disk answers slowly", "It may be about to fail.", ["Look at the state of the disk (SMART) and at its log."]),
    "PG_AVAILABILITY": ("Some data cannot be reached now", "Virtual machines whose data is there hang until it is back.", ["Which disks or nodes are down? Bring them back first.", "Do not delete or create anything until this is solved."]),
    "PG_DEGRADED": ("Some data has fewer copies than wanted", "It is still there. Until the copies are complete, another failure is more dangerous.", ["If disks are down, bring them back.", "Otherwise wait: Ceph makes the copies by itself. The progress should move."]),
    "PG_DEGRADED_FULL": ("Copies cannot be made because disks are full", "The data has fewer copies than wanted, and that stays so.", ["Free space or add disks soon."]),
    "PG_DAMAGED": ("Copies of some data differ", "A copy is damaged, usually because of a failing disk.", ["Look at which disk is named, and at its state (SMART).", "A repair should be started by a person who has seen the reason. NetMedic never does it."]),
    "PG_NOT_SCRUBBED": ("Some data was not checked for a long time", "Nothing is broken. A damaged copy would be found later than planned.", ["Usually the disks are too busy, or checks are only allowed at certain hours."]),
    "PG_NOT_DEEP_SCRUBBED": ("Some data was not thoroughly checked for a long time", "Nothing is broken. A damaged copy would be found later than planned.", ["Usually the disks are too busy, or checks are only allowed at certain hours."]),
    "PG_SLOW_SNAP_TRIMMING": ("Freeing the space of deleted snapshots is slow", "The space comes back later than usual.", ["Wait, or delete fewer snapshots at once."]),
    "POOL_NEAR_FULL": ("A pool is almost full", "When it is full, virtual machines on it cannot write any more.", ["Free space, or add disks."]),
    "POOL_NEARFULL": ("A pool is almost full", "When it is full, virtual machines on it cannot write any more.", ["Free space, or add disks."]),
    "POOL_FULL": ("A pool is full", "Virtual machines on it cannot write any more.", ["Free space now, for example by deleting what is not needed."]),
    "POOL_NO_REDUNDANCY": ("A pool keeps only one copy", "If one disk fails, its data is lost.", ["Is this intended? For virtual machines, three copies are usual."]),
    "POOL_TOO_FEW_PGS": ("A pool is divided into too few parts", "The disks may be filled unevenly.", ["The page Ceph > Pools in Proxmox shows the suggested number."]),
    "POOL_TOO_MANY_PGS": ("A pool is divided into too many parts", "The disks need more memory than necessary.", ["The page Ceph > Pools in Proxmox shows the suggested number."]),
    "TOO_FEW_PGS": ("There are too few placement groups", "The disks may be filled unevenly.", ["The page Ceph > Pools in Proxmox shows the suggested number."]),
    "TOO_MANY_PGS": ("There are too many placement groups for each disk", "The disks need more memory than necessary.", ["Is a disk or node missing? Otherwise look at Ceph > Pools."]),
    "POOL_APP_NOT_ENABLED": ("Ceph was not told what a pool is used for", "Nothing is broken.", ["Set the application of the pool, for example rbd."]),
    "RECENT_CRASH": ("A service of Ceph has crashed lately", "It was probably started again. If it comes back, there is a reason.", ["Look at \"ceph crash ls\" on a node. The warning stays until somebody has marked it as seen."]),
    "DEVICE_HEALTH": ("A disk may fail soon", "Ceph expects it from the values of the disk.", ["Plan to replace it."]),
    "LARGE_OMAP_OBJECTS": ("There are very large lists in a pool", "Some requests may be slow.", ["This mostly concerns object storage. The log names the pool."]),
    "AUTH_INSECURE_GLOBAL_ID_RECLAIM": ("An old client uses an insecure way to sign in", "Nothing is broken.", ["Update the clients, or restart guests that have run for very long."]),
    "AUTH_INSECURE_GLOBAL_ID_RECLAIM_ALLOWED": ("An insecure way to sign in is still allowed", "Nothing is broken.", ["When all clients are up to date, it can be forbidden."]),
    "FS_DEGRADED": ("A file system of Ceph is not complete", "Files on CephFS may not be reachable.", ["Look at the metadata servers under Ceph > CephFS."]),
    "MDS_ALL_DOWN": ("No metadata server is running", "Files on CephFS cannot be reached.", ["Look at the metadata servers under Ceph > CephFS."]),
    "MDS_INSUFFICIENT_STANDBY": ("There is no spare metadata server", "CephFS works, but nobody takes over when the metadata server fails.", ["Create a second metadata server."])}
OTHER = ("Ceph reports %s", "NetMedic does not know this message. The text of Ceph says more.", ["Look for the name of the message in the documentation of Ceph."])


def explain(key):
    head, meaning, look = CHECKS.get(key, OTHER)
    return {"title": head % key.replace("_", " ").lower() if "%s" in head else head, "meaning": meaning, "look": look}


def groups(states):
    """{"active+clean": 100, ...} as [{"name", "count", "text", "status"}] of the single states, the worst first. inactive: those without "active"."""
    out = {}
    for name, n in states.items():
        parts = set(name.split("+"))
        if "active" not in parts:
            parts.add("inactive")
        for p in parts:
            out[p] = out.get(p, 0) + n
    known, rank = {s[0]: s for s in STATES}, {"problem": 0, "attention": 1, "healthy": 2}
    return sorted(({"name": p, "count": n, "text": known.get(p, (p, "", "attention"))[1], "status": known.get(p, (p, "", "attention"))[2]} for p, n in out.items()), key=lambda x: (rank[x["status"]], -x["count"], x["name"]))


def leaves(tree):
    """The disks of the tree that Proxmox sends, each with its host."""
    out, todo = [], [(x, "") for x in rows(record(record(tree).get("root")).get("children"))]
    while todo and len(out) < 5000:
        x, host = todo.pop()
        if x.get("type") == "osd" or "children" not in x and str(x.get("name", "")).startswith("osd."):
            out.append((x, text(x.get("host"), 100) or host))
        name = text(x.get("name"), 100) if x.get("type") == "host" else host
        todo += [(y, name) for y in rows(x.get("children"))]
    return out


def read(service, online, old, now):
    """{"ceph": {...}, "osd": {...}, "pool": {...}} as rows for Virt.keep(), or {} if there is no Ceph."""
    before = old["ceph"].get("ceph")
    got = service.maybe("/cluster/ceph/status")
    if not isinstance(got, dict) or "health" not in got:
        if before and (now - (before["live"].get("asked") or 0) < KEEP_UNREAD):          # it was there: that nobody answers is a trouble of its own
            return {"ceph": {"ceph": ("Ceph", before["data"], dict(before["live"], status="unread"))}, "osd": again(old["osd"]), "pool": again(old["pool"])}
        return {}
    health, pg, osds, mons = record(got["health"]), record(got.get("pgmap")), record(got.get("osdmap")), record(got.get("monmap"))
    osds = record(osds.get("osdmap")) or osds
    mgr, quorum = record(got.get("mgrmap")), [text(x, 60) for x in got.get("quorum_names") or []]
    names = [text(x.get("name"), 60) for x in rows(mons.get("mons"))] or quorum
    checks = [dict(key=text(k, 60), severity=text(record(v).get("severity"), 20), text=text(record(record(v).get("summary")).get("message"), 300), muted=bool(record(v).get("muted")), detail=[text(d.get("message"), 200) for d in rows(record(v).get("detail"))][:20]) for k, v in sorted(record(health.get("checks")).items())]
    states = {text(x.get("state_name"), 100): number(x.get("count"), 0) for x in rows(pg.get("pgs_by_state"))}
    total, used = number(pg.get("bytes_total")), number(pg.get("bytes_used"))
    level = text(health.get("status") or health.get("overall_status"), 20)
    live = {"status": level, "asked": now, "read": number(pg.get("read_bytes_sec"), 0), "health": LEVEL.get(level, 1), "checks": checks, "quorum": quorum, "states": states, "groups": number(pg.get("num_pgs")), "disk": used, "maxdisk": total, "used": round(100.0 * used / total, 2) if total and used is not None else None,
            "stored": number(pg.get("data_bytes")), "wops": number(pg.get("write_op_per_sec"), 0), "rops": number(pg.get("read_op_per_sec"), 0), "write": number(pg.get("write_bytes_sec"), 0), "degraded": round(100.0 * number(pg.get("degraded_ratio"), 0), 3), "misplaced": round(100.0 * number(pg.get("misplaced_ratio"), 0), 3),
            "degraded_objects": number(pg.get("degraded_objects"), 0), "misplaced_objects": number(pg.get("misplaced_objects"), 0), "objects": number(pg.get("num_objects")), "recovery": number(pg.get("recovering_bytes_per_sec"), 0),
            "progress": [{"text": text(record(e).get("message"), 200), "share": round(100.0 * number(record(e).get("progress"), 0), 1)} for e in record(got.get("progress_events")).values()][:20],
            "manager": text(mgr.get("active_name"), 60) or next((text(x.get("name"), 60) for x in rows(mgr.get("active"))), ""), "standby": [text(x.get("name"), 60) for x in rows(mgr.get("standbys"))] or None, "osds": number(osds.get("num_osds")), "up": number(osds.get("num_up_osds")), "in": number(osds.get("num_in_osds"))}
    data = {"monitors": names, "flags": [], "id": text(got.get("fsid"), 40)}
    out = {"ceph": {"ceph": ("Ceph", data, live)}, "osd": again(old["osd"]), "pool": again(old["pool"])}
    tree = pools = None
    for n in online[:3]:                                   # any node that has Ceph can answer
        at = "/nodes/%s/ceph/" % service.part_of(n)
        tree = service.maybe(at + "osd")
        if tree is not None:
            pools = service.maybe(at + "pool")
            data["flags"] = sorted(f for f in text(record(tree).get("flags"), 300).split(",") if f in ("noout", "nodown", "noup", "noin", "norebalance", "norecover", "nobackfill", "noscrub", "nodeep-scrub", "pause", "full"))
            break
    if tree is not None:
        out["osd"] = {}
        for x, host in leaves(tree):
            n = number(x.get("id"))
            if not isinstance(n, int) or n < 0:
                continue
            up, waits = x.get("status") == "up", [number(x.get("apply_latency_ms")), number(x.get("commit_latency_ms"))]
            was = record(old["osd"].get("osd.%d" % n, {})).get("live", {})
            out["osd"]["osd.%d" % n] = ("osd.%d" % n, {"id": n, "host": host, "class": text(x.get("device_class"), 20), "size": number(x.get("total_space")), "weight": number(x.get("crush_weight")), "store": text(x.get("osdtype"), 20), "version": text(x.get("ceph_version_short"), 20)},
                                        {"status": "up" if up else "down", "in": bool(number(x.get("in"), 0)), "reweight": number(x.get("reweight")), "used": number(x.get("percent_used")), "disk": number(x.get("bytes_used")), "groups": number(x.get("pgs")), "latency": max([w for w in waits if w is not None] or [0]) if up else None, "apply": waits[0], "commit": waits[1],
                                         "up": 100.0 if up else 0.0, "since": was.get("since", now) if was.get("status") == ("up" if up else "down") else now})
        slow = [r[2]["latency"] for r in out["osd"].values() if r[2]["latency"] is not None]
        live["latency"] = round(sum(slow) / len(slow), 2) if slow else None
        live.update(osds=len(out["osd"]), up=sum(r[2]["status"] == "up" for r in out["osd"].values()), **{"in": sum(r[2]["in"] for r in out["osd"].values())})
        fill = [r[2]["used"] for r in out["osd"].values() if r[2]["in"] and r[2]["used"] is not None]
        live["spread"] = round(max(fill) - min(fill), 1) if len(fill) > 1 else None
        data["versions"] = sorted({r[1]["version"] for r in out["osd"].values()} - {""})
    if pools is not None:
        out["pool"] = {}
        for x in rows(pools):
            name, size, part, used = text(x.get("pool_name"), 100), number(x.get("size")), number(x.get("percent_used")), number(x.get("bytes_used"))
            erasure = x.get("type") == "erasure"
            whole = used / part if used and part else None          # raw bytes that this pool could fill; percent_used is a share from 0 to 1
            copies = size if size and not erasure else None
            out["pool"][name] = (name, {"id": number(x.get("pool")), "size": size, "min": number(x.get("min_size")), "groups": number(x.get("pg_num")), "autoscale": text(x.get("pg_autoscale_mode"), 10), "rule": text(x.get("crush_rule_name"), 60), "type": text(x.get("type"), 20), "for": sorted(text(k, 30) for k in record(x.get("application_metadata")))},
                                 {"disk": used, "used": round(100.0 * part, 2) if part is not None else None, "raw": whole and round(whole), "usable": round(whole / copies) if whole and copies else None, "stored": round(used / copies) if used is not None and copies else None, "free": round((whole - used) / copies) if whole and copies else None})
    live["usable"] = usable(live, out["pool"])
    return out


def usable(live, pools):
    """What really fits in, with all copies: the raw size divided by the copies of the biggest pool. An estimate."""
    best = max((p for p in pools.values() if p[1].get("size") and p[1].get("type") != "erasure" and not re.match(r"^\.", p[0])), key=lambda p: p[2]["disk"] or 0, default=None)
    if not best or not live["maxdisk"]:
        return None
    n = best[1]["size"]
    return {"copies": n, "pool": best[0], "total": round(live["maxdisk"] / n), "used": round((live["disk"] or 0) / n), "free": round((live["maxdisk"] - (live["disk"] or 0)) / n)}


def again(parts):
    """What was read before, as rows."""
    return {ref: (p["name"], p["data"], p["live"]) for ref, p in parts.items()}
