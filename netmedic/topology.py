"""The network map: which devices there are, and how they are connected as far as somebody or something says so.

Nothing here looks at the network. A connection comes from one of these, and the map always says from which:

  verified   a device has introduced itself at a port (LLDP, CDP), or a switch sees exactly this one device at a port
  defined    somebody has written it down, here or in NetBox
  inferred   it follows from something else, for example from the name that a port was given
  unknown    two ends exchange data, but nobody knows which way

A device without any of these stays without a line. That is no error: the page lists it as "connection not known".
"""
import json
import re

from . import makers, merakiwatch, unify, virtwatch
from .core import UserError
from .dashstore import among, line, only, words
from .netbox import port_key
from .parts import plain
from .permissions import allowed
from .widgets import Round
from .widgetslink import STATE

KINDS = [("internet", "Internet connection"), ("firewall", "Firewall"), ("router", "Router"), ("core", "Core switch"), ("switch", "Access switch"), ("access_point", "Wireless access point"), ("server", "Physical server"), ("vm", "Virtual machine"),
         ("container", "Container"), ("hypervisor", "Hypervisor"), ("cluster", "Cluster"), ("storage", "Storage appliance"), ("backup", "Backup server"), ("workstation", "Workstation"), ("printer", "Printer"), ("phone", "VoIP phone"), ("ups", "UPS"), ("camera", "Camera"), ("site", "Remote location"), ("other", "Other network device")]
BASES = [("verified", "Verified", "A device has introduced itself, or a switch sees it at a port."), ("defined", "Written down", "Somebody has entered it, here or in NetBox."),
         ("inferred", "Inferred", "It follows from something else, for example from the name of a port. It may be wrong."), ("unknown", "Way not known", "Both ends exchange data, but nobody knows which way it takes.")]
GROUPS = [("", "Not grouped"), ("location", "Location"), ("department", "Department")]
WORDS = [(r"firewall|\bfw\b", "firewall"), (r"\bcore\b|backbone|distribution", "core"), (r"hypervisor|esxi?\b|proxmox|vmware host|hyper-v host", "hypervisor"), (r"backup", "backup"), (r"router|gateway", "router")]
OF = {"laptop": "workstation"}
MOST_NODES, MOST_EDGES, MOST_PLACES = 500, 2000, 6000
_KEY = re.compile(r"^(?:(?:device|site|node|v|m):\d{1,11}|internet|here|gateway)$")
RANK = {b[0]: n for n, b in enumerate(BASES)}


def pair(a, b):
    return (a, b) if a < b else (b, a)


# --- what there is ------------------------------------------------------------------------------------------------------------------

def kind_of(d, record, chosen):
    """What a device is on the map. What somebody has chosen counts first, then what NetBox calls it, then its category."""
    if chosen:
        return chosen
    if record and record.get("kind") == "vm":
        return "vm"
    own = OF.get(d["category"], d["category"])
    if own in ("switch", "router", "server", "storage", "other"):
        for text in ((record or {}).get("role") or "", d["name"]):
            for pattern, kind in WORDS:
                if re.search(pattern, text, re.I) and (kind in ("core",)) == (own == "switch") and (kind != "backup" or own in ("server", "storage")) and (kind != "router" or own == "other") and (kind != "firewall" or own in ("router", "other")) and (kind != "hypervisor" or own in ("server", "other")):
                    return kind
    return own if own in dict(KINDS) else "other"


class Found:
    """The connections, one for each pair. What is known better replaces what is known less well; every source is named."""

    def __init__(self):
        self.edges = {}

    def add(self, a, b, basis, why, port=None, far=None, nic=None, **more):
        """port: at the end a. far: at the end b. nic: the number of the port whose state is that of the connection."""
        if a == b:
            return
        key = pair(a, b)
        e = self.edges.setdefault(key, {"a": key[0], "b": key[1], "basis": basis, "why": [], "said": {}, "nics": {}, "label": "", "speed": None})
        if RANK[basis] < RANK[e["basis"]]:
            e["basis"] = basis
        if why not in e["why"]:
            e["why"].append(why)
        for end, p in ((a, port), (b, far)):
            said = e["said"].setdefault(basis, {}).setdefault(end, [])
            if p and not any(port_key(p) == port_key(x) for x in said):
                said.append(p)
        if nic and nic not in e["nics"].setdefault(basis, []):
            e["nics"][basis].append(nic)
        for k, v in more.items():
            if v and not e.get(k):
                e[k] = v


