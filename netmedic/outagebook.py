"""Outages as people work with them: the overview, the page of one, what somebody does about it, and its course from beginning to end.

outages.py decides what belongs together. Here nothing is decided: people assign, correct, close and open again, and everything
that they do is written into the course of the incident.
"""
import csv
import io
import re

from . import incidents, journal, permissions, reports, trail, unify, virtout
from .core import UserError
from .outages import KIND, RANK, SEVERITIES, many, titles, words_of

VIEWS = [("active", "Going on now"), ("recent", "Over in the last 7 days"), ("all", "All")]
WINDOWS = [(900, "15 minutes"), (3600, "1 hour"), (21600, "6 hours"), (86400, "24 hours")]
PAGE, RECENT = 50, 7 * 86400
SORTS = {"start": "c.start", "name": "c.name COLLATE NOCASE", "severity": "CASE o.severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 WHEN 'low' THEN 3 ELSE 4 END", "total": "ifnull(o.total, 0)", "assignee": "o.assignee IS NULL, o.assignee COLLATE NOCASE", "duration": "ifnull(c.end, 9e12) - c.start"}
ACTS = ("assign", "severity", "reopen", "apart", "into")


def people(app):
    """Who can be given an incident: everybody whose account may work on them."""
    out = [permissions.MAIN]
    for a in app.accounts.list():
        p = permissions.person(a["name"], a["role"], app.access.roles, a.get("sites")) if not a.get("blocked") else None
        if p and permissions.allowed(p, "incidents"):
            out.append(a["name"])
    return sorted(set(out), key=str.lower)


# --- what somebody does ------------------------------------------------------------------------------------------------

def act(app, cid, who, body, now):
    """One thing that somebody does about an incident."""
    store, name = app.monitor.store, who["name"]
    if not isinstance(body, dict) or len(body) != 1:
        raise UserError("bad request")
    key, v = next(iter(body.items()))
    c = store.one("SELECT * FROM cases WHERE id = ?", cid)
    if key not in ACTS:
        was = c["acked"]
        incidents.change(store, cid, name, body, now)
        if key == "acknowledge" and not was:
            incidents.event(store, cid, now, "acknowledged", "Takes care of it.", name)
        elif key == "resolution":
            incidents.event(store, cid, now, "resolved", "Entered the solution.", name)
        return
    note = lambda **what: store.write(("INSERT OR IGNORE INTO outage (cid, updated) VALUES (?, 0)", (cid,)), ("UPDATE outage SET %s WHERE cid = ?" % ", ".join(k + " = ?" for k in what), list(what.values()) + [cid]))
    if key == "assign":
        if v is not None and v not in people(app) and v != name:
            raise UserError("choose somebody who may work on incidents")
        note(assignee=v, assigned=now if v else None)
        incidents.event(store, cid, now, "assigned", "Given to %s." % v if v else "Nobody has it any more.", name)
    elif key == "severity":
        if v not in RANK:
            raise UserError("bad request")
        note(severity=v, severity_by=name)
        incidents.event(store, cid, now, "severity", "How bad it is: %s." % dict(SEVERITIES)[v].lower(), name)
    elif key == "reopen":
        if v is not True or not c["resolved"]:
            raise UserError("only an incident with a solution can be opened again")
        store.write(("INSERT INTO case_note (cid, time, author, text) VALUES (?, ?, ?, ?)", (cid, now, name, "The solution was, before it was opened again: %s" % (c["resolution"] or "")[:1900])), ("UPDATE cases SET resolved = NULL, resolved_by = NULL, resolution = NULL WHERE id = ?", (cid,)))
        incidents.event(store, cid, now, "reopened", "Opened it again. The solution before is among the notes.", name)
    elif c["site"]:
        raise UserError("this can only be changed at the location itself")
    else:
        _regroup(app, c, name, key, v, now)


