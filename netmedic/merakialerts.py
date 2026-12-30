"""The alerts of Cisco Meraki: which are open, which are over, and what people here have decided about them.

An alert is over when Meraki says so, or when a complete answer does not contain it any more. Its age alone never ends it.
Acknowledging, suppressing and notes exist only in NetMedic; nothing of it is sent to Cisco Meraki.
"""
import json

from .core import UserError
from .merakistore import DAY
from .merakitext import described

RECENT = 30 * DAY                                          # what is over for longer than this is history
OLD = 30 * DAY                                             # open for longer than this: it is said so
STATES = [("todo", "Needs attention"), ("active", "Active"), ("acknowledged", "Acknowledged"), ("suppressed", "Suppressed"), ("maintenance", "Maintenance"), ("resolved", "Resolved"), ("historical", "Historical"), ("all", "All")]
LEVEL = {"critical": "problem", "warning": "attention"}
CATEGORIES = {"connectivity": "Connectivity", "configuration": "Configuration", "device_health": "Device health", "performance": "Performance", "security": "Security", "experience_metrics": "Experience", "netmedic": "Found by NetMedic"}
LONGEST = 366 * DAY


def same(org, net, kind, serials, ports, title):
    """What makes two alerts the same one: a cause that comes back gets another number from Meraki each time."""
    return "|".join([org, net, kind or title, ",".join(sorted("%s/%s" % x for x in zip(serials, ports + [""] * len(serials))))])[:600]


def keep(db, org, found, now, offline=(), complete=True):
    """Write down what was read. found: {ref: {...}}. complete: it was the list of all open alerts, so one that is missing is over."""
    have, steps = {r["ref"]: r for r in db.all("SELECT * FROM alert WHERE org = ?", org)}, []
    for ref, a in found.items():
        old, row = have.get(ref), (a["net"], a["type"], a["category"], a["kind"], a["severity"], a["title"], a["text"], json.dumps(a["links"]), json.dumps(a["serials"]), json.dumps(a["ports"]), a["start"], a["resolved"], a["dismissed"])
        if not old:
            steps.append(("INSERT INTO alert (net, type, category, kind, severity, title, text, links, serials, ports, start, resolved, dismissed, ref, same, org, first, last) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", row + (ref, same(org, a["net"], a["type"], a["serials"], a["ports"], a["title"]), org, now, now)))
        else:
            steps.append(("UPDATE alert SET net = ?, type = ?, category = ?, kind = ?, severity = ?, title = ?, text = ?, links = ?, serials = ?, ports = ?, start = ?, resolved = ?, dismissed = ?, last = ?, gone = ? WHERE id = ?", row + (now, None if complete else old["gone"], old["id"])))
    if complete:
        for ref, r in have.items():
            # alerts about devices that are offline are left out by the question itself: that says nothing about their end
            if ref not in found and r["gone"] is None and not r["resolved"] and not r["dismissed"] and not set(json.loads(r["serials"])) & set(offline):
                steps.append(("UPDATE alert SET gone = ? WHERE id = ?", (now, r["id"])))
    if steps:
        db.write(*steps)


