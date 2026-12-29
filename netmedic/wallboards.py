"""Wallboards: dashboards one after the other on a large screen, without anybody being signed in at it.

A screen is connected with a code that it shows itself: somebody who may set up wallboards types that code into NetMedic.
From then on the screen has an identity of its own, kept by its browser in a cookie that no script can read. It may only
read, only this one wallboard, and only what was allowed for it. So no address holds a key, and nobody has to leave an
account signed in on a television. Of the token only a hash is stored; removing the screen ends it at once.
"""
import hashlib
import json
import re
import secrets
import time

from . import boards, branding, localtime, settings, signin, widgets
from .core import VERSION, UserError
from .dashstore import among, flag, line, only, whole
from .permissions import person
from .widgetsnet import pick_cases, rows_of

COOKIE, PATH = "netmedic_wall", "/api/wall"
KEEP = 400 * 86400                                     # seconds; a screen that was not used for so long is forgotten
MOST, SCREENS, STEPS = 30, 60, 20                      # wallboards, screens of all of them, dashboards of one
SHOWS = [("devices", "Devices, switches and their ports"), ("tickets", "Tickets and Zabbix problems"), ("details", "Addresses and technical details")]
SIZES = [("normal", "Normal"), ("large", "Large"), ("huge", "Very large")]
BANNERS = [("critical", "Critical infrastructure"), ("all", "Every incident"), ("off", "No banner")]
THEMES = [("dark", "Dark"), ("light", "Light")]
NOT_HERE = {"find", "request"}                          # what needs a keyboard
_TOKEN = re.compile(r"(?:^|;\s*)%s=([\w-]{30,100})" % COOKIE)
_BOARD = re.compile(r"^(\d{1,11}|[a-z]{3,20})$")


def clean(data):
    only(data, "boards", "seconds", "theme", "size", "banner", "quiet", "sound", "volume", "shows", "sites", "clock")
    rows, shows, places = data.get("boards"), data.get("shows", []), data.get("sites")
    if not isinstance(rows, list) or not 1 <= len(rows) <= STEPS or any(not isinstance(b, str) or not _BOARD.match(b) for b in rows):
        raise UserError("choose at least one dashboard, and at most %d" % STEPS)
    if not isinstance(shows, list) or any(x not in [k for k, _ in SHOWS] for x in shows):
        raise UserError("bad request")
    if places is not None and (not isinstance(places, list) or not places or len(places) > 200 or any(isinstance(x, bool) or not isinstance(x, int) or x < 0 for x in places)):
        raise UserError("choose at least one location")
    return {"boards": rows, "seconds": whole(data, "seconds", 5, 3600, 30), "theme": among(data, "theme", [k for k, _ in THEMES], "dark"), "size": among(data, "size", [k for k, _ in SIZES], "normal"),
            "banner": among(data, "banner", [k for k, _ in BANNERS], "critical"), "quiet": flag(data, "quiet", True), "sound": flag(data, "sound"), "volume": whole(data, "volume", 0, 100, 50), "clock": flag(data, "clock", True),
            "shows": [k for k, _ in SHOWS if k in shows], "sites": sorted(set(places)) if places is not None else None}


def viewer(wall, data):
    """Whom the widgets see at a screen: somebody who may read, and nothing else than what was allowed."""
    shows = data["shows"]
    needs = {"read"} | ({"devices", "system"} if "devices" in shows else set())
    kinds = {k["id"] for k in widgets.KINDS.values() if k["need"] in needs and k["id"] not in NOT_HERE}
    kinds |= {"tickets", "zabbix"} if "tickets" in shows else set()
    kinds |= {"traps"} if "devices" in shows else set()
    kinds |= {k["id"] for k in widgets.KINDS.values() if k["section"] in ("Virtualization", "Cisco Meraki")} if "devices" in shows else set()
    can = {"read"} | ({"technical details"} if "details" in shows else set())
    return dict(person("wallboard %d" % wall, "standard", sites=data["sites"]), can=can, kinds=kinds)


def _wall(db, key):
    r = db.one("SELECT * FROM wall WHERE id = ?", int(key))
    if not r:
        raise UserError("that wallboard no longer exists")
    return r


def listing(app, who):
    db = app.look.db
    screens = {}
    for d in db.all("SELECT * FROM display ORDER BY id"):
        screens.setdefault(d["wall"], []).append({"id": d["id"], "name": d["name"], "browser": d["browser"], "created": d["created"], "seen": d["seen"], "on": time.time() - d["seen"] < 150})
    mine = boards.listing(db, who)
    choices = [[p["id"], p["name"], "Templates"] for p in mine["plans"]] + [[str(b["id"]), b["name"], "Shared dashboards"] for b in mine["shared"]] + [[str(b["id"]), b["name"], "Your dashboards"] for b in mine["boards"]]
    names = {k: n for k, n, _ in choices}
    walls = []
    for w in db.all("SELECT * FROM wall ORDER BY name COLLATE NOCASE, id"):
        d = json.loads(w["data"])
        walls.append({"id": w["id"], "name": w["name"], "data": d, "screens": screens.get(w["id"], []), "shown": [_title(db, b, names) for b in d["boards"]]})
    return {"walls": walls, "boards": choices, "sites": [[k, v] for k, v in app.monitor.names().items()], "shows": SHOWS, "sizes": SIZES, "banners": BANNERS, "themes": THEMES}


