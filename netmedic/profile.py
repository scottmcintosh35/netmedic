"""The page of one device: what it is and where that is known from, how it did over time, and everything that ever happened to it.

What a system does not say stays empty. Nothing is asked for here: the values are those that the monitoring, SNMP and the
connections have read already.
"""
from . import devices, inventory, merakifind, netinfo, unify
from . import ports as portpages
from .alerts import occurrences
from .core import UserError
from .dashstore import only, words
from .monitoring import PERIODS
from .parts import plain
from .permissions import allowed
from .privacy import safe_note
from .widgets import Round, off
from .widgetsnet import latency, loss

HALF = 1800                                            # seconds of one stored value of the health
KEEP = 31 * 86400
GAUGES = {"cpu": ("Processor load", "%"), "memory": ("Memory in use", "%"), "temperature": ("Temperature", "°C"), "battery": ("Battery charge", "%"), "power": ("Load of the power supply", "%")}
PAGE, MOST_REMARKS = 50, 500
KINDS = {"incident": "Incidents", "zabbix": "Problems in Zabbix", "meraki": "Findings in Cisco Meraki", "port": "Ports", "trap": "Messages of the device", "test": "Tests", "work": "Maintenance", "note": "Notes", "ticket": "Tickets", "inventory": "Inventory"}
FROM = dict(inventory.SOURCES, netmedic="Read with SNMP", mac="Guessed from the hardware address", watch="Monitoring")


# --- the health over time --------------------------------------------------------------------------------------------------------------

def gauges(health):
    """{part: value} of a reading: of several processors or sensors the highest, of several batteries the lowest."""
    out = {}
    for x in health:
        g, v = x.get("group"), x.get("value")
        if g in GAUGES and isinstance(v, (int, float)) and not isinstance(v, bool) and x.get("unit") == GAUGES[g][1]:
            out[g] = v if g not in out else min(out[g], v) if g == "battery" else max(out[g], v)
    return out


