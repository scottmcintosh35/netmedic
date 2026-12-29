"""Widgets about the network: its state, incidents, warnings, performance, locations and history."""
import datetime

from . import daybook, early, localtime, outagebook, trail
from .core import UserError
from .localtime import lasting
from .monitoring import PERIODS
from .parts import plain
from .permissions import Names
from .widgets import RANK, off, widget, worst

CRITICAL = ("gateway", "internet", "dns", "site", "port", "vcluster", "vnode", "vceph", "vstore", "vbackup", "mwan", "mvpn")
WHERE = ("site",)
OVER_TIME = ("service", "device", "range")
NO_WATCH = "Nothing is watched yet. Turn on monitoring to see this."
MINUTE_TEXT = {"1h": "the last hour", "24h": "the last 24 hours", "7d": "the last 7 days", "30d": "the last 30 days", "90d": "the last 90 days"}


def unwatched(r):
    return off(NO_WATCH, "#/settings/monitoring" if r.may("settings") else None, "Turn on monitoring")


def rows_of(cases, r, over=False):
    """Incidents as rows of a list."""
    return [{"status": "healthy" if over else "attention" if c["acked"] else "problem", "title": plain("down", c["part"], c["name"])[0], "text": r.names.get(c["site"], "") if len(r.names) > 1 else "", "note": "Acknowledged" if c["acked"] and not over else "",
             "start": c["start"], "end": c["end"], "link": "#/incidents/%d" % c["id"]} for c in cases]


def pick_cases(r, f, cases, critical=False):
    """Incidents that fit the filters of a widget."""
    ids, places, out = r.chosen(f), r.departments(), []
    kinds = {d["id"]: d["category"] for d in r.devices()} if critical else {}
    for c in cases:
        head, _, rest = c["root"].partition(":")
        device = int(rest.split(":")[0]) if head in ("device", "port") and rest.split(":")[0].isdigit() else None
        if f.get("site") is not None and c["site"] != f["site"] and not (c["part"] == "site" and c["root"] == "site:%d" % f["site"]):
            continue
        if f.get("service") and c["root"] != "service:" + f["service"]:
            continue
        if ids is not None and (device is None or device not in ids or c["site"]) and not (f.get("department") and not (f.get("device") or f.get("group") or f.get("place")) and (places.get(c["site"]) or "").lower() == f["department"].lower()):
            continue
        if critical and c["part"] not in CRITICAL and not (c["part"] == "device" and kinds.get(device) in ("server", "switch", "router", "ups", "storage", "access_point")):
            continue
        out.append(c)
    return out


# --- overview ----------------------------------------------------------------------------------------------------

@widget("health", "Overall network health", "Overview", "One sentence about the whole network, or about one location.", here=False, size=(6, 3), filters=WHERE, icon="heart")
def health(r, f, o):
    site = f.get("site", 0 if 0 in r.names else None)
    if site:
        x = r.place(site)
        words = {"online": "healthy", "degraded": "problem", "delayed": "attention", "offline": "problem", "maintenance": "maintenance"}
        return {"shape": "status", "status": words.get(x["status"], "untested"), "title": x["name"], "text": x["words"], "facts": [["State", x["status_text"]], ["Open incidents", len(x["open"])]], "asof": x["seen"], "link": "#/sites"}
    if site is None:
        rows = r.places()["sites"]
        bad = [x for x in rows if x["status"] not in ("online", "maintenance")]
        return {"shape": "status", "status": "problem" if any(x["status"] in ("degraded", "offline") for x in bad) else "attention" if bad else "healthy" if rows else "untested", "title": "%d of %d locations work" % (len(rows) - len(bad), len(rows)),
                "text": ", ".join("%s: %s" % (x["name"], x["status_text"].lower()) for x in bad[:4]), "facts": [], "link": "#/sites"}
    d = r.app.watching(r.technical)
    if not d["on"]:
        return unwatched(r) if not d.get("problem") else {"shape": "status", "status": "problem", "title": "Monitoring does not work", "text": d["problem"], "facts": []}
    return {"shape": "status", "status": d["status"], "title": d["headline"], "text": d["text"], "facts": [["Open incidents", len(r.cases())], ["Early warnings", d["warnings"]]], "link": "#/monitor", "asof": r.monitor.tested}