def _regroup(app, c, name, key, v, now):
    """Put failures into an incident of their own, or a whole incident into another one. Nothing puts them together again by itself."""
    store, m = app.monitor.store, app.monitor
    with m.lock:
        mine = [t for t in m.targets.values() if t.down and t.down.get("cid") == c["id"]]
        if key == "apart":
            if not isinstance(v, list) or not v or not all(isinstance(k, str) for k in v):
                raise UserError("bad request")
            chosen = [t for t in mine if t.key in v]
            if len(chosen) != len(set(v)):
                raise UserError("one of these works again by now; look at the page again")
            if len(chosen) == len(mine) and len(store.parts(c["id"])) == len(mine):
                raise UserError("something must be left in this incident")
            incidents.split(store, [t.down for t in chosen], min(chosen, key=lambda t: t.down["start"]), now, "%s was taken out by hand." % ", ".join(t.name for t in chosen[:10]), name)
            into = None
        else:
            other = store.one("SELECT * FROM cases WHERE id = ? AND site = 0 AND end IS NULL", v) if isinstance(v, int) and not isinstance(v, bool) else None
            lead = min((t for t in m.targets.values() if other and t.down and t.down.get("cid") == other["id"]), key=lambda t: t.down["start"], default=None)
            if not lead or v == c["id"] or not mine:
                raise UserError("choose another incident that is still going on")
            chosen, into = mine, v
            for t in mine:
                incidents.join(store, t.down, lead.down, "%s was put here by hand by %s." % (t.name, name))
        for t in chosen:
            store.write(("INSERT OR REPLACE INTO outage_hand VALUES (?, ?, ?, ?)", (t.down["id"], into, name, now)), ("UPDATE incident SET cause = NULL WHERE id = ?", (t.down["id"],)))
            t.down["cause"] = None
        if m.mind:
            m.mind.looked, m.mind.next = {}, 0.0


# --- one incident ---------------------------------------------------------------------------------------------------------

def detail(app, who, d, now):
    """What the page of an incident shows besides the plain facts. d: from incidents.load(), it gets more."""
    store, cid = app.monitor.store, d["id"]
    o = store.one("SELECT * FROM outage WHERE cid = ?", cid)
    c = store.one("SELECT * FROM cases WHERE id = ?", cid)
    if o and not d["site"]:
        d["title"], d["meaning"] = titles(c, o)
    technical, may = permissions.allowed(who, "technical details"), permissions.allowed(who, "incidents")
    if not may:
        return d
    x = {"severity": o and o["severity"], "severity_by": o and o["severity_by"], "assignee": o and o["assignee"], "assigned": o and o["assigned"], "flaps": o["flaps"] if o else 0, "level": o["level"] if o else 0, "after": o and o["after"], "severities": SEVERITIES, "people": people(app), "detected": o and o["detected"], "here": not d["site"]}
    if o and o["data"] and technical and not d["site"]:
        data = unify.stored_json(o["data"])
        x.update(root=o["suspect"], root_name=o["root_name"], root_kind=KIND.get(o["root_kind"], "device"), confirmed=bool(o["confirmed"]), confidence=o["confidence"], sure=words_of(o["confidence"], o["confirmed"]), reasons=data["reasons"], steps=data["steps"], total=o["total"], affected=[dict(a, kind_text=KIND.get(a["kind"], "device")) for a in data["affected"]],
                 places=[p for p in o["places"].split("|") if p], departments=[p for p in o["departments"].split("|") if p], services=[a["name"] for a in data["affected"] if a["kind"] == "business"], tree=tree(app.depends.now(), o["suspect"], data["affected"], c["end"] is None), device=int(o["suspect"][7:]) if re.match(r"^device:\d+$", o["suspect"] or "") else None)
    x["open"] = [{"id": r["id"], "title": titles(r, r)[0]} for r in store.all("SELECT c.id, c.root, c.name, c.part, o.suspect, o.root_name, o.confirmed, o.total FROM cases c LEFT JOIN outage o ON o.cid = c.id WHERE c.site = 0 AND c.end IS NULL AND c.id != ? ORDER BY c.start DESC LIMIT 100", cid)] if not d["site"] and c["end"] is None else []
    if technical and x.get("root", "") and str(x["root"]).startswith("device:"):
        one = store.one("SELECT address, ip FROM device WHERE id = ?", int(x["root"][7:]))
        x["address"] = one and (one["address"] or one["ip"]) or None
    x["down"] = [t.key for t in list(app.monitor.targets.values()) if t.down and t.down.get("cid") == cid]
    x["course"] = course(app, c, o, now, technical)
    x["windows"] = WINDOWS
    if technical and not d["site"] and permissions.allowed(who, "devices"):
        try:
            x["virtual"] = virtout.about(app, d, x.get("root") or c["root"], x.get("affected") or [], now)
        except Exception:                                  # what the clusters say is an addition; the incident is shown without it
            journal.trouble("the clusters of an incident")
    d["outage"] = x
    return d


