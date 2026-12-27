"""The reports about the network and its locations: executive summary, day, week, month, incidents, and one location."""
from . import daybook, early, incidents, localtime, reports, settings, summaries
from .core import UserError
from .localtime import lasting
from .parts import ORDER, plain
from .reportdraw import amount
from .reporting import BROAD, date_text, kind
from .uptime import share as part_of

DAYS = ("yesterday", "today", "day")
WEEKS = ("last-week", "week", "7d", "custom")
MONTHS = ("last-month", "month", "30d", "90d", "custom")
WHO = {"gateway": "The router", "internet": "The internet connection", "dns": "Name lookup"}
NAMES = {"gateway": "the router", "internet": "the internet connection", "dns": "name lookup"}
ms = lambda v: "-" if v is None else "%.0f ms" % v if v >= 10 else "%.1f ms" % v          # noqa: E731
every = lambda seconds: "minute" if seconds == 60 else lasting(seconds)          # noqa: E731
def bar(x):
    """What stands next to the bar of a location. A high share means little when most of the time nobody watched."""
    text = times(x["cases"], "incident") if x["cases"] else "no incident"
    return text if x["share"] is None or x["share"] >= 0.9 else "%s, %s known" % (text, "less than 1%" if x["share"] < 0.01 else "%d%%" % int(x["share"] * 100))


times = lambda n, one, many=None: "1 " + one if n == 1 else "%d %s" % (n, many or one + "s")          # noqa: E731


# --- what is read for several of them ------------------------------------------------------------------------------------------

def numbers(p):
    """What the monitoring of this installation recorded, or None. A finished week or month is stored; its report never changes."""
    s = p.span
    if s.unit in ("week", "month") and not s.running:
        try:
            return summaries.load(p.store, summaries.name_of(s.unit, s.start), p.now)
        except UserError:
            pass
    return summaries.collect(p.store, s.unit if s.unit in ("week", "month") else "time", s.start, s.end, p.now)


def core(d):
    """The part that the report is about most: the internet connection, otherwise the first one."""
    return next((t for t in d["targets"] if t["kind"] == "internet"), d["targets"][0])


def step_of(seconds):
    return 900 if seconds <= 2 * 86400 else 3600 if seconds <= 8 * 86400 else 7200 if seconds <= 35 * 86400 else 21600


def over_time(p, field, unit, kinds, keys=(), limit=None):
    """The graph of one value of the router, the internet and so on."""
    step, series = step_of(p.span.seconds), []
    rows = [t for t in p.store.all("SELECT * FROM target WHERE kind != 'site'") if t["kind"] in kinds or t["key"] in keys]
    for t in sorted(rows, key=lambda t: (ORDER[t["kind"]], t["name"].lower()))[:4]:
        series.append({"name": t["name"], "points": [[x["t"], x[field]] for x in p.store.series(t["id"], p.span.start, p.span.until, step)]})
    return {"shape": "lines", "unit": unit, "series": series, "start": p.span.start, "end": p.span.until, "gap": 2.5 * step, "limit": limit}


def coverage(p, d):
    """How much of the time this installation watched, and what that means."""
    if not d:
        return p.share(0)
    s = settings.current()
    p.share(part_of(d["watched_seconds"], d["until"] - d["start"]))
    p.cover("Everything was tested from the NetMedic server. Computers in other places may be connected differently.",
            "NetMedic tests every %s. An interruption that begins and ends between two tests is not seen, and a very short one is not counted." % every(d["interval"]),
            "Planned maintenance is not counted: %s in this period." % lasting(max(t["planned_seconds"] for t in d["targets"])) if any(t["planned_seconds"] for t in d["targets"]) else "")
    if d["until"] < p.now - s["monitor_days"] * 86400 + 86400 and p.span.key == "custom":
        p.cover("The single values are kept for %d days. Older ones are only known as a verdict for each day." % s["monitor_days"])


