"""Findings: what NetMedic itself recognizes in the values of Cisco Meraki, with what it rests on and what to try next.

A finding says what was measured (measured), what may be the reason (causes) and what to check, in this order. sure says how certain it is:
confirmed (a device or Meraki itself reported it), probable (several values fit together) or possible. Nothing here changes a device.
"""
import hashlib
import json

from .merakistore import DAY, HOUR

SURE = {"confirmed": "Confirmed", "probable": "Probable", "possible": "Possible"}
KEEP, PATIENCE = 180 * DAY, 2 * HOUR                       # so long a finding that is over is kept; and so long it has to be away to be over
SPOT = 10 ** 14                                            # tickets about findings have numbers from here on
PAST = 48                                                  # values of one finding, one an hour


def make(kind, title, text, why="", severity="attention", sure="probable", measured=(), causes=(), checks=(), affected=(), value=None, begun=None, link="", unit="", up=True):
    """One finding. value: the number that says how bad it is, for the trend; up: more is worse."""
    return {"kind": kind, "title": title, "text": text, "why": why, "severity": severity, "sure": sure, "measured": [list(m) for m in measured if m and m[1] not in (None, "")], "causes": list(causes), "checks": list(checks), "affected": [a for a in affected if a][:20], "value": value, "begun": begun, "link": link, "unit": unit, "up": up}


def store(db, found, now, scope=None):
    """Write down what was found now. found: {key: (finding, {"part", "port", "mac", "net"})}. scope: a function that says which open findings were looked at; the others stay as they are."""
    have, steps = {r["key"]: r for r in db.all("SELECT * FROM finding")}, []
    for key, (f, at) in found.items():
        old = have.get(key)
        goes_on = old and (old["ended"] is None or now - old["ended"] < DAY)
        past = json.loads(old["body"]).get("past", []) if goes_on else []
        if f["value"] is not None and (not past or now - past[-1][0] >= HOUR - 60):
            past = (past + [[round(now), round(f["value"], 2)]])[-PAST:]
        steps.append(("INSERT OR REPLACE INTO finding (key, kind, part, port, mac, net, severity, body, value, begun, first, last, ended) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)",
                      (key, f["kind"], at.get("part"), at.get("port", ""), at.get("mac", ""), at.get("net", ""), f["severity"], json.dumps(dict(f, past=past)), f["value"], f["begun"] or (old["begun"] if goes_on else None), old["first"] if goes_on else now, now)))
    for key, r in have.items():
        if r["ended"] is None and key not in found and (scope is None or scope(r)) and now - r["last"] >= PATIENCE:
            steps.append(("UPDATE finding SET ended = ? WHERE key = ?", (r["last"], key)))
    steps.append(("DELETE FROM finding WHERE ended < ?", (now - KEEP,)))
    db.write(*steps)


def trend(past, up=True):
    """Better or worse than before? Only said if there are values of several hours that differ clearly."""
    if len(past) < 4 or past[-1][0] - past[0][0] < 3 * HOUR:
        return ""
    half = len(past) // 2
    a, b = (sum(v for _, v in x) / float(len(x)) for x in (past[:half], past[half:]))
    if abs(b - a) < 0.15 * max(abs(a), abs(b), 1e-9):
        return "Unchanged"
    return "Getting worse" if (b > a) == up else "Improving"


def view(r):
    """A finding for the pages."""
    f = json.loads(r["body"])
    return dict({k: f[k] for k in ("kind", "title", "text", "why", "severity", "sure", "measured", "causes", "checks", "affected", "link")}, key=r["key"], ticket=number(r["key"]), sure_text=SURE[f["sure"]], begun=r["begun"] or r["first"], first=r["first"], last=r["last"], ended=r["ended"], trend=trend(f.get("past", []), f.get("up", True)), part=r["part"], port=r["port"], mac=r["mac"])


RANK = {"problem": 0, "attention": 1, "information": 2}


