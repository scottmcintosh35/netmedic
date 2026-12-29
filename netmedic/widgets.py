"""The widgets of the dashboards: which there are, who may see them, and one answer for all widgets of a page.

A widget is a small question to what NetMedic knows already. It never starts a test, and it shows nothing that was not
measured: what is missing says so. The kinds are functions in widgetsnet.py, widgetslink.py and widgetsown.py. Each gets a
Round, which belongs to one request, so that several widgets share what they read; and it answers with one of a few shapes
that the page knows how to draw:

    status   one state with a sentence             figures  a few numbers            list    rows with a state, a text and a time
    score    a number from 0 to 100                bars     shares side by side      table   a comparison
    lines    values over time                      columns  counts per day or month  tiles   one card for each thing
    days     the calendar of a month               actions  buttons                  contact, find, off
"""
import hashlib
import json
import re
import time

from . import devices, incidents, journal, settings, sites
from .core import UserError
from .monitoring import PERIODS
from .permissions import Names, allowed

KINDS = {}                                             # {id: about}, in the order of the list for adding one
SECTIONS = ["Overview", "Incidents and warnings", "Performance", "Locations", "Devices and ports", "Connected systems", "Virtualization", "Cisco Meraki", "History", "For everybody", "NetMedic itself"]
RANGES = [(k, v[0]) for k, v in PERIODS.items()]
SEVERITIES = [("problem", "Only problems"), ("attention", "Warnings and problems")]
NETWORK = ("switch", "router", "access_point")
GROUPS = [("network", "Network equipment")] + devices.CATEGORIES
WIDTHS, HEIGHTS = (3, 4, 6, 8, 9, 12), tuple(range(2, 11))
MOST = 40                                              # widgets of one dashboard
RANK = {"problem": 0, "attention": 1, "untested": 2, "maintenance": 3, "healthy": 4}


def widget(id, label, section, text, need="read", here=True, size=(4, 4), filters=(), options=(), icon="chart"):
    """Registers a kind. here: it is about this installation, so somebody who is limited to other locations does not see it."""
    def add(make):
        KINDS[id] = {"id": id, "label": label, "section": section, "text": text, "need": need, "here": here, "size": size, "filters": list(filters), "options": list(options), "icon": icon, "make": make}
        return make
    return add


class Round:
    """One request: who asks, and what was read for it so far."""

    def __init__(self, app, who, now=None, discreet=False, people=True):
        self.app, self.monitor, self.who, self.now, self.links = app, app.monitor, who, now or time.time(), app.links
        self.technical = allowed(who, "technical details") and not discreet
        self.people = allowed(who, "people") and not discreet and people                     # may names of persons appear?
        self.names, self.s, self.kept = Names.of(app.monitor.names(), who), settings.current(), {}

    def may(self, what):
        return allowed(self.who, what)

    def once(self, key, make):
        if key not in self.kept:
            self.kept[key] = make()
        return self.kept[key]

    def shared(self, key, seconds, make):
        """key names everything that the answer depends on, also who may see it."""
        return self.once(key, lambda: self.app.look.shelf.get(key, seconds, make))

    @property
    def store(self):
        if not self.monitor.store:
            raise UserError(self.monitor.problem or "There is no monitoring history.")
        return self.monitor.store

    def view(self, period):
        return self.shared(("view", period, self.technical), 5, lambda: self.monitor.view(period, self.technical))

    def places(self):
        """The page of the locations, only with those that this person may see."""
        only = self.who.get("sites")
        self.store
        return self.shared(("sites", self.technical, self.names.only), 10, lambda: sites.view(self.monitor, self.s, self.technical, False, time.time(), only))

    def place(self, key):
        return next((x for x in self.places()["sites"] if x["id"] == key), None)

    def devices(self, f=None):
        """The known devices with their state, narrowed by the filters of a widget."""
        def read():
            store = self.store
            return [devices.show(d, self.monitor, self.s, self.now) for d in store.all("SELECT * FROM device WHERE state = 'known' ORDER BY name COLLATE NOCASE, id")]
        rows, f = self.shared(("devices",), 10, read), f or {}
        return [d for d in rows if self.fits(d, f)] if any(f.get(k) for k in ("device", "group", "place", "department")) else rows

    @staticmethod
    def fits(d, f):
        g = f.get("group")
        return ((not f.get("device") or d["id"] == f["device"]) and (not g or (d["category"] in NETWORK if g == "network" else d["category"] == g)) and
                (not f.get("place") or d["location"].lower() == f["place"].lower()) and (not f.get("department") or d["department"].lower() == f["department"].lower()))

    def chosen(self, f):
        """The numbers of the devices that fit, or None if every device does."""
        return {d["id"] for d in self.devices(f)} if any(f.get(k) for k in ("device", "group", "place", "department")) else None

    def device_names(self):
        return self.once("device names", lambda: {d["id"]: d["name"] for d in self.devices()})

    def service(self, name):
        """A connection to another system that is on, or None."""
        x = self.links.services.get(name)
        return x if x and x.on and self.links.used() else None

    def cases(self, since=None):
        """Incidents of the locations that this person may see, without those in a maintenance. since: also those that ended after this time."""
        cond = "end IS NULL" if since is None else "ifnull(end, 9e15) > %d" % int(since)
        return self.once(("cases", since), lambda: self.store.all("SELECT id, site, root, name, part, start, end, cut, acked, resolved FROM cases WHERE planned = 0 AND %s AND %s ORDER BY start DESC LIMIT 2000" % (cond, incidents.within(self.names))))

    def departments(self):
        """{number of a location: its department}"""
        return self.once("departments", lambda: {r["id"]: r["department"] for r in self.store.all("SELECT id, department FROM site") + [{"id": 0, "department": self.s["site_department"]}]})


