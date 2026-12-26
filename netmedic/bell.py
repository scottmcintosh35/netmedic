"""The notification center as people see it: one line for one matter, however many notifications it has caused.

An outage, what failed because of it and its end are one matter, and it says which part failed first. Everybody chooses
what they want to follow and puts off what can wait; that changes nothing for others and keeps nothing from the history.
"""
import re

from . import incidents, notices
from .core import UserError
from .notices import KINDS, PAGE, SEVERITIES, within
from .parts import plain
from .permissions import allowed

# Which matter an entry belongs to: an incident, a slow connection, an early warning, or one device on one day.
MATTER = """CASE WHEN link GLOB '#/incidents/[0-9]*' THEN 'incident:' || substr(link, 13) WHEN tag GLOB 'slow:*' THEN tag WHEN tag GLOB 'end:slow:*' THEN substr(tag, 5)
 WHEN tag GLOB 'warning:*' THEN rtrim(rtrim(tag, '0123456789'), ':') WHEN kind = 'recovered' AND tag GLOB 'end:*' THEN 'warning:' || substr(tag, 5)
 WHEN device IS NOT NULL THEN 'device:' || device || ':' || CAST(time / 86400 AS INTEGER) ELSE 'notice:' || id END"""
OPEN = """SELECT 'incident:' || id AS matter FROM cases WHERE end IS NULL UNION SELECT 'slow:' || t.key FROM incident i JOIN target t ON t.id = i.target WHERE i.kind = 'slow' AND i.end IS NULL
 UNION SELECT 'warning:' || key FROM warning WHERE ended IS NULL AND dismissed IS NULL"""
# How bad a matter is or was: its worst entry. That it is over is said next to it.
WORST = """matter IN (SELECT matter FROM (SELECT matter, min(CASE WHEN kind = 'recovered' THEN 3 WHEN severity = 'problem' THEN 0 WHEN severity = 'attention' THEN 1 ELSE 2 END) AS bad FROM n GROUP BY matter)
 WHERE CASE bad WHEN 0 THEN 'problem' WHEN 1 THEN 'attention' ELSE 'healthy' END = ?)"""
HOURS, SHOWN, HELD_DAYS = (1, 4, 24, 72, 168), 12, 7
DEFAULTS = {"group": True, "off": [], "least": "healthy", "sites": []}
RANK = {"problem": 0, "attention": 1, "healthy": 2}


# --- what one person wants ----------------------------------------------------------------------------------------

def wishes(app, user):
    return dict(DEFAULTS, **(app.look.db.mine(user, "notices") or {})) if app.look.usable() else dict(DEFAULTS)


def clean(d, names):
    """Wishes, checked. names: the locations that there are."""
    if set(d) != set(DEFAULTS):
        raise UserError("bad request")
    kinds, whole = {k for k, _ in KINDS}, lambda v: isinstance(v, int) and not isinstance(v, bool)
    if not isinstance(d["group"], bool) or d["least"] not in RANK or not isinstance(d["off"], list) or not all(isinstance(k, str) and k in kinds for k in d["off"]) or not isinstance(d["sites"], list) or not all(whole(s) and s in names for s in d["sites"]):
        raise UserError("bad request")
    return dict(d, off=sorted(set(d["off"])), sites=sorted(set(d["sites"])))


def wish(app, user, names, body):
    if not isinstance(body, dict):
        raise UserError("bad request")
    d = clean(dict(wishes(app, user), **body), names)
    app.look.db.choose(user, "notices", None if d == DEFAULTS else d)
    return d


def asleep(app, user, now):
    """{matter: until when} of what somebody has put off."""
    return {r["tag"]: r["until"] for r in app.look.db.all("SELECT tag, until FROM snooze WHERE user = ? AND until > ? ORDER BY until DESC LIMIT 300", user.lower(), now)} if app.look.usable() else {}


def snooze(app, store, who, names, body, now):
    """Put a matter off for some hours, or take it back with 0. When the time is over, it is new again."""
    if not isinstance(body, dict) or set(body) != {"matter", "hours"} or isinstance(body["hours"], bool) or body["hours"] not in (0,) + HOURS:
        raise UserError("bad request")
    user, ids = who["name"], _ids(store, who, names, body["matter"])
    db = app.look.db
    db.write(("DELETE FROM snooze WHERE until <= ? OR user = ? AND tag = ?", (now, user.lower(), body["matter"])))
    if body["hours"]:
        if len(asleep(app, user, now)) >= 300:
            raise UserError("too many notifications are put off at the same time")
        db.write(("INSERT INTO snooze VALUES (?, ?, ?)", (user.lower(), body["matter"], now + body["hours"] * 3600)))
        store.write(("DELETE FROM notice_read WHERE user = ? AND notice = ?", (user, ids[0])))


