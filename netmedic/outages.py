"""Outages: which failures belong together, what probably caused them, and what they mean for people.

The monitoring tests each part by itself, and goes on with that whatever is decided here. This module looks at everything that
does not answer at the same time, asks the dependencies (depends.py) what they have in common, and makes one incident of it.

What was measured and what is only likely are never mixed: "confirmed" means that NetMedic has tested the cause itself, and it
did not answer. Everything else is a suspicion with a confidence, with the reasons for and against it.
All of this runs in the monitoring, which holds its lock; so nothing here waits for the network. Tests are done by other threads.
"""
import json
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from . import devices, incidents, journal, localtime, merakifind, notices, unify, virtwatch
from .core import UserError
from .parts import VIRTUAL, plain
from .reports import when

SEVERITIES = [("critical", "Critical"), ("high", "High"), ("medium", "Medium"), ("low", "Low")]
RANK = {k: n for n, (k, _) in enumerate(SEVERITIES)}
SURE = {"manual": 95, "verified": 95, "defined": 90, "inferred": 75, "unknown": 40}          # how sure a connection between two parts is
MOST = 500                                             # affected parts that are listed; all of them are counted
AGAIN, PROBE, CROWD = 20, 60, 100                      # seconds between two looks at an incident, and between two tests of a suspect; how many of the affected are tested
KIND = {"firewall": "firewall", "router": "router", "core": "core switch", "switch": "switch", "access_point": "access point", "server": "server", "vm": "virtual machine", "hypervisor": "virtualization host", "container": "container", "cluster": "cluster", "storage": "storage", "backup": "backup server",
        "workstation": "computer", "printer": "printer", "phone": "phone", "ups": "UPS", "camera": "camera", "service": "service", "business": "service for people", "site": "location", "internet": "internet connection", "other": "device"}
STEPS = {
    "ups": ["Look at the display of the UPS: does it run on battery, or is it off?", "Check the fuse and the power supply of the room.", "Check which devices are plugged into it."],
    "switch": ["Look whether the switch has power and whether its lights blink.", "Check the cable or fiber to the switch above it.", "Compare the port at the other end: does it have a link, or was it turned off?", "If it has power and no link, try another cable or another port before you restart it."],
    "firewall": ["Look whether the firewall has power, and whether its lights are as usual.", "Try to open its management page from the same network.", "If there is a second one, check whether it has taken over."],
    "access_point": ["Look whether the access point has light.", "Check whether its switch port has a link and gives power (PoE).", "Compare the consumption of all PoE devices with what the switch can give."],
    "hypervisor": ["Open the management page of the host, or look at its console.", "Check its power and its network cables.", "Look whether its virtual machines have started on another host."],
    "server": ["Look at the console of the server, or at its remote management.", "Check its power, its network cable and its switch port."],
    "storage": ["Look at the state of the disks and of the network connection of the storage.", "Do not restart it before you know why it does not answer: systems may still be writing to it."],
    "internet": ["Look whether the router reports a connection to the provider.", "Ask the provider whether there is an outage.", "If there is a second line, check whether it has taken over."],
    "site": ["Ask somebody there whether the internet works.", "If it does, check whether the computer with NetMedic is running."],
    "service": ["Check whether the server is running and whether the service was stopped or updated.", "Try it from another network segment. If it works there, look at the network in between."],
}
STEPS.update(container=["Look at the node: is the container running?", "Look at the last tasks of the container in Proxmox."], cluster=["Look which nodes are off.", "Check the network between the nodes (Corosync)."], core=STEPS["switch"], router=STEPS["firewall"], vm=["Look at the virtualization host: is the virtual machine running?", "Open its console there."] + STEPS["server"][1:])
OTHER = ["Look whether the device has power and whether its network cable is plugged in.", "Check the switch port that it is connected to.", "If it was moved or replaced on purpose, change it in the list of devices."]


def many(n, word):
    return "%d %s%s" % (n, word, "" if n == 1 else "es" if word.endswith("ch") else "s")


def words_of(confidence, confirmed):
    return "Confirmed" if confirmed else "Very likely" if confidence >= 85 else "Likely" if confidence >= 60 else "Possible"