def _settle(e):
    """Which ports a connection uses: what is known best counts. If what is written down and what a switch sees do not agree, the map says it."""
    best = lambda what: next((e[what][b] for b in RANK if e[what].get(b)), None)          # noqa: E731
    seen, written = {end: p for b in ("inferred", "verified") for end, p in e["said"].get(b, {}).items() if p}, e["said"].get("defined", {})
    clash = [(written[end], seen[end]) for end in seen if written.get(end) and not {port_key(p) for p in written[end]} & {port_key(p) for p in seen[end]}]
    ports = {}
    for b in reversed(list(RANK)):
        ports.update({end: p for end, p in e["said"].get(b, {}).items() if p})
    if clash and e["basis"] == "defined":                  # a port that was only guessed does not count against one that is written down
        ports.update({end: p for end, p in written.items() if p})
    return ports, best("nics") or [], "Written down is port %s, but the switch sees it at port %s." % (", ".join(clash[0][0]), ", ".join(clash[0][1])) if clash else ""


def _measured(r, rows, found, extra):
    """What the switches that are read with SNMP say about their neighbours."""
    ports = r.links.ports
    if not ports or not ports.on or not r.links.used():    # asking for the database would make the file
        return
    db = r.links.db
    by_mac = {d["mac"]: d["id"] for d in rows if d.get("mac")}
    by_ip = {}
    for d in rows:
        for a in {unify.plain_ip(d["address"]), unify.plain_ip(d.get("ip"))} - {""}:
            by_ip.setdefault(a, d["id"])
    by_name = {}
    for d in rows:
        for n in unify.names_of(d["name"], d["address"]):
            by_name.setdefault(n, set()).add(d["id"])
    names, setups, seen = {d["id"]: d["name"] for d in rows}, ports.setups(), []
    own = {x["mac"] for x in ports.own_cards() if x.get("mac")}

    def who(near):
        """The device that has introduced itself, if it is in the list."""
        same = by_name.get((near.get("name") or "").strip().lower().split(".")[0], set()) | set().union(*[by_name.get(n, set()) for n in unify.names_of(near.get("name"))] or [set()])
        return by_mac.get(near.get("mac")) or by_ip.get(near.get("address")) or (next(iter(same)) if len(same) == 1 else None)
    for n in db.all("SELECT id, device, name, note, state FROM nic ORDER BY device, id"):
        if n["device"] not in names or not (setups.get(n["device"]) or {}).get("on"):
            continue
        st, here = json.loads(n["state"] or "{}"), "device:%d" % n["device"]
        near, macs = st.get("near"), st.get("macs") or []
        behind = [by_mac[m] for m in macs if m in by_mac and by_mac[m] != n["device"]]
        if near:
            there = who(near)
            if there is None and near.get("name"):         # it is there, but nobody has entered it
                key = "near:" + re.sub(r"\W+", "-", near["name"].lower())[:60]
                extra.setdefault(key, {"id": key, "name": near["name"], "kind": {"access point": "access_point", "phone": "phone", "uplink": "switch"}.get(near.get("kind"), "other"), "text": near.get("text") or "", "address": near.get("address") or ""})
            far = "device:%d" % there if there else key if near.get("name") else None
            if far:
                found.add(here, far, "verified", "It has introduced itself at port %s (%s)." % (n["name"], near.get("by") or "LLDP"), n["name"], near.get("port"), n["id"])
                if near.get("kind") != "uplink":           # what is seen behind an access point or a phone is connected there, and what is behind another switch may be anywhere
                    seen += [(d, far, "inferred", "The switch sees it at the same port as %s." % (names.get(there) or near["name"]), None, None) for d in behind if d != there]
            continue
        if st.get("uplink"):
            continue
        if len(macs) == 1 and behind:
            seen.append((behind[0], here, "verified", "The switch sees this device, and only this one, at port %s." % n["name"], n["name"], n["id"]))
        elif len(macs) == 1 and macs[0] in own:
            found.add(here, "here", "verified", "The switch sees this server, and only it, at port %s." % n["name"], n["name"], None, n["id"])
        elif 1 < len(macs) <= 12:                          # several at one port: a small switch or a computer with virtual machines is in between
            seen += [(d, here, "inferred", "The switch sees it at port %s, together with %d other%s. Something nobody has entered may be in between." % (n["name"], len(macs) - 1, "" if len(macs) == 2 else "s"), n["name"], n["id"]) for d in behind]
        elif not macs:
            text = (n["note"] or st.get("alias") or "").strip().lower()
            named = by_name.get(text, set())
            if len(named) == 1 and st.get("oper") == 1 and next(iter(named)) != n["device"]:
                seen.append((next(iter(named)), here, "inferred", "Port %s has the name of this device." % n["name"], n["name"], n["id"]))
    best = {}
    for d, to, basis, *_ in seen:                          # only the closest one: a device is seen at every switch on its way
        best[d] = min(best.get(d, 9), RANK[basis])
    direct = {x for e in found.edges.values() for x in (e["a"], e["b"])}
    for d, to, basis, why, port, nic in seen:
        if RANK[basis] == best[d] and (basis == "verified" or "device:%d" % d not in direct):
            found.add(to, "device:%d" % d, basis, why, port, None, nic)


