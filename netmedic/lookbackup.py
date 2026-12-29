"""What a backup holds of the look: branding, dashboards, wallboards, the network map, the status page and the notes about devices.

Everything that comes out of a backup goes through the same checks as if somebody entered it now. backup.py does the rest.

A connected screen of a wallboard has a key, like a location has. It is only in a backup with passwords. After another backup,
the screens that are connected now stay connected, as long as their wallboard is still there.
"""
import base64
import binascii
import hashlib
import json
import os
import re
import sqlite3

from . import bell, boards, branding, depends, permissions, statuspage, topology, wallboards, widgets
from .core import UserError
from .dashstore import FILE, Dash, flag, line, words

PARTS = [("branding", "Branding and its pictures"), ("boards", "Dashboards, wallboards and what people chose for themselves"), ("map", "What was entered on the network map"), ("statuspage", "Status page")]
FILES = {"branding": r"look/branding\.json", "boards": r"look/boards\.json", "map": r"look/map\.json", "statuspage": r"look/status\.json"}
REMARKS, HISTORY = "look/remarks.json", "history/" + FILE           # these two belong to the devices and to the history
BOARD = ("id", "owner", "name", "template", "shared", "audience", "locked", "data", "first", "created", "changed", "approved_by")
WALL, SCREEN = ("id", "name", "data", "created", "changed"), ("id", "wall", "mark", "name", "browser", "created", "seen")
NODE, EDGE = ("id", "name", "kind", "site", "department", "text", "target", "who", "time"), ("id", "a", "b", "born_a", "born_b", "label", "speed", "off", "who", "time")
DEPEND = ("id", "child", "parent", "born_child", "born_parent", "way", "need", "off", "note", "who", "time")
OFFER = ("id", "position", "name", "text", "icon", "parts", "state", "state_until", "slow")
NEWS = ("id", "kind", "impact", "title", "text", "offers", "start", "end", "expected", "incident", "updates", "who", "created", "changed")
REMARK = ("id", "device", "born", "time", "who", "text")
LAYOUT = re.compile(r"^([^|]{0,64})\|([a-z_]{0,20})$")


# --- into the backup ------------------------------------------------------------------------------------------------------

def _rows(db, table, fields, *parsed):
    out = db.all("SELECT %s FROM %s ORDER BY id" % (", ".join(fields), table))
    for r in out:
        r.update({k: json.loads(r[k]) for k in parsed})
    return out


def collect(app, private):
    """{part: {file name: content}}. What was never used is left out, so that an older version can read the backup; a private one says also that it is empty."""
    if not app.look.usable():
        return {}
    db, store, out = app.look.db, app.monitor.store, {}
    pictures = {r["name"]: base64.b64encode(r["data"]).decode() for r in db.all("SELECT name, data FROM asset")}
    values = branding.stored(db)
    if private or pictures or values != branding.DEFAULTS:
        out["branding"] = {"look/branding.json": {"values": values, "pictures": pictures}}
    people = [dict(r, value=json.loads(r["value"])) for r in db.all("SELECT user, key, value FROM person ORDER BY user, key")]
    b = {"boards": _rows(db, "board", BOARD, "data", "first"), "people": people, "walls": _rows(db, "wall", WALL, "data")}
    if private or any(b.values()):
        out["boards"] = {"look/boards.json": dict(b, screens=_rows(db, "display", SCREEN)) if private else b}
    m = {"kinds": db.get("map", {}).get("kinds", {}), "nodes": _rows(db, "node", NODE), "edges": _rows(db, "edge", EDGE), "places": db.all("SELECT layout, node, x, y FROM place ORDER BY layout, node")}
    if db.one("SELECT 1 AS x FROM dependency"):
        m["dependencies"] = _rows(db, "dependency", DEPEND)          # only if there are any, so that nothing looks changed to an older version
    if private or any(m.values()):
        out["map"] = {"look/map.json": m}
    news = _rows(db, "announcement", NEWS, "offers", "updates")
    begun = _begun(store, news)
    p = {"page": statuspage.conf(db), "offers": _rows(db, "offer", OFFER, "parts"), "news": [dict(a, incident_start=begun.get(a["incident"])) for a in news]}
    if private or p["offers"] or news or p["page"] != statuspage.DEFAULTS:
        out["statuspage"] = {"look/status.json": p}
    remarks = _rows(db, "remark", REMARK)
    if private or remarks:
        out["devices"] = {REMARKS: remarks}
    return out


