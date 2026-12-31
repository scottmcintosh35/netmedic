"""Ports of Cisco Meraki switches: how much goes over them in each direction, and what is wrong with them.

Traffic in and out is never added up for the use of a port: a cable carries both at the same time, each at its full speed.
What Meraki does not offer (the speeds that the other side advertises, discarded packets, a test of the cable) is called not available and never guessed.
"""
import re

from . import makers
from .merakifind import make
from .merakistore import DAY, HOUR

QUIET = {"Port disconnected", "Port disabled"}
DOWNSHIFT = re.compile(r"(\d+(?:\.\d+)?)\s*(gigabit|gbps|gbit)[^.]*fail|downshift|speed.*(?:downgrad|reduced)", re.I)
POE = re.compile(r"\bpoe\b|power (?:over|deni|budget|overload|supply)|over(?:load|current)", re.I)
CRC = re.compile(r"\bcrc\b|packet error|align", re.I)
STP = re.compile(r"\bstp\b|spanning|loop|bpdu", re.I)
RAN = {1e10: "10 Gbps", 5e9: "5 Gbps", 2.5e9: "2.5 Gbps", 1e9: "1 Gbps", 1e8: "100 Mbps", 1e7: "10 Mbps"}
FAIR = 0.02                                                # so many packets with errors, in %, are more than bad luck


def speed(v):
    """"1 Gbps" as bits in a second, or None."""
    m = re.match(r"^([\d.]+)\s*([GMk])bps$", str(v or "").strip())
    return int(float(m.group(1)) * {"G": 1e9, "M": 1e6, "k": 1e3}[m.group(2)]) if m else None


def said(bits):
    return "unknown" if not bits else RAN.get(bits) or ("%g Gbps" % (bits / 1e9) if bits >= 1e9 else "%g Mbps" % (bits / 1e6))


def load(q):
    """How full a port is in each direction, in %: {"in", "out", "most"}. in: what the switch receives. None: not known."""
    kbps, bits = q.get("kbps") or [None, None, None], speed(q.get("speed"))
    share = lambda v: None if v is None or not bits else round(100000.0 * v / bits, 1)          # noqa: E731
    out = {"in": share(kbps[2]), "out": share(kbps[1])}
    return dict(out, most=max((v for v in out.values() if v is not None), default=None))


def past(db, ref, now, days=1):
    """Averages and peaks of the last days: {"in", "intop", "out", "outtop", "since"} in kbit/s, or None."""
    r = db.one("SELECT sum(n) AS n, sum(down) AS a, max(downtop) AS at, sum(up) AS b, max(uptop) AS bt, min(hour) AS since FROM span WHERE port = ? AND hour >= ? AND n > 0", ref, now - days * DAY)
    return {"in": r["a"] / r["n"], "intop": r["at"], "out": r["b"] / r["n"], "outtop": r["bt"], "since": r["since"]} if r and r["n"] else None


def expected(p):
    """The speed that this port should have, and why: (bits, reason). (None, "") if nobody can say it."""
    d, q, now = p["data"], p["live"], speed(p["live"].get("speed"))
    for t in (q.get("errors") or []) + (q.get("warnings") or []):
        m = DOWNSHIFT.search(t)
        if m and m.group(1):
            return float(m.group(1)) * 1e9, "Cisco Meraki reports that this speed failed"
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*(Gigabit|Megabit)", str(d.get("link") or ""), re.I)
    if m:
        return float(m.group(1)) * (1e9 if m.group(2).lower() == "gigabit" else 1e6), "This speed is set at the port"
    best = q.get("best") or {}
    if best.get("speed") and now and best["speed"] > now:
        return best["speed"], "The port had this speed before"
    return None, ""


def counters(db, since):
    """{(serial, port): {kind: (how often, the last time)}} of the changes since then."""
    out = {}
    for r in db.all("SELECT serial, port, kind, count(*) AS n, max(time) AS t FROM happen WHERE time >= ? AND kind IN ('link', 'speed', 'power', 'vlan', 'voice', 'type', 'allowed') GROUP BY serial, port, kind", since):
        out.setdefault((r["serial"], r["port"]), {})[r["kind"]] = (r["n"], r["t"])
    return out


