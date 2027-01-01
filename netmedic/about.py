"""Everything about one device in one place: what NetBox says it is, how Zabbix watches it, its ports and its health, what
went wrong with it, and what was tested. The same for one incident and for the ports of a switch.

Each part is None if its connection is turned off, so that a page shows only what there is.
"""
import json
import re

from . import incidents, inventory, unify
from .core import UserError
from .netbox import port_key
from .parts import plain
from .permissions import allowed

DAYS = 90                                              # how far back the incidents and the tests of a device go
CHOICES = 1000                                         # records that somebody can choose from


def device(app, who, key, now):
    """The device page. app: of web.py, who: whose page it is."""
    links, store = app.links, app.monitor.store
    d = store.one("SELECT * FROM device WHERE id = ?", key)
    if not d:
        raise UserError("that device no longer exists")
    return {"now": now, "id": key, "name": d["name"], "badges": inventory.badges(links).get(key, []), "asset": _asset(links, who, d, now), "inventory": _inventory(links, d), "monitoring": _monitoring(links, d, now), "ports": _ports(links, d), "traps": _traps(links, key),
            "cases": [_case(c) for c, whose in unify.cases_near(links, now - DAYS * 86400, now) if key in whose][:15], "runs": _runs(app, who, d, now), "days": DAYS}


def _case(c):
    return {"id": c["id"], "title": plain("down", c["part"], c["name"])[0], "start": c["start"], "end": c["end"], "planned": bool(c["planned"]), "state": incidents.state(c)}


def _join(links, service, x, d):
    """How a device is joined with its record: ({"ref", "how"} or None, the records that could be chosen instead)."""
    refs, mine = unify.linked(links, service)
    ref = mine.get(d["id"])
    if ref:
        r = links.db.one("SELECT how FROM link WHERE service = ? AND ref = ?", service, ref)
        return {"ref": ref, "how": unify.HOW.get(r["how"], "") if r else ""}, []
    return None, sorted(([t["ref"], "%s%s" % (t["name"], " (%s)" % t["address"] if t["address"] else "")] for t in x.things() if t["ref"] not in refs), key=lambda c: c[1].lower())[:CHOICES]


def _asset(links, who, d, now):
    """The section of GLPI. Whoever may not see to whom a device belongs gets no name of a person."""
    g = links.services.get("glpi")
    if not g or not g.on or not links.used():
        return None
    joined, choices = _join(links, "glpi", g, d)
    return dict(inventory.about(links, d, allowed(who, "people"), now), state=g.state(), joined=joined, choices=choices, may=allowed(who, "glpi"), people=allowed(who, "people"))


def _inventory(links, d):
    n = links.services.get("netbox")
    if not n or not n.on or not links.used():
        return None
    joined, choices = _join(links, "netbox", n, d)
    r = n.records().get(joined["ref"]) if joined else None
    out = {"state": n.state(), "joined": None, "choices": choices, "findings": n.search(device=d["id"])["findings"][:10] if n.set["compare"] else []}
    if r:
        agent = links.db.one("SELECT state FROM agent WHERE device = ?", d["id"])
        hardware = unify.stored_json(agent["state"]).get("hardware") if agent else None
        place = ", ".join(str(v) for v in (r.get("rack") and "rack %s" % r["rack"], r.get("position") and "unit %g" % r["position"], r.get("face") and str(r["face"]).lower()) if v)
        rows = [("Role", r.get("role")), ("Manufacturer", r.get("maker")), ("Model", r.get("model")), ("Serial number", r.get("serial")), ("Asset tag", r.get("asset")), ("State", r.get("state")), ("Site", r.get("site")), ("Region", r.get("region")),
                ("Room", r.get("room")), ("Rack", place), ("Belongs to", r.get("department")), ("Platform", r.get("platform")), ("Main address", r.get("address")), ("Tags", ", ".join(r.get("tags") or []))]
        out["joined"] = dict(joined, name=r["name"], link=n.link(joined["ref"]), rows=[[k, v] for k, v in rows if v], pairs=n.pair(d, r, hardware))
    return out