def tree(g, root, affected, live):
    """What the cause hangs on, and what hangs on it: [the way up], and a tree downwards."""
    if not g or root not in g.nodes:
        return None
    state = {a["id"]: a["state"] for a in affected}
    me = lambda k: dict(brief(g, k), state="cause" if k == root else state.get(k, "works"))
    up, k = [], root
    while len(up) < 8:
        ps = [p for p in g.parents(k) if p["parent"] not in [u["id"] for u in up] and p["parent"] != root]
        if not ps:
            break
        up.append(dict(me(ps[0]["parent"]), way=ps[0]["way"], others=[g.nodes[p["parent"]]["name"] for p in ps[1:]][:3]))
        k = ps[0]["parent"]
    lost, seen, left = g.lost((root,)), {root}, [250]
    # the shortest way from the cause decides under what something is shown
    parent, layer = {}, [root]
    while layer:
        after = []
        for a in layer:
            for b in sorted(g.children(a), key=lambda x: g.nodes[x]["name"].lower()):
                if b in lost and b not in seen:
                    seen.add(b)
                    parent.setdefault(a, []).append(b)
                    after.append(b)
        layer = after

    def branch(k, depth):
        kids, out = parent.get(k, []), []
        for b in kids:
            if left[0] <= 0 or depth >= 6:
                break
            left[0] -= 1
            out.append(branch(b, depth + 1))
        return dict(me(k), children=out, more=len(kids) - len(out))
    return {"up": up[::-1], "down": branch(root, 0), "live": live}


def brief(g, k):
    n = g.nodes[k]
    return {"id": k, "name": n["name"], "kind": n["kind"], "kind_text": KIND.get(n["kind"], "device"), "location": n["location"]}


def course(app, c, o, now, technical):
    """Everything that has happened, from the first failure to the end, the oldest first."""
    store, out = app.monitor.store, []
    add = lambda time, kind, text, who="", link=None: out.append({"time": time, "kind": kind, "text": text, "who": who or "", "link": link})
    events = store.all("SELECT * FROM case_event WHERE cid = ? ORDER BY time, id LIMIT 1000", c["id"])
    kinds = {e["kind"] for e in events}
    parts = [p for p in incidents.parts_of(store, c) if p["kind"] == "down"]
    add(c["start"], "began", "The first test failed%s." % (": %s" % min(parts, key=lambda p: p["start"])["name"] if parts else ""))
    for e in events:
        add(e["time"], e["kind"], e["text"], e["who"])
    if c["acked"] and "acknowledged" not in kinds:
        add(c["acked"], "acknowledged", "Takes care of it.", c["acked_by"])
    if c["resolved"] and "resolved" not in kinds:
        add(c["resolved"], "resolved", "Entered the solution.", c["resolved_by"])
    if c["end"] and "recovered" not in kinds:
        add(c["end"], "recovered", "Everything that belongs to it works again.")
    ended = [p for p in parts if p["end"]]
    if len(parts) > 1:
        for p in ended[:100]:
            add(p["end"], "works", "%s works again." % p["name"])
    for n in store.all("SELECT * FROM case_note WHERE cid = ? ORDER BY id", c["id"]):
        add(n["time"], "note", n["text"], n["author"])
    links = app.links
    if links.used() and technical:
        for t in links.db.all("SELECT l.*, t.number, t.id AS tid FROM ticket_log l JOIN ticket t ON t.id = l.ticket WHERE l.ticket IN (SELECT ticket FROM ticket_about WHERE kind = 'case' AND ref = ?) ORDER BY l.id LIMIT 200", str(c["id"])):
            add(t["time"], "ticket", "Ticket %s: %s. %s" % (t["number"] or "", t["action"], (t["text"] or "")[:300]), t["who"])
    if technical and not c["site"]:
        for r in trail.around(app, c, o, 3600, now)["rows"]:
            if r["rank"] <= 3:
                add(r["time"], "change", trail.sentence(r) + (" (%s)" % r["source_text"]), r["who"], "#/changes/history?q=" + r["name"])
    out.sort(key=lambda e: e["time"])
    return out


