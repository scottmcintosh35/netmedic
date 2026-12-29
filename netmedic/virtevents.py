"""What happened between two readings of a cluster: started, stopped, moved, failed. And whether somebody wanted it.

Proxmox writes every order down as a task. A guest that stopped without one was not stopped by Proxmox; a move that nobody
ordered was made by High Availability. "expected" is 1 (ordered, or maintenance), 0 (not), or None when it cannot be known.
"""
import re

from .localtime import lasting

STOPS = ("qmstop", "qmshutdown", "vzstop", "vzshutdown", "qmsuspend", "vzsuspend", "qmreboot", "vzreboot", "qmpause", "hastop")
MOVES = ("qmigrate", "vzmigrate", "hamigrate", "harelocate")
NODE_STOPS = ("stopall", "suspendall", "migrateall")
AROUND, ORDER = 900, 1800                                  # seconds before a change in which an order belongs to it: for a guest, and for a node
STUCK = ("migrate", "relocate", "recovery", "fence", "request_start", "request_stop", "starting", "stopping", "request_start_balance", "deleting")
STUCK_AFTER, FLAPS, FLAP_TIME = 900, 3, 86400
WORDS = {"new": "New", "gone": "Removed", "started": "Started", "stopped": "Stopped", "moved": "Moved", "recovered": "Recovered by High Availability", "node-off": "Node not reachable", "node-on": "Node back", "quorum-lost": "Quorum lost", "quorum": "Quorum back", "manager": "High Availability manager", "ha-error": "High Availability failed",
         "ha-state": "High Availability", "maintenance": "Maintenance", "task": "Task failed", "ceph": "Ceph", "osd-down": "Ceph disk down", "osd-up": "Ceph disk back", "version": "Version changed", "restarted": "Restarted", "backup": "Backup"}


def orders(db, service, vmid, types, start, end):
    """The tasks of these kinds for a guest that ran in this time, the newest first."""
    return db.all("SELECT * FROM task WHERE service = ? AND ref IN (?, ?, ?) AND type IN (%s) AND start <= ? AND ifnull(end, ?) >= ? ORDER BY start DESC" % ",".join("?" * len(types)), service, str(vmid), "vm:%s" % vmid, "ct:%s" % vmid, *(list(types) + [end, end, start]))


def by_hand(user):
    """HA and the start of a node work as root@pam. A task of anybody else was ordered by a person or their tool."""
    return bool(user) and user != "root@pam"