def diagnose(p, dev, happened, s, now, users=()):
    """What is wrong with one port: {key: finding}. p: its part, dev: the switch, happened: from counters(), users: names of what is connected there."""
    d, q, out = p["data"], p["live"], {}
    if d.get("enabled") is False or q.get("status") not in ("connected", "disconnected"):
        return out
    here, up = "%s, port %s" % (dev["name"], d["port"]), q["status"] == "connected"
    link, port = "#/meraki/devices/%d?port=%s" % (dev["id"], d["port"]), "%s%s" % (d["port"], " (%s)" % d["label"] if d.get("label") else "")
    told = [t for t in (q.get("errors") or []) + (q.get("warnings") or []) if t not in QUIET]
    now_, (want, reason), use, pk = speed(q.get("speed")), expected(p), load(q), q.get("pk") or {}
    flaps, turned = happened.get("link", (0, 0))[0], happened.get("power", (0, 0))[0]
    crc, frag, coll = (pk.get(k) or 0 for k in ("crc", "fragments", "collisions"))
    counted = pk.get("total") is not None
    share = 100.0 * (crc + frag) / pk["total"] if counted and pk["total"] else 0
    dirty = crc + frag >= s["meraki_crc"] and share >= FAIR
    basic = [("Speed now", "%s %s" % (said(now_), (q.get("duplex") or "") + " duplex" if q.get("duplex") else "") if up else "No link"), ("Setting", d.get("link")), ("CRC errors in the last day", crc if counted else "Not read yet"), ("Link changes in the last day", flaps)]
    add = lambda kind, **more: out.__setitem__("%s:%s" % (kind, p["ref"]), make(kind, link=link, affected=users, **more))          # noqa: E731
    cable = ["Replace the patch cable with one that is known to be good (Cat 5e or better).", "Look at the plugs and the wall socket: gigabit needs all four pairs, 100 Mbps only two.", "Try another port of the switch with the same cable and device."]
    shifted = next((t for t in told if DOWNSHIFT.search(t)), None)
    if up and shifted:
        add("downshift", title="%s: the link fell back to %s" % (here, said(now_)), text="Cisco Meraki reports \"%s\". Both sides wanted a faster link, could not hold it and agreed on a slower one." % shifted, why="Everything behind this port shares %s. The connection works, so nobody notices the cause." % said(now_), sure="confirmed", severity="attention",
            measured=basic + [("Expected speed", "%s (%s)" % (said(want), reason[0].lower() + reason[1:]) if want else "Not known")], causes=["A damaged cable or plug, or one with only two working pairs. This is the most frequent reason.", "A cable that is too long or too old for gigabit.", "A faulty network socket of the switch or the device."],
            checks=cable + ["Ask the device at the other end for its own speed.", "Cisco Meraki offers a cable test in its dashboard. It interrupts the connection, so NetMedic never starts it."] + ([] if crc else ["No CRC errors were counted. That does not prove that the cable is good: a link that has fallen back often runs without errors at the lower speed."]))
    elif up and now_ and want and now_ < want and now_ <= 1e8:
        set_ = reason.startswith("This speed is set")
        add("slower", title="%s runs at %s instead of %s" % (here, said(now_), said(want)), text="%s. Now it runs at %s." % (reason, said(now_)), why="A slower link than before can come from another device, or from a cable that is getting worse.", sure="probable" if set_ else "possible", severity="attention" if set_ or flaps >= s["meraki_flaps"] else "information",
            measured=basic + [("Expected speed", said(want)), ("Reason", reason)], causes=["Another device is connected now that only supports %s. Then nothing is wrong." % said(now_), "The cable or a plug is damaged.", "The device saves energy while it sleeps."], checks=["Find out whether the device supports more than %s." % said(now_)] + cable)
    if up and use["most"] is not None and q.get("full") and now - q["full"] >= s["meraki_port_minutes"] * 60:
        way, top = ("out", "sends") if (use["out"] or 0) >= (use["in"] or 0) else ("in", "receives"), use["most"]
        add("full", title="%s is almost full" % here, text="The switch %s %.0f%% of what this port can carry at %s, for %d minutes or longer." % (way[1], top, said(now_), s["meraki_port_minutes"]), why="Packets wait or get lost when a port is full. Calls, video and remote desktops suffer first.", sure="confirmed", severity="attention", value=top, unit="%", begun=q["full"],
            measured=[("Out of the switch", "%s%% of %s" % (use["out"], said(now_))), ("Into the switch", "%s%% of %s" % (use["in"], said(now_)))] + basic[1:], causes=(["The port runs slower than it should: see the other finding about its speed."] if shifted or want and now_ and now_ < want else []) + ["A backup, an update or a large copy is running.", "Several devices share this port.", "The device needs a faster connection."], checks=["Look at the curve of this port: is it always full, or only at certain times?", "Find the client with the most traffic behind this port.", "If the port runs below its expected speed, solve that first."])
    if up and dirty or up and any(CRC.search(t) for t in told):
        mine = next((t for t in told if CRC.search(t)), None)
        add("errors", title="%s: damaged packets arrive" % here, text=("Cisco Meraki reports \"%s\". " % mine if mine else "") + ("The switch counted %d packets with CRC errors and %d fragments in the last day, %.2f%% of all." % (crc, frag, share) if counted else "The counters were not read yet."), why="A damaged packet is thrown away and has to be sent again. The connection becomes slow or stalls.", sure="confirmed", value=crc + frag, severity="problem" if share >= 1 else "attention",
            measured=basic + [("Fragments", frag if counted else None), ("Collisions", coll if counted else None), ("All packets", pk.get("total"))], causes=["A damaged cable, plug or socket.", "Something beside the cable that disturbs it, such as a power line or a motor.", "A different duplex setting at both ends."], checks=cable + ["Compare the duplex setting at both ends."])
    if up and str(q.get("duplex")).lower() == "half":
        add("duplex", title="%s runs at half duplex" % here, text="Only one side can send at a time. Normally both ends agree on full duplex by themselves.", why="Half duplex is slow, and it usually means that one end has a fixed setting and the other one does not.", sure="confirmed" if coll else "probable", measured=basic + [("Collisions", coll if counted else None)], causes=["One end is set to a fixed speed, the other one to automatic: a duplex mismatch.", "A very old device or a hub is connected."], checks=["Set both ends to automatic, or both to the same fixed values.", "Look whether an old hub is in between."])
    if flaps >= s["meraki_flaps"]:
        add("flaps", title="%s loses its link again and again" % here, text="The link went up or down %d times in the last 24 hours, as far as NetMedic saw it between two readings. The real number may be higher." % flaps, why="Each time, everything behind this port is disconnected for some seconds.", sure="confirmed", value=flaps, measured=basic, causes=["A loose plug or a damaged cable.", "The device restarts or goes to sleep.", "The power over the cable is not enough for the device."], checks=["Push in the plugs at both ends, then replace the cable.", "Look at the history of this port: does it happen at certain times?", "If the device gets its power from the switch, look at the power of the port."])
    mine = next((t for t in told if POE.search(t)), None)
    if mine or turned >= 4 and d.get("poe"):
        add("power", title="%s: a problem with the power for the device" % here, text="Cisco Meraki reports \"%s\"." % mine if mine else "The power for the device was turned on or off %d times in the last 24 hours." % turned, why="Phones, access points and cameras at this port restart or stay off.", sure="confirmed" if mine else "probable", measured=basic[:1] + [("Power now, on average", "%s W" % q["watts"] if q.get("watts") is not None else "Not known"), ("Changes of the power in the last day", turned)], causes=["The switch has no power left for this port.", "The cable is damaged.", "The device needs more power than the port offers, or is faulty."], checks=["Compare what all ports of this switch deliver with its power budget in the data sheet.", "Try the device at another port and with another cable."])
    settings_ = {k: happened[k] for k in ("vlan", "voice", "type", "allowed") if k in happened}
    if settings_:
        add("vlan", title="%s: its VLAN settings were changed" % here, text="In the last 24 hours, %s changed." % " and ".join({"vlan": "the VLAN", "voice": "the voice VLAN", "type": "the kind of port", "allowed": "the allowed VLANs"}[k] for k in settings_), why="If nobody planned this, devices at this port may be in the wrong network and get no or another address.", severity="information", sure="confirmed", begun=max(t for _, t in settings_.values()), measured=[("VLAN", d.get("vlan")), ("Voice VLAN", d.get("voice")), ("Kind", d.get("type")), ("Allowed VLANs", d.get("allowed"))], causes=["Somebody has changed it in the dashboard of Cisco Meraki.", "A template or a script was applied."], checks=["Look at the history of the port for the values before.", "Look at the change log of the Meraki dashboard for who did it."])
    loop = next((t for t in told if STP.search(t)), None)
    if loop:
        add("loop", title="%s: Spanning Tree reports a problem" % here, text="Cisco Meraki reports \"%s\"." % loop, why="Spanning Tree turns off ports to prevent a loop. The port may be blocked, or a loop may exist behind it.", sure="confirmed", measured=[("Spanning Tree", ", ".join(q.get("stp") or []))] + basic[:1], causes=["Two ports lead to the same small switch or wall socket.", "A device sends messages of a switch where none is expected."], checks=["Follow the cable, and look for a second one that leads back.", "Look which device introduces itself at this port."])
    signs = [w for w, yes in (("the link fell back", bool(shifted)), ("damaged packets arrive", dirty or any(CRC.search(t) for t in told)), ("the link is lost often", flaps >= s["meraki_flaps"]), ("the power is unstable", turned >= 4)) if yes]
    if len(signs) >= 2:
        add("cable", title="%s: probably a problem with the cable" % here, text="Several signs fit together: %s." % ", ".join(signs), why="A cable that is getting worse rarely breaks at once.", sure="probable", severity="attention", measured=basic, causes=["A damaged cable or plug.", "Less often a faulty port of the switch or of the device."], checks=cable)
    return out


