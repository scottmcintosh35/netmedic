"""The reports about telephones: the directory, what is wrong or missing, and how well the phones were reachable."""
from . import voip, voipwatch
from .reporting import kind
from .reportnet import ms, times

SERVICE = "NetMedic is not connected to the telephone system. Registrations, calls and their quality are not in this report."


def _none(p):
    p.status, p.headline = "untested", "There is no phone in the list of devices."
    p.cover("Phones come from GLPI, or are devices of the kind \"Phone\".", SERVICE)


def _seat(p):
    return "%s, port %s" % (p["seat"]["switch"], p["seat"]["port"]) if p["seat"] else "-"


@kind("phones", "Telephone directory and inventory", "All phones with their extension, place, model and switch port.", "phone", asks=(), need="devices", here=True)
def directory(p):
    some = voip.phones(p.r.app, p.now, p.technical and not p.hide)
    if not some:
        return _none(p)
    numbers, private = voip.directory(some), not p.hide
    p.wide = True
    p.headline = "%s with %s." % (times(len(some), "phone"), times(len(numbers), "extension"))
    p.figures(("Phones", str(len(some))), ("Extensions", str(len(numbers))), ("Without an extension", str(sum(not x["extension"] for x in some))), ("Switch port known", str(sum(bool(x["seat"]) for x in some))), ("In GLPI", str(sum(x["verified"] == "yes" for x in some))))
    order = sorted(some, key=lambda x: (not x["extension"], int(x["extension"] or 0), x["name"].lower()))
    p.table("Directory", ["Extension", "Phone", "Location", "Department", "Model"], [[x["extension"] or "-", x["name"], x["location"] or "-", x["department"] or "-", x["model"] or x["maker"] or "-"] for x in order])
    p.table("Connections", ["Phone", "Address", "Switch port", "VLAN", "Power"], [[x["name"], x["address"] or "-", _seat(x), str((x["seat"] or {}).get("vlan") or "-"), "%s W" % x["seat"]["watts"] if x["seat"] and x["seat"]["watts"] is not None else "-"] for x in order] if private else [], deep=True)
    watts = [x["seat"]["watts"] for x in some if x["seat"] and x["seat"]["watts"] is not None]
    if watts:
        p.fact("Power over Ethernet", "%.1f W for %s" % (sum(watts), times(len(watts), "phone")))
    p.table_of_values(["Extension", "Phone", "Location", "Department", "Manufacturer", "Model"] + (["Employee", "Serial number", "Asset tag", "IP address", "Hardware address", "Switch", "Port", "VLAN", "Watts"] if private else []),
                      [[x["extension"], x["name"], x["location"], x["department"], x["maker"], x["model"]] + ([x["user"], x["serial"], x["asset"], x["address"], x["mac"], (x["seat"] or {}).get("switch"), (x["seat"] or {}).get("port"), (x["seat"] or {}).get("vlan"), (x["seat"] or {}).get("watts")] if private else []) for x in order])
    p.cover("An extension is what somebody has written down in NetMedic or GLPI.", SERVICE, "Employees, serial numbers, addresses and switch ports are left out, because private details are hidden." if p.hide else "")


@kind("phone-problems", "Telephone problems and gaps", "Phones without a connection, in the wrong VLAN, with a double extension, or with missing details.", "attention", asks=(), need="devices", here=True)
def problems(p):
    some = voip.phones(p.r.app, p.now, False)
    if not some:
        return _none(p)
    count = {k: [x for x in some if k in x["flaws"]] for k in voip.FLAWS}
    bad = [x for x in some if set(x["flaws"]) & {"down", "power", "conflict", "vlan"}]
    p.headline = "%s a fault that is known." % ("1 phone has" if len(bad) == 1 else "%d phones have" % len(bad)) if bad else "No phone has a fault that is known."
    checked = sum(bool(x["net"] and x["vlan"] and x["seat"]) for x in some)
    p.figures(("Phones", str(len(some))), ("Not connected", str(len(count["down"]))), ("Wrong VLAN", str(len(count["vlan"])), "%d could be checked" % checked), ("Double extensions", str(len({x["extension"] for x in count["twice"]}))), ("Switch port not known", str(len(count["switch"]))))
    for key, status, action in (("down", "problem", "Check the cable and the power of these phones. Diagnose Phone shows the switch port."), ("conflict", "problem", "Give one of the two devices another address."), ("vlan", "attention", "Compare the switch port with that of a phone that works."), ("port", "attention", "Look at the voice VLAN of the switch ports."), ("twice", "attention", "Correct the extension, or mark it as shared.")):
        if count[key]:
            p.finding(status, "%s: %s%s." % (voip.FLAWS[key], ", ".join(x["name"] for x in count[key][:5]), " and %d more" % (len(count[key]) - 5) if len(count[key]) > 5 else ""), action)
    p.chart("How often", {"shape": "bars", "unit": "", "rows": [{"name": voip.FLAWS[k], "value": len(v)} for k, v in count.items() if v]})
    rows = sorted((x for x in some if x["flaws"]), key=lambda x: (not set(x["flaws"]) & {"down", "conflict", "vlan", "power"}, x["name"].lower()))
    p.table("Phone by phone", ["Extension", "Phone", "Location", "What"], [[x["extension"] or "-", x["name"], x["location"] or "-", "; ".join(voip.FLAWS[k] for k in x["flaws"])] for x in rows])
    p.table_of_values(["Extension", "Phone", "Location", "Department"] + list(voip.FLAWS.values()), [[x["extension"], x["name"], x["location"], x["department"]] + ["yes" if k in x["flaws"] else "" for k in voip.FLAWS] for x in rows])
    p.cover("A VLAN is only compared for phones in a voice network for which one was entered, and whose switch port is known.", SERVICE)


