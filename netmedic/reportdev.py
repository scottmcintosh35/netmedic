"""The reports about devices, certificates, ports and tickets."""
import datetime

from . import devices, inventory, localtime, profile, reports, summaries
from .core import UserError
from .localtime import lasting
from .ports import speed_text
from .reportdraw import amount
from .reporting import FOUND, PERIODS, kind
from .reportnet import ms, nothing, reasons, recovery, times
from .widgets import NETWORK
from .widgetslink import agents, nics

STATE = dict(devices.STATUS)
SOON = 30                                              # days before the end of a certificate that a reader should know about


def when(t):
    return reports.when(t) if t else "never"


def iso(t):
    return localtime.parts(t).strftime("%Y-%m-%d %H:%M:%S") if t else None


def chosen(p):
    """The devices that the choices leave, and these choices as facts."""
    o, kinds = p.options, dict(devices.CATEGORIES, network="Network equipment")
    if o["group"] and o["group"] not in kinds:
        raise UserError("bad request")
    p.fact("Kind", kinds.get(o["group"]))
    p.fact("Location", o["place"])
    p.fact("Department", o["department"])
    return p.r.devices({k: o[k] for k in ("group", "place", "department") if o[k]})


# --- devices ----------------------------------------------------------------------------------------------------------------------------

def all_devices(p):
    """Without a choice: how all devices did that are watched all the time."""
    rows, watched = p.r.devices(), {t["key"]: t for t in p.r.view(p.span.key)["targets"] if t["kind"] == "device"}
    count = {k: sum(d["status"] == k for d in rows) for k in STATE}
    important = [d for d in rows if d["important"]]
    if not rows:
        p.status, p.headline = "untested", "No device is known yet."
        return p.cover("Devices are added by hand, from a table, or by looking for them in the network.")
    off, mine = [d for d in important if d["status"] == "offline"], [(d, watched["device:%d" % d["id"]]) for d in important if "device:%d" % d["id"] in watched]
    p.headline = "All important devices answer." if important and not off else "%s not answer." % ("1 important device does" if len(off) == 1 else "%d important devices do" % len(off)) if off else "No device is marked as important, so none is tested all the time."
    p.say("%d devices are known; %d of them are online." % (len(rows), count["online"]))
    p.figures(("Known", str(len(rows))), ("Online", str(count["online"])), ("Offline", str(count["offline"])), ("Not known", str(count["unknown"]), "not looked for lately"), ("Never seen", str(sum(count[k] for k in devices.UNSEEN)), "only in the list") if any(count[k] for k in devices.UNSEEN) else None, ("Important", str(len(important)), "tested all the time"))
    known = sorted([(d, t) for d, t in mine if t["uptime"] is not None], key=lambda x: (x[1]["uptime"], x[0]["name"].lower()))
    p.chart("Availability of the important devices", {"shape": "bars", "unit": "%", "max": 100, "rows": [{"name": d["name"], "value": t["uptime"], "text": times(t["outages"], "outage") if t["outages"] else ""} for d, t in known[:25]], "note": "The 25 with the lowest availability." if len(known) > 25 else None})
    for d in off[:8]:
        p.finding("problem", "%s does not answer%s." % (d["name"], ", last seen %s" % when(d["last"]) if d["last"] else ""), "Check the power, the cable and the network port of %s." % d["name"])
    for d, t in known:
        if t["outages"] >= 3 and d not in off:
            p.finding("attention", "%s was away %d times, together for %s." % (d["name"], t["outages"], lasting(t["down_seconds"])), "Find out why %s goes away: its power, its cable, or restarts." % d["name"])
    p.table("The important devices", ["Device", "Location", "State", "Available", "Outages", "Down for", "Response time", "Data lost"], [[d["name"], d["location"] or "-", STATE[d["status"]], summaries.percent(t["uptime"]), t["outages"], lasting(t["down_seconds"]) if t["down_seconds"] else "-", ms(t["ms"]), amount(t["loss"], "%")] for d, t in known])
    p.table_of_values(["Device", "Kind", "Location", "Department", "State", "Available %", "Outages", "Down seconds", "Response time ms", "Data lost %"], [[d["name"], d["category"], d["location"], d["department"], d["status"], t["uptime"], t["outages"], t["down_seconds"], t["ms"], t["loss"]] for d, t in mine])
    p.cover("Only devices that are marked as important are tested all the time. Of the others, NetMedic knows when it saw them last.")


