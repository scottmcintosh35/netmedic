"""Widgets about devices and ports, and about the systems that NetMedic is connected with."""
import json
import re

from . import traps
from .devices import UNSEEN
from .monitoring import PERIODS
from .ports import PERIODS as PORT_PERIODS
from .widgets import GROUPS, RANK, off, widget, worst
from .widgetsnet import MINUTE_TEXT

DEVICES = ("device", "group", "place", "department")
STATE = {"online": "healthy", "offline": "problem", "resting": "untested", "unknown": "untested", "never": "untested", "inventory": "untested", "awaiting": "untested", "located": "untested", "first": "untested"}
CHOICE = lambda key, label, *choices: {"key": key, "label": label, "kind": "choice", "choices": [list(c) for c in choices], "default": choices[0][0]}          # noqa: E731


def connection(r, name, title):
    """(service, None), or (None, what to show instead)."""
    x = r.service(name)
    return (x, None) if x else (None, off("%s is not connected." % title, "#/settings/connections?show=" + name if r.may("connections") else None, "Set it up"))


def stale(state):
    """What a widget says when the other system could not be reached lately. The values stay, with their age."""
    return {"asof": state["worked"], "trouble": state["error"] or ""} if state.get("error") else {"asof": state["worked"]}


# --- devices ------------------------------------------------------------------------------------------------------------

@widget("devices", "Device availability", "Devices and ports", "How many devices are online, and which ones are not.", need="devices", size=(4, 4), filters=DEVICES, icon="server",
        options=[CHOICE("show", "List", ("offline", "Only devices that are offline"), ("all", "All devices"), ("important", "Only watched devices"))])
def devices(r, f, o):
    rows = r.devices(f)
    count = lambda s: sum(d["status"] == s for d in rows)
    if not rows:
        return off("No device fits." if f else "The list of devices is empty.", "#/devices", "Devices")
    listed = [d for d in rows if (d["status"] == "offline" if o["show"] == "offline" else d["important"] if o["show"] == "important" else True)]
    listed.sort(key=lambda d: (RANK[STATE[d["status"]]], d["name"].lower()))
    return {"shape": "list", "figures": [{"label": "Online", "value": count("online"), "status": "healthy"}, {"label": "Offline", "value": count("offline"), "status": "problem" if count("offline") else "untested"}, {"label": "Off as expected", "value": count("resting"), "status": "untested"}, {"label": "Not known", "value": count("unknown"), "status": "untested"}] + [{"label": "Never seen", "value": n, "status": "untested"} for n in [sum(map(count, UNSEEN))] if n],
            "rows": [{"status": STATE[d["status"]], "title": d["name"], "text": ", ".join(x for x in (d["location"], d["department"]) if x), "note": d["status_text"], "time": d["last"] if d["status"] == "offline" else None, "link": "#/devices/%d" % d["id"]} for d in listed[:40]], "total": len(listed),
            "good": o["show"] == "offline", "empty": "No device is offline." if o["show"] == "offline" else "No device fits.", "link": "#/devices"}


@widget("inventory", "Device inventory summary", "Devices and ports", "How many devices there are of each kind, location or department.", need="devices", size=(4, 4), filters=("group", "place", "department"), icon="inventory",
        options=[CHOICE("by", "Count by", ("category", "Kind"), ("location", "Location"), ("department", "Department"))])
def inventory(r, f, o):
    rows, found, names = r.devices(f), {}, dict(GROUPS)
    for d in rows:
        found[d[o["by"]]] = found.get(d[o["by"]], 0) + 1
    label = lambda v: names.get(v, v) if o["by"] == "category" else v or "Not entered"
    link = lambda v: "#/devices" + ("?%s=%s" % (o["by"], re.sub(r"[^\w.-]", lambda m: "".join("%%%02X" % b for b in m.group().encode()), v)) if v and o["by"] != "category" else "")
    return {"shape": "bars", "unit": "", "max": max(found.values()) if found else 1, "rows": [{"name": label(k), "value": n, "link": link(k)} for k, n in sorted(found.items(), key=lambda x: (-x[1], label(x[0]).lower()))][:40], "figures": [{"label": "Devices", "value": len(rows), "unit": ""}], "empty": "The list of devices is empty.", "link": "#/devices"}


