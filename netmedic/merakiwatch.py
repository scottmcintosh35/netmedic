"""What the devices of Cisco Meraki mean for the rest of NetMedic: devices of the list, watched parts, early warnings and the network map.

A watched part is judged by what Meraki says. Incidents, grouping, messages, maintenance windows and escalation are those of
all other parts. When Meraki itself cannot be reached, nothing is judged: that nobody can tell is not the same as an outage.
"""
import time
from collections import Counter

from . import merakifind, unify
from .localtime import lasting
from .merakiports import classify, load
from .merakitext import plain
from .parts import CISCO

CATEGORY = {"switch": "switch", "wireless": "access_point", "appliance": "router", "camera": "camera", "cellularGateway": "router", "wirelessController": "router", "campusGateway": "router"}
ON_MAP = {"switch": "switch", "wireless": "access_point", "appliance": "firewall", "camera": "camera", "cellularGateway": "router"}
WORDS = {"online": ("healthy", "Online"), "alerting": ("attention", "Online, with an alert"), "offline": ("problem", "Offline"), "dormant": ("untested", "Not connected for more than a week")}
SURE = ("serial", "mac")                                   # signs that are enough to join a device without asking
EVERY, FRESH = 300, 3600                                   # seconds between two looks for early warnings; how old a client may be to be drawn on the map


# --- devices of NetMedic ----------------------------------------------------------------------------------------------------------

def things(x):
    """The devices of Meraki, as unify.py wants them, to find the devices that they are."""
    nets = {p["ref"]: p["name"] for p in x.parts("net")}
    return [{"ref": p["ref"], "name": p["name"], "names": [p["name"]] if p["name"] != p["ref"] else [], "addresses": [p["data"]["ip"]], "macs": [p["data"]["mac"]], "serials": [p["ref"]], "address": p["data"]["ip"], "about": "%s, %s" % (p["data"]["model"], nets.get(p["data"]["net"], "")),
             "off": p["live"].get("status") not in ("online", "alerting"), "location": x.place(p["data"]["net"]), "department": "", "category": CATEGORY.get(p["data"]["type"], "other")} for p in x.parts("dev")]


def join(x, now):
    """Join the devices that are clearly the same, and add new ones if that is wanted."""
    links = x.links
    if not links.monitor.store:
        return
    rows = things(x)
    unify.join(links, x.name, rows, now, SURE)
    if x.set["auto_add"]:
        new = [r for r in unify.plan(links, x.name, rows)["rows"] if r["do"] == "new"]
        if new:
            unify.bring(links, x.name, x.title, "NetMedic", new, {"rows": [{"ref": r["ref"], "device": None} for r in new]}, now)
    x.watch.pairs = (0.0, {})


def joined(links):
    """{number of a device: its part}. Asked very often, so the answer is kept for a moment."""
    x = links.services.get("meraki")
    if not x or not x.on or not x.used() or not links.used():
        return {}
    until, out = x.watch.pairs
    if time.monotonic() >= until:
        there, out = x.db.by_ref("dev"), {}
        for ref, d in unify.linked(links, x.name)[0].items():
            if ref in there:
                out[d] = there[ref]
        x.watch.pairs = (time.monotonic() + 5, out)
    return out


def part_of(links, target):
    """The device of Meraki that a watched part belongs to, or None."""
    x, (kind, _, number) = links.services.get("meraki"), target.partition(":")
    p = x.db.part(int(number)) if x and x.used() and number.isdigit() else None
    if p and kind != "mdevice":
        serial = p["data"].get("serial") or p["live"].get("serial")
        p = x.db.by_ref("dev").get(serial) if serial else None
    return p


def device_of(links, target):
    """The device of the list that a watched part belongs to, or None."""
    p = part_of(links, target)
    return next((d for d, q in joined(links).items() if q["id"] == p["id"]), None) if p else None


def node_of(links, target):
    """The part of the map that a watched part is: "mdevice:12" -> "device:5" or "m:12"."""
    p = part_of(links, target)
    d = device_of(links, target)
    return "device:%d" % d if d else "m:%d" % p["id"] if p else "m:0"


# --- watched parts ----------------------------------------------------------------------------------------------------------------------

