"""The health calendar: one verdict for each day, today included. The page Locations adds up the same days.

Red: something that is watched had a confirmed outage outside maintenance. Yellow: something was slow, or a new early
warning appeared. Green: neither. Gray: less than half of the day was watched, so nothing can be said. An outage that was
seen makes a day red however long it was watched. A finished day is stored and stays after the single results are deleted.
When the time zone was changed, the days whose single results still exist are counted again: a day begins at another moment then.
"""
import datetime
import json
import re

from . import incidents, localtime, settings
from .core import UserError
from .parts import ORDER
from .uptime import common, enough, join, length, percent, share

GOOD, WARN, BAD, NONE = "healthy", "attention", "problem", "untested"
LABELS = {GOOD: "No interruption", WARN: "Slow, or a new early warning", BAD: "Confirmed outage", NONE: "Not enough was watched"}
BACK = 400                                             # days that are filled in at most
RULE = 2                                               # how a stored day was counted: 1 (no entry) before NetMedic 1.7.1


def bounds(date):
    """The beginning and end of a day such as "2027-01-15" in the chosen time zone. A day may have 23 or 25 hours."""
    m = re.match(r"^(\d{4})-(\d\d)-(\d\d)$", date or "")
    try:
        d = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        return localtime.moment(d.year, d.month, d.day), localtime.moment(d.year, d.month, d.day + 1)
    except (AttributeError, ValueError, OverflowError, OSError):
        raise UserError("bad date: %s" % str(date)[:20])


def date_of(seconds):
    return localtime.parts(seconds).strftime("%Y-%m-%d")


def measure(store, start, end, now):
    """(status, data) of one day of this installation from what was recorded."""
    end = min(end, now)
    own = {t["id"]: t for t in store.all("SELECT * FROM target WHERE kind != 'site'")}
    spans = {k: v for k, v in store.spans(start, end).items() if k in own}
    found = [i for i in store.incidents(start, end) if i["target"] in own]
    clip = lambda i: (max(start, i["start"]), min(end, i["end"] or end))
    seen, gone = {k: join(v[0]) for k, v in spans.items()}, {}
    for i in found:
        if i["kind"] == "down":
            gone.setdefault(i["target"], []).append(clip(i))
    gone = {k: common(seen.get(k, []), v) for k, v in gone.items()}                 # only what was watched, and not in maintenance
    # an outage counts for this day if it was seen on it: it began on this day, or some of the watched time was missing
    real = lambda i: not i["planned"] and (start <= i["start"] < end or common(seen.get(i["target"], []), [clip(i)]))
    down, slow = [i for i in found if i["kind"] == "down" and real(i)], [i for i in found if i["kind"] == "slow" and real(i)]
    watched, lost, possible = length(join([x for v in seen.values() for x in v])), length(join([x for v in gone.values() for x in v])), max(0, end - start)
    news = store.one("SELECT count(*) AS n FROM warning WHERE first >= ? AND first < ?", start, end)["n"]
    means, parts = store.averages(start, end), []
    for k in sorted(seen, key=lambda x: (ORDER[own[x]["kind"]], own[x]["name"].lower())):
        mine, seconds = length(gone.get(k, [])), length(seen[k])
        if seconds:
            mean = means.get(k, {})
            parts.append({"name": own[k]["name"], "part": own[k]["kind"], "watched": round(seconds), "down": round(mine), "uptime": percent(seconds, mine), "ms": mean.get("ms") and round(mean["ms"], 1), "loss": mean.get("loss") and round(mean["loss"], 2)})
    status = BAD if down or lost else NONE if not enough(watched, possible) else WARN if slow or news else GOOD
    cases = {}
    for i in down:
        cases[i["cid"] or -i["id"]] = min(i["start"], cases.get(i["cid"] or -i["id"], i["start"]))
    return status, {"watched": round(watched), "possible": round(possible), "down": round(lost), "uptime": percent(watched, lost), "outages": len(cases), "begun": sum(t >= start for t in cases.values()), "slow": len(slow), "warnings": news, "parts": parts[:60],
                    "start": round(start), "zone": localtime.zone_name(start), "rule": RULE}


def make_due(store, now):
    """Store the verdict of every finished day that has none yet."""
    first = store.one("SELECT min(start) AS t FROM span")["t"]
    if first is None:
        return
    have = {}
    for r in store.all("SELECT date, data FROM day WHERE site = 0"):
        try:
            have[r["date"]] = json.loads(r["data"])
        except ValueError:
            pass
    today, day = localtime.parts(now).date(), localtime.parts(max(first, now - BACK * 86400)).date()
    steps = []
    while day < today:
        date = day.isoformat()
        start, end = bounds(date)
        old = have.get(date)
        if end + 600 <= now and (not old or old.get("rule") != RULE or old.get("start", start) != round(start)):          # 600: a test that ran at midnight has ended by now
            status, data = measure(store, start, end, now)
            if not old or start >= first or data["watched"] >= (old.get("watched") or 0) - 60:                 # otherwise, a part of its results was deleted already
                steps.append(("INSERT OR REPLACE INTO day VALUES (0, ?, ?, ?)", (date, status, json.dumps(data))))
        day += datetime.timedelta(days=1)
    if steps:
        store.write(*steps)


