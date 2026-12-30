"""The search in the header: one word finds devices, incidents, tickets, places, services, tools and help.

Every group is searched only for somebody who may open its page, and only in what that person may see there. Addresses,
serial numbers and persons are therefore never found by somebody whose account does not show them.
"""
import re
from urllib.parse import quote

from . import guide, incidents, inventory, merakiview, unify, virtview
from .permissions import allowed

MOST, SHORTEST = 6, 2
FIELDS = {"address": "Address", "ip": "Address", "mac": "Hardware address", "location": "Location", "department": "Department", "serial": "Serial number", "asset": "Asset tag", "maker": "Manufacturer", "model": "Model", "user": "Assigned user", "os": "Operating system", "name": "Name", "text": "Description"}
FACTS = ("serial", "asset", "maker", "model", "os", "user", "location", "department")
MAC = re.compile(r"^[0-9a-f]{1,4}(?:[:.-][0-9a-f]{1,4})+$")


def like(word):
    return "%" + re.sub(r"([\\%_])", r"\\\1", word) + "%"


def plain_mac(text):
    return re.sub(r"[^0-9a-f]", "", str(text or "").lower())


def spoken(text):
    """What somebody has typed, as words. A hardware address is one word however it is written, and "ext. 2235" means the number."""
    bare = re.sub(r"[\s:.-]", "", text)
    if re.match(r"^[0-9a-f]{12}$", bare) and (re.search(r"[a-f:.-]", text) or " " in text):
        return [":".join(bare[i:i + 2] for i in range(0, 12, 2))]
    if re.match(r"^[0-9a-f]{2}(?: [0-9a-f]{2}){2,4}$", text):
        return [text.replace(" ", ":")]
    m = re.match(r"^(?:ext\.?|extension|x)\s*#?(\d{2,8})$", text)
    return [m.group(1)] if m else text.split(" ")


def _cloud(c):
    """What Cisco Meraki has reported, for somebody who may see it, or None."""
    x = c.app.links.services.get("meraki")
    return merakiview.View(c.app, c.now, allowed(c.who, "people")) if x and x.on and x.used() and allowed(c.who, "technical details") else None


def _acts(c, rows):
    """What can be done with a device right from the search: {device: {"address", "glpi", "meraki", "at"}}."""
    links, view, ids = c.app.links, _cloud(c), {d["id"] for d in rows}
    out = {d["id"]: {"address": d["address"] or d["ip"] or ""} for d in rows}
    glpi = links.services.get("glpi")
    if glpi and glpi.on and links.used() and allowed(c.who, "technical details"):
        for ref, d in unify.linked(links, "glpi")[0].items():
            if d in ids:
                out[d]["glpi"] = glpi.link(ref)
    if view:
        for part, d in view.linked().items():
            if d in ids:
                out[d]["meraki"] = part
        macs = {m: d["id"] for m, d in view.own().items() if d["id"] in ids}
        if macs:
            for r in view.db.all("SELECT mac, serial, port, wired, ssid, vlan FROM client WHERE online = 1 AND mac IN (%s) ORDER BY last" % ",".join("?" * len(macs)), *macs):
                dev = view.refs("dev").get(r["serial"])
                if dev:
                    out[macs[r["mac"]]]["at"] = {"part": dev["id"], "port": r["port"] if r["wired"] else "", "text": "%s, port %s" % (dev["name"], r["port"]) if r["wired"] else "Wireless at %s" % dev["name"]}
    return out


