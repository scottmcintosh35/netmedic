"""The reports about Cisco Meraki. They only say what Meraki has reported; what is an average or a guess is called one."""
from . import merakifail, merakifind, merakisync
from .core import UserError
from .localtime import lasting
from .merakiview import View
from .permissions import allowed
from .reporting import kind
from .reportnet import times
from .reportvirt import NEED, NOW, WHEN, none_of, share, when, yes
from .uptime import join, length

ROOTS = {"mdevice": "Device", "mwan": "Internet uplink", "mvpn": "VPN"}
TYPE = {"appliance": "Appliance", "switch": "Switch", "wireless": "Access point", "cellularGateway": "Cellular gateway", "camera": "Camera", "sensor": "Sensor"}


def usable(app, who):
    """Is there something that these reports can be about, and may this person see it?"""
    return app.links.services["meraki"].used() and allowed(who, "technical details")


def view(p, *jobs):
    if not usable(p.r.app, p.r.who):
        raise UserError("Cisco Meraki is not connected")
    v = View(p.r.app, p.now)
    s = v.x.state()
    if merakisync.standing(v.x, p.now)["broken"]:
        p.finding("attention", "Cisco Meraki could not be read lately. %s" % ("What is said here is from %s." % when(s["worked"]) if s["worked"] else "Nothing is known about it."), "Look at the connection to Cisco Meraki.")
    p.cover("NetMedic reads this from Cisco Meraki. It changes nothing there.")
    return v


@kind("meraki-devices", "Meraki devices and firmware", "Every appliance, switch and access point with its model, serial number and firmware, planned updates and licences.", "wifi", **NOW)
def devices(p):
    v = view(p)
    rows = sorted(v.devices({}), key=lambda r: (r["net"].lower(), r["type"], r["name"].lower()))
    if not rows:
        return none_of(p, "No device is known yet.")
    p.wide = True
    down, firm = [r for r in rows if r["raw"] == "offline"], v.firmware({})
    p.headline = "%s, all of them online." % times(len(rows), "device") if not down else "%s, %d of them offline." % (times(len(rows), "device"), len(down))
    p.figures(*[(TYPE.get(t, t) + "s", str(sum(r["type"] == t for r in rows))) for t in sorted({r["type"] for r in rows})][:4], ("Offline", str(len(down))))
    for r in down[:8]:
        p.finding("problem", "%s (%s) has no connection to Cisco Meraki%s." % (r["name"], r["model"], " since %s" % when(r["up"]) if r["up"] else ""), "Check the power and the cable of %s." % r["name"])
    for t in sorted({x["type"] for x in firm["versions"]}):
        mine = [x for x in firm["versions"] if x["type"] == t]
        if len(mine) > 1:
            p.finding("attention", "%ss run %d different versions of the firmware." % (TYPE.get(t, t), len(mine)), "Plan the same version for all of them in the dashboard of Meraki.")
    for x in firm["licences"]:
        end = (x["licence"] or {}).get("end")
        if end and end - p.now < 90 * 86400:
            p.finding("problem" if end < p.now else "attention", "The licences of %s %s." % (x["name"], "have expired" if end < p.now else "expire in %s" % lasting(end - p.now)), "Renew the licences of %s." % x["name"])
    p.table("The devices", ["Name", "Kind", "Model", "Serial number", "Network", "Address", "State", "Firmware"], [[r["name"], TYPE.get(r["type"], r["type"]), r["model"], r["serial"], r["net"], r["ip"] or "-", r["state"], r["firmware"] or "-"] for r in rows])
    if firm["plans"]:
        p.table("Firmware updates", ["Network", "For", "From", "To", "When", "State"], [[x["net"], x["types"], x["before"] or "-", x["to"] or "-", when(x["time"]), x["state"]] for x in firm["plans"][:40]])
    p.table_of_values(["Name", "Kind", "Model", "Serial number", "Hardware address", "Address", "Public address", "Network", "Organization", "Location", "State", "Firmware", "Tags", "Last communication"],
                      [[r["name"], r["type"], r["model"], r["serial"], r["mac"], r["ip"], r["public"], r["net"], r["org"], r["place"], r["raw"], r["firmware"], " ".join(r["tags"]), when(r["up"])] for r in rows])


