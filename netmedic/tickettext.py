"""What a ticket says: the facts about an incident, a device, a port, a problem of Zabbix, a warning or a test, in plain words.

The same facts decide which things are one and the same trouble, so that it gets one ticket. Passwords and tokens are always
taken out of the text, and internal addresses and names of servers as well unless an administrator allows them.
"""
import re
from types import SimpleNamespace

from . import incidents, localtime, merakifind, ports, reports, settings, unify, zabbix_words
from .core import UserError
from .parts import plain
from .privacy import Redactor, safe_note

KINDS = {"wazuh": "Wazuh problem", "case": "Incident", "device": "Device", "port": "Switch port", "zabbix": "Problem in Zabbix", "warning": "Warning", "run": "Test"}
TROUBLE = ("case", "zabbix", "warning")                # these begin and end by themselves
TODO = {
    "gateway": ["Look whether the router has power and whether its lights are as usual.", "Check the cable between the router and this network.", "If nothing helps, restart the router. Everybody loses the connection for a few minutes."],
    "internet": ["Look whether the router reports a connection to the provider.", "Ask the provider whether there is an outage.", "If there is a second line, switch to it."],
    "dns": ["Check whether the name server runs.", "Compare the name servers that this network hands out with those that should be used."],
    "service": ["Check whether the server is running and whether the service was stopped or updated.", "Try it from another network segment. If it works there, look at the network in between."],
    "device": ["Look whether the device has power and whether its network cable is plugged in.", "Check the switch port that it is connected to.", "If it was moved or replaced on purpose, change it in the list of devices."],
    "port": ["Check the cable and the device at the other end.", "Look at the errors of this port, and try another cable or another port."],
    "site": ["Ask somebody there whether the internet works.", "If it does, check whether the computer with NetMedic is running."],
}


CLOUD = 10 ** 12                                       # an alert of Cisco Meraki is a warning with a number from here on; an older version then only misses it


SPOT = 10 ** 14                                        # and a finding of NetMedic in the values of Cisco Meraki from here on


def device_in(link):
    """The device that a warning is about."""
    m = re.match(r"^#/devices/(\d+)", link or "")
    return int(m.group(1)) if m else None


def _device(links, key):
    return links.monitor.store.one("SELECT id, name, category, address, ip, location, department FROM device WHERE id = ?", key)


def _blank(kind, ref, title, meaning="", severity="problem", start=None, end=None):
    return {"kind": kind, "ref": str(ref), "title": title, "meaning": meaning, "severity": severity, "start": start, "end": end, "found": [], "todo": [], "devices": [], "place": "", "department": "", "category": "", "state": "", "also": set(), "root": "", "site": 0}


def facts(links, kind, ref, now, run=None):
    """Everything that is known about one thing. Raises UserError if there is no such thing. run: the record of a test."""
    if kind not in KINDS or not isinstance(ref, str) or not (kind == "run" or re.match(r"^\d{1,20}$", ref)):
        raise UserError("bad request")
    f = {"wazuh": _wazuh, "case": _case, "device": _of_device, "port": _port, "zabbix": _zabbix, "warning": _warning, "run": _run}[kind](links, ref, now, run)
    rows = [d for d in (_device(links, k) for k in f["devices"]) if d]
    f["devices"], f["rows"] = [d["id"] for d in rows], rows
    if rows:
        f["place"], f["department"], f["category"] = f["place"] or rows[0]["location"], f["department"] or rows[0]["department"], f["category"] or rows[0]["category"]
    if not f["place"]:
        f["place"] = links.monitor.names().get(f["site"]) or ""
    return f


