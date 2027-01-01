"""Diagnose Phone: what can be found out about one telephone without the telephone system, step by step, and what to do next.

Everything here only reads, or sends a few pings. A check that could not be done says so and never counts as a good one. Silence alone does not
mean that a phone is off: its switch port and its power count as well. Nothing is concluded about the telephone service itself.
"""
from . import devices, merakiview, probe, unify, voip
from .core import UserError

GOOD, BAD, MAYBE, UNKNOWN = "healthy", "problem", "attention", "untested"
STEPS = ["Inventory", "Network connection", "Switch port", "Power over Ethernet", "VLAN", "Rest of the network"]
DAY, FRESH = 86400, 1800
CABLE = ["Check that the network cable is firmly plugged in at the phone and at the wall.", "Check that the cable is in the network port of the phone (often marked LAN, SW or Internet), not in the one for a computer.", "Try another cable, and another wall jack.", "Look at the switch port: is it the right one, and does it have a light?"]
SERVICE = "The network checks that were possible have passed. If the phone cannot make or receive calls, ask the provider of the telephone service."


class Steps:
    """The checks, in the order in which a technician would do them."""

    def __init__(self):
        self.rows = []

    def add(self, step, status, name, text):
        self.rows.append({"step": STEPS[step], "status": status, "name": name, "text": text})

    def texts(self, status):
        return [r["name"] + ": " + r["text"] for r in self.rows if r["status"] == status]


def _inventory(c, p, glpi):
    if p["verified"] == "yes":
        c.add(0, GOOD, "GLPI", "The phone is in GLPI.")
    else:
        c.add(0, MAYBE if glpi else UNKNOWN, "GLPI", "No asset in GLPI belongs to this phone." if glpi else "GLPI is not connected.")
    if not p["extension"]:
        c.add(0, UNKNOWN, "Extension", "No extension is known. It can be entered by hand.")
    elif "twice" in p["flaws"]:
        c.add(0, MAYBE, "Extension", "%s is also written at %s. If that is meant, mark it as shared." % (p["extension"], ", ".join(o["name"] for o in p["others"][:3])))
    else:
        c.add(0, GOOD, "Extension", "%s%s." % (p["extension"], ", shared by several phones" if p["others"] else ""))
    missing = [text for key, text in (("address", "IP address"), ("mac", "hardware address")) if key in p["flaws"]]
    c.add(0, UNKNOWN if missing else GOOD, "Addresses", "Not known: %s." % " and ".join(missing) if missing else "Its IP address and hardware address are known.")
    if "conflict" in p["flaws"]:
        c.add(0, BAD, "Address conflict", "Another device in the list has the same address, %s." % p["address"])


def _ping(ip, count=4):
    """PingStats, or None if it cannot be done here."""
    try:
        return probe.ping(ip, count, 0.2, 1.0)
    except (OSError, UserError):
        return None


