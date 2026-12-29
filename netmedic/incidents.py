"""Incidents: what belongs together of the interruptions that the monitoring found, and what people did about it.

An incident begins with a confirmed outage. What hangs on the failed part joins it, and so does the same part when it
fails again within ten minutes. It recovers by itself; people can acknowledge it, write notes and say what the solution was.
Incidents of other locations arrive with their reports and are kept in the same table.
"""
import json
import time

from . import localtime, reports, results, settings
from .core import VERSION, UserError
from .parts import VIRTUAL, plain
from .privacy import safe_note
from .store import stored

AGAIN, OFTEN, OFTEN_DAYS = 600, 3, 30                  # the same incident goes on; how many in how many days count as recurring
PAGE = 50
STATES = [("open", "Still going on"), ("new", "Not acknowledged"), ("recovered", "Recovered"), ("resolved", "Resolved")]


# --- what the monitoring does --------------------------------------------------------------------------------

def event(store, cid, now, kind, text, who=""):
    """One line in the course of an incident."""
    store.write(("INSERT INTO case_event (cid, time, kind, who, text) VALUES (?, ?, ?, ?, ?)", (cid, now, kind, who, safe_note(text)[:1000])))


def begin(store, problem, target, again=AGAIN):
    """Put a new outage into an incident: the one that this part had a moment ago, or a new one."""
    start = problem["start"]
    old = store.one("SELECT * FROM cases WHERE site = 0 AND root = ? AND planned = ? AND (end IS NULL OR end >= ?) ORDER BY id DESC LIMIT 1", target.key, problem["planned"], start - again)
    if old:
        cid = old["id"]
        store.write(("UPDATE cases SET end = NULL, cut = 0, resolved = NULL, resolved_by = NULL WHERE id = ?", (cid,)), ("UPDATE incident SET cid = ? WHERE id = ?", (cid, problem["id"])))
    else:
        cid = store.write(("INSERT INTO cases (root, name, part, start, planned) VALUES (?, ?, ?, ?, ?)", (target.key, target.name, stored(target.kind), start, problem["planned"])))
        store.write(("UPDATE incident SET cid = ? WHERE id = ?", (cid, problem["id"])))
    problem["cid"] = cid
    store.write(("INSERT INTO outage (cid, detected, updated) VALUES (?, ?, 0) ON CONFLICT (cid) DO UPDATE SET updated = 0, detected = ifnull(detected, excluded.detected)", (cid, problem["seen"])))
    event(store, cid, problem["seen"], "detected", "%s %s after several tests. The first one failed at %s." % (target.name, "failed again. That is certain" if old else "does not answer. That is certain", reports.when(start)))


def split(store, problems, target, now, text, who=""):
    """These outages become an incident of their own."""
    start, old = min(p["start"] for p in problems), {p["cid"] for p in problems}
    cid = store.write(("INSERT INTO cases (root, name, part, start, planned) VALUES (?, ?, ?, ?, ?)", (target.key, target.name, stored(target.kind), start, max(p["planned"] for p in problems))))
    store.write(*[("UPDATE incident SET cid = ? WHERE id = ?", (cid, p["id"])) for p in problems])
    for p in problems:
        p["cid"] = cid
    store.write(("INSERT INTO outage (cid, detected, updated) VALUES (?, ?, 0)", (cid, now)))
    for o in sorted(x for x in old if x):
        event(store, o, now, "split", "%s It is incident %d now." % (text, cid), who)
        settle(store, o)
    event(store, cid, now, "split", "%s Before, it belonged to incident %s." % (text, ", ".join(map(str, sorted(x for x in old if x)))), who)
    return cid