def _case(links, ref, now, run):
    store = links.monitor.store
    c = store.one("SELECT * FROM cases WHERE id = ?", int(ref))
    if not c:
        raise UserError("that incident no longer exists")
    title, meaning = plain("down", c["part"], c["name"])
    f = _blank("case", ref, title, meaning, "problem", c["start"], c["end"])
    parts = incidents.parts_of(store, c)
    f["found"] = ["%s: no answer since %s%s%s" % (p["name"], reports.when(p["start"]), ", worked again at %s" % reports.when(p["end"]) if p.get("end") else "", ". Technical reason: %s" % p["detail"] if p.get("detail") else "") for p in parts[:30]] + (["and %d more" % (len(parts) - 30)] if len(parts) > 30 else [])
    f["todo"], f["site"], f["root"] = TODO.get(c["part"], []), int(c["root"][5:]) if c["part"] == "site" else c["site"], c["root"]
    f["devices"] = sorted(set().union(*unify.devices_of(links, unify.keys_of(store, c)).values() or [set()]))
    if c["root"].startswith(("device:", "port:")):         # the device that failed first comes first
        first = int(c["root"].split(":")[1])
        f["devices"].sort(key=lambda d: d != first)
    f["found"] += list(dict.fromkeys(t for d in f["devices"][:5] for t in merakifind.lines(links, d)))[:6]
    n = incidents.before(store, c)
    if n >= incidents.OFTEN:
        f["found"].append("It is incident number %d of this part within %d days." % (n, incidents.OFTEN_DAYS))
    if c["resolution"]:
        f["found"].append("Solution, as entered: %s" % c["resolution"])
    f["also"] = {("zabbix", p["event"]) for p in unify.problems_of(links, c)}
    return f


def _of_device(links, ref, now, run):
    d = _device(links, int(ref))
    if not d:
        raise UserError("that device no longer exists")
    store, t = links.monitor.store, links.monitor.targets.get("device:%s" % ref)
    down = getattr(t, "down", None)
    title, meaning = plain("down", "device", d["name"]) if down else ("Problem with %s" % d["name"], "")
    f = _blank("device", ref, title, meaning, "problem" if down else "attention", down["start"] if down else None)
    f["devices"], f["todo"], f["state"] = [d["id"]], TODO["device"] if down else [], "" if t is None else "does not answer" if down else "answers"
    for c, whose in unify.cases_near(links, now - 1, now):
        if d["id"] in whose and c["end"] is None:
            f["found"].append("Incident %d since %s: %s" % (c["id"], reports.when(c["start"]), plain("down", c["part"], c["name"])[0]))
            f["also"].add(("case", str(c["id"])))
    f["found"] += ["%s. %s" % (w["title"], w["text"]) for w in store.all("SELECT title, text, link FROM warning WHERE ended IS NULL ORDER BY first DESC") if device_in(w["link"]) == d["id"]][:10]
    f["found"] += [t for t in merakifind.lines(links, d["id"]) if not any(t[14:60] in x for x in f["found"])]
    return f


def _port(links, ref, now, run):
    r = links.db.one("SELECT * FROM nic WHERE id = ?", int(ref)) if links.used() else None
    d = _device(links, r["device"]) if r else None
    if not d:
        raise UserError("that port no longer exists")
    p = ports.row(links.ports, r)
    words = p["look_text"] if isinstance(p["look_text"], str) else str(p["look_text"] or "")
    f = _blank("port", ref, "Port %s of %s: %s" % (r["name"], d["name"], words[:1].lower() + words[1:]), "", "problem" if p["look"] == "fault" else "attention", p["since"])
    f["devices"], f["todo"] = [d["id"]], TODO["port"]
    name = r["note"] or p["alias"]
    f["found"] = [x for x in ("Description of the port: %s" % name if name else "", "Speed: %s%s" % (p["speed_text"], ", %s duplex" % p["duplex"] if p["duplex"] else "") if p["speed_text"] and p["up"] else "", "Connected device: %s" % ", ".join(x["name"] for x in p["devices"]) if p["devices"] else "") if x] + [str(w) for w in p["words"]]
    f["found"] += ["%s: %s" % (reports.when(e["time"]), e["text"]) for e in links.db.all("SELECT time, text FROM nic_event WHERE nic = ? AND time > ? ORDER BY time DESC LIMIT 5", r["id"], now - 7 * 86400)]
    key = "port:%d:%d" % (r["device"], r["id"])
    f["also"] = {("case", str(c["id"])) for c in links.monitor.store.all("SELECT id FROM cases WHERE site = 0 AND root = ? AND end IS NULL", key)}
    f["also"] |= {("warning", str(w["id"])) for w in links.monitor.store.all("SELECT id, key FROM warning WHERE ended IS NULL AND kind = 'port'") if w["key"].startswith("snmp:%d:" % r["device"]) and w["key"].endswith(":%d" % r["id"])}
    return f