@kind("phone-quality", "Telephone availability and connection", "How often the phones answered, how fast, and how many pings were lost, by location and department.", "chart", periods=("30d", "7d", "last-week", "last-month", "week", "month", "yesterday"), need="devices", here=True)
def quality(p):
    some = {d["id"]: d for d in p.store.all("SELECT id, name, location, department, created FROM device WHERE category = 'phone' AND state = 'known'")}
    if not some:
        return _none(p)
    slots = {}
    for r in p.store.all("SELECT * FROM phone_slot WHERE start >= ? AND start < ?", p.span.start, p.span.until):
        if r["device"] in some and r["born"] == some[r["device"]]["created"]:
            slots.setdefault(r["device"], []).append(r)
    if not slots:
        p.status, p.headline = "untested", "No phone was measured in this time."
        return p.cover("Phones are measured while monitoring is on, if they are in a voice network (Devices, Phones, Voice networks).", SERVICE)
    each = {k: voipwatch.summary(v) for k, v in slots.items()}
    talk = {k: v for k, v in each.items() if v["answered"]}          # a phone that never answers pings says nothing about its availability
    percent = lambda v: "-" if v is None else "%.1f%%" % v          # noqa: E731
    whole = voipwatch.summary([r for k in talk for r in slots[k]])
    p.headline = "The phones answered %s of all looks." % percent(whole["share"]) if talk else "No phone answers pings, so its availability cannot be told."
    p.figures(("Phones measured", str(len(each))), ("Answered", percent(whole["share"]) if talk else None), ("Answer time", ms(whole["ms"]) if talk else None, "on average"), ("Lost pings", percent(whole["loss"]) if talk else None), ("Never answer pings", str(len(each) - len(talk))))
    worst = sorted(talk.items(), key=lambda x: (x[1]["share"], -(x[1]["loss"] or 0)))
    for k, v in worst[:5]:
        if v["share"] < 95:
            p.finding("attention", "%s answered only %s of the looks." % (some[k]["name"], percent(v["share"])), "Look at the switch port and the cable of the phones that answer rarely. If a phone is turned off at night, this is normal.")
    for title, field in (("By location", "location"), ("By department", "department")):
        groups = {}
        for k in talk:
            groups.setdefault(some[k][field] or "Not entered", []).append(k)
        rows = [(g, len(v), voipwatch.summary([r for k in v for r in slots[k]])) for g, v in sorted(groups.items(), key=lambda x: x[0].lower())]
        p.table(title, [title[3:].capitalize(), "Phones", "Answered", "Answer time", "Lost pings"], [[g, str(n), percent(x["share"]), ms(x["ms"]), percent(x["loss"])] for g, n, x in rows])
    p.table("Phone by phone", ["Phone", "Answered", "Answer time", "At most", "Lost pings"], [[some[k]["name"], percent(v["share"]), ms(v["ms"]), ms(v["ms_max"]), percent(v["loss"])] for k, v in worst])
    p.table_of_values(["Phone", "Location", "Department", "Looks", "Answered", "Answered in %", "Answer time in ms", "Slowest in ms", "Variation in ms", "Lost pings in %"], [[some[k]["name"], some[k]["location"], some[k]["department"], v["tests"], v["answered"]] + [None if x is None else round(x, 2) for x in (v["share"], v["ms"], v["ms_max"], v["variation"], v["loss"])] for k, v in sorted(each.items(), key=lambda x: some[x[0]]["name"].lower())])
    p.cover("Measured with pings at the interval of each voice network, for at most 31 days back. This shows the way through the network, not the quality of calls.", "Phones that never answer pings are counted, but say nothing about availability.", SERVICE)