def changes(app, cid, before, now):
    """What was changed before and during an incident."""
    store = app.monitor.store
    c, o = store.one("SELECT * FROM cases WHERE id = ?", cid), store.one("SELECT * FROM outage WHERE cid = ?", cid)
    if c["site"]:
        return {"rows": [], "total": 0, "from": c["start"] - before, "to": c["end"] or now, "begun": None, "elsewhere": True}
    return trail.around(app, c, o, before, now)


def report(d, app, now):
    """More sections for the report of an incident. d: from detail()."""
    x, out = d.get("outage"), []
    if not x:
        return out
    if x.get("root_name"):
        rows = [["Cause", "%s (%s)" % (x["root_name"], x["root_kind"])], ["How sure", "%s, %d %%" % (x["sure"], x["confidence"])], ["How bad", dict(SEVERITIES).get(x["severity"], "-")], ["Given to", x["assignee"] or "nobody"], ["Depends on it", many(x["total"], "part")]]
        rows += [[k, ", ".join(v[:20])] for k, v in (("Services for people", x["services"]), ("Locations", x["places"]), ("Departments", x["departments"])) if v]
        out.append({"type": "pairs", "title": "Confirmed cause" if x["confirmed"] else "Suspected cause, not confirmed", "rows": rows})
        out.append({"type": "table", "title": "Reasons", "headers": ["Reason", "Speaks"], "rows": [[r["text"], "for it" if r["for"] else "against it" if r["for"] is False else "neither for nor against"] for r in x["reasons"]]})
        if x["affected"]:
            say = {"silent": "Does not answer", "answers": "Answers", "expected": "Not tested, but it depends on it"}
            out.append({"type": "table", "title": "What depends on it" + (" (the first 100 of %d)" % len(x["affected"]) if len(x["affected"]) > 100 else ""), "headers": ["Name", "Kind", "Location", "Department", "State"], "rows": [[a["name"], a["kind_text"], a["location"] or "-", a["department"] or "-", say[a["state"]]] for a in x["affected"][:100]]})
    out.append({"type": "table", "title": "Course", "headers": ["When", "What", "Who"], "rows": [[reports.when(e["time"]), e["text"], e["who"] or "-"] for e in x["course"][:200]]})
    return out


# --- the overview -------------------------------------------------------------------------------------------------------------

