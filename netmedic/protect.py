"""Which guests are protected by a backup: each guest of the clusters, and the backups of it on the backup servers.

A backup only carries the number of its guest, and two clusters may use the same number. So a group of backups belongs to a
guest when that is certain: its cluster writes to exactly this datastore and namespace, or the name in the backup is right.
What is not certain is not guessed; a person can say it.

A verification says that the stored data is intact. It does not say that a restore works. Only a restore that was tried does.
"""
import fnmatch
import json
import os
from collections import Counter

from . import settings
from .connections import host_of
from .core import UserError
from .localtime import lasting
from .proxmox import bad_task
from .virtstore import DAY, HOUR

STATUS = {"protected": ("Protected", "healthy"), "overdue": ("Overdue", "problem"), "failed": ("Failed", "problem"), "never": ("Never backed up", "problem"), "bad": ("Verification failed", "problem"), "unverified": ("Verification overdue", "attention"),
          "excluded": ("Excluded", "untested"), "unknown": ("Unknown", "untested")}
ORDER = ("never", "failed", "bad", "overdue", "unverified", "unknown", "protected", "excluded")
# key: (name, hours until a backup is overdue, days until a verification is overdue or 0 for never, why)
POLICIES = {"critical": ("Critical", 26, 7, "Every day, and verified every week"), "standard": ("Standard production", 30, 30, "Every day, and verified every month"), "development": ("Development", 8 * 24, 0, "Every week"),
            "test": ("Test", 32 * 24, 0, "Every month"), "excluded": ("Excluded", 0, 0, "Needs no backup")}
HOW = {"manual": "Chosen by hand", "storage": "Its cluster writes to this datastore and namespace", "name": "The name in the backup is the name of the guest", "only": "No other guest has this number. The way was not confirmed"}
MOST_RULES = 100
RESTORE = "A verified backup is intact. Whether a restore works is only known after a restore was tried."


class Rules:
    """How old a backup may be, and which guest gets which policy. In protection.json."""

    def __init__(self, data):
        self.path = os.path.join(data, "protection.json")
        self.load()

    def load(self):
        self.set = {"default": "standard", "policies": {}, "rules": []}
        try:
            with open(self.path, encoding="utf-8") as f:
                self.set = self.clean(json.load(f))
        except FileNotFoundError:
            pass
        except (OSError, ValueError, UserError):
            pass                                           # the usual policies; nothing is hidden by that

    def policies(self):
        """{key: {"name", "hours", "verify", "text", "own"}}"""
        out = {k: {"name": n, "hours": h, "verify": v, "text": t, "own": False} for k, (n, h, v, t) in POLICIES.items()}
        for k, p in self.set["policies"].items():
            out[k] = dict(out.get(k) or {"text": "", "own": True}, name=p["name"], hours=p["hours"], verify=p["verify"])
        return out

    def clean(self, d):
        if not isinstance(d, dict) or set(d) - {"default", "policies", "rules"}:
            raise UserError("bad request")
        out = {"default": d.get("default", "standard"), "policies": {}, "rules": []}
        for k, p in (d.get("policies") or {}).items():
            if not isinstance(k, str) or not isinstance(p, dict) or k == "excluded" or not (k in POLICIES or k.startswith("own-") and k[4:].isdigit()) or len(out["policies"]) > 30:
                raise UserError("bad request")
            name, hours, verify = (p.get(x) for x in ("name", "hours", "verify"))
            if not isinstance(name, str) or not 0 < len(name.strip()) <= 60:
                raise UserError("a policy needs a name")
            if isinstance(hours, bool) or not isinstance(hours, int) or not 1 <= hours <= 9000 or isinstance(verify, bool) or not isinstance(verify, int) or not 0 <= verify <= 400:
                raise UserError("%s: a backup may be 1 to 9000 hours old, and a verification 0 to 400 days" % name)
            out["policies"][k] = {"name": name.strip(), "hours": hours, "verify": verify}
        known = set(POLICIES) | set(out["policies"])
        if out["default"] not in known:
            raise UserError("that policy does not exist")
        rules = d.get("rules") or []
        if not isinstance(rules, list) or len(rules) > MOST_RULES:
            raise UserError("there can be at most %d rules" % MOST_RULES)
        for r in rules:
            if not isinstance(r, dict) or r.get("policy") not in known or r.get("by") not in ("tag", "pool", "name", "cluster") or not isinstance(r.get("value"), str) or not 0 < len(r["value"].strip()) <= 120:
                raise UserError("a rule needs a tag, pool, name or cluster, and a policy")
            out["rules"].append({"by": r["by"], "value": r["value"].strip(), "policy": r["policy"]})
        return out

    def save(self, d):
        new = self.clean(d)
        settings.write_json(self.path, new)
        self.set = new

    def policy_of(self, guest, own):
        """(key, why). own: what somebody has chosen for this guest."""
        if own and own in self.policies():
            return own, "Chosen for this guest"
        d = guest["data"]
        for r in self.set["rules"]:
            v = r["value"].lower()
            if r["by"] == "tag" and v in [t.lower() for t in d.get("tags", [])] or r["by"] == "pool" and v == (d.get("pool") or "").lower() or r["by"] == "name" and fnmatch.fnmatchcase(guest["name"].lower(), v) or r["by"] == "cluster" and v == guest["service"].lower():
                return r["policy"], "By the rule: %s %s" % (r["by"], r["value"])
        return self.set["default"], "The usual policy"