@widget("departments", "Department summaries", "Locations", "Devices, incidents and availability for each department.", need="devices", size=(6, 4), icon="user")
def departments(r, f, o):
    rows = {}
    row = lambda name: rows.setdefault(name.lower(), {"name": name, "devices": 0, "online": 0, "offline": 0, "open": 0, "months": []})
    owner = {}
    for d in r.devices():
        if d["department"]:
            x = row(d["department"])
            owner[d["id"]] = x
            x["devices"] += 1
            x["online"] += d["status"] == "online"
            x["offline"] += d["status"] == "offline"
    for p in r.places()["sites"]:
        if p["department"]:
            x = row(p["department"])
            if p["month"] is not None:
                x["months"].append(p["month"])
    places = r.departments()
    for c in r.cases():
        head, _, rest = c["root"].partition(":")
        x = owner.get(int(rest.split(":")[0])) if head in ("device", "port") and rest.split(":")[0].isdigit() else rows.get((places.get(c["site"]) or "").lower())
        if x:
            x["open"] += 1
    return {"shape": "table", "head": ["Department", "Devices", "Online", "Offline", "Open incidents", "Available, 30 days"], "empty": "No device and no location has a department yet.",
            "rows": [[{"text": x["name"]}, {"v": x["devices"]}, {"v": x["online"]}, {"v": x["offline"], "status": "problem" if x["offline"] else None}, {"v": x["open"], "status": "problem" if x["open"] else None}, {"v": round(sum(x["months"]) / len(x["months"]), 3) if x["months"] else None, "unit": "%"}] for _, x in sorted(rows.items())[:60]]}


@widget("find", "Device search", "Devices and ports", "Find a device by its name, address, serial number or place.", need="devices", size=(4, 2), icon="search")
def find(r, f, o):
    return {"shape": "find", "text": "Name, address, serial number or location", "link": "#/devices?q="}


# --- SNMP -----------------------------------------------------------------------------------------------------------------

def agents(r, f, *groups):
    """[(device, agent, state)] of the devices that are read with SNMP and fit the filters, or None if SNMP is not used."""
    ports = r.links.ports
    if not ports or not ports.on or not r.links.used():
        return None

    def read():
        setups = ports.setups()
        return {a["device"]: (a, json.loads(a["state"] or "{}")) for a in r.links.db.all("SELECT * FROM agent") if a["device"] in setups}
    found = r.once("agents", read)
    known = [d for d in r.devices(f) if d["id"] in found and (f.get("group") or f.get("device") or not groups or d["category"] in groups)]
    return [(d,) + found[d["id"]] for d in known]


def no_snmp(r):
    return off("No device is read with SNMP yet.", "#/settings/connections?show=snmp" if r.may("connections") else "#/devices", "Set it up")


def nics(r, found):
    """{device: [(row, state)]} of the real ports that the devices still have."""
    ids, read = [d["id"] for d, _, _ in found], {d["id"]: (st.get("read") or 0) for d, _, st in found}

    def rows(cond):
        out = {}
        for n in r.links.db.all("SELECT * FROM nic WHERE state IS NOT NULL%s ORDER BY ifindex, id" % cond):
            st = json.loads(n["state"])
            if st.get("port"):
                out.setdefault(n["device"], []).append((n, st))
        return out
    if not ids:
        return {}
    every = rows(" AND device IN (%s)" % ",".join(map(str, ids))) if len(ids) < 4 and "nics" not in r.kept else r.once("nics", lambda: rows(""))          # several widgets of one page ask for the same
    mine = {k: [(n, st) for n, st in every.get(k, ()) if n["seen"] >= read[k] - 1] for k in ids}
    return {k: v for k, v in mine.items() if v}