def warnings(p, kinds=None, new=False, most=6):
    """Findings from the early warnings: those that stand, or those that came up in the period."""
    if not p.r.who.get("here", True):
        return []
    cond = "first >= %r AND first < %r" % (p.span.start, p.span.until) if new else "ended IS NULL AND dismissed IS NULL"
    rows = [w for w in p.store.all("SELECT * FROM warning WHERE %s ORDER BY severity = 'problem' DESC, first DESC" % cond) if (p.technical or w["kind"] not in early.TECHNICAL) and (not kinds or w["kind"] in kinds)]
    later = "Now, after this period: " if p.span.until < p.now - 86400 and not new else ""
    for w in rows[:most]:
        over = " It is over since %s." % reports.when(w["ended"]) if w["ended"] else ""
        text = w["text"] if len(w["text"]) < 260 else w["text"][:w["text"].rfind(" ", 0, 250)] + " …"
        p.finding("attention" if over or w["severity"] != "problem" else "problem", "%s%s. %s%s" % (later, w["title"].rstrip("."), text, over), None if over else
                  "Renew the certificate of %s before it expires." % (p.store.one("SELECT name FROM certificate WHERE key = ?", w["key"].partition(":")[2]) or {"name": "the service"})["name"] if w["kind"] == "certificates" else "Look into this early warning: %s." % w["title"].rstrip("."))
    return rows


def changes(p, d):
    """Sentences about what got better or worse compared with the time before."""
    before = "the %s before" % (d["kind"] if d["kind"] in ("week", "month") else "time")
    less, slower = [], []
    for t in d["targets"]:
        b, who = t["before"], NAMES.get(t["kind"], t["name"])
        if b and b["uptime"] is not None and t["uptime"] <= b["uptime"] - 0.05:
            less.append("%s (%s after %s)" % (who, summaries.percent(t["uptime"]), summaries.percent(b["uptime"])))
        if b and b["ms"] and t["ms"] and t["ms"] - b["ms"] >= max(10, b["ms"] * 0.3):
            slower.append("%s (%s after %s)" % (who, ms(t["ms"]), ms(b["ms"])))
    listed = lambda x: ", ".join(x[:8]) + (" and %d more" % (len(x) - 8) if len(x) > 8 else "")          # noqa: E731
    if less:
        p.finding("attention", "Available less than in %s: %s." % (before, listed(less)))
    if slower:
        p.finding("attention", "Slower than in %s: %s." % (before, listed(slower)), "Find out what has grown since then: the traffic, the load of the system, or the way to it.")


def day_grid(p, d, title="Day by day"):
    grade = lambda c: "untested" if c[0] is None else "healthy" if c[0] == 100 else "attention" if c[0] >= 99 else "problem"          # noqa: E731
    p.days(title, [date_text(a + 3600) for a in d["days"]], [{"name": t["name"], "cells": [{"status": grade(c), "text": summaries.percent(c[0])} for c in t["days"]]} for t in d["targets"][:30]])


def part_table(p, d, title="Availability of each part", deep=False):
    p.table(title, ["Part", "Available", "Interruptions", "Down for", "Longest", "Before"], [[t["name"], summaries.percent(t["uptime"]), t["outages"], lasting(t["down_seconds"]) if t["down_seconds"] else "-", lasting(t["longest"]) if t["longest"] else "-",
            summaries.percent(t["before"]["uptime"]) if t["before"] else "-"] for t in d["targets"]], deep=deep, note="Before: the same length of time directly before this period, if enough of it was watched." if any(t["before"] for t in d["targets"]) else None)


def speed_table(p, d, title="Speed, on average", deep=False):
    text = lambda v, form: form % v if v is not None else "-"          # noqa: E731
    p.table(title, ["Part", "Response time", "Before", "Data lost", "Jitter"], [[t["name"], ms(t["ms"]), ms(t["before"]["ms"]) if t["before"] else "-", text(t["loss"], "%.2f%%"), text(t["jitter"], "%.1f ms")] for t in d["targets"] if t["ms"] is not None], deep=deep)


def part_values(p, d):
    p.table_of_values(["Part", "Kind", "Available %", "Interruptions", "Down seconds", "Longest seconds", "Watched seconds", "Maintenance seconds", "Response time ms", "Data lost %", "Jitter ms", "Available before %", "Response time before ms"],
                      [[t["name"], t["kind"], t["uptime"], t["outages"], t["down_seconds"], t["longest"], t["watched_seconds"], t["planned_seconds"]] + [None if t[k] is None else round(t[k], 3) for k in ("ms", "loss", "jitter")] +
                       [(t["before"] or {}).get("uptime"), round(t["before"]["ms"], 3) if t["before"] and t["before"]["ms"] is not None else None] for t in d["targets"]])


def reasons(p, cases, most=40):
    """For the technical part: what each part of an incident said when it failed."""
    rows = []
    for c in cases[:most]:
        for x in incidents.parts_of(p.store, c):
            rows.append(["#%d" % c["id"], x["name"], reports.when(x["start"]), reports.when(x["end"]) if x.get("end") else "not yet", x.get("detail") or "-"])
    p.table("What the tests said", ["Incident", "Part", "Failed", "Worked again", "Technical reason"], rows[:200], deep=True)