# --- two speeds of one cable -----------------------------------------------------------------------------------------------------------

def seat_of(db, devs, ports, ap):
    """Where an access point is connected: (switch, port part, how sure, reason). ports: {ref: part}."""
    found = {}
    for w in db.all("SELECT b, bport, how, seen FROM wire WHERE a = ? ORDER BY seen DESC", ap["ref"]):
        if w["b"] in devs and devs[w["b"]]["data"]["type"] == "switch":
            found.setdefault("%s/%s" % (w["b"], w["bport"]), ("map", w["how"], w["seen"]))
    for ref, p in ports.items():
        near = p["live"].get("near") or {}
        if near.get("chassis") and near["chassis"] == ap["data"]["mac"]:
            found[ref] = ("near", near.get("how") or "LLDP", near.get("time"))
    known = [(ports[r], v) for r, v in found.items() if r in ports]
    direct = [x for x in known if x[1][0] == "near"]
    if not known:
        return None, None, "", ""
    p, (kind, how, _) = max(direct or known, key=lambda x: (x[0]["live"].get("status") == "connected", x[1][2] or 0))
    sure = "confirmed" if kind == "near" and len(direct) == 1 else "probable" if len(known) == 1 else "possible"
    return devs[p["data"]["serial"]], p, sure, "The access point introduces itself at this port (%s)." % how if kind == "near" else "The topology of Cisco Meraki connects them (%s)." % how