class Recorder:
    """Keeps the health that SNMP reads, one value for every half hour, so that there is something to compare with."""

    def __init__(self, look):
        self.look, self.cleaned = look, 0.0

    def __call__(self, device, born, health, now):
        values = gauges(health)
        if not values or not self.look.usable():
            return
        db, start, steps = self.look.db, int(now // HALF * HALF), []
        for part, v in values.items():
            r = db.one("SELECT n, total, top FROM gauge WHERE device = ? AND part = ? AND start = ? AND born = ?", device, part, start, born)
            steps.append(("INSERT OR REPLACE INTO gauge VALUES (?, ?, ?, ?, ?, ?, ?)", (device, part, start, born, r["n"] + 1 if r else 1, (r["total"] if r else 0) + v, max(r["top"], v) if r else v)))
        if now - self.cleaned > 6 * 3600:
            self.cleaned = now
            steps.append(("DELETE FROM gauge WHERE start < ?", (int(now - KEEP),)))
        db.write(*steps)


# --- what it is ------------------------------------------------------------------------------------------------------------------------------

def _facts(app, r, d, now):
    """What the systems say about it: {field: (value, source)}."""
    out = {}
    if r.links.used():
        book = app.look.shelf.get(("book",), 15, lambda: inventory.Book(r.links, now))
        row = book.rows.get(d["id"])
        for f in ("maker", "model", "serial", "asset", "os", "user") if row else ():
            v, source, _ = book.ours(row, f)
            if v:
                out[f] = (v, source)
        n = r.service("netbox")
        ref = unify.linked(r.links, "netbox")[1].get(d["id"]) if n else None
        x = n.records().get(ref) if ref else None
        if x and x.get("rack"):
            out["rack"] = (", ".join([x["rack"]] + (["unit %g" % x["position"]] if x.get("position") else []) + ([str(x["face"]).lower()] if x.get("face") else [])), "netbox")
    if "maker" not in out and d["vendor"]:
        out["maker"] = (d["vendor"], "mac")
    return out


def _systems(r, d):
    """Where the same device is found in other systems: [{service, name, link}]. Only what this person may see."""
    out = []
    if not r.links.used() or not r.technical:
        return out
    for name, label, link in (("zabbix", "Zabbix", "host_link"), ("netbox", "NetBox", "link"), ("glpi", "GLPI", "link")):
        x = r.service(name)
        ref = unify.linked(r.links, name)[1].get(d["id"]) if x else None
        if ref:
            out.append({"service": name, "name": label, "link": getattr(x, link)(ref)})
    desk = r.service("desk")
    if desk:
        t = r.links.db.one("SELECT t.number, t.url FROM ticket t JOIN ticket_about a ON a.ticket = t.id WHERE a.kind = 'device' AND a.ref = ? AND t.url IS NOT NULL AND t.closed = 0 ORDER BY t.id DESC LIMIT 1", str(d["id"]))
        if t and t["url"]:
            out.append({"service": "desk", "name": "Zoho Desk", "link": t["url"], "text": "Ticket %s" % t["number"] if t["number"] else ""})
    return out


def windows(monitor, key, now):
    """Planned maintenance that covers a target, the next first."""
    a = monitor.alerts
    with a.lock:
        rows = [(w, occurrences(w, now)) for w in a.windows if not w["targets"] or key in w["targets"]]
    return sorted(({"id": w["id"], "name": w["name"], "start": o[0], "end": o[1], "repeat": w["repeat"], "everything": not w["targets"], "now": o[0] <= now} for w, o in rows if o), key=lambda w: w["start"])


def build(app, who, key, now):
    """The head of the page and its first tab."""
    r = Round(app, who, now)
    d = devices.load(app.monitor, key, r.s, now)
    facts, target = _facts(app, r, d, now), app.monitor.targets.get("device:%d" % key)
    checked, by, up, up_from = d["last"], "seen in the network", None, None
    if target and target.time and target.last and target.last["ok"] and target.time > (checked or 0):
        checked, by = target.time, "by the monitoring"
    agent = r.links.db.one("SELECT worked, up, state, error FROM agent WHERE device = ? AND born = ?", key, d["created"]) if r.links.used() and r.links.ports and r.links.ports.on else None
    if agent and agent["worked"]:
        if agent["worked"] > (checked or 0):
            checked, by = agent["worked"], "read with SNMP"
        since = (unify.stored_json(agent["state"]).get("who") or {}).get("uptime")
        if since is not None and not agent["error"]:
            up, up_from = since + max(0.0, now - agent["worked"]), "netmedic"
    if up is None and target and d["status"] == "online":
        t = app.monitor.store.one("SELECT max(end) AS t FROM incident WHERE target = (SELECT id FROM target WHERE key = ?) AND kind = 'down'", "device:%d" % key)["t"]
        first = app.monitor.store.one("SELECT min(start) AS t FROM span WHERE target = (SELECT id FROM target WHERE key = ?)", "device:%d" % key)["t"]
        if t or first:
            up, up_from = now - (t or first), "watch"
    kind = dict(d["categories"]).get(d["category"], "Other")
    row = lambda k, label, v, source="": {"key": k, "label": label, "value": v or None, "source": FROM.get(source, source) if v else ""}          # noqa: E731
    from_ = lambda k, label: row(k, label, *facts.get(k, ("", "")))          # noqa: E731
    rows = [row("category", "Category", kind), from_("maker", "Manufacturer"), from_("model", "Model"), from_("serial", "Serial number"), from_("asset", "Asset tag"), row("location", "Location", d["location"]), row("department", "Department", d["department"]), from_("rack", "Rack location")]
    if allowed(who, "people") and "user" in facts:
        rows.append(from_("user", "Assigned user"))
    if "os" in facts:
        rows.insert(3, from_("os", "Operating system"))
    systems, notes = _systems(r, d), remarks(app, d)
    db = r.links.db if r.links.used() else None
    counts = {"incidents": app.monitor.store.one("SELECT count(*) AS n FROM cases WHERE site = 0 AND root = ? AND end IS NULL", "device:%d" % key)["n"], "notes": len(notes) + bool(d["notes"]),
              "tickets": db.one("SELECT count(DISTINCT t.id) AS n FROM ticket t JOIN ticket_about a ON a.ticket = t.id WHERE a.kind = 'device' AND a.ref = ? AND t.closed = 0 AND t.state != 'dropped'", str(key))["n"] if db and r.service("desk") else 0}
    return {"network": netinfo.build(app, r, d, now, _line_to), "now": now, "device": {k: v for k, v in d.items() if k not in ("log", "incidents", "categories", "now")}, "categories": d["categories"], "log": d["log"], "remarks": notes, "badges": inventory.badges(r.links).get(key, []), "kind": kind, "rows": rows, "checked": checked, "checked_by": by if checked else "", "up": up, "up_from": FROM.get(up_from), "watched": bool(target), "interfaces": bool(agent), "systems": systems, "counts": counts,
            "windows": windows(app.monitor, "device:%d" % key, now), "may": {"me": who["name"], "all": allowed(who, "accounts"), "maintenance": allowed(who, "alerts"), "ticket": bool(r.service("desk")) and allowed(who, "tickets"), "test": allowed(who, "solve"), "tools": allowed(who, "tools"), "report": allowed(who, "devices"), "connections": allowed(who, "connections")}}


def remarks(app, d):
    """What people have written about it, the newest first."""
    return app.look.db.all("SELECT id, time, who, text FROM remark WHERE device = ? AND born = ? ORDER BY time DESC, id DESC", d["id"], d["created"]) if app.look.usable() else []


def remark(app, who, key, body, now):
    only(body, "text")
    text, db = words(body, "text", 2000, "the note"), app.look.db
    d = app.monitor.store.one("SELECT created FROM device WHERE id = ? AND state = 'known'", key)
    if not d or not text:
        raise UserError("write something first" if d else "that device no longer exists")
    if db.one("SELECT count(*) AS n FROM remark WHERE device = ?", key)["n"] >= MOST_REMARKS:
        raise UserError("there are already %d notes about this device; delete some first" % MOST_REMARKS)
    db.write(("INSERT INTO remark (device, born, time, who, text) VALUES (?, ?, ?, ?, ?)", (key, d["created"], now, who["name"], safe_note(text))))


def unremark(app, who, key, number):
    db = app.look.db
    x = db.one("SELECT who FROM remark WHERE id = ? AND device = ?", number, key)
    if not x:
        raise UserError("that note no longer exists")
    if x["who"] != who["name"] and not allowed(who, "accounts"):
        raise UserError("only %s or an administrator can delete this note" % x["who"])
    db.write(("DELETE FROM remark WHERE id = ?", (number,)))


def forget(app, key):
    """The device was deleted: what was kept about it here goes as well."""
    if app.look.usable():
        app.look.db.write(("DELETE FROM remark WHERE device = ?", (key,)), ("DELETE FROM gauge WHERE device = ?", (key,)))


# --- how it did ------------------------------------------------------------------------------------------------------------------------------

def _line_to(r, key):
    """The port of a switch at which exactly this device is found, if a switch tells: (number of the port, its device, the name of the port)."""
    from . import topology
    me = "device:%d" % key
    for e in topology.cached(r.app, r.who, r.now)["edges"]:
        if me in (e["a"], e["b"]) and e["basis"] != "inferred" and len(e["nics"]) == 1:
            n = r.links.db.one("SELECT id, device, name FROM nic WHERE id = ?", e["nics"][0])
            if n and n["device"] != key:
                return n
    return None


def _traffic(r, key, period):
    """The traffic of a device: of its own uplinks, otherwise of the switch port that it is plugged in to."""
    ports = r.links.ports if r.links.used() else None
    if not ports or not ports.on:
        return None
    own = [x for x in r.links.db.all("SELECT * FROM nic WHERE device = ? ORDER BY ifindex", key) if unify.stored_json(x["state"]).get("uplink") or x["role"] == "uplink"] if key in ports.setups() else []
    if not own and key in ports.setups():
        busy = r.links.db.one("SELECT nic AS id FROM traffic_slot WHERE nic IN (SELECT id FROM nic WHERE device = ?) AND start > ? GROUP BY nic ORDER BY sum(input) + sum(output) DESC LIMIT 1", key, r.now - 86400)
        own = r.links.db.all("SELECT * FROM nic WHERE id = ?", busy["id"]) if busy else []
    away = None if own else _line_to(r, key)
    out = []
    for n in own[:3] or ([away] if away else []):
        h = portpages.history(ports, n["device"], n["id"], period, r.now)
        points = [p for p in h["points"] if p["input"] is not None or p["output"] is not None]
        # What the port of the switch receives is what the device sends.
        a, b = ("output", "input") if away else ("input", "output")
        if points:
            where = "Counted at port %s of %s." % (n["name"], r.device_names().get(n["device"], "a switch")) if away else "Counted at the device itself."
            out.append({"key": "traffic", "title": "Network traffic" if away else "Network traffic, port %s" % n["name"],
                        "data": {"shape": "lines", "unit": "bit/s", "label": "Traffic", "series": [{"name": "Received", "points": [[p["t"], p[a]] for p in h["points"]]}, {"name": "Sent", "points": [[p["t"], p[b]] for p in h["points"]]}], "start": h["start"], "end": h["end"], "gap": h["gap"], "limit": None, "note": where,
                                 "link": "#/devices/%d/ports?port=%d" % (n["device"], n["id"])}})
    return out


def performance(app, who, key, period, now):
    """Graphs and figures: [{"key", "title", "data"}]; data as the widgets have it. What is not measured is named with the way to get it."""
    r = Round(app, who, now)
    d = devices.load(app.monitor, key, r.s, now)
    if period not in PERIODS:
        raise UserError("unknown period")
    v, charts, missing = r.view(period), [], []
    t = next((t for t in v["targets"] if t["key"] == "device:%d" % key), None)
    if t:
        charts += [{"key": "latency", "title": "Response time", "data": latency(r, {"device": key, "range": period}, {})}, {"key": "loss", "title": "Packet loss", "data": loss(r, {"device": key, "range": period}, {})}]
    else:
        missing.append({"what": "Availability, response time and packet loss", "why": "The monitoring is turned off, or the device has no address." if d["important"] else "Only devices that are marked as important are tested all the time.", "link": None if d["important"] else "change"})
    traffic = _traffic(r, key, period)
    charts += traffic or []
    if not traffic:
        missing.append({"what": "Network traffic", "why": "It is counted by devices that NetMedic reads with SNMP: this one, or the switch that it is plugged in to.", "link": "snmp"})
    agent = r.links.db.one("SELECT state, worked FROM agent WHERE device = ? AND born = ?", key, d["created"]) if r.links.used() and r.links.ports and r.links.ports.on else None
    health = unify.stored_json(agent["state"]).get("health", []) if agent else []
    have, length, db = gauges(health), PERIODS[period][1], app.look.db
    for part, (label, unit) in GAUGES.items():
        rows = db.all("SELECT start, total / n AS mean, top FROM gauge WHERE device = ? AND part = ? AND born = ? AND start >= ? ORDER BY start", key, part, d["created"], int(now - length - HALF)) if part in have or period != "1h" else []
        if part in have or rows:
            points = [[x["start"] + HALF / 2 if x["start"] + HALF < now else min(now, x["start"] + HALF / 2), round(x["mean"], 1)] for x in rows]
            charts.append({"key": part, "title": label, "now": have.get(part), "unit": unit, "data": {"shape": "lines", "unit": unit, "label": label, "series": [{"name": label, "points": points}], "start": now - length, "end": now, "gap": 2.5 * HALF, "limit": None, "note": "One value for every half hour, kept for 31 days."} if len(points) > 1 else
                           off("The graph begins with the second reading that is half an hour later.")})
    if not have:
        missing.append({"what": "Processor, memory, temperature and power", "why": "The device does not report them." if health or agent and agent["worked"] else "They are read with SNMP, which is not set up for this device.", "link": None if agent else "snmp"})
    figures = [{"label": "Available", "value": t["uptime"], "unit": "%", "status": t["status"]}, {"label": "Outages", "value": t["outages"], "unit": ""}, {"label": "Response time, on average", "value": t["ms"], "unit": "ms"}, {"label": "Packet loss", "value": t["loss"], "unit": "%"}] if t else []
    parts = [{"group": x["group"], "name": x["name"], "value": x["value"], "unit": x["unit"], "status": x["status"], "text": x["text"]} for x in health if x["group"] in ("power", "fan", "battery")]
    return {"now": now, "period": period, "periods": [[k, p[0]] for k, p in PERIODS.items()], "figures": [f for f in figures if f["value"] is not None], "line": t, "span": v["period"], "charts": charts, "power": parts, "missing": missing}


# --- what happened to it ------------------------------------------------------------------------------------------------------------------

def _aimed(app, r, d):
    """The tests of this device that this person may see."""
    from .about import aims
    names = {x.lower() for x in (d["address"], unify.plain_ip(d["address"]), unify.plain_ip(d["ip"])) if x}
    if not names:
        return
    for j in sorted(list(app.jobs.values()), key=lambda j: -j.started):
        if (j.owner == r.who["name"] or r.may("all runs")) and names & aims(j.record()):
            x = j.summary()
            yield {"time": j.started, "kind": "test", "title": x["title"], "text": " ".join(str(t) for t in (x["headline"] or x["verdict"] or x["status_text"], "Started by %s." % x["owner"]) if t), "status": x["status"], "link": "#/job/%s" % x["id"]}


def history(app, who, key, now, kind="", page=0):
    """Everything about the device in one list, the newest first. Each source is asked for at most as many as are needed."""
    r = Round(app, who, now)
    d, store, most = devices.load(app.monitor, key, r.s, now), app.monitor.store, (page + 1) * PAGE + 1
    if kind and kind not in KINDS:
        raise UserError("unknown kind")
    want, rows, born = (lambda k: not kind or kind == k), [], d["created"]
    if want("incident"):
        rows += [{"time": c["start"], "kind": "incident", "title": plain("down", c["part"], c["name"])[0], "text": "During planned maintenance" if c["planned"] else "", "end": c["end"], "open": c["end"] is None, "status": "maintenance" if c["planned"] else "problem" if c["end"] is None else "healthy", "link": "#/incidents/%d" % c["id"]}
                 for c in store.all("SELECT * FROM cases WHERE site = 0 AND root = ? AND start >= ? ORDER BY start DESC LIMIT ?", "device:%d" % key, born, most)]
    if want("note"):
        rows += [{"time": x["time"], "kind": "note", "title": "Note by %s" % x["who"], "text": x["text"], "status": "", "link": "#/devices/%d/notes" % key} for x in remarks(app, d)[:most]]
    if want("work"):
        rows += [{"time": x["time"], "kind": "work", "title": "Maintenance by %s" % x["author"], "text": x["text"], "status": "", "link": "#/devices/%d/maintenance" % key} for x in d["log"][:most]]
    if want("inventory"):
        rows.append({"time": born, "kind": "inventory", "title": "Added to the list of devices", "text": {"manual": "By hand.", "csv": "From a CSV file.", "found": "Found by a scan."}.get(d["source"], "From %s." % inventory.SOURCES.get(d["source"], d["source"])), "status": "", "link": None})
    if want("test"):
        for x in _aimed(app, r, d):
            rows.append(x)
            if sum(y["kind"] == "test" for y in rows) >= most:
                break
    if r.links.used() and r.technical:
        db = r.links.db
        if want("port"):
            rows += [{"time": x["time"], "kind": "port", "title": x["text"], "text": "", "status": "attention" if x["kind"] == "down" else "", "link": "#/devices/%d/ports%s" % (key, "?port=%d" % x["nic"] if x["nic"] else "")} for x in db.all("SELECT * FROM nic_event WHERE device = ? AND time >= ? ORDER BY time DESC LIMIT ?", key, born, most)]
        if want("trap"):
            rows += [{"time": x["last"], "kind": "trap", "title": x["title"], "text": "%d times" % x["count"] if x["count"] > 1 else "", "status": x["severity"], "link": "#/traps?id=%d" % x["id"]} for x in db.all("SELECT * FROM trap WHERE device = ? AND last >= ? ORDER BY last DESC LIMIT ?", key, born, most)]
        host = unify.linked(r.links, "zabbix")[1].get(key) if r.service("zabbix") else None
        if want("zabbix") and host:
            rows += [{"time": x["start"], "kind": "zabbix", "title": x["name"], "text": "", "end": x["end"], "open": x["end"] is None, "status": "problem" if x["end"] is None else "healthy", "link": "#/zabbix/%s" % x["event"]} for x in db.all("SELECT * FROM problem WHERE host = ? ORDER BY start DESC LIMIT ?", host, most)]
        if want("meraki"):
            rows += [{"time": f["begun"], "kind": "meraki", "title": f["title"], "text": f["text"], "end": f["ended"], "open": f["ended"] is None, "status": ("attention" if f["severity"] == "information" else f["severity"]) if f["ended"] is None else "healthy", "link": f["link"]} for f in merakifind.about(r.links, key, open_only=False)]
        if want("ticket") and r.service("desk"):
            rows += [{"time": x["created"], "kind": "ticket", "title": x["subject"], "text": "Ticket %s" % x["number"] if x["number"] else "", "status": "healthy" if x["closed"] else "", "link": "#/tickets/%d" % x["id"]} for x in db.all("SELECT t.* FROM ticket t JOIN ticket_about a ON a.ticket = t.id WHERE a.kind = 'device' AND a.ref = ? AND t.state != 'dropped' ORDER BY t.id DESC LIMIT ?", str(key), most)]
        if want("inventory"):
            rows += [{"time": x["time"], "kind": "inventory", "title": "%s changed" % inventory.LABEL.get(x["field"], x["field"]) if x["field"] not in inventory.PRIVATE or r.people else "Personal information changed",
                      "text": "From \"%s\" to \"%s\", by %s." % (x["before"], x["after"], x["who"]) if x["field"] not in inventory.PRIVATE or r.people else "", "status": "", "link": None} for x in db.all("SELECT * FROM enrich WHERE device = ? AND born = ? ORDER BY time DESC LIMIT ?", key, born, most)]
    rows.sort(key=lambda x: -x["time"])
    return {"now": now, "kinds": [[k, t] for k, t in KINDS.items()], "kind": kind, "page": page, "rows": rows[page * PAGE:(page + 1) * PAGE], "more": len(rows) > (page + 1) * PAGE}
