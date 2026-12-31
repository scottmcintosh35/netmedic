"""Which asset of GLPI is which device of NetMedic.

A wrong match would give a device the serial number and the user of another one. So two records are only joined by themselves
if there is a sign that belongs to one machine alone: its hardware address, its serial number, or its exact host name, and
nothing speaks against it. An address changes, and a similar name is only similar: those are suggestions, and somebody decides.
"""
import re

from . import unify
from .glpi_api import split_name

# Names that many machines have. Being called "Printer 2" on both sides proves nothing.
GENERIC = re.compile(r"^(?:localhost|unknown|unnamed|default|none|null|test|new|old|device|computer|pc|desktop|laptop|notebook|workstation|client|server|srv|host|printer|scanner|copier|switch|router|firewall|gateway|modem|phone|tablet|camera|monitor|display|nas|ups|access-?point|ap|wlan|wifi|"
                     r"iphone|ipad|android|galaxy[a-z0-9-]*|macbook(?:-?(?:pro|air))?|raspberrypi|ubuntu|debian|windows|win1[01]|admin|user|guest|kiosk|reception|office|warehouse|lobby)[-_]?\d{0,2}$")
HOST = re.compile(r"^[a-z0-9](?:[a-z0-9_-]{0,61}[a-z0-9])?$")
HOW = {"mac": "same hardware address", "serial": "same serial number", "name": "same host name"}
MOST = 5                                               # suggestions for one device


def host(name):
    """("pc-acct-10", "example.com") of "PC-ACCT-10.example.com (Dana Reed)"; ("", "") if it is no name of a computer."""
    short = split_name(str(name or ""))[0].strip().lower().rstrip(".")
    if unify.plain_ip(short):
        return "", ""
    first, _, domain = short.partition(".")
    return (first, domain if re.match(r"^[a-z0-9-]+(\.[a-z0-9-]+)*$", domain) else "") if HOST.match(first) and (not domain or re.match(r"^[a-z0-9-]+(\.[a-z0-9-]+)*$", domain)) else ("", "")


def telling(short):
    """Can this name belong to one machine alone?"""
    return len(short) >= 3 and not GENERIC.match(short) and not re.match(r"^[\d-]+$", short)


def made_up(mac):
    """Phones, laptops, virtual machines and VPN programs invent hardware addresses; the second bit says so."""
    return bool(int(mac[:2], 16) & 2)


def serial(text):
    return re.sub(r"[\s-]+", "", str(text or "")).upper()


class Assets:
    """The assets of GLPI, found by each of their signs. assets: {ref: asset}."""

    def __init__(self, assets):
        self.all, self.hard, self.soft, self.serials, self.names, self.cut, self.ips, self.texts = assets, {}, {}, {}, {}, {}, {}, {}
        self.domains = {}                                 # (asset, short name) -> domains, parsed once per asset
        self.own = {}                                      # {ref: the hardware addresses that are really its own}
        for ref, a in assets.items():
            for n in a["nics"]:
                if n["mac"]:
                    real = not n["virtual"] and not made_up(n["mac"])
                    (self.hard if real else self.soft).setdefault(n["mac"], set()).add(ref)
                    if real:
                        self.own.setdefault(ref, set()).add(n["mac"])
                for ip in n["ips"]:
                    self.ips.setdefault(ip, set()).add(ref)
            if len(serial(a["serial"])) >= 4:
                self.serials.setdefault(serial(a["serial"]), set()).add(ref)
            self.texts.setdefault(" ".join(a["host"].lower().split()), set()).add(ref)
            for short, domain in self.hosts(a):
                if domain:
                    self.domains.setdefault((ref, short), set()).add(domain)
                self.names.setdefault(short, set()).add(ref)
                if len(short) > 15:
                    self.cut.setdefault(short[:15], set()).add(ref)

    @staticmethod
    def hosts(a):
        """The host names of an asset: its own, and those of its network cards."""
        return {h for h in [host(a["host"])] + [host(n["host"]) for n in a["nics"] if n["host"] and not n["virtual"]] if h[0]}


class Devices:
    """The same for the devices of NetMedic. rows: of the list; serials: {number: {what the device or another system says}}; names: {number: [what the device calls itself]}."""

    def __init__(self, rows, serials=None, names=None):
        self.all, self.hosts, self.by_name, self.serials, self.by_serial = {d["id"]: d for d in rows}, {}, {}, {}, {}
        for d in rows:
            mine = {h for h in map(host, [d["name"], d["address"]] + list((names or {}).get(d["id"], ()))) if h[0]}
            self.hosts[d["id"]] = mine
            for short in {short for short, _ in mine}:
                self.by_name.setdefault(short, set()).add(d["id"])
            self.serials[d["id"]] = {serial(x) for x in (serials or {}).get(d["id"], ()) if len(serial(x)) >= 4}
            for x in self.serials[d["id"]]:
                self.by_serial.setdefault(x, set()).add(d["id"])