def _wazuh(links, ref, now, run):
    import json
    r = links.db.one("SELECT payload FROM wazuh_issue WHERE id=?", ref)
    if not r or not links.services["wazuh"].on:
        raise UserError("This Wazuh problem is unavailable.")
    row = json.loads(r["payload"])
    f = _blank("wazuh", ref, "%s — %s" % (row["name"], row["title"]), row["advice"],
               "problem" if row["level"] >= 12 else "attention")
    f["found"].append("Last seen " + reports.when(row["last"]))
    f["found"].append("Wazuh rule %s, level %d, %d occurrences in the recorded window." % (row["rule"], row["level"], row["count"]))
    return f


def _zabbix(links, ref, now, run):
    r = links.db.one("SELECT * FROM problem WHERE event = ?", ref) if links.used() else None
    if not r:
        raise UserError("that problem no longer exists")
    data, w = unify.stored_json(r["data"]), zabbix_words.explain(r["name"])
    host, device = (data.get("hosts") or [{}])[0].get("name", ""), unify.linked(links, "zabbix")[0].get(r["host"])
    f = _blank("zabbix", ref, "%s: %s" % (host, r["name"]) if host and host.lower() not in r["name"].lower() else r["name"], w["means"], "problem" if r["severity"] >= 4 else "attention", r["start"], r["end"])
    f["devices"], f["todo"] = [device] if device else [], [w["todo"]]
    if data.get("values"):
        f["found"].append("Measured by Zabbix: %s" % data["values"])
    if device:
        f["also"] = {("case", str(c["id"])) for c in unify.cases_for(unify.cases_near(links, r["start"], r["end"] or now), device, r["start"], r["end"])}
    return f


def _alert(links, ref, now):
    """An alert that Cisco Meraki itself reported."""
    from .merakialerts import Alerts, CATEGORIES
    from .merakiview import View
    v = View(SimpleNamespace(monitor=links.monitor, links=links), now)
    a = Alerts(v).one(int(ref) - CLOUD)
    f = _blank("warning", ref, a["name"], a["text"], a["severity"] if a["severity"] != "information" else "attention", a["start"] or a["first"], a["over"])
    f["place"], f["state"] = a["place"] or a["net"], a["state_text"]
    f["devices"] = [v.linked()[d["id"]] for d in a["devices"] if d["id"] in v.linked()]
    f["found"] = ["Reported by Cisco Meraki, network %s, category %s" % (a["net"], CATEGORIES.get(a["category"], a["category"]))] + ["Device: %s%s" % (d["name"], ", port %s" % d["port"] if d["port"] else "") for d in a["devices"]] + ["Documentation: %s" % k["url"] for k in a["links"]]
    if a["case"]:
        f["also"] = {("case", str(a["case"]["id"]))}
    return f


def _finding(links, ref, now):
    """What NetMedic recognized in the values of Cisco Meraki, or a client that cannot connect."""
    from . import merakifail
    from .merakiview import View
    v = View(SimpleNamespace(monitor=links.monitor, links=links), now)
    key = merakifind.by_number(v.db, int(ref)) if v.db else None
    r = v.db.one("SELECT * FROM finding WHERE key = ?", key) if key else None
    if not r and not (key or "").startswith("client:"):
        raise UserError("that finding no longer exists")
    if r:
        x = merakifind.view(r)
        f = _blank("warning", ref, x["title"], "%s %s" % (x["text"], x["why"]), "attention" if x["severity"] == "information" else x["severity"], x["begun"], x["ended"])
        f["found"] = ["Certainty: %s" % x["sure_text"]] + ["%s: %s" % (k, t) for k, t in x["measured"][:14]] + (["Development: %s" % x["trend"]] if x["trend"] else [])
        f["todo"] = x["checks"]
        net = r["net"]
        w = links.monitor.store.one("SELECT id FROM warning WHERE key = ? ORDER BY id DESC LIMIT 1", "meraki:find:" + key) if links.monitor.store else None
        f["also"] = {("warning", str(w["id"]))} if w else set()
        f["devices"] = [d for d in [v.linked().get(r["part"])] if d]
    else:
        _, net, mac = key.split(":", 2)
        d = merakifail.Failures(v).one(net, mac)
        f = _blank("warning", ref, "%s cannot connect to the wireless network" % d["name"], d["means"], "attention", d["sum"]["first"])
        f["found"] = ["Hardware address: %s" % mac, "Manufacturer: %s" % d["maker"], "Failed tries: %d" % d["sum"]["n"], "Most frequent reason: %s" % d["sum"]["reason_text"], "Access points: %s" % ", ".join(p["ap"] for p in d["places"][:6])] + ([] if d["inventory"] else [merakifail.NOBODY])
        f["todo"], f["devices"] = d["checks"], [d["device"]] if d["device"] else []
    f["place"] = v.x.place(net) or v.net(net)["name"]
    return f