def chosen_ports(r, found):
    """The ports that count for the traffic of the network: those that lead to other network devices; without any, all of a single device."""
    ports, out, every = r.links.ports, [], nics(r, found)
    for d, _, _ in found:
        mine = every.get(d["id"], [])
        up = [x for x in mine if ports.uplink(*x) or ports.is_important(*x)]
        out += [(d, n, st) for n, st in (up or (mine if len(found) == 1 else []))]
    return out


@widget("traffic", "Network traffic", "Performance", "How much data goes through the uplinks of the switches and routers.", need="devices", size=(6, 4), filters=DEVICES + ("range",), icon="chart")
def traffic(r, f, o):
    found, period = agents(r, f), f.get("range", "24h")
    if not found:
        return no_snmp(r) if found is None or not f else off("No device that fits is read with SNMP.", "#/devices", "Devices")
    picked = chosen_ports(r, found)
    if not picked:
        return off("No port is known that leads to another network device. Mark one as an uplink on the page of the switch, or choose one device for this widget.", "#/devices/%d" % found[0][0]["id"], "Open a switch")
    start, step = r.now - PORT_PERIODS[period][1], PORT_PERIODS[period][2]
    marks = ",".join(str(n["id"]) for _, n, _ in picked[:500])
    if step:
        rows = r.links.db.all("SELECT t, sum(i) AS i, sum(o) AS o FROM (SELECT start / ? * ? AS t, sum(input) * 8 / nullif(sum(secs), 0) AS i, sum(output) * 8 / nullif(sum(secs), 0) AS o FROM traffic_slot WHERE nic IN (%s) AND start >= ? GROUP BY nic, 1) GROUP BY t ORDER BY t" % marks, step, step, start - step)
        gap = 2.5 * step
    else:
        step = max([60] + [2 * (a and r.links.ports.setups().get(d["id"], {}).get("every") or r.links.ports.set["every"]) for d, a, _ in found])
        rows = r.links.db.all("SELECT t, sum(i) AS i, sum(o) AS o FROM (SELECT CAST(time / ? AS INTEGER) * ? AS t, sum(input * secs) / nullif(sum(secs), 0) AS i, sum(output * secs) / nullif(sum(secs), 0) AS o FROM traffic WHERE nic IN (%s) AND time >= ? GROUP BY nic, 1) GROUP BY t ORDER BY t" % marks, step, step, start)
        gap = 2.5 * step
    if not any(x["i"] is not None for x in rows):
        return off("No traffic was measured in %s." % MINUTE_TEXT[period])
    return {"shape": "lines", "unit": "bit/s", "label": "Traffic", "series": [{"name": "Received", "points": [[x["t"], x["i"]] for x in rows]}, {"name": "Sent", "points": [[x["t"], x["o"]] for x in rows]}], "start": start, "end": r.now, "gap": gap,
            "note": "%s, in %s.%s" % (picked[0][0]["name"] + ", " + picked[0][1]["name"] if len(picked) == 1 else "Sum of %d ports" % len(picked), MINUTE_TEXT[period], " What passes several of them counts several times." if len({d["id"] for d, _, _ in picked}) > 1 else ""),
            "asof": min(a["worked"] or 0 for _, a, _ in found) or None, "link": "#/devices/%d/ports" % picked[0][0]["id"] if len(found) == 1 else "#/devices"}