def join(store, problem, cause, text=""):
    """This outage was caused by another one: they are one incident."""
    old, new = problem.get("cid"), cause.get("cid")
    if not new or old == new:
        return
    store.write(("UPDATE incident SET cid = ? WHERE id = ?", (new, problem["id"])), ("UPDATE cases SET start = min(start, ?), end = NULL WHERE id = ?", (problem["start"], new)))
    problem["cid"] = new
    names = {r["id"]: r["name"] for r in store.all("SELECT i.id, t.name FROM incident i JOIN target t ON t.id = i.target WHERE i.id IN (?, ?)", problem["id"], cause["id"])}
    event(store, new, max(problem["seen"], cause["seen"]), "joined", text or "%s belongs to it, because it depends on %s." % (names.get(problem["id"]), names.get(cause["id"])))
    if old and not store.one("SELECT 1 AS x FROM incident WHERE cid = ?", old):
        store.write(("UPDATE case_note SET cid = ? WHERE cid = ?", (new, old)), ("UPDATE cases SET acked = ifnull(acked, (SELECT acked FROM cases WHERE id = ?)), acked_by = ifnull(acked_by, (SELECT acked_by FROM cases WHERE id = ?)) WHERE id = ?", (old, old, new)),
                    ("UPDATE notice SET link = ? WHERE link = ?", ("#/incidents/%d" % new, "#/incidents/%d" % old)), ("DELETE FROM case_event WHERE cid = ? AND kind = 'detected'", (old,)), ("UPDATE case_event SET cid = ? WHERE cid = ?", (new, old)),
                    ("UPDATE outage SET assignee = ifnull(assignee, (SELECT assignee FROM outage WHERE cid = ?)), assigned = ifnull(assigned, (SELECT assigned FROM outage WHERE cid = ?)), detected = min(detected, ifnull((SELECT detected FROM outage WHERE cid = ?), detected)), updated = 0 WHERE cid = ?", (old, old, old, new)), ("DELETE FROM outage WHERE cid = ?", (old,)), ("DELETE FROM cases WHERE id = ?", (old,)))
    elif old:
        settle(store, old)


def settle(store, cid):
    """An incident is over when nothing of it is down any more."""
    if not cid or store.one("SELECT 1 AS x FROM incident WHERE cid = ? AND end IS NULL", cid):
        return
    last = store.one("SELECT max(end) AS end, max(cut) AS cut FROM incident WHERE cid = ?", cid)
    if last["end"]:
        store.write(("UPDATE cases SET end = ?, cut = ? WHERE id = ?", (last["end"], last["cut"], cid)))
        event(store, cid, last["end"], "recovered", "Nobody has seen when it ended." if last["cut"] else "Everything that belongs to it works again.")


# --- what people do ---------------------------------------------------------------------------------------------

def _text(value, what, limit=2000):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise UserError("%s must be text of at most %d characters" % (what, limit))
    return safe_note("".join(c for c in value if c >= " " or c == "\n").strip())


def _case(store, cid):
    c = store.one("SELECT * FROM cases WHERE id = ?", cid)
    if not c:
        raise UserError("that incident no longer exists")
    return c


def change(store, cid, who, request, now=None):
    """Acknowledge an incident, add a note, or enter the solution."""
    now, c = now or time.time(), _case(store, cid)
    if not isinstance(request, dict) or len(request) != 1 or set(request) - {"acknowledge", "note", "resolution"}:
        raise UserError("bad request")
    if "acknowledge" in request:
        if request["acknowledge"] is not True:
            raise UserError("bad request")
        if not c["acked"]:
            store.write(("UPDATE cases SET acked = ?, acked_by = ? WHERE id = ?", (now, who, cid)))
        store.write(("UPDATE notice SET acked = ?, acked_by = ? WHERE link = ? AND kind = 'outage' AND acked IS NULL", (now, who, "#/incidents/%d" % cid)))
    elif "note" in request:
        store.write(("INSERT INTO case_note (cid, time, author, text) VALUES (?, ?, ?, ?)", (cid, now, who, _text(request["note"], "the note"))))
    else:
        text = _text(request["resolution"], "the solution")
        if c["end"] is None:
            raise UserError("The problem is still there. Write a note now, and the solution once it is over.")
        store.write(("UPDATE cases SET resolution = ?, resolved = ?, resolved_by = ?, acked = ifnull(acked, ?), acked_by = ifnull(acked_by, ?) WHERE id = ?", (text, now, who, now, who, cid)))


def delete_note(store, cid, note):
    if not store.one("SELECT 1 AS x FROM case_note WHERE id = ? AND cid = ?", note, cid):
        raise UserError("that note no longer exists")
    store.write(("DELETE FROM case_note WHERE id = ?", (note,)))


# --- what the pages show -------------------------------------------------------------------------------------------

def within(names, c=""):
    """The part of a query that leaves only incidents of the locations in names. That a location does not report is recorded here, but belongs to that location."""
    only = getattr(names, "only", None)
    return "1" if only is None else "CASE WHEN {0}part = 'site' THEN CAST(substr({0}root, 6) AS INTEGER) ELSE {0}site END IN ({1})".format(c, only)


