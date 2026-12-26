"""The search in the header: one word finds devices, incidents, tickets, places, services, tools and help.

Every group is searched only for somebody who may open its page, and only in what that person may see there. Addresses,
serial numbers and persons are therefore never found by somebody whose account does not show them.
"""
import re
from urllib.parse import quote

from . import guide, incidents, inventory, unify
from .permissions import allowed

MOST, SHORTEST = 6, 2
FIELDS = {"address": "Address", "ip": "Address", "mac": "Hardware address", "location": "Location", "department": "Department", "serial": "Serial number", "asset": "Asset tag", "maker": "Manufacturer", "model": "Model", "user": "Assigned user", "os": "Operating system", "name": "Name", "text": "Description"}
FACTS = ("serial", "asset", "maker", "model", "os", "user", "location", "department")
MAC = re.compile(r"^[0-9a-f]{1,4}(?:[:.-][0-9a-f]{1,4})+$")


def like(word):
    return "%" + re.sub(r"([\\%_])", r"\\\1", word) + "%"


def plain_mac(text):
    return re.sub(r"[^0-9a-f]", "", str(text or "").lower())


def _devices(c, words):
    """Every word has to fit something about the device, whichever system says it."""
    store, links, people, hits = c.monitor.store, c.app.links, allowed(c.who, "people"), None
    db = links.db if links.used() else None
    on = lambda name: name in links.services and links.services[name].on
    joined = {name: unify.linked(links, name)[0] for name in ("netbox", "glpi", "zabbix") if db and on(name)}
    facts = [f for f in FACTS if people or f not in inventory.PRIVATE]
    why = {}

    def note(found, device, field, value):
        found.add(device)
        why.setdefault(device, [])
        if value and (FIELDS[field], value) not in why[device]:
            why[device].append((FIELDS[field], value))
    for w in words:
        found, p = set(), like(w)
        cond, values = " OR ".join("%s LIKE ? ESCAPE '\\'" % f for f in ("name", "address", "ip", "location", "department", "text")), [p] * 6
        if len(plain_mac(w)) >= 4 and (MAC.match(w) or re.match(r"^[0-9a-f]{12}$", w)):
            cond += " OR replace(mac, ':', '') LIKE ?"
            values.append("%" + plain_mac(w) + "%")
        for d in store.all("SELECT * FROM device WHERE state != 'ignored' AND (%s) LIMIT 2000" % cond, *values):
            fit = next((f for f in ("name", "address", "ip", "location", "department", "text") if w in str(d[f] or "").lower()), "mac")
            note(found, d["id"], fit, "" if fit in ("name", "text") else d[fit])
        if db:
            born = links.born()
            for r in db.all("SELECT device, born, field, value FROM fact WHERE field IN (%s) AND value LIKE ? ESCAPE '\\' LIMIT 2000" % ",".join("?" * len(facts)), *(facts + [p])) if on("glpi") else ():
                if born.get(r["device"]) == r["born"]:
                    note(found, r["device"], r["field"], r["value"])
            for name, refs in joined.items():
                keys = {"netbox": {"serial": "serial", "asset": "asset", "maker": "maker", "model": "model", "location": "site", "department": "department", "address": "address"}, "glpi": {f: f for f in facts}, "zabbix": {"address": "address"}}[name]
                for r in db.all("SELECT ref, name, data FROM remote WHERE service = ? AND kind = ? AND (name LIKE ? ESCAPE '\\' OR data LIKE ? ESCAPE '\\') LIMIT 2000", name, "host" if name == "zabbix" else "record", p, p):
                    if r["ref"] in refs:                   # the text around the values and what this person may not see do not count
                        data = unify.stored_json(r["data"])
                        fit = next(((f, str(data[k])) for f, k in keys.items() if w in str(data.get(k) or "").lower()), None) or (w in r["name"].lower() and ("name", r["name"]))
                        if fit:
                            note(found, refs[r["ref"]], *fit)
            for r in db.all("SELECT device, state FROM agent WHERE state LIKE ? ESCAPE '\\' LIMIT 2000", p) if links.ports and links.ports.on else ():
                hard = unify.stored_json(r["state"]).get("hardware") or {}
                fit = next((f for f in ("serial", "model", "maker") if w in str(hard.get(f) or "").lower()), None)
                if fit:
                    note(found, r["device"], fit, hard[fit])
        hits = found if hits is None else hits & found
    if not hits:
        return [], 0
    marks, chosen = ",".join(map(str, sorted(hits)[:5000])), " ".join(words)
    rows = store.all("SELECT id, name, category, address, ip, location, department FROM device WHERE id IN (%s) AND state != 'ignored' ORDER BY name COLLATE NOCASE" % marks)
    rows.sort(key=lambda d: (d["name"].lower() != chosen, not d["name"].lower().startswith(words[0]), words[0] not in d["name"].lower()))
    return [{"title": d["name"], "text": ", ".join(x for x in (d["address"] or d["ip"], d["location"], d["department"]) if x), "why": ["%s: %s" % x for x in why.get(d["id"], []) if x[1] not in (d["address"], d["ip"], d["location"], d["department"])][:2],
             "link": "#/devices/%d" % d["id"], "icon": d["category"], "key": "device:%d" % d["id"]} for d in rows[:MOST]], len(rows)


def _incidents(c, words):
    found = incidents.search(c.monitor.store, c.names, c.technical, " ".join(words), now=c.now)
    return [{"title": i["title"], "text": "Incident %d, %s" % (i["id"], {"open": "going on", "recovered": "over", "resolved": "resolved"}[i["state"]]) + (", " + i["site_name"] if i["site_name"] else ""), "time": i["start"], "link": "#/incidents/%d" % i["id"], "icon": "pulse", "key": "incident:%d" % i["id"]} for i in found["incidents"][:MOST]], found["total"]