def nothing(p, text="Nothing was recorded in this period."):
    p.status, p.headline, p.empty = "untested", text, True
    p.say("Either the monitoring was turned off, or the values were deleted because of their age.")


def recovery(p, cases):
    """The average time until something worked again, and how many ended."""
    ended = [c["end"] - c["start"] for c in cases if c["end"] and not c["cut"]]
    return (sum(ended) / len(ended) if ended else None), len(ended)


# --- the kinds ----------------------------------------------------------------------------------------------------------------------

@kind("executive", "Executive network summary", "For whoever decides: how well the network worked, what went wrong, and what to do about it.", "gauge", periods=("last-month", "last-week", "week", "month", "7d", "30d", "90d", "custom"))
def executive(p):
    here = p.r.who.get("here", True)
    d, cases, places = numbers(p) if here else None, p.cases(), p.places()
    known = [x for x in places if x["uptime"] is not None]
    if not known and not cases:
        nothing(p)
        return coverage(p, d)
    open_now, (mean, _) = [c for c in cases if c["end"] is None], recovery(p, cases)
    rows, devices = [], p.r.devices() if p.r.may("devices") else []
    if d:
        t = core(d)
        rows.append((("Internet connection" if t["kind"] == "internet" else t["name"]) + " available", summaries.percent(t["uptime"]), "after %s" % summaries.percent(t["before"]["uptime"]) if t["before"] else None))
    rows += [("Incidents", str(len(cases)), "%d still open" % len(open_now) if open_now else "none is open"), ("Something was down for", lasting(p.together(cases)) if cases else "0 min"), ("Until it worked again", lasting(mean) if mean is not None else None, "on average")]
    if devices:
        off = sum(x["status"] == "offline" for x in devices)
        rows.append(("Devices", str(len(devices)), "%d offline now" % off if off else "none is offline now"))
    p.figures(*rows)
    if not cases:
        p.headline = "The network worked without an interruption."
    else:
        p.headline = "%s." % (times(len(cases), "incident") + (" at %d of %d locations" % (len({p.where(c) for c in cases}), len(places)) if len(places) > 1 else ""))
        p.say("Something was down for %s%s." % (lasting(p.together(cases)), " in total" if len(cases) > 1 else ""), "%s still open." % ("1 incident is" if len(open_now) == 1 else "%d incidents are" % len(open_now)) if open_now else "It is over." if len(cases) == 1 else "All of them are over.")
    if d:
        t = core(d)
        p.say("%s was available %s of the time." % (WHO.get(t["kind"], t["name"]), summaries.percent(t["uptime"])))
        changes(p, d)
    bad = [x for x in known if x["uptime"] < 100]
    if len(known) > 1 and bad:
        x = min(bad, key=lambda x: x["uptime"])
        p.say("The location with the longest interruptions was %s." % x["name"])
    if len(known) > 1:
        p.chart("Time without any interruption, by location", {"shape": "bars", "unit": "%", "max": 100, "rows": [{"name": x["name"], "value": x["uptime"], "text": bar(x)} for x in sorted(known, key=lambda x: x["uptime"])]})
    elif d:
        p.chart("Availability of each part", {"shape": "bars", "unit": "%", "max": 100, "rows": [{"name": t["name"], "value": t["uptime"], "text": times(t["outages"], "interruption") if t["outages"] else ""} for t in d["targets"][:15]]})
    p.chart("Incidents that began", p.per_day(cases))
    p.judge(cases)
    for x in places:
        if x["status"] == "offline":
            p.finding("problem", "%s does not report at the moment. %s." % (x["name"], x["words"].rstrip(".")), "Check the network and the NetMedic at %s." % x["name"])
    warnings(p)
    if len(places) > 1:
        p.table("The locations", ["Location", "Without an interruption", "Incidents", "Something was down for", "Now"], [[x["name"], summaries.percent(x["uptime"]), x["cases"], lasting(x["down"]) if x["down"] else "-", x["status_text"]] for x in places])
    p.table("The longest incidents", ["What"] + (["Location"] if len(places) > 1 else []) + ["Began", "Lasted"], [[plain("down", c["part"], c["name"])[0]] + ([p.where(c)] if len(places) > 1 else []) + [reports.when(c["start"]), lasting((c["end"] or p.now) - c["start"]) + ("" if c["end"] else " so far")] for c in sorted(cases, key=lambda c: c["start"] - (c["end"] or p.now))[:5]])
    if here:
        coverage(p, d)
    for x in places:
        if x["id"] and (x["share"] or 0) < 0.9:
            p.cover("%s: %s of the time is known." % (x["name"], "nothing" if not x["share"] else "%d%%" % max(1, int(x["share"] * 100))))
    if d and p.deep:
        part_table(p, d, deep=True)
        speed_table(p, d, deep=True)
        reasons(p, cases)
    p.case_values(cases)


