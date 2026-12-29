"""The reports about outages, about what was changed in the network, and about how reliable the whole is from month to month."""
import datetime
from collections import Counter

from . import incidents, localtime, reports, trail
from .localtime import lasting
from .outagebook import middle
from .outages import RANK, SEVERITIES, titles
from .reporting import Span, date_text, kind
from .reportnet import coverage, numbers, nothing, times
from .settings import CHANGES
from .summaries import percent
from .uptime import join, length

MONTHS = ("last-month", "month", "last-week", "week", "30d", "90d", "custom")
split = lambda text: [x for x in (text or "").split("|") if x]          # noqa: E731
or_dash = lambda v: lasting(v) if v is not None else "-"          # noqa: E731


def extra(p, cases):
    """{number of an incident: what the analysis stored about it}."""
    out, ids = {}, [c["id"] for c in cases]
    for i in range(0, len(ids), 500):
        for o in p.store.all("SELECT cid, suspect, root_name, root_kind, confirmed, confidence, severity, assignee, detected, total, flaps, places, departments FROM outage WHERE cid IN (%s)" % ",".join(map(str, ids[i:i + 500]))):
            out[o["cid"]] = o
    return out


def called(p, c, known):
    """An outage in a few words. A confirmed cause gives it its name, as on its page."""
    o = known.get(c["id"])
    return "%s%s" % (p.where(c) + ": " if p.where(c) and c["part"] != "site" else "", titles(c, o)[0]) if o and o["confirmed"] and not c["site"] else p.named(c)


def seconds_of(p, cases):
    return length(join([(max(c["start"], p.span.start), min(c["end"] or p.span.until, p.span.until)) for c in cases]))


def by_place(p, cases, known, key):
    """[(name, incidents, seconds in which something there was affected)], the longest first."""
    groups = {}
    for c in cases:
        names = split((known.get(c["id"]) or {}).get(key))
        if key == "places" and c["site"] and p.r.names.get(c["site"]):
            names = [p.r.names[c["site"]]]
        for n in names:
            groups.setdefault(n, []).append(c)
    return sorted(((n, len(g), seconds_of(p, g)) for n, g in groups.items()), key=lambda x: (-x[2], x[0].lower()))


def causes(p, cases, known):
    """[(name, kind, incidents, seconds)]: what was behind the incidents. Only a confirmed cause is blamed; otherwise it is what failed first."""
    groups, names = {}, {}
    for c in cases:
        o = known.get(c["id"]) or {}
        sure = o.get("confirmed") and o.get("suspect") and not c["site"]
        key = (c["site"], o["suspect"] if sure else c["root"])
        names[key] = (o["root_name"] if sure else c["name"]) + (" (%s)" % p.r.names[c["site"]] if c["site"] and p.r.names.get(c["site"]) else "")
        groups.setdefault(key, []).append(c)
    return sorted(((names[k], k, len(g), seconds_of(p, g)) for k, g in groups.items()), key=lambda x: (-x[2], -x[3], x[0].lower()))


def before(p):
    """The same length of time directly before this one."""
    return middle(p.store, p.r.names, p.span.start - (p.span.until - p.span.start), p.span.start)


def table_places(p, cases, known):
    for key, title, head in (("places", "Downtime by location", "Location"), ("departments", "Downtime by department", "Department")):
        rows = by_place(p, cases, known, key)
        p.table(title, [head, "Outages", "Something was down for"], [[n, k, lasting(t)] for n, k, t in rows], note="An outage counts for every %s in which something was affected, so the times must not be added up." % head.lower() if len(rows) > 1 else None)
    return by_place(p, cases, known, "places")