@kind("device", "Device health report", "One device: its state, its availability, its values and what happened to it. Without a choice, all important devices.", "server", asks=("device", "period"), periods=("7d", "24h", "30d", "90d"), need="devices", here=True)
def device(p):
    key = p.options["device"]
    if not key:
        return all_devices(p)
    r, period = p.r, p.span.key
    b, f = profile.build(r.app, r.who, key, p.now), profile.performance(r.app, r.who, key, period, p.now)
    d, t, facts = b["device"], f["line"], {x["key"]: x["value"] for x in b["rows"]}
    p.title, p.mark, p.span.words = "Device health report: %s" % d["name"], str(key), "%s (%s)" % (PERIODS[period], p.span.words)
    for label, k in (("Kind", "category"), ("Location", "location"), ("Department", "department"), ("Manufacturer", "maker"), ("Model", "model"), ("Operating system", "os")):
        p.fact(label, facts.get(k))
    cases = p.cases(0, "device:%d" % key)
    p.headline = {"online": "It answers.", "offline": "It does not answer.", "resting": "It is off, as expected at this time.", "unknown": "Whether it is on is not known."}.get(d["status"], "NetMedic has never seen it.")
    p.status = None if d["status"] in ("online", "offline") else "untested"
    if d["status"] == "unknown" and b["checked"]:
        p.headline = "It was seen last on %s (%s)." % (when(b["checked"]), b["checked_by"])
        if p.now - b["checked"] < 1800:
            p.status = None
    if t and t["uptime"] is not None:
        p.say("In this time, it was available %s." % summaries.percent(t["uptime"]), "There %s." % ("was 1 outage" if t["outages"] == 1 else "were %d outages, together %s" % (t["outages"], lasting(t["down_seconds"]))) if t["outages"] else "There was no outage.")
        if p.status == "untested" and d["status"] == "resting":
            p.status = None
    elif not b["watched"]:
        p.say("It is not tested all the time now, so nothing can be said about its availability.")
    p.figures(("Now", STATE[d["status"]]) if d["status"] not in ("unknown",) + devices.UNSEEN else None, ("Available", summaries.percent(t["uptime"])) if t and t["uptime"] is not None else None, ("Outages", str(t["outages"])) if t else None, ("Response time", ms(t["ms"]), "on average") if t and t["ms"] is not None else None, ("Data lost", amount(t["loss"], "%")) if t and t["loss"] is not None else None,
              ("Running for", lasting(b["up"])) if b["up"] else None)
    for x in f["charts"]:
        if x["data"]["shape"] == "lines":
            p.chart(x["title"], dict(x["data"], note=x["data"].get("note") if x["key"] == "traffic" else None))
    if d["status"] == "offline":
        p.finding("problem", "It does not answer%s." % (", last seen %s" % when(b["checked"]) if b["checked"] else ""), "Check its power, its cable and its network port.")
    p.judge(cases)
    here = "#/devices/%d" % key
    for w in p.store.all("SELECT * FROM warning WHERE (link = ? OR link LIKE ?) AND ended IS NULL AND dismissed IS NULL ORDER BY severity = 'problem' DESC, first DESC LIMIT 8", here, here + "/%"):
        p.finding(w["severity"], "%s. %s" % (w["title"].rstrip("."), w["text"]), "Look into this early warning: %s." % w["title"].rstrip("."))
    for x in f["power"]:
        if x["status"] in ("problem", "attention"):
            p.finding(x["status"], "%s: %s." % (x["name"], x["text"] or x["value"]), "Check %s of the device." % x["name"])
    for x in f["charts"]:
        if x["data"]["shape"] == "lines" and x["key"] in ("cpu", "memory", "power"):
            v = [y[1] for y in x["data"]["series"][0]["points"] if y[1] is not None]
            if v and sum(v) / len(v) >= 85:
                p.finding("attention", "%s: %s on average." % (x["title"], amount(sum(v) / len(v), "%")), "Find out what puts so much load on it, or plan a stronger device.")
    if b["counts"]["tickets"]:
        p.finding("attention", "%s open for it." % ("1 ticket is" if b["counts"]["tickets"] == 1 else "%d tickets are" % b["counts"]["tickets"]))
    if f["power"]:
        p.table("Power, fans and batteries", ["Part", "Value", "State"], [[x["name"], amount(x["value"], x["unit"] or "") if isinstance(x["value"], (int, float)) else x["value"] or "-", FOUND.get(x["status"], "") if x["status"] in ("problem", "attention") else "Works"] for x in f["power"]])
    p.case_table(cases, "Its incidents")
    if b["windows"]:
        p.table("Planned maintenance", ["What", "From", "Until"], [[w["name"], reports.when(w["start"]), reports.when(w["end"])] for w in b["windows"][:10]])
    if b["interfaces"]:
        port_part(p, [(x, a, st) for x, a, st in agents(r, {"device": key}) or []], deep=True)
    if p.deep:
        rows = [["Address", d["address"] or d["ip"]], ["Hardware address", d["mac"]], ["Serial number", None if p.hide else facts.get("serial")], ["Asset tag", None if p.hide else facts.get("asset")], ["Rack", facts.get("rack")], ["Known in", ", ".join(x["name"] for x in b["systems"])],
                ["In the list since", reports.when(d["created"])]]
        p.table("Technical details", ["What", "Value"], [x for x in rows if x[1]], deep=True)
        reasons(p, cases)
        p.table("Notes", ["When", "Note"], [[reports.when(n["time"]), n["text"]] for n in b["log"][:30]] if not p.hide else [], deep=True)
    p.table_of_values(["Value", "Series", "Time", "Number", "Unit"], [[x["title"], q["name"], iso(v[0]), None if v[1] is None else round(v[1], 3), x["data"]["unit"]] for x in f["charts"] if x["data"]["shape"] == "lines" for q in x["data"]["series"] for v in q["points"]])
    if t:
        p.share(t["share"])
    since = {}
    for x in f["charts"]:
        first = min((v[0] for q in x["data"].get("series", ()) for v in q["points"] if v[1] is not None), default=None)
        if first and first > p.span.start + p.span.seconds * 0.1:
            since.setdefault(first, []).append(x["title"])
    for first, names in sorted(since.items()):
        p.cover("Recorded only since %s: %s." % (when(first), ", ".join(names)))
    p.cover(*["Not measured: %s. %s" % (x["what"][:1].lower() + x["what"][1:], x["why"]) for x in f["missing"]])


