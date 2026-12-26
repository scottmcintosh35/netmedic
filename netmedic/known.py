"""Is it known already? Before somebody runs a test, the page says what NetMedic and IT know about the problem.

It looks at three things: what IT has announced on the status page, the open incidents of the monitoring, and the maintenance that
is going on. Nothing is tested for it, and nothing in the answer is an address or a technical detail.
"""
import json

from . import incidents, statuspage
from .monitoring import plain
from .permissions import allowed

WAY = ("gateway", "internet", "dns")                   # without these, everything behind them fails too
# problem of the guided tests: (parts of the monitoring, types of saved services, icons of services, kinds of devices)
FITS = {
    "internet": (WAY, (), ("globe", "internet", "wifi"), ("router",)),
    "slow": (WAY, (), ("globe", "internet", "wifi"), ("router",)),
    "drops": (WAY, (), ("globe", "internet", "wifi"), ("router", "access_point")),
    "website": (WAY, ("website",), ("globe", "internet"), ()),
    "email": (WAY, (), ("mail",), ()),
    "printer": ((), ("printer",), ("printer",), ("printer",)),
    "share": ((), ("share",), ("folder", "archive"), ("server", "storage")),
    "calls": (WAY, ("phone",), ("phone",), ("phone",)),
    "vpn": (WAY, ("vpn",), ("vpn",), ()),
    "app": (WAY, ("tcp", "website", "host"), ("app", "calculator", "server", "cube", "chart"), ("server",)),
}
SUBJECT = {"internet": "the internet connection", "slow": "the internet connection", "drops": "the internet connection", "website": "websites", "email": "email", "printer": "printing", "share": "shared folders", "calls": "phone calls", "vpn": "the VPN", "app": "an application"}


def about_mail(service):
    """Is this saved service the email? Its picture or its name says so."""
    return service["icon"] == "mail" or "mail" in (service["name"] + " " + service["category"]).lower()


def _fits_case(c, problem, service, services, kinds):
    """Could this incident be the reason for the problem?"""
    parts, types, icons, devices = FITS[problem]
    head, _, rest = c["root"].partition(":")
    if c["part"] in parts:
        return True
    if c["part"] == "site":                                # a whole location does not report: whoever is there may have any of these problems
        return True
    if c["part"] == "service" and not c["site"]:
        s = services.get(rest)
        if service:
            return rest == service
        return bool(s) and (about_mail(s) if problem == "email" else s["type"] in types and not (problem == "app" and about_mail(s)))
    if c["part"] == "service":                             # of another location: only its name is known here
        name = c["name"].lower()
        return problem == "app" or {"email": "mail", "printer": "print", "vpn": "vpn", "calls": "phone", "website": "web", "share": "file"}.get(problem, "\0") in name
    if c["part"] == "device" and head == "device" and rest.isdigit():
        return kinds.get(int(rest)) in devices
    return False


def _fits_offers(ids, problem, service, offers):
    """Does an announcement about these services of the status page fit? Without any service, it is for everybody."""
    if not ids:
        return True
    parts, _, icons, _ = FITS[problem]
    for i in ids:
        o = offers.get(i)
        if o and (o["icon"] in icons or set(json.loads(o["parts"])) & set(parts) or service and "service:" + service in json.loads(o["parts"])):
            return True
    return False


def matters(app, who, names, now, problem=None, service=None):
    """[{kind, title, text, place, near, since, until, expected, link}] of what is known now: first what IT has written, last what concerns only another location. problem None: everything."""
    store, out, told = app.monitor.store, [], set()
    problem = problem if problem in FITS else None         # the complete check looks at everything
    services = {s["id"]: s for s in app.services().values()} if who.get("here", True) else {}
    may, several = allowed(who, "read"), len(names) > 1
    if statuspage.open_to(app, who):
        offers = {o["id"]: o for o in app.look.db.all("SELECT * FROM offer")}
        for a in statuspage.shown(app)["news"]:
            if a["start"] <= now and (not problem or _fits_offers(a["ids"], problem, service, offers)):
                link = a["incident"] and may and store and store.one("SELECT 1 AS x FROM cases WHERE id = ? AND " + incidents.within(names), a["incident"])
                told.add(a["incident"])
                newest = a["updates"][0]["text"] if a["updates"] else a["text"]
                out.append({"kind": a["kind"], "title": a["title"], "text": newest, "place": "", "since": a["start"], "until": a["end"], "expected": a["expected"], "offers": a["offers"], "from": "IT", "near": True,
                            "link": "#/incidents/%d" % a["incident"] if link else "#/status"})
    if store:
        kinds = {d["id"]: d["category"] for d in store.all("SELECT id, category FROM device")}
        for c in store.all("SELECT id, site, root, name, part, start, acked FROM cases WHERE end IS NULL AND planned = 0 AND %s ORDER BY start DESC LIMIT 500" % incidents.within(names)):
            if c["id"] in told or problem and not _fits_case(c, problem, service, services, kinds):
                continue
            out.append({"kind": "incident", "title": plain("down", c["part"], c["name"])[0], "text": "IT is currently investigating." if c["acked"] else "NetMedic has noticed it. IT sees it in the list of incidents.", "place": names.get(c["site"], "") if several and c["part"] != "site" else "",
                        "since": c["start"], "until": None, "expected": None, "offers": [], "from": "monitoring", "near": c["part"] != "site" and not c["site"] or who.get("sites") is not None or not several, "link": "#/incidents/%d" % c["id"] if may else None})
    if who.get("here", True):
        for w in app.monitor.alerts.windows_now(now):
            hit = not w["targets"] or not problem or any(_fits_case({"part": k.partition(":")[0], "root": k, "site": 0, "name": ""}, problem, service, services, kinds if store else {}) for k in w["targets"])
            if hit:
                out.append({"kind": "maintenance", "title": "Planned maintenance is going on" + ("" if w["targets"] else " for everything"), "text": w["name"], "place": "", "since": w["start"], "until": w["end"], "expected": None, "offers": [], "from": "plan", "near": True, "link": None})
    return sorted(out, key=lambda x: not x["near"])[:50]


def answer(app, who, names, now, problem, service):
    """For the pages: what is known about one problem, and how much else."""
    rows, m = matters(app, who, names, now, problem, service), app.monitor
    everything = rows if not problem or problem not in FITS else matters(app, who, names, now)
    with m.lock:
        on, last = m.on, max([t.time or 0 for t in m.targets.values()] or [0])
    return {"now": now, "rows": rows, "others": len(everything) - len(rows), "subject": SUBJECT.get(problem, "the network"), "watched": bool(on), "asof": last or None, "page": statuspage.open_to(app, who)}