def _begun(store, news):
    """{number of an incident: when it began}. In the history of another server, the same number is another incident."""
    ids = sorted({a["incident"] for a in news if a["incident"]})
    return {r["id"]: r["start"] for r in store.all("SELECT id, start FROM cases WHERE id IN (%s)" % ",".join("?" * len(ids)), *ids)} if ids and store else {}


def copy_gauges(db, where):
    """A copy of the file with nothing in it but the measured load of the devices: it goes with the history."""
    db.copy(where)
    out = sqlite3.connect(where)
    try:
        out.execute("PRAGMA secure_delete = ON")
        for (table,) in out.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' AND name != 'gauge'").fetchall():
            out.execute("DELETE FROM " + table)
        out.commit()
        out.execute("VACUUM")
    finally:
        out.close()


# --- checked, out of the backup -----------------------------------------------------------------------------------------------

def _number(v, least=1, most=10 ** 11):
    if isinstance(v, bool) or not isinstance(v, int) or not least <= v < most:
        raise ValueError
    return v


def _time(v, empty=False):
    if v is None and empty:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v < 1e11:
        raise ValueError
    return v


def _of(v, choices):
    if not isinstance(v, str) or v not in choices:
        raise ValueError
    return v


def _all(rows, most, check, key="id"):
    """Check each row; the same number twice is an error."""
    if not isinstance(rows, list) or len(rows) > most:
        raise ValueError
    out = [check(r) for r in rows]
    if len({r[key] for r in out}) != len(out):
        raise ValueError
    return out


def _owner(name):
    if name != boards.HOUSE and (not isinstance(name, str) or not permissions._NAME.match(name) or name != name.lower()):
        raise ValueError
    return name


def _content(data, strange):
    """A dashboard, without the widgets that this version does not have."""
    known = [w for w in data["widgets"] if w["kind"] in widgets.KINDS]
    strange.update(str(w["kind"])[:40] for w in data["widgets"] if w["kind"] not in widgets.KINDS)
    return boards.clean(dict(data, widgets=known))


def _board(r, strange):
    return {"id": _number(r["id"]), "owner": _owner(r["owner"]), "name": line(r, "name", boards.TITLE, True), "template": r["template"] if r["template"] in boards.BY_ID or re.match(r"^board:\d{1,11}$", r["template"]) else "", "shared": _of(r["shared"], ("", "asked", "yes")),
            "audience": _of(r["audience"], [k for k, _ in boards.AUDIENCES]), "locked": _number(r["locked"], 0, 2), "data": _content(r["data"], strange), "first": _content(r["first"], strange), "created": _time(r["created"]), "changed": _time(r["changed"]),
            "approved_by": line(r, "approved_by", 64) if r["approved_by"] is not None else None}


def _screen(r):
    if not re.match(r"^[0-9a-f]{64}$", r["mark"]):
        raise ValueError
    return {"id": _number(r["id"]), "wall": _number(r["wall"]), "mark": r["mark"], "name": line(r, "name", 200), "browser": line(r, "browser", 200), "created": _time(r["created"]), "seen": _time(r["seen"])}


def _wish(r):
    """What one person chose. What this version does not know is left out."""
    user, key, v = _owner(r["user"]), r["key"], r["value"]
    if key == "board" and isinstance(v, str) and (v in boards.BY_ID or re.match(r"^\d{1,11}$", v)):
        return {"user": user, "key": key, "value": v}
    return {"user": user, "key": key, "value": bell.clean(dict(bell.DEFAULTS, **v), v.get("sites", []))} if key == "notices" else None


def _thing(r):
    return {"id": _number(r["id"]), "name": line(r, "name", 60, True), "kind": _of(r["kind"], [k for k, _ in topology.KINDS if k != "site"]), "site": line(r, "site", 60), "department": line(r, "department", 60), "text": words(r, "text", 300), "target": line(r, "target", 100),
            "who": line(r, "who", 64), "time": _time(r["time"])}


def _edge(r):
    if any(not isinstance(r[k], str) or not topology._KEY.match(r[k]) for k in "ab") or r["a"] >= r["b"] or r["speed"] is not None and (isinstance(r["speed"], bool) or not 0 < r["speed"] <= 1e13):
        raise ValueError
    return {"id": _number(r["id"]), "a": r["a"], "b": r["b"], "born_a": _time(r["born_a"], True), "born_b": _time(r["born_b"], True), "label": line(r, "label", 80), "speed": r["speed"], "off": _number(r["off"], 0, 2), "who": line(r, "who", 64), "time": _time(r["time"])}


