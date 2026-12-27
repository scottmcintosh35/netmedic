"""Weekly and monthly health reports from the monitoring history, and `netmedic history` for the terminal.

The numbers of a finished week or month are stored once, so that its report stays the same after the history itself was
cleaned up. The text is made from the numbers each time it is shown.
"""
import json
import os
import re
import socket
import time

from . import localtime, notices, reports, results, settings
from .core import VERSION, UserError, ui
from .localtime import lasting as _span
from .monitoring import PERIODS
from .parts import ORDER, plain
from .store import Store
from .uptime import availability

KINDS = {"week": "Weekly network health report", "month": "Monthly network health report"}
DELAY = {"gateway": "Delay to the router", "internet": "Delay to the internet", "dns": "Name lookup", "service": "Response of %s", "device": "Delay to %s", "port": "Delay to %s"}


def bounds(kind, now, back=0):
    """(start, end) of the week from Monday, or of the month, in which `now` is; `back` periods earlier."""
    d = localtime.parts(now)
    if kind == "week":
        first = d.day - d.weekday() - 7 * back
        return localtime.moment(d.year, d.month, first), localtime.moment(d.year, d.month, first + 7)
    month = d.year * 12 + d.month - 1 - back
    return localtime.moment(month // 12, month % 12 + 1, 1), localtime.moment((month + 1) // 12, (month + 1) % 12 + 1, 1)


def name_of(kind, start):
    return "%s-%s" % (kind, localtime.parts(start).strftime("%Y-%m-%d"))


def collect(store, kind, start, end, now):
    """All numbers of one period, or None if nobody watched in it."""
    last = min(end, now)
    own = {t["id"] for t in store.all("SELECT id FROM target WHERE kind != 'site'")}
    spans, found, means = {k: v for k, v in store.spans(start, last).items() if k in own}, [i for i in store.incidents(start, last) if i["target"] in own], store.averages(start, last)
    if not any(b > a for w, _ in spans.values() for a, b in w):
        return None
    before = (bounds(kind, start - 7200)[0] if kind in KINDS else start - (end - start), start)          # the calendar week or month before, which may be shorter
    old_spans, old_found, old_means = store.spans(*before), store.incidents(*before), store.averages(*before)
    days, day = [], start
    while day < last:
        d = localtime.parts(day + 3600)
        after = localtime.moment(d.year, d.month, d.day + 1)
        days.append((day, min(after, last)))
        day = after
    out = []
    downs_of = lambda rows, t, stop: [(i["start"], i["end"] or stop) for i in rows if i["target"] == t and i["kind"] == "down"]
    for t in store.all("SELECT * FROM target WHERE kind != 'site'"):
        watched, planned = spans.get(t["id"], ([], []))
        downs = downs_of(found, t["id"], last)
        percent, seen, lost = availability(watched, downs)
        if percent is None:
            continue
        real = [i for i in found if i["target"] == t["id"] and i["kind"] == "down" and not i["planned"]]
        mean, old = means.get(t["id"], {}), old_means.get(t["id"], {})
        was, was_seen, _ = availability(old_spans.get(t["id"], ([], []))[0], downs_of(old_found, t["id"], start))
        cells = []
        for a, b in days:
            part = [(max(a, x), min(b, y)) for x, y in watched if y > a and x < b]
            p, _, l = availability(part, downs)
            cells.append([p, round(l)])
        out.append({"name": t["name"], "kind": t["kind"], "uptime": percent, "watched_seconds": round(seen), "down_seconds": round(lost), "planned_seconds": round(sum(b - a for a, b in planned)), "outages": len(real),
                    "longest": round(max([min(i["end"] or last, last) - max(i["start"], start) for i in real] or [0])), "ms": mean.get("ms"), "loss": mean.get("loss"), "jitter": mean.get("jitter"), "days": cells,
                    "before": {"uptime": was, "ms": old.get("ms"), "loss": old.get("loss")} if was_seen > (end - start) / 4 else None})
    out.sort(key=lambda t: (ORDER[t["kind"]], t["name"].lower()))
    names = {t["key"]: t["name"] for t in store.all("SELECT key, name FROM target")}
    return {"kind": kind, "start": start, "end": end, "until": last, "created": now, "host": socket.gethostname(), "interval": settings.current()["monitor_interval"], "targets": out, "days": [a for a, _ in days],
            "watched_seconds": round(max(t["watched_seconds"] + t["planned_seconds"] for t in out)), "incident_count": len(found),
            "incidents": [{"name": i["name"], "part": i["part"], "kind": i["kind"], "start": i["start"], "end": i["end"], "planned": bool(i["planned"]), "cut": bool(i["cut"]), "cause": names.get(i["cause"])} for i in found[:100]]}


def percent(value):
    """Uptime in words: never 100 % when something was missing."""
    if value is None:
        return "not watched"
    return "100%" if value == 100 else ("%.3f" % value if value > 99.99 else "%.2f" % value).rstrip("0").rstrip(".") + "%"


def notable(d):
    """What a reader should know, in plain sentences."""
    out, names = [], {"gateway": "The router", "internet": "The internet connection", "dns": "Name lookup"}
    who = lambda t: names.get(t["kind"], t["name"])
    worst = max(d["targets"], key=lambda t: t["down_seconds"])
    if worst["down_seconds"]:
        out.append("%s was missing the longest: %s in %s." % (who(worst), _span(worst["down_seconds"]), "1 interruption" if worst["outages"] == 1 else "%d interruptions" % worst["outages"]) if worst["outages"] else
                   "%s was missing for %s after planned maintenance." % (who(worst), _span(worst["down_seconds"])))
    real = [i for i in d["incidents"] if i["kind"] == "down" and not i["planned"]]
    caused = [i for i in real if i["cause"]]
    if caused:
        out.append("%d of the %d interruptions were caused by another part that had failed, such as the router or the internet connection." % (len(caused), len(real)))
    slow = {}
    for i in d["incidents"]:
        if i["kind"] == "slow":
            slow[i["name"]] = slow.get(i["name"], 0) + 1
    if slow:
        out.append("Slow or losing data for a while: %s." % ", ".join("%s (%d times)" % x if x[1] > 1 else "%s (once)" % x[0] for x in sorted(slow.items(), key=lambda x: -x[1])))
    period = "the %s before" % d["kind"]
    for t in d["targets"]:
        b = t["before"]
        if b and b["uptime"] is not None and abs(b["uptime"] - t["uptime"]) >= 0.05:
            out.append("%s was available %s than in %s: %s after %s." % (who(t), "more" if t["uptime"] > b["uptime"] else "less", period, percent(t["uptime"]), percent(b["uptime"])))
        if b and b["ms"] and t["ms"] and abs(t["ms"] - b["ms"]) >= max(10, b["ms"] * 0.3):
            out.append("%s answered %s than in %s: %.0f ms after %.0f ms." % (who(t), "slower" if t["ms"] > b["ms"] else "faster", period, t["ms"], b["ms"]))
    total = d["until"] - d["start"]
    if d["watched_seconds"] < 0.9 * total:
        out.append("NetMedic was watching for only %d%% of the time. Nothing is known about the rest." % max(1, round(100.0 * d["watched_seconds"] / total)))
    return out


def render(d, technical=True):
    """The report in the form that reports.as_text, as_html and the page understand."""
    config, targets = settings.current(), d["targets"]
    date = lambda t: localtime.parts(t).strftime("%m/%d/%Y" if config["time_format"] == "12" else "%Y-%m-%d")
    outages, low = sum(t["outages"] for t in targets), min(t["uptime"] for t in targets)
    core = next((t for t in targets if t["kind"] == "internet"), targets[0])
    status = results.PROBLEM if low < 99 else results.ATTENTION if outages or low < 100 else results.HEALTHY
    running = d["until"] < d["end"]
    text = "Everything that was watched worked without an interruption." if status == results.HEALTHY else "%s was available %s of the time. There %s." % (
        {"internet": "The internet connection", "gateway": "The router", "dns": "Name lookup"}.get(core["kind"], core["name"]), percent(core["uptime"]), "was 1 interruption in all parts together" if outages == 1 else "were %d interruptions in all parts together" % outages)
    weakest = min(targets, key=lambda t: t["uptime"])
    if weakest is not core and weakest["uptime"] < core["uptime"]:
        text += " %s was available the least: %s." % (weakest["name"], percent(weakest["uptime"]))
    rows = [["Period", "%s to %s%s" % (date(d["start"]), date(d["until"] - 1), " (not over yet)" if running else "")], ["Tested from", "%s (NetMedic server)" % d["host"] if technical else "NetMedic server"], ["Watched for", _span(d["watched_seconds"])]]
    if any(t["planned_seconds"] for t in targets):
        rows.append(["Planned maintenance", "%s, not counted" % _span(max(t["planned_seconds"] for t in targets))])
    sections = [{"type": "pairs", "title": None, "rows": rows}, {"type": "status", "title": "Overall result", "status": status, "label": results.STATUS[status], "text": text, "more": ""}]
    said = notable(d)
    if said:
        sections.append({"type": "list", "title": "Worth knowing", "rows": said})
    sections.append({"type": "table", "title": "Availability", "headers": ["Part", "Available", "Interruptions", "Down for", "Longest"],
                     "rows": [[t["name"], percent(t["uptime"]), t["outages"], _span(t["down_seconds"]) if t["down_seconds"] else "-", _span(t["longest"]) if t["longest"] else "-"] for t in targets]})
    grade = lambda c: "untested" if c[0] is None else "healthy" if c[0] == 100 else "attention" if c[0] >= 99 else "problem"
    sections.append({"type": "days", "title": "Day by day", "days": [localtime.parts(a + 3600).strftime("%a %m/%d" if config["time_format"] == "12" else "%a %Y-%m-%d") for a in d["days"]],
                     "rows": [{"name": t["name"], "cells": [{"status": grade(c), "text": percent(c[0])} for c in t["days"]]} for t in targets]})
    speed = [[(DELAY[t["kind"]] % t["name"] if "%s" in DELAY[t["kind"]] else DELAY[t["kind"]]), "%.0f ms" % t["ms"] if t["ms"] >= 10 else "%.1f ms" % t["ms"], "%.2f%%" % t["loss"] if t["loss"] is not None else "-", "%.1f ms" % t["jitter"] if t["jitter"] is not None else "-"]
             for t in targets if t["ms"] is not None]
    if speed:
        sections.append({"type": "table", "title": "Speed, on average", "headers": ["What", "Time", "Lost data", "Jitter"], "rows": speed})
    if d["incidents"]:
        rows = []
        for i in d["incidents"]:
            note = ["planned maintenance"] * i["planned"] + (["because of: %s" % i["cause"]] if i["cause"] else []) + ["nobody watched when it ended"] * i["cut"]
            rows.append([plain(i["kind"], i["part"], i["name"])[0], reports.when(i["start"], config), reports.when(i["end"], config) if i["end"] else "still going on", _span((i["end"] or d["until"]) - i["start"]), ", ".join(note) or "-"])
        sections.append({"type": "table", "title": "Interruptions and slow periods" + (" (the latest %d of %d)" % (len(rows), d["incident_count"]) if d["incident_count"] > len(rows) else ""), "headers": ["What", "Began", "Ended", "Lasted", "Note"], "rows": rows})
    sections.append({"type": "list", "title": "How to read this", "rows": ["Everything was tested from the NetMedic server. Computers in other places may be connected differently.",
                                                                          "NetMedic tests every %s. An interruption that begins and ends between two tests is not seen, and a very short one is not counted." % ("minute" if d["interval"] == 60 else _span(d["interval"]))]})
    return {"id": "NM-" + name_of(d["kind"], d["start"]).upper(), "kind": d["kind"], "title": KINDS[d["kind"]], "status": status, "status_text": results.STATUS[status], "hidden": False, "version": VERSION, "sections": sections}


def make_due(store, alerts, now):
    """Store the report of the last week and month once they are over; send it if that is wanted."""
    s = settings.current()
    for kind in KINDS:
        start, end = bounds(kind, now, 1)
        key = name_of(kind, start)
        if store.one("SELECT 1 AS x FROM report WHERE id = ?", key):
            continue
        d = collect(store, kind, start, end, now)
        if not d:
            continue
        store.write(("INSERT INTO report VALUES (?, ?, ?, ?, ?, ?)", (key, kind, start, end, now, json.dumps(d))))
        notices.add(store, now, "report", "healthy", "The %s report is ready" % ("weekly" if kind == "week" else "monthly"), render(d)["sections"][1]["text"], link="#/health/" + key, tag="report:" + key)
        if s["alert_weekly" if kind == "week" else "alert_monthly"] and alerts.email["on"] and now - end < 3 * 86400:
            r = render(d)
            body = json.dumps({"body": reports.as_text(r), "facts": [], "report": [r["id"] + ".html", reports.as_html(r, alerts.letterhead())]})
            store.write(("INSERT INTO message (created, channel, kind, title, body, next) VALUES (?, 'email', 'report', ?, ?, ?)", (now, "NetMedic: %s, %s" % (KINDS[kind].lower(), r["status_text"].lower()), body, now)))
            alerts.wake.set()


def listing(store, now):
    """Stored reports, newest first, and the current week and month so far."""
    out = [{"id": kind + "-now", "kind": kind, "title": KINDS[kind], "start": bounds(kind, now)[0], "end": now, "running": True} for kind in KINDS] if store.oldest() else []
    return out + [dict(r, title=KINDS[r["kind"]], running=False) for r in store.all("SELECT id, kind, start, end FROM report ORDER BY start DESC, kind")]


def load(store, key, now):
    """The numbers of one report."""
    m = re.match(r"^(week|month)-(now|\d{4}-\d\d-\d\d)$", key)
    if m and m.group(2) == "now":
        d = collect(store, m.group(1), *bounds(m.group(1), now), now=now)
        if not d:
            raise UserError("nothing was recorded in this %s yet" % m.group(1))
        return d
    row = m and store.one("SELECT data FROM report WHERE id = ?", key)
    if not row:
        raise UserError("that report does not exist")
    return json.loads(row["data"])


# --- in a terminal ----------------------------------------------------------------------------------------

def cmd_history(args):
    folder = args.data or os.environ.get("NETMEDIC_DATA") or os.path.join(os.path.expanduser("~"), ".local", "state", "netmedic-web")
    store, now = Store(folder, readonly=True), time.time()
    try:
        if args.report:
            d = collect(store, args.report, *bounds(args.report, now, args.back), now=now)
            if not d:
                raise UserError("nothing was recorded in that %s" % args.report)
            for line in reports.as_text(render(d)).rstrip("\n").split("\n"):
                ui.raw(line)
            return d, 0
        label, length, _ = PERIODS[args.period]
        start, rows, data = now - length, [], []
        spans, found, means = store.spans(start, now), store.incidents(start, now), store.averages(start, now)
        for t in sorted(store.all("SELECT * FROM target"), key=lambda t: (ORDER[t["kind"]], t["name"].lower())):
            mine = [i for i in found if i["target"] == t["id"] and i["kind"] == "down"]
            up, seen, lost = availability(spans.get(t["id"], ([], []))[0], [(i["start"], i["end"] or now) for i in mine])
            if up is None:
                continue
            mean, open_now = means.get(t["id"], {}), any(i["end"] is None for i in mine)
            data.append({"name": t["name"], "kind": t["kind"], "down_now": open_now, "uptime_percent": up, "watched_seconds": round(seen), "down_seconds": round(lost), "outages": len(mine), "avg_ms": mean.get("ms"), "loss_percent": mean.get("loss"), "jitter_ms": mean.get("jitter")})
            show = lambda k, f: f % mean[k] if mean.get(k) is not None else None
            rows.append([t["name"], ("DOWN", "bad") if open_now else ("up", "ok"), (percent(up), "ok" if up == 100 else "warn"), len(mine), _span(lost) if lost else None, show("ms", "%.1f ms"), show("loss", "%.2f%%"), show("jitter", "%.1f ms")])
        ui.head("The last %s" % label.replace("1 hour", "hour"))
        ui.table(["PART", "NOW", "AVAILABLE", "OUTAGES", "DOWN FOR", "TIME", "LOST", "JITTER"], rows)
        ui.head("Interruptions and slow periods")
        for i in found[:50]:
            ui.item("bad" if i["kind"] == "down" else "warn", "%s: %s from %s %s%s" % (i["name"], "down" if i["kind"] == "down" else "slow", reports.when(i["start"]),
                                                                                       "to %s (%s)" % (reports.when(i["end"]), _span(i["end"] - i["start"])) if i["end"] else "until now", ", during maintenance" if i["planned"] else ""), i["detail"])
        if not found:
            ui.item("ok" if data else "info", "none" if data else "nothing was recorded in this time")
        return {"period": args.period, "start": start, "end": now, "targets": data, "incidents": [{k: i[k] for k in ("name", "kind", "start", "end", "detail", "cause", "planned", "cut")} for i in found]}, int(any(d["down_now"] for d in data))
    finally:
        store.close()


def register(add):
    p = add("history", "Over time", "uptime and outages recorded by the monitoring of the browser interface", cmd_history)
    p.add_argument("--period", choices=list(PERIODS), default="24h", help="how far to look back")
    p.add_argument("--report", choices=list(KINDS), help="print the health report of this week or month instead")
    p.add_argument("--back", type=int, default=0, metavar="N", help="with --report: N weeks or months earlier")
    p.add_argument("--data", help="data folder of the browser interface, or $NETMEDIC_DATA")