def signs(d, assets, devices):
    """{ref: {sign: words}} for one device. Strong ones are "mac", "serial" and "name"; "like" and "address" are only hints."""
    out = {}

    def add(ref, sign, words):
        out.setdefault(ref, {}).setdefault(sign, words)
    mac = d["mac"]
    if mac:
        real = assets.hard.get(mac, set())
        for ref in real | assets.soft.get(mac, set()):
            if ref in real and len(real) == 1 and not made_up(mac):
                add(ref, "mac", "same hardware address %s" % mac)
            else:
                add(ref, "like", "same hardware address %s, but %s" % (mac, "more than one asset has it" if len(real) > 1 else "it is a made-up one or belongs to a virtual network card"))
    for x in devices.serials[d["id"]]:
        refs = assets.serials.get(x, set())
        for ref in refs:
            alone = len(refs) == 1 and len(devices.by_serial[x]) == 1
            add(ref, "serial" if alone else "like", "same serial number %s%s" % (x, "" if alone else ", but it is there more than once"))
    for short, domain in devices.hosts[d["id"]]:
        refs = assets.names.get(short, set())
        for ref in refs:
            theirs = assets.domains.get((ref, short))
            why = ("more than one asset has this name" if len(refs) > 1 else "more than one device has this name" if len(devices.by_name[short]) > 1 else "many machines are called like that" if not telling(short)
                   else "one is in the domain %s, the other in %s" % (domain, ", ".join(sorted(theirs))) if domain and theirs and domain not in theirs else "")
            add(ref, "like" if why else "name", "same host name %s%s" % (short, ", but " + why if why else ""))
        if len(short) == 15 and short not in assets.names:
            for ref in assets.cut.get(short, ()):
                add(ref, "like", "the name begins with the same 15 characters, where Windows cuts a name off")
    first = re.match(r"^([a-z0-9][a-z0-9_-]{4,62})[\s:/,|–]", split_name(d["name"])[0].lower())
    if first and telling(first.group(1)):
        for ref in assets.names.get(first.group(1), ()):
            add(ref, "like", "the name begins with %s" % first.group(1))
    text = " ".join(split_name(d["name"])[0].lower().split())
    if " " in text:
        for ref in assets.texts.get(text, ()):
            add(ref, "like", "both are called \"%s\"" % split_name(d["name"])[0])
    for ip in {unify.plain_ip(d["address"]), unify.plain_ip(d["ip"])} - {""}:
        for ref in assets.ips.get(ip, ()):
            add(ref, "address", "GLPI last saw it at %s, but addresses change" % ip)
    return out


def against(d, ref, found, assets, devices):
    """What speaks against this pair, in words, or ""."""
    a, mine, sign = assets.all[ref], devices.serials[d["id"]], found[ref]
    other = next((r for r, s in found.items() if r != ref and "name" in s), None)
    if ("mac" in sign or "serial" in sign) and other:
        return "%s, but the host name of the device belongs to the asset %s" % (sign.get("mac") or sign["serial"], assets.all[other]["host"])
    if "serial" not in sign and mine and serial(a["serial"]) and serial(a["serial"]) not in mine:
        return "%s, but the device has the serial number %s, and GLPI says %s" % (sign.get("mac") or sign["name"], ", ".join(sorted(mine)), a["serial"])
    if "mac" not in sign and "serial" not in sign and d["mac"] and not made_up(d["mac"]) and assets.own.get(ref) and d["mac"] not in assets.own[ref]:
        return "%s, but GLPI does not know its hardware address %s. A docking station or a new network card has another one; so has another machine with the same name" % (sign["name"], d["mac"])
    return ""