def _written(r, rows, records, by_ref, found):
    """The cables of NetBox, and on which computer a virtual machine runs."""
    x = r.links.services.get("netbox")
    if not x or not x.on or not r.links.used():
        return
    nics = {(n["device"], port_key(n["name"])): n for n in r.links.db.all("SELECT id, device, name FROM nic")}
    known = {d["id"] for d in rows}
    for p in x.rows("path"):
        c = unify.stored_json(p["data"])
        a, b = by_ref.get(c.get("a")), by_ref.get(c.get("b"))
        if a in known and b in known:
            one, two = nics.get((a, port_key(c.get("port") or ""))), nics.get((b, port_key(c.get("far") or "")))
            found.add("device:%d" % a, "device:%d" % b, "defined", "NetBox has this cable.", one["name"] if one else c.get("port"), two["name"] if two else c.get("far"), (one or two or {}).get("id"), speed=c.get("speed"), label=c.get("label"))
    hosts = {}
    for ref, c in records.items():
        if c.get("kind") == "device" and c.get("cluster") and by_ref.get(ref) in known:
            hosts.setdefault(c["cluster"], []).append(by_ref[ref])
    for ref, c in records.items():
        if c.get("kind") == "vm" and by_ref.get(ref) in known:
            vm, host = "device:%d" % by_ref[ref], by_ref.get(c.get("host"))
            if host in known:
                found.add("device:%d" % host, vm, "defined", "NetBox says that it runs on this computer.", way="host")
            elif len(hosts.get(c.get("cluster"), [])) == 1:
                found.add("device:%d" % hosts[c["cluster"]][0], vm, "inferred", "It belongs to the cluster %s, which has only this computer in NetBox." % c["cluster"], way="host")


def _health(nics, states):
    """How a connection is, as far as a port of it is read. Without one, nobody knows, and the map says so."""
    seen = [states[n] for n in nics if n in states]
    if not seen:
        return {"status": "untested", "text": "Nobody measures this connection."}
    up = [s for s in seen if s.get("oper") == 1]
    if not up:
        return {"status": "problem" if any(s.get("oper") == 2 and s.get("admin") != 2 for s in seen) else "untested", "text": "The port has no link." if any(s.get("admin") != 2 for s in seen) else "The port was turned off."}
    bad = [s for s in up if s.get("look") in ("fault", "warning")]
    best = max(up, key=lambda s: s.get("used") or 0)
    rate = {k: sum(s.get(k) or 0 for s in up) if any(s.get(k) is not None for s in up) else None for k in ("input", "output")}
    text = "; ".join(w for s in bad for w in s.get("words", [])) if bad else ""
    return dict(rate, status="problem" if any(s.get("look") == "fault" for s in bad) else "attention" if bad else "healthy", text=text or ("The port reports a fault." if bad else "It works."), used=best.get("used"), speed=sum(s.get("speed") or 0 for s in up) or None, links=len(up) if len(up) > 1 else None)


