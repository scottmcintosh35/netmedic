"""Trace Connection: the known way from one device to the internet, hop by hop, with where each piece is known from and how sure it is.

It walks along the connections of the network map and never adds one. Where nothing says how it goes on, the way ends, and the page says so."""
import heapq
import json

from . import makers, merakiview, merakiwatch, reports, topology, unify
from .core import UserError
from .merakiports import CLASSES, classify
from .permissions import allowed

THROUGH = {"firewall", "router", "core", "switch", "access_point", "hypervisor"}          # only through these a way goes on
EXITS = ("internet",)
COST = {"verified": 1.0, "defined": 1.05, "inferred": 1.7}
SURE = {"verified": "Confirmed", "defined": "Written down", "inferred": "Probable"}


def trace(app, who, key, now):
    """The way from a device ("device:12", "m:3") or a client of Cisco Meraki (("N_1", "00:..."))."""
    d = topology.cached(app, who, now)
    nodes, start, first, view = {n["id"]: n for n in d["nodes"]}, key, None, merakiview.View(app, now, allowed(who, "people"))
    if not view.x.on:
        view.db = None
    client = _client(app, view, nodes, key)
    if isinstance(key, tuple):
        if not client:
            raise UserError("Cisco Meraki does not know this client any more")
        mine = next((n for n in nodes if n == "device:%d" % (view.own().get(key[1]) or {"id": 0})["id"]), None)
        start = mine or "client"
        if not mine:
            c = view.client(client)
            nodes["client"] = {"id": "client", "name": c["name"], "kind": "other", "status": c["status"], "state": c["state"], "address": c["ip"], "link": "#/meraki/clients?net=%s&mac=%s" % (key[0], key[1])}
    if start not in nodes:
        raise UserError("this device is not in the list, or your account may not see it")
    edges = {}
    for e in d["edges"]:
        if e["basis"] in COST:
            for a, b in ((e["a"], e["b"]), (e["b"], e["a"])):
                edges.setdefault(a, []).append((b, e))
    if client:
        first = _seat(view, client, nodes, start)
        if first and (start == "client" or not any(e["basis"] == "verified" for _, e in edges.get(start, []))):
            edges[start] = [(first[-1]["b"], first[-1])] if len(first) == 1 else [(first[0]["b"], first[0])]
            if len(first) == 2:
                edges.setdefault(first[1]["a"], []).insert(0, (first[1]["b"], first[1]))
    path, complete = _walk(view, nodes, edges, start)
    hops = [dict(_node(nodes[start]), link=None)]
    for to, e in path:
        hops[-1]["link"] = _link(app, view, nodes, hops[-1]["id"], to, e, client if len(hops) == 1 else None, now)
        hops.append(dict(_node(nodes[to]), link=None))
    ids = {h["id"] for h in hops}
    bad = next((i for i, h in enumerate(hops) if h["status"] == "problem" or h["link"] and h["link"]["status"] == "problem"), None)
    return {"now": now, "hops": hops, "complete": complete, "past": bool(first and client and not client["online"] and path), "gap": "" if complete else _gap(d, hops), "vlan": _vlan(view, client, hops, nodes[start]), "problem": _problem(hops, bad), "sure": all(h["link"]["basis"] == "verified" for h in hops if h["link"]),
            "incidents": [{"id": c["id"], "title": c["title"], "start": c["start"], "suspect": nodes[c["suspect"]]["name"] if c["suspect"] in ids else None} for c in d["incidents"] if ids & set(c["nodes"])], "map": start if start != "client" else None}


def _client(app, view, nodes, key):
    """What Meraki knows about the start as a client: its newest seat."""
    if not view.db:
        return None
    if isinstance(key, tuple):
        return view.db.one("SELECT * FROM client WHERE net = ? AND mac = ?", *key)
    d = app.monitor.store.one("SELECT mac FROM device WHERE id = ?", int(key[7:])) if key.startswith("device:") and key[7:].isdigit() and app.monitor.store else None
    return view.db.one("SELECT * FROM client WHERE mac = ? AND online = 1 ORDER BY last DESC LIMIT 1", d["mac"]) if d and d["mac"] and key in nodes else None


