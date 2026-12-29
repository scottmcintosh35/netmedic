"""What depends on what: which parts of the network stop working when one of them fails.

The connections come from the network map, so each dependency has a basis: measured, written down, or only inferred. Somebody
can enter more, or turn a wrong one off. For the network, nobody has to say which way is the main one: whether a device is lost
is found by looking if it can still be reached from this server without the failed part. A second way counts by itself.

For everything else (power, host, storage, service) a dependency has a direction. "all": the thing stops when this one fails.
"one": it goes on as long as one of those marked in this way still works, such as a server with two power supplies.
"""
import json
import threading
import time

from . import journal, profiles, topology, unify, workflows
from .core import UserError
from .dashstore import among, flag, line, only
from .permissions import person

WAYS = [("network", "Network", "It is reached through this device."), ("power", "Power", "It gets its power from it, for example from a UPS."), ("host", "Host", "It runs on this computer."),
        ("storage", "Storage", "Its data is there."), ("service", "Service", "It needs this service or server to work.")]
NEEDS = [("all", "It stops when this one fails"), ("one", "One of several is enough")]
BASIS = dict({b[0]: b[1] for b in topology.BASES}, manual="Entered by hand")
CARRY = ("internet", "firewall", "router", "core", "switch", "access_point", "hypervisor", "phone", "site", "other")          # what passes on the data of others. A server with two network cards does not
HEAD = {"internet": 9, "firewall": 0, "router": 1, "core": 2, "switch": 3, "hypervisor": 4, "access_point": 5}          # from where a part of the map is looked at that this server is not connected with
MOST, MEMORY, FRESH = 5000, 14 * 86400, 300                # entries by hand; how long a connection is remembered that no switch sees any more; seconds until the map is read again
OWN = person("NetMedic", "administrator")


