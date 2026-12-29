"""What belongs together: a device of NetMedic, the same machine in Zabbix and in NetBox, its ports, incidents and tickets.

NetBox is the source for what a device is, Zabbix for how it is watched, and NetMedic finds out what is wrong. Two records are
joined only when it is clear that they mean the same machine. In doubt nothing is joined, and somebody can choose.
"""
import ipaddress
import json
import re
import time
import zlib

from . import devices, profiles, workflows
from .core import UserError
from .parts import CISCO, VIRTUAL
from .settings import host_name

HOW = {"mac": "same hardware address", "address": "same address", "name": "same name", "serial": "same serial number", "import": "imported", "manual": "chosen by hand"}
EARLY = 900                                            # seconds by which one program may notice a problem before the other
# What a role, a group or a template is called, and the category that it means here. The first that fits counts.
KINDS = [("ups", r"\bups\b|uninterruptible|\bpdu\b"), ("printer", r"print|\bprn"), ("access_point", r"access.?point|\bwap\b|\baps?\b|wireless|wi-?fi|wlan"), ("switch", r"switch|\bsw\b"), ("router", r"router|firewall|gateway|\bfw\b|\bvpn\b|edge|\bwan\b"),
         ("camera", r"camera|cctv|\bnvr\b"), ("phone", r"phone|voip|\bsip\b"), ("storage", r"storage|\bnas\b|\bsan\b|synology|qnap|netapp|backup"), ("laptop", r"laptop|notebook"), ("workstation", r"workstation|desktop|\bclients?\b|\bpcs?\b"),
         ("server", r"server|linux|windows|vmware|hypervisor|\bvms?\b|virtual|database|\bhosts?\b")]


def category(*words):
    """The category that these words mean, or "other"."""
    for w in words:
        for key, pattern in KINDS:
            if w and re.search(pattern, str(w), re.I):
                return key
    return "other"


def plain_ip(text):
    """An address without its prefix length, or "" if it is none that a device can have."""
    try:
        ip = ipaddress.ip_address(str(text or "").split("/")[0].split("%")[0].strip())
    except ValueError:
        return ""
    return "" if ip.is_loopback or ip.is_unspecified or ip.is_multicast else str(ip)


def names_of(*names):
    """The ways in which a name may be written: as it is, and without the domain."""
    out = set()
    for n in names:
        n = re.sub(r"\s+", " ", str(n or "")).strip().lower().rstrip(".")
        if n and not plain_ip(n):
            out.add(n)
            if re.match(r"^[a-z0-9-]+(\.[a-z0-9-]+)+$", n):
                out.add(n.split(".")[0])
    return out


def match(things, devices):
    """Which of these records is which device? things: [{"ref", "names", "addresses", "macs", "serials"}], devices: rows of the list, with "serials" if they are known.
    Returns ({ref: (number of the device, why)}, {ref: [numbers]} for those where more than one fits)."""
    by = {"serial": {}, "mac": {}, "address": {}, "name": {}}
    for d in devices:
        for x in d.get("serials") or ():
            by["serial"].setdefault(x, set()).add(d["id"])
        if d["mac"]:
            by["mac"].setdefault(d["mac"], set()).add(d["id"])
        for a in {plain_ip(d["address"]), plain_ip(d["ip"])} - {""}:
            by["address"].setdefault(a, set()).add(d["id"])
        for n in names_of(d["name"], d["address"]):
            by["name"].setdefault(n, set()).add(d["id"])
    found, unclear = {}, {}
    for t in things:
        sets = [(why, set().union(*[by[why].get(k, set()) for k in keys] or [set()])) for why, keys in (("serial", {plain_serial(x) for x in t.get("serials") or []} - {""}), ("mac", {m.lower() for m in t.get("macs") or [] if m}), ("address", {plain_ip(a) for a in t.get("addresses") or []} - {""}), ("name", names_of(*t["names"])))]
        sets = [(why, s) for why, s in sets if s]
        if not sets:
            continue
        why, left = sets[0]
        if why == "serial" and sets[1:] and sets[1][0] == "mac" and not left & sets[1][1]:
            unclear[t["ref"]] = sorted(left | sets[1][1])          # the serial number says one device, and the hardware address another one
            continue
        for _, s in sets[1:]:                              # more than one fits: the next sign decides
            if len(left) > 1 and left & s:
                left = left & s
        if len(left) == 1:
            found[t["ref"]] = (next(iter(left)), why)
        else:
            unclear[t["ref"]] = sorted(left)
    rank, claims = {"serial": 0, "mac": 0, "address": 1, "name": 2}, {}
    for ref, (device, why) in found.items():
        claims.setdefault(device, []).append((rank[why], ref))
    for device, refs in claims.items():                    # two records for one device: only the serial number and the hardware address are sure enough to decide between them
        refs.sort()
        if len(refs) > 1:
            for r, ref in refs[1:] if refs[0][0] == 0 != refs[1][0] else refs:
                del found[ref]
                unclear[ref] = [device]
    return found, unclear