def _where(names, f, now):
    where, values = [incidents.within(names, "c."), "c.planned = %d" % int(f.get("view") == "planned")], []
    view = f.get("view") or "active"
    if view not in [v for v, _ in VIEWS] + ["planned"] or len(f.get("q") or "") > 200:
        raise UserError("bad request")
    where += {"active": ["c.end IS NULL"], "recent": ["c.end >= %r" % (now - RECENT)]}.get(view, [])
    for w in (f.get("q") or "").split()[:8]:
        like = "%" + w.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        cols = ["c.name", "o.root_name", "o.places", "o.departments", "o.assignee", "c.resolution", "c.parts"]
        more = ["c.id = %d" % int(w.lstrip("#"))] if w.lstrip("#").isdigit() and len(w) < 12 else []
        sites = [s for s, n in names.items() if n and w.lower() in n.lower()]
        more += ["c.site IN (%s)" % ",".join(map(str, sites))] * bool(sites)
        where.append("(" + " OR ".join(["%s LIKE ? ESCAPE '\\'" % x for x in cols] + ["c.id IN (SELECT i.cid FROM incident i JOIN target t ON t.id = i.target WHERE t.name LIKE ? ESCAPE '\\')", "c.id IN (SELECT cid FROM case_note WHERE text LIKE ? ESCAPE '\\')"] + more) + ")")
        values += [like] * (len(cols) + 2)
    like = lambda v: "%|" + v.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "|%"
    if f.get("location"):
        sites = [s for s, n in names.items() if s and n == f["location"]]
        where.append("(o.places LIKE ? ESCAPE '\\'%s)" % (" OR c.site IN (%s)" % ",".join(map(str, sites)) if sites else ""))
        values.append(like(f["location"]))
    for k, col in (("department", "departments"), ("category", "kinds")):
        if f.get(k):
            where.append("o.%s LIKE ? ESCAPE '\\'" % col)
            values.append(like(f[k]))
    if f.get("severity"):
        if f["severity"] not in RANK:
            raise UserError("bad request")
        where.append("o.severity = ?")
        values.append(f["severity"])
    if f.get("assignee"):
        where.append("o.assignee IS NULL" if f["assignee"] == "-" else "o.assignee = ?")
        values += [] if f["assignee"] == "-" else [f["assignee"]]
    if f.get("start"):
        where.append("ifnull(c.end, %r) >= ?" % now)
        values.append(f["start"])
    if f.get("end"):
        where.append("c.start <= ?")
        values.append(f["end"])
    return " AND ".join(where), values


def rows(app, names, f, now, page=0, size=PAGE):
    """(how many fit, one page of them)."""
    store = app.monitor.store
    cond, values = _where(names, f, now)
    sort = f.get("sort") or "-start"
    if sort.lstrip("-") not in SORTS:
        raise UserError("bad request")
    base = " FROM cases c LEFT JOIN outage o ON o.cid = c.id WHERE " + cond
    total = store.one("SELECT count(*) AS n" + base, *values)["n"]
    found = store.all("SELECT c.id, c.site, c.root, c.name, c.part, c.start, c.end, c.cut, c.planned, c.acked, c.resolved, o.suspect, o.root_name, o.root_kind, o.confirmed, o.confidence, o.severity, o.assignee, o.flaps, o.total, o.places, o.departments%s ORDER BY %s %s, c.id DESC LIMIT %d OFFSET %d" % (base, SORTS[sort.lstrip("-")], "DESC" if sort.startswith("-") else "", size, page * size), *values)
    tickets = {}
    if app.links.used() and found:
        for t in app.links.db.all("SELECT a.ref, t.id, t.number, t.url, t.closed, t.state FROM ticket_about a JOIN ticket t ON t.id = a.ticket WHERE a.kind = 'case' AND t.state NOT IN ('dropped', 'withdrawn') AND a.ref IN (%s)" % ",".join("'%d'" % r["id"] for r in found)):
            tickets.setdefault(int(t["ref"]), []).append({"id": t["id"], "number": t["number"], "link": t["url"] or "", "closed": bool(t["closed"])})
    out = []
    for r in found:
        title, _ = titles(r, r)
        places = [p for p in (r["places"] or "").split("|") if p] or [names[r["site"]]] * bool(r["site"] and names.get(r["site"]))
        out.append({"id": r["id"], "site": r["site"], "title": title, "start": r["start"], "end": r["end"], "cut": bool(r["cut"]), "state": incidents.state(r), "acked": r["acked"], "cause": r["root_name"] or r["name"], "confirmed": bool(r["confirmed"]) or not r["root_name"], "confidence": r["confidence"], "sure": words_of(r["confidence"] or 0, r["confirmed"]) if r["root_name"] else "",
                    "severity": r["severity"], "assignee": r["assignee"], "flaps": r["flaps"] or 0, "total": r["total"] or 0, "places": places, "departments": [p for p in (r["departments"] or "").split("|") if p], "tickets": tickets.get(r["id"], [])})
    return total, out