def _warning(links, ref, now, run):
    if int(ref) >= SPOT:
        return _finding(links, ref, now)
    if int(ref) >= CLOUD:
        return _alert(links, ref, now)
    w = links.monitor.store.one("SELECT * FROM warning WHERE id = ?", int(ref))
    if not w:
        raise UserError("that warning no longer exists")
    f = _blank("warning", ref, w["title"], w["text"] + (" Estimate: %s" % w["forecast"] if w["forecast"] else ""), w["severity"], w["first"], w["ended"])
    device = device_in(w["link"])
    f["devices"], f["found"] = [device] if device else [], [w["detail"]] if w["detail"] else []
    return f


def _run(links, ref, now, run):
    if not run or run["id"] != ref:
        raise UserError("that run is no longer available")
    r = run.get("result") or {}
    f = _blank("run", ref, r.get("headline") or run.get("verdict") or "Result of the test: %s" % (r.get("problem") or run["title"]), r.get("meaning") or "", run["status"] if run["status"] in ("problem", "attention", "healthy") else "attention", run["started"], run.get("ended"))
    f["todo"] = list(r.get("actions") or [])
    f["found"] = ["Tested: %s" % x for x in (r.get("target"),) if x] + (reports.plain_findings(r)[0] if r else [])
    if run.get("note"):
        f["found"].insert(0, "In the user's words: %s" % run["note"])
    host = unify.plain_ip(str(r.get("target") or "").split(":")[0])
    if host:
        f["devices"] = [d["id"] for d in links.monitor.store.all("SELECT id FROM device WHERE state = 'known' AND (address = ? OR ip = ?)", host, host)] if links.monitor.store else []
    return f


# --- the text --------------------------------------------------------------------------------------------------------------------

def _systems(links, rows):
    """What NetBox and Zabbix know about these devices."""
    out, box, zab = [], links.services.get("netbox"), links.services.get("zabbix")
    if box and box.on and rows:
        mine, records = unify.linked(links, "netbox")[1], box.records()
        for d in rows[:3]:
            r = records.get(mine.get(d["id"]))
            if r:
                where = ", ".join(str(x) for x in (r.get("site"), r.get("room"), r.get("rack") and "rack %s" % r["rack"], r.get("position") and "unit %g" % r["position"]) if x)
                what = ", ".join(x for x in (" ".join((r.get("maker") or "", r.get("model") or "")).strip(), r.get("serial") and "serial number %s" % r["serial"], r.get("asset") and "asset tag %s" % r["asset"], where, r.get("department") and "belongs to %s" % r["department"]) if x)
                out.append(("From the inventory (NetBox)", "%s: %s" % (r["name"], what or "no details")))
    if zab and zab.on and rows:
        mine, levels = unify.linked(links, "zabbix")[1], dict(_levels())
        refs = [mine[d["id"]] for d in rows if d["id"] in mine]
        for p in links.db.all("SELECT * FROM problem WHERE end IS NULL AND host IN (%s) ORDER BY severity DESC, start DESC LIMIT 8" % ",".join("?" * len(refs)), *refs) if refs else []:
            out.append(("Problems in Zabbix now", "%s (%s, since %s)" % (p["name"], levels.get(p["severity"], ""), reports.when(p["start"]))))
    return out


def _levels():
    from .zabbix import LEVELS
    return LEVELS