def _seat(view, c, nodes, start):
    """The first step of a client: straight to its switch or access point, or through the phone that it is probably plugged into."""
    dev = view.refs("dev").get(c["serial"])
    if not dev:
        return None
    to = next((n["id"] for n in nodes.values() if n.get("meraki") == dev["id"]), None)
    if not to:
        return None
    base = {"why": [], "ports": {}, "nics": [], "speed": None, "clash": "", "id": None}
    if not c["online"]:
        return [dict(base, a=start, b=to, basis="inferred", cls=CLASSES["history"], ports={to: [c["port"]]} if c["port"] else {}, why=["It is not connected now. Cisco Meraki saw it here last, %s." % reports.when(c["last"])], health="untested", state="Not connected now")]
    if not c["wired"]:
        return [dict(base, a=start, b=to, basis="verified", cls=CLASSES["wireless"], why=["Cisco Meraki says that it is connected to this access point."], health="healthy", state="Connected")]
    there = view.seats().get((c["serial"], c["port"]), [])
    port = view.refs("port").get("%s/%s" % (c["serial"], c["port"]))
    h = merakiwatch.port_health(port) if port else {"status": "untested", "text": "Not known"}
    k = classify(c, [o for o in there if o["mac"] != c["mac"]], port, bool(view.db.one("SELECT 1 AS x FROM wire WHERE a = ? AND aport = ?", c["serial"], c["port"])), view.macs())
    basis, why, between = k["basis"], k["why"], k["between"]
    last = dict(base, b=to, ports={to: [c["port"]]}, health=h["status"], state=h["text"])
    if not between:
        return [dict(last, a=start, basis=basis, cls=k["text"], why=[why])]
    own = view.own().get(between)
    middle = "device:%d" % own["id"] if own and "device:%d" % own["id"] in nodes else "between"
    if middle == "between":
        name = next(makers.short(o) for o in there if o["mac"] == between)
        nodes["between"] = {"id": "between", "name": name, "kind": "phone" if "phone" in str(((port or {}).get("live", {}).get("near") or {}).get("able")).lower() else "other", "status": "healthy", "state": "It is connected to the same port.", "address": "", "link": None}
    return [dict(base, a=start, b=middle, basis=basis, cls=k["text"], why=[why], health="untested", state="Nobody measures this connection."), dict(last, a=middle, basis="verified", cls=CLASSES["direct"], why=["It has introduced itself at port %s." % c["port"]])]


def _walk(view, nodes, edges, start):
    """The cheapest way out: [(to, edge)], and does it reach the internet. A connection that is only probable costs more than one that is certain."""
    best, before, todo, done = {start: 0.0}, {}, [(0.0, 0, start)], set()
    n = 0
    while todo:
        cost, _, at = heapq.heappop(todo)
        if at in done:
            continue
        done.add(at)
        if at in EXITS or at != start and nodes[at]["kind"] not in THROUGH and at != "between" and nodes[at]["kind"] != "phone":
            continue
        for to, e in edges.get(at, []):
            if to not in nodes or to == "here" or to.startswith("site:"):
                continue
            c = cost + COST[e["basis"]] + (0.5 if _resting(view, nodes[to]) else 0)
            if c < best.get(to, 1e9):
                best[to], before[to] = c, (at, e)
                n += 1
                heapq.heappush(todo, (c, n, to))
    goal = next((x for x in EXITS if x in best), None)
    if not goal:                                           # the farthest that is certain to be on the way: a firewall or router, else only the first switch
        out = [k for k in best if k != start and nodes[k]["kind"] in ("firewall", "router")]
        first = [k for k in best if k != start and nodes[k]["kind"] in THROUGH]
        core = [k for k in first if nodes[k]["kind"] == "core"]
        goal = min(out or core or first, key=best.get, default=None)
        if goal is None:
            goal = min((k for k in best if k != start and (k == "between" or nodes[k]["kind"] == "phone")), key=best.get, default=None)
    path = []
    while goal and goal != start:
        at, e = before[goal]
        path.append((goal, e))
        goal = at
    path.reverse()
    return path, bool(path) and path[-1][0] in EXITS or start in EXITS