@kind("daily", "Daily health report", "One day: its verdict, what happened, and how fast the connections were.", "calendar", periods=DAYS, here=True)
def daily(p):
    date, start, end = p.span.days()[0]
    day = daybook.one_day(p.store, p.r.names, 0, date, p.technical, p.now)
    d, cases = numbers(p), p.cases(0)
    if not d and not cases and day["status"] == "untested":
        nothing(p, "Nothing was recorded on this day.")
        return coverage(p, None)
    t = core(d) if d else None
    p.status = day["status"]
    p.headline = {"healthy": "A day without an interruption.", "attention": "No interruption, but something was slow or an early warning came up.", "problem": "Something did not work on this day.", "untested": "Too little was watched for a verdict."}[day["status"]]
    p.say("There %s, together %s." % ("was 1 incident" if len(cases) == 1 else "were %d incidents" % len(cases), lasting(p.together(cases))) if cases else "", "%s was available %s of the time." % (WHO.get(t["kind"], t["name"]), summaries.percent(t["uptime"])) if t else "")
    rows = [("Verdict", day["label"])] + ([(WHO.get(t["kind"], t["name"])[:1].upper() + WHO.get(t["kind"], t["name"])[1:], summaries.percent(t["uptime"]), "available"), ("Response time", ms(t["ms"]), "on average") if t["ms"] is not None else None] if t else []) + [("Incidents", str(len(cases)))]
    p.figures(*rows)
    s = settings.current()
    p.chart("Response time", over_time(p, "ms", "ms", ("gateway", "internet", "dns"), limit=s["latency_warn_ms"]))
    p.chart("Data lost", over_time(p, "loss", "%", ("gateway", "internet"), limit=s["loss_bad_percent"]))
    p.judge(cases)
    new = warnings(p, new=True)
    if p.r.may("devices"):
        found = p.store.all("SELECT name, category, location FROM device WHERE created >= ? AND created < ? ORDER BY created", start, end)
        if found:
            p.finding("healthy", "%s on this day: %s." % ("1 device was new" if len(found) == 1 else "%d devices were new" % len(found), ", ".join(x["name"] for x in found[:8]) + (" and others" if len(found) > 8 else "")))
    p.case_table(cases, "What happened")
    if d:
        part_table(p, d)
        speed_table(p, d, deep=True)
        part_values(p, d)
    coverage(p, d)
    if p.deep:
        reasons(p, cases)
        p.table("Early warnings of this day", ["What", "First seen", "Detail"], [[w["title"], reports.when(w["first"]), w["detail"] or "-"] for w in new], deep=True)


def hours(p, t):
    """The average of each hour of the day: when is it slow?"""
    sums = {}
    for x in p.store.series(t["id"], p.span.start, p.span.until, 900):
        if x["ms"] is not None:
            h = localtime.parts(x["t"] + 450).hour
            a, n = sums.get(h, (0.0, 0))
            sums[h] = (a + x["ms"], n + 1)
    return {h: a / n for h, (a, n) in sums.items()}