def compare(service, old, new, tasks, now, first=False):
    """Write down what is different. old: {kind: {ref: part}}; new: the rows for Virt.keep()."""
    db, name = service.store, service.name
    if first:
        return
    say = lambda *a, **k: db.happened(name, now, *a, **k)          # noqa: E731
    a, b = old["cluster"].get("cluster", {}).get("live", {}), new["cluster"]
    since = a.get("time") or now
    title = next(iter(old["cluster"].values()))["name"] if old["cluster"] else service.set["label"]
    if a.get("quorate") and b["quorate"] is False:
        say("quorum-lost", title, "Fewer than half of the nodes see each other. Guests cannot be started or changed until enough nodes are back.", "problem", expected=False)
    elif a.get("quorate") is False and b["quorate"]:
        say("quorum", title, "Enough nodes see each other again.")
    if a.get("manager", {}).get("node") and b["manager"].get("node") and a["manager"]["node"] != b["manager"]["node"]:
        say("manager", title, "The manager of High Availability runs on %s now, before on %s." % (b["manager"]["node"], a["manager"]["node"]))

    off, care = set(), set()
    for ref, (_, d, x) in new["node"].items():
        p = old["node"].get(ref)
        if x.get("maintenance"):
            care.add(ref)
        if x["status"] != "online":
            off.add(ref)
        if not p:
            say("new", ref, "This node is new in the cluster.")
            continue
        was = p["live"]
        if was.get("maintenance") != x.get("maintenance") and was.get("maintenance") is not None:
            say("maintenance", ref, "The maintenance mode of High Availability was turned %s." % ("on" if x.get("maintenance") else "off"), part=p["id"], expected=True)
        if was.get("status") == "online" and x["status"] != "online":
            why = left_in_order(db, name, ref, was, since, now)
            x["ordered"] = bool(why)
            say("node-off", ref, why or "It stopped answering without an order in Proxmox. Its power, its network or the node itself may have failed.", "information" if why else "problem", part=p["id"], expected=bool(why))
        elif was.get("status") != "online" and x["status"] == "online":
            say("node-on", ref, "It is a part of the cluster again%s." % (" after %s" % lasting(now - was["gone"]) if was.get("gone") else ""), part=p["id"])
        elif x["status"] == "online" and was.get("uptime") and x.get("uptime") and x["uptime"] + 60 < was["uptime"]:
            say("restarted", ref, "The node was restarted.", part=p["id"], expected=bool(left_in_order(db, name, ref, was, since, now)))
        if x["status"] != "online":
            x.setdefault("ordered", was.get("ordered", False))
            x["gone"] = was.get("gone") or now
        if p["data"].get("version") and d.get("version") and p["data"]["version"] != d["version"]:
            say("version", ref, "Proxmox VE %s, before %s." % (d["version"], p["data"]["version"]), part=p["id"], expected=True)
        if p["data"].get("kernel") and d.get("kernel") and p["data"]["kernel"] != d["kernel"]:
            say("version", ref, "Kernel %s, before %s." % (d["kernel"], p["data"]["kernel"]), part=p["id"], expected=True)

    for ref, (label, d, x) in new["guest"].items():
        p = old["guest"].get(ref)
        if not p:
            if not d["template"]:
                say("new", label, "New on %s." % d["node"])
            continue
        was, before = p["live"], p["data"].get("node")
        if before and before != d["node"]:
            kind, text, expected = moved(db, name, d, before, was, since, now, before in off, before in care or before in {n for n, q in old["node"].items() if q["live"].get("maintenance")})
            say(kind, label, text, "attention" if expected is False else "information", part=p["id"], expected=expected)
            d["why"] = text
        if was.get("status") == "running" and x["status"] == "stopped":
            done = orders(db, name, d["vmid"], STOPS, since - AROUND, now)
            node = next((q for q in [new["node"].get(d["node"])] if q), None)
            planned = bool(done) or bool(node and (node[2].get("ordered") or left_in_order(db, name, d["node"], old["node"].get(d["node"], {}).get("live", {}), since, now)))
            x["wanted"] = not planned
            say("stopped", label, "%s ordered it in Proxmox." % done[0]["user"] if done else "Its node was shut down in order." if planned else "It stopped without an order in Proxmox. It may have been shut down from inside, or it has crashed.", "information" if planned else "attention", part=p["id"], expected=planned)
        elif was.get("status") == "stopped" and x["status"] == "running":
            say("started", label, "It runs on %s." % d["node"], part=p["id"])
        elif x["status"] == "running" == was.get("status") and was.get("uptime") and x.get("uptime") is not None and x["uptime"] + 60 < was["uptime"] and before == d["node"]:
            done = orders(db, name, d["vmid"], STOPS + ("qmstart", "vzstart", "qmreset"), since - AROUND, now)
            say("restarted", label, "%s ordered it in Proxmox." % done[0]["user"] if done else "It was restarted.", part=p["id"], expected=True if done else None)
        if x["status"] != "running" and x.get("wanted") and orders(db, name, d["vmid"], STOPS, max(x.get("since") or 0, since) - AROUND, now):
            x["wanted"] = False                            # the order was seen a little later than the stop

    for sid, (_, d, x) in new["ha"].items():
        p = old["ha"].get(sid)
        was = p["live"] if p else {}
        x["since"] = was.get("since", now) if was.get("state") == x["state"] else now
        if was.get("state") and was["state"] != x["state"]:
            if x["state"] == "error":
                say("ha-error", sid, "High Availability has given up on it: it could neither be started nor moved. Somebody has to look at it and disable it once to clear the error.", "problem", part=guest_of(old, sid), expected=False)
            elif x["state"] in ("fence", "recovery"):
                say("ha-state", sid, "Its node has failed. High Availability is starting it elsewhere.", "attention", part=guest_of(old, sid), expected=False)
            elif was["state"] == "error":
                say("ha-state", sid, "The error is over. Its state is %s now." % x["state"], part=guest_of(old, sid))

    for ref, (label, d, x) in new["osd"].items():
        p = old["osd"].get(ref)
        if p and p["live"].get("status") != x["status"]:
            say("osd-%s" % x["status"], ref, "On %s." % d["host"], "information" if x["status"] == "up" or d["host"] in care else "attention", part=p["id"], expected=None if x["status"] == "up" else d["host"] in care)
    p, q = old["ceph"].get("ceph"), new["ceph"].get("ceph")
    if p and q and p["live"].get("status") != q[2]["status"]:
        names = ", ".join(c["key"] for c in q[2]["checks"]) if q[2]["status"] != "unread" else ""
        text = {"HEALTH_OK": "Ceph is healthy again.", "unread": "Proxmox cannot read the state of Ceph any more."}.get(q[2]["status"], "Ceph reports %s%s." % (q[2]["status"], ": " + names if names else ""))
        say("ceph", title, text, {"HEALTH_OK": "information", "HEALTH_WARN": "attention"}.get(q[2]["status"], "problem"), part=p["id"])

    for t in tasks["new"]:
        failed = t["status"] and t["status"] != "OK" and not t["status"].upper().startswith("WARNING") and t["end"] and now - t["end"] < 86400
        if failed:
            part = next((old["guest"][r]["id"] for r in ("qemu/" + t["ref"], "lxc/" + t["ref"]) if r in old["guest"]), None)
            say("task", task_words(t), "%s: %s" % (t["node"], t["status"]), "attention", part=part, expected=False if t["type"] in MOVES else None)


def guest_of(old, sid):
    kind, _, vmid = sid.partition(":")
    p = old["guest"].get("%s/%s" % ("qemu" if kind == "vm" else "lxc", vmid))
    return p and p["id"]