@widget("score", "Network health score", "Overview", "A number from 0 to 100, and what it loses points for.", here=False, size=(3, 4), filters=WHERE, icon="gauge")
def score(r, f, o):
    x = r.place(f.get("site", 0 if 0 in r.names else next(iter(r.names), 0)))
    if not x:
        return off("There is no location to look at.")
    s = x["score"]
    if s.get("score") is None:
        return off("There is no score. %s." % (s.get("why") or "Nothing was measured yet").rstrip("."), "#/settings/monitoring" if r.may("settings") else None, "Monitoring")
    return {"shape": "score", "value": s["score"], "status": {"good": "healthy", "fair": "attention", "poor": "problem"}[s["grade"]], "words": {"good": "Good", "fair": "Fair", "poor": "Poor"}[s["grade"]], "why": [d["why"] for d in s["deductions"]][:4],
            "text": x["name"] if len(r.names) > 1 else "", "missing": s.get("untested") or [], "link": "#/sites" if len(r.names) > 1 else "#/monitor", "asof": x["seen"]}


@widget("internet", "Internet connectivity", "Overview", "Whether the internet can be reached, and how well.", here=False, size=(4, 3), filters=WHERE, icon="globe")
def internet(r, f, o):
    x = r.place(f.get("site", 0 if 0 in r.names else next(iter(r.names), 0)))
    p = x and next((p for p in x["parts"] if p["part"] == "internet"), None)
    if r.s["offline"] and x and x["own"]:
        return off("This network has no internet, as set in the settings.")
    if not p:
        return unwatched(r) if x and x["own"] else off("%s does not report on its internet connection." % (x["name"] if x else "This location"))
    good = {"healthy": "The internet can be reached", "attention": "The internet connection is poor", "problem": "The internet cannot be reached"}.get(p["status"], "Not tested")
    facts = [["Available, 24 hours", {"v": p["day"], "unit": "%"}]] + ([["Response time", {"v": p["ms"], "unit": "ms"}]] if p["ms"] is not None else []) + ([["Data lost", {"v": p["loss"], "unit": "%"}]] if p["loss"] is not None else [])
    return {"shape": "status", "status": p["status"] if x["current"] else "untested", "title": good if x["current"] else "Not known now", "text": x["name"] if len(r.names) > 1 else "", "since": p["since"], "facts": facts, "asof": x["seen"], "link": "#/monitor?target=internet" if x["own"] else "#/sites"}


@widget("availability", "Network availability", "Overview", "The share of the time in which each part answered.", size=(6, 4), filters=("site", "service", "device", "group", "place", "department", "range"), icon="chart")
def availability(r, f, o):
    period = f.get("range", "24h")
    if f.get("site"):
        x, key = r.place(f["site"]), "day" if period in ("1h", "24h") else "week"
        rows = [{"name": p["name"], "value": p[key], "status": p["status"]} for p in x["parts"] if p[key] is not None]
        return {"shape": "bars", "unit": "%", "max": 100, "rows": rows[:30], "note": "%s, %s, as the location reports it." % (x["name"], "the last 24 hours" if key == "day" else "the last 7 days"), "asof": x["seen"], "empty": "This location has not reported any values.", "link": "#/sites"}
    d, ids = r.view(period), r.chosen(f)
    if not d["targets"]:
        return unwatched(r)
    rows = [t for t in d["targets"] if t["watched_now"] or t["uptime"] is not None]
    if f.get("service"):
        rows = [t for t in rows if t["key"] == "service:" + f["service"]]
    if ids is not None:
        rows = [t for t in rows if t["kind"] == "device" and int(t["key"].split(":")[1]) in ids]
    return {"shape": "bars", "unit": "%", "max": 100, "rows": [{"name": t["name"], "value": t["uptime"], "status": t["status"], "text": "%d outage%s" % (t["outages"], "" if t["outages"] == 1 else "s") if t["outages"] else "", "share": t["share"], "link": "#/monitor?period=%s&target=%s" % (period, t["key"])} for t in rows][:60],
            "note": "In %s." % MINUTE_TEXT[period], "empty": "Nothing that fits is watched. Mark a device as important, or save a service.", "link": "#/monitor?period=" + period}