def _depend(r):
    if any(not isinstance(r[k], str) or not re.match(r"^[^\x00-\x1f\x7f]{1,120}$", r[k]) for k in ("child", "parent")) or r["child"] == r["parent"]:
        raise ValueError
    return {"id": _number(r["id"]), "child": r["child"], "parent": r["parent"], "born_child": _time(r["born_child"], True), "born_parent": _time(r["born_parent"], True), "way": _of(r["way"], [w[0] for w in depends.WAYS]),
            "need": _of(r["need"], [n[0] for n in depends.NEEDS]), "off": _number(r["off"], 0, 2), "note": line(r, "note", 200), "who": line(r, "who", 64), "time": _time(r["time"])}


def _place(r):
    m = LAYOUT.match(r["layout"])
    if not m or m.group(2) not in [g for g, _ in topology.GROUPS] or not isinstance(r["node"], str) or not 1 <= len(r["node"]) <= 100 or any(isinstance(r[k], bool) or not isinstance(r[k], (int, float)) or not abs(r[k]) < 1e6 for k in "xy"):
        raise ValueError
    _owner(m.group(1))
    return {k: r[k] for k in ("layout", "node", "x", "y")}


def _offer(r):
    if not isinstance(r["parts"], list) or len(r["parts"]) > statuspage.MAX_PARTS or any(not isinstance(p, str) or not 0 < len(p) <= 100 for p in r["parts"]):
        raise ValueError
    name, text = line(r, "name", 60, True), line(r, "text", 200)
    statuspage._harmless(name, text)
    return {"id": _number(r["id"]), "position": _number(r["position"], 0), "name": name, "text": text, "icon": _of(r["icon"], statuspage.PICTURES), "parts": r["parts"], "state": _of(r["state"], ["", *statuspage.STATES]), "state_until": _time(r["state_until"], True), "slow": _number(r["slow"], 0, 2)}


def _news(r):
    if not isinstance(r["updates"], list) or len(r["updates"]) > statuspage.MAX_UPDATES or not isinstance(r["offers"], list) or len(r["offers"]) > statuspage.MAX_OFFERS:
        raise ValueError
    title, text, kind = line(r, "title", 120, True), words(r, "text", 2000), _of(r["kind"], [k for k, _ in statuspage.KINDS])
    updates = [{"time": _time(u["time"]), "text": words(u, "text", 1000)} for u in r["updates"]]
    statuspage._harmless(title, text, *[u["text"] for u in updates])
    return {"id": _number(r["id"]), "kind": kind, "impact": _of(r["impact"], [i for i, _ in statuspage.IMPACT] if kind == "incident" else ("",)), "title": title, "text": text, "offers": [_number(i) for i in r["offers"]], "start": _time(r["start"]), "end": _time(r["end"], True),
            "expected": _time(r["expected"], True), "incident": _number(r["incident"]) if r["incident"] is not None else None, "incident_start": _time(r.get("incident_start"), True), "updates": updates, "who": line(r, "who", 64), "created": _time(r["created"]), "changed": _time(r["changed"])}


def _remark(r):
    return {"id": _number(r["id"]), "device": _number(r["device"]), "born": _time(r["born"]), "time": _time(r["time"]), "who": line(r, "who", 64), "text": words(r, "text", 2000)}


def remarks(rows):
    return _all(rows, 1000000, _remark)


def clean(part, x, notes):
    """The content of one part, checked. Raises UserError, or one of the errors that backup.py takes for a damaged part."""
    if part == "branding":
        pictures = {}
        for name, text in x["pictures"].items():
            try:
                pictures[_of(name, branding.ASSETS)] = branding.picture(name, base64.b64decode(text, validate=True))
            except binascii.Error:
                raise ValueError
        return {"values": branding.clean({k: v for k, v in x["values"].items() if k in branding.DEFAULTS}), "pictures": pictures}
    if part == "boards":
        strange = set()
        out = {"boards": _all(x["boards"], 20000, lambda r: _board(r, strange)), "people": [p for p in map(_wish, x["people"]) if p],
               "walls": _all(x["walls"], wallboards.MOST, lambda r: {"id": _number(r["id"]), "name": line(r, "name", 60, True), "data": wallboards.clean(r["data"]), "created": _time(r["created"]), "changed": _time(r["changed"])}),
               "screens": _all(x["screens"], wallboards.SCREENS, _screen) if "screens" in x else None}
        if strange:
            notes.append("Widgets that this version does not know are left out: %s." % ", ".join(sorted(strange)[:10]))
        return out
    if part == "map":
        kinds = {k: _of(v, [k for k, _ in topology.KINDS if k not in ("site", "internet")]) for k, v in x["kinds"].items() if topology._KEY.match(k)}
        places = [_place(r) for r in x["places"]]
        return {"kinds": kinds, "nodes": _all(x["nodes"], topology.MOST_NODES, _thing), "edges": _all(x["edges"], topology.MOST_EDGES, _edge), "places": places, "dependencies": _all(x.get("dependencies", []), depends.MOST, _depend)}
    return {"page": statuspage.clean(dict(statuspage.DEFAULTS, **{k: v for k, v in x["page"].items() if k in statuspage.DEFAULTS})), "offers": _all(x["offers"], statuspage.MAX_OFFERS, _offer), "news": _all(x["news"], statuspage.MAX_ANNOUNCEMENTS, _news)}


