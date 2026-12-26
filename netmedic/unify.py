"""What belongs together: a device of NetMedic, the same machine in Zabbix and in NetBox, its ports, incidents and tickets.

NetBox is the source for what a device is, Zabbix for how it is watched, and NetMedic finds out what is wrong. Two records are
joined only when it is clear that they mean the same machine. In doubt nothing is joined, and somebody can choose.
"""
import ipaddress
import json
import re
import zlib

from . import profiles, workflows
from .core import UserError

HOW = {"mac": "same hardware address", "address": "same address", "name": "same name", "import": "imported", "manual": "chosen by hand"}
EARLY = 900                                            # seconds by which one program may notice a problem before the other
# What a role, a group or a template is called, and the category that it means here. The first that fits counts.
KINDS = [("ups", r"\bups\b|uninterruptible|\bpdu\b"), ("printer", r"print"), ("access_point", r"access.?point|\bwap\b|\baps?\b|wireless|wi-?fi|wlan"), ("switch", r"switch|\bsw\b"), ("router", r"router|firewall|gateway|\bfw\b|\bvpn\b|edge|\bwan\b"),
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
    """Which of these records is which device? things: [{"ref", "names", "addresses", "macs"}], devices: rows of the list.
    Returns ({ref: (number of the device, why)}, {ref: [numbers]} for those where more than one fits)."""
    by = {"mac": {}, "address": {}, "name": {}}
    for d in devices:
        if d["mac"]:
            by["mac"].setdefault(d["mac"], set()).add(d["id"])
        for a in {plain_ip(d["address"]), plain_ip(d["ip"])} - {""}:
            by["address"].setdefault(a, set()).add(d["id"])
        for n in names_of(d["name"], d["address"]):
            by["name"].setdefault(n, set()).add(d["id"])
    found, unclear = {}, {}
    for t in things:
        sets = [(why, set().union(*[by[why].get(k, set()) for k in keys] or [set()])) for why, keys in (("mac", {m.lower() for m in t.get("macs") or [] if m}), ("address", {plain_ip(a) for a in t.get("addresses") or []} - {""}), ("name", names_of(*t["names"])))]
        sets = [(why, s) for why, s in sets if s]
        if not sets:
            continue
        why, left = sets[0]
        for _, s in sets[1:]:                              # more than one fits: the next sign decides
            if len(left) > 1 and left & s:
                left = left & s
        if len(left) == 1:
            found[t["ref"]] = (next(iter(left)), why)
        else:
            unclear[t["ref"]] = sorted(left)
    rank, claims = {"mac": 0, "address": 1, "name": 2}, {}
    for ref, (device, why) in found.items():
        claims.setdefault(device, []).append((rank[why], ref))
    for device, refs in claims.items():                    # two records for one device: the better reason wins, and if there is none, nobody
        refs.sort()
        if len(refs) > 1:
            for r, ref in refs if refs[0][0] == refs[1][0] else refs[1:]:
                del found[ref]
                unclear[ref] = [device]
    return found, unclear


def join(links, service, things, now):
    """Join what clearly belongs together. A link that somebody made or refused by hand stays."""
    db, store = links.db, links.monitor.store
    if not store:
        return 0
    born = links.born()
    have = {r["ref"]: r for r in db.all("SELECT * FROM link WHERE service = ?", service)}
    taken = {r["device"] for r in have.values() if r["device"] > 0 and born.get(r["device"]) == r["born"]}
    settled = {ref for ref, r in have.items() if r["device"] < 0 or r["device"] in taken}
    free = [d for d in store.all("SELECT id, name, address, ip, mac FROM device WHERE state = 'known'") if d["id"] not in taken]
    found, _ = match([t for t in things if t["ref"] not in settled], free)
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


# --- incidents ----------------------------------------------------------------------------------------------------------------

def devices_of(links, keys):
    """The devices that these parts of the monitoring belong to: {key: {numbers}}. A saved service belongs to the device with its address."""
    out, store = {}, links.monitor.store
    where, services = None, None
    for key in set(keys):
        kind, _, rest = str(key).partition(":")
        if kind in ("device", "port"):
            m = re.match(r"^\d+", rest)
            out[key] = {int(m.group())} if m else set()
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
    keys = {c["id"]: keys_of(store, c) for c in near}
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