def pair(guests, groups, clusters, servers, chosen):
    """({number of a guest: [(group, why)]}, [(group, [numbers of guests that it may belong to])], [groups without a guest]).

    clusters: {connection: its data}. servers: {connection of a backup server: the names of its host}. chosen: {(guest, group): yes or no}."""
    by_number = {}
    for g in guests:
        by_number.setdefault(("vm" if g["data"]["type"] == "qemu" else "ct", str(g["data"]["vmid"])), []).append(g)
    out, unsure, orphans = {}, [], []
    for b in groups:
        d = b["data"]
        fits = [g for g in by_number.get((d["type"], d["id"]), []) if chosen.get((g["id"], b["id"])) != 0]
        sure = [g["id"] for g in guests if chosen.get((g["id"], b["id"])) == 1]
        if sure:
            out.setdefault(sure[0], []).append((b, "manual"))
            continue
        if not fits:
            orphans.append(b)
            continue
        writes = {c for c, x in clusters.items() for t in x.get("targets") or [] if t["store"] == d["store"] and t["ns"] == d["ns"] and t["server"] in servers.get(b["service"], ())}
        here = [g for g in fits if g["service"] in writes] if writes else fits
        said = (d.get("said") or "").strip().lower()
        named = [g for g in here if said and g["name"].lower() in (said, said.split(",")[0].strip(), said.split(" ")[0])]
        if writes and not here:
            orphans.append(b)                              # the cluster that writes there has no such guest any more
        elif len(here) == 1 and writes and len(writes) == 1:
            out.setdefault(here[0]["id"], []).append((b, "storage"))
        elif len(named) == 1:
            out.setdefault(named[0]["id"], []).append((b, "name"))
        elif len(here) == 1 and not writes and not said:
            out.setdefault(here[0]["id"], []).append((b, "only"))
        else:
            unsure.append((b, [g["id"] for g in here]))
    return out, unsure, orphans


def judge(guest, groups, policy, tasks, known, now):
    """{"status", "text", "last", "age", ...} of one guest. groups: its groups of backups. tasks: its failed backups, the newest first. known: can its backups be known at all?"""
    d = guest["data"]
    made = d.get("made") if isinstance(d.get("made"), (int, float)) else None
    mine = [g for g in groups if g["live"].get("last") and not (made and g["live"]["last"] < made - 300)]          # an older backup belongs to a guest that had this number before
    best = max(mine, key=lambda g: g["live"]["last"], default=None)
    out = {"status": "unknown", "text": "", "last": best and best["live"]["last"], "age": best and now - best["live"]["last"], "store": best and best["data"]["store"], "ns": best and best["data"]["ns"], "server": best and best["service"], "group": best and best["id"], "size": best and best["live"].get("size"), "count": sum(g["live"].get("count") or 0 for g in mine),
           "verified": None, "checked": None, "failed": None}
    checked = max((g for g in mine if g["live"].get("checked")), key=lambda g: g["live"]["checked"], default=None)
    if checked:
        out.update(verified=checked["live"]["ok"], checked=checked["live"].get("checked_at") or checked["live"]["checked"])
    fault = next((t for t in tasks if t["start"] > (out["last"] or 0) and (not made or t["start"] >= made - 300)), None)
    if fault:
        out["failed"] = {"time": fault["start"], "text": fault["status"]}
    if policy["hours"] == 0:
        return dict(out, status="excluded", text="It was decided that this guest needs no backup.")
    if not best:
        if not known:
            return dict(out, text="No backup server is connected that could know about this guest, or it cannot be read now.")
        return dict(out, status="never", text="There is no complete backup of this guest on the connected backup servers.%s" % (" The last try failed: %s" % fault["status"] if fault else ""))
    late = out["age"] > policy["hours"] * HOUR
    if fault:
        return dict(out, status="failed", text="The last backup failed: %s The one before is %s old." % (fault["status"].rstrip(".") + ".", lasting(out["age"])))
    if out["verified"] is False:
        return dict(out, status="bad", text="The last verification found damaged data. A restore of that backup may fail.")
    if late and not known:
        return dict(out, status="unknown", text="The backup server cannot be read now. The last backup that is known is %s old." % lasting(out["age"]))
    if late:
        return dict(out, status="overdue", text="The last backup is %s old. The policy allows %s." % (lasting(out["age"]), lasting(policy["hours"] * HOUR)))
    if policy["verify"] and not (out["verified"] and now - out["checked"] <= policy["verify"] * DAY):
        first = min(g["live"].get("first") or now for g in mine)
        if out["checked"] or now - first > policy["verify"] * DAY:          # a guest whose first backup is younger could not be late
            return dict(out, status="unverified", text="%s The policy wants a verification every %s." % ("The last verification is %s ago." % lasting(now - out["checked"]) if out["checked"] else "None of its backups was ever verified.", lasting(policy["verify"] * DAY)))
    return dict(out, status="protected", text="The last backup is %s old%s." % (lasting(out["age"]), " and its data was verified" if out["verified"] else ""))