# --- the matters --------------------------------------------------------------------------------------------------

def _base(who, names):
    """The entries that somebody may see, each with its matter."""
    return "WITH n AS (SELECT *, %s AS matter FROM notice WHERE %s%s) " % (MATTER, "1" if allowed(who, "technical details") else "technical = 0", within(names))


def _ids(store, who, names, matter):
    if not isinstance(matter, str) or not re.match(r"^[a-z]{4,8}:.{1,200}$", matter):
        raise UserError("bad request")
    ids = [r["id"] for r in store.all(_base(who, names) + "SELECT id FROM n WHERE matter = ? ORDER BY last DESC, id DESC", matter)]
    if not ids:
        raise UserError("that notification no longer exists")
    return ids


def _follow(d):
    """The condition for what somebody follows, and its values."""
    where, values = [], []
    if d["off"]:
        where.append("kind NOT IN (%s)" % ",".join("?" * len(d["off"])))
        values += d["off"]
    if d["least"] != "healthy":
        where.append("severity IN (%s)" % ("'problem'" if d["least"] == "problem" else "'problem', 'attention'"))
    if d["sites"]:
        where.append("site IN (%s)" % ",".join(str(int(s)) for s in d["sites"]))
    return where, values


def count(app, store, who, names, now):
    """What the bell shows: how many matters have something new, and how many of them are problems. What was put off or is not followed does not count."""
    d, off = wishes(app, who["name"]), list(asleep(app, who["name"], now))
    where, values = _follow(d)
    where += ["id NOT IN (SELECT notice FROM notice_read WHERE user = ?)"] + ["matter NOT IN (%s)" % ",".join("?" * len(off))] * bool(off)
    one = "matter" if d["group"] else "id"
    r = store.one(_base(who, names) + "SELECT count(DISTINCT %s) AS n, count(DISTINCT CASE WHEN severity = 'problem' THEN %s END) AS bad FROM n WHERE %s" % (one, one, " AND ".join(where)), *(values + [who["name"]] + off))
    return {"unread": r["n"], "problems": r["bad"], "snoozed": len(off)}


def _about(field, value):
    """Entries about devices of one room or department, also if such a device only failed because of something else."""
    mine = "SELECT id FROM device WHERE %s = ? COLLATE NOCASE" % field
    also = " OR site IN (SELECT id FROM site WHERE department = ? COLLATE NOCASE)" if field == "department" else ""
    return "(device IN (%s) OR link IN (SELECT '#/incidents/' || i.cid FROM incident i JOIN target t ON t.id = i.target WHERE t.key IN (SELECT 'device:' || id FROM (%s)))%s)" % (mine, mine, also), [value] * (3 if also else 2)