def _cloudy(c, words):
    """Devices, ports, clients and VLANs of Cisco Meraki that are not devices of the list."""
    view = _cloud(c)
    if not view:
        return [], 0
    text, out, mine = " ".join(words), [], view.linked()
    for r in view.devices({"q": text}):
        if r["id"] not in mine:
            out.append({"title": r["name"], "text": ", ".join(x for x in (r["model"], r["ip"], r["net"]) if x), "why": ["Serial number: " + r["serial"]] if text in r["serial"].lower() else [], "link": "#/meraki/devices/%d" % r["id"], "icon": {"appliance": "firewall", "switch": "switch", "wireless": "access_point"}.get(r["type"], "other"), "key": "meraki:%d" % r["id"], "acts": {"trace": "m:%d" % r["id"], "meraki": r["id"]}})
    m = re.match(r"^(?:vlan|vlan id)\s*(\d{1,4})$", text)
    for r in view.vlans({"q": m.group(1) if m else text}) if text else ():
        if not m or r["vlan"] == int(m.group(1)):
            out.append({"title": r["name"] if r["known"] else "VLAN %s" % r["vlan"], "text": ", ".join(x for x in ("VLAN %s" % r["vlan"], r["subnet"], r["net"], "%d connected" % r["clients"]) if x), "link": "#/meraki/clients?vlan=%s&net=%s" % (r["vlan"], quote(r["netref"])), "icon": "destination", "key": "vlan:%s/%s" % (r["netref"], r["vlan"])})
    own = view.own()
    found = view.client_page({"q": text}, "-status", 0, 300)["rows"]
    rows = [r for r in found if r["mac"] not in own]
    for r in rows:
        where = "%s, port %s" % (r["at"], r["port"]) if r["wired"] and r["at"] else "Wireless at %s" % r["at"] if r["at"] else ""
        out.append({"title": r["name"], "text": ", ".join(x for x in (r["ip"], where) if x), "why": ["Hardware address: " + r["mac"]] + (["Used by: " + r["user"]] if r["user"] and text in r["user"].lower() else []), "link": "#/meraki/clients?net=%s&mac=%s" % (quote(r["netref"]), r["mac"]), "icon": "workstation", "key": "client:" + r["mac"], "acts": {"trace": "client?net=%s&mac=%s" % (quote(r["netref"]), r["mac"]), "address": r["ip"]}})
    bare = re.sub(r"[^0-9a-f]", "", text)
    if len(bare) >= 4 and re.match(r"^[0-9a-f:. -]+$", text):          # a device that only tried to connect is nobody's client
        shown = {r["mac"] for r in found}
        for r in view.db.all("SELECT net, mac, sum(n) AS n FROM fail WHERE replace(mac, ':', '') LIKE ? GROUP BY net, mac LIMIT 20", "%" + bare + "%"):
            if r["mac"] not in shown and r["net"] in view.refs("net"):
                out.append({"title": view.called(r["mac"]), "text": "Cannot connect to the wireless network of %s, %d failed attempts" % (view.net(r["net"])["name"], r["n"]), "why": ["Hardware address: " + r["mac"]], "link": "#/meraki/failures?net=%s&mac=%s&one=1" % (quote(r["net"]), r["mac"]), "icon": "wifi", "key": "failed:%s/%s" % (r["net"], r["mac"])})
    from .merakiroutes import _ports
    if words:
        port = re.search(r"(?:^|\s)port\s+(\S+)$", text)
        some_ = [r for r in _ports(view, {"q": text[:port.start()].strip(" ,") if port else text}, "name", 0, 300)["rows"] if not port or str(r["port"]).lower() == port.group(1)] if not port or port.start() else []
        for r in some_:
            named = text in r["name"].lower() or port
            if named:                                      # a port that is only found by what is connected there is not shown again
                out.append({"title": "%s, port %s" % (r["switch"], r["port"]), "text": ", ".join(x for x in (r["name"], r["state"], ", ".join(k["name"] for k in r["clients"][:2])) if x), "link": "#/meraki/devices/%d?port=%s" % (r["switchid"], quote(str(r["port"]))), "icon": "switch", "key": "port:%d/%s" % (r["switchid"], r["port"])})
    return _cut(out)


def _guests(c, words):
    """Virtual machines and containers, also by their number."""
    v = c.app.links.virtual
    if not v or not v.used() or not allowed(c.who, "technical details"):
        return [], 0
    view = virtview.View(c.app, c.now)
    text = re.sub(r"^(?:vm|ct|vmid|vm id)\s*#?(?=\d+$)", "", " ".join(words))
    rows = [r for r in (view.guest(p) for p in v.db.parts("guest")) if _fits(text.split(" "), r["name"], r["vmid"], r["node"], " ".join(r["ips"] or []), " ".join(r["macs"] or []))]
    rows.sort(key=lambda r: (str(r["vmid"]) != text, r["name"].lower() != text, r["name"].lower()))
    return _cut([{"title": r["name"], "text": "%s %s, %s" % ("Container" if r["type"] == "lxc" else "Virtual machine", r["vmid"], r["state"]), "link": "#/virtual/guests/%d" % r["id"], "icon": "server", "key": "guest:%d" % r["id"], "acts": {"trace": "v:%d" % r["id"]}} for r in rows])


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
    acts = _acts(c, rows[:MOST])
    return [{"title": d["name"], "acts": dict(acts[d["id"]], device=d["id"]), "text": ", ".join(x for x in (d["address"] or d["ip"], d["location"], d["department"], acts[d["id"]].get("at", {}).get("text")) if x), "why": ["%s: %s" % x for x in why.get(d["id"], []) if x[1] not in (d["address"], d["ip"], d["location"], d["department"])][:2],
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
GROUPS = [("devices", "Devices", "devices", True, _devices), ("cloud", "Cisco Meraki", "devices", True, _cloudy), ("guests", "Virtual machines and containers", "devices", True, _guests), ("incidents", "Incidents", "read", False, _incidents), ("tickets", "Tickets", "technical details", True, _tickets), ("problems", "Problems in Zabbix", "technical details", True, _problems), ("places", "Locations and departments", "read", False, _places),
          ("services", "Services", "solve", True, _services), ("tools", "Diagnostic tools", "tools", True, _tools), ("help", "Help", "read", False, _help)]


def search(c, text):
    """{"groups": [{"id", "label", "rows", "total", "all": address of the page with all of them}]}"""
    text = re.sub(r"\s+", " ", text or "").strip().lower()[:100]
    words = [w.lstrip("#") if re.match(r"^#\d+$", w) else w for w in spoken(text)][:8] if len(text) >= SHORTEST or text.isdigit() else []
    out = []
    for key, label, need, here, find in GROUPS:
        if not words or not allowed(c.who, need) or here and not c.who.get("here", True) or not c.monitor.store and key not in ("services", "tools", "help"):
            continue
        rows, total = find(c, words)
        if rows:
            more = {"devices": "#/devices?q=", "incidents": "#/incidents?q=", "tickets": "#/tickets?state=all&q=", "problems": "#/zabbix?q=", "help": "#/help?q="}.get(key)
            out.append({"id": key, "label": label, "rows": rows, "total": total, "all": more + quote(text) if more and total > len(rows) else ""})
    return {"text": text, "groups": out, "now": c.now}
