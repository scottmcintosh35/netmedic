"""The dashboards of people: made from a template or from nothing, changed, locked, offered to others, and taken along as a file.

Every dashboard belongs to one person. What is shared belongs to nobody: when somebody who may do that approves a dashboard,
a copy is made for everybody. The owner can go on changing the own one, and others see only what was approved. A shared one
gives nobody more rights: each person sees in it only what the own account shows.
"""
import json
import time

from .boardplans import BY_ID, PLANS, widgets_of
from .core import VERSION, UserError
from .dashstore import among, flag, line, only
from .permissions import allowed
from .widgets import KINDS, MOST, clean_filter, clean_widget, seen_by

EVERY = [(0, "Only by hand"), (15, "15 seconds"), (30, "30 seconds"), (60, "1 minute"), (300, "5 minutes"), (900, "15 minutes")]
AUDIENCES = [("everybody", "Everybody"), ("technical", "Only people who see technical details")]
MINE, TITLE = 50, 60                                   # dashboards of one person, letters of a name
HOUSE = ""                                             # the owner of what is shared


class Changed(UserError):
    """Somebody else has saved it in the meantime."""


def clean(data):
    """What is stored of a dashboard: {"widgets", "refresh", "filter"}."""
    only(data, "widgets", "refresh", "filter")
    rows = data.get("widgets", [])
    if not isinstance(rows, list) or len(rows) > MOST:
        raise UserError("a dashboard can have at most %d widgets" % MOST)
    out, used = [], set()
    for n, w in enumerate(rows, 1):
        w = clean_widget(w, n)
        while w["id"] in used:
            n += 1
            w["id"] = "w%d" % (n + 1000)
        used.add(w["id"])
        out.append(w)
    return {"widgets": out, "refresh": among(data, "refresh", [k for k, _ in EVERY], 60), "filter": clean_filter(data.get("filter") or {})}


def plan(who, key):
    """A template as it looks for this person. It has no number, because nobody can change it."""
    p = BY_ID.get(key)
    if not p:
        raise UserError("there is no such dashboard")
    kinds = {k["id"] for k in seen_by(who)}
    return {"id": key, "name": p["name"], "text": p["text"], "icon": p["icon"], "plan": True, "mine": False, "locked": True, "data": {"widgets": widgets_of(p, kinds, clean_widget), "refresh": p["refresh"], "filter": {}}, "hidden": sum(w["kind"] not in kinds for w in p["widgets"])}


def _row(db, key):
    r = db.one("SELECT * FROM board WHERE id = ?", int(key)) if str(key).isdigit() and len(str(key)) < 12 else None
    if not r:
        raise UserError("that dashboard no longer exists")
    return r


def readable(who, r):
    return r["owner"] == _name(who) or r["owner"] == HOUSE and (r["audience"] == "everybody" or allowed(who, "technical details")) or r["shared"] == "asked" and allowed(who, "share dashboards")


def _name(who):
    return who["name"].lower()


def may_change(who, r):
    return r["owner"] == _name(who) or r["owner"] == HOUSE and allowed(who, "share dashboards")


def about(who, r, full=False):
    d = {"id": r["id"], "name": r["name"], "plan": False, "mine": r["owner"] == _name(who), "shared": r["owner"] == HOUSE, "asked": r["shared"] == "asked", "audience": r["audience"], "locked": bool(r["locked"]), "may": may_change(who, r), "changed": r["changed"], "version": r["version"], "from": r["template"]}
    if r["shared"] == "asked" and allowed(who, "share dashboards"):
        d["owner"] = r["owner"]
    if r["owner"] == HOUSE and allowed(who, "share dashboards"):
        d["approved_by"] = r["approved_by"]
    if full:
        kinds = {k["id"] for k in seen_by(who)}
        data = json.loads(r["data"])
        d["hidden"] = 0
        if not d["may"]:                               # what this account does not show is left out, and the page says how many
            d["hidden"] = sum(w["kind"] not in kinds for w in data["widgets"])
            data["widgets"] = [w for w in data["widgets"] if w["kind"] in kinds]
        data["widgets"] = [w for w in data["widgets"] if w["kind"] in KINDS]
        d["data"] = data
    return d