def compose(links, things, now, addresses=False, names=()):
    """(subject, text) of a ticket about these facts, the most important first. addresses: may internal ones be in it? names: hosts that are hidden then."""
    from .devices import CATEGORIES
    kinds, first, lines = dict(CATEGORIES), things[0], []
    subject = first["title"] if len(things) == 1 else "%s, and %d more" % (first["title"], len(things) - 1)
    if first["place"] and first["place"].lower() not in subject.lower():
        subject += " (%s)" % first["place"]

    def block(title, rows, mark="- "):
        rows = [r for r in rows if r]
        if rows:
            lines.extend(["", title] + [("%d. " % n if mark == "1" else mark) + r for n, r in enumerate(rows, 1)])
    for f in things[:20]:
        lines += ["", f["title"] + "."] + ([f["meaning"]] if f["meaning"] else [])
        rows = f["rows"]
        if rows:
            lines.append("Affected: " + ", ".join("%s (%s%s)" % (d["name"], kinds.get(d["category"], "Device").lower(), ", " + (d["address"] or d["ip"]) if d["address"] or d["ip"] else "") for d in rows[:10]) + (" and %d more" % (len(rows) - 10) if len(rows) > 10 else ""))
        lines += ["%s: %s" % (k, v) for k, v in (("Location", f["place"]), ("Department", f["department"]), ("State", f["state"])) if v]
        if f["start"]:
            lines.append("%s: %s" % ("Tested" if f["kind"] == "run" else "Began", reports.when(f["start"])))
            if f["kind"] != "run":
                lines.append("Ended: %s, after %s" % (reports.when(f["end"]), localtime.lasting(f["end"] - f["start"])) if f["end"] else "Still going on, for %s so far" % localtime.lasting(max(0, now - f["start"])))
        block("What was found" if len(things) == 1 else "Found:", f["found"][:40])
    block("What you can do", list(dict.fromkeys(t for f in things for t in f["todo"]))[:8], "1")
    seen, extra = set(), {}
    for d in (d for f in things for d in f["rows"]):
        if d["id"] not in seen:
            seen.add(d["id"])
            for title, text in _systems(links, [d]) if len(seen) <= 5 else []:
                extra.setdefault(title, []).append(text)
    for title, rows in extra.items():
        block(title, rows)
    site, link = settings.current()["site_name"], links.monitor.alerts.link
    cases = ["incident %s" % f["ref"] for f in things if f["kind"] == "case"][:10]
    lines += ["", "Reported by NetMedic%s%s" % (" at %s" % site if site else "", ": " + ", ".join(cases) if cases else "")] + ([link] if link else [])
    text = safe_note("\n".join(lines).strip())
    if not addresses:
        hide = Redactor(names, internal=True)
        text, subject = hide(text), hide(subject)
    return " ".join(safe_note(subject).split())[:200], text[:30000]


def recovery(links, things, now):
    """The private note when everything that a ticket is about is over."""
    start, end = min(f["start"] for f in things), max(f["end"] for f in things)
    lines = ["The problem is over. It did not come back within ten minutes.",
             "Began: %s" % reports.when(start), "Recovered: %s" % reports.when(end), "Lasted: %s" % localtime.lasting(end - start), ""]
    for f in things[:20]:
        lines.append("- %s: %s to %s (%s)" % (f["title"], reports.when(f["start"]), reports.when(f["end"]), localtime.lasting(f["end"] - f["start"])))
        lines += ["  " + x for x in f["found"] if "Technical reason: " in x or x.startswith("Solution, ")][:4]
    lines += ["", "This note is written automatically. The ticket stays open until somebody closes it."]
    return safe_note("\n".join(lines))


def report_of(links, kind, ref, now, run=None, names=()):
    """(file name, page) of the cleaned report that can be attached, or None if there is none for this kind."""
    if kind == "run" and run:
        r = reports.build(run, "technician", True, False, names)
    elif kind == "case":
        r = Redactor(names, internal=True).tree(incidents.report(incidents.load(links.monitor.store, int(ref), links.monitor.names(), True, now), True))
        r["hidden"] = True
    else:
        return None
    return r["id"] + ".html", reports.as_html(r, links.monitor.alerts.letterhead())