def visible(store, cid, names):
    """Raises an error for an incident of a location that this person may not see, the same as for one that does not exist."""
    if not store.one("SELECT 1 AS x FROM cases WHERE id = ? AND " + within(names), cid):
        raise UserError("that incident does not exist")


def state(c):
    return "open" if c["end"] is None else "resolved" if c["resolved"] else "recovered"


def parts_of(store, c):
    """What belonged to it. Those of other locations and old ones are stored with the incident."""
    if c["parts"]:
        try:
            return json.loads(c["parts"])
        except ValueError:
            return []
    return store.parts(c["id"])


def before(store, c):
    """How often the same part had an incident in the 30 days up to this one, this one included."""
    return store.one("SELECT count(*) AS n FROM cases WHERE site = ? AND root = ? AND planned = 0 AND start > ? AND start <= ?", c["site"], c["root"], c["start"] - OFTEN_DAYS * 86400, c["start"])["n"]


def elsewhere(store, c, now, names=None):
    """Other locations where the same kind of part was down at the same time. Services are only the same if they have the same name."""
    if c["part"] in ("site", "device", "port") + VIRTUAL or c["planned"] or names is not None and len(names) < 2:          # nothing to compare it with
        return []
    return store.all("SELECT site, name, start, end FROM cases WHERE site != ? AND part = ? AND planned = 0 AND start <= ? AND ifnull(end, ?) >= ?" + (" AND name = ? COLLATE NOCASE" if c["part"] == "service" else "") + " AND " + within(names) + " ORDER BY start",
                     *([c["site"], c["part"], (c["end"] or now) + 120, now, c["start"] - 120] + ([c["name"]] if c["part"] == "service" else [])))


def where_silent(store, c, names, now):
    """When a location did not report: what it recorded itself at that time, once it reports again."""
    if c["part"] != "site":
        return []
    return store.all("SELECT id, name, part, start, end FROM cases WHERE site = ? AND planned = 0 AND start <= ? AND ifnull(end, ?) >= ? ORDER BY start LIMIT 10", int(c["root"][5:]), (c["end"] or now) + 300, now, c["start"] - 300)


def about(store, cases):
    """What show() has to know about several incidents, read together: {incident: {"parts", "repeat", "notes"}}."""
    ids = ",".join(str(int(c["id"])) for c in cases)
    out = {c["id"]: {"parts": [], "repeat": 0, "notes": 0} for c in cases}
    if ids:
        for r in store.all("SELECT i.cid, t.key, t.name, t.kind AS part, i.kind, i.start, i.end, i.detail, i.cut FROM incident i JOIN target t ON t.id = i.target WHERE i.cid IN (%s) ORDER BY i.start, i.id" % ids):
            out[r["cid"]]["parts"].append(r)
        for r in store.all("SELECT c.id, count(*) AS n FROM cases c JOIN cases b ON b.site = c.site AND b.root = c.root AND b.planned = 0 AND b.start > c.start - ? AND b.start <= c.start WHERE c.id IN (%s) GROUP BY c.id" % ids, OFTEN_DAYS * 86400):
            out[r["id"]]["repeat"] = r["n"]
        for r in store.all("SELECT cid, count(*) AS n FROM case_note WHERE cid IN (%s) GROUP BY cid" % ids):
            out[r["cid"]]["notes"] = r["n"]
    return out


def show(store, c, names, technical, now, known=None):
    """One incident for the page. names: {location: name}; known: what about() has read for it, if there are several."""
    head, meaning = plain("down", c["part"], c["name"])
    known = known or about(store, [c])[c["id"]]
    parts = parts_of(store, c) if c["parts"] else known["parts"]
    out = {"id": c["id"], "site": c["site"], "site_name": names.get(c["site"]), "title": head, "meaning": meaning, "name": c["name"], "part": c["part"], "start": c["start"], "end": c["end"], "planned": bool(c["planned"]), "cut": bool(c["cut"]),
           "state": state(c), "acked": c["acked"], "resolved": c["resolved"], "repeat": known["repeat"], "affected": [{k: p.get(k) for k in (("key", "name", "part", "kind", "start", "end", "detail") if technical else ("name", "part", "kind", "start", "end"))} for p in parts],
           "elsewhere": [dict(x, site_name=names.get(x["site"])) for x in elsewhere(store, c, now, names)], "reported": where_silent(store, c, names, now), "notes": known["notes"]}
    r = store.one("SELECT seen FROM site WHERE id = ?", c["site"]) if c["site"] and not c["end"] else None
    if r and r["seen"] and now - r["seen"] > settings.current()["site_late_after"] * 60:
        out["asof"] = r["seen"]                            # whether it is still going on is not known: the location does not report
    if technical:
        out.update(acked_by=c["acked_by"], resolved_by=c["resolved_by"], resolution=c["resolution"])
    return out