class Graph:
    """All parts and their dependencies at one moment. It does not change; a new one takes its place."""

    def __init__(self):
        self.nodes, self.links, self.needs, self.feeds = {}, {}, {}, {}          # links: {a: {b: about}}. needs: {child: [about]}. feeds: {parent: {children}}
        self.entered, self.off, self.level, self.roots, self._lost, self.time = {}, set(), {}, set(), {}, 0.0          # entered: {child: {parents}} of the network by hand; then only these count

    def node(self, key, name, kind, **more):
        self.nodes[key] = dict({"id": key, "name": name, "kind": kind, "location": "", "department": "", "status": "untested", "important": False}, **more)

    def link(self, a, b, basis, why, nics=(), old=None):
        about = {"basis": basis, "why": why, "nics": list(nics), "old": old}
        self.links.setdefault(a, {})[b] = self.links.setdefault(b, {})[a] = about

    def need(self, child, parent, way, basis, why, need="all", id=None):
        rows = self.needs.setdefault(child, [])
        rows[:] = [r for r in rows if (r["parent"], r["way"]) != (parent, way)] + [{"parent": parent, "way": way, "need": need, "basis": basis, "why": why, "id": id}]
        self.feeds.setdefault(parent, set()).add(child)

    # --- the way of the data

    def carries(self, key):
        return key in ("here", "gateway") or self.nodes[key]["kind"] in CARRY

    def _enter(self, a, b):
        """Does the way to b lead over a?"""
        if (b, a) in self.off or b in self.entered and a not in self.entered[b]:
            return False
        return self.carries(a) or not any(self.carries(x) for x in self.links.get(b, ()))          # behind a computer there is only what is connected nowhere else

    def finish(self):
        """Find out from where each part is reached. Called once, when everything is entered."""
        for child, parents in self.entered.items():
            for p in parents:
                if p not in self.links.get(child, {}):
                    self.link(child, p, "manual", ["Entered by hand."])
        self.level, self.roots = {}, set()
        order = ["here"] * ("here" in self.links) + sorted((k for k in self.links if k != "here"), key=lambda k: (HEAD.get(self.nodes[k]["kind"], 6), -len(self.links[k]), k))
        for root in order:
            if root not in self.level:
                self.roots.add(root)
                self._walk([root], set(), set(), self.level)
        self._lost = {}
        return self

    def _walk(self, start, bad, cut, level):
        for k in start:
            level[k] = 0
        while start:
            after = []
            for a in start:
                for b, about in self.links.get(a, {}).items():
                    if b not in level and b not in bad and self._enter(a, b) and not (cut and about["nics"] and cut.issuperset(about["nics"])):
                        level[b] = level[a] + 1
                        after.append(b)
            start = after

    def _starve(self, bad, power):
        """Add to bad what needs something of it, for power or for everything else. Was there anything?"""
        new = set()
        for child, rows in self.needs.items():
            if child not in bad and child not in new:
                groups = {}
                for r in rows:
                    if (r["way"] == "power") != power:
                        continue
                    if r["need"] == "one":
                        groups.setdefault(r["way"], []).append(r["parent"])
                    elif r["parent"] in bad or r["parent"] in new:
                        new.add(child)
                        break
                else:
                    if any(all(p in bad or p in new for p in ps) for ps in groups.values()):
                        new.add(child)
        bad |= new
        return bool(new)

    def lost(self, failed, cut=()):
        """Everything that stops when these fail, without the failed ones. cut: numbers of ports without a link."""
        key = (frozenset(failed), frozenset(cut))
        if key not in self._lost:
            if len(self._lost) > 3000:
                self._lost = {}
            first = {k for k in failed if k in self.nodes}
            bad = set(first)
            while self._starve(bad, True):                 # first those without power: a UPS that only cannot be reached any more still feeds what hangs on it
                pass
            while True:
                reach = {}
                self._walk([r for r in self.roots if r not in bad], bad, key[1], reach)
                new = {k for k in self.level if k not in reach and k not in self.roots and k not in bad}
                bad |= new
                if not self._starve(bad, False) and not new:
                    break
            self._lost[key] = frozenset(bad - first)
        return self._lost[key]

    def parents(self, key):
        """What it depends on directly: [{"parent", "way", "need", "basis", "why", "id"}]."""
        hand = self.nodes[key].get("hand", {})
        ups = [b for b in self.links.get(key, {}) if self._enter(b, key) and (b in hand or self.level.get(b, 1 << 30) < self.level.get(key, -1))]
        out = [{"parent": b, "way": "network", "need": "one" if len(ups) > 1 else "all", "basis": self.links[key][b]["basis"], "why": self.links[key][b]["why"], "old": self.links[key][b]["old"], "id": hand.get(b)} for b in ups]
        rows = {(r["parent"], r["way"]): r for r in self.needs.get(key, ())}
        return [dict(r, **{k: v for k, v in rows.pop((r["parent"], "network"), {}).items() if k in ("basis", "why", "need", "id")}) for r in out] + list(rows.values())

    def children(self, key):
        out = {b for b in self.links.get(key, {}) if self._enter(key, b) and self.level.get(b, -1) > self.level.get(key, 1 << 30)}
        return out | self.feeds.get(key, set())

    def above(self, key):
        """Everything that it depends on in some way, the nearest first."""
        seen, rows = {key}, [key]
        for k in rows:
            for r in self.parents(k):
                if r["parent"] not in seen:
                    seen.add(r["parent"])
                    rows.append(r["parent"])
        return rows[1:]

    def single(self, key):
        """The parts of which each alone takes this one down, the nearest first."""
        return [k for k in self.above(key) if key in self.lost((k,))]

    def edge_basis(self, child, over):
        """The weakest basis on the way from a part to the one above it: how sure is it that they belong together?"""
        rank = {"manual": 0, "verified": 0, "defined": 1, "inferred": 2, "unknown": 3}
        seen, rows, found = {child: "manual"}, [child], None
        for k in rows:
            if k == over:
                found = seen[k]
                break
            for r in self.parents(k):
                if r["parent"] not in seen:
                    seen[r["parent"]] = max(seen[k], r["basis"], key=lambda b: rank[b])
                    rows.append(r["parent"])
        return found

    def feeders(self, key, network=False):
        """What it needs in order to run, such as its UPS and what feeds that, nearest first. network: what was entered as its way instead."""
        seen, rows = {key}, [key]
        for k in rows:
            for r in self.needs.get(k, ()):
                if (r["way"] == "network") == network and r["parent"] not in seen:
                    seen.add(r["parent"])
                    rows.append(r["parent"])
        return rows[1:]

    def circle(self, child, parent, way="network"):
        """Would it be a circle if child needed parent in this way? A switch may get its power from a UPS that is reached
        through this switch: to run and to be reached are two things, and only a circle within one of them is a mistake."""
        if child == parent or child in self.feeders(parent, way == "network"):
            return True
        if way != "network" or parent not in self.level or parent in self.roots:
            return False
        reach = {}                                         # is the parent only reached through the child?
        self._walk([r for r in self.roots if r != child], {child}, set(), reach)
        return parent not in reach

    def fed(self, a, b):
        """Two parts that need each other: (the one that keeps the other running, the one through which that is reached), or None."""
        if b not in self.lost((a,)) or a not in self.lost((b,)):
            return None
        return (a, b) if a in self.feeders(b) else (b, a) if b in self.feeders(a) else None