def build(app, who, now):
    """Everything the page needs, except where things are drawn."""
    r, db = Round(app, who, now), app.look.db
    rows, set_ = r.devices(), db.get("map", {})
    chosen, records, by_ref = set_.get("kinds", {}), {}, {}
    netbox = r.service("netbox")
    if netbox:
        records, (by_ref, _) = netbox.records(), unify.linked(r.links, "netbox")
    of = {d: records.get(ref) for ref, d in by_ref.items()}
    found, extra, nodes = Found(), {}, []
    for d in rows:
        key = "device:%d" % d["id"]
        nodes.append({"id": key, "name": d["name"], "kind": kind_of(d, of.get(d["id"]), chosen.get(key)), "location": d["location"], "department": d["department"], "status": STATE[d["status"]],
                      "state": d["status_text"], "address": d["address"] or d.get("ip") or "", "important": bool(d["important"]), "text": d["text"], "maker": makers.words(d["mac"]) if d["mac"] else "", "chosen": key in chosen})
    for n in db.all("SELECT * FROM node ORDER BY id"):
        nodes.append({"id": "node:%d" % n["id"], "name": n["name"], "kind": n["kind"], "location": n["site"], "department": n["department"], "status": "untested", "state": "Entered by hand. NetMedic does not measure it.", "address": "", "text": n["text"], "own": True})
    _measured(r, rows, found, extra)
    _written(r, rows, records, by_ref, found)
    virtwatch.on_map(r.links.virtual, nodes, found)
    merakiwatch.on_map(r.links, rows, nodes, found, now)
    _way_out(r, rows, nodes, found)
    nodes += [dict(x, location="", department="", status="untested", state="It introduces itself to a switch, but it is not in the list of devices.", stranger=True) for x in extra.values()]
    names, born = {n["id"]: n for n in nodes}, {"device:%d" % d["id"]: d["created"] for d in rows}
    hidden = []
    for e in db.all("SELECT * FROM edge ORDER BY id"):
        a, b = e["a"], e["b"]
        if a not in names or b not in names or any(x is not None and born.get(k) != x for k, x in ((a, e["born_a"]), (b, e["born_b"]))):
            continue                                       # one of them was deleted; if a new one got its number, the line is not its line
        if e["off"]:
            if found.edges.pop(pair(a, b), None):
                hidden.append({"a": a, "b": b, "who": e["who"], "time": e["time"]})
        else:
            found.add(a, b, "defined", "%s has entered it here." % e["who"], label=e["label"], speed=e["speed"])
            found.edges[pair(a, b)]["id"] = e["id"]
    states = {}
    settled = {k: _settle(e) for k, e in found.edges.items()}
    wanted = [n for _, nics, _ in settled.values() for n in nics]
    for i in range(0, len(wanted), 500):
        part = wanted[i:i + 500]
        states.update({x["id"]: json.loads(x["state"] or "{}") for x in r.links.db.all("SELECT id, state FROM nic WHERE id IN (%s)" % ",".join("?" * len(part)), *part)})
    edges = []
    for k, e in found.edges.items():
        ports, nics, clash = settled[k]
        h = e["live"] if e.get("live") and not nics else _health(nics, states)          # live: another system than SNMP tells how it is
        edges.append(dict({k: e[k] for k in ("a", "b", "basis", "why", "label")}, id=e.get("id"), way=e.get("way"), ports=ports, clash=clash, nics=nics, health=h["status"], state=h["text"], speed=h.get("speed") or e["speed"], documented=e["speed"] if h.get("speed") else None, **{k: h.get(k) for k in ("input", "output", "used", "links")}))
    linked = {x for e in edges for x in (e["a"], e["b"])}
    return {"nodes": nodes, "edges": sorted(edges, key=lambda e: (e["a"], e["b"])), "incidents": _incidents(r, names), "hidden": hidden, "kinds": KINDS, "bases": BASES, "groups": GROUPS, "loose": sum(n["id"] not in linked for n in nodes),
            "sources": {"snmp": bool(r.links.ports and r.links.ports.on and r.links.used()), "netbox": bool(netbox)}, "may": r.may("map")}


def cached(app, who, now):
    """The map as somebody sees it, made at most every ten seconds."""
    return app.look.shelf.get(("map", who["name"] if who.get("sites") is not None else "", allowed(who, "map")), 10, lambda: build(app, who, now))