def speeds(ap, switch, p, sure, reason, times, now):
    """Compare what the switch and the access point say about the same cable. times: {"port", "cable"}: when each was read."""
    q, wires = p["live"], [c for c in ap["live"].get("cable") or [] if c.get("speed")]
    a = speed(q.get("speed"))
    out = {"switch": {"id": switch["id"], "name": switch["name"], "port": p["data"]["port"], "speed": a, "text": said(a), "duplex": q.get("duplex") or "", "time": times.get("port"), "source": "Status of the switch port"}, "ap": [{"name": c.get("name") or "Ethernet", "speed": c["speed"] * 1e6, "text": said(c["speed"] * 1e6), "duplex": c.get("duplex") or "", "time": times.get("cable"), "source": "Ethernet status of the access point"} for c in wires],
           "sure": sure, "reason": reason, "status": "untested", "text": "", "notes": []}
    if q.get("status") != "connected" or not a or not wires:
        out["text"] = "Only one side has reported a speed." if a or wires else "Neither side has reported a speed."
        return out
    if any(c["speed"] * 1e6 == a for c in wires):
        out.update(status="healthy", text="Both ends report %s." % said(a))
        return out
    notes, gap = out["notes"], abs((times.get("port") or 0) - (times.get("cable") or 0))
    changed = q.get("speedat") or q.get("since") or 0
    if changed and times.get("cable") and changed > times["cable"]:
        notes.append("The speed at the switch changed after the access point was read last, so its value may be older than the change.")
        out["sure"] = "possible"
    if gap > 2 * HOUR:
        notes.append("The two values were read more than two hours apart.")
        out["sure"] = "possible"
    notes.append("Cisco Meraki calls the value of the access point the most recent speed and does not say from when it is.")
    if out["sure"] == "confirmed":
        out["sure"] = "probable"                           # where it is connected is certain, how old the value is not
    if len(ap["live"].get("cable") or []) > 1:
        notes.append("The access point has more than one network socket. The other one may be meant.")
    out.update(status="attention", text="Connection speed mismatch detected. The switch reports %s, the access point %s." % (said(a), " and ".join(said(c["speed"] * 1e6) for c in wires)))
    return out