def _title(db, key, names):
    if key in names:
        return names[key]
    r = db.one("SELECT name FROM board WHERE id = ?", int(key)) if key.isdigit() else None
    return r["name"] if r else "(no longer there)"


def save(app, who, body, key=None):
    only(body, "name", "data")
    db, now, name, data = app.look.db, time.time(), line(body, "name", 60, True, "the name"), clean(body.get("data") or {})
    known = {k for k, _, _ in listing(app, who)["boards"]} | (set(json.loads(_wall(db, key)["data"])["boards"]) if key else set())
    if any(b not in known for b in data["boards"]):
        raise UserError("that dashboard no longer exists")
    if data["sites"] is not None and not set(data["sites"]) <= set(app.monitor.names()):
        raise UserError("that location no longer exists")
    if key:
        db.write(("UPDATE wall SET name = ?, data = ?, changed = ? WHERE id = ?", (name, json.dumps(data), now, int(key))))
        return int(key)
    if db.one("SELECT count(*) AS n FROM wall")["n"] >= MOST:
        raise UserError("there can be at most %d wallboards" % MOST)
    return db.write(("INSERT INTO wall (name, data, created, changed) VALUES (?, ?, ?, ?)", (name, json.dumps(data), now, now)))


def delete(app, key):
    _wall(app.look.db, key)
    app.look.db.write(("DELETE FROM display WHERE wall = ?", (int(key),)), ("DELETE FROM wall WHERE id = ?", (int(key),)))


# --- connecting a screen ------------------------------------------------------------------------------------------