def _network(c, app, p, net, others, now):
    """True: it answers. False: it is surely not there. None: nobody can tell."""
    d = app.monitor.store.one("SELECT * FROM device WHERE id = ?", p["id"])
    if not (d["address"] or d["ip"]) and p["address"]:
        d = dict(d, ip=p["address"])                       # only GLPI knows one
    try:
        there, words, st, _ = devices.look(d, None, 5) if p["address"] or d["mac"] else (None, "no address is known", None, None)
    except (OSError, UserError) as e:
        there, words, st = None, str(e), None
    c.add(1, GOOD if there else BAD if there is False else UNKNOWN, "Connection", words[0].upper() + words[1:] + ".")
    if there and st and st.received:
        slow, slowest, loss, lossy = (net or voip.NET)["slow"], (net or voip.NET)["slowest"], (net or voip.NET)["loss"], (net or voip.NET)["lossy"]
        c.add(1, BAD if st.avg >= slowest else MAYBE if st.avg >= slow else GOOD, "Answer time", "%.0f ms on average. A warning starts at %d ms." % (st.avg, slow))
        c.add(1, BAD if st.loss >= lossy else MAYBE if st.loss >= loss else GOOD, "Lost pings", "%.0f%% of 5 pings were lost." % st.loss)
    else:
        c.add(1, UNKNOWN, "Answer time and loss", "They can only be measured while the phone answers pings.")
    near = [q for q in others if p["net"] and q["net"] == p["net"]]
    seen = [q for q in near if q["last"] and now - q["last"] < FRESH]
    if near:
        c.add(1, GOOD if seen else UNKNOWN, "Other phones in this network", "%d of %d were seen within the last 30 minutes." % (len(seen), len(near)))
    else:
        c.add(1, UNKNOWN, "Other phones in this network", "No other phone is known there." if p["net"] else "The phone is in none of the voice networks that were entered.")
    if net and net["gateway"]:
        st = _ping(net["gateway"])
        c.add(1, GOOD if st and st.received else UNKNOWN, "Gateway of the voice network", "%s answers." % net["gateway"] if st and st.received else "%s does not answer pings, which alone proves nothing." % net["gateway"] if st else "The ping could not be sent.")
    else:
        c.add(1, UNKNOWN, "Gateway of the voice network", "None was entered.")
    return there


def _switch(c, app, p, now, people):
    """What the switch says about the port: three steps, as far as the switch is known."""
    s = p["seat"]
    if not s:
        for step, name in ((2, "Switch port"), (3, "Power"), (4, "VLAN of the port")):
            c.add(step, UNKNOWN, name, "Nobody knows which switch port the phone is connected to.")
        return
    old = "" if s["online"] else " The phone was seen there last, but is not seen there now."
    c.add(2, {GOOD: GOOD, MAYBE: MAYBE, BAD: BAD}.get(s["switch_status"], UNKNOWN), "Switch", {GOOD: "%s is online.", MAYBE: "%s is online, with an alert.", BAD: "%s is offline."}.get(s["switch_status"], "The state of %s is not known.") % s["switch"])
    if s["switch_status"] not in (GOOD, MAYBE):            # what the port said last may no longer be true
        for step, name in ((2, "Port %s" % s["port"]), (3, "Power")):
            c.add(step, UNKNOWN, name, "The switch does not report at the moment.")
    else:
        link = s["link"]
        c.add(2, GOOD if link == "connected" else BAD if link in ("disconnected", "disabled") else UNKNOWN, "Port %s" % s["port"], {"connected": "The port has a link%s." % (", " + s["speed"] if s["speed"] else ""), "disconnected": "The port has no link.", "disabled": "The port is turned off in the settings of the switch."}.get(link, "The state of the port is not known.") + old)
        _port(c, app, s, now, people)
        if s["fault"]:
            c.add(3, BAD, "Power", "The switch reports a fault of the power supply over this cable.")
        elif s["poe"] is False:
            c.add(3, MAYBE if link != "connected" else GOOD, "Power", "The port is set to give no power. The phone needs a power supply of its own.")
        elif s["power"]:
            c.add(3, GOOD, "Power", "The port delivers power%s." % (": %s W" % s["watts"] if s["watts"] is not None else ""))
        elif s["power"] is False:
            c.add(3, GOOD if link == "connected" else BAD, "Power", "The port delivers no power, but it has a link: the phone seems to have a power supply of its own." if link == "connected" else "The port could give power, but nothing takes any.")
        else:
            c.add(3, UNKNOWN, "Power", "The switch does not say if it delivers power.")
    want = p["vlan"]
    if not want:
        c.add(4, UNKNOWN, "VLAN of the port", "No VLAN was entered for the voice network of this phone.")
    elif "vlan" in p["flaws"]:
        c.add(4, BAD, "VLAN", "The phone is in VLAN %s, but its voice network is VLAN %d." % (s["vlan"], want))
    elif "port" in p["flaws"]:
        c.add(4, MAYBE, "VLAN of the port", "The port is set up for voice VLAN %s and data VLAN %s, but the voice network is VLAN %d." % (s["voice"] or "none", s["data"] or "none", want))
    elif str(s["vlan"] or "") == str(want):
        c.add(4, GOOD, "VLAN", "The phone is in VLAN %d, as expected." % want)
    elif str(want) in [str(x) for x in [s["voice"], s["data"]] + s["tagged"]]:
        c.add(4, GOOD, "VLAN of the port", "The port is set up for VLAN %d, as expected. In which VLAN the phone is, nobody has reported." % want)
    else:
        c.add(4, UNKNOWN, "VLAN of the port", "The switch does not report a VLAN.")