@widget("bandwidth", "Bandwidth utilization", "Performance", "The ports that are used the most, as a share of their speed.", need="devices", size=(6, 4), filters=DEVICES + ("range",), icon="gauge")
def bandwidth(r, f, o):
    found, period = agents(r, f), f.get("range", "24h")
    if not found:
        return no_snmp(r) if found is None or not f else off("No device that fits is read with SNMP.", "#/devices", "Devices")
    every, start = nics(r, found), r.now - PORT_PERIODS[period][1]
    names, rows = {d["id"]: d["name"] for d, _, _ in found}, []
    use = {x["nic"]: x for x in r.links.db.all("SELECT nic, sum(input) * 8 / nullif(sum(secs), 0) AS i, sum(output) * 8 / nullif(sum(secs), 0) AS o, max(top_in) AS ti, max(top_out) AS t_o, max(speed) AS speed FROM traffic_slot WHERE start >= ? GROUP BY nic", start - 300)}
    limit = r.links.ports.set["high"]
    for device, mine in every.items():
        for n, st in mine:
            u = use.get(n["id"])
            speed = u and (u["speed"] or st.get("speed"))
            if not speed or u["i"] is None and u["o"] is None:
                continue
            mean, top = 100.0 * max(u["i"] or 0, u["o"] or 0) / speed, 100.0 * max(u["ti"] or 0, u["t_o"] or 0) / speed
            rows.append({"name": "%s, %s" % (names[device], n["name"]) if len(names) > 1 else n["name"], "value": round(mean, 1), "top": round(min(100, top), 1), "status": "attention" if mean >= limit else None, "text": "peak %.0f%%%s" % (min(100, top), ", " + (n["note"] or st.get("alias")) if n["note"] or st.get("alias") else ""), "link": "#/devices/%d/ports?port=%d" % (device, n["id"])})
    rows.sort(key=lambda x: (-x["value"], -x["top"]))
    return {"shape": "bars", "unit": "%", "max": 100, "limit": limit, "rows": rows[:12], "note": "On average in %s, the busier direction counts." % MINUTE_TEXT[period], "empty": "No traffic was measured in %s." % MINUTE_TEXT[period], "asof": min(a["worked"] or 0 for _, a, _ in found) or None, "link": "#/devices"}


@widget("switches", "SNMP switch health", "Devices and ports", "Switches and routers: load, memory, temperature, ports with a link.", need="devices", size=(8, 4), filters=DEVICES, icon="switch")
def switches(r, f, o):
    found = agents(r, f, "switch", "router", "access_point")
    if not found:
        return no_snmp(r) if found is None else off("No switch or router is read with SNMP.", "#/devices", "Devices")
    every, tiles = nics(r, found), []
    for d, a, st in found:
        health, mine = st.get("health", []), every.get(d["id"], [])
        facts = [["Ports with a link", "%d of %d" % (sum(x.get("oper") == 1 for _, x in mine), len(mine))]] if mine else []
        for group, label in (("cpu", "Processor"), ("memory", "Memory"), ("temperature", "Temperature")):
            v = [h for h in health if h["group"] == group and h["value"] is not None]
            if v:
                top = max(v, key=lambda h: h["value"])
                facts.append([label, {"v": top["value"], "unit": top["unit"], "status": top["status"] if top["status"] in ("problem", "attention") else None}])
        bad = [h for h in health if h["status"] in ("problem", "attention")]
        status = "problem" if not a["worked"] or a["error"] else worst([h["status"] for h in health], "healthy")
        tiles.append({"title": d["name"], "icon": d["category"], "status": status, "words": "Cannot be read" if a["error"] or not a["worked"] else "%s: %s" % (bad[0]["name"], bad[0]["text"] or "needs a look") if bad else "No fault reported", "text": d["location"], "facts": facts, "asof": a["worked"], "old": bool(a["error"]), "link": "#/devices/%d/ports" % d["id"]})
    tiles.sort(key=lambda t: (RANK[t["status"]], t["title"].lower()))
    return {"shape": "tiles", "tiles": tiles[:60], "link": "#/devices"}