def mark_of(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _add(db, wall, mark, name, browser):
    if db.one("SELECT count(*) AS n FROM display")["n"] >= SCREENS:
        raise UserError("there can be at most %d screens; remove one that is not used any more" % SCREENS)
    now = time.time()
    return db.write(("INSERT INTO display (wall, mark, name, browser, created, seen) VALUES (?, ?, ?, ?, ?, ?)", (int(wall), mark, name, browser, now, now)))


def connect(app, key, body):
    """Somebody who may do that has typed the code of a screen."""
    only(body, "code", "name")
    code, name = line(body, "code", 20, True, "the code"), line(body, "name", 60, label="the name")
    _wall(app.look.db, key)
    mark, _, address, browser = app.look.codes.take(code)
    _add(app.look.db, key, mark, name, "%s, %s" % (browser, address))


def here(app, handler, key, body):
    """The browser that somebody sits at becomes a screen of its own accord."""
    only(body, "name")
    _wall(app.look.db, key)
    token = secrets.token_urlsafe(32)
    _add(app.look.db, key, mark_of(token), line(body, "name", 60, label="the name"), "%s, %s" % (signin.browser_of(handler.headers.get("User-Agent")), handler.visitor()))
    return cookie(app, handler, token)


def disconnect(app, key, screen):
    app.look.db.write(("DELETE FROM display WHERE wall = ? AND id = ?", (int(key), int(screen))))


def cookie(app, handler, token, seconds=KEEP):
    return ("Set-Cookie", "%s=%s; HttpOnly; SameSite=Strict; Path=%s; Max-Age=%d%s" % (COOKIE, token, PATH, seconds, "; Secure" if app.secure or handler.over_https() else ""))


# --- what a screen asks for -----------------------------------------------------------------------------------------

def stale(app, now):
    """Why the values may be old although the server answers, or nothing."""
    m, s = app.monitor, settings.current()
    if not m.store:
        return "The monitoring history cannot be read."
    if not s["monitor"]:
        return "Monitoring is turned off. Everything here was measured before."
    since = now - (m.beat or m.tested or now)
    return "Monitoring has stood still for %s." % localtime.lasting(since) if since > max(180, 3 * s["monitor_interval"]) else ""


def alarms(r, data, quiet):
    """The incidents for the banner: open ones that nobody has acknowledged, in NetMedic or at this wallboard."""
    if data["banner"] == "off":
        return []
    rows = [c for c in pick_cases(r, {}, r.cases(), data["banner"] == "critical") if not c["acked"] and c["id"] not in quiet]
    return [{"id": c["id"], "title": x["title"], "text": x["text"], "start": x["start"]} for c, x in zip(rows, rows_of(rows, r))]


def _shown(app, wall, data):
    """The dashboards of a wallboard as far as they still exist, each only with the widgets that it may show."""
    db, who, out = app.look.db, viewer(wall["id"], data), []
    kinds = {k["id"] for k in widgets.seen_by(who)}
    for key in data["boards"]:
        if key.isdigit():
            b = db.one("SELECT name, data FROM board WHERE id = ?", int(key))
            name, d = (b["name"], json.loads(b["data"])) if b else (None, None)
        else:
            p = boards.plan(who, key) if key in boards.BY_ID else None
            name, d = (p["name"], p["data"]) if p else (None, None)
        rows = [w for w in d["widgets"] if w["kind"] in kinds] if d else []
        if rows:
            out.append({"key": key, "name": name, "widgets": rows, "refresh": max(15, d["refresh"] or 60), "filter": d["filter"]})
    return out


def _mark(app, wall, shown):
    """Changes when the screen has to begin again: another setting, dashboard, look, or version of NetMedic."""
    return hashlib.sha256(json.dumps([VERSION, wall["name"], wall["data"], shown, branding.public(app.look.db), settings.current()["timezone"], settings.current()["time_format"]], sort_keys=True).encode()).hexdigest()[:16]


def screen(handler, app, path):
    """Everything under /api/wall/. Nobody is signed in here: the cookie of the screen decides, and it opens nothing else."""
    from .web import Reply
    get, what = handler.command == "GET", path[len(PATH):].strip("/")
    db, m = app.look.db, _TOKEN.search(handler.headers.get("Cookie", ""))
    if what == "code" and handler.command == "POST":
        handler._request_json()
        token = secrets.token_urlsafe(32)
        code, until = app.look.codes.make(mark_of(token), handler.visitor(), signin.browser_of(handler.headers.get("User-Agent")))
        return handler._json({"code": code[:4] + "-" + code[4:], "until": until, "now": time.time(), "brand": branding.public(db)}, extra=(cookie(app, handler, token, KEEP),))
    d = m and db.one("SELECT * FROM display WHERE mark = ?", mark_of(m.group(1)))
    if not d:
        raise Reply(401, {"error": "This screen is not connected", "wall": True})
    now, w = time.time(), _wall(db, d["wall"])
    if now - d["seen"] > 60:
        db.write(("UPDATE display SET seen = ? WHERE id = ?", (now, d["id"])))
    if get and what == "here":
        return handler._json({"now": now})
    data, quiet = json.loads(w["data"]), set(json.loads(w["quiet"]))
    shown, who = _shown(app, w, data), viewer(w["id"], data)
    if get and what == "state":
        s, kinds = settings.current(), {x["kind"] for b in shown for x in b["widgets"]}
        extra = (cookie(app, handler, m.group(1)),)    # so that a screen in use is never forgotten
        return handler._json({"name": w["name"], "mark": _mark(app, w, shown), "now": now, "version": VERSION, "boards": [{k: b[k] for k in ("key", "name", "widgets", "refresh")} for b in shown], "kinds": {k["id"]: {"label": k["label"], "icon": k["icon"]} for k in widgets.KINDS.values() if k["id"] in kinds},
                              "settings": {"timezone": s["timezone"], "time_format": s["time_format"]}, **{k: data[k] for k in ("seconds", "theme", "size", "quiet", "sound", "volume", "clock", "banner")}, "brand": branding.public(db)}, extra=extra)
    if handler.command == "POST" and what == "widgets":
        body = only(handler._request_json(1 << 16), "board", "only", "have")
        b, have, some = next((b for b in shown if b["key"] == body.get("board")), None), body.get("have"), body.get("only")
        rows = [x for x in b["widgets"] if not isinstance(some, list) or x["id"] in some] if b else []
        r = widgets.Round(app, who, now, discreet="details" not in data["shows"], people=False)
        out = widgets.answer(r, rows, b["filter"] if b else {}, have if isinstance(have, dict) else {})
        return handler._json({"now": now, "widgets": out, "mark": _mark(app, w, shown), "alarms": alarms(r, data, quiet), "stale": stale(app, now)})
    if handler.command == "POST" and what == "quiet":
        ids = only(handler._request_json(), "incidents").get("incidents")
        if not data["quiet"]:
            raise Reply(403, {"error": "Acknowledging is turned off for this wallboard."})
        if not isinstance(ids, list) or len(ids) > 200 or any(isinstance(i, bool) or not isinstance(i, int) for i in ids):
            raise Reply(400, {"error": "bad request"})
        r = widgets.Round(app, who, now, people=False)
        still = {c["id"] for c in r.cases()}
        db.write(("UPDATE wall SET quiet = ? WHERE id = ?", (json.dumps(sorted((quiet | set(ids)) & still)), w["id"])))
        app.log.add("data", "Notification acknowledged at a wallboard", "wallboard " + w["name"], "", handler.visitor(), "%d incident%s" % (len(ids), "" if len(ids) == 1 else "s"))
        return handler._json({"ok": True})
    raise Reply(404, {"error": "not found"})