def _port(c, app, s, now, people):
    """Errors of the port and how often its link came and went."""
    if s["source"] == "snmp":
        r = app.links.db.one("SELECT state FROM nic WHERE id = ?", s["nic"])
        st = unify.stored_json(r["state"]) if r else {}
        told = [w for w in st.get("words") or [] if isinstance(w, str)][:3]
        c.add(2, BAD if s["fault"] else MAYBE if told else GOOD, "Errors of the port", "; ".join(told) + "." if told else "The switch reports none.")
        return _flaps(c, app.links.db.one("SELECT count(*) AS n FROM nic_event WHERE nic = ? AND kind IN ('up', 'down') AND time > ?", s["nic"], now - DAY)["n"])
    try:
        r = merakiview.View(app, now, people).one_port(s["switch_part"], s["port"])
    except UserError:
        c.add(2, UNKNOWN, "Errors of the port", "The port is not reported any more.")
        return
    told = (r["errors"] + r["warnings"])[:3]
    c.add(2, BAD if r["errors"] else MAYBE if told else GOOD, "Errors of the port", "; ".join(told) + "." if told else "The switch reports none.")
    _flaps(c, r["flaps"])


def _flaps(c, n):
    c.add(2, MAYBE if n >= 4 else GOOD, "Interruptions", "The link changed %d times within 24 hours." % n if n else "No change of the link was seen within 24 hours.")


def _rest(c, app, p, others, now):
    """Is it only this phone? Returns the phones at the same switch that have no link."""
    store = app.monitor.store
    there = [q for q in others if p["seat"] and q["seat"] and q["seat"]["switch_key"] == p["seat"]["switch_key"]]
    gone = [q for q in there if not q["seat"]["online"] or "down" in q["flaws"]]
    if there:
        c.add(5, MAYBE if gone else GOOD, "Other phones at this switch", "%d of %d are not connected now: %s." % (len(gone), len(there), ", ".join(q["name"] for q in gone[:5])) if gone else "%s connected." % ("The other one is" if len(there) == 1 else "All %d others are" % len(there)))
    else:
        c.add(5, UNKNOWN, "Other phones at this switch", "None is known there.")
    cases = store.all("SELECT root FROM cases WHERE end IS NULL AND planned = 0 AND site = 0 LIMIT 50")
    elsewhere = [x for x in cases if x["root"] != "device:%d" % p["id"]]
    if not app.monitor.on:
        c.add(5, UNKNOWN, "Current outages", "Monitoring is off, so outages are not noticed.")
    else:
        c.add(5, MAYBE if elsewhere else GOOD, "Current outages", "%d other outage%s open. Look if one of them is the cause." % (len(elsewhere), " is" if len(elsewhere) == 1 else "s are") if elsewhere else "No other outage is known.")
    return gone