@widget("ports", "Switch port utilization", "Devices and ports", "How many ports of each switch are in use, and how many are free.", need="devices", size=(6, 4), filters=DEVICES, icon="ports")
def ports(r, f, o):
    found = agents(r, f, "switch", "router")
    if not found:
        return no_snmp(r) if found is None else off("No switch is read with SNMP.", "#/devices", "Devices")
    every, rows = nics(r, found), []
    for d, a, st in found:
        mine = every.get(d["id"], [])
        up = sum(x.get("oper") == 1 for _, x in mine)
        if mine:
            poe = st.get("poe") or {}
            rows.append({"name": d["name"], "value": round(100.0 * up / len(mine), 1), "text": "%d of %d in use, %d free%s" % (up, len(mine), len(mine) - up, ", power %.0f of %.0f W" % (poe["used"], poe["total"]) if poe.get("used") is not None and poe.get("total") else ""), "link": "#/devices/%d/ports" % d["id"]})
    return {"shape": "bars", "unit": "%", "max": 100, "rows": sorted(rows, key=lambda x: -x["value"])[:40], "empty": "The devices have not told about any ports.", "asof": min(a["worked"] or 0 for _, a, _ in found) or None, "link": "#/devices"}


@widget("interfaces", "Interface performance", "Performance", "Ports with their traffic, errors and lost data. The worst come first.", need="devices", size=(12, 4), filters=DEVICES, icon="ports")
def interfaces(r, f, o):
    found = agents(r, f)
    if not found:
        return no_snmp(r) if found is None or not f else off("No device that fits is read with SNMP.", "#/devices", "Devices")
    names, rows, limits = {d["id"]: d["name"] for d, _, _ in found}, [], r.links.ports.set
    day = {x["nic"]: x for x in r.links.db.all("SELECT nic, sum(errors) AS errors, sum(discards) AS discards FROM traffic_slot WHERE start >= ? GROUP BY nic", r.now - 86400)}
    for device, mine in nics(r, found).items():
        for n, st in mine:
            if st.get("oper") != 1:
                continue
            d = day.get(n["id"], {})
            bad = (d.get("errors") or 0) > 0 or (d.get("discards") or 0) > limits["discards"] or (st.get("used") or 0) >= limits["high"]
            rows.append(((not bad, -(d.get("errors") or 0), -(st.get("used") or 0)), [{"text": names[device], "link": "#/devices/%d" % device}, {"text": n["name"], "link": "#/devices/%d/ports?port=%d" % (device, n["id"]), "status": "attention" if bad else "healthy"}, {"text": n["note"] or st.get("alias") or ""},
                         {"rate": st.get("speed")}, {"rate": st.get("input")}, {"rate": st.get("output")}, {"v": st.get("used"), "unit": "%"}, {"v": round(d["errors"]) if d.get("errors") is not None else None}, {"v": round(d["discards"]) if d.get("discards") is not None else None}]))
    rows.sort(key=lambda x: x[0])
    return {"shape": "table", "head": ["Device", "Port", "Used for", "Speed", "Receives", "Sends", "Used", "Errors, 24 h", "Discarded, 24 h"], "rows": [x[1] for x in rows[:30]], "total": len(rows), "empty": "No port has a link.", "asof": min(a["worked"] or 0 for _, a, _ in found) or None, "link": "#/devices"}


@widget("ups", "UPS battery status", "Devices and ports", "Charge, remaining time and load of each UPS.", need="devices", size=(4, 4), filters=DEVICES, icon="battery")
def ups(r, f, o):
    found = agents(r, f)
    tiles = []
    for d, a, st in found or ():
        health = {h["key"]: h for h in st.get("health", [])}
        if "battery" not in health and "charge" not in health:
            continue
        facts = [[label, {"v": health[k]["value"], "unit": health[k]["unit"]}] for k, label in (("charge", "Charge"), ("runtime", "Lasts for"), ("load", "Load")) if health.get(k) and health[k]["value"] is not None]
        parts = [h for h in (health.get("output"), health.get("battery"), health.get("load")) if h]
        lead = min(parts, key=lambda h: RANK.get(h["status"], 2)) if parts else None
        tiles.append({"title": d["name"], "icon": "ups", "status": "problem" if a["error"] else lead["status"] if lead else "untested", "words": "Cannot be read" if a["error"] else lead["text"] or "No fault reported" if lead else "", "text": d["location"], "facts": facts, "share": health["charge"]["value"] if health.get("charge") else None, "asof": a["worked"], "old": bool(a["error"]), "link": "#/devices/%d/ports" % d["id"]})
    if not tiles:
        return no_snmp(r) if found is None else off("No UPS is read with SNMP.", "#/devices", "Devices")
    return {"shape": "tiles", "tiles": sorted(tiles, key=lambda t: (RANK[t["status"]], t["title"].lower()))[:30], "link": "#/devices"}


