"""The network information of one device: its addresses, where each is known from, how sure that is, and what can be opened there.

What is written down somewhere (GLPI, NetBox, by hand) and what NetMedic sees are kept apart. An address from GLPI is a hint until
something has answered there. For each kind of information, the settings of GLPI say which source counts more.
"""
import re
from urllib.parse import urlsplit

from . import addresses, addresslog, repair, unify, virtwatch
from .core import UserError
from .glpi import NET

ORDER = {k: list(some) for k, _, some, _ in NET}
ORDER["mac"], ORDER["ip"] = ["hand"] + ORDER["mac"], ["hand"] + ORDER["ip"]
SOURCES = {"hand": "Entered by hand", "scan": "Seen in the network", "glpi": "GLPI", "netbox": "NetBox", "netmedic": "Read with SNMP", "proxmox": "Proxmox VE", "meraki": "Cisco Meraki", "zabbix": "Zabbix"}
STATES = {"inventory": "Inventory only", "known": "Address known", "first": "Awaiting first check", "online": "Online", "offline": "Offline", "unreachable": "Unreachable", "disabled": "Monitoring disabled", "conflict": "Address conflict", "resting": "Off, as expected", "late": "Not looked for lately"}


def order(s, field):
    """The sources of a field, the one that counts most first. What somebody has entered always does."""
    usual, first = ORDER[field], s.get("first_" + field, "kind")
    return usual if first == "kind" or first not in usual else [x for x in usual if x == "hand"] + [first] + [x for x in usual if x not in ("hand", first)]


def pick(s, field, said):
    """(value, source, [[source, value]] of those that say something else). said: {source: value}."""
    have = [(x, said[x]) for x in order(s, field) if said.get(x)]
    if not have:
        return "", "", []
    return have[0][1], have[0][0], [[SOURCES[x], v] for x, v in have[1:] if str(v).lower() != str(have[0][1]).lower()]


def state(d, status, s, conflict):
    """One of STATES. Only an answer from the network makes a device online."""
    if status in ("online", "resting"):
        return status
    if conflict:
        return "conflict"
    if status == "offline":
        return "offline"
    reach = d["address"] or d["ip"]
    if reach and not s["monitor"] and status != "located":
        return "disabled"
    if status == "never" and d["checked"]:
        return "unreachable"
    if status == "never":
        return "first" if reach or d["mac"] else "inventory"
    return {"first": "first", "located": "known", "unknown": "late"}.get(status, "inventory")