def read_at(db, org):
    r = {x["name"]: x["worked"] for x in db.all("SELECT name, worked FROM job WHERE scope = ? AND name IN ('portstatus', 'cables')", org)}
    return {"port": r.get("portstatus"), "cable": r.get("cables")}


def findings(x, s, now):
    db, out = x.db, {}
    devs, ports, happened = db.by_ref("dev"), db.by_ref("port"), counters(db, now - DAY)
    users = {}
    for c in db.all("SELECT serial, port, name, mac FROM client WHERE online = 1 AND wired = 1 AND port != ''"):
        users.setdefault((c["serial"], c["port"]), []).append(makers.short(c))
    for ref, p in ports.items():
        dev = devs.get(p["data"]["serial"])
        if dev and dev["live"].get("status") in ("online", "alerting"):
            for key, f in diagnose(p, dev, happened.get((p["data"]["serial"], p["data"]["port"]), {}), s, now, users.get((p["data"]["serial"], p["data"]["port"]), [])).items():
                out[key] = (f, {"part": dev["id"], "port": p["data"]["port"], "net": dev["data"]["net"]})
    near = {}
    for p in ports.values():
        if (p["live"].get("near") or {}).get("chassis"):
            near.setdefault(p["live"]["near"]["chassis"], {})[p["ref"]] = p
    wired = {}
    for w in db.all("SELECT a, b, bport FROM wire"):
        r = "%s/%s" % (w["b"], w["bport"])
        if r in ports:
            wired.setdefault(w["a"], {})[r] = ports[r]
    times = {}
    for ap in devs.values():
        if ap["data"]["type"] != "wireless" or ap["live"].get("status") not in ("online", "alerting"):
            continue
        some = dict(wired.get(ap["ref"], {}), **near.get(ap["data"]["mac"], {}))
        switch, p, sure, reason = seat_of(db, devs, some, ap) if some else (None, None, "", "")
        if not p:
            continue
        org = ap["data"]["org"]
        times.setdefault(org, read_at(db, org))
        c = speeds(ap, switch, p, sure, reason, times[org], now)
        if c["status"] == "attention":
            out["speed:" + ap["ref"]] = (make("speed", "%s: connection speed mismatch" % ap["name"], c["text"], "One of the values is wrong or old, or something is between the two. As long as this is not clear, neither of them can be trusted.", "attention", c["sure"] or "possible",
                                              measured=[("Switch: %s, port %s" % (switch["name"], p["data"]["port"]), c["switch"]["text"])] + [("Access point: %s" % a["name"], a["text"]) for a in c["ap"]] + [("Mapping", reason)] + [("Note", n) for n in c["notes"]],
                                              causes=["The link fell back lately, and one of the values is older than that.", "A small switch or a power injector is between them, so these are two different cables.", "The access point is connected at another port than recorded."], checks=["Wait for the next reading, or choose Synchronize now.", "Look at the light of the port, or at the port in the dashboard of Cisco Meraki.", "Look for a power injector or a small switch in between.", "If the switch is right, treat it as a link that has fallen back: replace the cable first."], affected=[ap["name"]], link="#/meraki/devices/%d" % ap["id"]),
                                         {"part": ap["id"], "net": ap["data"]["net"]})
    return out