@kind("inventory", "Network inventory report", "The devices that are known: how many of which kind and where, and what is missing in the list.", "inventory", asks=("group", "place", "department"), need="devices", here=True)
def inventories(p):
    rows, book = chosen(p), None
    if p.r.links.used():
        book = p.r.app.look.shelf.get(("book",), 15, lambda: inventory.Book(p.r.links, p.now))
    kinds, facts = dict(devices.CATEGORIES), {}
    for d in rows:
        x = book and book.rows.get(d["id"])
        facts[d["id"]] = {f: book.ours(x, f)[0] for f in ("maker", "model", "serial", "asset", "os")} if x and (d["id"] in book.facts or d["id"] in book.others) else {}
    p.wide = True
    if not rows:
        p.status, p.headline = "untested", "No device fits."
        return p.cover("Devices are added by hand, from a table, from another system, or by looking for them in the network.")
    count = lambda f: sorted(((v, sum((d[f] or "") == v for d in rows)) for v in {d[f] or "" for d in rows}), key=lambda x: (-x[1], x[0].lower()))          # noqa: E731
    by_kind, by_place, by_office = count("category"), count("location"), count("department")
    states = {k: sum(d["status"] == k for d in rows) for k in STATE}
    p.headline = "%s." % times(len(rows), "device")
    alone = len(by_kind) > 1 and by_kind[0][1] > by_kind[1][1]
    p.say("The most frequent kind is %s (%d)." % (kinds.get(by_kind[0][0], "Other"), by_kind[0][1]) if alone else "", "Whether they are on is not known now." if states["unknown"] + sum(states[k] for k in devices.UNSEEN) == len(rows) else "Online now: %d." % states["online"])
    p.figures(("Devices", str(len(rows))), ("Online", str(states["online"])), ("Offline", str(states["offline"])), ("Off as expected", str(states["resting"])) if states["resting"] else None, ("Not known", str(states["unknown"]), "not looked for lately") if states["unknown"] else None, ("Never seen", str(sum(states[k] for k in devices.UNSEEN)), "only in the list") if any(states[k] for k in devices.UNSEEN) else None, ("Network equipment", str(sum(d["category"] in NETWORK for d in rows))), ("Locations", str(sum(bool(x[0]) for x in by_place))))
    p.chart("By kind", {"shape": "bars", "unit": "", "rows": [{"name": kinds.get(k, "Other"), "value": n} for k, n in by_kind[:16]]})
    if len(by_place) > 1:
        p.chart("By location", {"shape": "bars", "unit": "", "rows": [{"name": k or "No location entered", "value": n} for k, n in by_place[:16]], "note": "The 16 with the most devices." if len(by_place) > 16 else None})
    if len(by_office) > 1:
        p.chart("By department", {"shape": "bars", "unit": "", "rows": [{"name": k or "No department entered", "value": n} for k, n in by_office[:16]], "note": "The 16 with the most devices." if len(by_office) > 16 else None})
    away = [d for d in rows if d["last"] and p.now - d["last"] > 30 * 86400]
    if away:
        p.finding("attention", "%s not been seen for more than 30 days: %s." % ("1 device has" if len(away) == 1 else "%d devices have" % len(away), ", ".join(d["name"] for d in away[:8]) + (" and others" if len(away) > 8 else "")), "Check whether the devices that were not seen for a long time still exist.")
    for f, what in (("location", "location"), ("department", "department")):
        n = sum(not d[f] for d in rows)
        if n and n < len(rows):
            p.finding("attention", "%s no %s." % ("1 device has" if n == 1 else "%d devices have" % n, what), "Enter the %s of the devices that have none." % what)
    waiting = p.store.one("SELECT count(*) AS n FROM device WHERE state = 'new'")["n"]
    if waiting:
        p.finding("attention", "%s found in the network, and nobody has decided about %s yet. This list does not contain %s." % (("1 device was", "it", "it") if waiting == 1 else ("%d devices were" % waiting, "them", "them")), "Decide about the devices that were found: name them, or ignore them.")
    private = p.technical and not p.hide
    row = lambda d: [d["name"], kinds.get(d["category"], "Other"), facts[d["id"]].get("maker") or "-", facts[d["id"]].get("model") or "-", d["location"] or "-", d["department"] or "-", STATE[d["status"]], when(d["last"])]          # noqa: E731
    p.table("The devices", ["Name", "Kind", "Manufacturer", "Model", "Location", "Department", "State", "Last seen"], [row(d) for d in rows])
    if p.deep:
        p.table("Addresses and numbers", ["Name", "Address", "Hardware address"] + (["Serial number", "Asset tag"] if private else []), [[d["name"], d["address"] or d["ip"] or "-", d["mac"] or "-"] + ([facts[d["id"]].get("serial") or "-", facts[d["id"]].get("asset") or "-"] if private else []) for d in rows], deep=True)
    p.table_of_values(["Name", "Kind", "Manufacturer", "Model", "Operating system", "Location", "Department", "State", "Last seen", "Important", "Address", "Hardware address"] + (["Serial number", "Asset tag"] if private else []),
                      [[d["name"], d["category"]] + [facts[d["id"]].get(f) for f in ("maker", "model", "os")] + [d["location"], d["department"], d["status"], iso(d["last"]), "yes" if d["important"] else "no", d["address"] or d["ip"], d["mac"]] + ([facts[d["id"]].get(f) for f in ("serial", "asset")] if private else []) for d in rows])
    systems = [n for k, n in (("glpi", "GLPI"), ("netbox", "NetBox"), ("zabbix", "Zabbix")) if p.r.service(k)]
    p.cover("The list of devices of NetMedic" + (", with what %s about them" % (systems[0] + " says" if len(systems) == 1 else " and ".join([", ".join(systems[:-1]), systems[-1]]) + " say") if systems else "") + ". Nothing was looked for in the network for this report.",
            "Serial numbers and asset tags are left out, because private details are hidden." if p.technical and p.hide else "")