@kind("meraki-ports", "Meraki switch ports", "Ports with errors, free ports, and the power that switches deliver, for each switch.", "switch", **NOW)
def ports(p):
    v = view(p)
    switches = sorted(v.devices({}, "switch"), key=lambda r: (r["net"].lower(), r["name"].lower()))
    if not switches:
        return none_of(p, "No switch is known yet.")
    p.wide = True
    rows = [v.port(x["part"]) for x in sorted(v.ports({}), key=lambda x: x["order"])]
    bad, slow = [x for x in rows if x["look"] in ("fault", "warning")], [x for x in rows if str(x["status"]).lower() == "connected" and x["duplex"] == "half"]
    watts = [s["watts"] for s in switches if s["watts"] is not None]
    p.headline = "No port reports a problem." if not bad else "%s with a problem." % times(len(bad), "port")
    p.figures(("Ports", str(len(rows))), ("In use", str(sum(s["used"] for s in switches))), ("Free", str(sum(s["free"] for s in switches))), ("Power for devices", "%g W" % round(sum(watts), 1) if watts else None, "on average"))
    for x in bad[:12]:
        p.finding("problem" if x["look"] == "fault" else "attention", "%s, port %s%s: %s." % (x["switch"], x["port"], " (%s)" % x["name"] if x["name"] else "", ", ".join(x["errors"] + x["warnings"]) or x["state"]), "Check the cable and the device at port %s of %s." % (x["port"], x["switch"]))
    if slow:
        p.finding("attention", "%s half duplex, which is slow and usually comes from a wrong setting: %s." % ("One port uses" if len(slow) == 1 else "%d ports use" % len(slow), ", ".join("%s port %s" % (x["switch"], x["port"]) for x in slow[:6])), "Let both ends of the cable choose the speed by themselves.")
    _findings(p, v, {"switch"})
    p.table("The switches", ["Switch", "Model", "Network", "State", "Ports", "In use", "Free", "With a problem", "Power"], [[s["name"], s["model"], s["net"], s["state"], s["ports"], s["used"], s["free"], s["errors"], "%g W" % round(s["watts"], 1) if s["watts"] is not None else "-"] for s in switches])
    p.table_of_values(["Switch", "Port", "Name", "State", "Kind", "VLAN", "Voice VLAN", "Speed", "Duplex", "Power on average W", "Neighbour", "Connected devices", "Problems"],
                      [[x["switch"], x["port"], x["name"], x["state"], x["type"], x["vlan"], x["voice"], x["speed"], x["duplex"], x["watts"], (x["near"] or {}).get("name") or "", x["count"], "; ".join(x["errors"] + x["warnings"])] for x in rows])
    p.cover("The power is an average that is calculated from the energy that Meraki reports. How much a switch could deliver is not told by the API.")