def days(store, site, first, last, now):
    """{date: (status, data)} of all days that something is known about, today included. first, last: such as "2027-01-01"."""
    out = {}
    for r in store.all("SELECT * FROM day WHERE site = ? AND date BETWEEN ? AND ?", site, first, last):
        try:
            out[r["date"]] = (r["status"] if r["status"] in LABELS else NONE, json.loads(r["data"]))
        except ValueError:
            pass
    for date in [d for d in out if site] and [max(out)]:
        # The last day that a location told about. It may have gone silent early on that day: what came afterwards is not known.
        status, data = out[date]
        start, end = bounds(date)
        start = data.get("start") or start
        possible = max(0, min(now, start + (end - bounds(date)[0])) - start)
        out[date] = (NONE if status in (GOOD, WARN) and not enough(data.get("watched") or 0, possible) else status, dict(data, possible=round(possible)))
    if not site:
        for seconds in (now - 86400, now):                 # today, and shortly after midnight also yesterday
            date = date_of(seconds)
            if first <= date <= last and date not in out:
                start, end = bounds(date)
                status, data = measure(store, start, end, now)
                if data["watched"] or status == BAD:
                    out[date] = (status, data)
    return out


def add_up(known, possible):
    """Several days together. known: from days(); possible: the seconds of all days, also of those that nobody knows about."""
    rows = [known[k][1] for k in sorted(known)]
    watched, down = sum(x.get("watched") or 0 for x in rows), sum(x.get("down") or 0 for x in rows)
    incidents = sum(x.get("begun", x.get("outages")) or 0 for x in rows) + sum((x.get("outages") or 0) - (x.get("begun", x.get("outages")) or 0) for x in rows[:1])      # one that goes over midnight is still one
    return {"watched": watched, "down": down, "uptime": percent(watched, down), "share": share(watched, possible), "incidents": incidents}


def last_days(store, site, count, now):
    """The last days together, today included: what the page Locations compares."""
    today = localtime.parts(now).date()
    first = (today - datetime.timedelta(days=count - 1)).isoformat()
    return add_up(days(store, site, first, today.isoformat(), now), now - bounds(first)[0])


def month(store, names, site, text, now):
    """One page of the calendar. text: such as "2027-01", or nothing for this month."""
    today = localtime.parts(now).date()
    m = re.match(r"^(\d{4})-(\d\d)$", text or today.strftime("%Y-%m"))
    if not m or not 1 <= int(m.group(2)) <= 12 or not 2000 <= int(m.group(1)) <= today.year + 1 or site not in names:
        raise UserError("bad request")
    first = datetime.date(int(m.group(1)), int(m.group(2)), 1)
    after = (first + datetime.timedelta(days=32)).replace(day=1)
    last = after - datetime.timedelta(days=1)
    known, rows = days(store, site, first.isoformat(), last.isoformat(), now), []
    for n in range(last.day):
        date = first + datetime.timedelta(days=n)
        status, data = known.get(date.isoformat(), (NONE, {}))
        begin, end = bounds(date.isoformat())
        rows.append({"date": date.isoformat(), "status": status, "future": date > today, "today": date == today, "possible": max(0, round(min(now, end) - begin)), "outages": data.get("outages", 0), "down": data.get("down", 0), "watched": data.get("watched", 0), "slow": data.get("slow", 0), "warnings": data.get("warnings", 0), "uptime": data.get("uptime")})
    total = add_up(known, sum(r["possible"] for r in rows))
    oldest = store.one("SELECT min(date) AS d FROM day WHERE site = ?", site)["d"] or today.isoformat()
    return {"now": now, "site": site, "sites": [{"id": k, "name": v} for k, v in names.items()], "month": first.strftime("%Y-%m"), "weekday": first.weekday(), "days": rows, "labels": LABELS, "uptime": total["uptime"], "watched": total["watched"], "down": total["down"], "share": total["share"],
            "count": {s: sum(r["status"] == s and not r["future"] for r in rows) for s in LABELS}, "incidents": total["incidents"],
            "earlier": (first - datetime.timedelta(days=1)).strftime("%Y-%m") if oldest < first.isoformat() else None, "later": after.strftime("%Y-%m") if after <= today else None}


def one_day(store, names, site, date, technical, now):
    """Everything about one day: the verdict and why, its incidents, and how each part did."""
    start, end = bounds(date)
    if site not in names:
        raise UserError("bad request")
    status, data = days(store, site, date, date, now).get(date, (NONE, {}))
    found = store.all("SELECT * FROM cases WHERE site = ? AND start < ? AND ifnull(end, ?) >= ? ORDER BY start", site, end, now, start)
    known = incidents.about(store, found)
    news = [] if site else store.all("SELECT title, severity, kind FROM warning WHERE first >= ? AND first < ? ORDER BY first", start, end)
    out = {"now": now, "site": site, "site_name": names[site], "date": date, "start": start, "end": min(end, now), "status": status, "label": LABELS[status], "watched": data.get("watched", 0), "down": data.get("down", 0), "uptime": data.get("uptime"), "slow": data.get("slow", 0), "outages": data.get("outages", 0), "share": share(data.get("watched", 0), min(end, now) - start),
           "parts": data.get("parts", []), "incidents": [incidents.show(store, c, names, technical, now, known[c["id"]]) for c in found], "warnings": [w["title"] for w in news if technical or w["kind"] not in ("links", "baseline")], "series": None}
    t = None if site else store.one("SELECT * FROM target WHERE key = 'internet'") or store.one("SELECT * FROM target WHERE key = 'gateway'")
    points = store.series(t["id"], start, end - 1, 900) if t else []
    if any(p["ms"] is not None for p in points):
        s = settings.current()
        out["series"] = {"name": t["name"], "kind": t["kind"], "limits": {"ms": s["latency_warn_ms"] if t["key"] == "internet" else s["gateway_warn_ms"], "loss": s["loss_bad_percent"], "jitter": s["jitter_warn_ms"]}, "start": start, "end": end, "step": 900, "gap": 2700, "points": points, "downs": [[i["start"], i["end"] or now] for i in store.incidents(start, end, t["id"]) if i["kind"] == "down"]}
    return out