def search(app, store, who, names, f, now):
    """One page of the matters, the latest first. f: kind, severity, place ("site:3" or "room:NAME"), department, device, start, end, unread, open, snoozed, all, page."""
    if f["kind"] not in [""] + [k for k, _ in KINDS] or f["severity"] not in [""] + list(RANK) or len(f["place"] + f["department"]) > 200:
        raise UserError("bad request")
    user, d, off = who["name"], wishes(app, who["name"]), asleep(app, who["name"], now)
    where, values = (_follow(d) if not (f["all"] or f["kind"] or f["snoozed"]) else ([], []))
    for sql, value in (("kind = ?", f["kind"] or None), (WORST if d["group"] else "severity = ?", f["severity"] or None), ("device = ?", f["device"]), ("last >= ?", f["start"]), ("time < ?", f["end"])):
        if value is not None:
            where, values = where + [sql], values + [value]
    kind, _, value = f["place"].partition(":")
    if f["place"]:
        if kind == "site" and re.match(r"^\d{1,9}$", value):
            where, values = where + ["site = ?"], values + [int(value)]
        elif kind == "room" and value:
            sql, more = _about("location", value)
            where, values = where + [sql], values + more
        else:
            raise UserError("bad request")
    if f["department"]:
        sql, more = _about("department", f["department"])
        where, values = where + [sql], values + more
    if f["unread"]:
        where, values = where + ["id NOT IN (SELECT notice FROM notice_read WHERE user = ?)"], values + [user]
    if f["open"]:
        where.append("matter IN (%s)" % OPEN)
    if off or f["snoozed"]:
        where, values = where + ["matter %s (%s)" % ("IN" if f["snoozed"] else "NOT IN", ",".join("?" * len(off)))], values + list(off)
    one, base, fits = "matter" if d["group"] else "'notice:' || id", _base(who, names), " WHERE " + " AND ".join(where) if where else ""
    total = store.one(base + "SELECT count(DISTINCT %s) AS n FROM n%s" % (one, fits), *values)["n"]
    found = store.all(base + "SELECT %s AS one, matter, max(last) AS top, max(id) AS id FROM n%s GROUP BY one ORDER BY top DESC, id DESC LIMIT %d OFFSET %d" % (one, fits, PAGE, f["page"] * PAGE), *values)
    return {"total": total, "page": f["page"], "pages": (total + PAGE - 1) // PAGE, "group": d["group"], "matters": _load(app, store, who, names, found, off, d["group"], now), "kinds": KINDS, "severities": SEVERITIES}


def _load(app, store, who, names, found, off, grouped, now):
    """Everything about these matters for the page."""
    technical, user, out = allowed(who, "technical details"), who["name"], []
    if not found:
        return out
    field = "matter" if grouped else "id"
    keys, rows = [r["matter"] if grouped else r["id"] for r in found], {}
    for r in store.all(_base(who, names) + "SELECT n.*, EXISTS (SELECT 1 FROM notice_read r WHERE r.notice = n.id AND r.user = ?) AS read FROM n WHERE %s IN (%s) ORDER BY last DESC, id DESC" % (field, ",".join("?" * len(keys))), user, *keys):
        rows.setdefault(r[field], []).append(r)
    marks = ",".join("?" * len(found))
    going = {r["matter"] for r in store.all("SELECT matter FROM (%s) WHERE matter IN (%s)" % (OPEN, marks), *[r["matter"] for r in found])}
    cases = {"incident:%d" % c["id"]: c for c in store.all("SELECT * FROM cases WHERE 'incident:' || id IN (%s)" % marks, *[r["matter"] for r in found])}
    devices = {r["id"]: r["name"] for r in store.all("SELECT id, name FROM device WHERE id IN (SELECT device FROM notice WHERE device IS NOT NULL)")} if technical else {}
    for f in found:
        mine, matter = rows.get(f["matter"] if grouped else f["id"]) or [], f["matter"]
        if mine:
            out.append(_matter(store, matter, mine, cases.get(matter), matter in going, grouped, technical, names, devices, off.get(matter), now))
    _tickets(app, store, who, out)
    return out


def _role(n, case):
    """What an entry says about its matter: the first cause, what failed with it, or the end."""
    if n["kind"] == "recovered":
        return "end"
    if not case or n["kind"] not in ("outage", "slow"):
        return ""
    tag = n["tag"] or ""
    if not tag.startswith(("down:", "slow:", "site:")):
        return ""
    key = tag.split(":", 2)[2].rpartition(":")[0] if tag.startswith("site:") else tag.partition(":")[2]
    return "cause" if key == case["root"] else "symptom"


def _matter(store, matter, rows, case, going, grouped, technical, names, devices, until, now):
    new, bad = rows[0], [n for n in rows if n["kind"] != "recovered"] or rows
    cause = next((n for n in reversed(bad) if _role(n, case) == "cause"), None)
    main = cause or (bad[0] if grouped else new)
    known = bool(case) or matter.startswith(("slow:", "warning:"))
    title = plain("down", case["part"], case["name"])[0] if case and grouped else main["title"]
    if case and case["site"] and grouped:
        title = "%s: %s" % (names.get(case["site"]) or "Another location", title)
    out = {"matter": matter, "kind": main["kind"], "severity": min((n["severity"] for n in bad), key=RANK.get) if grouped else new["severity"], "title": title, "text": main["body"], "detail": main["detail"] if technical else None,
           "time": min(n["time"] for n in rows), "last": new["last"], "count": sum(n["count"] for n in rows if n["kind"] != "recovered") or new["count"], "read": all(n["read"] for n in rows), "open": going if known else None, "site_name": names.get(new["site"]), "link": main["link"],
           "until": until, "ids": [n["id"] for n in rows][:500], "acked": min((n["acked"] for n in bad if n["acked"]), default=None) if all(n["acked"] for n in bad if n["severity"] != "healthy") else None,
           "entries": [dict({k: n[k] for k in ("id", "time", "last", "count", "kind", "severity", "title", "body")}, read=bool(n["read"]), role=_role(n, case), **({"detail": n["detail"]} if technical else {})) for n in rows[:SHOWN]], "more": max(0, len(rows) - SHOWN), "tickets": [], "symptoms": [], "incident": None, "device": None}
    if technical:
        out["acked_by"] = next((n["acked_by"] for n in rows if n["acked_by"]), None)
    if case:
        parts = {}
        for p in incidents.parts_of(store, case):
            if p.get("key") != case["root"] and p["name"] != case["name"]:
                parts[p.get("key") or p["name"]] = {"name": p["name"], "kind": p.get("kind") or "down", "over": bool(p.get("end"))}
        out.update(incident={"id": case["id"], "link": "#/incidents/%d" % case["id"], "start": case["start"], "end": case["end"]}, symptoms=list(parts.values())[:20], symptoms_total=len(parts))
        if grouped and case["acked"]:
            out["acked"] = case["acked"]
            if technical:
                out["acked_by"] = case["acked_by"]
    device = next((n["device"] for n in rows if n["device"] in devices), None)
    if device:
        out["device"] = {"id": device, "name": devices[device], "link": "#/devices/%d" % device}
    return out


def _tickets(app, store, who, out):
    """The tickets about these matters, for people who may see tickets."""
    desk = next((x for x in app.links.parts if x.name == "desk"), None)
    if not out or not desk or not desk.on or not allowed(who, "tickets"):
        return
    pairs = {}
    for m in out:
        kind, _, key = m["matter"].partition(":")
        if kind == "incident":
            pairs.setdefault(("case", key), []).append(m)
        elif kind == "warning":
            r = store.one("SELECT id FROM warning WHERE key = ? ORDER BY id DESC LIMIT 1", key)
            if r:
                pairs.setdefault(("warning", str(r["id"])), []).append(m)
        elif m["device"]:
            pairs.setdefault(("device", str(m["device"]["id"])), []).append(m)
    if pairs:
        for t in app.links.db.all("SELECT a.kind, a.ref, t.id, t.number, t.subject, t.closed FROM ticket t JOIN ticket_about a ON a.ticket = t.id WHERE t.state != 'dropped' AND (a.kind, a.ref) IN (VALUES %s) ORDER BY t.id DESC" % ", ".join("(?, ?)" for _ in pairs), *[v for p in pairs for v in p]):
            for m in pairs[t["kind"], t["ref"]]:
                m["tickets"] = (m["tickets"] + [{"id": t["id"], "number": t["number"], "title": t["subject"], "closed": bool(t["closed"]), "link": "#/tickets/%d" % t["id"]}])[:5]


def held(store, names, now):
    """What failed during planned maintenance in the last days. It is no news for anybody, so it is only listed here."""
    where = "FROM cases WHERE planned = 1 AND ifnull(end, ?) > ?" + within(names)
    rows = store.all("SELECT * %s ORDER BY start DESC LIMIT 10" % where, now, now - HELD_DAYS * 86400)
    return {"days": HELD_DAYS, "total": store.one("SELECT count(*) AS n " + where, now, now - HELD_DAYS * 86400)["n"], "rows": [{"title": plain("down", c["part"], c["name"])[0], "start": c["start"], "end": c["end"], "site_name": names.get(c["site"]), "link": "#/incidents/%d" % c["id"]} for c in rows]}


def choices(store, who, names):
    """What the filters offer: locations, and for people who may see devices also rooms and departments."""
    technical = allowed(who, "technical details")
    places = [["site:%d" % k, v] for k, v in names.items()] if len(names) > 1 else []
    column = lambda field: [r["v"] for r in store.all("SELECT %s AS v FROM device WHERE %s != '' AND state = 'known' GROUP BY %s COLLATE NOCASE ORDER BY 1 COLLATE NOCASE LIMIT 300" % ((field,) * 3))] if technical and 0 in names else []
    offices = [r["department"] for r in store.all("SELECT id, department FROM site WHERE department != ''") if r["id"] in names]
    return {"places": places + [["room:" + v, v] for v in column("location")], "departments": sorted(set(column("department")) | set(offices), key=str.lower),
            "devices": store.all("SELECT id, name FROM device WHERE id IN (SELECT device FROM notice) ORDER BY name COLLATE NOCASE") if technical else []}


# --- what people do -------------------------------------------------------------------------------------------------

def mark(store, who, names, body):
    """Read or unread, for whole matters."""
    if set(body) - {"matters", "read"} or not isinstance(body.get("read", True), bool) or not isinstance(body["matters"], list) or not 0 < len(body["matters"]) <= 100:
        raise UserError("bad request")
    ids = [i for m in body["matters"] for i in _ids(store, who, names, m)]
    read = body.get("read", True)
    store.write(*[("INSERT OR IGNORE INTO notice_read (notice, user) VALUES (?, ?)" if read else "DELETE FROM notice_read WHERE notice = ? AND user = ?", (i, who["name"])) for i in ids])


def acknowledge(store, who, names, matter, now):
    """Somebody takes care of a matter: of all that belongs to it, and of its incident."""
    ids = _ids(store, who, names, matter)
    marks = ",".join("?" * len(ids))
    first = store.one("SELECT id FROM notice WHERE id IN (%s) ORDER BY kind = 'outage' DESC, id LIMIT 1" % marks, *ids)["id"]
    notices.acknowledge(store, who["name"], first, now, names)
    store.write(("UPDATE notice SET acked = ifnull(acked, ?), acked_by = ifnull(acked_by, ?) WHERE id IN (%s)" % marks, (now, who["name"], *ids)))
    mark(store, who, names, {"matters": [matter]})