def load(db, who, key):
    """One dashboard for the page. key: a number, or the name of a template."""
    if key in BY_ID:
        return plan(who, key)
    r = _row(db, key)
    if not readable(who, r):
        raise UserError("that dashboard no longer exists")
    return about(who, r, True)


def listing(db, who):
    rows = [about(who, r) for r in db.all("SELECT * FROM board ORDER BY name COLLATE NOCASE, id") if readable(who, r)]
    kinds = {k["id"] for k in seen_by(who)}
    return {"boards": [b for b in rows if b["mine"]], "shared": [b for b in rows if b["shared"]], "asked": [b for b in rows if b["asked"] and not b["mine"]], "plans": [{k: p[k] for k in ("id", "name", "text", "icon")} for p in PLANS if any(w["kind"] in kinds for w in p["widgets"])],
            "default": first(db, who), "may_share": allowed(who, "share dashboards"), "every": EVERY, "audiences": AUDIENCES, "most": MINE}


def first(db, who):
    """The dashboard that somebody wants to see instead of the usual start page, or nothing."""
    chosen = db.mine(who["name"], "board", "")
    if chosen and chosen not in BY_ID:
        r = db.one("SELECT * FROM board WHERE id = ?", int(chosen))
        chosen = chosen if r and readable(who, r) else ""
    return chosen


def _insert(db, owner, name, template, data, now, first=None, **more):
    if owner != HOUSE and db.one("SELECT count(*) AS n FROM board WHERE owner = ?", owner)["n"] >= MINE:
        raise UserError("you already have %d dashboards; delete one that you do not need" % MINE)
    names = {r["name"].lower() for r in db.all("SELECT name FROM board WHERE owner = ?", owner)}
    base, n = name[:TITLE - 4].strip(), 2
    while name.lower() in names:
        name, n = "%s %d" % (base, n), n + 1
    text = json.dumps(data)
    row = dict({"owner": owner, "name": name, "template": template, "data": text, "first": json.dumps(first) if first else text, "created": now, "changed": now}, **more)
    return db.write(("INSERT INTO board (%s) VALUES (%s)" % (", ".join(row), ", ".join("?" * len(row))), list(row.values())))


def create(db, who, body, now=None):
    """A new dashboard: empty, from a template, or a copy of one that this person can see."""
    only(body, "name", "plan", "copy")
    now, name = now or time.time(), line(body, "name", TITLE, label="the name")
    if body.get("copy") is not None:
        r = _row(db, body["copy"])
        if not readable(who, r):
            raise UserError("that dashboard no longer exists")
        d = about(who, r, True)["data"]                # without what this person may not see
        return _insert(db, _name(who), name or r["name"], "board:%d" % r["id"], clean(d), now)
    if body.get("plan"):
        p = plan(who, body["plan"])
        return _insert(db, _name(who), name or p["name"], p["id"], p["data"], now)
    return _insert(db, _name(who), name or "My dashboard", "", clean({}), now)


def _own(db, who, key, unlocked=True):
    r = _row(db, key)
    if not readable(who, r) or not may_change(who, r):
        raise UserError("only its owner can change this dashboard; make a copy of your own" if readable(who, r) else "that dashboard no longer exists")
    if unlocked and r["locked"]:
        raise UserError("this dashboard is locked; unlock it first")
    return r


def save(db, who, key, body, now=None):
    """Name and content. version: what the page has loaded, so that nobody overwrites what somebody else has saved since."""
    only(body, "name", "data", "version")
    r, now, steps = _own(db, who, key), now or time.time(), []
    if body.get("version") is not None and body["version"] != r["version"]:
        raise Changed("This dashboard was changed somewhere else in the meantime. Load it again, then make your change once more.")
    name = line(body, "name", TITLE, True, "the name") if "name" in body else r["name"]
    data = clean(body["data"]) if "data" in body else json.loads(r["data"])
    db.write(("UPDATE board SET name = ?, data = ?, changed = ?, version = version + 1 WHERE id = ?", (name, json.dumps(data), now, r["id"])), *steps)


