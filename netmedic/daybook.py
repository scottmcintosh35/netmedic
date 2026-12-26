"""The health calendar: one verdict for each day.

Red: something that is watched had a confirmed outage outside maintenance. Yellow: something was slow, or a new early
warning appeared. Green: neither. Gray: less than half of the day was watched, so nothing can be said. An outage that was
seen makes a day red however long it was watched. A finished day is stored and stays after the single results are deleted.
"""
import datetime
import json
import re

from . import incidents, localtime, settings
from .core import UserError
from .parts import ORDER

GOOD, WARN, BAD, NONE = "healthy", "attention", "problem", "untested"
LABELS = {GOOD: "No interruption", WARN: "Slow, or a new early warning", BAD: "Confirmed outage", NONE: "Not enough was watched"}
BACK = 400                                             # days that are filled in at most


def join(spans):
    """Sorted spans without overlaps."""
    out = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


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
    down = [i for i in found if i["kind"] == "down" and not i["planned"]]
    slow = [i for i in found if i["kind"] == "slow" and not i["planned"]]
    clip = lambda i: (max(start, i["start"]), min(end, i["end"] or end))
    total = lambda s: sum(b - a for a, b in s)
    watched = total(join([x for v in spans.values() for x in v[0]]))
    lost = total(join([clip(i) for i in down]))
    news = store.one("SELECT count(*) AS n FROM warning WHERE first >= ? AND first < ?", start, end)["n"]
    means, parts = store.averages(start, end), []
    for k, (seen, _) in sorted(spans.items(), key=lambda x: (ORDER[own[x[0]]["kind"]], own[x[0]]["name"].lower())):
        mine, seconds = total(join([clip(i) for i in down if i["target"] == k])), total(join(seen))
        if seconds:
            mean = means.get(k, {})
            parts.append({"name": own[k]["name"], "part": own[k]["kind"], "watched": round(seconds), "down": round(mine), "uptime": uptime(seconds, mine), "ms": mean.get("ms") and round(mean["ms"], 1), "loss": mean.get("loss") and round(mean["loss"], 2)})
    status = BAD if down else NONE if watched < (end - start) / 2 or end <= start else WARN if slow or news else GOOD
    return status, {"watched": round(watched), "down": round(lost), "uptime": uptime(watched, lost), "outages": len({i["cid"] or -i["id"] for i in down}), "slow": len(slow), "warnings": news, "parts": parts[:60]}


def uptime(watched, down):
    """In percent. Only 100 when nothing at all was missing."""
    if not watched:
        return None
    return 100.0 if not down else max(0.0, min(99.999, int(100000 * (1 - min(1.0, float(down) / watched))) / 1000.0))


def make_due(store, now):
    """Store the verdict of every finished day that has none yet."""
    first = store.one("SELECT min(start) AS t FROM span")["t"]
    if first is None:
        return
    have = {r["date"] for r in store.all("SELECT date FROM day WHERE site = 0")}
    today, day = localtime.parts(now).date(), localtime.parts(max(first, now - BACK * 86400)).date()
    steps = []
    while day < today:
        date = day.isoformat()
        start, end = bounds(date)
        if date not in have and end + 600 <= now:          # a test that ran at midnight has ended by now
            status, data = measure(store, start, end, now)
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
    if not site:
        for seconds in (now - 86400, now):                 # today, and shortly after midnight also yesterday
            date = date_of(seconds)
            if first <= date <= last and date not in out:
                start, end = bounds(date)
                status, data = measure(store, start, end, now)
                if data["watched"] or status == BAD:
                    out[date] = (status, data)
    return out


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
        rows.append({"date": date.isoformat(), "status": status, "future": date > today, "today": date == today, "outages": data.get("outages", 0), "down": data.get("down", 0), "watched": data.get("watched", 0), "slow": data.get("slow", 0), "warnings": data.get("warnings", 0), "uptime": data.get("uptime")})
    watched, down = sum(r["watched"] for r in rows), sum(r["down"] for r in rows)
    oldest = store.one("SELECT min(date) AS d FROM day WHERE site = ?", site)["d"] or today.isoformat()
    return {"now": now, "site": site, "sites": [{"id": k, "name": v} for k, v in names.items()], "month": first.strftime("%Y-%m"), "weekday": first.weekday(), "days": rows, "labels": LABELS, "uptime": uptime(watched, down), "watched": watched, "down": down,
            "count": {s: sum(r["status"] == s and not r["future"] for r in rows) for s in LABELS}, "incidents": sum(r["outages"] for r in rows),
            "earlier": (first - datetime.timedelta(days=1)).strftime("%Y-%m") if oldest < first.isoformat() else None, "later": after.strftime("%Y-%m") if after <= today else None}


def one_day(store, names, site, date, technical, now):
    """Everything about one day: the verdict and why, its incidents, and how each part did."""
    start, end = bounds(date)
    if site not in names:
        raise UserError("bad request")
    status, data = days(store, site, date, date, now).get(date, (NONE, {}))
    found = store.all("SELECT * FROM cases WHERE site = ? AND start < ? AND ifnull(end, ?) >= ? ORDER BY start", site, end, now, start)
    news = [] if site else store.all("SELECT title, severity, kind FROM warning WHERE first >= ? AND first < ? ORDER BY first", start, end)
    out = {"now": now, "site": site, "site_name": names[site], "date": date, "start": start, "end": min(end, now), "status": status, "label": LABELS[status], "watched": data.get("watched", 0), "down": data.get("down", 0), "uptime": data.get("uptime"), "slow": data.get("slow", 0),
           "parts": data.get("parts", []), "incidents": [incidents.show(store, c, names, technical, now) for c in found], "warnings": [w["title"] for w in news if technical or w["kind"] not in ("links", "baseline")], "series": None}
    t = None if site else store.one("SELECT * FROM target WHERE key = 'internet'") or store.one("SELECT * FROM target WHERE key = 'gateway'")
    points = store.series(t["id"], start, end - 1, 900) if t else []
    if any(p["ms"] is not None for p in points):
        s = settings.current()
        out["series"] = {"name": t["name"], "kind": t["kind"], "limits": {"ms": s["latency_warn_ms"] if t["key"] == "internet" else s["gateway_warn_ms"], "loss": s["loss_bad_percent"], "jitter": s["jitter_warn_ms"]}, "start": start, "end": end, "step": 900, "gap": 2700, "points": points, "downs": [[i["start"], i["end"] or now] for i in store.incidents(start, end, t["id"]) if i["kind"] == "down"]}
    return out