def plain_serial(text):
    """A serial number as it is compared, or "" if it is too short to say anything."""
    text = re.sub(r"[^A-Z0-9]", "", str(text or "").upper())
    return text if len(text) >= 4 else ""


def with_serials(links, rows):
    """The same rows of the list of devices, and what the systems say about their serial numbers."""
    out, born, db = {}, links.born(), links.db
    say = lambda device, text: out.setdefault(device, set()).add(plain_serial(text))          # noqa: E731
    for r in db.all("SELECT device, born, value FROM fact WHERE field = 'serial'"):
        if born.get(r["device"]) == r["born"]:
            say(r["device"], r["value"])
    for r in db.all("SELECT device, born, state FROM agent"):
        if born.get(r["device"]) == r["born"]:
            say(r["device"], (stored_json(r["state"]).get("hardware") or {}).get("serial"))
    for service in ("glpi", "netbox", "zabbix"):
        whose = linked(links, service)[0]
        for r in db.all("SELECT ref, data FROM remote WHERE service = ?", service) if whose else ():
            if r["ref"] in whose:
                say(whose[r["ref"]], stored_json(r["data"]).get("serial"))
    return [dict(d, serials=out.get(d["id"], set()) - {""}) for d in rows]


def join(links, service, things, now, sure=None):
    """Join what clearly belongs together. A link that somebody made or refused by hand stays. sure: the signs that are enough; without it, each of them."""
    db, store = links.db, links.monitor.store
    if not store:
        return 0
    born = links.born()
    have = {r["ref"]: r for r in db.all("SELECT * FROM link WHERE service = ?", service)}
    taken = {r["device"] for r in have.values() if r["device"] > 0 and born.get(r["device"]) == r["born"]}
    settled = {ref for ref, r in have.items() if r["device"] < 0 or r["device"] in taken}
    free = [d for d in store.all("SELECT id, name, address, ip, mac FROM device WHERE state = 'known'") if d["id"] not in taken]
    if any(t.get("serials") for t in things):
        free = with_serials(links, free)
    found, _ = match([t for t in things if t["ref"] not in settled], free)
    if sure:
        found = {ref: f for ref, f in found.items() if f[1] in sure}
    for ref, (device, why) in found.items():
        db.link(service, ref, device, born[device], why, now)
    return len(found)


def choose(links, service, ref, device, now, how="manual"):
    """Somebody says which device a record is. device None: none of them, and do not guess again."""
    if device is None:
        links.db.write(("DELETE FROM link WHERE service = ? AND ref = ?", (service, ref)), ("INSERT INTO link VALUES (?, ?, ?, 0, 'manual', ?)", (service, ref, -1 - zlib.crc32(ref.encode()), now)))
        return
    born = links.born()
    if device not in born:
        raise UserError("that device no longer exists")
    links.db.link(service, ref, device, born[device], how, now)


def linked(links, service):
    """({ref: device}, {device: ref}) of what is joined now."""
    if not links.used():
        return {}, {}
    out = links.db.device_links(service, links.born())
    return out, {d: r for r, d in out.items()}


# --- taking records over into the list of devices -----------------------------------------------------------------------------