# --- from the map to the graph --------------------------------------------------------------------------------------

def _services(app, g):
    """The saved services, and what people use on the status page: they need the parts that belong to them."""
    links, services = app.links, profiles.load(app.data)
    where = {}
    for k, n in g.nodes.items():
        if k.startswith("device:"):
            for a in n.get("addresses", ()):
                where.setdefault(a, []).append(k)
    for i, s in services.items():
        key, host = "service:" + i, workflows.split_target(s["address"])[0].lower()
        g.node(key, s["name"], "service", icon=s["icon"], address=host)
        found = where.get(unify.plain_ip(host) or host, [])
        if len(found) == 1:
            g.need(key, found[0], "service", "defined", ["It runs at the address of this device."])
    if app.look.usable():
        for o in app.look.db.all("SELECT id, name, icon, parts FROM offer ORDER BY position, id"):
            key = "offer:%d" % o["id"]
            g.node(key, o["name"], "business", icon=o["icon"])
            for p in json.loads(o["parts"]):
                p = "gateway" if p == "gateway" and "gateway" in g.nodes else _router(g) if p == "gateway" else p
                if p in g.nodes:
                    g.need(key, p, "service", "defined", ["It belongs to this service on the status page."])
    return links


def _router(g):
    """The device that is the router of this server."""
    return next((k for k in g.links.get("internet", {})), "gateway")


def _below(g, e):
    """(what needs the other, the other) of a connection to storage or to a backup server, or (None, None)."""
    rank = {"storage": 1, "backup": 0}
    a, b = (rank.get(g.nodes[k]["kind"], 2) for k in (e["a"], e["b"]))
    if a == b == 1:                                        # a storage on Ceph
        a, b = (0 if g.nodes[k]["name"].startswith("Ceph of ") else 1 for k in (e["a"], e["b"]))
    return (None, None) if a == b else (e["a"], e["b"]) if a > b else (e["b"], e["a"])