# --- what is at a port ---------------------------------------------------------------------------------------------------------------------

CLASSES = {"direct": "Directly connected", "through": "Connected through another device", "wireless": "Wireless client", "possible": "Possible intermediate device", "history": "Historical association", "unconfirmed": "Unconfirmed connection"}
EVEN = 20 * 60                                             # so much later than the link a device may have been seen


def classify(c, others, port, wired, macs=None, *, other_count=None):
    """How a client is connected at a port: {"cls", "basis", "why", "between"}. Several clients at one port share a cable: something is in between, and only LLDP or CDP can tell what it is.
    macs: {hardware address: name} of the devices that Meraki manages."""
    live = (port or {}).get("live", {})
    near = live.get("near") or {}
    say = lambda cls, basis, why, between=None: {"cls": cls, "text": CLASSES[cls], "basis": basis, "why": why, "between": between}          # noqa: E731
    if not c["wired"]:
        return say("wireless", "verified", "Cisco Meraki says that it is connected to this access point.")
    if near.get("chassis") and near["chassis"] == c["mac"]:
        return say("direct", "verified", "It has introduced itself at port %s (%s)." % (c["port"], near.get("how") or "LLDP"))
    if c.get("last") and live.get("since") and live.get("status") == "connected" and c["last"] < live["since"] - EVEN:
        return say("history", "inferred", "It was seen at port %s before the link there was made again. It may be somewhere else now." % c["port"])
    between = next((o for o in others if near.get("chassis") and o["mac"] == near["chassis"]), None)
    if between:
        return say("through", "inferred", "The switch sees it at the same port as %s, which has introduced itself there. It is probably connected behind it." % makers.short(between), between["mac"])
    managed = (macs or {}).get(near.get("chassis"))
    if managed:
        return say("possible", "inferred", "%s has introduced itself at port %s, and the switch sees this device there too. It may be connected through it, through a small switch in between, or the record may be old." % (managed, c["port"]))
    if wired or live.get("uplink"):
        return say("unconfirmed", "inferred", "The switch sees it at port %s, which leads to another network device. Something in between does not tell NetMedic about it." % c["port"])
    # The map already knows the peer count and passes only the possible LLDP neighbour.
    count = len(others) if other_count is None else other_count
    if count or near:
        return say("possible", "inferred", "The switch sees it at port %s, together with %s. Something may be in between." % (c["port"], "%d other%s" % (count, "" if count == 1 else "s") if count else near.get("name") or "another device"))
    return say("direct", "verified", "The switch sees this device, and only this one, at port %s." % c["port"])