@widget("temperatures", "Device temperatures", "Devices and ports", "What the sensors of the devices measure.", need="devices", size=(4, 4), filters=DEVICES, icon="thermometer")
def temperatures(r, f, o):
    found, rows = agents(r, f), []
    for d, a, st in found or ():
        for h in st.get("health", []):
            if h["group"] == "temperature" and h["value"] is not None:
                rows.append({"status": "untested" if a["error"] else h["status"], "title": d["name"], "text": h["name"], "value": {"v": h["value"], "unit": h["unit"]}, "note": h["text"], "link": "#/devices/%d/ports" % d["id"]})
    if not rows:
        return no_snmp(r) if found is None else off("No device tells its temperature.", "#/devices", "Devices")
    rows.sort(key=lambda x: (RANK[x["status"]], -x["value"]["v"]))
    return {"shape": "list", "rows": rows[:40], "total": len(rows), "empty": "", "asof": min(a["worked"] or 0 for _, a, _ in found) or None, "note": "Whether a temperature is too high is what the device itself says.", "link": "#/devices"}


@widget("supplies", "Printer supplies", "Devices and ports", "Toner, ink and drums of the printers, the emptiest first.", need="devices", size=(4, 4), filters=DEVICES, icon="printer")
def supplies(r, f, o):
    found, rows = agents(r, f), []
    for d, a, st in found or ():
        for h in st.get("health", []):
            if h["group"] == "supply" and (h["value"] is not None or h["status"] in ("attention", "problem")):
                rows.append({"status": "untested" if a["error"] else h["status"], "title": d["name"], "text": h["name"], "value": {"v": h["value"], "unit": h["unit"]}, "note": h["text"], "link": "#/devices/%d/ports" % d["id"]})
    if not rows:
        return no_snmp(r) if found is None else off("No printer that is read with SNMP tells how much toner is left.", "#/devices", "Devices")
    rows.sort(key=lambda x: (x["value"]["v"] if x["value"]["v"] is not None else -1, x["title"].lower()))
    return {"shape": "list", "rows": rows[:40], "total": len(rows), "empty": "", "asof": min(a["worked"] or 0 for _, a, _ in found) or None, "note": "What the printers themselves say.", "link": "#/devices"}


@widget("networks", "Free addresses", "Devices and ports", "How full the networks are, the fullest first.", need="devices", size=(4, 4), icon="local")
def networks(r, f, o):
    from . import addressplan, settings
    rows = []
    for n in addressplan.view(r.app, settings.current(), r.now, False)["networks"]:
        c = n["count"]
        rows.append({"name": n["name"] or n["subnet"], "value": max(c["share"] or 0, c["pool_share"] or 0), "status": n["status"] if n["status"] != "healthy" else None, "text": "%d free%s" % (c["free"], ", %d of %d given out automatically" % (c["pool_used"], c["pool"]) if c["pool"] else ""), "link": "#/addresses?net=" + n["subnet"]})
    if not rows:
        return off("No network is known yet.", "#/addresses", "Addresses")
    return {"shape": "bars", "unit": "%", "max": 100, "rows": sorted(rows, key=lambda x: -x["value"])[:40], "note": "Taken, as far as NetMedic knows the devices.", "empty": "", "link": "#/addresses"}