# --- certificates ------------------------------------------------------------------------------------------------------------------------

@kind("certificates", "Certificate expiration report", "Until when the certificates of the saved services are valid, and which ones to renew first.", "lock", asks=(), here=True)
def certificates(p):
    rows = p.store.all("SELECT * FROM certificate ORDER BY expires IS NULL, expires, name")
    left = lambda c: int((c["expires"] - p.now) // 86400)          # noqa: E731
    known = [c for c in rows if c["expires"]]
    if not rows:
        p.status, p.headline = "untested", "No certificate is known."
        return p.cover("NetMedic reads the certificates of the saved services with an https address, once a day.")
    over, soon = [c for c in known if c["expires"] <= p.now], [c for c in known if 0 < c["expires"] - p.now <= SOON * 86400]
    p.headline = "%s." % ("%s expired" % ("1 certificate has" if len(over) == 1 else "%d certificates have" % len(over)) if over else "The next certificate expires in %s" % times(left(known[0]), "day") if known else "No certificate could be read")
    p.say("%s within the next %d days." % ("1 certificate expires" if len(soon) == 1 else "%d certificates expire" % len(soon), SOON) if soon else "None of the others expires within the next %d days." % SOON if over else "None expires within the next %d days." % SOON if known else "")
    p.figures(("Certificates", str(len(rows))), ("Expired", str(len(over))), ("Within 30 days", str(len(soon))), ("Within 90 days", str(sum(0 < c["expires"] - p.now <= 90 * 86400 for c in known))), ("Not readable", str(sum(bool(c["error"]) for c in rows))))
    ends, m, year = [localtime.parts(c["expires"]).strftime("%Y-%m") for c in known], localtime.parts(p.now).date().replace(day=1), []
    for _ in range(12):
        year.append({"month": m.strftime("%Y-%m"), "value": ends.count(m.strftime("%Y-%m"))})
        m = (m + datetime.timedelta(days=32)).replace(day=1)
    p.chart("How many expire in each month", {"shape": "columns", "unit": "", "rows": year})
    for c in over + soon:
        n = left(c)
        p.finding("problem" if n <= 3 else "attention", "The certificate of %s %s." % (c["name"], "expired on %s. Browsers warn everybody who opens it" % reports.when(c["expires"]) if n < 0 else "expires %s, on %s" % ("today" if n == 0 else "in %s" % times(n, "day"), reports.when(c["expires"]))), "Renew the certificate of %s%s." % (c["name"], " now" if n <= 3 else ""))
    for c in rows:
        if c["error"] and c not in over + soon:
            p.finding("attention", "The certificate of %s could not be read the last time." % c["name"], "Check whether %s answers." % c["name"])
    state = lambda c: "Not readable" if not c["expires"] else "Expired" if left(c) < 0 else "Today" if left(c) == 0 else times(left(c), "day")          # noqa: E731
    p.table("All certificates", ["Service", "Valid until", "Left", "Last read"], [[c["name"], reports.when(c["expires"]) if c["expires"] else "-", state(c), when(c["checked"])] for c in rows])
    p.table("Who issued them", ["Service", "Issued by", "Last error"], [[c["name"], c["issuer"] or "-", c["error"] or "-"] for c in rows] if p.technical else [], deep=True)
    p.table_of_values(["Service", "Valid until", "Days left", "Last read"] + (["Issued by", "Last error"] if p.technical else []), [[c["name"], iso(c["expires"]), left(c) if c["expires"] else None, iso(c["checked"])] + ([c["issuer"], c["error"]] if p.technical else []) for c in rows])
    p.cover("The saved services with an https address. Certificates of other systems are not in this report.", "Each certificate is read once a day.")


# --- warranty ------------------------------------------------------------------------------------------------------------------------------------

@kind("warranty", "Warranty and age report", "Which warranties end soon or are over, and how old the devices are, as far as GLPI says so.", "calendar", asks=(), need="devices", here=True)
def warranty(p):
    glpi, today = p.r.links.services.get("glpi"), localtime.parts(p.now).date()
    if not glpi or not glpi.on or not p.r.links.used():
        p.status, p.headline = "untested", "NetMedic is not connected to GLPI."
        return p.cover("The dates of purchase and warranty come from GLPI.")
    def day(v):          # noqa: E306
        try:
            return datetime.date(*map(int, v.split("-")))
        except (ValueError, TypeError, AttributeError):
            return None
    rows = []
    for a in glpi.assets().values():
        end, got = a.get("warranty") or "", day(a.get("bought"))
        rows.append({"name": a["host"], "model": " ".join(x for x in (a["maker"], a["model"]) if x) or "-", "place": a["location"] or "-", "supplier": a.get("supplier") or "-", "serial": a["serial"] or "-", "end": end, "left": (day(end) - today).days if day(end) else None, "bought": a.get("bought") or "", "age": (today - got).days / 365.25 if got else None})
    dated = sorted((x for x in rows if x["left"] is not None), key=lambda x: (x["left"], x["name"].lower()))
    soon, over, old = [x for x in dated if 0 <= x["left"] <= 90], [x for x in dated if x["left"] < 0], sorted((x for x in rows if (x["age"] or 0) >= 5), key=lambda x: -x["age"])
    nothing = sum(not x["end"] for x in rows)
    if not dated and not any(x["bought"] or x["end"] for x in rows):
        p.status, p.headline = "untested", "GLPI has no dates of purchase or warranty."
        return p.cover("They are in GLPI on the tab Management of each asset.", "If they are there, the user of NetMedic may not read them: its profile needs the right to read \"Financial and administrative information\".")
    p.headline = "%s within the next 90 days." % ("1 warranty ends" if len(soon) == 1 else "%d warranties end" % len(soon)) if soon else "No warranty ends within the next 90 days."
    p.say("%s over already. Nothing is known about %s." % ("1 warranty is" if len(over) == 1 else "%d warranties are" % len(over), times(nothing, "asset")))
    p.figures(("Assets", str(len(rows))), ("End within 90 days", str(len(soon))), ("Over", str(len(over))), ("Older than 5 years", str(len(old))), ("Without a date", str(nothing)))
    for x in soon[:8]:
        p.finding("attention", "The warranty of %s ends %s." % (x["name"], "today" if x["left"] == 0 else "in %s" % times(x["left"], "day")), "Have %s checked while the warranty lasts, if it has faults." % x["name"])
    head, line = ["Device", "Model", "Location", "Supplier", "Warranty until"], lambda x: [x["name"], x["model"], x["place"], x["supplier"], x["end"]]          # noqa: E731
    p.table("Warranty ends within 90 days", head + ["Left"], [line(x) + [times(x["left"], "day") if x["left"] else "Today"] for x in soon])
    p.table("Older than 5 years", ["Device", "Model", "Location", "Bought", "Age"], [[x["name"], x["model"], x["place"], x["bought"], "%.0f years" % (x["age"] // 1)] for x in old[:200]], note="%d more are in the CSV file." % (len(old) - 200) if len(old) > 200 else None)
    p.table("Warranty is over", head, [line(x) for x in reversed(over[-200:])], deep=True, note="The %d that ended last; all are in the CSV file." % 200 if len(over) > 200 else None)
    p.table_of_values(["Device", "Model"] + ["Serial number"] * (not p.hide) + ["Location", "Supplier", "Bought", "Warranty until", "Days left"], [[x["name"], x["model"]] + [x["serial"]] * (not p.hide) + [x["place"], x["supplier"], x["bought"], "no end" if x["end"] == "forever" else x["end"], x["left"]] for x in sorted(rows, key=lambda x: (x["left"] is None, x["left"] or 0, x["name"].lower()))])
    p.cover("The assets that NetMedic reads from GLPI. The dates are as somebody has entered them there. Prices are not taken over from GLPI.", "Serial numbers are left out, because private details are hidden." if p.hide else "")


# --- ports ------------------------------------------------------------------------------------------------------------------------------------

def port_rows(p, found):
    """[{...}] of the ports of these devices: what went through them in the period."""
    db, start, out = p.r.links.db, p.span.start, []
    sums = {x["nic"]: x for x in db.all("SELECT nic, min(start) AS first, sum(secs) AS secs, sum(input) AS input, sum(output) AS output, max(top_in) AS top_in, max(top_out) AS top_out, sum(errors) AS errors, sum(discards) AS discards, max(speed) AS speed, sum(down) AS down FROM traffic_slot WHERE start >= ? AND start < ? GROUP BY nic", int(start), int(p.span.until))}
    flaps = {x["nic"]: x["n"] for x in db.all("SELECT nic, count(*) AS n FROM nic_event WHERE time >= ? AND time < ? AND kind = 'down' AND nic IS NOT NULL GROUP BY nic", start, p.span.until)}
    names = {d["id"]: d["name"] for d, _, _ in found}
    for key, mine in nics(p.r, found).items():
        for n, st in mine:
            x = sums.get(n["id"])
            if not x or not x["secs"]:
                continue
            mean_in, mean_out, speed = x["input"] * 8 / x["secs"], x["output"] * 8 / x["secs"], x["speed"] or st.get("speed")
            top = max(x["top_in"] or 0, x["top_out"] or 0)
            out.append({"device": names[key], "port": n["name"], "note": n["note"] or st.get("alias") or "", "speed": speed, "in": mean_in, "out": mean_out, "top": top, "used": 100.0 * max(mean_in, mean_out) / speed if speed else None, "peak": min(100.0, 100.0 * top / speed) if speed else None,
                        "errors": round(x["errors"] or 0), "discards": round(x["discards"] or 0), "down": x["down"] or 0, "flaps": flaps.get(n["id"], 0), "first": x["first"], "up": st.get("oper") == 1, "uplink": bool(p.r.links.ports.uplink(n, st))})
    return out


def port_part(p, found, deep=False):
    """The table of the ports, with what is wrong with them as findings."""
    limits, rows = p.r.links.ports.set, port_rows(p, found)
    many = len(found) > 1
    name = lambda x: "Port %s%s%s" % (x["port"], " (%s)" % x["note"] if x["note"] else "", " of %s" % x["device"] if many else "")          # noqa: E731
    for x in sorted((x for x in rows if x["errors"] >= limits["errors"]), key=lambda x: -x["errors"])[:5]:
        p.finding("attention", "%s counted %s." % (name(x), times(x["errors"], "transmission error")), "Replace the cable or the plug of %s, and compare the settings of both ends." % name(x).replace("Port", "port", 1))
    for x in sorted((x for x in rows if (x["peak"] or 0) >= limits["high"] and x["up"]), key=lambda x: -x["peak"])[:5]:
        p.finding("attention", "%s was used up to %s of its speed." % (name(x), amount(round(x["peak"]), "%")), "Watch %s. If it is full again and again, it needs a faster connection." % name(x).replace("Port", "port", 1))
    for x in sorted((x for x in rows if x["flaps"] >= max(3, limits["flaps"])), key=lambda x: -x["flaps"])[:5]:
        p.finding("attention", "%s lost its connection %d times." % (name(x), x["flaps"]), "Check the cable and the device at %s." % name(x).replace("Port", "port", 1))
    rows.sort(key=lambda x: (-(x["errors"] > 0), -(x["peak"] or 0), x["device"].lower()))
    p.table("The ports", (["Device"] if many else []) + ["Port", "Used for", "Speed", "Received", "Sent", "Highest", "Highest use", "Errors", "Discarded", "Without a link"],
            [([x["device"]] if many else []) + [x["port"], x["note"] or "-", speed_text(x["speed"]) if x["speed"] else "-", amount(x["in"], "bit/s"), amount(x["out"], "bit/s"), amount(x["top"], "bit/s"), amount(x["peak"], "%") if x["peak"] is not None else "-", x["errors"], x["discards"], lasting(x["down"]) if x["down"] >= 60 else "-"] for x in rows],
            note="Received, sent: on average, as the device itself counts. The highest value is that of 5 minutes.", deep=deep)
    return rows


@kind("interfaces", "SNMP interface report", "The ports of switches and routers: traffic, use, errors and lost connections.", "ports", asks=("device", "group", "place", "period"), periods=("7d", "yesterday", "last-week", "week", "month", "last-month", "30d", "custom"), need="devices", here=True)
def interfaces(p):
    ports, o = p.r.links.ports, p.options
    if not ports or not ports.on or not p.r.links.used():
        p.status, p.headline = "untested", "No device is read with SNMP."
        return p.cover("The numbers of ports come from the devices themselves, through SNMP.")
    chosen(p)
    found = agents(p.r, {k: o[k] for k in ("device", "group", "place") if o[k]}) or []
    p.wide = True
    if len(found) == 1:
        p.fact("Device", found[0][0]["name"])
        p.mark = str(found[0][0]["id"])
    rows = port_part(p, found)
    if not rows:
        nothing(p, "No values of ports are known for this period." if found else "No device that fits is read with SNMP.")
        return p.cover("The numbers of ports come from the devices themselves, through SNMP.")
    busy, bad = sorted((x for x in rows if x["peak"] is not None), key=lambda x: -x["peak"]), [x for x in rows if x["errors"]]
    p.headline = "%s of %s." % (times(len(rows), "port"), times(len(found), "device"))
    p.say("The busiest one reached %s of its speed: port %s of %s." % (amount(busy[0]["peak"], "%"), busy[0]["port"], busy[0]["device"]) if busy else "", "%s errors." % ("1 port counted" if len(bad) == 1 else "%d ports counted" % len(bad)) if bad else "No port counted an error.")
    p.figures(("Devices", str(len(found))), ("Ports with values", str(len(rows))), ("With a link now", str(sum(x["up"] for x in rows))), ("With errors", str(len(bad))), ("Lost their link", str(sum(bool(x["flaps"]) for x in rows))))
    p.chart("The busiest ports: highest use of their speed", {"shape": "bars", "unit": "%", "max": 100, "rows": [{"name": "%s, %s" % (x["device"], x["port"]), "value": round(x["peak"], 1), "text": amount(x["top"], "bit/s")} for x in busy[:12] if x["peak"] >= 0.1]})
    few = [x for x in bad if x["errors"] < ports.set["errors"]]
    if few:
        p.finding("healthy", "%s only a few errors: %s. A good cable counts none." % ("1 port counted" if len(few) == 1 else "%d ports counted" % len(few), ", ".join("%s of %s (%d)" % (x["port"], x["device"], x["errors"]) for x in few[:4]) + (" and others" if len(few) > 4 else "")))
    if bad:
        p.chart("Ports with errors", {"shape": "bars", "unit": "", "rows": [{"name": "%s, %s" % (x["device"], x["port"]), "value": x["errors"]} for x in sorted(bad, key=lambda x: -x["errors"])[:12]]})
    silent = [(d, a) for d, a, _ in found if a["error"]]
    for d, a in silent[:5]:
        p.finding("problem", "%s does not answer with SNMP now. Its last values are from %s." % (d["name"], when(a["worked"])), "Check the SNMP access of %s." % d["name"])
    p.table("How the devices were read", ["Device", "Last answer", "Error"], [[d["name"], when(a["worked"]), a["error"] or "-"] for d, a, _ in found], deep=True)
    p.table_of_values(["Device", "Port", "Used for", "Speed bit/s", "Received bit/s", "Sent bit/s", "Highest bit/s", "Average use %", "Highest use %", "Errors", "Discarded", "Seconds without a link", "Lost its link"],
                      [[x["device"], x["port"], x["note"], x["speed"], round(x["in"]), round(x["out"]), round(x["top"]), None if x["used"] is None else round(x["used"], 2), None if x["peak"] is None else round(x["peak"], 2), x["errors"], x["discards"], round(x["down"]), x["flaps"]] for x in rows])
    first = min(x["first"] for x in rows)
    p.cover("The devices count by themselves, and NetMedic reads the counters.", "The first values are from %s. Nothing is known about the time before." % reports.when(first) if first > p.span.start + 3600 else "", "The traffic of ports is kept for %d days." % ports.set["keep"],
            "Ports without any value in this period are left out.")


# --- tickets -------------------------------------------------------------------------------------------------------------------------------------

@kind("tickets", "Support ticket summary", "The tickets that were made or linked in NetMedic: how many, how urgent, and what is still open.", "mail", periods=("30d", "last-week", "last-month", "week", "month", "7d", "90d", "custom"), need="technical details")
def tickets(p):
    desk = p.r.service("desk")
    if not desk:
        p.status, p.headline = "untested", "Zoho Desk is not connected."
        return p.cover("An administrator can connect it in the settings.")
    hidden = desk.hidden_from(p.r.names)
    made = [desk.shown(t) for t in p.r.links.db.all("SELECT * FROM ticket WHERE state NOT IN ('dropped', 'withdrawn') AND created >= ? AND created < ?" + hidden + " ORDER BY created DESC", p.span.start, p.span.until)]
    old = [desk.shown(t) for t in p.r.links.db.all("SELECT * FROM ticket WHERE closed = 0 AND state NOT IN ('dropped', 'withdrawn', 'gone') AND created < ?" + hidden + " ORDER BY created", p.span.start)]
    still = [t for t in made if not t["closed"]]
    if not made and not old:
        p.headline = "No ticket was made or linked in this period, and none from before is still open."
    else:
        p.headline = "%s." % (times(len(made), "new ticket") if made else "No new ticket")
        p.say("%s closed." % ("1 of them is" if len(made) - len(still) == 1 else "%d of them are" % (len(made) - len(still))) if made else "", "%s open since before this period." % ("1 more is" if len(old) == 1 else "%d more are" % len(old)) if old else "")
        p.figures(("New", str(len(made))), ("Closed", str(len(made) - len(still)), "of the new ones"), ("Still open", str(len(still) + len(old)), "all together"), ("Without a person", str(sum(not t["assignee"] for t in still + old)), "of the open ones"), ("Made automatically", str(sum(t["auto"] for t in made))))
        p.chart("New tickets", p.per_day([{"start": t["created"]} for t in made]))
        for title, f, none in (("By priority", "priority", "Without a priority"), ("By state", "state_text", "Without a state")):
            count = {}
            for t in made + old:
                count[t[f] or none] = count.get(t[f] or none, 0) + 1
            p.chart(title, {"shape": "bars", "unit": "", "rows": [{"name": k, "value": n} for k, n in sorted(count.items(), key=lambda x: -x[1])[:10]], "note": "New ones, and those that were open before."})
        late, free = [t for t in still + old if p.now - t["created"] > 7 * 86400], [t for t in still + old if not t["assignee"] and t["state"] == "there"]
        if late:
            t = min(late, key=lambda t: t["created"])
            p.finding("attention", "%s open for more than 7 days. The oldest one: %s%s, since %s." % ("1 ticket is" if len(late) == 1 else "%d tickets are" % len(late), "#%s " % t["number"] if t["number"] else "", t["subject"], reports.when(t["created"])), "Go through the tickets that are open for more than a week.")
        if free:
            p.finding("attention", "Nobody is entered for %s." % times(len(free), "open ticket"), "Give each open ticket to a person.")
        failed = [t for t in still + old if t["state"] in ("failed", "unsure") or t["state"] == "waiting" and t["error"]]
        if failed:
            p.finding("problem", "%s not reached Zoho Desk." % ("1 ticket has" if len(failed) == 1 else "%d tickets have" % len(failed)), "Open the page Tickets and send them again.")
    people = not p.hide
    line = lambda t: ["#%s" % t["number"] if t["number"] else "-", t["subject"], t["state_text"], t["priority"] or "-"] + ([t["assignee"] or "-"] if people else []) + [reports.when(t["created"]), ", ".join(x["text"] for x in t["about"] if x["text"]) or "-"]          # noqa: E731
    head = ["Number", "Subject", "State", "Priority"] + (["Person"] if people else []) + ["Made", "About"]
    p.wide = True
    p.table("New tickets of this period", head, [line(t) for t in made], empty="No new ticket.")
    p.table("Open since before this period", head, [line(t) for t in old])
    p.table_of_values(["Number", "Subject", "State", "Closed", "Priority"] + (["Person"] if people else []) + ["Made", "Last change", "Automatic", "About"], [[t["number"], t["subject"], t["state_text"], "yes" if t["closed"] else "no", t["priority"]] + ([t["assignee"]] if people else []) + [iso(t["created"]), iso(t["changed"]), "yes" if t["auto"] else "no", ", ".join(x["text"] for x in t["about"] if x["text"])] for t in made + old])
    state = desk.state()
    p.cover("Tickets that were made or linked in NetMedic. Others in Zoho Desk are not counted.", "The states are as they were read last, on %s." % reports.when(state["worked"]) if state.get("worked") else "The states were never read from Zoho Desk.", "The names of persons are left out, because private details are hidden." if p.hide else "")