def build(app, now, extra=None):
    """The graph of now. extra: an entry by hand that is only tried out."""
    data, g, store = topology.build(app, OWN, now), Graph(), app.monitor.store
    rows = {"device:%d" % d["id"]: d for d in store.all("SELECT id, address, ip, created FROM device WHERE state = 'known'")}
    for n in data["nodes"]:
        d = rows.get(n["id"])
        own = {"addresses": {x for x in (unify.plain_ip(d["address"]), unify.plain_ip(d["ip"]), (d["address"] or "").lower()) if x}, "born": d["created"]} if d else {"addresses": set(), "born": None}
        g.node(n["id"], n["name"], n["kind"], location=n["location"], department=n["department"], status=n["status"], important=bool(n.get("important")), **own)
    db, seen, traces = app.look.db, {}, []
    hosts = {}
    for e in data["edges"]:
        if e["basis"] == "unknown":
            continue
        if e.get("way") in ("member", "storage", "service"):          # that is no way for data
            child, parent = _below(g, e)
            if e["way"] != "member" and child:
                g.need(child, parent, e["way"], e["basis"], e["why"])
            continue
        g.link(e["a"], e["b"], e["basis"], e["why"], e["nics"])
        if e.get("way") == "host":
            vm, host = (e["b"], e["a"]) if g.nodes[e["b"]]["kind"] in ("vm", "container") else (e["a"], e["b"])
            hosts.setdefault(vm, []).append((host, e["basis"], e["why"]))
        for me, other in ((e["a"], e["b"]), (e["b"], e["a"])):
            if e["nics"] and me in rows and other in rows:
                seen.setdefault(me, []).append([other, rows[other]["created"], e["basis"], e["nics"]])
    old = {r["node"]: r for r in db.all("SELECT * FROM trace")}
    for key, d in rows.items():                            # a switch forgets a device that is off: how it was connected is still known here
        r = old.get(key)
        if r and r["born"] != d["created"]:
            r = None
        if key in seen:
            text = json.dumps(sorted(seen[key]))
            if not r or r["data"] != text or now - r["last"] > 86400:
                traces.append(("INSERT OR REPLACE INTO trace VALUES (?, ?, ?, ?)", (key, d["created"], now, text)))
        elif r and not g.links.get(key):
            for other, born, basis, nics in json.loads(r["data"]):
                if other in rows and rows[other]["created"] == born and (other, key) not in g.off:
                    g.link(key, other, basis, ["No switch sees it now. It was connected there when it was seen last."], nics, r["last"])
    for vm, found in hosts.items():
        for host, basis, why in found:
            g.need(vm, host, "host", basis, why, "all" if len(found) == 1 else "one")
    for k in list(g.nodes):
        if g.nodes[k]["kind"] == "site" and "internet" in g.nodes and k not in g.links:
            g.need(k, "internet", "network", "inferred", ["Its reports arrive over the internet, as far as nobody has entered another way."])
    _services(app, g)
    if traces and extra is None:
        for i in range(0, len(traces), 500):
            db.write(*traces[i:i + 500])
        db.write(("DELETE FROM trace WHERE last < ?", (now - MEMORY,)))
    # What somebody has entered comes last: it has the last word.
    by_hand = [r for r in entries(app, g)] + ([extra] if extra else [])
    if extra:
        by_hand = [r for r in by_hand[:-1] if (r["child"], r["parent"], r["way"]) != (extra["child"], extra["parent"], extra["way"])] + [extra]
    for r in by_hand:
        c, p, way = r["child"], r["parent"], r["way"]
        if r["off"]:
            if way == "network":
                g.off.add((c, p))
            g.needs[c] = [x for x in g.needs.get(c, ()) if (x["parent"], x["way"]) != (p, way)]
            if not any(x["parent"] == p for x in g.needs[c]) and c in g.feeds.get(p, ()):
                g.feeds[p].discard(c)
            continue
        why = ["%s has entered it.%s" % (r["who"], " " + r["note"] if r["note"] else "")]
        if way == "network":
            if r["need"] == "one":                         # one more way besides those that were found
                if p not in g.links.get(c, {}):
                    g.link(c, p, "manual", why)
                g.nodes[c].setdefault("hand", {})[p] = r.get("id")
                continue
            g.entered.setdefault(c, set()).add(p)          # this is the way, whatever else was found
        g.need(c, p, way, "manual", why, r["need"], r.get("id"))
    g.time = now
    return g.finish()