@kind("meraki-wan", "Meraki internet uplinks and VPN", "How reliable the internet uplinks and VPN connections were: failures, failovers, delay and losses.", "internet", periods=WHEN, need=NEED, here=True)
def wan(p):
    v = view(p)
    ups = [u for u in v.uplinks({}) if u["raw"] != "not connected"]
    if not ups:
        return none_of(p, "No internet uplink is known yet.")
    cases = [c for c in p.cases(0) if c["root"].partition(":")[0] in ("mwan", "mvpn")]
    moves = [e for e in v.events(5000, since=p.span.start) if e["kind"] == "failover" and e["time"] < p.span.until]
    groups = {}
    for c in cases:
        groups.setdefault(c["root"], []).append(c)
    rows = sorted(([g[0]["name"], ROOTS[root.partition(":")[0]], len(g), length(join([(max(c["start"], p.span.start), min(c["end"] or p.span.until, p.span.until)) for c in g]))] for root, g in groups.items()), key=lambda r: -r[3])
    p.headline = "No uplink and no VPN connection failed." if not rows else "%s, %s was the longest unavailable." % (times(len(cases), "failure"), rows[0][0])
    p.figures(("Uplinks", str(len(ups))), ("Failures", str(len(cases))), ("Something was down for", lasting(p.together(cases))), ("Failovers", str(len(moves))))
    p.judge(cases, 5)
    if moves:
        p.finding("attention", "%s from one appliance or uplink to the other." % ("The traffic moved once" if len(moves) == 1 else "The traffic moved %d times" % len(moves)), "Ask the provider about the line that failed.")
    lines = []
    for u in ups:
        port = u["port"].lower()
        d, q = (v.db.means("%s.%s" % (port, m), p.span.start, p.span.until).get(u["id"]) for m in ("delay", "loss"))
        lines.append((u, d, q))
        if q and q[0] >= 1:
            p.finding("attention", "%s of %s lost %s of the test packets on average." % (u["port"].upper(), u["name"], share(q[0])), "Ask the provider of this line about the losses.")
    ms = lambda x: "-" if not x else "%.0f ms, %.0f ms" % x[:2]          # noqa: E731
    p.table("The uplinks", ["Appliance", "Uplink", "Network", "Now", "Delay (mean, highest)", "Losses (mean, highest)"], [[u["name"], u["port"].upper(), u["net"], u["state"], ms(d), "%s, %s" % (share(q[0]), share(q[1])) if q else "-"] for u, d, q in lines])
    if rows:
        p.table("What failed", ["What", "Kind", "Failures", "Down for"], [[n, k, c, lasting(t)] for n, k, c, t in rows[:40]])
    if moves:
        p.table("Failovers", ["When", "Name", "Details"], [[when(e["time"]), e["name"], e["text"]] for e in moves[:40]])
    p.case_table(cases)
    p.table_of_values(["Appliance", "Uplink", "Network", "Delay mean ms", "Delay highest ms", "Loss mean %", "Loss highest %"], [[u["name"], u["port"], u["net"]] + [round(x, 2) if x is not None else None for y in (d, q) for x in (y or (None, None))[:2]] for u, d, q in lines])
    p.cover("The appliances of Meraki measure delay and losses to a server in the internet. A value is the mean of an hour or of a day. Failures shorter than two readings are not seen.")