class Watch:
    def __init__(self, x):
        self.x, self.links = x, x.links
        self.targets, self.states, self.said, self.looked, self.stale, self.pairs = [], {}, set(), 0.0, True, (0.0, {})
        before = self.links.monitor.virtual
        self.links.monitor.virtual = lambda: before() + self.targets

    def gather(self, now):
        """Which parts there are, and how each of them is."""
        x, db, s = self.x, self.x.db, self._settings()
        self.stale, targets, states = False, [], {}
        if x.set["incidents"]:
            busy = {(u["data"]["net"], t.strip().lower()) for u in db.parts("upgrade") if u["data"]["status"].lower() == "started" for t in u["data"]["types"].split(",")}
            devs, read = {k: p for k, p in db.by_ref("dev").items() if x.loud(p["data"]["net"])}, {r["scope"]: r["worked"] for r in db.all("SELECT scope, worked FROM job WHERE name = 'status'")}
            gap = 4 * x.every() + 600
            add = lambda kind, p, icon, *state: (targets.append(("%s:%d" % (kind, p["id"]), p["name"], kind, icon, None)), states.__setitem__("%s:%d" % (kind, p["id"]), state + (gap,)))          # noqa: B023, E731
            for ref, p in devs.items():
                live, state = p["live"], p["live"].get("status")
                if not state or state == "unknown" or state == "dormant" and not live.get("up") or now - (read.get(p["data"]["org"]) or 0) > gap:
                    continue
                words = [plain(a["name"])[0] for a in db.parts("alert") if ref in a["data"]["serials"]] if state == "alerting" else []
                add("mdevice", p, CATEGORY.get(p["data"]["type"], "other"), state in ("online", "alerting"), live.get("since") or now, "Cisco Meraki has a connection to it." if state in ("online", "alerting") else "Cisco Meraki has no connection to it.", "; ".join(words[:4]) or "Cisco Meraki shows an alert for it." if state == "alerting" else "", (p["data"]["net"], p["data"]["type"].lower()) in busy)
            for p in db.parts("wan"):
                d, u = devs.get(p["data"]["serial"]), p["live"]
                if not d or d["live"].get("status") not in ("online", "alerting"):
                    continue                               # then nobody knows how the uplink is
                ok, poor = u["status"] in ("active", "ready"), []
                if ok and u.get("loss") is not None and u["loss"] >= s["meraki_loss"]:
                    poor.append("%.0f%% of the test packets were lost" % u["loss"])
                if ok and u.get("delay") is not None and u["delay"] >= s["meraki_delay"]:
                    poor.append("%.0f ms on average, more than %d ms" % (u["delay"], s["meraki_delay"]))
                add("mwan", p, "internet", ok, u.get("since") or now, "Cisco Meraki says: %s." % u["status"], "; ".join(poor), False)
            for p in db.parts("vpn"):
                d, peers = devs.get(p["live"].get("serial")), p["live"].get("peers") or []
                bad = [q for q in peers if q["state"] == "unreachable"]
                if not peers or not d or d["live"].get("status") not in ("online", "alerting"):
                    continue
                names = ", ".join(q["name"] for q in bad[:5]) + (" and %d more" % (len(bad) - 5) if len(bad) > 5 else "")
                add("mvpn", p, "lock", len(bad) < len(peers), min([q.get("since") or now for q in bad] or [now]) if len(bad) == len(peers) else now, "Not reachable: %s." % names if bad else "All %d are reachable." % len(peers), "Not reachable: %s." % names if bad and len(bad) < len(peers) else "", False)
        self.targets, self.states, self.said = targets, states, set()
        self.links.monitor.refresh()

    def _settings(self):
        from . import settings
        return settings.current()

    def rest(self):
        if self.targets:
            self.targets, self.states, self.stale = [], {}, True
            self.links.monitor.refresh()

    def tick(self, now):
        """Called every few seconds. Tells the monitoring what was read, each reading once."""
        if not self.x.used():
            return
        if self.stale:
            self.gather(now)
        m = self.links.monitor
        with m.lock:
            for key, (ok, since, words, poor, planned, gap) in sorted(self.states.items(), key=lambda i: CISCO.index(i[0].partition(":")[0])):
                t = m.targets.get(key)
                if t and key not in self.said:
                    self.said.add(key)
                    m.heard(t, ok, now, min(since, now), words, gap, poor, planned)
        if now - self.looked >= EVERY or now < self.looked:
            self.looked = now
            self.links.submit(self.warn, now)

    def warn(self, now):
        try:
            s = self._settings()
            if self.links.monitor.store:
                self.links.monitor.early.put(("meraki:",), warnings(self.x, s, now), s, now, patience=600)
        except Exception:                                  # what is only a warning never stops anything
            from . import journal
            journal.trouble("Cisco Meraki")