def plan(links, service, things):
    """What an import of these records would do; nothing is changed. things: as for match(), with "name", "address", "location", "department", "category" and what else the page shows in "about" and "off"."""
    store = links.monitor.store
    there = {d["id"]: d for d in store.all("SELECT id, name, address, ip, mac FROM device WHERE state = 'known'")}
    joined, by_device = linked(links, service)
    free = [d for k, d in there.items() if k not in by_device]
    fits, unclear = match([t for t in things if t["ref"] not in joined], with_serials(links, free) if any(t.get("serials") for t in things) else free)
    rows = []
    for t in sorted(things, key=lambda t: t["name"].lower()):
        ref = t["ref"]
        row = {"ref": ref, "name": t["name"][:60], "address": t["address"], "about": t["about"], "off": t["off"], "location": t["location"][:60], "department": t["department"][:60], "category": t["category"]}
        if ref in joined:
            row.update(do="known", device=joined[ref], device_name=there.get(joined[ref], {}).get("name", ""))
        elif ref in fits:
            row.update(do="join", device=fits[ref][0], device_name=there[fits[ref][0]]["name"], why=HOW[fits[ref][1]])
        elif ref in unclear:
            row.update(do="ask", choices=[[i, there[i]["name"]] for i in unclear[ref]])
        else:
            row.update(do="new")
        rows.append(row)
    return {"now": time.time(), "rows": rows, "categories": devices.CATEGORIES}


def bring(links, service, title, who, rows, data, now):
    """Carry out an import. rows: of plan(); data: {"rows": [{"ref", "device": number to join it with, or None for a new one}], "location", "department"}."""
    if not isinstance(data.get("rows"), list) or not data["rows"] or len(data["rows"]) > devices.MAX_DEVICES:
        raise UserError("choose at least one entry")
    there, out, late = {r["ref"]: r for r in rows}, {"added": 0, "joined": 0, "skipped": []}, "the entries have changed in the meantime; look at the preview again"
    for r in data["rows"]:
        if not isinstance(r, dict) or set(r) - {"ref", "device"} or r.get("ref") not in there or not (r.get("device") is None or isinstance(r["device"], int) and not isinstance(r["device"], bool)):
            raise UserError(late)
    for r in data["rows"]:
        p, device = there[r["ref"]], r.get("device")
        if p["do"] == "known":
            continue
        try:
            if device is None:
                if p["do"] == "join":
                    raise UserError("it is already in the list as %s" % p["device_name"])
                device = devices.save(links.monitor.store, {"name": p["name"], "category": p["category"], "address": usable(p["address"]), "location": data.get("location") or p["location"], "department": data.get("department") or p["department"]}, source=service, now=now)
                out["added"] += 1
            else:
                if device not in [p.get("device")] + [c[0] for c in p.get("choices", [])]:
                    raise UserError(late)
                out["joined"] += 1
            choose(links, service, p["ref"], device, now, "import")
        except UserError as e:
            out["skipped"].append("%s: %s" % (p["name"], e))
    links.audit("data", "Devices imported from " + title, who, "%d added, %d joined with devices, %d left out" % (out["added"], out["joined"], len(out["skipped"])))
    return out


def usable(address):
    """The address of a record if a device can have it, or ""."""
    try:
        return host_name(address) if address and plain_ip(address) or address and not re.match(r"^[\d.:]+$", address) else ""
    except UserError:
        return ""


def clean_mac(text):
    try:
        return devices.clean_mac(text) if text else None
    except UserError:
        return None


def pairs(links, service, things, link):
    """Every record and the device it is joined with, for the settings."""
    joined, names = linked(links, service)[0], {d["id"]: d["name"] for d in links.monitor.store.all("SELECT id, name FROM device")}
    how = {r["ref"]: r["how"] for r in links.db.all("SELECT ref, how FROM link WHERE service = ?", service)}
    return [{"ref": t["ref"], "name": t["name"], "address": t["address"], "about": t["about"], "off": t["off"], "link": link(t["ref"]), "device": joined.get(t["ref"]), "device_name": names.get(joined.get(t["ref"])), "how": HOW.get(how.get(t["ref"]), "") if t["ref"] in joined else "", "apart": t["ref"] in how and t["ref"] not in joined} for t in things]


def pair_by_hand(links, service, body, now):
    if not isinstance(body, dict) or set(body) != {"ref", "device"} or not isinstance(body["ref"], str) or not (body["device"] is None or isinstance(body["device"], int) and not isinstance(body["device"], bool)) or not links.db.one("SELECT 1 AS x FROM remote WHERE service = ? AND ref = ?", service, body["ref"]):
        raise UserError("that entry no longer exists")
    choose(links, service, body["ref"], body["device"], now)
    return {"ok": True}