# --- what would change ------------------------------------------------------------------------------------------------------------

def _differ(new, old, word, ignore=()):
    """(added, changed, removed): names, each with a word in front that says what it is."""
    a, b, title = {r["id"]: r for r in new}, {r["id"]: r for r in old}, lambda r: ("%s %s" % (word, r.get("name") or r.get("title"))).strip()
    same = lambda x, y: all(x[k] == y[k] for k in x if k not in ignore)
    return [title(r) for k, r in a.items() if k not in b], [title(r) for k, r in a.items() if k in b and not same(r, b[k])], [title(r) for k, r in b.items() if k not in a]


def _join(*threes):
    return tuple(sum(x, []) for x in zip(*threes))


def compare(part, new, now):
    """((added, changed, removed), other changes, warnings) of a part against what is here now. now: None if there is nothing."""
    if part == "branding":
        now = now or {"values": branding.DEFAULTS, "pictures": {}}
        lines = ["The names, texts and colors"] * (new["values"] != now["values"])
        a, b = new["pictures"], now["pictures"]
        label = lambda keys: [branding.ASSETS[k].lower() for k in keys]
        return (label(k for k in a if k not in b), label(k for k in a if k in b and a[k] != b[k]), label(k for k in b if k not in a)), lines, []
    if part == "boards":
        now = now or {"boards": [], "walls": [], "people": [], "screens": []}
        three = _join(_differ(new["boards"], now["boards"], "dashboard", ("changed", "created")), _differ(new["walls"], now["walls"], "wallboard", ("changed", "created")))
        lines, warn = ["What people chose for themselves"] * (new["people"] != now["people"]), []
        have = {r["id"] for r in now["walls"]}
        fresh, gone = [w["name"] for w in new["walls"] if w["id"] not in have], [r for r in now["screens"] or [] if r["wall"] not in {w["id"] for w in new["walls"]}]
        if new["screens"] is None:
            warn += ["The screens of these wallboards have to be connected again, because the backup does not contain their keys: %s" % ", ".join(fresh[:15])] * bool(fresh)
            warn += ["Connected screens that lose their wallboard: %d" % len(gone)] * bool(gone)
        elif new["screens"] != now["screens"] and {r["mark"] for r in new["screens"]} != {r["mark"] for r in now["screens"] or []}:
            lines.append("Connected screens: %d, now %d" % (len(new["screens"]), len(now["screens"] or [])))
        return three, lines, warn
    if part == "map":
        now = now or {"kinds": {}, "nodes": [], "edges": [], "places": []}
        lines = ["Connections entered by hand: %d, now %d" % (len(new["edges"]), len(now["edges"]))] * (new["edges"] != now["edges"])
        lines += ["What devices are drawn as"] * (new["kinds"] != now["kinds"]) + ["Where things are drawn"] * (new["places"] != now["places"])
        mine = now.get("dependencies", [])
        lines += ["Dependencies entered by hand: %d, now %d" % (len(new["dependencies"]), len(mine))] * (new["dependencies"] != mine)
        return _differ(new["nodes"], now["nodes"], ""), lines, []
    now = now or {"page": statuspage.DEFAULTS, "offers": [], "news": []}
    warn = ["Everybody who can open the address sees the status page then, without signing in."] * (new["page"]["audience"] == "everyone" != now["page"]["audience"])
    return _join(_differ(new["offers"], now["offers"], "service"), _differ(new["news"], now["news"], "announcement", ("incident_start",))), ["The settings of the page"] * (new["page"] != now["page"]), warn


# --- taking it over ---------------------------------------------------------------------------------------------------------------------