# --- incidents and warnings ------------------------------------------------------------------------------------------------

@widget("incidents", "Active incidents", "Incidents and warnings", "What does not work right now, and for how long.", here=False, size=(6, 4), filters=("site", "department", "device", "group", "service"), icon="warning",
        options=[{"key": "what", "label": "Show", "kind": "choice", "choices": [["all", "All incidents"], ["critical", "Only critical infrastructure"]], "default": "all"}])
def active(r, f, o):
    rows = pick_cases(r, f, r.cases(), o["what"] == "critical")
    old = [x["name"] for x in r.places()["sites"] if x["stale"]] if len(r.names) > 1 else []
    return {"shape": "list", "count": len(rows), "count_text": "open", "status": "problem" if any(not c["acked"] for c in rows) else "attention" if rows else "healthy", "rows": rows_of(rows[:20], r), "total": len(rows), "good": True, "empty": "No open incident.",
            "note": "Not up to date: %s." % ", ".join(old[:5]) if old else "", "link": "#/incidents?state=open"}


@widget("outages", "Recent outages", "Incidents and warnings", "What failed lately, with the time that it took.", here=False, size=(6, 4), filters=("site", "department", "device", "group", "service", "range"), icon="history")
def outages(r, f, o):
    period = f.get("range", "7d")
    rows = pick_cases(r, f, r.cases(r.now - PERIODS[period][1]))
    return {"shape": "list", "rows": rows_of(rows[:20], r), "total": len(rows), "good": True, "empty": "Nothing failed in %s." % MINUTE_TEXT[period], "note": "In %s." % MINUTE_TEXT[period], "link": "#/incidents"}


@widget("causes", "Outages and their causes", "Incidents and warnings", "What is behind the failures of now, whether that is confirmed, and how much hangs on it.", need="incidents", here=False, size=(6, 4), filters=("site",), icon="attention")
def causes(r, f, o):
    names = r.names if f.get("site") is None else Names.of(r.names, {"sites": [f["site"]]})
    total, found = outagebook.rows(r.app, names, {"view": "active", "sort": "severity"}, r.now, 0, 20)
    rows = [{"status": "problem" if x["severity"] in ("critical", "high") else "attention", "title": x["title"], "text": ", ".join(y for y in (r.names.get(x["site"], "") if len(r.names) > 1 else "", "%d affected" % x["total"] if x["total"] else "", "%s: %s" % ("Cause" if x["confirmed"] else "Suspected cause", x["cause"]) if x["cause"] else "") if y),
             "note": x["assignee"] or "", "start": x["start"], "end": x["end"], "link": "#/incidents/%d" % x["id"]} for x in found]
    return {"shape": "list", "count": total, "count_text": "going on", "status": worst([x["status"] for x in rows]) if rows else "healthy", "rows": rows, "total": total, "good": True, "empty": "Nothing is down.", "link": "#/outages"}


@widget("reaction", "How fast outages are solved", "Incidents and warnings", "The average time until an outage is noticed, acknowledged and over.", need="incidents", here=False, size=(4, 3), filters=("site", "range"), icon="clock")
def reaction(r, f, o):
    period = f.get("range", "30d")
    m = outagebook.middle(r.store, r.names, r.now - PERIODS[period][1], r.now, "" if f.get("site") is None else " AND c.site = ?", *([] if f.get("site") is None else [f["site"]]))
    if not m["n"]:
        return off("There was no outage in %s." % MINUTE_TEXT[period])
    say = lambda v: lasting(v) if v is not None else "-"          # noqa: E731
    return {"shape": "status", "status": "info", "title": "%s until it works again" % lasting(m["recover"]) if m["recover"] is not None else "Nothing is over yet", "text": "Average of %d outage%s in %s." % (m["n"], "" if m["n"] == 1 else "s", MINUTE_TEXT[period]),
            "facts": [["Until noticed", say(m["detect"])], ["Until acknowledged", say(m["react"])]], "link": "#/outages"}