def servers_of(virtual):
    """{backup server: the names and addresses under which clusters may write to it}"""
    out = {}
    for x in virtual.all("pbs"):
        names = {host_of(a).lower() for a in x.addresses()}
        out[x.name] = names | {n.split(".")[0] for n in names if not n.replace(".", "").isdigit()}
    return out


def failures(db, services, since):
    """{(backup server, datastore, "vm/100"): [failed tasks, the newest first]}. The tasks of Proxmox Backup Server do not say which namespace they belong to."""
    from .pbs import GROUP
    out = {}
    for t in db.all("SELECT * FROM task WHERE type = 'backup' AND start > ? AND status IS NOT NULL AND status != 'OK' ORDER BY start DESC", since):
        m = GROUP.search(t["ref"])
        if m and t["service"] in services and bad_task(t["status"]):
            out.setdefault((t["service"], t["ref"].split(":")[0], "%s/%s" % m.groups()), []).append(t)
    return out


def place(b):
    return b["service"], b["data"]["store"], "%s/%s" % (b["data"]["type"], b["data"]["id"])


def look(virtual, now):
    """Everything about the protection: {"rows", "unsure", "orphans", "counts", "policies", "servers"}."""
    db, rules = virtual.db, virtual.rules
    guests = [g for g in db.parts("guest") if not g["data"].get("template")]
    groups, stores = db.parts("bgroup"), db.parts("ds")
    clusters = {p["service"]: p["data"] for p in db.parts("cluster") if p["service"].startswith("pve-")}
    chosen = {(r["guest"], r["grp"]): r["yes"] for r in db.all("SELECT * FROM pairing")}
    own = {r["part"]: r for r in db.all("SELECT * FROM policy")}
    servers = servers_of(virtual)
    fresh = {x.name for x in virtual.all("pbs") if x.on and (lambda s: s["worked"] and now - s["worked"] < 3 * x.every() + 7200)(x.state())}
    listed = {p["service"] for p in db.parts("cluster") if p["live"].get("listed")} & fresh
    pairs, unsure, orphans = pair(guests, groups, clusters, servers, chosen)
    failed = failures(db, servers, now - 40 * DAY)
    same, number_of = {}, Counter(("vm" if g["data"]["type"] == "qemu" else "ct", g["data"]["vmid"]) for g in guests)
    for b in groups:
        same.setdefault(place(b), []).append(b["data"]["owner"])
    policies, rows, maybe = rules.policies(), [], {g for _, ids in unsure for g in ids}
    for g in guests:
        key, why = rules.policy_of(g, (own.get(g["id"]) or {}).get("policy"))
        policy = policies[key]
        mine = pairs.get(g["id"], [])
        tasks, doubt = [], []
        for b, _ in mine:
            k = place(b)
            for t in failed.get(k, []):                    # with several guests of this number, only the owner of the backups tells whose it was
                (tasks if len(same[k]) == 1 or t["user"] == b["data"]["owner"] and same[k].count(t["user"]) == 1 else doubt).append(t)
        kind = "vm" if g["data"]["type"] == "qemu" else "ct"
        for t in clusters.get(g["service"], {}).get("targets") or [] if not mine else []:          # it never succeeded, so there is no group yet
            for s, names in servers.items():
                k = (s, t["store"], "%s/%d" % (kind, g["data"]["vmid"]))
                if t["server"] in names:
                    (doubt if k in same or number_of[(kind, g["data"]["vmid"])] > 1 else tasks).extend(failed.get(k, []))
        tasks.sort(key=lambda t: -t["start"])
        r = judge(g, [b for b, _ in mine], policy, tasks, bool(listed) and (not mine or any(b["service"] in listed for b, _ in mine)), now)
        if r["status"] == "never" and g["id"] in maybe:
            r.update(status="unknown", text="There are backups with this number, but it is not certain that they are of this guest. Choose under \"Not certain\".")
        if doubt and max(t["start"] for t in doubt) > (r["last"] or 0):
            r["text"] += " A backup with this number has failed since then. Several guests have it, and the server does not say which one it was."
        rows.append(dict(r, id=g["id"], name=g["name"], vmid=g["data"]["vmid"], type=g["data"]["type"], cluster=g["service"], node=g["data"].get("node"), policy=key, policy_name=policy["name"], policy_why=why, how=mine[0][1] if mine else None, sizes=[b["id"] for b, _ in mine]))
    rows.sort(key=lambda r: (ORDER.index(r["status"]), r["name"].lower()))
    counts = {k: sum(r["status"] == k for r in rows) for k in STATUS}
    wanted = [r for r in rows if r["status"] not in ("excluded", "unknown")]
    return {"rows": rows, "unsure": unsure, "orphans": orphans, "counts": counts, "policies": policies, "stores": stores, "listed": sorted(listed), "share": round(100.0 * sum(r["status"] in ("protected", "unverified") for r in wanted) / len(wanted), 1) if wanted else None}