def _conclude(c, p, there, gone):
    """(status, title, text, [what to do], does the provider of the telephone service have to help?)"""
    s, bad = p["seat"] or {}, {r["name"]: r for r in c.rows if r["status"] == BAD}
    down = s.get("link") in ("disconnected", "disabled") and s.get("switch_status") in (GOOD, MAYBE)
    if "Switch" in bad:
        return BAD, "The switch is offline", "The phone is connected to %s, which is offline. Other devices at this switch are affected too." % s["switch"], ["Check the power and the uplink of the switch %s." % s["switch"], "Look at the phone again when the switch is back."], False
    if down and there is not True:
        if s["link"] == "disabled":
            return BAD, "The switch port is turned off", "Port %s of %s is turned off in its settings, so the phone cannot work there." % (s["port"], s["switch"]), ["Ask whoever manages the switch why the port is turned off.", "NetMedic does not change the port."], False
        more = "%d other phone%s at this switch %s not connected either, so the cause may be the switch." % (len(gone), "" if len(gone) == 1 else "s", "is" if len(gone) == 1 else "are") if gone else "The other phones at this switch are not affected, as far as is known."
        return BAD, "The phone is not connected", "The switch port has no link. The phone may be unplugged or without power, or the cable may be damaged. " + more, CABLE + (["If the phone has a power supply of its own, check that it is plugged in."] if s["power"] is not True else []), False
    if "Power" in bad:
        return BAD, "The phone gets no power", bad["Power"]["text"], ["Try another network cable, then another port of the switch.", "If the phone has a power supply of its own, connect it."], False
    if "Address conflict" in bad:
        return BAD, "Two devices have the same address", "Another device in the list has the address %s as well. Both may be interrupted." % p["address"], ["Find out which device should have %s, and give the other one a free address (Devices → Addresses)." % p["address"]], False
    if "VLAN" in bad:
        return BAD, "The phone is in the wrong VLAN", bad["VLAN"]["text"], ["Compare the switch port with the one of a phone that works.", "Ask whoever manages the switch to correct the voice VLAN. NetMedic does not change it."], False
    if there is False:
        return BAD, "The phone does not answer", "The phone is not reachable at %s, and nothing explains why." % (p["address"] or "its address"), CABLE, False
    if "Errors of the port" in bad or "Answer time" in bad or "Lost pings" in bad:
        return BAD, "The connection is poor", "The phone is reachable, but its connection has faults. Calls may be interrupted.", ["Try another network cable.", "Look at the history of the switch port."], False
    if there is None:
        if s.get("link") == "connected" and s.get("online"):
            return MAYBE, "Connected, but it does not answer pings", "The switch sees the phone. Many phones ignore pings, so this is no proof of a fault.", ["Look at the display of the phone: does it show its extension?", "If calls do not work, ask the provider of the telephone service."], True
        return UNKNOWN, "It cannot be said if the phone is connected", "The checks that could answer this were not possible.", ["Look at the phone: is the display on?", "Enter its IP address or hardware address, so that NetMedic can find it."], False
    some = [r for r in c.rows if r["status"] == MAYBE and r["name"] not in ("GLPI", "Extension")]
    if some:
        return MAYBE, "The phone is reachable, with something to look at", "; ".join(r["text"].rstrip(".") for r in some[:3]) + ".", ["Look at the points that are marked below.", SERVICE], True
    return GOOD, "No fault was found in the network", "The phone is reachable. This does not say that calls work: NetMedic is not connected to the telephone system.", [SERVICE], True


def diagnose(app, key, now, people):
    """Everything about one phone, step by step."""
    some = voip.phones(app, now, people)
    p = next((x for x in some if x["id"] == key), None)
    if not p:
        raise UserError("that phone no longer exists")
    others, c, glpi = [x for x in some if x is not p], Steps(), app.links.services.get("glpi")
    net = next((n for n in voip.nets(app.monitor.store) if n["subnet"] == p["net"]), None)
    _inventory(c, p, bool(glpi and glpi.on))
    there = _network(c, app, p, net, others, now)
    _switch(c, app, p, now, people)
    gone = _rest(c, app, p, others, now)
    status, title, text, steps, vendor = _conclude(c, p, there, gone)
    return {"now": now, "phone": p, "status": status, "title": title, "text": text, "steps": steps, "vendor": vendor, "checks": c.rows, "confirmed": c.texts(BAD), "suspected": c.texts(MAYBE), "passed": c.texts(GOOD), "open": c.texts(UNKNOWN), "unknown": voip.UNKNOWN}