def export(found, now):
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Number", "What", "Cause", "Confirmed", "Confidence (%)", "Severity", "Began", "Ended", "Seconds", "Parts affected", "Locations", "Departments", "Technician", "Tickets", "State"])
    for r in found:
        w.writerow([trail.safe_cell(x) for x in (r["id"], r["title"], r["cause"], "yes" if r["confirmed"] else "no", r["confidence"] or "", r["severity"] or "", reports.when(r["start"]), reports.when(r["end"]) if r["end"] else "", round((r["end"] or now) - r["start"]), r["total"], ", ".join(r["places"]), ", ".join(r["departments"]), r["assignee"] or "", ", ".join(str(t["number"]) for t in r["tickets"] if t["number"]), r["state"])])
    return out.getvalue()


def middle(store, names, since, now, extra="", *values):
    """Mean times in seconds of the unplanned incidents that began since then: until it was noticed, acknowledged, and over."""
    r = store.one("SELECT count(*) AS n, count(c.end) AS ended, avg(CASE WHEN o.detected >= c.start THEN o.detected - c.start END) AS detect, avg(CASE WHEN c.acked >= c.start THEN c.acked - c.start END) AS react, avg(CASE WHEN c.cut = 0 THEN c.end - c.start END) AS recover, sum(ifnull(c.end, ?) - c.start) AS seconds "
                  "FROM cases c LEFT JOIN outage o ON o.cid = c.id WHERE c.planned = 0 AND c.start >= ? AND c.start < ? AND %s%s" % (incidents.within(names, "c."), extra), now, since, now, *values)
    return r


def overview(app, who, names, f, page, now):
    """The page Outages."""
    store = app.monitor.store
    total, found = rows(app, names, f, now, page)
    live = store.all("SELECT c.id, o.severity, o.total, o.places, c.acked, c.site FROM cases c LEFT JOIN outage o ON o.cid = c.id WHERE c.end IS NULL AND c.planned = 0 AND " + incidents.within(names, "c."))
    places = {p for r in live for p in (r["places"] or "").split("|") if p} | {names[r["site"]] for r in live if r["site"] and names.get(r["site"])}
    known = store.all("SELECT DISTINCT places, departments, kinds FROM outage")
    split = lambda key: sorted({p for r in known for p in r[key].split("|") if p}, key=str.lower)
    here = who.get("sites") is None or 0 in who["sites"]
    return {"now": now, "watching": app.monitor.on, "total": total, "page": page, "pages": (total + PAGE - 1) // PAGE, "rows": found, "views": VIEWS, "severities": SEVERITIES, "people": people(app),
            "locations": sorted(set(split("places") if here else []) | {n for s, n in names.items() if s and n}, key=str.lower), "departments": split("departments") if here else [], "categories": [[k, KIND.get(k, k)] for k in (split("kinds") if here else [])],
            "sum": {"active": len(live), "critical": sum(1 for r in live if r["severity"] == "critical"), "new": sum(1 for r in live if not r["acked"]), "affected": sum(r["total"] or 0 for r in live), "places": len(places),
                    "recent": store.one("SELECT count(*) AS n FROM cases c WHERE c.planned = 0 AND c.end >= ? AND " + incidents.within(names, "c."), now - RECENT)["n"], **{k: v for k, v in middle(store, names, now - 30 * 86400, now).items() if k in ("detect", "react", "recover")}}}


def touched(app, c):
    """The parts of the map that an incident touches: (the cause, all of them, what is stored about it). For topology.py."""
    o = app.monitor.store.one("SELECT suspect, root_name, confirmed, confidence, total, data FROM outage WHERE cid = ?", c["id"])
    if not o or not o["data"]:
        return None, set(), o
    return o["suspect"], {o["suspect"]} | {a["id"] for a in unify.stored_json(o["data"]).get("affected", []) if a["state"] != "answers"}, o