def _resting(view, n):
    """Is it the appliance of a pair that does not carry the traffic now?"""
    p = next((x for x in view.parts("dev") if x["id"] == n.get("meraki")), None) if n.get("meraki") else None
    return bool(p and p["data"]["type"] == "appliance" and view.active(p) is False)


def _node(n):
    kinds = dict(topology.KINDS)
    link = n.get("link") or ("#/devices/%s" % n["id"][7:] if n["id"].startswith("device:") else "#/meraki/devices/%d" % n["meraki"] if n.get("meraki") else "#/virtual/part/%d" % n["part"] if n.get("part") else "#/monitor" if n["id"] in ("internet", "gateway") else None)
    return {"id": n["id"], "name": n["name"], "kind": n["kind"], "kind_text": kinds.get(n["kind"], "Device"), "status": n["status"], "state": n["state"], "address": n.get("address") or "", "page": link, "meraki": n.get("meraki")}


def _link(app, view, nodes, a, b, e, client, now):
    """One step, with everything that is known about it."""
    out = {"basis": e["basis"], "sure": SURE[e["basis"]], "why": e["why"], "cls": e.get("cls", ""), "status": e["health"], "state": e["state"], "port_a": "", "port_b": "", "speed": None, "duplex": "", "vlan": None, "voice": None, "trunk": False, "ssid": "", "power": None, "recv": None, "sent": None, "used": None, "speeds": None, "errors": [], "source": [], "checked": None, "clash": e.get("clash") or "", "loss": None, "delay": None}
    out["port_a"], out["port_b"] = (", ".join(str(p) for p in e["ports"].get(x, [])) for x in (a, b))
    said = " ".join(e["why"])
    for name, words in (("Cisco Meraki", "Meraki"), ("NetBox", "NetBox"), ("Proxmox VE", "Proxmox")):
        if words in said:
            out["source"].append(name)
    if e.get("nics"):
        out["source"].append("SNMP")
        rows = app.links.db.all("SELECT n.state, a.worked FROM nic n JOIN agent a ON a.device = n.device WHERE n.id IN (%s)" % ",".join("?" * len(e["nics"])), *e["nics"])
        for r in rows:
            st = json.loads(r["state"] or "{}")
            out.update(speed=st.get("speed") or out["speed"], duplex=st.get("duplex") or out["duplex"], vlan=st.get("vlan") or out["vlan"], trunk=out["trunk"] or bool(st.get("tagged")), recv=st.get("input"), sent=st.get("output"), used=st.get("used"), checked=max(out["checked"] or 0, r["worked"] or 0) or None)
    for x, end in ((b, "port_b"), (a, "port_a")):
        p = _port(view, nodes, x, out[end])
        if p:
            d, q = p["data"], p["live"]
            out["source"].append("Cisco Meraki")
            out.update(speed=(merakiview.speed(q.get("speed")) or out["speed"]), duplex=q.get("duplex") or out["duplex"], vlan=d.get("vlan"), voice=d.get("voice"), trunk=d.get("type") == "trunk", power=q.get("watts") if q.get("power") else None, recv=q["kbps"][2] * 1000 if q.get("kbps") else out["recv"], sent=q["kbps"][1] * 1000 if q.get("kbps") else out["sent"], errors=[t for t in (q.get("errors") or []) + (q.get("warnings") or []) if t not in merakiview.PLAIN],
                       checked=view.stale(view.refs("dev")[d["serial"]]["data"]["org"], "portstatus")[0] or out["checked"])
            most = max((v for v in (out["recv"], out["sent"]) if v is not None), default=None)          # each direction has the whole speed
            out["used"] = round(100 * most / out["speed"], 1) if most is not None and out["speed"] else out["used"]
            other = next((x for x in view.parts("dev") if x["id"] == nodes[a if end == "port_b" else b].get("meraki") and x["data"]["type"] == "wireless"), None)
            out["speeds"] = view.speeds(other) if other else None
            break
    if client:
        out["source"].append("Cisco Meraki")
        out["ssid"] = client["ssid"]
        out["vlan"] = int(client["vlan"]) if str(client["vlan"] or "").isdigit() else out["vlan"]
        out["checked"] = max(out["checked"] or 0, client["last"] or 0) or None
    if b == "internet" and nodes[a].get("meraki") and view.db:
        dev = next(p for p in view.parts("dev") if p["id"] == nodes[a]["meraki"])
        up = next((u for u in sorted(dev["live"].get("uplinks") or [], key=lambda u: u["status"] != "active") if u["status"] in ("active", "ready")), None)
        if up:
            out.update(port_a=up["port"].upper(), loss=up.get("loss"), delay=up.get("delay"), checked=view.stale(dev["data"]["org"], "uplinks")[0])
    if e["basis"] == "defined" and not out["source"]:
        out["source"].append("Entered by hand")
    out["source"] = list(dict.fromkeys(out["source"])) or ["NetMedic"]
    return out