@kind("outages", "Outage report", "How often something failed, how fast it was noticed, acknowledged and solved, and what is unreliable.", "attention", asks=("period", "site"), periods=MONTHS, need="incidents")
def outages(p):
    site = p.options["site"]
    cases = p.cases(site)
    known = extra(p, cases)
    if site is not None:
        p.mark = str(site)
        p.fact("Location", p.r.names[site] or "This location")
    begun = [c for c in cases if c["start"] >= p.span.start]
    now = middle(p.store, p.r.names, p.span.start, p.span.until, "" if site is None else " AND c.site = ?", *([] if site is None else [site]))
    old = before(p) if site is None else None
    if not cases:
        p.headline = "There was no outage."
    else:
        p.headline = "%s." % times(len(cases), "outage")
        p.say("Something was down for %s in total." % lasting(seconds_of(p, cases)), "On average, an outage was noticed after %s." % lasting(now["detect"]) if now["detect"] is not None else "", "It took %s until everything worked again." % lasting(now["recover"]) if now["recover"] is not None else "")
    p.figures(("Outages", str(len(begun)), "%d in the time before" % old["n"] if old else None), ("Until noticed", or_dash(now["detect"]), "on average, from the first failed test"), ("Until acknowledged", or_dash(now["react"]), "on average, of those that were"), ("Until it worked again", or_dash(now["recover"]), "on average, of those that are over"))
    p.chart("Outages that began", p.per_day(cases))
    count = Counter((known.get(c["id"]) or {}).get("severity") for c in cases)
    if any(count[s] for s, _ in SEVERITIES):
        p.chart("How bad they were", {"shape": "bars", "unit": "", "rows": [{"name": t, "value": count[s], "text": ""} for s, t in SEVERITIES]})
    who = causes(p, cases, known)
    p.chart("What failed most often", {"shape": "bars", "unit": "", "rows": [{"name": n, "value": k, "text": lasting(t)} for n, _, k, t in who[:12]]})
    again = [x for x in who if x[2] >= 3]
    for n, _, k, t in again[:5]:
        p.finding("attention", "%s failed %d times in this period, together for %s." % (n, k, lasting(t)), "Look for a lasting cause at %s: the power, the cable, the software." % n)
    late = [c for c in cases if not c["acked"] and (known.get(c["id"]) or {}).get("severity") in ("critical", "high") and (c["end"] or p.now) - c["start"] > 1800]
    if late:
        p.finding("attention", "%s of high or critical weight %s never acknowledged." % (times(len(late), "outage"), "was" if len(late) == 1 else "were"), "Decide who reacts, and turn on the escalation in the settings.")
    unsure = sum(1 for o in known.values() if o["suspect"] and not o["confirmed"])
    if unsure:
        p.cover("The cause of %s is only suspected, not confirmed. For these, the part that failed first is counted, not the suspected cause." % times(unsure, "outage"))
    for c in [c for c in cases if c["end"] is None][:6]:
        p.finding("problem", "%s. It still goes on, since %s." % (called(p, c, known), reports.when(c["start"])), p.advice(dict(c, part="device", name=known[c["id"]]["root_name"]) if called(p, c, known) != p.named(c) and str(known[c["id"]]["suspect"]).startswith("device:") else c))
    p.table("The least reliable parts", ["Part", "Outages", "Down for", "Between two failures"], [[n, k, lasting(t), lasting((p.span.seconds - t) / k) if k > 1 else "-"] for n, _, k, t in who[:25]], note="Between two failures: how long it worked on average, if it failed more than once.")
    table_places(p, cases, known)
    rows = []
    for c in sorted(cases, key=lambda c: (RANK.get((known.get(c["id"]) or {}).get("severity"), 9), -c["start"])):
        o = known.get(c["id"]) or {}
        rows.append(["#%d" % c["id"], called(p, c, known), dict(SEVERITIES).get(o.get("severity"), "-"), reports.when(c["start"]), lasting((c["end"] or p.now) - c["start"]) + ("" if c["end"] else " so far"), o.get("total") or "-", "-" if p.hide else o.get("assignee") or "-"])
    p.table("The outages, the worst first", ["No.", "What", "How bad", "Began", "Lasted", "Affected", "Technician"], rows[:60], note="The first 60 of %d. The table for spreadsheets has all of them." % len(rows) if len(rows) > 60 else None)
    iso = lambda t: localtime.parts(t).strftime("%Y-%m-%d %H:%M:%S") if t else None          # noqa: E731
    values = []
    for c in cases:
        o = known.get(c["id"]) or {}
        since = lambda t: round(t - c["start"]) if t and t >= c["start"] else None          # noqa: E731,B023
        values.append([c["id"], p.r.names.get(c["site"], ""), called(p, c, known), o.get("root_name") or c["name"], "yes" if o.get("confirmed") else "no", o.get("severity"), iso(c["start"]), iso(c["end"]), round((c["end"] or p.now) - c["start"]), since(o.get("detected")), since(c["acked"]), o.get("total"), ", ".join(split(o.get("places"))), ", ".join(split(o.get("departments"))), None if p.hide else o.get("assignee"), incidents.state(c)])
    p.table_of_values(["Incident", "Location", "What", "Cause", "Confirmed", "Severity", "Began", "Ended", "Seconds", "Seconds until noticed", "Seconds until acknowledged", "Parts affected", "Locations", "Departments", "Technician", "State"], values)
    p.cover("Outages during planned maintenance are left out.", "An outage is noticed after several failed tests in a row, as set under Monitoring. How long it had really gone on before the first failed test is not known.")