def _put(table, rows, fields, *packed):
    return [("DELETE FROM " + table, ())] + [("INSERT INTO %s (%s) VALUES (%s)" % (table, ", ".join(fields), ", ".join("?" * len(fields))), [json.dumps(r[f]) if f in packed else r[f] for f in fields]) for r in rows]


def apply(app, parts):
    """Put the parts in the place of what is here. All of them, or none."""
    mine = [p for p, _ in PARTS if p in parts]
    notes = parts.get("devices", {}).get("remarks")
    if not mine and notes is None:
        return
    db, steps = app.look.db, []
    if "branding" in mine:
        x = parts["branding"]
        steps += [("DELETE FROM asset", ()), ("INSERT OR REPLACE INTO kept VALUES ('branding', ?)", (json.dumps(x["values"]),))]
        steps += [("INSERT INTO asset VALUES (?, ?, ?, ?)", (name, kind, hashlib.sha256(data).hexdigest()[:12], data)) for name, (kind, data) in x["pictures"].items()]
    if "boards" in mine:
        x = parts["boards"]
        newer = (db.one("SELECT max(version) AS n FROM board")["n"] or 0) + 1                      # an open page notices that its dashboard is another one now
        steps += _put("board", x["boards"], BOARD, "data", "first") + [("UPDATE board SET version = ?", (newer,))]
        steps += _put("wall", x["walls"], WALL, "data")                                             # which incidents were acknowledged there is not kept: their numbers may mean others
        steps += [("DELETE FROM person", ())] + [("INSERT INTO person VALUES (?, ?, ?)", (p["user"], p["key"], json.dumps(p["value"]))) for p in x["people"]]
        steps += _put("display", x["screens"], SCREEN) if x["screens"] is not None else []
        steps.append(("DELETE FROM display WHERE wall NOT IN (SELECT id FROM wall)", ()))
    if "map" in mine:
        x = parts["map"]
        steps += [("INSERT OR REPLACE INTO kept VALUES ('map', ?)", (json.dumps({"kinds": x["kinds"]}),))]
        steps += _put("node", x["nodes"], NODE) + _put("edge", x["edges"], EDGE) + _put("place", x["places"], ("layout", "node", "x", "y")) + _put("dependency", x["dependencies"], DEPEND)
    if "statuspage" in mine:
        x = parts["statuspage"]
        begun, there = _begun(app.monitor.store, x["news"]), {o["id"] for o in x["offers"]}
        news = [dict(a, offers=[i for i in a["offers"] if i in there], incident=a["incident"] if a["incident"] in begun and begun[a["incident"]] == a["incident_start"] else None) for a in x["news"]]
        steps += [("INSERT OR REPLACE INTO kept VALUES ('status page', ?)", (json.dumps(x["page"]),))]
        steps += _put("offer", x["offers"], OFFER, "parts") + _put("announcement", news, NEWS, "offers", "updates")
    if notes is not None:
        steps += _put("remark", notes, REMARK)
    db.renew(*steps)
    if getattr(app, "depends", None):
        app.depends.dirty()


def before_history(app):
    """Which incident each announcement means, before the history is replaced."""
    if not app.look.usable():
        return {}
    news = app.look.db.all("SELECT id, incident FROM announcement WHERE incident IS NOT NULL")
    begun = _begun(app.monitor.store, news)
    return {a["id"]: (a["incident"], begun.get(a["incident"])) for a in news}


def after_history(app, before, path):
    """The numbers of incidents can mean others now. So nothing stays acknowledged or put off, and an announcement keeps its incident only if it is the same one.
    path: the file with the measured load of the devices, if the backup has one."""
    if not app.look.usable():
        return
    db, begun = app.look.db, _begun(app.monitor.store, [{"incident": i} for i, _ in before.values()])
    steps = [("UPDATE wall SET quiet = '[]'", ()), ("DELETE FROM snooze", ())]
    steps += [("UPDATE announcement SET incident = NULL WHERE id = ?", (key,)) for key, (incident, start) in before.items() if incident not in begun or begun[incident] != start]
    if not path:
        return db.renew(*steps)
    Dash(os.path.dirname(path)).close()                    # brings a file of an older version up to date
    with db.lock:
        db.db.execute("ATTACH DATABASE ? AS old", (path,))
        try:
            db.renew(*steps, ("DELETE FROM gauge", ()), ("INSERT INTO gauge (device, part, start, born, n, total, top) SELECT device, part, start, born, n, total, top FROM old.gauge", ()))
        finally:
            db.db.execute("DETACH DATABASE old")