def _monitoring(links, d, now):
    z = links.services.get("zabbix")
    if not z or not z.on or not links.used():
        return None
    joined, choices = _join(links, "zabbix", z, d)
    out = {"state": z.state(), "joined": None, "choices": choices, "problems": [], "past": [], "total": 0}
    if joined:
        r = links.db.one("SELECT name, data FROM remote WHERE service = 'zabbix' AND kind = 'host' AND ref = ?", joined["ref"])
        host, past = unify.stored_json(r["data"]) if r else {}, z.search(state="past", device=d["id"], now=now)
        out.update(joined=dict(joined, name=r["name"] if r else joined["ref"], link=z.host_link(joined["ref"]), groups=host.get("groups", []), off=bool(host.get("off"))),
                   problems=z.search(state="active", device=d["id"], now=now)["problems"][:20], past=past["problems"][:10], total=past["total"])
    return out


def _ports(links, d):
    """What the ports and the health say, in a few words. The page of the ports has the rest."""
    p = links.ports
    if not p or not p.on or not links.used():
        return None
    setup = p.setups().get(d["id"])
    if not setup:
        return {"ready": False}
    a = links.db.one("SELECT * FROM agent WHERE device = ?", d["id"]) or {}
    state, looks, bad = unify.stored_json(a.get("state")), {}, []
    for r in links.db.all("SELECT * FROM nic WHERE device = ? ORDER BY ifindex", d["id"]):
        st = json.loads(r["state"] or "{}")
        if st.get("port") and r["seen"] >= (state.get("read") or 0) - 1:
            look = st.get("look") or ("connected" if st.get("oper") == 1 else "empty")
            looks[look] = looks.get(look, 0) + 1
            if look in ("fault", "warning"):
                bad.append({"id": r["id"], "name": r["name"], "label": r["note"] or st.get("alias"), "look": look, "words": st.get("words", [])})
    hard, who = state.get("hardware") or {}, state.get("who") or {}
    health = [{k: x.get(k) for k in ("name", "status", "value", "unit", "text")} for x in state.get("health", [])]
    return {"ready": True, "worked": a.get("worked"), "error": a.get("error"), "looks": looks, "bad": sorted(bad, key=lambda b: b["look"] != "fault")[:10], "health": [x for x in health if x["status"] in ("attention", "problem")], "checked": len(health),
            "facts": [[k, v] for k, v in (("Manufacturer", hard.get("maker")), ("Model", hard.get("model")), ("Serial number", hard.get("serial")), ("Firmware", hard.get("version"))) if v], "uptime": who.get("uptime")}


def _traps(links, key):
    return links.db.all("SELECT id, time, last, count, title, severity FROM trap WHERE device = ? ORDER BY last DESC LIMIT 5", key) if links.traps and links.traps.on and links.used() else None


def _runs(app, who, d, now):
    """The tests that were aimed at this device and that this person may see, newest first."""
    names = {x.lower() for x in (d["address"], unify.plain_ip(d["address"]), unify.plain_ip(d["ip"])) if x}
    if not names:
        return []
    out = []
    for j in sorted(list(app.jobs.values()), key=lambda j: -j.started):
        if j.started < now - DAYS * 86400 or len(out) == 10:
            break
        if (j.owner == who["name"] or allowed(who, "all runs")) and names & aims(j.record()):
            x = j.summary()
            out.append({k: x[k] for k in ("id", "title", "started", "ended", "status", "status_text", "headline", "verdict", "owner")})
    return out


def aims(run):
    """The names and addresses that a test was aimed at."""
    out = set()
    values = run.get("values") if isinstance(run.get("values"), dict) else {}
    for word in str(run.get("command") or "").split() + [str((run.get("result") or {}).get("target") or "")] + " ".join(str(values.get(k) or "") for k in ("target", "targets", "ip", "name")).split():
        word = re.sub(r"^[a-z]+://", "", word.strip("'\"").lower()).split("/")[0]
        out |= {word, word.rsplit(":", 1)[0] if word.count(":") == 1 else word.strip("[]")}
    return out - {""}