def reset(db, who, key, now=None):
    r = _own(db, who, key)
    db.write(("UPDATE board SET data = first, changed = ?, version = version + 1 WHERE id = ?", (now or time.time(), r["id"])))


def lock(db, who, key, body):
    r = _own(db, who, key, False)
    db.write(("UPDATE board SET locked = ? WHERE id = ?", (int(flag(only(body, "on"), "on")), r["id"])))


def delete(db, who, key):
    r = _own(db, who, key)
    db.write(("DELETE FROM board WHERE id = ?", (r["id"],)))


def share(db, who, key, body, now=None):
    """Offer a dashboard to others, withdraw that, or approve it. Returns the number of the shared copy, or None."""
    only(body, "on", "audience")
    r, on, audience, now = _row(db, key), flag(body, "on"), among(body, "audience", [a for a, _ in AUDIENCES], "everybody"), now or time.time()
    may = allowed(who, "share dashboards")
    if not readable(who, r) or not (may or r["owner"] == _name(who)):
        raise UserError("that dashboard no longer exists")
    if r["owner"] == HOUSE:
        if not on:
            raise UserError("to stop sharing it, delete the shared dashboard")
        db.write(("UPDATE board SET audience = ? WHERE id = ?", (audience, r["id"])))
        return r["id"]
    if not on or not may:
        db.write(("UPDATE board SET shared = ?, audience = ? WHERE id = ?", ("asked" if on else "", audience, r["id"])))
        return None
    mark, data = "board:%d" % r["id"], json.dumps(clean(json.loads(r["data"])))
    old = db.one("SELECT id FROM board WHERE owner = ? AND template = ?", HOUSE, mark)
    db.write(("UPDATE board SET shared = '' WHERE id = ?", (r["id"],)))
    if old:                                            # the same one was approved before: this is its new version
        db.write(("UPDATE board SET name = ?, data = ?, first = ?, audience = ?, changed = ?, version = version + 1, approved_by = ? WHERE id = ?", (r["name"], data, data, audience, now, who["name"], old["id"])))
        return old["id"]
    return _insert(db, HOUSE, r["name"], mark, json.loads(data), now, shared="yes", audience=audience, approved_by=who["name"])


def choose(db, who, body):
    """The dashboard that opens first, or the usual start page."""
    key = str(only(body, "id").get("id") or "")
    if key:
        load(db, who, key)
    db.choose(who["name"], "board", key or None)


def export(db, who, key):
    """A dashboard as a file. It holds what is shown and how, never what was measured."""
    d = load(db, who, key)
    return {"netmedic": "dashboard", "format": 1, "version": VERSION, "name": d["name"], "data": d["data"]}


def bring(db, who, body, now=None):
    """A dashboard from a file. Widgets that this version does not know are left out, and named."""
    d = only(body, "file").get("file")
    if not isinstance(d, dict) or d.get("netmedic") != "dashboard" or not isinstance(d.get("data"), dict) or not isinstance(d["data"].get("widgets"), list):
        raise UserError("this is not a dashboard of NetMedic")
    if d.get("format") != 1:
        raise UserError("this dashboard comes from a newer NetMedic")
    rows = [w for w in d["data"]["widgets"] if isinstance(w, dict)]
    lost = sorted({str(w.get("kind"))[:40] for w in rows if w.get("kind") not in KINDS})
    data = clean(dict({k: v for k, v in d["data"].items() if k in ("refresh", "filter")}, widgets=[w for w in rows if w.get("kind") in KINDS]))
    return _insert(db, _name(who), line(d, "name", TITLE, label="the name") or "Dashboard", "", data, now or time.time()), lost


def gone(db, name):
    """An account was deleted: so are its dashboards. What was shared stays."""
    db.write(("DELETE FROM board WHERE owner = ? AND owner != ''", (name.lower(),)), ("DELETE FROM person WHERE user = ?", (name.lower(),)), ("DELETE FROM snooze WHERE user = ?", (name.lower(),)))