# --- incidents ----------------------------------------------------------------------------------------------------------------

def devices_of(links, keys):
    """The devices that these parts of the monitoring belong to: {key: {numbers}}. A saved service belongs to the device with its address."""
    out, store = {}, links.monitor.store
    from . import merakiwatch, virtwatch                   # they need this file
    where, services, virtual = None, None, None
    for key in set(keys):
        kind, _, rest = str(key).partition(":")
        if kind in ("device", "port"):
            m = re.match(r"^\d+", rest)
            out[key] = {int(m.group())} if m else set()
        elif kind in VIRTUAL:
            if virtual is None:
                virtual = virtwatch.devices(links.virtual) if links.virtual else {}
            d = merakiwatch.device_of(links, key) if kind in CISCO else virtual.get(int(rest)) if rest.isdigit() else None
            out[key] = {d} if d else set()
        elif kind in ("service", "gateway") and store:
            if where is None:
                where = {}
                for d in store.all("SELECT id, name, address, ip FROM device WHERE state = 'known'"):
                    for a in {plain_ip(d["address"]), plain_ip(d["ip"]), (d["address"] or "").lower()} - {""}:
                        where.setdefault(a, set()).add(d["id"])
            if kind == "gateway":
                t = links.monitor.targets.get("gateway")
                out[key] = where.get(plain_ip(t.ip) if t else "", set())
                continue
            services = profiles.load(links.data) if services is None else services
            s = services.get(rest)
            host = workflows.split_target(s["address"])[0].lower() if s else ""
            out[key] = where.get(plain_ip(host) or host, set())
        else:
            out[key] = set()
    return out


def keys_of(store, c):
    """The parts of the monitoring that failed in an incident of this installation."""
    return {c["root"]} | {r["key"] for r in store.all("SELECT DISTINCT target.key FROM incident JOIN target ON target.id = incident.target WHERE incident.cid = ?", c["id"])} if not c["site"] else set()


def problems_of(links, c):
    """The problems in Zabbix that belong to an incident: of the same devices, at the same time."""
    x = links.services.get("zabbix")
    if not x or not x.on or c["site"] or not links.used():
        return []
    devices = set().union(*devices_of(links, keys_of(links.monitor.store, c)).values() or [set()])
    refs = [r for r, d in linked(links, "zabbix")[0].items() if d in devices]
    if not refs:
        return []
    return links.db.all("SELECT * FROM problem WHERE host IN (%s) AND start < ? AND ifnull(end, 9e15) > ? ORDER BY severity DESC, start LIMIT 20" % ",".join("?" * len(refs)), *(refs + [(c["end"] or 9e15) + EARLY, c["start"] - EARLY]))


def cases_near(links, start, end):
    """The incidents of NetMedic around a time, newest first: [(incident, {numbers of the devices that they are about})]."""
    store = links.monitor.store
    if not store:
        return []
    near = store.all("SELECT * FROM cases WHERE site = 0 AND start < ? AND ifnull(end, 9e15) > ? ORDER BY start DESC LIMIT 300", end + EARLY, start - EARLY)
    keys = {c["id"]: {c["root"]} for c in near}
    for r in store.all("SELECT DISTINCT i.cid, t.key FROM incident i JOIN target t ON t.id = i.target WHERE i.cid IN (%s)" % ",".join(map(str, keys))) if near else ():
        keys[r["cid"]].add(r["key"])
    whose = devices_of(links, set().union(*keys.values() or [set()]))
    return [(c, set().union(*[whose[k] for k in keys[c["id"]]])) for c in near]


def cases_for(near, device, start, end):
    """Those of cases_near() that are about this device and at the same time, for the pages."""
    return [{"id": c["id"], "name": c["name"], "start": c["start"], "end": c["end"]} for c, devices in near if device in devices and c["start"] < (end or 9e15) + EARLY and (c["end"] or 9e15) > start - EARLY][:5]


def stored_json(text):
    try:
        return json.loads(text) if text else {}
    except ValueError:
        return {}