def _way_out(r, rows, nodes, found):
    """This server, its router, the internet, and the other locations."""
    t, inner = r.monitor.targets.get("gateway"), r.monitor.targets.get("internet")
    said = {"healthy": "It answers.", "attention": "It answers, but slowly or not every time.", "problem": "It does not answer.", "untested": "Nobody measures it."}
    s = lambda x: (lambda state: (state, said[state]))(x.state() if x and r.monitor.on else "untested")
    ip = unify.plain_ip(t.ip) if t else ""
    here, router = r.s["site_name"] or "This location", None
    nodes.append({"id": "here", "name": "NetMedic, " + here, "kind": "server", "location": "", "department": "", "status": "healthy", "state": "This is the server that you are looking at.", "address": "", "text": "", "fixed": True})
    st = s(inner)
    nodes.append({"id": "internet", "name": "Internet", "kind": "internet", "location": "", "department": "", "status": st[0], "state": {"healthy": "It can be reached from here.", "attention": "It is slow, or not always reachable.", "problem": "It cannot be reached from here."}.get(st[0], st[1]), "address": "", "text": "", "fixed": True})
    if ip:
        router = next(("device:%d" % d["id"] for d in rows if ip in (unify.plain_ip(d["address"]), unify.plain_ip(d.get("ip")))), None)
        if not router and merakiwatch.router(r.links, ip) in {n["id"] for n in nodes}:
            router = merakiwatch.router(r.links, ip)
        if not router:
            router, st = "gateway", s(t)
            nodes.append({"id": "gateway", "name": "Router", "kind": "router", "location": "", "department": "", "status": st[0], "state": st[1], "address": ip, "text": "It is not in the list of devices.", "fixed": True})
        found.add(router, "internet", "inferred", "This server reaches the internet through this router. Whether something else is in between is not known.")
        if not any("here" in k for k in found.edges):
            found.add("here", router, "inferred", "It is the router of this server. Which switches are in between is not known.")
    for x in r.places()["sites"]:
        if x["id"]:
            nodes.append({"id": "site:%d" % x["id"], "name": x["name"], "kind": "site", "location": x["name"], "department": x.get("department") or "", "status": x["status"] if x["status"] in ("healthy", "attention", "problem", "maintenance") else "untested", "state": x.get("headline") or "", "address": "", "text": x.get("text") or "", "fixed": True})
            found.add("site:%d" % x["id"], "here", "unknown", "It sends reports to this NetMedic. Which way they take is not known.")


def _incidents(r, names):
    """The open incidents and which parts of the map they touch."""
    out = []
    from . import outagebook                               # it needs the map itself
    for c in r.cases()[:100]:
        suspect, title = None, plain("down", c["part"], c["name"])[0]
        if c["site"]:
            touched = {"site:%d" % c["site"]}
        else:
            keys = unify.keys_of(r.store, c)
            touched = {"device:%d" % d for ids in unify.devices_of(r.links, keys).values() for d in ids}
            suspect, lost, o = outagebook.touched(r.app, c)
            title = outagebook.titles(c, o)[0]
            touched |= lost
            touched |= {k if k != "dns" else "" for k in keys if k in ("internet", "gateway")} | {k for k in keys if k.startswith("site:")}
        out.append({"id": c["id"], "title": title, "suspect": suspect if suspect in names else None, "start": c["start"], "nodes": sorted(t for t in touched if t in names)})
    return out


# --- what administrators and everybody may change ----------------------------------------------------------------------------------------

def _there(app, who, now, *keys):
    """{key: when its device was entered} of things that are on the map."""
    out = {}
    for key in keys:
        if not isinstance(key, str) or not _KEY.match(key):
            raise UserError("choose two things that are on the map")
        kind, _, n = key.partition(":")
        r = app.monitor.store.one("SELECT created FROM device WHERE id = ? AND state = 'known'", int(n)) if kind == "device" else app.look.db.one("SELECT time AS created FROM node WHERE id = ?", int(n)) if kind == "node" else {"created": None} if kind != "site" or int(n) in app.monitor.names() else None
        if not r:
            raise UserError("that is no longer on the map")
        out[key] = r["created"] if kind == "device" else None
    return out


def connect(app, who, body, now):
    """A connection that an administrator enters, or a found one that is wrong ("off")."""
    only(body, "a", "b", "label", "speed", "off")
    a, b, db = body.get("a"), body.get("b"), app.look.db
    born = _there(app, who, now, a, b)
    if a == b:
        raise UserError("a device cannot be connected with itself")
    a, b = pair(a, b)
    speed, off = body.get("speed"), body.get("off", False)
    if speed is not None and (isinstance(speed, bool) or not isinstance(speed, (int, float)) or not 0 < speed <= 1e13) or not isinstance(off, bool):
        raise UserError("the speed must be a number of Mbit/s")
    if db.one("SELECT count(*) AS n FROM edge")["n"] >= MOST_EDGES:
        raise UserError("there can be at most %d connections entered by hand" % MOST_EDGES)
    db.write(("INSERT OR REPLACE INTO edge (id, a, b, born_a, born_b, label, speed, off, who, time) VALUES ((SELECT id FROM edge WHERE a = ? AND b = ?), ?, ?, ?, ?, ?, ?, ?, ?, ?)", (a, b, a, b, born[a], born[b], line(body, "label", 80, label="the text"), speed, int(off), who["name"], now)))