def match(assets, devices, joined=None, refused=()):
    """joined: {ref: device} of those that belong together already; refused: {(device, ref)}, and (None, ref) for an asset that belongs to none.
    Returns ({ref: (device, how)}, [{"device", "ref", "text", "conflict", "second", "signs"}] of what somebody should look at). second: the device clearly is this asset, but another one is as well."""
    joined = joined or {}
    taken, claims, open_ = {d: ref for ref, d in joined.items()}, {}, []

    def ask(d, ref, text, conflict=False, second=False):
        open_.append({"device": d["id"], "ref": ref, "text": text, "conflict": conflict, "second": second, "signs": sorted(found.get(ref, ()))})
    for d in devices.all.values():
        found = {ref: s for ref, s in signs(d, assets, devices).items() if (d["id"], ref) not in refused and (None, ref) not in refused}
        if d["id"] in taken:                               # what belongs together stays so, but a sign for another asset is worth a look
            ref = taken[d["id"]]
            other = next((r for r, s in found.items() if r != ref and ("mac" in s or "serial" in s)), None)
            if other and ref in assets.all and not {"mac", "serial"} & set(found.get(ref, ())):
                ask(d, other, "it belongs to %s now, but %s" % (assets.all[ref]["host"], found[other].get("mac") or found[other]["serial"]), True)
            continue
        sure = [r for r, s in found.items() if "mac" in s or "serial" in s]
        if len(sure) > 1:
            for r in sure[:MOST]:
                ask(d, r, "%s; the other signs of this device belong to another asset" % (found[r].get("mac") or found[r]["serial"]), True)
            continue
        named = [r for r, s in found.items() if "name" in s]
        ref = (sure or named or [None])[0]
        if ref and (sure or len(named) == 1):
            no = against(d, ref, found, assets, devices)
            if no:
                ask(d, ref, no, bool(sure) or "serial number" in no)
            elif ref in joined:
                ask(d, ref, "%s, but this asset belongs to another device already. Perhaps it is a second network card of the same machine" % "; ".join(found[ref][k] for k in ("mac", "serial", "name") if k in found[ref]), second=True)
            else:
                claims.setdefault(ref, []).append((d, found[ref]))
            continue
        rank = lambda r: (-len(found[r]), "like" not in found[r], assets.all[r]["host"])
        for r in sorted(found, key=rank)[:MOST]:
            ask(d, r, "; ".join(found[r].values()))
    out = {}
    for ref, rows in claims.items():
        rows.sort(key=lambda x: (-len({"mac", "serial", "name"} & set(x[1])), "mac" not in x[1], x[0]["state"] != "known", x[0]["id"]))
        d, s = rows[0]
        out[ref] = (d["id"], next(k for k in ("mac", "serial", "name") if k in s))
        for other, s in rows[1:]:                          # a laptop with a cable and with wireless is in the list twice
            found = {ref: s}
            ask(other, ref, "%s, but this asset fits %s better. Perhaps it is a second network card of the same machine" % ("; ".join(s[k] for k in ("mac", "serial", "name") if k in s), d["name"]))
    return out, open_


def refusals(links):
    """What somebody has refused by hand: {(device, ref)} and {(None, ref)}."""
    db = links.db
    born = links.born()
    return {(r["device"], r["theirs"]) for r in db.all("SELECT device, born, theirs FROM ignored WHERE field LIKE 'asset:%'") if born.get(r["device"]) == r["born"]} | {(None, r["ref"]) for r in db.all("SELECT ref FROM link WHERE service = 'glpi' AND device < 0")}


def gather(links, assets):
    """(Assets, Devices, {ref: device}, refused) of this installation."""
    db, store = links.db, links.monitor.store
    rows = store.all("SELECT * FROM device WHERE state != 'ignored' ORDER BY id") if store else []
    serials, names = {}, {}
    for r in db.all("SELECT device, born, state FROM agent"):
        state = unify.stored_json(r["state"])
        serials.setdefault(r["device"], set()).add((state.get("hardware") or {}).get("serial") or "")
        names.setdefault(r["device"], []).append((state.get("who") or {}).get("name") or "")
    for service, kind in (("netbox", "record"), ("zabbix", "host")):
        x = links.services.get(service)
        if x and x.on:
            data = {r["ref"]: r["data"] for r in db.all("SELECT ref, data FROM remote WHERE service = ? AND kind = ?", service, kind)}
            for ref, device in unify.linked(links, service)[0].items():
                if ref in data:
                    serials.setdefault(device, set()).add(unify.stored_json(data[ref]).get("serial") or "")
    return Assets(assets), Devices(rows, serials, names), {ref: d for ref, d in unify.linked(links, "glpi")[0].items()}, refusals(links)


def join(links, now):
    """Join what clearly belongs together. Returns how many are new."""
    assets, devices, joined, refused = gather(links, links.services["glpi"].assets())
    found, _ = match(assets, devices, joined, refused)
    born = links.born()
    for ref, (device, how) in found.items():
        if device in born:
            links.db.link("glpi", ref, device, born[device], how, now)
    return len(found)