@widget("trail", "Latest network changes", "History", "What was changed in the network and in NetMedic, the newest first.", need="devices", size=(6, 4), filters=("range",), icon="compare")
def latest(r, f, o):
    period = f.get("range", "7d")
    rows = r.store.all("SELECT * FROM trail WHERE time >= ? ORDER BY time DESC, id DESC LIMIT 20", r.now - PERIODS[period][1])
    total = r.store.one("SELECT count(*) AS n FROM trail WHERE time >= ?", r.now - PERIODS[period][1])["n"]
    return {"shape": "list", "rows": [{"status": {"problem": "problem", "attention": "attention"}.get(x["severity"], "info"), "title": trail.sentence(x), "text": x["location"], "note": x["who"] if r.people else "", "time": x["time"], "link": "#/changes/history" + ("?device=%d" % x["device"] if x["device"] else "")} for x in rows],
            "total": total, "empty": "Nothing was changed in %s." % MINUTE_TEXT[period], "note": "In %s." % MINUTE_TEXT[period], "link": "#/changes/history"}


@widget("recoveries", "Recent recoveries", "Incidents and warnings", "What works again, the newest first.", here=False, size=(4, 4), filters=("site", "department", "device", "group", "service", "range"), icon="check")
def recoveries(r, f, o):
    period = f.get("range", "24h")
    since = r.now - PERIODS[period][1]
    rows = sorted((c for c in pick_cases(r, f, r.cases(since)) if c["end"]), key=lambda c: -c["end"])
    return {"shape": "list", "rows": [dict(x, time=x["end"]) for x in rows_of(rows[:20], r, True)], "total": len(rows), "empty": "Nothing recovered in %s." % MINUTE_TEXT[period], "note": "In %s." % MINUTE_TEXT[period], "link": "#/incidents?state=recovered"}


@widget("warnings", "Current warnings", "Incidents and warnings", "Early signs of trouble: slow growth, certificates, ports with errors.", size=(6, 4), filters=("severity",), icon="attention")
def warnings(r, f, o):
    if not r.s["early"]:
        return off("Early warnings are turned off.", "#/settings/monitoring" if r.may("settings") else None, "Settings")
    d = r.once("warnings", lambda: early.view(r.monitor, r.technical, r.now))
    rows = [w for w in d["warnings"] if not w["ended"] and not w["dismissed"] and (f.get("severity") != "problem" or w["severity"] == "problem")]
    return {"shape": "list", "count": len(rows), "count_text": "open", "status": worst([w["severity"] for w in rows], "healthy"), "rows": [{"status": w["severity"], "title": w["title"], "text": w["text"], "start": w["first"], "link": w["link"] or "#/warnings"} for w in rows[:20]], "total": len(rows),
            "good": True, "empty": "There is no early warning.", "link": "#/warnings"}


@widget("maintenance", "Scheduled maintenance", "Incidents and warnings", "Maintenance that is going on, and what comes next.", size=(4, 3), icon="maintenance")
def maintenance(r, f, o):
    rows = []
    with r.monitor.alerts.lock:
        windows = list(r.monitor.alerts.windows)
    from .alerts import occurrences
    for w in windows:
        t = occurrences(w, r.now)
        if t:
            rows.append({"status": "maintenance", "title": w["name"], "text": "Everything" if not w["targets"] else "%d part%s" % (len(w["targets"]), "" if len(w["targets"]) == 1 else "s"), "note": "Now" if t[0] <= r.now else "", "from": t[0], "to": t[1], "link": "#/settings/alerts" if r.may("alerts") else None})
    rows.sort(key=lambda x: x["from"])
    return {"shape": "list", "rows": rows[:20], "total": len(rows), "empty": "No maintenance is planned.", "link": "#/settings/alerts" if r.may("alerts") else None}