def disconnect(app, a, b):
    app.look.db.write(("DELETE FROM edge WHERE a = ? AND b = ?", pair(a, b)))


def node(app, who, body, now, key=None):
    """Something that is not in the list of devices, for example the box of a provider."""
    only(body, "name", "kind", "location", "department", "text")
    db, row = app.look.db, (line(body, "name", 60, True, "the name"), among(body, "kind", [k for k, _ in KINDS if k != "site"], "other"), line(body, "location", 60), line(body, "department", 60), words(body, "text", 300, "the description"))
    if key:
        if not db.one("SELECT id FROM node WHERE id = ?", key):
            raise UserError("that is no longer on the map")
        return db.write(("UPDATE node SET name = ?, kind = ?, site = ?, department = ?, text = ?, who = ?, time = ? WHERE id = ?", row + (who["name"], now, key)))
    if db.one("SELECT count(*) AS n FROM node")["n"] >= MOST_NODES:
        raise UserError("there can be at most %d things entered by hand" % MOST_NODES)
    return db.write(("INSERT INTO node (name, kind, site, department, text, who, time) VALUES (?, ?, ?, ?, ?, ?, ?)", row + (who["name"], now)))


def remove(app, key):
    k = "node:%d" % key
    app.look.db.write(("DELETE FROM node WHERE id = ?", (key,)), ("DELETE FROM edge WHERE a = ? OR b = ?", (k, k)), ("DELETE FROM place WHERE node = ?", (k,)))


def call_it(app, who, body, now):
    """What a device is drawn as."""
    only(body, "node", "kind")
    key, db = body.get("node"), app.look.db
    _there(app, who, now, key)
    kind, m = body.get("kind") or "", db.get("map", {})
    if kind and kind not in [k for k, _ in KINDS if k not in ("site", "internet")] or not str(key).startswith("device:"):
        raise UserError("bad request")
    kinds = m.get("kinds", {})
    kinds.pop(key, None)
    if kind:
        kinds[key] = kind
    db.put("map", dict(m, kinds=kinds))


# --- where things are drawn --------------------------------------------------------------------------------------------------------------------

def _layout(who, group, shared):
    return "%s|%s" % ("" if shared else who["name"].lower(), group)


def places(db, who, group):
    """{node: [x, y]} of this person's own arrangement, or of the one for everybody; and whose it is."""
    for shared in (False, True):
        rows = db.all("SELECT node, x, y FROM place WHERE layout = ?", _layout(who, group, shared))
        if rows:
            return {r["node"]: [r["x"], r["y"]] for r in rows}, "shared" if shared else "own"
    return {}, ""


def arrange(db, who, body):
    """Keep where somebody has moved things to. Without places: back to the automatic arrangement."""
    only(body, "group", "places", "shared")
    group, moved, shared = among(body, "group", [g for g, _ in GROUPS], ""), body.get("places"), body.get("shared", False)
    if not isinstance(shared, bool) or moved is not None and (not isinstance(moved, dict) or len(moved) > MOST_PLACES):
        raise UserError("bad request")
    if shared and "map" not in who["can"]:
        raise UserError("your account may not arrange the map for everybody")
    key, steps = _layout(who, group, shared), []
    for node_, at in (moved or {}).items():
        if not isinstance(node_, str) or not 1 <= len(node_) <= 100 or not isinstance(at, list) or len(at) != 2 or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not abs(v) < 1e6 for v in at):
            raise UserError("bad request")
        steps.append(("INSERT OR REPLACE INTO place VALUES (?, ?, ?, ?)", (key, node_, round(at[0], 1), round(at[1], 1))))
    if not moved or shared:
        steps.insert(0, ("DELETE FROM place WHERE layout = ?", (key,)))
    if shared:                                             # the own one is the same now
        steps.append(("DELETE FROM place WHERE layout = ?", (_layout(who, group, False),)))
    db.write(*steps)