def _tickets(c, words):
    x = c.app.links.services.get("desk")
    if not x or not x.on or not c.app.links.used():
        return [], 0
    found = x.search(c.names, " ".join(words), "all", now=c.now)
    return [{"title": t["subject"], "text": "Ticket %s, %s" % (t["number"] or "without a number yet", t["state_text"]), "link": "#/tickets/%d" % t["id"], "icon": "mail", "key": "ticket:%d" % t["id"]} for t in found["tickets"][:MOST]], found["total"]


def _problems(c, words):
    x = c.app.links.services.get("zabbix")
    if not x or not x.on or not c.app.links.used():
        return [], 0
    found = x.search(" ".join(words), now=c.now)
    return [{"title": p["name"], "text": "Zabbix, %s" % p["level"], "link": "#/zabbix/%s" % p["event"], "icon": "chart", "key": "zabbix:%s" % p["event"]} for p in found["problems"][:MOST]], found["total"]


def _fits(words, *texts):
    text = " ".join(str(t or "") for t in texts).lower()
    text += " " + text.replace("-", "")                    # "wifi" finds "Wi-Fi", and "email" finds "e-mail"
    return all(w in text for w in words)


def _cut(rows):
    return rows[:MOST], len(rows)


def _places(c, words):
    """Locations of their own NetMedic, and the locations and departments that are entered with the devices."""
    out = []
    about = {r["id"]: r for r in c.monitor.store.all("SELECT id, text, department FROM site")}
    for key, name in c.names.items():
        r = about.get(key, {})
        if name and _fits(words, name, r.get("text"), r.get("department")):
            out.append({"title": name, "text": r.get("text") or "Location", "link": "#/sites", "icon": "destination", "key": "site:%d" % key})
    if allowed(c.who, "devices"):
        for field, label in (("location", "Location"), ("department", "Department")):
            for r in c.monitor.store.all("SELECT %s AS name, count(*) AS n FROM device WHERE state = 'known' AND %s != '' GROUP BY %s COLLATE NOCASE ORDER BY 1 COLLATE NOCASE" % ((field,) * 3)):
                if _fits(words, r["name"]):
                    out.append({"title": r["name"], "text": "%s with %d device%s" % (label, r["n"], "" if r["n"] == 1 else "s"), "link": "#/devices?%s=%s" % (field, quote(r["name"])), "icon": "destination" if field == "location" else "user", "key": "%s:%s" % (field, r["name"])})
    return _cut(out)


def _services(c, words):
    rows = [s for s in c.app.services().values() if _fits(words, s["name"], s["category"], s["description"], *([s["address"]] if allowed(c.who, "services") else []))]
    problem = {"vpn": "vpn", "website": "website", "printer": "printer", "share": "share", "phone": "calls"}
    return _cut([{"title": s["name"], "text": s["description"] or s["category"] or "Saved service", "link": "#/solve/%s?service=%s" % (problem.get(s["type"], "app"), s["id"]), "icon": s["icon"], "key": "service:%s" % s["id"]} for s in sorted(rows, key=lambda s: s["name"].lower())])


def _tools(c, words):
    rows = [x for x in c.app.commands["commands"] if _fits(words, x["name"], x["help"], x["about"])]
    rows.sort(key=lambda x: (x["name"] != words[0], not x["name"].startswith(words[0])))
    return _cut([{"title": x["name"], "text": x["help"], "link": "#/run/" + x["name"], "icon": "tools", "key": "tool:" + x["name"]} for x in rows])


def _help(c, words):
    d = guide.describe_help(False)
    rows = [{"title": t["title"], "text": "Help", "link": "#/help?q=" + quote(t["title"]), "icon": "help", "key": "help:" + t["title"]} for t in d["topics"] if _fits(words, t["title"], t["text"])]
    rows += [{"title": g["word"], "text": g["short"], "link": "#/help?q=" + quote(g["word"]), "icon": "help", "key": "help:" + g["word"]} for g in d["glossary"] if _fits(words, g["word"], g["short"])]
    rows.sort(key=lambda r: (r["title"].lower() != " ".join(words), not r["title"].lower().startswith(words[0])))
    return _cut(rows)


# (id, heading, permission, is it about this installation itself, function)
GROUPS = [("devices", "Devices", "devices", True, _devices), ("incidents", "Incidents", "read", False, _incidents), ("tickets", "Tickets", "technical details", True, _tickets), ("problems", "Problems in Zabbix", "technical details", True, _problems), ("places", "Locations and departments", "read", False, _places),
          ("services", "Services", "solve", True, _services), ("tools", "Diagnostic tools", "tools", True, _tools), ("help", "Help", "read", False, _help)]


def search(c, text):
    """{"groups": [{"id", "label", "rows", "total", "all": address of the page with all of them}]}"""
    text = re.sub(r"\s+", " ", text or "").strip().lower()[:100]
    words = [w.lstrip("#") if re.match(r"^#\d+$", w) else w for w in text.split(" ")][:8] if len(text) >= SHORTEST or text.isdigit() else []
    out = []
    for key, label, need, here, find in GROUPS:
        if not words or not allowed(c.who, need) or here and not c.who.get("here", True) or not c.monitor.store and key not in ("services", "tools", "help"):
            continue
        rows, total = find(c, words)
        if rows:
            more = {"devices": "#/devices?q=", "incidents": "#/incidents?q=", "tickets": "#/tickets?state=all&q=", "problems": "#/zabbix?q=", "help": "#/help?q="}.get(key)
            out.append({"id": key, "label": label, "rows": rows, "total": total, "all": more + quote(text) if more and total > len(rows) else ""})
    return {"text": text, "groups": out, "now": c.now}