def off(text, link=None, button=None):
    """Instead of numbers: why there are none, and where to change that."""
    return {"shape": "off", "text": text, "link": link, "button": button}


def worst(states, empty="untested"):
    return min(states, key=lambda s: RANK.get(s, 2)) if states else empty


def may_see(who, k):
    """May somebody use this kind? A wallboard has a list of its own."""
    return (k["id"] in who["kinds"] if "kinds" in who else allowed(who, k["need"])) and (who.get("here", True) or not k["here"])


def seen_by(who):
    """The kinds that somebody may use."""
    return [k for k in KINDS.values() if may_see(who, k)]


def catalog(who):
    mine = seen_by(who)
    return {"sections": [s for s in SECTIONS if any(k["section"] == s for k in mine)], "kinds": [{f: v for f, v in k.items() if f not in ("make", "need", "here")} for k in mine], "ranges": RANGES, "severities": SEVERITIES, "groups": GROUPS, "widths": WIDTHS, "heights": HEIGHTS, "most": MOST}


# --- checking what a dashboard contains -----------------------------------------------------------------------------

def _line(v, limit):
    if not isinstance(v, str) or len(v) > limit or re.search(r"[\x00-\x1f\x7f]", v):
        raise UserError("a text is too long")
    return v.strip()


def clean_filter(f, allowed_keys=None):
    """What a widget is narrowed to. Everything is optional; empty values are left out."""
    if not isinstance(f, dict) or set(f) - {"site", "place", "department", "device", "group", "service", "severity", "range"}:
        raise UserError("unknown filter")
    out = {}
    for k, v in f.items():
        if v in (None, "") or allowed_keys is not None and k not in allowed_keys:
            continue
        if k in ("site", "device"):
            if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v < 10 ** 12:
                raise UserError("unknown filter")
        elif k in ("place", "department"):
            v = _line(v, 60)
        elif k == "service":
            if not isinstance(v, str) or not re.match(r"^[0-9a-f]{12}$", v):
                raise UserError("unknown filter")
        elif v not in [x[0] for x in {"group": GROUPS, "severity": SEVERITIES, "range": RANGES}[k]]:
            raise UserError("unknown filter")
        out[k] = v
    return out


def clean_widget(w, number):
    """A widget as it is stored. Unknown kinds are an error, so that a dashboard never has an empty hole that nobody can explain."""
    if not isinstance(w, dict) or set(w) - {"id", "kind", "title", "w", "h", "filter", "options"}:
        raise UserError("this is not a widget of a dashboard")
    about = KINDS.get(w.get("kind"))
    if not about:
        raise UserError("unknown widget: %s" % str(w.get("kind"))[:40])
    size = [w.get(k, d) for k, d in zip(("w", "h"), about["size"])]
    if size[0] not in WIDTHS or size[1] not in HEIGHTS or isinstance(size[1], bool):
        raise UserError("a widget cannot have this size")
    opts, given = {}, w.get("options") or {}
    if not isinstance(given, dict) or set(given) - {o["key"] for o in about["options"]}:
        raise UserError("unknown option")
    for o in about["options"]:
        v = given.get(o["key"], o["default"])
        if o["kind"] == "text":
            if not isinstance(v, str) or len(v) > 1000 or re.search(r"[\x00-\x09\x0b-\x1f\x7f]", v):
                raise UserError("a text is too long")
        elif v not in [c[0] for c in o["choices"]] or isinstance(v, bool):
            raise UserError("unknown option")
        if v != o["default"]:
            opts[o["key"]] = v
    key = w.get("id")
    return {"id": key if isinstance(key, str) and re.match(r"^w\d{1,6}$", key) else "w%d" % number, "kind": about["id"], "title": _line(w.get("title") or "", 60), "w": size[0], "h": size[1],
            "filter": clean_filter(w.get("filter") or {}, about["filters"]), "options": opts}


# --- the answer -------------------------------------------------------------------------------------------------------

def make(r, w, common=None):
    """What one widget shows now. common: the filters of the whole dashboard; those of the widget itself come first."""
    about = KINDS.get(w["kind"])
    if not about or not may_see(r.who, about):
        return off("Your account does not show this.")
    f = dict({k: v for k, v in (common or {}).items() if k in about["filters"]}, **w.get("filter") or {})
    if f.get("site") is not None and f["site"] not in r.names:
        return off("This location no longer exists, or your account does not show it.")
    try:
        out = about["make"](r, f, dict({o["key"]: o["default"] for o in about["options"]}, **w.get("options") or {}))
        if out["shape"] == "lines":                          # whole minutes: otherwise each graph would be sent again with every question, only because the clock goes on
            out.update(start=out["start"] // 60 * 60, end=-(-out["end"] // 60) * 60)
        return out
    except UserError as e:
        text = str(e)
        return off(text[:1].upper() + text[1:] + ("" if text.endswith((".", "?", "!")) else "."))
    except Exception:
        journal.trouble("dashboards")
        return {"shape": "failed", "text": "This could not be read. The other widgets are not affected."}


def answer(r, wanted, common=None, have=None):
    """{id: {"mark", "data"}} for all widgets of a page. have: {id: mark} of what the page shows already; what is still the same is not sent again."""
    out = {}
    for w in wanted:
        data = make(r, w, common)
        mark = hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()[:16]
        out[w["id"]] = {"mark": mark} if (have or {}).get(w["id"]) == mark else {"mark": mark, "data": data}
    return out


from . import widgetsnet, widgetslink, widgetsvirt, widgetsmeraki, widgetsown          # noqa: E402,F401 -- they register their kinds; the order is that of the list