def entries(app, g=None):
    """What was entered by hand and still means the same things. g: only for parts that are in it."""
    if not app.look.usable():
        return []
    store = app.monitor.store
    born = {"device:%d" % d["id"]: d["created"] for d in store.all("SELECT id, created FROM device")} if store else {}
    out = []
    for r in app.look.db.all("SELECT * FROM dependency ORDER BY id"):
        if all(b is None or born.get(k) == b for k, b in ((r["child"], r["born_child"]), (r["parent"], r["born_parent"]))) and (g is None or r["child"] in g.nodes and r["parent"] in g.nodes):
            out.append(r)                                  # a new device may have got the number of a deleted one: then it is not about it
    return out


class Depends:
    """Keeps the graph up to date in the background. Whoever asks gets the last one at once."""

    def __init__(self, app):
        self.app, self.lock, self.graph, self.due, self.busy, self.took = app, threading.Lock(), None, 0.0, False, 0.0

    def dirty(self):
        """Something was changed: read the map again soon."""
        self.due = 0.0

    def tick(self, s, now):
        if not self.busy and time.monotonic() >= self.due and self.app.monitor.store and self.app.monitor.side and self.app.look.usable():
            self.busy, self.due = True, time.monotonic() + FRESH
            self.app.monitor.side.submit(self._run)
        return None

    def _run(self):
        try:
            self.renew(time.time())
        except UserError as e:
            journal.note("dependencies", e, "warning")
        except Exception:
            journal.trouble("dependencies")
        finally:
            self.busy = False

    def renew(self, now):
        with self.lock:
            began = time.monotonic()
            self.graph = build(self.app, now)
            self.took = time.monotonic() - began
        return self.graph

    def now(self):
        """The graph, made now if there is none yet."""
        return self.graph or self.renew(time.time())


# --- what an administrator enters -------------------------------------------------------------------------------------------

def save(app, who, body, now, key=None):
    """Add or change a dependency, or turn a found one off. A circle is refused."""
    only(body, "child", "parent", "way", "need", "off", "note")
    db, g = app.look.db, app.depends.renew(now)
    child, parent, way = body.get("child"), body.get("parent"), among(body, "way", [w[0] for w in WAYS], "network")
    if child not in g.nodes or parent not in g.nodes or str(child).startswith("near:") or str(parent).startswith("near:"):
        raise UserError("choose two things that are in the list of devices or on the map")
    if child == parent:
        raise UserError("nothing can depend on itself")
    if child in ("here", "internet") and way != "network" or parent.startswith("offer:"):
        raise UserError("this cannot depend on it")
    r = {"child": child, "parent": parent, "way": way, "need": among(body, "need", [n[0] for n in NEEDS], "all"), "off": int(flag(body, "off")), "note": line(body, "note", 200, label="the note"), "born_child": g.nodes[child].get("born"), "born_parent": g.nodes[parent].get("born"), "who": who["name"], "time": now}
    if key is not None and not db.one("SELECT 1 AS x FROM dependency WHERE id = ?", key):
        raise UserError("that dependency no longer exists")
    if key is None and db.one("SELECT count(*) AS n FROM dependency")["n"] >= MOST:
        raise UserError("there can be at most %d entries" % MOST)
    if not r["off"]:
        if g.circle(child, parent, way):
            raise UserError("That would be a circle: %s already depends on %s. If that is wrong, turn it off first." % (g.nodes[parent]["name"], g.nodes[child]["name"]))
        h, before = build(app, now, r), g.lost(())
        if h.lost(()) - before or any(child in h.feeders(x["parent"], x["way"] == "network") for x in h.needs.get(child, ())):
            raise UserError("That would be a circle, or it would leave %s without any way." % g.nodes[child]["name"])
    steps = [("DELETE FROM dependency WHERE id = ? OR child = ? AND parent = ? AND way = ?", (key or 0, child, parent, way)), ("INSERT INTO dependency (%s) VALUES (%s)" % (", ".join(r), ", ".join("?" * len(r))), list(r.values()))]
    new = db.write(*steps)
    app.depends.renew(now)
    return new