@widget("phones", "Telephones", "Devices and ports", "Phones that are not connected, or whose connection has a fault.", need="devices", size=(4, 4), icon="phone")
def telephones(r, f, o):
    from . import voip
    some = voip.phones(r.app, r.now, False)
    if not some:
        return off("There is no phone in the list of devices.", "#/phones", "Phones")
    worse, rows = ("down", "power", "conflict", "vlan"), []
    for p in some:
        bad = [k for k in worse if k in p["flaws"]]
        if bad:
            rows.append({"status": "problem" if bad[0] in ("down", "conflict") else "attention", "title": p["name"], "text": voip.FLAWS[bad[0]], "note": "Extension " + p["extension"] if p["extension"] else "", "link": "#/phones?phone=%d" % p["id"]})
    rows.sort(key=lambda x: (RANK[x["status"]], x["title"].lower()))
    known = sum(bool(p["seat"]) for p in some)
    return {"shape": "list", "rows": rows[:40], "total": len(rows), "empty": "No fault is known.", "note": "The switch port is known of %d of %d phones. Calls and registrations are not known to NetMedic." % (known, len(some)), "link": "#/phones"}


@widget("traps", "Recent SNMP traps", "Connected systems", "Messages that devices have sent by themselves.", need="technical details", size=(6, 4), filters=("device", "severity", "range"), icon="bell")
def recent_traps(r, f, o):
    x = next((p for p in r.links.parts if p.name == "traps"), None)
    if not x or not x.on:
        return off("NetMedic does not receive SNMP traps.", "#/settings/connections?show=traps" if r.may("connections") else None, "Set it up")
    period = f.get("range", "7d")
    d = x.search(device=f.get("device"), severity="problem" if f.get("severity") == "problem" else "", days=PERIODS[period][1] / 86400.0)
    rows = [t for t in d["traps"] if f.get("severity") != "attention" or t["severity"] != "healthy"]
    return {"shape": "list", "rows": [{"status": t["severity"], "title": t["title"], "text": t["name"] or (t["source"] if r.technical else "A device that is not in the list"), "note": "%d times" % t["count"] if t["count"] > 1 else "", "time": t["last"], "link": "#/traps?id=%d" % t["id"]} for t in rows[:20]], "total": d["total"] if len(rows) == len(d["traps"]) else len(rows), "empty": "No message in %s." % MINUTE_TEXT[period], "note": "In %s." % MINUTE_TEXT[period], "link": "#/traps"}


# --- connected systems ---------------------------------------------------------------------------------------------------------

@widget("zabbix", "Zabbix problems", "Connected systems", "The active problems that Zabbix reports.", need="technical details", size=(6, 4), filters=("device", "severity"), icon="chart",
        options=[CHOICE("acked", "Show", ("all", "All active problems"), ("open", "Only without an acknowledgment"))])
def zabbix(r, f, o):
    x, no = connection(r, "zabbix", "Zabbix")
    if no:
        return no
    d = x.search(device=f.get("device"), least={"problem": 3, "attention": 2}.get(f.get("severity"), 0), now=r.now)
    rows = [p for p in d["problems"] if not p["suppressed"] and (o["acked"] == "all" or not p["acked"])]
    count = {}
    for p in rows:
        count[p["level"]] = count.get(p["level"], 0) + 1
    levels = {p["level"]: p["status"] for p in rows}
    return dict({"shape": "list", "figures": [{"label": k, "value": n, "status": levels[k]} for k, n in count.items()], "rows": [{"status": p["status"], "title": p["name"], "text": p["device_name"] or p["host"] or "", "note": "Acknowledged" if p["acked"] else "", "start": p["start"], "link": "#/zabbix/%s" % p["event"]} for p in rows[:20]], "total": len(rows), "good": True, "empty": "Zabbix reports no active problem.", "link": "#/zabbix"}, **stale(d["state"]))