@kind("changes", "Network changes", "What was changed in a period: seen by NetMedic, or done here by somebody.", "compare", periods=("last-week", "week", "7d", "last-month", "month", "30d", "90d", "yesterday", "custom"), need="devices", here=True)
def network_changes(p):
    where, span = "time >= ? AND time < ?", (p.span.start, p.span.until)
    total = p.store.one("SELECT count(*) AS n FROM trail WHERE " + where, *span)["n"]
    rows = p.store.all("SELECT * FROM trail WHERE %s ORDER BY time DESC, id DESC LIMIT 5000" % where, *span)
    first = p.store.one("SELECT min(time) AS t FROM trail")["t"]
    if first is None or first > p.span.until:
        nothing(p, "No change was recorded in this period.")
        return p.cover("The history of changes begins with version 1.11.0.")
    done = p.store.one("SELECT count(*) AS n FROM trail WHERE %s AND basis = 'administrative'" % where, *span)["n"]
    p.headline = "%s." % times(total, "change") if total else "Nothing was changed."
    p.say("%d of them were made in NetMedic, the others were observed." % done if total else "")
    p.figures(("Changes", str(total)), ("Observed", str(total - done), "by whom is not known"), ("Done in NetMedic", str(done)), ("Devices", str(p.store.one("SELECT count(DISTINCT device) AS n FROM trail WHERE " + where, *span)["n"])))
    days = p.span.days()
    count = Counter(date_text(r["time"]) for r in rows)
    if len(days) > 1 and total <= len(rows):
        p.chart("Changes on each day", {"shape": "columns", "unit": "", "rows": [{"date": d, "value": count[date_text(a + 1)], "week": False} for d, a, _ in days[-92:]], "note": None})
    kinds = p.store.all("SELECT kind, count(*) AS n FROM trail WHERE %s GROUP BY kind ORDER BY n DESC" % where, *span)
    p.chart("What was changed", {"shape": "bars", "unit": "", "rows": [{"name": dict(CHANGES).get(k["kind"], k["kind"]), "value": k["n"], "text": ""} for k in kinds]})
    for r in [r for r in rows if r["severity"] == "problem"][:6]:
        p.finding("problem", "%s, %s" % (trail.sentence(r), reports.when(r["time"])))
    most = p.store.all("SELECT name, count(*) AS n FROM trail WHERE %s AND name NOT IN ('', 'Settings') GROUP BY name HAVING n >= 5 ORDER BY n DESC LIMIT 3" % where, *span)
    for m in most:
        p.finding("attention", "%s was changed %d times." % (m["name"], m["n"]))
    text = lambda r: [reports.when(r["time"]), r["name"] or "NetMedic", r["part"], r["before"] or "-", r["after"] or "-", trail.SOURCES.get(r["source"], r["source"]), "-" if p.hide or not r["who"] else r["who"]]          # noqa: E731
    p.table("The changes", ["When", "What", "Part", "Before", "After", "Known from", "Who"], [text(r) for r in rows[:100]], note="The latest 100 of %d. The table for spreadsheets has %s." % (total, "all of them" if total <= len(rows) else "the latest %d" % len(rows)) if total > 100 else None)
    p.table_of_values(["Time", "Device", "Part", "Before", "After", "Kind", "Known from", "Basis", "Who", "Location", "Department"], [[localtime.parts(r["time"]).strftime("%Y-%m-%d %H:%M:%S"), r["name"], r["part"], r["before"], r["after"], r["kind"], trail.SOURCES.get(r["source"], r["source"]), r["basis"], None if p.hide else r["who"] or None, r["location"], r["department"]] for r in rows])
    p.cover("The time of an observed change is that of the reading that showed it. It may have happened earlier, since the reading before.", "Who has made an observed change is not known, and NetMedic does not guess.",
            "The recording began on %s." % reports.when(first) if first > p.span.start else "")


