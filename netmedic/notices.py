"""The notification center: what happened, in one list, whether or not it was also sent by email or webhook.

The same thing again within an hour does not make a second entry; the first one is counted and becomes unread again. Each
person has their own marks for what they have read. Acknowledging counts for everybody.
"""
import time

from . import localtime, results, settings
from .core import UserError
from .parts import plain

KINDS = [("outage", "Outage"), ("slow", "Slow connection"), ("recovered", "Works again"), ("warning", "Early warning"), ("device", "Device"), ("report", "Summary or report"), ("backup", "Backup"), ("system", "NetMedic itself")]
SEVERITIES = [("problem", "Problem"), ("attention", "Attention"), ("healthy", "Information")]
AGAIN, PAGE = 3600, 50


def add(store, now, kind, severity, title, body="", detail=None, site=0, device=None, link=None, tag=None, technical=False, steps=()):
    """Add an entry, together with `steps` in one transaction. tag: entries with the same one are the same thing. technical: not for standard users."""
    old = tag and store.one("SELECT id FROM notice WHERE tag = ? AND last > ? ORDER BY id DESC LIMIT 1", tag, now - AGAIN)
    if old:
        store.write(*(list(steps) + [("UPDATE notice SET last = ?, count = count + 1, severity = ?, title = ?, body = ?, detail = ?, link = ?, acked = NULL, acked_by = NULL WHERE id = ?", (now, severity, title, body, detail, link, old["id"])),
                                     ("DELETE FROM notice_read WHERE notice = ?", (old["id"],))]))
        return old["id"]
    return store.write(*(list(steps) + [("INSERT INTO notice (time, last, kind, severity, title, body, detail, site, device, link, tag, technical) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                         (now, now, kind, severity, title, body, detail, site, device, link, tag, int(technical)))]))


def within(names):
    only = getattr(names, "only", None)
    return "" if only is None else " AND site IN (%s)" % only


def count(store, user, technical, names=None):
    """What the bell shows: how many are unread, and whether a problem is among them."""
    r = store.one("SELECT count(*) AS n, sum(severity = 'problem') AS bad FROM notice WHERE id NOT IN (SELECT notice FROM notice_read WHERE user = ?)" + ("" if technical else " AND technical = 0") + within(names), user)
    return {"unread": r["n"], "problems": r["bad"] or 0}


def search(store, user, technical, names, kind="", severity="", site=None, device=None, start=None, end=None, unread=False, page=0):
    if kind not in [""] + [k for k, _ in KINDS] or severity not in [""] + [k for k, _ in SEVERITIES]:
        raise UserError("bad request")
    where, values = ["1"] if technical else ["technical = 0"], []
    for field, value in (("kind = ?", kind or None), ("severity = ?", severity or None), ("site = ?", site), ("device = ?", device), ("last >= ?", start), ("time < ?", end)):
        if value is not None:
            where.append(field)
            values.append(value)
    if unread:
        where.append("id NOT IN (SELECT notice FROM notice_read WHERE user = ?)")
        values.append(user)
    where = " AND ".join(where) + within(names)
    total = store.one("SELECT count(*) AS n FROM notice WHERE " + where, *values)["n"]
    rows = store.all("SELECT n.*, EXISTS (SELECT 1 FROM notice_read r WHERE r.notice = n.id AND r.user = ?) AS read FROM (SELECT * FROM notice WHERE %s ORDER BY last DESC, id DESC LIMIT %d OFFSET %d) n" % (where, PAGE, page * PAGE), user, *values)
    hide = {"tag", "technical"} | (set() if technical else {"detail", "acked_by"})
    return {"total": total, "page": page, "pages": (total + PAGE - 1) // PAGE, "notices": [dict({k: v for k, v in r.items() if k not in hide}, read=bool(r["read"]), site_name=names.get(r["site"])) for r in rows],
            "kinds": KINDS, "severities": SEVERITIES}


def mark(store, user, request, names=None):
    """Read or unread: {"ids": [...], "read": true}, or everything up to a certain entry: {"all": the newest number that was seen}."""
    ids, last, read = request.get("ids"), request.get("all"), request.get("read", True)
    if not isinstance(read, bool) or set(request) - {"ids", "all", "read"} or (ids is None) == (last is None):
        raise UserError("bad request")
    if last is not None:
        if isinstance(last, bool) or not isinstance(last, int):
            raise UserError("bad request")
        store.write(("INSERT OR IGNORE INTO notice_read (notice, user) SELECT id, ? FROM notice WHERE id <= ?" + within(names), (user, last)))
        return
    if not isinstance(ids, list) or not 0 < len(ids) <= 500 or any(isinstance(i, bool) or not isinstance(i, int) for i in ids):
        raise UserError("bad request")
    store.write(*[("INSERT OR IGNORE INTO notice_read (notice, user) SELECT id, ? FROM notice WHERE id = ?" + within(names), (user, i)) if read else ("DELETE FROM notice_read WHERE user = ? AND notice = ?", (user, i)) for i in ids])


def acknowledge(store, user, key, now, names=None):
    """Somebody takes care of it. For an outage, its incident is acknowledged as well."""
    from . import incidents
    n = store.one("SELECT * FROM notice WHERE id = ?" + within(names), key)
    if not n:
        raise UserError("that notification no longer exists")
    if (n["link"] or "").startswith("#/incidents/") and n["kind"] == "outage" and store.one("SELECT 1 AS x FROM cases WHERE id = ?", int(n["link"][12:])):
        incidents.change(store, int(n["link"][12:]), user, {"acknowledge": True}, now)
    store.write(("UPDATE notice SET acked = ifnull(acked, ?), acked_by = ifnull(acked_by, ?) WHERE id = ?", (now, user, key)), ("INSERT OR IGNORE INTO notice_read (notice, user) VALUES (?, ?)", (key, user)))


# --- quiet hours ----------------------------------------------------------------------------------------------

def quiet_until(s, now):
    """When the quiet hours end that are now, or None. Quiet days and nights that touch each other count as one."""
    if not s["quiet"]:
        return None
    clock, t = lambda x: [int(p) for p in x.split(":")], now
    for _ in range(9):
        d, found = localtime.parts(t), None
        if s["quiet_weekend"] and d.weekday() > 4:
            found = localtime.moment(d.year, d.month, d.day + 7 - d.weekday())
        for back in (1, 0):
            start = localtime.moment(d.year, d.month, d.day - back, *clock(s["quiet_from"]))
            end = localtime.moment(d.year, d.month, d.day - back + (clock(s["quiet_to"]) <= clock(s["quiet_from"])), *clock(s["quiet_to"]))
            if start <= t < end:
                found = max(found or 0, end)
        if not found:
            break
        t = found
    return t if t > now else None


# --- daily and weekly summaries ----------------------------------------------------------------------------------

def digest(monitor, alerts, s, now):
    """Make the summary of the last day or week when its time has come: once, in the notification center and as a message."""
    store, today = monitor.store, localtime.parts(now)
    hour, minute = [int(x) for x in s["digest_time"].split(":")]
    for key, days, first in (("digest_daily", 1, today.day), ("digest_weekly", 7, today.day - today.weekday())):
        due = localtime.moment(today.year, today.month, first, hour, minute)
        if due > now:
            due = localtime.moment(today.year, today.month, first - days, hour, minute)
        tag = "digest:%d:%s" % (days, localtime.parts(due).strftime("%Y-%m-%d"))
        if not s[key] or now - due > 86400 * min(days, 2) or store.one("SELECT 1 AS x FROM notice WHERE tag = ?", tag):
            continue
        d = digest_text(monitor, due - days * 86400, due, days)
        if not d:
            continue
        status, title, body = d
        add(store, now, "report", status, title, body, link="#/monitor?period=%s" % ("24h" if days == 1 else "7d"), tag=tag)
        if alerts.channels():
            alerts.queue("report", "NetMedic: " + title, body + alerts.signature(), now, [{"event": "summary", "days": days, "status": status}], quiet=s)


def digest_text(monitor, start, end, days):
    """(status, title, text) of a time, or None if nobody watched."""
    from .uptime import availability
    from .reports import when
    from .summaries import percent
    store, names = monitor.store, monitor.names()
    spans, found = store.spans(start, end), store.incidents(start, end)
    rows = []
    for t in store.all("SELECT * FROM target ORDER BY id"):
        up, seen, lost = availability(spans.get(t["id"], ([], []))[0], [(i["start"], i["end"] or end) for i in found if i["target"] == t["id"] and i["kind"] == "down"])
        if up is not None:
            rows.append((t, up, lost))
    cases = store.all("SELECT * FROM cases WHERE start <= ? AND ifnull(end, ?) >= ? AND planned = 0 ORDER BY start", end, end, start)
    if not rows and not cases:
        return None
    lines, span = [], "24 hours" if days == 1 else "%d days" % days
    if cases:
        lines.append("Incidents:")
        for c in cases[:20]:
            lines.append("- %s%s: %s" % (names[c["site"]] + ": " if c["site"] and names.get(c["site"]) else "", plain("down", c["part"], c["name"])[0],
                                         "from %s to %s (%s)" % (when(c["start"]), when(c["end"]), localtime.lasting(c["end"] - c["start"])) if c["end"] else "since %s, still going on" % when(c["start"])))
        lines += ["- and %d more" % (len(cases) - 20)] * (len(cases) > 20) + [""]
    less = [(t, up, lost) for t, up, lost in rows if up < 100]
    if less:
        lines += ["Available:"] + ["- %s: %s, down for %s" % (t["name"] + (" (its reports)" if t["kind"] == "site" else ""), percent(up), localtime.lasting(lost)) for t, up, lost in less] + (["- everything else: 100%"] if len(less) < len(rows) else []) + [""]
    warnings = store.all("SELECT title FROM warning WHERE ended IS NULL AND dismissed IS NULL ORDER BY first")
    if warnings:
        lines += ["Early warnings:"] + ["- " + w["title"] for w in warnings[:20]] + [""]
    from . import sites
    silent = [x for x in sites.view(monitor, settings.current(), False, False, end)["sites"] if not x["own"] and not x["current"]]
    if silent:
        lines += ["Locations without current values:"] + ["- %s: %s" % (x["name"], x["status_text"]) for x in silent[:20]] + [""]
    status = results.PROBLEM if any(not c["end"] for c in cases) else results.ATTENTION if cases or warnings else results.HEALTHY
    title = "%s summary: %s" % ("Daily" if days == 1 else "Weekly", "%d incident%s in %s" % (len(cases), "" if len(cases) == 1 else "s", span) if cases else "no interruption in %s" % span)
    return status, title, "\n".join(lines or ["Everything that was watched worked without an interruption.", ""]).rstrip("\n")