@kind("weekly", "Weekly performance report", "How fast the router, the internet and the services answered, at which hours it was slow, and how that compares with the week before.", "pulse", periods=WEEKS, here=True)
def weekly(p):
    d = numbers(p)
    if not d:
        nothing(p)
        return coverage(p, None)
    s, t, timed = settings.current(), core(d), [x for x in d["targets"] if x["ms"] is not None]
    slow = [i for i in p.store.incidents(p.span.start, p.span.until) if i["kind"] == "slow" and not i["planned"] and i["part"] != "site"]
    cases = p.cases(0)
    p.headline = "%s answered in %s on average." % (WHO.get(t["kind"], t["name"]), ms(t["ms"])) if t["ms"] is not None else "No response time was measured."
    b = t["before"]
    if b and b["ms"] and t["ms"]:
        change = 100.0 * (t["ms"] - b["ms"]) / b["ms"]
        p.say("That is %s." % ("about as fast as in the time before" if abs(change) < 10 else "%d%% %s than in the time before" % (abs(change), "slower" if change > 0 else "faster")))
    p.say("It lost %s of the data." % amount(t["loss"], "%") if t["loss"] else "", "There %s in which something was slow." % ("was 1 period" if len(slow) == 1 else "were %d periods" % len(slow)) if slow else "Nothing was slow for longer.")
    p.figures(("Response time", ms(t["ms"]), "before: %s" % ms(b["ms"]) if b and b["ms"] else NAMES.get(t["kind"], t["name"])), ("Data lost", amount(t["loss"], "%") if t["loss"] is not None else None), ("Jitter", ms(t["jitter"]) if t["jitter"] is not None else None),
              ("Slow periods", str(len(slow))), ("Available", summaries.percent(t["uptime"])))
    p.chart("Response time", over_time(p, "ms", "ms", ("gateway", "internet", "dns"), limit=s["latency_warn_ms"]))
    p.chart("Data lost", over_time(p, "loss", "%", ("gateway", "internet"), limit=s["loss_bad_percent"]))
    p.chart("Jitter: how much the response time varies", over_time(p, "jitter", "ms", ("gateway", "internet"), limit=s["jitter_warn_ms"]))
    row = p.store.one("SELECT * FROM target WHERE kind = ? AND name = ?", t["kind"], t["name"])
    by = hours(p, row) if row else {}
    if len(by) >= 12:
        p.chart("Response time of %s by the hour of the day" % NAMES.get(t["kind"], t["name"]), {"shape": "columns", "unit": "ms", "rows": [{"label": "%02d:00" % h, "value": round(by[h], 1) if h in by else None} for h in range(24)], "note": "The average of each hour over all days of the period."})
        worst, usual = max(by, key=by.get), sorted(by.values())[len(by) // 2]
        if by[worst] >= max(usual * 1.5, usual + 10):
            p.finding("attention", "It is slowest around %02d:00: %s, while %s is usual." % (worst, ms(by[worst]), ms(usual)), "Find out what uses the connection around %02d:00, for example backups or updates, and move it to a quiet time." % worst)
    tests = p.store.all("SELECT time, mbit FROM speed WHERE time >= ? AND time < ? ORDER BY time", p.span.start, p.span.until)
    if len([x for x in tests if x["mbit"] is not None]) > 1:
        p.chart("Speed of the internet line", {"shape": "lines", "unit": "Mbit/s", "series": [{"name": "Download", "points": [[x["time"], x["mbit"]] for x in tests]}], "start": p.span.start, "end": p.span.until, "gap": 3 * 86400, "limit": None, "note": "Measured by the scheduled speed test."})
    changes(p, d)
    count = {}
    for i in slow:
        count[(i["part"], i["name"])] = count.get((i["part"], i["name"]), 0) + 1
    for (part, name), n in sorted(count.items(), key=lambda x: -x[1])[:4]:
        p.finding("attention", "%s (%s)." % (plain("slow", part, name)[0], "once" if n == 1 else "%d times" % n), "Watch %s at the hours when it is slow, and compare it with the traffic." % NAMES.get(part, name))
    warnings(p, ("trends", "speed", "recurring"))
    p.judge(cases, 3)
    speed_table(p, d)
    shown = sorted(timed, key=lambda x: -(x["ms"] or 0))[:12]
    p.chart("Response time of everything that is watched", {"shape": "bars", "unit": "ms", "rows": [{"name": x["name"], "value": round(x["ms"], 1)} for x in shown], "note": "The %d slowest." % len(shown) if len(timed) > len(shown) else None}, deep=True)
    part_table(p, d, deep=True)
    p.table("Slow periods", ["What", "Began", "Lasted", "Technical reason"], [[i["name"], reports.when(i["start"]), lasting((i["end"] or p.now) - i["start"]), i["detail"] or "-"] for i in slow[:60]], deep=True)
    part_values(p, d)
    coverage(p, d)


@kind("monthly", "Monthly availability report", "How much of the time everything worked, day by day, for each part and each location.", "chart", periods=MONTHS, here=True)
def monthly(p):
    d, places = numbers(p), p.places()
    if not d:
        nothing(p)
        return coverage(p, None)
    t, cases = core(d), p.cases(0)
    low, outages = min(d["targets"], key=lambda x: x["uptime"]), sum(x["outages"] for x in d["targets"])
    p.headline = "%s was available %s of the time." % (WHO.get(t["kind"], t["name"]), summaries.percent(t["uptime"]))
    p.say("That is an interruption of %s in total." % lasting(t["down_seconds"]) if t["down_seconds"] else "It had no interruption.", "%s was available the least: %s." % (WHO.get(low["kind"], low["name"]), summaries.percent(low["uptime"])) if low is not t and low["uptime"] < t["uptime"] else "")
    p.figures(("Available", summaries.percent(t["uptime"]), NAMES.get(t["kind"], t["name"])), ("The time before", summaries.percent(t["before"]["uptime"]) if t["before"] else None), ("Interruptions", str(outages), "in all parts together"), ("Longest", lasting(max(x["longest"] for x in d["targets"])) if outages else None), ("Incidents", str(len(cases))))
    p.chart("Availability of each part", {"shape": "bars", "unit": "%", "max": 100, "rows": [{"name": x["name"], "value": x["uptime"], "text": times(x["outages"], "interruption") + ", " + lasting(x["down_seconds"]) if x["down_seconds"] else ""} for x in d["targets"][:30]]})
    day_grid(p, d)
    known = [x for x in places if x["uptime"] is not None]
    if len(known) > 1:
        p.chart("Time without any interruption, by location", {"shape": "bars", "unit": "%", "max": 100, "rows": [{"name": x["name"], "value": x["uptime"], "text": bar(x)} for x in known], "note": "Here, every interruption of any part counts, as in the calendar."})
    for x in d["targets"]:
        if x["uptime"] < 99:
            p.finding("problem", "%s was available only %s of the time: it was down for %s." % (WHO.get(x["kind"], x["name"]), summaries.percent(x["uptime"]), lasting(x["down_seconds"])))
    p.judge(cases)
    changes(p, d)
    part_table(p, d)
    p.case_table(cases, "The interruptions")
    if p.deep:
        speed_table(p, d, deep=True)
        reasons(p, cases)
    part_values(p, d)
    coverage(p, d)


def one_case(p, cid):
    """Everything about one incident, for whoever wants to know what happened."""
    names = p.r.names
    d = incidents.load(p.store, cid, names, p.technical, p.now)
    c, place = p.store.one("SELECT * FROM cases WHERE id = ?", cid), d["site_name"] or "This installation"
    p.span, p.mark = None, str(cid)
    took = lasting((d["end"] or p.now) - d["start"])
    p.fact("Incident", "#%d" % cid)
    p.fact("Location", place if len(names) > 1 else None)
    p.fact("Began", reports.when(d["start"]))
    p.fact("Ended", reports.when(d["end"]) if d["end"] else "not yet")
    p.status = "problem" if d["state"] == "open" else "healthy" if d["state"] == "resolved" else "attention"
    p.headline = d["title"] + "."
    p.say(d["meaning"] if not d["end"] else "", "It lasted %s." % took if d["end"] else "It has lasted %s so far." % took, "%s affected." % (("1 part %s" if len(d["affected"]) == 1 else "%d parts %%s" % len(d["affected"])) % (("was" if d["end"] else "is") if len(d["affected"]) == 1 else "were" if d["end"] else "are")) if d["affected"] else "",
          "It happened during planned maintenance." if d["planned"] else "", {"open": "It is still going on.", "recovered": "It is over, but nobody has entered a solution.", "resolved": "It is resolved."}[d["state"]])
    p.figures(("Duration", took), ("Affected", times(len(d["affected"]), "part")), ("In 30 days", times(d["repeat"], "time"), "including this one"), ("Until somebody took care", lasting(d["acked"] - d["start"]) if d["acked"] and d["acked"] >= d["start"] else None))
    first = min(d["affected"], key=lambda x: x["start"]) if d["affected"] else None
    steps = [(d["start"], "It began" + (": %s failed first" % first["name"] if first and len(d["affected"]) > 1 else ""))] + [(x["start"], "%s failed" % x["name"]) for x in d["affected"] if x is not first] + [(x["end"], "%s works again" % x["name"]) for x in d["affected"] if x["end"] and len(d["affected"]) > 1]
    by = lambda who: " by %s" % who if who and p.technical and not p.hide else ""          # noqa: E731
    steps += [(d["acked"], "Somebody took care of it" + by(d.get("acked_by")))] * bool(d["acked"]) + [(d["end"], "Everything worked again" + (" (nobody watched when it ended)" if d["cut"] else ""))] * bool(d["end"]) + [(d["resolved"], "It was marked as resolved" + by(d.get("resolved_by")))] * bool(d["resolved"])
    p.table("What happened when", ["When", "What"], [[reports.when(t), text] for t, text in sorted(steps, key=lambda x: x[0])][:40], first=True)
    if d["state"] == "open":
        p.finding("problem", "%s. It still goes on." % d["title"], p.advice(c))
    if d["repeat"] >= 3:
        p.finding("attention", "The same part had %d incidents within 30 days. A lasting cause is likely." % d["repeat"], p.advice(c))
    if d["elsewhere"]:
        p.finding("attention", "The same failed at the same time at %s. The cause is probably something that they share, such as the provider." % ", ".join(sorted({x["site_name"] or "another location" for x in d["elsewhere"]})), "Ask the provider whether several locations were affected.")
    if d["state"] == "recovered":
        p.finding("attention", "The cause is not recorded.", "Enter what the cause was and what helped, so that the next time takes less long.")
    if p.technical and d.get("resolution"):
        p.finding("healthy", "Solution: %s" % d["resolution"])
    p.table("What was affected", ["Part", "Failed", "Worked again", "Down for"], [[x["name"], reports.when(x["start"]), reports.when(x["end"]) if x["end"] else "not yet", lasting((x["end"] or p.now) - x["start"])] for x in d["affected"]])
    p.table("What the location recorded itself", ["Part", "Failed", "Worked again"], [[x["name"], reports.when(x["start"]), reports.when(x["end"]) if x["end"] else "not yet"] for x in d["reported"]])
    p.table("Earlier incidents of the same part", ["Incident", "Began", "Lasted"] + (["Solution"] if p.technical else []), [["#%d" % x["id"], reports.when(x["start"]), lasting((x["end"] or p.now) - x["start"])] + ([x.get("resolution") or "-"] if p.technical else []) for x in d["earlier"]])
    if p.deep:
        reasons(p, [c])
        p.table("Notes", ["When", "Who", "Note"], [[reports.when(n["time"]), "-" if p.hide else n["author"], n["text"]] for n in d["note_list"]], deep=True)
    p.cover("The times are those of the tests. A part may have failed up to one test earlier: NetMedic tests every %s." % every(settings.current()["monitor_interval"]), "Nobody watched when it ended; the end is the time when it was seen to work again." if d["cut"] else "")
    p.case_values([c])


@kind("incident", "Incident report", "One incident from its beginning to its end, or all incidents of a period.", "attention", asks=("incident", "period", "site"), periods=("30d",) + tuple(x for x in BROAD if x != "30d"))
def incident(p):
    if p.options["incident"]:
        return one_case(p, p.options["incident"])
    site = p.options["site"]
    cases, (mean, ended) = p.cases(site), recovery(p, p.cases(site))
    if site is not None:
        p.fact("Location", p.r.names[site] or "This location")
        p.mark = str(site)
    if not cases:
        p.headline = "There was no incident."
    else:
        now = [c for c in cases if c["end"] is None]
        p.headline = "%s." % times(len(cases), "incident")
        p.say("Something was down for %s in total." % lasting(p.together(cases)), "On average, it took %s until it worked again." % lasting(mean) if mean is not None else "", "%d of them still go on." % len(now) if len(now) > 1 else "One of them still goes on." if now else "")
        p.figures(("Incidents", str(len(cases))), ("Still open", str(len(now))), ("Something was down for", lasting(p.together(cases))), ("Until it worked again", lasting(mean) if mean is not None else None, "on average of %d" % ended), ("Without a solution", str(sum(incidents.state(c) == "recovered" for c in cases)), "over, but nothing is entered"))
        p.chart("Incidents that began", p.per_day(cases))
        parts = {}
        for c in cases:
            parts.setdefault((c["site"], c["root"]), []).append(c)
        rows = sorted(parts.values(), key=lambda g: -len(g))[:12]
        p.chart("What failed most often", {"shape": "bars", "unit": "", "rows": [{"name": g[0]["name"] + (", " + p.where(g[0]) if p.where(g[0]) and g[0]["part"] != "site" else ""), "value": len(g), "text": lasting(sum(p.lasted(c) for c in g))} for g in rows]})
        p.judge(cases)
    p.case_table(cases, most=60)
    if p.deep:
        reasons(p, cases)
    p.case_values(cases)
    p.cover("Incidents during planned maintenance are left out.", "What other locations tell is as good as their last report.") if len(p.r.names) > 1 else p.cover("Incidents during planned maintenance are left out.")
    if p.r.who.get("here", True) and not site:
        total = daybook.add_up(daybook.days(p.store, 0, p.span.days()[0][0], p.span.days()[-1][0], p.now), p.span.seconds)
        p.share(total["share"])


@kind("location", "Location health report", "One location: its state, its calendar, its parts and its incidents.", "destination", asks=("site", "period"), periods=("30d", "last-month", "last-week", "week", "month", "7d", "90d", "custom"))
def location(p):
    site = p.options["site"] if p.options["site"] is not None else 0 if 0 in p.r.names else min(p.r.names)
    x, p.mark = p.r.place(site), str(site)
    if not x:
        raise UserError("that location does not exist")
    days = p.span.days()
    known = daybook.days(p.store, site, days[0][0], days[-1][0], p.now)
    total, cases = daybook.add_up(known, p.span.seconds), p.cases(site)
    p.title = "Location health report: %s" % (x["name"] or "This location")
    p.fact("Location", x["name"] or "This location")
    p.fact("Department", x["department"])
    p.fact("State now", "%s. %s" % (x["status_text"], x["words"]))
    clean = sum(v[0] == "healthy" for v in known.values())
    if total["uptime"] is None and not cases:
        nothing(p, "Nothing is known about this location in this period.")
    else:
        p.headline = "%s of the time was without any interruption." % summaries.percent(total["uptime"]) if total["uptime"] is not None else "Too little is known for a number."
        p.say("%s of %d had no interruption and no warning." % ("1 day" if clean == 1 else "%d days" % clean, len(days)), "There %s." % ("was 1 incident" if len(cases) == 1 else "were %d incidents" % len(cases)) if cases else "There was no incident.")
    mean, _ = recovery(p, cases)
    p.figures(("Without interruption", summaries.percent(total["uptime"]) if total["uptime"] is not None else None), ("Incidents", str(len(cases))), ("Something was down for", lasting(p.together(cases)) if cases else "0 min"), ("Until it worked again", lasting(mean) if mean is not None else None, "on average"),
              ("Health now", "%d of 100" % x["score"]["score"]) if x["score"].get("score") is not None else None)
    p.days("The days", [date_text(a) for _, a, _ in days], [{"name": x["name"] or "This location", "cells": [{"status": known.get(date, ("untested",))[0], "text": daybook.LABELS[known.get(date, ("untested",))[0]]} for date, _, _ in days]}])
    p.chart("Incidents that began", p.per_day(cases))
    if not site:
        s = settings.current()
        p.chart("Response time", over_time(p, "ms", "ms", ("gateway", "internet", "dns"), limit=s["latency_warn_ms"]))
        p.chart("Data lost", over_time(p, "loss", "%", ("gateway", "internet"), limit=s["loss_bad_percent"]))
        warnings(p)
    elif x["warnings"]:
        for w in x["warnings"][:6]:
            p.finding("attention", "%s." % w.rstrip("."), "Look into this early warning at %s: %s." % (x["name"], w.rstrip(".")))
    if x["status"] == "offline":
        p.finding("problem", "It does not report at the moment. %s." % x["words"].rstrip("."), "Check the network and the NetMedic at %s." % x["name"])
    p.judge(cases)
    if x["parts"]:
        p.table("Its parts now", ["Part", "State", "Available, 24 hours", "Available, 7 days", "Response time"], [[q["name"], {"healthy": "Works", "attention": "Attention", "problem": "Does not work"}.get(q["status"], "Not known"), summaries.percent(q["day"]), summaries.percent(q["week"]), ms(q["ms"])] for q in x["parts"]],
                note="As reported %s." % reports.when(x["seen"]) if site and x["seen"] else None)
    v = x["devices"] or {}
    if sum(v.values()):
        p.table("Its devices now", ["Known", "Online", "Offline", "Off as expected", "Not known"], [[sum(v.values())] + [v.get(k, 0) for k in ("online", "offline", "resting", "unknown")]])
    p.case_table(cases)
    if p.deep:
        reasons(p, cases)
        why = x["score"].get("deductions") or []
        p.table("What takes points from the health now", ["Part", "Points", "Why"], [[q["part"], "-%g" % q["points"], q.get("why") or "-"] for q in why], deep=True)
        p.fact("Version of NetMedic there", x.get("version"))
    p.case_values(cases)
    p.share(total["share"], "NetMedic" if not site else "The NetMedic there")
    p.cover("Every day is judged as a whole: an interruption of any part counts." if days else "", "A location sends its values by itself. What happened while it was silent arrives when it reports again." if site else "Everything was tested from the NetMedic server. Computers in other places may be connected differently.")