@kind("meraki-wifi", "Meraki wireless network", "How busy the access points and channels were, and where devices could not connect.", "wifi", periods=WHEN, need=NEED, here=True)
def wifi(p):
    v = view(p)
    aps = sorted(v.devices({}, "wireless"), key=lambda r: (r["net"].lower(), r["name"].lower()))
    if not aps:
        return none_of(p, "No access point is known yet.")
    got = {m: v.db.means(m, p.span.start, p.span.until) for m in ("clients", "busy2.4", "busy5", "busy6", "failed", "delay")}
    down = [a for a in aps if a["raw"] == "offline"]
    top = lambda m, a: got[m].get(a["id"])          # noqa: E731
    known = [a for a in aps if top("clients", a)]
    busiest = max(known, key=lambda a: top("clients", a)[0], default=None)
    p.headline = "The busiest access point was %s, with %.0f clients on average." % (busiest["name"], top("clients", busiest)[0]) if busiest else "No values are known for this period."
    p.figures(("Access points", str(len(aps))), ("Offline now", str(len(down))), ("Clients now", str(sum(a["clients"] for a in aps))))
    s = v.limits()
    for a in aps:
        for m, band in (("busy2.4", "2.4 GHz"), ("busy5", "5 GHz"), ("busy6", "6 GHz")):
            if top(m, a) and top(m, a)[0] >= s["meraki_busy"]:
                p.finding("attention", "The %s channel of %s was in use for %s of the time on average." % (band, a["name"], share(top(m, a)[0])), "Look at the channels and the number of devices near %s." % a["name"])
        if top("failed", a) and top("failed", a)[0] >= s["meraki_failed"]:
            p.finding("attention", "At %s, %s of the tries to connect failed on average." % (a["name"], share(top("failed", a)[0])), "Open %s in NetMedic: it shows the step at which they fail." % a["name"])
    cell = lambda m, a, unit="": "%.0f%s, %.0f%s" % (top(m, a)[0], unit, top(m, a)[1], unit) if top(m, a) else "-"          # noqa: E731
    _findings(p, v, {"wireless"})
    p.table("The access points", ["Access point", "Network", "State", "Clients", "2.4 GHz in use", "5 GHz in use", "6 GHz in use", "Failed tries", "Delay"], [[a["name"], a["net"], a["state"], cell("clients", a), cell("busy2.4", a, "%"), cell("busy5", a, "%"), cell("busy6", a, "%"), cell("failed", a, "%"), cell("delay", a, " ms")] for a in aps], note="The mean and the highest value of the period.")
    p.table_of_values(["Access point", "Network", "Model", "State", "Online"] + ["%s %s" % (m, w) for m in got for w in ("mean", "highest")], [[a["name"], a["net"], a["model"], a["state"], yes(a["raw"] in ("online", "alerting"))] + [round(x, 2) if x is not None else None for m in got for x in (top(m, a) or (None, None))[:2]] for a in aps])
    p.cover("A value is the mean of an hour or of a day. Devices that could not connect at all are only seen if an access point heard them.")


def _findings(p, v, types):
    """What NetMedic has recognized at devices of these kinds, with what to check."""
    devs = {d["id"]: d for d in v.parts("dev") if d["data"]["type"] in types}
    rows = [f for f in merakifind.of(v.db) if f["part"] in devs]
    if rows:
        p.table("What NetMedic recognized", ["Where", "What", "Certainty", "Since", "Check first"], [[devs[f["part"]]["name"], "%s. %s" % (f["title"], f["text"]), f["sure_text"], when(f["begun"]), f["checks"][0] if f["checks"] else "-"] for f in rows[:30]])


@kind("meraki-alerts", "Meraki alerts", "What Cisco Meraki and NetMedic have reported: open, acknowledged and resolved alerts, and those that keep coming back.", "bell", periods=WHEN, need=NEED, here=True)
def alerts(p):
    v = view(p)
    a = v.alarms()
    rows = [r for r in a._rows() + a.own() if (r["start"] or r["first"] or 0) < p.span.until and (r["over"] or p.now) >= p.span.start]
    if not rows:
        return none_of(p, "No alert was reported in this period.")
    p.wide = True
    state = {"active": "Active", "acknowledged": "Acknowledged", "resolved": "Resolved", "historical": "Resolved", "suppressed": "Suppressed"}
    count = lambda k: sum(state.get(r["state"], r["state"]) == k for r in rows)          # noqa: E731
    p.headline = "%s, %d of them still active." % (times(len(rows), "alert"), count("Active"))
    p.figures(("Active", str(count("Active"))), ("Acknowledged", str(count("Acknowledged"))), ("Suppressed", str(count("Suppressed"))), ("Resolved", str(count("Resolved"))))
    rows.sort(key=lambda r: (r["state"] != "active", -(r["start"] or r["first"] or 0)))
    for r in [r for r in rows if r["state"] == "active" and r["severity"] in ("critical", "problem")][:8]:
        p.finding("problem", "%s%s, since %s." % (r["name"], " at %s" % r["devices"][0]["name"] if r["devices"] else "", when(r["start"] or r["first"])), "Open the alert in NetMedic: it shows what is known about it.")
    again = [r for r in rows if r["times"] >= 3]
    for r in list({r["name"]: r for r in again}.values())[:5]:
        p.finding("attention", "%s has come %d times." % (r["name"], r["times"]), "Look for the cause instead of waiting until it is over.")
    line = lambda r: [when(r["start"] or r["first"]), r["name"], ", ".join(d["name"] for d in r["devices"][:3]) or "-", r["net"] or "-", r["severity"].capitalize(), state.get(r["state"], r["state"]), when(r["over"]) if r["over"] else "-"]          # noqa: E731
    p.table("The alerts", ["Since", "What", "Device", "Network", "Severity", "State", "Over"], [line(r) for r in rows[:80]])
    p.table_of_values(["Since", "What", "Details", "Device", "Network", "Severity", "State", "Over", "From", "How often"], [line(r)[:2] + [r["text"]] + line(r)[2:] + ["Cisco Meraki" if r["source"] != "netmedic" else "NetMedic", r["times"]] for r in rows])
    p.cover("An alert can be over for longer than Cisco Meraki reports it. NetMedic keeps what it has read.")