@widget("netbox", "NetBox discrepancies", "Connected systems", "Where the network and its documentation differ.", need="devices", size=(6, 4), filters=("device",), icon="inventory")
def netbox(r, f, o):
    x, no = connection(r, "netbox", "NetBox")
    if no:
        return no
    d = x.search(device=f.get("device"), now=r.now)
    if not d["compares"]:
        return off("The comparison with NetBox is turned off.", "#/settings/connections?show=netbox" if r.may("connections") else None, "Settings")
    names = dict(d["kinds"])
    return dict({"shape": "list", "figures": [{"label": names.get(k, k), "value": n} for k, n in d["counts"].items()] if not f.get("device") else [], "rows": [{"status": "problem" if x["kind"] == "conflict" else "attention", "title": x["title"], "text": x["name"], "note": x["field"] or "", "time": x["first"], "link": "#/netbox/%s" % x["id"]} for x in d["findings"][:20]],
                 "total": d["total"], "good": True, "empty": "The network is as NetBox describes it.", "link": "#/netbox"}, **stale(d["state"]))


@widget("tickets", "Zoho Desk open tickets", "Connected systems", "The tickets that are open, the newest first.", need="technical details", size=(6, 4), filters=("device",), icon="mail")
def tickets(r, f, o):
    x, no = connection(r, "desk", "Zoho Desk")
    if no:
        return no
    names = r.names if r.names.only is not None else None
    d, w = x.search(names, device=f.get("device"), now=r.now), x.widget(names)
    return dict({"shape": "list", "figures": [{"label": "Open", "value": w["open"]}, {"label": "Without a person", "value": w["free"], "status": "attention" if w["free"] else None}] + ([{"label": "Not sent yet", "value": w["waiting"], "status": "attention"}] if w["waiting"] else []),
                 "rows": [{"status": t["status"], "icon": "mail", "title": ("#%s " % t["number"] if t["number"] else "") + t["subject"], "text": ", ".join(v for v in (t["state_text"], t["priority"], t["assignee"] if r.technical else "") if v), "time": t["created"], "link": "#/tickets/%d" % t["id"]} for t in d["tickets"][:20]], "total": d["total"], "empty": "No ticket is open.", "note": "Tickets that were made or linked in NetMedic.", "link": "#/tickets"}, **stale(d["state"]))


STORAGE = re.compile(r"\b(disk|disks|storage|volume|raid|filesystem|space|inode|smart|iscsi|lun|nas)\b|\bFS \[", re.I)


@widget("storage", "Storage alerts", "Connected systems", "Disks, volumes and free space, as SNMP and Zabbix report them.", need="devices", size=(4, 4), filters=DEVICES, icon="storage")
def storage(r, f, o):
    found, rows, asked = agents(r, f), [], 0
    for d, a, st in found or ():
        parts = [h for h in st.get("health", []) if h["group"] in ("storage", "disk")]
        asked += bool(parts)
        for h in parts:
            if h["status"] in ("problem", "attention"):
                rows.append({"status": h["status"], "title": "%s: %s" % (d["name"], h["name"]), "text": h["text"], "note": "SNMP", "link": "#/devices/%d/ports" % d["id"]})
    x, ids = r.service("zabbix"), r.chosen(f)
    if x:
        asked += 1
        for p in x.search(now=r.now)["problems"]:
            if STORAGE.search(p["name"]) and not p["suppressed"] and (ids is None or p["device"] in ids):
                rows.append({"status": p["status"], "title": p["name"], "text": p["device_name"] or p["host"] or "", "note": "Zabbix", "start": p["start"], "link": "#/zabbix/%s" % p["event"]})
    if not asked:
        return off("Nothing that reports on disks is connected. SNMP devices and Zabbix can do that.", "#/settings/connections" if r.may("connections") else None, "Connections")
    return {"shape": "list", "rows": sorted(rows, key=lambda x: RANK[x["status"]])[:20], "total": len(rows), "good": True, "empty": "No storage reports a fault.", "link": "#/devices"}