class Outages:
    def __init__(self, app):
        self.app, self.monitor = app, app.monitor
        self.tried, self.trying, self.crowd, self.looked, self.next, self.begun = {}, set(), {}, {}, 0.0, time.monotonic()          # tried: {device: (when it was tested, is it there, since when)}
        self.known = None                                  # the devices as they were read last, for one round

    # --- parts of the monitoring and parts of the map

    @property
    def graph(self):
        """The dependencies, or None as long as they were not read. Never wait for them here: the monitoring goes on without."""
        return self.app.depends.graph

    def node(self, g, key):
        """The part of the map that a watched part is."""
        if key == "gateway" and key not in g.nodes:
            return next(iter(g.links.get("internet", {})), None)
        if key.partition(":")[0] in VIRTUAL:
            links = self.app.links
            key = virtwatch.node_of(links.virtual, key)
        return key if key in g.nodes else None

    def target(self, node):
        return self.monitor.targets.get(node) or self.virtual(node) or (self.monitor.targets.get("gateway") if self.graph and self.node(self.graph, "gateway") == node else None)

    def virtual(self, node):
        """The watched part of a cluster that is this part of the map."""
        for t in self.monitor.targets.values():
            if t.kind in VIRTUAL and virtwatch.node_of(self.app.links.virtual, t.key) == node:
                return t
        return None

    def feeds(self, g, p, q):
        """p keeps q running, and p is only reached through q, such as a UPS and its switch. Both are silent: is it p that has failed?
        Only what else hangs on p can tell: something of it has failed, and nothing of it answers."""
        since = max([t.down["start"] for t in (self.target(p), self.target(q)) if t and t.down] or [time.time() - 600])
        seen = {self.answers(k, since) for k in g.lost((p,)) - g.lost((q,)) - {p, q}}
        return False in seen and True not in seen

    def ways(self, g, node):
        """What alone can take this part down, the nearest first. Of two parts that need each other, only one can be the cause of the other."""
        out = []
        for up in g.single(node):
            two = g.fed(up, node)
            if not two or self.feeds(g, *two) == (two[0] == up):
                out.append(up)
        return out

    def above(self, t, keys, s):
        """The watched parts that t depends on, the nearest first. keys: those that the monitoring knows by itself."""
        g = self.graph
        if not g or not s["outage_detect"] or t.kind in ("gateway", "dns"):
            return keys
        start = "device:" + t.key.split(":")[1] if t.kind == "port" else t.key
        node, out = self.node(g, start), [k for k in keys if k.startswith("port:")]
        if not node:
            return keys
        if t.kind in VIRTUAL and node in self.monitor.targets:
            out.append(node)                               # the same computer, which is tested itself: one failure, not two
        for up in self.ways(g, node):
            x = self.target(up)
            if x and x is not t and x.key not in out and SURE[g.edge_basis(node, up) or "unknown"] >= s["outage_confidence"]:
                out.append(x.key)
        return out + [k for k in keys if k not in out]

    def together(self, t):
        """A part with several ways fails only when all of them have failed. Returns the last one of them, or None."""
        g = self.graph
        node = g and self.node(g, t.key)
        if not node or not self.monitor.targets:
            return None
        down = {self.node(g, x.key): x for x in self.monitor.targets.values() if x.down and x is not t and x.kind != "port"}
        down.pop(None, None)
        mine = g.lost((node,))
        down = {k: x for k, x in down.items() if k not in mine and k != node}
        if len(down) < 2 or node not in g.lost(tuple(sorted(down))):
            return None
        ups, every = set(g.above(node)), set(down) | {node}
        first = [x for k, x in down.items() if k in ups and k not in g.lost(tuple(sorted(every - {k})))]
        return max(first, key=lambda x: (x.down["start"], x.key)) if first else None

    # --- what belongs to one incident

    def hand(self, i):
        """What somebody has decided about this failure: {"into"} or None."""
        return self.monitor.store.one("SELECT * FROM outage_hand WHERE incident = ?", i["id"])

    def leader(self, t, i):
        """The part that stands for this incident: the one that failed first of those that are still down. None: it is this one."""
        if not i.get("cid") or i["kind"] != "down":
            return None
        rows = [x for x in self.monitor.targets.values() if x.down and x.down.get("cid") == i["cid"] and (x is t or not x.down.get("cause"))]          # what waits for another part stands for nobody, or both would wait for each other
        first = min(rows, key=lambda x: (x.down["start"], x.down["id"])) if rows else t
        return first if first is not t else None

    def told(self, i):
        """Was a message sent about this incident, which has not been taken back yet?"""
        return bool(i.get("cid") and self.monitor.store.one("SELECT 1 AS x FROM incident WHERE cid = ? AND id != ? AND alerted IS NOT NULL AND recovered IS NULL", i["cid"], i["id"]))

    def deciding(self, t, i, s, now):
        """Is it too early to say what has failed? Then a message waits for a moment, never for long."""
        if not s["outage_detect"] or t.kind not in ("device", "service") or i["kind"] != "down" or now - i["seen"] > 600:
            return False
        first = self.looked.setdefault(("first", i["id"]), now)
        if now - first > 180:
            return False
        g = self.graph
        if not g:
            return time.monotonic() - self.begun < 120
        node = self.node(g, t.key)
        near = [c for c in (self.ways(g, node) if node else ()) if c in g.nodes and not self.target(c)][:1]
        for c in near:
            lost = g.lost((c,))
            if any(x.misses and not x.down and self.node(g, x.key) in lost for x in self.monitor.targets.values()):
                return True
            d = self.device(c)
            if d and self.testable(d) and self.tried.get(c, (0,))[0] < i["start"]:
                return True                                # it is just being tested
        return False

    # --- flapping

    def flaps(self, target, s, now):
        n = self.monitor.store.one("SELECT count(*) AS n FROM incident WHERE target = ? AND kind = 'down' AND planned = 0 AND start > ?", target, now - s["flap_minutes"] * 60)["n"]
        return n if n >= s["flap_count"] else 0

    def again(self, t, now):
        """For how many seconds after its end a new failure still belongs to the same incident."""
        from . import settings
        s = settings.current()
        return max(incidents.AGAIN, s["flap_minutes"] * 60 if self.flaps(t.id, dict(s, flap_count=s["flap_count"] - 1), now) else 0)

    def unsettled(self, i, s, now):
        """Should the news that it works again still wait? Because it changes all the time, or because the rest of the incident is not over."""
        if i["kind"] != "down" or not i.get("cid"):
            return False
        if s["recovery_together"] and self.monitor.store.one("SELECT 1 AS x FROM cases WHERE id = ? AND end IS NULL", i["cid"]):
            return True
        last = self.monitor.store.one("SELECT max(end) AS t FROM incident WHERE cid = ?", i["cid"])["t"] or i["end"]
        return now - last < s["flap_quiet"] * 60 and bool(self.flaps(i["target"], s, last))

    # --- one round

    def tick(self, s, now):
        store = self.monitor.store
        if not store or time.monotonic() < self.next:
            return
        self.next, self.known = time.monotonic() + 5, None
        down = [(t, t.down) for t in self.monitor.targets.values() if t.down]
        g = self.graph
        if g and down and s["outage_detect"]:
            self.group(g, down, s, now)
        self.apart(s, now)
        rows = store.all("SELECT c.*, o.updated, o.level FROM cases c LEFT JOIN outage o ON o.cid = c.id WHERE c.site = 0 AND (c.end IS NULL OR o.cid IS NULL AND c.end > ? OR o.updated < c.end)", now - 86400)
        for c in rows:
            if c["end"] is not None or now - self.looked.get(c["id"], 0) >= AGAIN:
                self.looked[c["id"]] = now
                self.study(g, c, s, now)
        self.escalate(s, now)
        if len(self.looked) > 5000:
            self.looked = {k: v for k, v in self.looked.items() if now - v < 86400}

    # --- testing a suspect

    def device(self, node):
        """The row of a device in the list, or None."""
        if not node.startswith("device:"):
            return None
        if self.known is None:
            self.known = {}
        if node not in self.known:
            self.known[node] = self.monitor.store.one("SELECT * FROM device WHERE id = ?", int(node[7:]))
        return self.known[node]

    @staticmethod
    def testable(d):
        return bool(d["address"] or d["mac"] or d["ip"])

    def test(self, node, now):
        """Look for a device that nobody watches, because it may be the cause."""
        d = self.device(node)
        if d and self.testable(d) and node not in self.trying and now - self.tried.get(node, (0,))[0] >= PROBE and len(self.trying) < 10:
            self.trying.add(node)
            self.monitor.side.submit(self._test, node, d)

    def _test(self, node, d):
        try:
            there, _, _, ip = devices.look(d, None, 3)
            now, store = time.time(), self.monitor.store
            store.write(devices.seen(store, d, ip, now) if there else ("UPDATE device SET checked = ? WHERE id = ?", (now, d["id"])))
            old = self.tried.get(node)
            self.tried[node] = (now, there, old[2] if old and old[1] == there else now)
        except (OSError, UserError):
            self.tried[node] = (time.time(), None, time.time())
        except Exception:
            journal.trouble("outages")
        finally:
            self.trying.discard(node)

    def _crowd(self, rows):
        """Test the affected devices that nobody watches: how far does the outage reach?"""
        try:
            store = self.monitor.store

            def one(d):
                now = time.time()
                try:
                    there, ip = devices.look(d, None, 1)[::3]
                    return devices.seen(store, d, ip, now) if there else ("UPDATE device SET checked = ? WHERE id = ?", (now, d["id"]))
                except (OSError, UserError):
                    return "UPDATE device SET checked = ? WHERE id = ?", (now, d["id"])
            with ThreadPoolExecutor(16) as pool:
                store.write(*pool.map(one, rows))
        except UserError as e:
            journal.note("outages", e, "warning")
        except Exception:
            journal.trouble("outages")

    def answers(self, node, since):
        """Has this part answered after a moment? True, False, or None if it was not tested since then."""
        t = self.target(node)
        if t:
            if t.down or t.misses:
                return False
            return True if t.last and t.last["ok"] and t.begun >= since else None
        tried = self.tried.get(node)
        if tried and tried[0] >= since and tried[1] is not None:
            return bool(tried[1])
        d = self.device(node)
        if d and d["last"] and d["last"] >= since:
            return True
        return False if d and d["checked"] and d["checked"] >= since and d["last"] else None

    # --- a cause that nobody watches

    def group(self, g, down, s, now):
        """Failures without a watched cause: is there one thing that all of them need?"""
        free = []
        for t, i in down:
            node = self.node(g, t.key)
            if node and t.kind in ("device", "service", "site") and not i["cause"] and not i["planned"] and not self.hand(i) and not self.monitor.cause(t, s, i["start"])[0]:
                free.append((t, i, node))
        by = {}
        for t, i, node in free:
            for n, c in enumerate(self.ways(g, node)):
                if c in ("here", "internet") or self.target(c):
                    continue                               # what is watched has its say already
                by.setdefault(c, []).append((t, i, node))
                if n < 3 and now - i["start"] < 86400:
                    self.test(c, now)
        best = []
        for c, rows in by.items():
            first = max(i["start"] for _, i, _ in rows)
            near = [r for r in rows if first - r[1]["start"] <= s["outage_window"] * 60]          # those that failed at about the same time as the last one
            begin = min(i["start"] for _, i, _ in near)
            dead = self.answers(c, begin)
            if dead is True or len(near) < (1 if dead is False else s["outage_least"]):
                continue
            j = self.judge(g, c, {n for _, _, n in near}, begin, now)
            if j["confidence"] >= s["outage_confidence"] and not j["alive"]:
                best.append((-len(near), not j["confirmed"], len(g.lost((c,))), c, near, j))
        done = set()
        for _, _, _, c, near, j in sorted(best, key=lambda b: b[:4]):
            near = [r for r in near if r[1]["id"] not in done]
            if not near or len(near) < s["outage_least"] and not j["confirmed"]:
                continue
            done |= {i["id"] for _, i, _ in near}
            t, lead, _ = min(near, key=lambda r: (r[1]["start"], r[1]["id"]))
            for x, i, _ in near:
                if i["cid"] != lead["cid"]:
                    incidents.join(self.monitor.store, i, lead, "%s failed at about the same time, and both depend on %s." % (x.name, g.nodes[c]["name"]))
            self.note(lead["cid"], now, suspect=c, root_name=g.nodes[c]["name"], root_kind=g.nodes[c]["kind"])

    def judge(self, g, c, failed, begin, now):
        """How sure is it that c is the cause of what has failed? With the reasons."""
        lost, reasons, alive = g.lost((c,)), [], []
        name, watched = g.nodes[c]["name"], [k for k in lost if self.target(k)]
        dead = self.answers(c, begin)
        t = self.target(c)
        confirmed = dead is False and not (t and not t.down)
        if confirmed:
            reasons.append({"for": True, "sure": True, "text": "%s itself does not answer." % name})
        elif dead:
            reasons.append({"for": False, "sure": True, "text": "%s itself answers." % name})
        else:
            reasons.append({"for": None, "sure": True, "text": "NetMedic has not tested %s itself%s." % (name, "" if c.startswith("device:") and self.device(c) and self.testable(self.device(c)) else ", because it has no address to test")})
        weak = max((g.edge_basis(k, c) or "unknown" for k in failed), key=lambda b: -SURE[b]) if failed - {c} else "verified"
        behind = failed - {c}
        silent = {k for k in lost if self.answers(k, begin) is False} | behind
        alive = sorted(k for k in lost if k not in behind and self.answers(k, begin) is True)
        if behind:
            reasons.append({"for": True, "sure": True, "text": "%s that depend%s on it %s not answer." % (many(len(silent), "part"), "s" if len(silent) == 1 else "", "does" if len(silent) == 1 else "do")})
            reasons.append({"for": True, "sure": weak in ("verified", "manual"), "text": {"verified": "Switches have reported how they are connected.", "manual": "Somebody has entered how they are connected.", "defined": "The documentation says how they are connected; no switch has confirmed it.",
                                                                                         "inferred": "That they are connected like this is only assumed.", "unknown": "How they are connected is not known for sure."}[weak]})
        if alive:
            reasons.append({"for": False, "sure": True, "text": "%s behind it still answer%s: %s." % (many(len(alive), "part"), "s" if len(alive) == 1 else "", ", ".join(g.nodes[k]["name"] for k in alive[:5]))})
        extra = self.signs(g, c)
        reasons += extra
        if confirmed:
            confidence = SURE[weak]
        else:
            confidence = min(85, {0: 20, 1: 35, 2: 60, 3: 68, 4: 74}.get(len(silent), 80) + (10 if extra else 0) - (15 if weak == "inferred" else 5 if weak == "defined" else 0))
        if alive:
            confidence = min(confidence, max(10, confidence - 25 - 10 * len(alive)))
        return {"confidence": confidence, "confirmed": confirmed, "reasons": reasons, "alive": alive, "silent": silent, "watched": len(watched)}

    def signs(self, g, c):
        """What else speaks for it: a port without a link, a problem in Zabbix, a warning."""
        links, out = self.app.links, []
        if not links.used():
            return out
        nics = sorted({n for up in g.links.get(c, {}) for n in g.links[c][up]["nics"]})[:50]
        whose = {r["id"]: r for r in links.db.all("SELECT id, device, name, state FROM nic WHERE id IN (%s)" % ",".join("?" * len(nics)), *nics)} if nics else {}
        for p in g.parents(c):
            if p["way"] != "network" or p["parent"] not in g.links.get(c, {}):
                continue
            mine = [whose[n] for n in g.links[c][p["parent"]]["nics"] if n in whose and "device:%d" % whose[n]["device"] == p["parent"]]
            dark = [r for r in mine if unify.stored_json(r["state"]).get("oper") == 2]
            if mine and len(dark) == len(mine):
                out.append({"for": True, "sure": True, "text": "Port %s of %s, which leads to it, has no link." % (", ".join(r["name"] for r in dark), g.nodes[p["parent"]]["name"])})
        if c.startswith("device:"):
            key = int(c[7:])
            whose = unify.linked(links, "zabbix")[1].get(key) if links.services.get("zabbix") and links.services["zabbix"].on else None
            for r in links.db.all("SELECT name, start FROM problem WHERE host = ? AND end IS NULL AND suppressed = 0 ORDER BY severity DESC LIMIT 3", whose) if whose else ():
                out.append({"for": True, "sure": True, "text": "Zabbix reports about it since %s: %s." % (when(r["start"]), r["name"].rstrip("."))})
            for w in self.monitor.store.all("SELECT title, first FROM warning WHERE ended IS NULL AND link = ? LIMIT 3", "#/devices/%d" % key):
                out.append({"for": True, "sure": True, "text": "There is a warning since %s: %s." % (when(w["first"]), w["title"].rstrip("."))})
            for x in merakifind.about(links, key)[:3]:
                if not any(x["title"] in o["text"] for o in out):
                    out.append({"for": True, "sure": x["sure"] == "confirmed", "text": "Cisco Meraki shows since %s: %s." % (when(x["begun"]), x["title"].rstrip("."))})
        return out

    # --- the cause works again, and something does not

    def apart(self, s, now):
        """What is still down although its cause has worked again for some minutes becomes an incident of its own: nobody should overlook it."""
        store, by = self.monitor.store, {}
        for t in self.monitor.targets.values():
            if t.down and t.down.get("cid"):
                by.setdefault(t.down["cid"], []).append(t)
        if not by or not s["outage_grace"]:
            return
        ids = ",".join(str(int(c)) for c in by)
        for c in store.all("SELECT c.id, c.root, c.name, o.suspect AS cause, o.root_name FROM cases c JOIN outage o ON o.cid = c.id WHERE c.id IN (%s) AND o.suspect IS NOT NULL" % ids):
            t, since, left = self.monitor.targets.get(c["root"]), None, by[c["id"]]
            ended = store.one("SELECT max(i.end) AS t FROM incident i JOIN target t ON t.id = i.target WHERE i.cid = ? AND i.end IS NOT NULL AND t.key = ?", c["id"], c["root"])["t"]
            if c["cause"] == c["root"] or t and self.graph and self.node(self.graph, c["root"]) == c["cause"]:
                since = ended if t and not t.down and not t.misses else None
            else:
                tried, x = self.tried.get(c["cause"]), self.target(c["cause"])
                if x:                                      # it is watched, but was not the first that failed
                    tried = (now, not x.down and not x.misses, store.one("SELECT max(end) AS t FROM incident WHERE cid = ? AND target = ?", c["id"], x.id)["t"])
                since = tried[2] if tried and tried[1] and now - tried[0] < 600 else None
            left = [x for x in left if not x.goods]        # it is just coming back
            if since and now - since >= s["outage_grace"] * 60 and left:
                name = c["root_name"] or c["name"]
                new = incidents.split(store, [x.down for x in left], left[0], now, "%s still do%s not answer, although %s works again." % (", ".join(x.name for x in left[:5]) + (" and %d more" % (len(left) - 5) if len(left) > 5 else ""), "es" if len(left) == 1 else "", name))
                self.note(new, now, after=c["id"], detected=now)
                for x in left:
                    store.write(("UPDATE incident SET cause = NULL WHERE id = ?", (x.down["id"],)))
                    x.down["cause"] = None

    # --- everything about one incident

    def note(self, cid, now, **what):
        store = self.monitor.store
        store.write(("INSERT OR IGNORE INTO outage (cid, updated) VALUES (?, 0)", (cid,)), ("UPDATE outage SET %s WHERE cid = ?" % ", ".join(k + " = ?" for k in what), list(what.values()) + [cid]))

    def study(self, g, c, s, now):
        """Bring what is known about an incident up to date: the cause, the reasons, who is affected, how bad it is."""
        store = self.monitor.store
        o = store.one("SELECT * FROM outage WHERE cid = ?", c["id"]) or {}
        parts = [p for p in store.parts(c["id"]) if p["kind"] == "down"]
        if not parts:
            return
        begin = min(p["start"] for p in parts)
        old = unify.stored_json(o.get("data") or "{}")
        if not g or not s["outage_detect"]:
            basic = {"gateway": "critical", "internet": "critical", "dns": "high", "site": "high"}.get(c["part"], "medium")
            return self.note(c["id"], now, updated=now, total=max(len(parts), o.get("total") or 0), **({} if o.get("severity_by") else {"severity": o.get("severity") or basic}))
        failed = {n for n in (self.node(g, "device:" + p["key"].split(":")[1] if p["part"] == "port" else p["key"]) for p in parts) if n}
        root = o.get("suspect") if o.get("suspect") in g.nodes and o.get("suspect") != self.node(g, c["root"]) else self.node(g, c["root"])
        port = c["part"] == "port"
        if root and c["end"] is None and not port:         # by now it can be clear that not the switch has failed, but its UPS
            root = next((k for k in self.ways(g, root) if k in failed and g.fed(k, root)), root)
        if not root:                                       # such as the name lookup: it is on no map
            self.note(c["id"], now, updated=now, total=max(len(parts), o.get("total") or 0), confirmed=1, confidence=90, suspect=c["root"], root_name=c["name"], root_kind="service", **({} if o.get("severity_by") else {"severity": "high"}))
            return
        j = self.judge(g, root, failed, begin, now) if c["end"] is None or not old else dict(old, confidence=o["confidence"] or 0, confirmed=bool(o["confirmed"]), silent=set(), alive=[])
        if c["end"] is None and root in failed and not port:          # its own test has failed: that is measured, whatever is behind it
            j["confirmed"] = True
            j["confidence"] = max(j["confidence"], 90)
            through = next((k for k in g.single(root) if k in failed and (g.fed(root, k) or ("",))[0] == root), None)
            if through:
                j.update(confirmed=False, confidence=min(j["confidence"], 80), reasons=j["reasons"] + [{"for": None, "sure": True, "text": "%s is reached through %s, which does not answer either. So its silence alone does not prove that it has failed." % (g.nodes[root]["name"], g.nodes[through]["name"])}])
        elif c["end"] is None and o.get("confirmed") and o.get("suspect") == root and not j["confirmed"]:          # that it did not answer stays true, also when it is coming back
            again = "%s itself answers again by now." % g.nodes[root]["name"]
            j.update(confirmed=True, confidence=o["confidence"], reasons=[r for r in old.get("reasons", []) if r["text"] != again] + [{"for": None, "sure": True, "text": again}] * (self.answers(root, begin) is True))
        lost = (g.lost((root,)) if not port else frozenset()) | (failed - {root})
        where = {a["id"]: a for a in old.get("affected", [])}
        for k in lost:
            n, state = g.nodes[k], self.answers(k, begin) if c["end"] is None else None
            was = where.get(k)
            where[k] = {"id": k, "name": n["name"], "kind": n["kind"], "location": n["location"], "department": n["department"], "important": n["important"], "state": "silent" if state is False or k in failed and state is None else "answers" if state else was["state"] if was else "expected"}
        order = {"business": 0, "service": 1, "site": 2}
        rows = sorted(where.values(), key=lambda a: (order.get(a["kind"], 3), a["state"] != "silent", not a["important"], a["name"].lower()))
        total = max(len(where), o.get("total") or 0) if len(rows) >= MOST else len(where)
        me = g.nodes[root]
        everybody = rows + [{"location": me["location"], "department": me["department"], "kind": me["kind"]}]
        flat = lambda key: "|".join([""] + sorted({a[key] for a in everybody if a[key]}) + [""])
        flaps = max(self.flaps(t.id, s, now) if t else 0 for t in [self.monitor.targets.get(c["root"])])
        severity = o.get("severity") if o.get("severity_by") else min([self.rate(me, rows, c), o.get("severity") or "low"], key=RANK.get)
        steps = self.advise(g, root, j, port)
        if flaps and not o.get("flaps"):
            incidents.event(store, c["id"], now, "flapping", "It changes all the time: %d failures within %d minutes. Messages about it wait until it is quiet." % (flaps, s["flap_minutes"]))
        if o.get("said") != root and (len(failed) > 1 or not j["confirmed"]) and c["end"] is None:
            incidents.event(store, c["id"], now, "cause", "%s: %s (confidence %d %%)." % ("The cause is confirmed" if j["confirmed"] else "Suspected cause", me["name"], j["confidence"]))
        elif o.get("said") == root and j["confirmed"] and not o.get("confirmed") and c["end"] is None:
            incidents.event(store, c["id"], now, "cause", "The suspicion is confirmed: %s itself does not answer." % me["name"])
        self.note(c["id"], now, updated=now, suspect=root, said=root, root_name=me["name"], root_kind=me["kind"], confirmed=int(j["confirmed"]), confidence=j["confidence"], severity=severity, total=total, flaps=max(flaps, o.get("flaps") or 0),
                  places=flat("location"), departments=flat("department"), kinds=flat("kind"), data=json.dumps({"reasons": j["reasons"], "affected": rows[:MOST], "steps": steps, "place": me["location"], "department": me["department"]}))
        if c["end"] is None and len(lost) > len(failed) and now - self.crowd.get(c["id"], 0) >= 300:
            self.crowd[c["id"]] = now
            free = [d for d in (self.device(k) for k in sorted(lost) if k.startswith("device:") and not self.target(k)) if d and self.testable(d) and d["last"]][:CROWD]
            if free:
                self.monitor.side.submit(self._crowd, free)

    @staticmethod
    def rate(me, rows, c):
        """How bad is it? By what has failed and by how much hangs on it."""
        if c["planned"]:
            return "low"
        n, people = len(rows), any(a["kind"] == "business" for a in rows)
        if c["part"] in ("gateway", "internet") or me["kind"] in ("firewall", "core") or n >= 25 or people and n >= 5:
            return "critical"
        if c["part"] in ("dns", "site") or me["kind"] in ("switch", "router", "hypervisor", "storage", "ups") or n >= 5 or people:
            return "high"
        return "medium" if me.get("important") or n or me["kind"] in ("server", "service", "vm", "access_point") else "low"

    def advise(self, g, root, j, port=False):
        n, out = g.nodes[root], []
        if not j["confirmed"]:
            out.append("Check first whether %s works. NetMedic only suspects it." % n["name"])
        if port:
            out += ["Check the cable and the device at the other end of the port.", "Look at the errors of this port, and try another cable or another port."]
        else:
            out += STEPS.get(n["kind"], OTHER)
        ups = [p for p in g.parents(root) if p["parent"] not in ("here",)][:1]
        if ups and n["kind"] not in ("internet", "site"):
            out.append("It is connected to %s. Look there as well." % g.nodes[ups[0]["parent"]]["name"])
        return out

    # --- telling somebody else when nobody reacts

    def escalate(self, s, now):
        steps = [(n, s["escalate_after" if n == 1 else "escalate_again"], s["escalate_to" if n == 1 else "escalate_again_to"]) for n in (1, 2)]
        if not any(after for _, after, _ in steps):
            return
        store, alerts = self.monitor.store, self.monitor.alerts
        for c in store.all("SELECT c.*, o.level, o.severity, o.assignee, o.total, o.root_name, o.confirmed, o.confidence, o.detected FROM cases c JOIN outage o ON o.cid = c.id WHERE c.site = 0 AND c.end IS NULL AND c.planned = 0 AND c.acked IS NULL AND o.level < 2"):
            if RANK.get(c["severity"], 9) > RANK[s["escalate_least"]] or alerts.maintenance(c["root"], now):
                continue
            for n, after, to in steps:
                if after and c["level"] < n and now - (c["detected"] or c["start"]) >= after * 60:
                    head = self.headline(c)[0]
                    title = "Nobody has reacted: %s" % head
                    body = "%s.\nSince %s, and nobody has acknowledged it for %s.\n%s" % (head, when(c["start"]), localtime.lasting(after * 60), "\n".join(self.lines(c["id"])))
                    self.note(c["id"], now, level=n)
                    channels = alerts.channels()
                    if channels:
                        alerts.queue("escalation", "NetMedic: " + title, body + alerts.signature(), now, [{"event": "escalation", "level": n, "incident": c["id"], "severity": c["severity"], "start": c["start"]}], to=to)
                    notices.add(store, now, "outage", "problem", title, body, link="#/incidents/%d" % c["id"], tag="escalation:%d:%d" % (c["id"], n), site=0)
                    incidents.event(store, c["id"], now, "escalation", "Escalated, step %d: nobody had acknowledged it for %s.%s" % (n, localtime.lasting(after * 60), "" if channels else " No message was sent, because neither email nor webhook is turned on."))

    # --- words

    def headline(self, c):
        """(title, meaning) of an incident. A suspicion is named as one."""
        o = self.monitor.store.one("SELECT suspect, root_name, confirmed, confidence, total FROM outage WHERE cid = ?", c["id"])
        return titles(c, o)

    def lines(self, cid):
        """What a message says besides the plain fact."""
        o = self.monitor.store.one("SELECT o.*, c.part, c.root AS begun FROM outage o JOIN cases c ON c.id = o.cid WHERE o.cid = ?", cid) if cid else None
        if not o or not o["data"]:
            return []
        d, out = unify.stored_json(o["data"]), []
        if not o["confirmed"]:
            out.append("Suspected cause, not confirmed: %s (confidence %d %%)." % (o["root_name"], o["confidence"]))
        elif o["suspect"] not in (o["begun"], virtwatch.on_the_map(o["begun"]) if o["part"] in VIRTUAL else "") and o["begun"] != "gateway":
            out.append("Cause: %s does not answer." % o["root_name"])
        if o["total"]:
            kinds = Counter(KIND.get(a["kind"], "device") for a in d["affected"] if a["kind"] != "business")
            text = ", ".join(many(n, k) for k, n in kinds.most_common(5))
            out.append("What depends on it: %s." % (text if o["total"] <= MOST else "%d parts, among them %s" % (o["total"], text)) if text else "")
        services = [a["name"] for a in d["affected"] if a["kind"] == "business"]
        out += ["Services for people: %s." % ", ".join(services[:10])] * bool(services)
        for word, key in (("Locations", "places"), ("Departments", "departments")):
            names = [x for x in (o[key] or "").split("|") if x]
            out += ["%s: %s." % (word, ", ".join(names[:8]) + (" and %d more" % (len(names) - 8) if len(names) > 8 else ""))] * bool(names)
        return [x for x in out if x]


def titles(c, o):
    """(title, meaning) of an incident from what is stored about it."""
    head, meaning = plain("down", c["part"], c["name"])
    itself = o and c["part"] in VIRTUAL and virtwatch.on_the_map(c["root"])          # the same part, as the map calls it
    if o and o.get("root_name") and o.get("suspect") and o["suspect"] not in (c["root"], itself) and c["part"] != "port" and c["root"] != "gateway":
        if o["confirmed"]:
            return "%s does not answer" % o["root_name"], "%s and %s that depend%s on it cannot be reached." % (o["root_name"], many(o["total"], "part"), "s" if o["total"] == 1 else "")
        return "Several parts behind %s do not answer" % o["root_name"], "%s was the first. All of them depend on %s, which is suspected to be the cause; that is not confirmed." % (c["name"], o["root_name"])
    if o and (o.get("total") or 0) > 1 and c["part"] in ("device", "port") + VIRTUAL:
        meaning += " %s depend on it." % many(o["total"], "part")
    return head, meaning