def build(app, r, shown, now, line_to):
    """r: a Round of widgets.py; shown: the device as devices.load() gives it; line_to: finds the port of a switch at which a device is."""
    store, links, key = app.monitor.store, r.links, shown["id"]
    d = store.one("SELECT * FROM device WHERE id = ?", key)
    net = store.one("SELECT * FROM device_net WHERE device = ? AND born = ?", key, d["created"]) or {"given": "", "url": "", "time": None}
    g = links.services.get("glpi") if links.used() else None
    s = g.set if g else {}
    plan = repair.plan(links, now) if g and g.on else None
    row, a, book = plan.rows.get(key) if plan else None, None, plan.book if plan else None
    if book and key in book.ref_of:
        a = book.assets[book.ref_of[key]]
    some = addresses.all_of(a, dict(s, net_v6=True), plan.trusted.get(addresses.group(a), ()), d) if a else []
    hinted = bool(d["ip"]) and not d["address"] and net["given"] == d["ip"]
    seen = bool(d["last"])
    others = book.net.get(key, {}) if book else {}
    guest = _guest(links, key)
    if guest:
        others = dict(others, proxmox=guest)

    # the address under which NetMedic looks for it
    ip = d["address"] or d["ip"] or ""
    ip_source = "hand" if d["address"] else "glpi" if hinted else "scan" if ip else ""
    best = next((x for x in some if x["ip"] == ip), None)
    observed = d["ip"] if seen and d["ip"] else ""

    # everything else that is known about addresses
    second, known = [], {ip}
    for source in order(s, "ips"):
        rows = some if source == "glpi" else [{"ip": v} for v in others.get(source, {}).get("ips", ())]
        if source == "glpi" and not s.get("net_second", True):
            rows = []
        for x in rows:
            if x["ip"] not in known and addresses.possible(x["ip"], v6=True):
                known.add(x["ip"])
                second.append({"ip": x["ip"], "interface": x.get("interface", ""), "mac": x.get("mac", ""), "vlan": _vlans(x.get("vlans")), "subnet": addresses.subnet(x["ip"], x.get("mask")), "source": SOURCES[source]})
    fact = book.facts.get(key, {}).get("mac") if book else None
    theirs = {n["mac"] for n in a["nics"]} if a and not seen else set()
    mac_source = "glpi" if d["mac"] in theirs or fact and fact["value"] == d["mac"] and fact["source"] == "glpi" and not seen else "scan" if d["mac"] and seen else "hand" if d["mac"] else ""
    mac = pick(s, "mac", dict({mac_source: d["mac"]} if d["mac"] else {}, **{k: v for k, v in dict({x: others[x]["macs"][0] for x in others if others[x].get("macs")}, **({"glpi": row["glpi_mac"]} if row and row["glpi_mac"] else {})).items() if k != mac_source}))

    # its names
    agent = links.db.one("SELECT state FROM agent WHERE device = ? AND born = ?", key, d["created"]) if links.used() else None
    names = {x: others[x]["names"][0] for x in others if others[x].get("names")}
    if agent:
        names["netmedic"] = (unify.stored_json(agent["state"]).get("who") or {}).get("name")
    if a:
        names["glpi"] = (best or (some[0] if some else {})).get("host") or a["host"]
    host = pick(s, "host", names)
    fqdn = next((v.rstrip(".") for v in [host[0]] + [names.get(x) for x in order(s, "host")] + [x["host"] for x in some] + [d["address"]] if v and "." in v and not unify.plain_ip(v)), "")

    # where it is plugged in
    away, says = line_to(r, key), {}
    port_at, port_vlan = {}, {}
    if away:
        x = store.one("SELECT name FROM device WHERE id = ?", away["device"])
        nic = links.db.one("SELECT state FROM nic WHERE id = ?", away["id"])
        port_at["netmedic"], says["netmedic"] = away["name"], x["name"] if x else ""
        port_vlan["netmedic"] = (unify.stored_json(nic["state"]) if nic else {}).get("vlan")
    card = next((n for n in (a["nics"] if a else ()) if n.get("at") and (not best or n["mac"] == best["mac"])), None)
    if card:
        ref, name = card["at"]
        there = book.joined.get(ref)
        says["glpi"], port_at["glpi"] = book.rows[there]["name"] if there else book.assets[ref]["host"] if ref in book.assets else ref.replace(":", " "), name
    if best and best["vlans"]:
        port_vlan["glpi"] = _vlans(best["vlans"])
    if guest and guest["vlan"]:
        port_vlan["proxmox"] = guest["vlan"]
    switch, vlan = pick(s, "switch", says), pick(s, "vlan", {k: str(v) for k, v in port_vlan.items() if v})
    switch_id = away["device"] if switch[1] == "netmedic" else book.joined.get(card["at"][0]) if switch[1] == "glpi" else None

    conflict = row["conflict"] if row else ""
    st = state(d, shown["status"], r.s, conflict)
    info = (g.state().get("info") or {}).get("addresses") if g and g.on else None
    old = bool(seen and now - d["last"] > s.get("silent", 30) * 86400) or bool(a and info and info.get("worked") and s.get("net_on") and now - info["worked"] > max(3 * g.every(), 7 * 86400))
    verified = seen and ip and shown["status"] in ("online", "unknown", "offline", "resting") and not old
    badges = [k for k, on in (("conflict", conflict), ("verified", verified), ("supplied", hinted or mac_source == "glpi"), ("manual", bool(d["address"])), ("awaiting", not seen), ("multiple", bool(second)), ("missing", not ip or not d["mac"]), ("stale", old)) if on]
    web = observed if observed and not d["address"] else ip
    url = net["url"] or ("https://%s" % (("[%s]" % web) if ":" in web else web) if web else "")
    choose = [{"ip": x["ip"], "text": " · ".join(t for t in (x["interface"], x["why"]) if t)} for x in some] + [{"ip": x["ip"], "text": x["source"]} for x in second if x["source"] != "GLPI"]
    if observed and observed not in {x["ip"] for x in choose}:
        choose.insert(0, {"ip": observed, "text": "NetMedic has seen the device there"})
    return {"ip": ip, "ip_source": SOURCES.get(ip_source, ""), "observed": observed, "configured": [x["ip"] for x in some], "second": second[:40], "mac": mac[0], "mac_source": SOURCES.get(mac[1], ""), "mac_others": mac[2], "host": host[0], "host_source": SOURCES.get(host[1], ""), "host_others": host[2], "fqdn": fqdn,
            "interface": best["interface"] if best else "", "vlan": vlan[0], "vlan_source": SOURCES.get(vlan[1], ""), "vlan_others": vlan[2], "subnet": addresses.subnet(ip, best["mask"]) if best else "", "gateway": best["gateway"] if best else "",
            "switch": switch[0], "switch_id": switch_id, "port": port_at.get(switch[1], ""), "switch_source": SOURCES.get(switch[1], ""), "switch_others": [["%s" % x, "%s, %s" % (v, port_at.get(k, ""))] for k in says for x, v in switch[2] if SOURCES[k] == x],
            "synced": (info.get("worked") if info else g.state().get("worked")) if a else None, "sync_problem": info.get("problem") if info and a else "", "discovered": d["last"], "checked": d["checked"], "state": st, "state_text": STATES[st], "conflict": conflict, "advice": row["text"] if row and row["state"] in ("repair", "review") else "", "repair": bool(row and row["state"] in ("repair", "review")),
            "badges": badges, "url": url, "own_url": net["url"], "choose": choose[:40], "manual": bool(d["address"]), "glpi": bool(a), "now": now}