def choose(app, who, key, body, now):
    """Somebody says on the device page which record belongs to it, or that the present one does not. Returns the device: another one, if this one was the same as an imported one."""
    links = app.links
    if not isinstance(body, dict) or set(body) != {"service", "ref"} or body["service"] not in ("netbox", "zabbix", "glpi") or not isinstance(body["ref"], (str, type(None))):
        raise UserError("bad request")
    name, ref = body["service"], body["ref"]
    if not links.services[name].on:
        raise UserError("that connection is turned off")
    if name == "glpi":
        ref = ref or unify.linked(links, name)[1].get(key)
        if ref:                                            # this pair does not belong together; the asset may still belong to another device
            if body["ref"]:
                return inventory.associate(links, who["name"], {"ref": ref, "device": key}, now)
            inventory.ignore(links, who["name"], {"device": key, "ref": ref, "on": True}, now)
        return key
    if ref is None:
        now_joined = unify.linked(links, name)[1].get(key)
        if now_joined:
            unify.choose(links, name, now_joined, None, now)
    else:
        unify.pair_by_hand(links, name, {"ref": ref, "device": key}, now)
    links.hurry(links.services[name])                      # so that the differences and the ports fit again
    return key


def case(app, cid, now):
    """What the other systems knew at the time of an incident."""
    links, store = app.links, app.monitor.store
    c = store.one("SELECT * FROM cases WHERE id = ?", cid)
    if not c or not links.used() and not (links.logs and links.logs.on):
        return {"now": now, "problems": [], "traps": [], "devices": []}
    keys = unify.devices_of(links, unify.keys_of(store, c))
    whose = sorted(set().union(*keys.values() or [set()]))[:20]
    names = {d["id"]: d["name"] for d in store.all("SELECT id, name FROM device")}
    z, n, t, problems = links.services.get("zabbix"), links.services.get("netbox"), links.traps, []
    if z and z.on:
        people = z._people()
        problems = [z.shown(p, *people) for p in unify.problems_of(links, c)]
    records, mine = (n.records(), unify.linked(links, "netbox")[1]) if n and n.on else ({}, {})
    out = []
    for k in whose:
        r = records.get(mine.get(k))
        out.append({"id": k, "name": names.get(k, ""), "record": n.thing(r)["about"] if r else "", "where": ", ".join(str(v) for v in (r.get("room"), r.get("rack") and "rack %s" % r["rack"]) if v) if r else "", "link": n.link(mine[k]) if r else ""})
    traps = [dict(x, device=k, device_name=names.get(k, "")) for k in whose for x in t.during(k, c["start"], c["end"] or now)] if t and t.on else []
    logs = None
    if links.logs and links.logs.on:
        start, end = int(c["start"]) - 600, int(min(now, (c["end"] or now) + 600)) + 1
        logs = {"lines": links.logs.around(whose, start, end), "from": start, "to": end}
    return {"now": now, "problems": problems, "traps": sorted(traps, key=lambda x: x["time"])[:20], "devices": out, "logs": logs}


def ports(links, page):
    """Add what NetBox and Zabbix say about each port to the page of the ports."""
    if not page.get("ports") and not page.get("others") or not links.used():
        return page
    n, z, key = links.services.get("netbox"), links.services.get("zabbix"), page["device"]["id"]
    rows = page["ports"] + page["others"]
    by = {port_key(p["name"]): p for p in rows}
    if n and n.on:
        ref = unify.linked(links, "netbox")[1].get(key)
        for name, x in (n.nic_of(ref) if ref else {}).items():
            if name in by:
                by[name]["netbox"] = {k: x.get(k) for k in ("name", "text", "label", "vlan", "far", "link")}
    if z and z.on:
        page["problems"] = []
        for x in z.search(state="active", device=key)["problems"]:
            p = next((by[k] for k in map(port_key, re.findall(r"[A-Za-z][A-Za-z-]*\s?\d+(?:[/.:]\d+)*", x["name"])) if k in by), None)
            x = dict({k: x[k] for k in ("event", "name", "status", "level", "start", "end", "means")}, port=p["id"] if p else None)
            page["problems"].append(x)
    return page