def months(p, n=6):
    """The last months up to the end of the period: [Span], the oldest first."""
    d, out = localtime.parts(p.span.until - 1).date().replace(day=1), []
    for _ in range(n):
        after = (d + datetime.timedelta(days=32)).replace(day=1)
        out.append(Span("month", localtime.moment(d.year, d.month, 1), localtime.moment(after.year, after.month, 1), p.now, "month", d.strftime("%Y-%m")))
        d = (d - datetime.timedelta(days=1)).replace(day=1)
    return out[::-1]


@kind("infrastructure", "Infrastructure health summary", "Once a month: how reliable everything was, whether it gets better or worse, and what was changed.", "heart", periods=("last-month", "month", "30d", "90d", "custom"), need="incidents", here=True)
def infrastructure(p):
    d, cases = numbers(p), p.cases(0)
    if not d:
        nothing(p)
        return coverage(p, None)
    known, now, old = extra(p, cases), middle(p.store, p.r.names, p.span.start, p.span.until), before(p)
    parts = [t for t in d["targets"] if t["uptime"] is not None]
    mean = sum(t["uptime"] for t in parts) / len(parts) if parts else None
    p.headline = "On average, each part was available %s of the time." % percent(mean) if mean is not None else "Nothing was measured."
    p.say("%s, compared with %d in the time before." % (times(now["n"], "outage"), old["n"]) if old["n"] or now["n"] else "There was no outage.")
    changed = p.store.one("SELECT count(*) AS n FROM trail WHERE time >= ? AND time < ?", p.span.start, p.span.until)["n"]
    p.figures(("Available", percent(mean) if mean is not None else None, "average of %s" % times(len(parts), "part")), ("Outages", str(now["n"]), "%d in the time before" % old["n"]), ("Until it worked again", or_dash(now["recover"]), "%s in the time before" % or_dash(old["recover"])), ("Changes", str(changed)))
    rows, oldest = [], p.store.oldest()
    for s in months(p):
        m = middle(p.store, p.r.names, s.start, s.until)
        if oldest is not None and s.until > oldest:
            rows.append((s.words, m))
    p.chart("Outages in each month", {"shape": "bars", "unit": "", "rows": [{"name": w, "value": m["n"], "text": "%s in total" % lasting(m["seconds"]) if m["seconds"] else ""} for w, m in rows]})
    p.table("From month to month", ["Month", "Outages", "Until noticed", "Until acknowledged", "Until it worked again"], [[w, m["n"], or_dash(m["detect"]), or_dash(m["react"]), or_dash(m["recover"])] for w, m in rows], note="A month in which the recording began, or that is not over, is shorter than the others.")
    if len(rows) >= 3 and rows[-1][1]["n"] > rows[-2][1]["n"] > rows[-3][1]["n"]:
        p.finding("attention", "The number of outages has risen for two months in a row.", "Look at the least reliable parts below, and replace or repair what fails again and again.")
    for t in sorted(parts, key=lambda t: t["uptime"])[:5]:
        if t["uptime"] < 99:
            p.finding("problem" if t["uptime"] < 95 else "attention", "%s was available only %s of the time." % (t["name"], percent(t["uptime"])))
    p.judge(cases, 3)
    who = causes(p, cases, known)
    p.table("The least reliable parts", ["Part", "Outages", "Down for"], [[n, k, lasting(t)] for n, _, k, t in who[:10]])
    table_places(p, cases, known)
    p.table_of_values(["Month", "Outages", "Seconds down", "Seconds until noticed", "Seconds until acknowledged", "Seconds until it worked again"], [[w, m["n"], round(m["seconds"] or 0)] + [None if m[k] is None else round(m[k]) for k in ("detect", "react", "recover")] for w, m in rows])
    coverage(p, d)