class Alerts:
    """The alerts for one request. view: merakiview.View"""

    def __init__(self, view):
        self.v, self.db, self.now = view, view.db, view.now
        self.monitor = view.app.monitor

    def _rows(self):
        def make():
            if not self.db:
                return []
            quiet, seen = {k: self.db.remarks(k, self.now) for k in ("ack", "hush")}, {}
            rows = self.db.all("SELECT * FROM alert ORDER BY ifnull(start, first)")
            for r in rows:
                seen.setdefault(r["same"], []).append(r)
            return [self._row(r, quiet, seen[r["same"]]) for r in rows]
        return self.v.once("alert rows", make)

    def _row(self, r, quiet, group):
        devs = self.v.refs("dev")
        serials, ports = json.loads(r["serials"]), json.loads(r["ports"])
        about = [{"id": devs[s]["id"], "name": devs[s]["name"], "type": devs[s]["data"]["type"], "port": p} for s, p in zip(serials, ports + [""] * len(serials)) if s in devs]
        over = r["resolved"] or r["dismissed"] or r["gone"]
        ack, hush = quiet["ack"].get(str(r["id"])), quiet["hush"].get(r["same"])
        window = None if over else self._window(about)
        quiet_net = not over and not self.v.x.loud(r["net"])
        state = ("historical" if r["dismissed"] or self.now - over > RECENT else "resolved") if over else "suppressed" if hush or quiet_net else "acknowledged" if ack else "maintenance" if window else "active"
        title, text, links = described(r["title"], r["text"])          # it is clean already; a second time costs nothing and keeps the promise
        start = r["start"] or r["first"]
        return dict(self.v.base(r["net"]), id=r["id"], source="meraki", name=title or r["type"], text=text, links=json.loads(r["links"]) or links, type=r["type"], category=r["category"], category_text=CATEGORIES.get(r["category"], r["category"].replace("_", " ").capitalize()), kind=r["kind"] or (about[0]["type"] if about else ""), severity=LEVEL.get(r["severity"], "information"),
                    state=state, state_text=dict(STATES)[state], start=r["start"], first=r["first"], last=r["last"], over=over, ended="Resolved" if r["resolved"] else "Dismissed in Cisco Meraki" if r["dismissed"] else "Not reported any more" if r["gone"] else "", old=not over and self.now - start > OLD, devices=about, times=len(group),
                    who=(hush or ack or {}).get("who"), until=hush["until"] if hush else window["until"] if window else None, note=(hush or ack or {}).get("value") or ("This network raises no alerts, as chosen in the settings of the connection." if quiet_net else ""), case=self._case(about) if not over else None, link=None)

    def _window(self, about):
        return next((w for k in self._keys(about) for w in [self.monitor.alerts.maintenance(k, self.now)] if w), None)

    def _keys(self, about):
        """How the monitoring calls these devices."""
        twin = self.v.linked()
        return [k for d in about for k in ["mdevice:%d" % d["id"]] + (["device:%d" % twin[d["id"]]] if d["id"] in twin else [])]

    def _case(self, about):
        """The open incident of NetMedic that is about the same device."""
        def make():
            out, store = {}, self.monitor.store
            for r in store.all("SELECT c.id, c.name, t.key FROM incident i JOIN target t ON t.id = i.target JOIN cases c ON c.id = i.cid WHERE i.end IS NULL AND c.end IS NULL") if store else ():
                out.setdefault(r["key"], {"id": r["id"], "name": r["name"]})
            return out
        cases = self.v.once("cases", make)
        return next((cases[k] for k in self._keys(about) if k in cases), None)

    def own(self):
        """What NetMedic itself has noticed about Meraki, in the same form."""
        store, out, devs = self.monitor.store, [], {p["id"]: p for p in self.v.parts("dev")}
        for w in store.all("SELECT * FROM warning WHERE key LIKE 'meraki:%' ORDER BY first DESC LIMIT 500") if store else ():
            key = str(w["link"] or "").partition("#/meraki/devices/")[2].partition("?")[0]
            d = devs.get(int(key)) if key.isdigit() else None
            state = "resolved" if w["ended"] and self.now - w["ended"] <= RECENT else "historical" if w["ended"] else "acknowledged" if w["dismissed"] else "active"
            out.append(dict(self.v.base(d["data"]["net"]) if d else {"net": "", "netref": "", "org": "", "orgref": "", "place": ""}, id="w%d" % w["id"], source="netmedic", name=w["title"], text=w["text"], links=[], type="", category="netmedic", category_text=CATEGORIES["netmedic"], kind=d["data"]["type"] if d else "", severity=w["severity"], state=state, state_text=dict(STATES)[state],
                            start=w["first"], first=w["first"], last=w["last"], over=w["ended"], ended="Over" if w["ended"] else "", old=False, devices=[{"id": d["id"], "name": d["name"], "type": d["data"]["type"], "port": ""}] if d else [], times=1, who=None, until=None, note="", case=None, link=w["link"]))
        return out

    def of_device(self, key):
        return [a for a in self.open() if any(d["id"] == key for d in a["devices"])]

    def open(self, nets=None):
        """Every alert of Meraki that is not over, one of each cause, the most important first."""
        rows, seen = [a for a in self._rows() if not a["over"] and (nets is None or a["netref"] in nets)], {}
        for a in rows:
            seen[(a["name"], a["netref"], tuple((d["id"], d["port"]) for d in a["devices"]))] = a          # the newest of the same
        return sorted(seen.values(), key=order)

    def page(self, f, at, size):
        rows = self._rows() + self.own()
        want, state = {k: f.get(k) for k in ("kind", "severity", "category", "source")}, f.get("state") or "todo"
        if state not in dict(STATES):
            raise UserError("unknown state")
        rows = [a for a in rows if self.v.fits(dict(a, names=[d["name"] for d in a["devices"]]), dict(f, health=""), "name", "text", "net", "type", "names")]
        rows = [a for a in rows if all(not v or a[k] == v for k, v in want.items()) and (not f.get("device") or any(str(d["id"]) == str(f["device"]) for d in a["devices"]))]
        days = str(f.get("days") or "")
        if days:
            if not days.isdigit():
                raise UserError("bad request")
            rows = [a for a in rows if (a["start"] or a["first"]) >= self.now - int(days) * DAY]
        counts = {k: sum(fits(a, k) for a in rows) for k, _ in STATES}
        shown = sorted((a for a in rows if fits(a, state)), key=order)
        every = self._rows() + self.own()
        facet = lambda k, words: sorted({(a[k], words(a)) for a in every if a[k]}, key=lambda x: x[1].lower())          # noqa: E731
        return {"rows": shown[at * size:(at + 1) * size], "total": len(shown), "page": at, "pages": -(-len(shown) // size), "counts": counts, "states": STATES, "state": state, "categories": facet("category", lambda a: a["category_text"]), "kinds": [k for k, _ in facet("kind", lambda a: a["kind"])]}

    def one(self, key):
        r = next((a for a in self._rows() if a["id"] == key), None)
        if not r:
            raise UserError("that alert does not exist any more")
        group = self.db.one("SELECT same FROM alert WHERE id = ?", key)["same"]
        words = self.db.words(str(key), "ack", "alert") + self.db.words(group, "hush")
        return dict(r, history=sorted(words, key=lambda w: -w["time"]), before=[{"start": x["start"], "over": x["resolved"] or x["dismissed"] or x["gone"]} for x in self.db.all("SELECT * FROM alert WHERE same = ? AND id != ? ORDER BY start DESC LIMIT 20", group, key)])

    def decide(self, key, what, who, body):
        """Somebody acknowledges an alert, suppresses it for a time, takes that back, or writes a note."""
        r = self.db.one("SELECT * FROM alert WHERE id = ?", key) if self.db else None
        if not r:
            raise UserError("that alert does not exist any more")
        text, until, ref = body.get("text", ""), body.get("until"), str(key)
        if set(body) - {"text", "until"} or not isinstance(text, str) or len(text) > 2000:
            raise UserError("bad request")
        text = text.strip()
        if what == "ack":
            self.db.decide("ack", ref, "acknowledged", who, self.now, text[:300], text)
        elif what == "unack":
            self.db.decide("ack", ref, "acknowledgement taken back", who, self.now, text=text, drop=True)
        elif what == "suppress":
            if isinstance(until, bool) or not isinstance(until, (int, float)) or not self.now < until <= self.now + LONGEST:
                raise UserError("choose an end for this, at most one year from now")
            self.db.decide("hush", r["same"], "suppressed", who, self.now, text[:300], text, float(until))
        elif what == "unsuppress":
            self.db.decide("hush", r["same"], "suppression ended", who, self.now, text=text, drop=True)
        elif what == "note":
            if not text:
                raise UserError("write something first")
            self.db.say("alert", ref, who, self.now, text)
        else:
            raise UserError("bad request")


def fits(a, state):
    return state == "all" or a["state"] == state or state == "todo" and a["state"] == "active" and a["severity"] != "information"


def order(a):
    return ({"problem": 0, "attention": 1}.get(a["severity"], 2), -(a["start"] or a["first"] or 0))