def odd(db, groups, now):
    """What is unusual: [{"kind", "group", "text"}] of sizes that changed much, backups that take much longer, and jobs that seem stuck."""
    out = []
    for g in groups:
        sizes = [s["size"] for s in g["data"].get("snaps", []) if s["whole"] and s["size"]]
        if len(sizes) >= 4:
            usual = sorted(sizes[1:8])[len(sizes[1:8]) // 2]
            if usual > 100 << 20 and not 0.5 <= sizes[0] / usual <= 2:
                out.append({"kind": "size", "group": g["id"], "service": g["service"], "name": g["data"]["said"] or g["name"], "text": "The last backup is %s than usual: %.1f GB, and before about %.1f GB." % ("much larger" if sizes[0] > usual else "much smaller", sizes[0] / 2.0 ** 30, usual / 2.0 ** 30)})
    runs = {}
    for t in db.all("SELECT * FROM task WHERE type = 'backup' AND start > ? ORDER BY start DESC", now - 30 * DAY):
        if t["end"] and t["status"] == "OK":
            runs.setdefault((t["service"], t["ref"]), []).append(t["end"] - t["start"])
        elif not t["end"] and now - t["start"] > 12 * HOUR:
            out.append({"kind": "stuck", "group": None, "service": t["service"], "name": t["ref"], "text": "This backup has been running for %s." % lasting(now - t["start"])})
    for (service, ref), times in runs.items():
        if len(times) >= 5:
            usual = sorted(times[1:15])[len(times[1:15]) // 2]
            if times[0] > 900 and times[0] > 2 * usual:
                out.append({"kind": "slow", "group": None, "service": service, "name": ref, "text": "The last backup took %s, and usually it takes about %s." % (lasting(times[0]), lasting(usual))})
    return out


def choose_policy(db, rules, guest, policy, who, now):
    if policy is not None and policy not in rules.policies():
        raise UserError("that policy does not exist")
    p = db.part(guest)
    if not p or p["kind"] != "guest":
        raise UserError("that guest no longer exists")
    db.write(("DELETE FROM policy WHERE part = ?", (guest,)) if policy is None else ("INSERT OR REPLACE INTO policy (part, policy, who, time) VALUES (?, ?, ?, ?)", (guest, policy, who, now)))


def choose_pair(db, guest, group, yes, who, now):
    """Somebody says that these backups are of this guest, that they are not, or (None) that NetMedic shall look itself."""
    g, b = db.part(guest), db.part(group)
    if not g or not b or g["kind"] != "guest" or b["kind"] != "bgroup" or yes not in (True, False, None):
        raise UserError("that guest or backup no longer exists")
    steps = [("DELETE FROM pairing WHERE guest = ? AND grp = ?", (guest, group))]
    if yes:
        steps.append(("DELETE FROM pairing WHERE grp = ? AND yes = 1", (group,)))
    if yes is not None:
        steps.append(("INSERT INTO pairing VALUES (?, ?, ?, ?, ?)", (guest, group, int(yes), who, now)))
    db.write(*steps)