def _port(view, nodes, key, name):
    dev = next((p for p in view.parts("dev") if p["id"] == nodes[key]["meraki"]), None) if view.db and nodes[key].get("meraki") else None
    return view.refs("port").get("%s/%s" % (dev["ref"], name)) if dev and name else None


def _vlan(view, client, hops, node):
    """The VLAN of the device itself, and what it is called."""
    link = hops[0]["link"]
    n = link and link["vlan"]
    if not n:
        return None
    if not client and link["voice"] and node["kind"] == "phone":
        return {"vlan": link["voice"], "name": "", "subnet": "", "voice": True, "sure": False}
    p = next((x for x in view.parts("vlan") if client and x["data"]["net"] == client["net"] and str(x["data"]["vlan"]) == str(n)), None)
    voice = bool(link["voice"]) and str(link["voice"]) == str(n)
    return {"vlan": n, "name": p["name"] if p else "", "subnet": p["data"]["subnet"] if p else "", "voice": voice, "sure": bool(client) or not link["trunk"]}


def _gap(d, hops):
    if len(hops) == 1:
        return "Nothing says how this device is connected. That is no fault: NetMedic only shows a connection when there is a source for it, such as a switch that is read with SNMP, Cisco Meraki, NetBox, or somebody who has entered it on the network map."
    return "How it goes on after %s is not known. NetMedic does not guess it. You can enter the connection on the network map." % hops[-1]["name"]


def _problem(hops, i):
    if i is None:
        return None
    h = hops[i]
    if h["status"] == "problem":
        return {"at": h["id"], "text": "%s is the first on this way with a problem: %s" % (h["name"], h["state"])}
    return {"at": h["id"], "text": "The connection between %s and %s has a problem: %s" % (h["name"], hops[i + 1]["name"], h["link"]["state"])}


def route(c, rest):
    """GET /api/trace/device:12 or /api/trace/client?net=&mac="""
    import re
    from .linkroutes import MISSING
    c.need("devices")
    c.need("technical details")
    if c.method != "GET":
        return MISSING
    if rest == "/client":
        mac = unify.clean_mac(c.get("mac")) or ""
        return trace(c.app, c.who, (c.get("net")[:80], mac), c.now)
    m = re.match(r"^/(?:device:|(?=\d))(\d{1,11})$", rest)
    n = re.match(r"^/((?:m|v|node):\d{1,11})$", rest)
    return trace(c.app, c.who, "device:" + m.group(1) if m else n.group(1), c.now) if m or n else MISSING