def remove(app, key, now):
    db = app.look.db
    if not db.one("SELECT 1 AS x FROM dependency WHERE id = ?", key):
        raise UserError("that dependency no longer exists")
    db.write(("DELETE FROM dependency WHERE id = ?", (key,)))
    app.depends.renew(now)


# --- for the pages --------------------------------------------------------------------------------------------------------------

def brief(g, key):
    n = g.nodes.get(key)
    return {"id": key, "name": n["name"], "kind": n["kind"], "status": n["status"], "location": n["location"], "department": n["department"]} if n else {"id": key, "name": key, "kind": "other", "status": "untested", "location": "", "department": ""}


def look(app, key, most=200):
    """One part: what it depends on, and what would stop with it."""
    g = app.depends.now()
    if key not in g.nodes:
        raise UserError("that is not on the map any more")
    lost = g.lost((key,))
    notes = {r["id"]: r["note"] for r in entries(app, g)}
    ups = [dict(r, **{"note": notes.get(r["id"], ""), "about": brief(g, r["parent"]), "way_text": next(w[1] for w in WAYS if w[0] == r["way"]), "basis_text": BASIS[r["basis"]], "id": r["id"]}) for r in g.parents(key)]
    offs = [dict(id=r["id"], about=brief(g, r["parent"]), way=r["way"], who=r["who"]) for r in entries(app, g) if r["off"] and r["child"] == key]
    return {"node": brief(g, key), "parents": ups, "off": offs, "single": [brief(g, k) for k in g.single(key)], "children": sorted((brief(g, k) for k in g.children(key)), key=lambda n: n["name"].lower())[:most],
            "lost": sorted((brief(g, k) for k in lost), key=lambda n: (n["kind"] not in ("business", "service"), n["name"].lower()))[:most], "lost_total": len(lost), "ways": WAYS, "needs": NEEDS, "time": g.time}


def listing(app, text="", page=0, size=50, by_hand=False):
    """The dependencies as a table."""
    g, rows, words = app.depends.now(), [], text.lower().split()[:8]
    if by_hand:
        rows = [{"child": brief(g, r["child"]), "parent": brief(g, r["parent"]), "way": r["way"], "need": r["need"], "basis": "manual", "off": bool(r["off"]), "id": r["id"], "note": r["note"], "why": [r["note"]] if r["note"] else [], "who": r["who"], "time": r["time"]} for r in entries(app, g)]
    else:
        notes = {r["id"]: r["note"] for r in entries(app, g)}
        for k in g.nodes:
            rows += [{"child": brief(g, k), "parent": brief(g, r["parent"]), "way": r["way"], "need": r["need"], "basis": r["basis"], "off": False, "id": r["id"], "why": r["why"], "note": notes.get(r["id"], "")} for r in g.parents(k)]
    if words:
        rows = [r for r in rows if all(w in " ".join((r["child"]["name"], r["parent"]["name"], r["child"]["location"], r["child"]["department"])).lower() for w in words)]
    rows.sort(key=lambda r: (r["child"]["name"].lower(), r["parent"]["name"].lower()))
    pages = max(1, (len(rows) + size - 1) // size)
    page = max(0, min(page, pages - 1))
    names = sorted(([k, n["name"], n["kind"]] for k, n in g.nodes.items() if not k.startswith("near:")), key=lambda x: x[1].lower())
    return {"rows": rows[page * size:(page + 1) * size], "total": len(rows), "page": page, "pages": pages, "ways": WAYS, "needs": NEEDS, "bases": BASIS, "time": g.time, "loose": sum(1 for k, n in g.nodes.items() if k not in g.links and k not in g.needs and k.startswith("device:")), "things": names if page == 0 else None}