def search(store, names, technical, text="", wanted="", site=None, part="", days=None, page=0, now=None):
    """One page of the incidents that fit, the newest first, and how many there are."""
    now, where, values = now or time.time(), [within(names, "c.")], []
    if wanted not in [""] + [s[0] for s in STATES] or len(text) > 200:
        raise UserError("bad request")
    if text.strip():
        for word in text.split()[:8]:
            like = "%" + word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            fields = ["c.name LIKE ? ESCAPE '\\'", "c.id IN (SELECT i.cid FROM incident i JOIN target t ON t.id = i.target WHERE t.name LIKE ? ESCAPE '\\')", "c.parts LIKE ? ESCAPE '\\'"]
            if technical:
                fields += ["c.resolution LIKE ? ESCAPE '\\'", "c.id IN (SELECT cid FROM case_note WHERE text LIKE ? ESCAPE '\\')", "c.id IN (SELECT cid FROM incident WHERE detail LIKE ? ESCAPE '\\')"]
            found = [s for s, n in names.items() if n and word.lower() in n.lower()]
            kinds = [k for k, words in WORDS.items() if any(w.startswith(word.lower()) for w in words.split())]
            fields += ["c.site IN (%s)" % ",".join(map(str, found))] * bool(found) + ["c.part IN (%s)" % ",".join("'%s'" % k for k in kinds)] * bool(kinds) + (["c.id = %d" % int(word.lstrip("#"))] if word.lstrip("#").isdigit() and len(word) < 12 else [])
            where.append("(" + " OR ".join(fields) + ")")
            values += [like] * sum("?" in f for f in fields)
    where += {"open": ["c.end IS NULL"], "new": ["c.acked IS NULL AND c.planned = 0"], "recovered": ["c.end IS NOT NULL AND c.resolved IS NULL"], "resolved": ["c.resolved IS NOT NULL"]}.get(wanted, [])
    if site is not None:
        where.append("c.site = %d" % site)
    if part:
        where.append("c.root = ?")
        values.append(part)
    if days:
        where.append("ifnull(c.end, %r) >= %r" % (now, now - days * 86400.0))
    total = store.one("SELECT count(*) AS n FROM cases c WHERE " + " AND ".join(where), *values)["n"]
    rows = store.all("SELECT c.* FROM cases c WHERE " + " AND ".join(where) + " ORDER BY c.start DESC, c.id DESC LIMIT %d OFFSET %d" % (PAGE, max(0, page) * PAGE), *values)
    known = about(store, rows)
    return {"total": total, "page": max(0, page), "pages": (total + PAGE - 1) // PAGE, "incidents": [show(store, c, names, technical, now, known[c["id"]]) for c in rows]}


WORDS = {"gateway": "router gateway", "internet": "internet connection", "dns": "dns name lookup", "site": "location site", "device": "device", "port": "switch port network uplink", "mdevice": "cisco meraki switch access point appliance", "mwan": "cisco meraki internet uplink wan", "mvpn": "cisco meraki vpn", "vcluster": "proxmox cluster quorum virtualization", "vnode": "proxmox node host virtualization", "vceph": "ceph storage virtualization", "vstore": "storage datastore virtualization", "vguest": "virtual machine vm container guest", "vbackup": "proxmox backup server"}


def recurring(store, names, now):
    """Parts that failed again and again within 30 days, the most frequent first."""
    rows = store.all("SELECT site, root, name, part, count(*) AS n, max(start) AS last, sum(ifnull(end, ?) - start) AS seconds FROM cases WHERE planned = 0 AND start > ? AND " + within(names) + " GROUP BY site, root HAVING n >= ? ORDER BY n DESC, last DESC LIMIT 20", now, now - OFTEN_DAYS * 86400, OFTEN)
    return [dict(r, site_name=names.get(r["site"]), days=OFTEN_DAYS) for r in rows]


def load(store, cid, names, technical, now=None):
    """Everything about one incident."""
    visible(store, cid, names)
    now, c = now or time.time(), _case(store, cid)
    out = show(store, c, names, technical, now)
    out["now"] = now
    out["earlier"] = [dict(x, state=state(x)) for x in store.all("SELECT id, start, end, resolved" + (", resolution" if technical else "") + " FROM cases WHERE site = ? AND root = ? AND id != ? AND start < ? AND planned = 0 ORDER BY start DESC LIMIT 10", c["site"], c["root"], cid, c["start"])]
    out["note_list"] = store.all("SELECT id, time, author, text FROM case_note WHERE cid = ? ORDER BY time, id", cid) if technical else []
    return out


def report(d, technical):
    """One incident as a report that can be printed. d: from load()."""
    lasting = localtime.lasting
    status = results.PROBLEM if d["state"] == "open" else results.HEALTHY if d["state"] == "resolved" else results.ATTENTION
    label = {"open": "Still going on", "recovered": "Over, without a solution entered", "resolved": "Resolved"}[d["state"]]
    rows = [["Incident", "#%d" % d["id"]], ["Location", d["site_name"] or "This installation"], ["Began", reports.when(d["start"])], ["Recovered", (reports.when(d["end"]) if d["end"] else "not yet") + (" (nobody watched when it ended)" if d["cut"] else "")],
            ["Lasted", lasting((d["end"] or d["now"]) - d["start"]) + ("" if d["end"] else " so far")]]
    if d["planned"]:
        rows.append(["Planned", "It happened during maintenance."])
    if d["acked"]:
        rows.append(["Acknowledged", reports.when(d["acked"]) + (" by %s" % d["acked_by"] if technical and d.get("acked_by") else "")])
    sections = [{"type": "pairs", "title": None, "rows": rows}, {"type": "status", "title": "What happened", "status": status, "label": d["title"], "text": "", "more": ("" if d["end"] else d["meaning"] + " ") + label + "."}]
    if technical and d.get("resolution"):
        sections.append({"type": "text", "title": "Solution", "text": "%s\n%s, %s" % (d["resolution"], d["resolved_by"], reports.when(d["resolved"]))})
    sections.append({"type": "table", "title": "What was affected", "headers": ["Part", "Failed", "Worked again", "Down for"] + (["Technical reason"] if technical else []),
                     "rows": [[p["name"], reports.when(p["start"]), reports.when(p["end"]) if p["end"] else "not yet", lasting((p["end"] or d["now"]) - p["start"])] + ([p.get("detail") or "-"] if technical else []) for p in d["affected"]]})
    if d["reported"]:
        sections.append({"type": "table", "title": "What the location recorded itself", "headers": ["Part", "Failed", "Worked again"], "rows": [[x["name"], reports.when(x["start"]), reports.when(x["end"]) if x["end"] else "not yet"] for x in d["reported"]]})
    if d["elsewhere"]:
        sections.append({"type": "table", "title": "At the same time at other locations", "headers": ["Location", "Part", "Failed", "Worked again"], "rows": [[x["site_name"] or "-", x["name"], reports.when(x["start"]), reports.when(x["end"]) if x["end"] else "not yet"] for x in d["elsewhere"]]})
    if d["note_list"]:
        sections.append({"type": "table", "title": "Notes", "headers": ["When", "Who", "Note"], "rows": [[reports.when(n["time"]), n["author"], n["text"]] for n in d["note_list"]]})
    if d["earlier"]:
        sections.append({"type": "table", "title": "Earlier incidents of the same part", "headers": ["Incident", "Began", "Lasted"] + (["Solution"] if technical else []),
                         "rows": [["#%d" % x["id"], reports.when(x["start"]), lasting((x["end"] or d["now"]) - x["start"])] + ([x.get("resolution") or "-"] if technical else []) for x in d["earlier"]]})
    return {"id": "NM-INCIDENT-%d" % d["id"], "kind": "incident", "title": "Incident report", "status": status, "status_text": label, "hidden": False, "version": VERSION, "sections": sections}