def warnings(x, s, now):
    """What may become a problem: {key: warning}."""
    db, out = x.db, {}

    def say(key, severity, title, text, link, level=0, basis="read"):
        out["meraki:" + key] = {"kind": "meraki", "severity": severity, "basis": basis, "title": title[:200], "text": text[:500], "link": link, "level": level, "technical": True}
    devs = {k: p for k, p in db.by_ref("dev").items() if x.loud(p["data"]["net"])}
    found = {r["key"] for r in db.all("SELECT key FROM finding WHERE ended IS NULL")}
    known = {k for k, r in db.remarks("ha", now).items() if r["value"] in ("spare", "failover")}          # somebody has said that this is as it should be
    for p in devs.values():
        q, page = p["live"], "#/meraki/devices/%d" % p["id"]
        if p["data"]["type"] != "wireless" or q.get("status") not in ("online", "alerting"):
            continue
        for a in overloaded(q, s):
            say("busy:%d" % p["id"], "attention", "%s: %s" % (p["name"], a[0]), a[1], page)
        share = failed(q)
        if share is not None and share >= s["meraki_failed"] and "wifi:" + p["ref"] not in found:
            say("failed:%d" % p["id"], "attention", "%s: many wireless connections fail" % p["name"], "%.0f%% of the tries of the last 24 hours failed, most of them %s. The single records were not read, so it is not known whether this is one client or many." % (share, worst_step(q)), page, basis="measured")
    pairs = {}
    for p in devs.values():
        if p["data"]["type"] == "appliance" and p["live"].get("ha") and p["data"]["net"] not in known:
            pairs.setdefault(p["data"]["net"], {})[p["live"].get("role")] = p
    for pair in pairs.values():
        main, spare = pair.get("primary"), pair.get("spare")
        works = lambda p: p["live"].get("status") in ("online", "alerting")          # noqa: E731
        if main and spare and works(spare) and (not works(main) or carries(spare) and not carries(main)):
            say("spare:%d" % spare["id"], "attention", "%s is in use, the spare appliance" % spare["name"], "%s, which is meant to carry the traffic, %s. If %s fails as well, there is no internet." % (main["name"], "has no active internet uplink" if works(main) else "is offline", spare["name"]), "#/meraki/appliances")
        elif main and spare and works(main) and not works(spare):
            say("spare:%d" % spare["id"], "attention", "%s, the spare appliance, is offline" % spare["name"], "Everything works, but if %s fails, nothing takes over." % main["name"], "#/meraki/appliances")
    bad, told = {}, {r["key"].partition(":")[2] for r in db.all("SELECT key FROM finding WHERE ended IS NULL AND severity != 'information' AND port != ''")}          # a finding says more
    out.update(merakifind.warnings(x, now))
    for p in db.parts("port"):
        errors = [e for e in p["live"].get("errors") or [] if e not in ("Port disconnected", "Port disabled") and p["ref"] not in told]
        if errors:
            bad.setdefault(p["data"]["serial"], []).append((p["data"]["port"], errors[0]))
    for serial, rows in bad.items():
        d = devs.get(serial)
        if d:
            say("ports:%d" % d["id"], "attention", "%s: %s" % (d["name"], "port %s reports an error" % rows[0][0] if len(rows) == 1 else "%d ports report errors" % len(rows)), "; ".join("Port %s: %s" % r for r in rows[:5]), "#/meraki/devices/%d" % d["id"], len(rows) // 5)
    for p in db.parts("org"):
        l = p["data"].get("licence") or {}
        left = l["end"] - now if l.get("end") else None
        if left is not None and left < s["meraki_licence"] * 86400:
            say("licence:%d" % p["id"], "problem" if left < 14 * 86400 else "attention", "%s: the Meraki licenses %s" % (p["name"], "have ended" if left < 0 else "end in %s" % lasting(left)), "When they have ended, Cisco Meraki turns the devices off after a while.", "#/meraki/firmware", int(left < 14 * 86400))
    return out


def failed(live):
    """The share of the tries to connect that failed, in %, or None if there were too few to say anything."""
    n = live.get("tries") or {}
    total = sum(n.values())
    return 100.0 * (total - n["success"]) / total if total >= 20 else None


def worst_step(live):
    names = {"assoc": "while connecting to the access point", "auth": "while signing in", "dhcp": "while getting an address (DHCP)", "dns": "while looking up names (DNS)"}
    return names[max(names, key=lambda k: live["tries"].get(k, 0))]


def overloaded(live, s):
    """Why an access point has too much to do: [(title, text)]."""
    out, n = [], live.get("clients")
    if n is not None and n > s["meraki_clients"]:
        out.append(("%d clients at once" % n, "More than %d. They share the time on the air, so everybody gets less." % s["meraki_clients"]))
    busy = [(v["total"], band) for band, v in (live.get("busy") or {}).items() if v["total"] >= s["meraki_busy"]]
    if busy:
        out.append(("a channel is very busy", "The channel in the %s GHz band was in use %.0f%% of the last hour." % (max(busy)[1], max(busy)[0])))
    return out


# --- the map -----------------------------------------------------------------------------------------------------------------------

def router(links, ip):
    """The appliance that has this address in one of its networks, as a part of the map, or None. Of a pair, the one that works."""
    x = links.services.get("meraki")
    if not x or not x.on or not x.used() or not ip:
        return None
    nets = {p["data"]["net"] for p in x.db.parts("vlan") if p["data"]["ip"] == ip}
    found = [p for p in x.db.parts("dev") if p["data"]["type"] == "appliance" and (p["data"]["net"] in nets or p["data"]["ip"] == ip)]
    found.sort(key=lambda p: (not carries(p), p["live"].get("role") == "spare", p["id"]))
    d = next((d for d, q in joined(links).items() if q["id"] == found[0]["id"]), None) if found else None
    return None if not found else "device:%d" % d if d else "m:%d" % found[0]["id"]


def carries(p):
    return any(u["status"] == "active" for u in p["live"].get("uplinks") or [])


def port_health(p):
    """How a connection through this port is, in the form that the map uses."""
    q = p["live"]
    if q.get("status") != "connected":
        return {"status": "problem" if q.get("status") == "disconnected" else "untested", "text": "The port has no link." if q.get("status") == "disconnected" else "The port was turned off."}
    bad = q.get("errors") or q.get("warnings") or []
    kbps = q.get("kbps") or [None, None, None]
    return {"status": "attention" if bad else "healthy", "text": "; ".join(bad) or "Healthy", "speed": speed(q.get("speed")), "input": kbps[2] and kbps[2] * 1000, "output": kbps[1] and kbps[1] * 1000, "used": load(q)["most"]}


def speed(v):
    from .merakiread import speed as number
    return number(v)


def on_map(links, rows, nodes, found, now):
    """Add the devices of Meraki to the map, the cables between them, and what of the list of devices is connected to them."""
    x = links.services.get("meraki")
    if not x or not x.on or not x.used():
        return
    db, here, shown, key_of, macs = x.db, {n["id"]: n for n in nodes}, {p["id"]: d for d, p in joined(links).items()}, {}, {}
    nets, devs = {p["ref"]: p["name"] for p in db.parts("net")}, db.by_ref("dev")
    for ref, p in devs.items():
        d, state = p["data"], WORDS.get(p["live"].get("status"), ("untested", "Not known"))
        key = "device:%d" % shown.get(p["id"], 0)
        if key in here:
            here[key].update(meraki=p["id"])
            if here[key]["kind"] in ("other", "router") and not here[key].get("chosen") and d["type"] in ON_MAP:
                here[key]["kind"] = ON_MAP[d["type"]]
        else:
            key = "m:%d" % p["id"]
            from .topology import kind_of                  # it needs this file
            nodes.append({"id": key, "name": p["name"], "kind": "core" if d["type"] == "switch" and kind_of({"category": "switch", "name": p["name"]}, None, None) == "core" else ON_MAP.get(d["type"], "other"), "location": x.place(d["net"]) or nets.get(d["net"], ""), "department": "", "status": state[0], "state": state[1] + ", says Cisco Meraki.",
                          "address": d["ip"], "text": "Cisco Meraki %s" % d["model"], "fixed": True, "meraki": p["id"]})
        key_of[ref] = key
        if d["mac"]:
            macs[d["mac"]] = ref
    ports = {p["ref"]: p for p in db.parts("port")}
    live = lambda ref: port_health(ports[ref]) if ref in ports else None          # noqa: E731
    wired = set()
    for w in db.all("SELECT * FROM wire"):
        a, b = key_of.get(w["a"]), key_of.get(w["b"])
        if a and b and a < b:
            wired |= {"%s/%s" % (w["a"], w["aport"]), "%s/%s" % (w["b"], w["bport"])}
            found.add(a, b, "verified", "The two devices have introduced themselves to each other (%s), says Cisco Meraki." % w["how"], w["aport"], w["bport"], live=live("%s/%s" % (w["a"], w["aport"])) or live("%s/%s" % (w["b"], w["bport"])))
    for ref, p in ports.items():                           # the same from what a switch hears, where Meraki has not drawn the connection itself
        near, me = p["live"].get("near") or {}, key_of.get(p["data"]["serial"])
        there = macs.get(near.get("chassis"))
        if me and there and there != p["data"]["serial"] and ref not in wired and p["live"].get("status") == "connected":
            wired.add(ref)
            found.add(me, key_of[there], "verified", "It has introduced itself at port %s (%s)." % (p["data"]["port"], near.get("how") or "LLDP"), p["data"]["port"], near.get("port") if str(near.get("port") or "").isdigit() else None, live=live(ref))
    for s in db.parts("stack"):                            # the cables of a stack are no ports: Meraki only says that the switches belong together
        members = [key_of[m] for m in s["data"]["members"] if m in key_of]
        for other in members[1:]:
            found.add(members[0], other, "verified", "Cisco Meraki says that both switches form the stack %s. Which cables connect them is not told." % s["name"])
    for p in devs.values():
        if p["data"]["type"] in ("appliance", "cellularGateway"):
            for u in p["live"].get("uplinks") or []:
                if u["status"] in ("active", "ready"):
                    found.add(key_of[p["ref"]], "internet", "verified", "%s of this appliance is connected to the internet (%s), says Cisco Meraki." % (u["port"].upper(), u["status"]), u["port"].upper(), live={"status": "healthy", "text": "Healthy"})
    _clients(db, rows, found, key_of, ports, wired, live, macs, now)


def neighbours(db, now):
    """{(serial number, port): [clients that are connected there now]}."""
    out = {}
    for c in db.all("SELECT net, mac, name, ip, vlan, wired, serial, port, last FROM client WHERE online = 1 AND serial != '' AND last > ?", now - FRESH):
        out.setdefault((c["serial"], c["port"]), []).append(c)
    return out


def relation(c, others, port, wired, macs=None):
    """How a client is connected at a port: (certainty, words, hardware address of what is in between or None). See merakiports.classify."""
    r = classify(c, others, port, wired, macs)
    return r["basis"], r["why"], r["between"]


def _clients(db, rows, found, key_of, ports, wired, live, macs, now):
    """Only devices of the list are drawn, and not every client of the network."""
    mine, seats = {d["mac"]: "device:%d" % d["id"] for d in rows if d.get("mac") and d["mac"] not in macs}, neighbours(db, now)
    for (serial, port), there in seats.items():
        me, ref = key_of.get(serial), "%s/%s" % (serial, port)
        # Index each port once, including clients outside the inventory.
        counts = Counter(c["mac"] for c in there)
        info = ports.get(ref)
        near = ((info or {}).get("live", {}).get("near") or {}).get("chassis")
        neighbour = next((c for c in there if near and c["mac"] == near), None)
        for c in there:
            key = mine.get(c["mac"])
            if not me or not key:
                continue
            if not c["wired"]:
                found.add(me, key, "verified", "Cisco Meraki says that it is connected to this access point.", live={"status": "healthy", "text": "It is connected."})
                continue
            peers = [neighbour] if neighbour and c["mac"] != near else []
            result = classify(c, peers, info, ref in wired, other_count=len(there) - counts[c["mac"]])
            behind = mine.get(result["between"])
            found.add(behind or me, key, result["basis"], result["why"], None if behind else port, None, live=live(ref))