def number(key):
    """A number for a ticket about a finding. It stays the same as long as the key does."""
    return SPOT + int(hashlib.sha1(key.encode()).hexdigest()[:12], 16)


def by_number(db, n):
    """The key of a finding or of a client that has failed, or None."""
    for r in db.all("SELECT key FROM finding"):
        if number(r["key"]) == n:
            return r["key"]
    return next((k for k in ("client:%s:%s" % (r["net"], r["mac"]) for r in db.all("SELECT DISTINCT net, mac FROM fail")) if number(k) == n), None)


def of(db, open_only=True, **at):
    """The findings about something: part=, port=, mac=, net=."""
    cond = " AND ".join(["%s = ?" % k for k in at] + (["ended IS NULL"] if open_only else [])) or "1"
    return sorted(map(view, db.all("SELECT * FROM finding WHERE %s ORDER BY last DESC LIMIT 300" % cond, *at.values())), key=lambda f: (f["ended"] is not None, RANK.get(f["severity"], 3), -f["last"]))


def text_of(f):
    """A finding in lines, for tickets and reports."""
    out = ["%s (%s). %s" % (f["title"], SURE[f["sure"]].lower(), f["text"])]
    out += ["%s: %s" % (k, v) for k, v in f["measured"][:12]]
    return out


def about(links, device=None, address=None, open_only=True):
    """Open findings about a device of the list, by its number or address: about itself, and about the port or access point that it is connected with."""
    x, store = links.services.get("meraki"), links.monitor.store
    if not x or not x.on or not x.used() or not store:
        return []
    if device is None and address:
        d = store.one("SELECT id FROM device WHERE state = 'known' AND (ip = ? OR address = ?) ORDER BY ip = ? DESC LIMIT 1", address, address, address)
        device = d["id"] if d else None
    from .merakiwatch import joined
    d = store.one("SELECT mac, ip FROM device WHERE id = ?", device) if device is not None else None
    part, out = joined(links).get(device), []
    if part:
        out = of(x.db, open_only, part=part["id"])
    c = x.db.one("SELECT net, mac, serial, port, wired, last FROM client WHERE mac = ? ORDER BY last DESC LIMIT 1", d["mac"]) if d and d["mac"] else x.db.one("SELECT net, mac, serial, port, wired, last FROM client WHERE ip = ? ORDER BY last DESC LIMIT 1", address) if address and not d else None
    mac = c["mac"] if c else d and d["mac"]
    if mac:
        out += of(x.db, open_only, mac=mac)
    if c and not part:
        at = x.db.by_ref("dev").get(c["serial"])
        if at:
            out += [f for f in of(x.db, open_only, part=at["id"]) if f["port"] == c["port"] or not c["wired"] and not f["port"]]
    return list({f["key"]: f for f in out}.values())[:10 if open_only else 50]


def lines(links, device):
    """The same in one line each, for tickets and incidents."""
    return ["Cisco Meraki: %s (%s). %s" % (f["title"], f["sure_text"].lower(), f["text"]) for f in about(links, device)[:5]]


def refresh(x, now):
    """Look at everything that was read. Called after each synchronization."""
    from . import merakifail, merakiports, settings
    s, found = settings.current(), {}
    for part in (merakiports, merakifail):
        found.update(part.findings(x, s, now))
    store(x.db, found, now)


def warnings(x, now):
    """Findings that somebody should know about, in the form of the early warnings."""
    out = {}
    for r in x.db.all("SELECT * FROM finding WHERE ended IS NULL AND severity != 'information'"):
        if x.loud(r["net"]) and now - r["last"] < DAY:
            f = json.loads(r["body"])
            out["meraki:find:" + r["key"]] = {"kind": "meraki", "severity": f["severity"], "basis": "measured" if f["sure"] == "probable" else "read", "title": f["title"][:200], "text": (f["text"] + (" Next: %s" % f["checks"][0] if f["checks"] else ""))[:500], "link": f["link"], "level": 0, "technical": True}
    return out