def _vlans(rows):
    return ", ".join("%s%s" % (tag, " (%s)" % name if name and name != str(tag) else "") for tag, name, _ in rows or ())


def _guest(links, key):
    """What Proxmox VE says about the machine that a device is, or None."""
    if not links.virtual or not links.virtual.used():
        return None
    part = next((p for p, device in virtwatch.devices(links.virtual).items() if device == key), None)
    p = links.virtual.db.one("SELECT name, data FROM part WHERE id = ?", part) if part else None
    if not p:
        return None
    x = unify.stored_json(p["data"]) if isinstance(p["data"], str) else p["data"]
    nics = x.get("nics") or []
    return {"ips": [i for i in x.get("ips") or ([x["ip"]] if x.get("ip") else []) if addresses.possible(i, v6=True)], "macs": [n["mac"] for n in nics if n.get("mac")], "names": [n for n in (x.get("hostname"), p["name"]) if n], "vlan": ", ".join(str(n["vlan"]) for n in nics if n.get("vlan"))}


# --- what an administrator can change ---------------------------------------------------------------------------------------------------

def _row(store, key):
    d = store.one("SELECT * FROM device WHERE id = ? AND state != 'ignored'", key)
    if not d:
        raise UserError("that device no longer exists")
    return d


def primary(links, who, key, body, now):
    """Somebody chooses the address under which NetMedic looks for a device. An empty one: NetMedic finds it out again."""
    if not isinstance(body, dict) or set(body) != {"address"} or not isinstance(body["address"], str) or len(body["address"]) > 60:
        raise UserError("bad request")
    store = links.monitor.store
    text = body["address"].strip()
    ip = addresses.possible(text, v6=True) if text else ""
    if text and not ip:
        raise UserError("enter an IP address under which a device can be reached")
    with store.lock:
        d = _row(store, key)
        if d["address"] == ip:
            return
        other = ip and store.one("SELECT name FROM device WHERE id != ? AND (address = ? OR ip = ?)", key, ip, ip)
        if other:
            raise UserError("%s already has the address %s" % (other["name"], ip))
        after = dict(d, address=ip, ip=None if ip and ip != d["ip"] else d["ip"])
        if not ip and not after["ip"]:
            after["ip"] = unify.plain_ip(d["address"]) or None          # the monitoring goes on where it was, until it knows better
        moved = addresslog.now_is(d) != addresslog.now_is(after)
        store.write(("UPDATE device SET address = ?, ip = ? WHERE id = ?", (ip, after["ip"], key)), *[] if not moved else [addresslog.entry(d, addresslog.now_is(d), addresslog.now_is(after), "hand", now, who, "Chosen as the primary address" if ip else "The primary address is found out by NetMedic again")])
    links.audit("data", "Primary address of a device changed", who, "%s: %s" % (d["name"], ip or "found out by NetMedic"))
    links.monitor.refresh()


def web_address(links, who, key, body, now):
    """The address of the web page of a device, if it is not simply https:// and its IP address."""
    if not isinstance(body, dict) or set(body) != {"url"} or not isinstance(body["url"], str) or len(body["url"]) > 300:
        raise UserError("bad request")
    url = body["url"].strip()
    if url:
        try:
            u = urlsplit(url)
            ok = u.scheme in ("http", "https") and u.hostname and not u.username and not u.password and not re.search(r"[\s<>\"'\\\x00-\x1f\x7f]", url) and (u.port is None or u.port > 0)
        except ValueError:
            ok = False
        if not ok:
            raise UserError("enter an address that begins with http:// or https://, without a user name or password in it")
    store = links.monitor.store
    d = _row(store, key)
    old = store.one("SELECT * FROM device_net WHERE device = ? AND born = ?", key, d["created"]) or {"given": "", "time": None}
    store.write(("INSERT OR REPLACE INTO device_net (device, born, given, time, url) VALUES (?, ?, ?, ?, ?)", (key, d["created"], old["given"], old["time"], url)))
    links.audit("data", "Web address of a device changed", who, d["name"])


def again(links, who):
    """Read the ports from GLPI at the next synchronization, which begins now, also if they were read a short time ago."""
    g = links.services["glpi"]
    if not g.on:
        raise UserError("the connection to GLPI is turned off")
    g.anew = True
    links.hurry(g)
    links.audit("data", "Network addresses are read from GLPI again", who, "")