@kind("meraki-failures", "Meraki failed wireless connections", "Which devices could not connect, where, at which step, and whether a few of them cause most of it.", "wifi", periods=WHEN, need=NEED, here=True)
def failures(p):
    v = view(p)
    x = v.fails()
    rows = [r for r in merakifail.taken(v.db, p.span.start, p.span.until) if r["net"] in v.refs("net")]
    bad = x.jobs({})["bad"]
    for b in bad[:3]:
        p.finding("attention", "The failed connections of %s cannot be read. %s" % (b["net"], b["text"]), "Look at what the API key may read.")
    if not rows:
        return none_of(p, "No failed connection was recorded in this period." if not bad else "No data is available for this period.")
    p.wide = True
    whole = merakifail.add_up(rows, lambda r: 0)[0]
    clients = sorted(merakifail.add_up(rows, lambda r: (r["net"], r["mac"])).items(), key=lambda kv: -kv[1]["n"])
    aps = sorted(merakifail.add_up(rows, lambda r: r["serial"]).items(), key=lambda kv: -kv[1]["n"])
    p.headline = "%s of %s to connect." % (times(whole["n"], "failed attempt"), times(len(whole["macs"]), "device"))
    why, n = merakifail.main_reason(whole)
    p.figures(("Failed attempts", str(whole["n"])), ("Devices", str(len(whole["macs"]))), ("Access points", str(len(whole["aps"]))), ("Most frequent reason", merakifail.WHY[why][0], share(100.0 * n / whole["n"])))
    for serial, g in aps[:5]:
        says = merakifail.sentence(g)
        if g["n"] >= 20 and says:
            d = v.refs("dev").get(serial)
            p.finding("attention", "%s: %s" % (d["name"] if d else serial, says), merakifail.WHY[merakifail.main_reason(g)[0]][3][0])
    line = lambda g, r: [r["step"], r["type"] or r["reason_text"], r["n"], "%s%%" % (r["share"] or "under 1"), when(r["first"]), when(r["last"])]          # noqa: E731
    who = [(g, x.group(k, g, "client", whole["n"])) for k, g in clients]
    p.table("The devices", ["Device", "Hardware address", "Manufacturer", "Access point", "Failed at", "Reason", "Failures", "Share", "First", "Last"], [[r["name"], r["mac"], r["maker"], r["ap"]] + line(g, r) for g, r in who[:40]])
    p.table("The access points", ["Access point", "Devices", "Failed at", "Reason", "Failures", "Share", "First", "Last"], [[r["ap"], r["clients"]] + line(g, r) for g, r in ((g, x.group(k, g, "ap", whole["n"])) for k, g in aps[:40])])
    p.table_of_values(["Device", "Hardware address", "Manufacturer", "Network", "Access point", "Wireless network", "Failed at", "Reason", "Failures", "Share", "First", "Last"], [[r["name"], r["mac"], r["maker"], r["net"], r["ap"], r["ssid_name"]] + line(g, r) for g, r in who])
    p.cover("The records of Cisco Meraki are added up by the hour. Failed attempts alone do not mean that somebody is attacking: a device with an old password tries again by itself.")