@widget("certificates", "Certificate expiration", "Incidents and warnings", "Until when the certificates of the saved services are valid.", size=(4, 4), filters=("severity",), icon="lock")
def certificates(r, f, o):
    d, rows = r.once("warnings", lambda: early.view(r.monitor, r.technical, r.now)), []
    limits = sorted(d["cert_days"]) or [7, 30]
    for c in d["certificates"]:
        days = None if c["expires"] is None else int((c["expires"] - r.now) // 86400)
        st = "untested" if days is None else "problem" if days < limits[0] else "attention" if days < limits[-1] else "healthy"
        if f.get("severity") and RANK[st] > RANK[f["severity"]]:
            continue
        rows.append({"status": st, "title": c["name"], "text": c.get("error") or ("It could not be read" if days is None else ""), "until": c["expires"], "days": days, "link": "#/warnings"})
    return {"shape": "list", "rows": rows[:30], "total": len(rows), "empty": "No certificate is known. Save a website as a service, with its https address." if not d["certificates"] else "No certificate expires soon.", "link": "#/warnings"}


@widget("known", "Known interruptions", "For everybody", "What IT knows about already, in plain words.", here=False, size=(6, 3), icon="information")
def known(r, f, o):
    from . import known as matters                         # it needs the status page, and that needs these widgets' neighbors
    rows = []
    for x in matters.matters(r.app, r.who, r.names, r.now):
        texts = [x["place"], x["text"] if x["from"] != "monitoring" else ""]
        rows.append(dict({"status": {"maintenance": "maintenance", "information": "untested"}.get(x["kind"], "problem"), "title": x["title"], "text": " · ".join(t for t in texts if t)[:200], "link": x["link"]},
                         **({"from": x["since"], "to": x["until"]} if x["kind"] == "maintenance" else {"start": x["since"], "end": None})))
    return {"shape": "list", "rows": rows, "total": len(rows), "good": True, "empty": "No interruption is known at the moment.", "link": "#/known"}


# --- performance -------------------------------------------------------------------------------------------------------

def over_time(r, f, field, unit, label):
    """The graph of one value: of a service or a device, otherwise of the router and the internet."""
    period = f.get("range", "24h")
    if not r.monitor.on and not r.store.one("SELECT 1 AS x FROM slot LIMIT 1"):
        return unwatched(r)
    keys = ["service:" + f["service"]] if f.get("service") else ["device:%d" % f["device"]] if f.get("device") else ["internet", "gateway"]
    series, limit, step = [], None, 0
    for key in keys:
        try:
            d = r.shared(("series", key, period), 20, lambda: r.monitor.series(key, period))
        except UserError:
            continue
        points = [[p["t"], p[field]] for p in d["points"]]
        if any(v is not None for _, v in points):
            series.append({"name": d["name"], "key": key, "points": points, "link": "#/monitor?period=%s&target=%s" % (period, key)})
            limit, step = d["limits"].get(field) if len(keys) == 1 or key == "internet" else limit, max(step, d["gap"])
    if not series:
        return off("Nothing was measured in %s." % MINUTE_TEXT[period] if keys == ["internet", "gateway"] else "This is not being watched, or it has no values in %s." % MINUTE_TEXT[period])
    return {"shape": "lines", "unit": unit, "label": label, "series": series, "start": r.now - PERIODS[period][1], "end": r.now, "gap": step, "limit": limit, "note": "In %s." % MINUTE_TEXT[period], "link": series[0]["link"]}


@widget("latency", "Latency", "Performance", "How long an answer takes.", size=(6, 4), filters=OVER_TIME, icon="gauge")
def latency(r, f, o):
    return over_time(r, f, "ms", "ms", "Response time")


@widget("loss", "Packet loss", "Performance", "How much of the data got lost on the way.", size=(6, 4), filters=OVER_TIME, icon="chart")
def loss(r, f, o):
    return over_time(r, f, "loss", "%", "Data lost")


@widget("jitter", "Jitter", "Performance", "How much the response time varies. It matters for calls.", size=(6, 4), filters=OVER_TIME, icon="pulse")
def jitter(r, f, o):
    return over_time(r, f, "jitter", "ms", "Variation")


@widget("dns", "DNS performance", "Performance", "How fast names are looked up, and whether that failed.", size=(6, 4), filters=("range",), icon="search")
def dns(r, f, o):
    period = f.get("range", "24h")
    t = next((t for t in r.view(period)["targets"] if t["kind"] == "dns"), None)
    if not t:
        return off("The name lookup is not watched.", "#/settings/monitoring" if r.may("settings") else None, "Settings")
    d = r.shared(("series", t["key"], period), 20, lambda: r.monitor.series(t["key"], period))
    out = {"shape": "lines", "unit": "ms", "label": "Time of a lookup", "series": [{"name": t["name"], "key": t["key"], "points": [[p["t"], p["ms"]] for p in d["points"]]}], "start": d["start"], "end": d["end"], "gap": d["gap"], "limit": d["limits"].get("ms"), "link": "#/monitor?period=%s&target=%s" % (period, t["key"])}
    out["figures"] = [{"label": "Available", "value": t["uptime"], "unit": "%", "status": t["status"]}, {"label": "On average", "value": t["ms"], "unit": "ms"}, {"label": "Outages", "value": t["outages"], "unit": ""}]
    return dict(out, note="In %s." % MINUTE_TEXT[period])


@widget("apps", "Application health", "Performance", "The saved services: whether they answer, and how fast.", size=(6, 4), filters=("service", "range"), icon="app")
def apps(r, f, o):
    period = f.get("range", "24h")
    found = [t for t in r.view(period)["targets"] if t["kind"] == "service" and t["watched_now"] and (not f.get("service") or t["key"] == "service:" + f["service"])]
    if not found:
        return off("No service is watched yet. Save the programs and websites that matter.", "#/settings/services" if r.may("services") else None, "Saved services")
    words = {"healthy": "Answers", "attention": "Slow", "problem": "Does not answer"}
    return {"shape": "tiles", "tiles": [{"title": t["name"], "icon": t["icon"], "status": t["status"], "words": words.get(t["status"], "Not tested yet"), "facts": [["Available", {"v": t["uptime"], "unit": "%"}]] + ([["Response time", {"v": t["ms"], "unit": "ms"}]] if t["ms"] is not None else []), "link": "#/monitor?period=%s&target=%s" % (period, t["key"])} for t in found[:40]],
            "note": "In %s." % MINUTE_TEXT[period], "link": "#/monitor"}


# --- locations ----------------------------------------------------------------------------------------------------------

STATE = {"online": "healthy", "degraded": "problem", "delayed": "attention", "offline": "problem", "maintenance": "maintenance"}


def one_place(r):
    return off("There is only this location. Others can send their reports here.", "#/sites" if r.may("sites") else None, "Locations") if len(r.names) < 2 else None


@widget("sites", "Location status", "Locations", "One card for each location.", here=False, size=(12, 4), filters=("site", "department"), icon="destination",
        options=[{"key": "by", "label": "Group", "kind": "choice", "choices": [["", "Do not group"], ["department", "By department"]], "default": ""}])
def places(r, f, o):
    rows = [x for x in r.places()["sites"] if (f.get("site") is None or x["id"] == f["site"]) and (not f.get("department") or x["department"].lower() == f["department"].lower())]
    out = [{"title": x["name"], "icon": "destination", "status": STATE.get(x["status"], "untested"), "words": x["status_text"], "text": x["words"], "group": (x["department"] or "Without a department") if o["by"] else "", "asof": x["seen"], "old": x["stale"],
            "facts": [["Open incidents", len(x["open"])]] + ([["Devices online", "%d of %d" % (x["devices"]["online"], x["devices"]["online"] + x["devices"]["offline"])]] if x["devices"] and r.technical and x["devices"]["online"] + x["devices"]["offline"] else []), "link": "#/sites"} for x in rows]
    return {"shape": "tiles", "tiles": sorted(out, key=lambda t: (t["group"], RANK[t["status"]], t["title"].lower()))[:100], "empty": "No location fits.", "link": "#/sites"}


@widget("compare", "Multi-site comparison", "Locations", "The locations side by side: availability, incidents, response time.", here=False, size=(12, 4), icon="sites")
def compare(r, f, o):
    if one_place(r):
        return one_place(r)
    net = lambda x, key: next((p[key] for p in x["parts"] if p["part"] == "internet" and p[key] is not None), None)
    return {"shape": "table", "head": ["Location", "State", "Available, 30 days", "Incidents, 30 days", "Internet", "Data lost", "Score", "Last report"], "link": "#/sites",
            "rows": [[{"text": x["name"], "link": "#/sites"}, {"text": x["status_text"], "status": STATE.get(x["status"], "untested")}, {"v": x["month"], "unit": "%"}, {"v": x["incidents"]}, {"v": net(x, "ms"), "unit": "ms"}, {"v": net(x, "loss"), "unit": "%"}, {"v": x["score"].get("score")}, {"t": x["seen"], "old": x["stale"]}] for x in r.places()["sites"]]}


@widget("siteuptime", "Site availability", "Locations", "The availability of each location over 30 days.", here=False, size=(6, 4), filters=("department",), icon="chart")
def siteuptime(r, f, o):
    rows = [x for x in r.places()["sites"] if not f.get("department") or x["department"].lower() == f["department"].lower()]
    return {"shape": "bars", "unit": "%", "max": 100, "rows": [{"name": x["name"], "value": x["month"], "state": STATE.get(x["status"], "untested"), "share": x["month_share"], "text": "%d incident%s" % (x["incidents"], "" if x["incidents"] == 1 else "s"), "link": "#/sites"} for x in rows], "note": "In the last 30 days, of the time that was watched.", "empty": "No location fits.", "link": "#/sites"}


@widget("affected", "Affected locations", "Locations", "Where something does not work now, and whether that has one cause.", here=False, size=(6, 4), icon="destination")
def affected(r, f, o):
    d = r.places()
    rows = [{"status": "problem", "title": x["title"], "text": x["text"], "note": ", ".join(x["sites"][:4]) + (" and %d more" % (len(x["sites"]) - 4) if len(x["sites"]) > 4 else "") if len(r.names) > 1 else "", "link": "#/sites"} for x in d["spread"]]
    names = {n for x in d["spread"] for n in x["sites"]}
    rows += [{"status": STATE.get(x["status"], "untested"), "title": x["name"], "text": x["words"], "note": x["status_text"], "link": "#/sites"} for x in d["sites"] if x["status"] in ("degraded", "offline", "delayed") and x["name"] not in names]
    return {"shape": "list", "rows": rows[:20], "total": len(rows), "good": True, "empty": "No location is affected by anything.", "link": "#/sites"}


@widget("lastseen", "Last reports", "Locations", "When each location was heard from last.", here=False, size=(4, 4), icon="clock")
def lastseen(r, f, o):
    if one_place(r):
        return one_place(r)
    rows = [x for x in r.places()["sites"] if not x["own"]]
    return {"shape": "list", "rows": [{"status": "healthy" if x["current"] else "attention" if x["seen"] and x["status"] == "delayed" else "problem" if x["seen"] else "untested", "title": x["name"], "text": ("It reports" if x["current"] else "Its reports are late" if x["status"] == "delayed" else "It does not report any more") if x["seen"] else "It has never reported", "time": x["seen"], "link": "#/sites"} for x in rows], "total": len(rows), "empty": "No other location reports here.", "link": "#/sites"}


# --- history --------------------------------------------------------------------------------------------------------------

def own_or(r, f):
    return f.get("site", 0 if 0 in r.names else next(iter(r.names), 0))


@widget("calendar", "Network health calendar", "History", "The days of this month, each with its state.", here=False, size=(4, 5), filters=WHERE, icon="calendar")
def calendar(r, f, o):
    site = own_or(r, f)
    d = daybook.month(r.store, r.names, site, "", r.now)
    return {"shape": "days", "month": d["month"], "weekday": d["weekday"], "days": [{k: x[k] for k in ("date", "status", "today", "future", "outages")} for x in d["days"]], "labels": d["labels"], "text": r.names.get(site, "") if len(r.names) > 1 else "", "uptime": d["uptime"], "link": "#/calendar?site=%d" % site}


@widget("uptime", "Monthly uptime", "History", "The availability of a location, month by month.", here=False, size=(6, 4), filters=WHERE, icon="chart")
def uptime(r, f, o):
    site, today, rows = own_or(r, f), localtime.parts(r.now).date(), []
    first = today.replace(day=1)
    for _ in range(5):
        first = (first - datetime.timedelta(days=1)).replace(day=1)
    known, months = daybook.days(r.store, site, first.isoformat(), today.isoformat(), r.now), {}
    for date, x in known.items():
        months.setdefault(date[:7], {})[date] = x
    for month in sorted(months):
        start = datetime.date(int(month[:4]), int(month[5:]), 1)
        end = (start + datetime.timedelta(days=32)).replace(day=1)
        total = daybook.add_up(months[month], min(r.now, daybook.bounds(end.isoformat())[0]) - daybook.bounds(start.isoformat())[0])
        if total["uptime"] is not None:
            rows.append({"month": month, "value": total["uptime"], "share": total["share"], "incidents": total["incidents"]})
    return {"shape": "columns", "unit": "%", "rows": rows, "low": True, "text": r.names.get(site, "") if len(r.names) > 1 else "", "note": "Of the time that was watched.", "empty": "No month has been watched yet.", "link": "#/calendar?site=%d" % site}


@widget("totals", "Incident totals", "History", "How many incidents there were, day by day or week by week.", here=False, size=(6, 4), filters=("site", "department", "device", "group", "service", "range"), icon="chart")
def totals(r, f, o):
    period = f.get("range", "30d")
    period = period if period in ("7d", "30d", "90d") else "7d"
    days, today = {"7d": 7, "30d": 30, "90d": 90}[period], localtime.parts(r.now).date()
    step = 7 if days == 90 else 1
    starts = [today - datetime.timedelta(days=n) for n in range(days - 1, -1, -step)]
    marks = [daybook.bounds(d.isoformat())[0] for d in starts]
    counts = [0] * len(starts)
    cases = [c for c in pick_cases(r, f, r.cases(marks[0])) if c["start"] >= marks[0]]
    for c in cases:
        counts[max(i for i, m in enumerate(marks) if m <= c["start"])] += 1
    return {"shape": "columns", "unit": "", "rows": [{"date": d.isoformat(), "value": n, "week": step == 7} for d, n in zip(starts, counts)], "figures": [{"label": "Together", "value": len(cases), "unit": ""}], "note": "In %s%s." % (MINUTE_TEXT[period], ", week by week" if step == 7 else ""), "empty": "", "link": "#/incidents"}


@widget("recovery", "Average recovery time", "History", "How long it took until something worked again.", here=False, size=(4, 3), filters=("site", "department", "device", "group", "service", "range"), icon="clock")
def recovery(r, f, o):
    period = f.get("range", "30d")
    length = PERIODS[period][1]
    ended = [c for c in pick_cases(r, f, r.cases(r.now - 2 * length)) if c["end"] and not c["cut"]]
    now, before = [[c["end"] - c["start"] for c in ended if a <= c["end"] < b] for a, b in ((r.now - length, r.now + 1), (r.now - 2 * length, r.now - length))]
    if not now:
        return {"shape": "figures", "figures": [{"label": "Incidents that ended", "value": 0, "unit": ""}], "note": "In %s." % MINUTE_TEXT[period], "text": "Nothing had to recover."}
    mean = lambda v: sum(v) / len(v)
    out = [{"label": "On average", "seconds": round(mean(now))}, {"label": "Longest", "seconds": round(max(now))}, {"label": "Incidents that ended", "value": len(now), "unit": ""}]
    oldest = r.store.oldest()
    if before and oldest and oldest <= r.now - 2 * length:
        out.insert(1, {"label": "The time before", "seconds": round(mean(before))})
    return {"shape": "figures", "figures": out, "note": "In %s." % MINUTE_TEXT[period], "link": "#/incidents"}


@widget("reliability", "Service reliability", "History", "Availability, outages, and the time between two of them.", size=(6, 4), filters=("range", "service"), icon="app")
def reliability(r, f, o):
    period = f.get("range", "30d")
    rows = [t for t in r.view(period)["targets"] if t["kind"] != "device" and t["uptime"] is not None and (not f.get("service") or t["key"] == "service:" + f["service"])]
    if not rows:
        return unwatched(r) if not r.monitor.on else off("Nothing was measured in %s." % MINUTE_TEXT[period])
    between = lambda t: {"seconds": round((t["watched_seconds"] - t["down_seconds"]) / t["outages"])} if t["outages"] else {"text": "No outage"}
    return {"shape": "table", "head": ["Part", "Available", "Outages", "Longest outage", "Average time between outages"], "note": "In %s." % MINUTE_TEXT[period], "link": "#/monitor?period=" + period,
            "rows": [[{"text": t["name"], "status": t["status"], "link": "#/monitor?period=%s&target=%s" % (period, t["key"])}, {"v": t["uptime"], "unit": "%"}, {"v": t["outages"]}, {"seconds": t["longest"]} if t["outages"] else {"text": ""}, between(t)] for t in sorted(rows, key=lambda t: t["uptime"])[:40]]}