def left_in_order(db, service, node, was, since, now):
    """Why a node is off, if somebody wanted it. "": nobody did, as far as Proxmox knows."""
    if was.get("maintenance") or was.get("ordered"):
        return "It is in maintenance."
    t = db.one("SELECT * FROM task WHERE service = ? AND node = ? AND type IN (%s) AND start BETWEEN ? AND ? ORDER BY start DESC" % ",".join("?" * len(NODE_STOPS)), service, node, *(list(NODE_STOPS) + [since - ORDER, now]))
    return "It was shut down or restarted in order: Proxmox stopped or moved its guests before." if t else ""


def moved(db, service, d, before, was, since, now, off, care):
    """(kind of the event, its text, expected) of a guest that runs on another node."""
    way = "From %s to %s" % (before, d["node"])
    done = orders(db, service, d["vmid"], MOVES, since - AROUND, now)
    hand = next((t for t in done if by_hand(t["user"]) or t["type"].startswith("ha")), None)
    if hand:
        return "moved", "%s. %s ordered it in Proxmox." % (way, hand["user"]), True
    if care:
        return "moved", "%s. High Availability has emptied the node for maintenance." % way, True
    if off:
        return "recovered", "%s. The node had failed, and High Availability started it again." % way, False
    if done and not d.get("ha"):
        return "moved", "%s. %s ordered it in Proxmox." % (way, done[0]["user"]), True
    if d.get("ha"):
        return "moved", "%s. Nobody ordered it, so High Availability has moved it." % way, False
    return "moved", "%s. Proxmox has no task for it." % way, None


NAMES = {"vzdump": "Backup", "qmigrate": "Migration", "vzmigrate": "Migration", "hamigrate": "Migration by High Availability", "harelocate": "Move by High Availability", "qmstart": "Start", "vzstart": "Start", "qmstop": "Stop", "vzstop": "Stop", "qmshutdown": "Shutdown", "vzshutdown": "Shutdown", "qmreboot": "Restart", "vzreboot": "Restart",
         "qmsnapshot": "Snapshot", "vzsnapshot": "Snapshot", "qmdelsnapshot": "Deleting a snapshot", "vzdelsnapshot": "Deleting a snapshot", "qmrollback": "Going back to a snapshot", "vzrollback": "Going back to a snapshot", "qmcreate": "Creating a virtual machine", "vzcreate": "Creating a container", "qmdestroy": "Deleting a virtual machine", "vzdestroy": "Deleting a container",
         "qmrestore": "Restore", "vzrestore": "Restore", "qmclone": "Clone", "vzclone": "Clone", "qmmove": "Moving a disk", "move_volume": "Moving a disk", "resize": "Resizing a disk", "aptupdate": "Looking for updates", "startall": "Starting all guests", "stopall": "Stopping all guests", "migrateall": "Moving all guests", "vncproxy": "Console", "vncshell": "Console", "spiceproxy": "Console", "termproxy": "Console",
         "srvstart": "Starting a service", "srvstop": "Stopping a service", "srvrestart": "Restarting a service", "srvreload": "Reloading a service", "imgdel": "Deleting a volume", "imgcopy": "Copying a volume", "download": "Download", "cephcreateosd": "Creating a Ceph disk", "cephdestroyosd": "Removing a Ceph disk", "backup": "Backup", "verificationjob": "Verification", "verify": "Verification", "verify_group": "Verification", "verify_snapshot": "Verification",
         "garbage_collection": "Garbage collection", "prune": "Prune", "prunejob": "Prune", "prunegroup": "Prune", "syncjob": "Sync", "sync": "Sync", "reader": "Reading a backup", "logrotate": "Rotating logs", "tape-backup": "Tape backup", "tape-backup-job": "Tape backup", "acme-renew-cert": "Renewing the certificate", "auth-realm-sync": "Reading users"}


def task_words(t):
    head = NAMES.get(t["type"], t["type"])
    return "%s (%s)" % (head, t["ref"]) if t["ref"] else head


def tell(service, now):
    """Announce the events that people should hear of although nothing is down. Returns how many."""
    links, db = service.links, service.store
    due = db.all("SELECT * FROM event WHERE service = ? AND told = 0 AND time > ? ORDER BY id", service.name, now - 3600)
    db.write(("UPDATE event SET told = 1 WHERE service = ? AND told = 0", (service.name,)))
    if not service.set.get("incidents", True):
        return 0
    n = 0
    for e in due:
        moved_away = e["kind"] in ("moved", "recovered") and e["expected"] == 0
        failed = e["kind"] == "task" and re.match(r"^(Migration|Move by)", e["name"])
        if moved_away or failed:
            head = "%s: %s" % ("A guest was recovered" if e["kind"] == "recovered" else "A guest was moved unexpectedly" if moved_away else "A move has failed", e["name"])
            links.virtual.announce(service, now, "problem" if failed else "attention", head, e["text"], "virt-event:%s:%s" % (service.name, e["name"]), "#/virtual/ha")
            n += 1
    return n
