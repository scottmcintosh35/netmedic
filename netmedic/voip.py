"""Telephones: which extension belongs to which phone, the networks that they are in, and where each one is plugged in.

A phone is a device of the list with the category "phone". Nothing is stored twice: only an extension that somebody has entered by hand,
the rules for recognizing one, and the voice networks are kept here. NetMedic is not connected to the telephone system. An extension that
was read from a name says what somebody has written down, not that it is registered anywhere, and nothing here claims more than that.
"""
import ipaddress
import json
import re

from . import addresses, inventory, kernel, merakiview, merakiwatch, unify
from .core import UserError

RULES = {"least": 3, "most": 5, "fields": ["name", "glpi"], "patterns": [], "shared": []}
FIELDS = [("name", "Name in NetMedic"), ("glpi", "Name in GLPI"), ("text", "Description"), ("notes", "Notes")]
VENDOR = {"name": "", "email": "", "phone": "", "account": ""}
NET = {"name": "", "subnet": "", "vlan": None, "location": "", "department": "", "fixed": True, "gateway": "", "every": 5, "slow": 100, "slowest": 300, "loss": 5, "lossy": 20, "without": ""}
EVERY, MOST = (1, 2, 5, 10, 15, 30, 60), 100
UNKNOWN = ["SIP registration", "Active calls", "Call history", "Call recordings", "SIP trunks", "Settings of the extension", "Quality of calls"]          # only the telephone system could say these
FEW = 4          # so many devices may share a port over SNMP: a phone often has a computer behind it, but many devices mean that another switch is in between
FLAWS = {"address": "No IP address is known", "mac": "No hardware address is known", "switch": "The switch port is not known", "extension": "No extension is known", "twice": "Another phone has the same extension", "conflict": "Another device has the same IP address",
         "outside": "It is in none of the voice networks", "vlan": "It is in another VLAN than its voice network", "port": "Its switch port is set up for another voice VLAN", "power": "The switch port gives no power", "down": "The switch port has no link"}


def _words(x, most, what, lines=False):
    if not isinstance(x, str) or len(x) > most or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]" if lines else r"[\x00-\x1f\x7f]", x):
        raise UserError("the %s is too long, or has characters that are not allowed" % what)
    return x.strip()


def _whole(x, least, most, what):
    if isinstance(x, bool) or not isinstance(x, int) or not least <= x <= most:
        raise UserError("the %s must be from %d to %d" % (what, least, most))
    return x


# --- extensions -------------------------------------------------------------------------------------------------------------------------

def clean_rules(data):
    """The rules for recognizing extensions as they are stored, or UserError."""
    if not isinstance(data, dict) or set(data) - set(RULES):
        raise UserError("bad request")
    r = dict(RULES, **data)
    _whole(r["least"], 2, 8, "number of digits")
    _whole(r["most"], 2, 8, "number of digits")
    if r["least"] > r["most"]:
        raise UserError("the smallest number of digits is larger than the largest one")
    if not isinstance(r["fields"], list) or not r["fields"] or set(map(str, r["fields"])) - set(dict(FIELDS)):
        raise UserError("choose at least one field in which extensions are written")
    if not isinstance(r["patterns"], list) or len(r["patterns"]) > 20 or not isinstance(r["shared"], list) or len(r["shared"]) > 500:
        raise UserError("there are too many rules")
    patterns = [_words(p, 80, "rule") for p in r["patterns"]]
    for p in patterns:
        if p.count("#") != 1 or p.count("*") > 3 or "**" in p or "*#" in p or "#*" in p:
            raise UserError('a rule is an example of a name with one "#" where the extension is, and up to three "*" for any other text, such as "TEL-# *". "#" and "*" may not touch')
    shared = [str(x).strip() for x in r["shared"]]
    if any(not re.match(r"^[0-9]{2,8}$", x) for x in shared):
        raise UserError("a shared extension has 2 to 8 digits")
    return dict(r, fields=[k for k, _ in FIELDS if k in r["fields"]], patterns=list(dict.fromkeys(patterns)), shared=sorted(set(shared)))


def readers(rules):
    """The rules as regular expressions, those of the administrator first. They are built from examples, so nobody can enter one that takes forever."""
    number = r"([0-9]{%d,%d})(?![0-9])" % (rules["least"], rules["most"])
    own = ["^" + "".join(number if x == "#" else ".*?" if x == "*" else r"\s+" if x.isspace() else re.escape(x) for x in re.findall(r"\s+|.", p)) + r"\s*$" for p in rules["patterns"]]
    return [re.compile(p, re.I) for p in own + [r"(?<![a-z0-9])(?:extension|extn|ext)\s*[.:#-]*\s*" + number, r"(?<![a-z0-9])x\s?" + number, r"\s[-\u2013\u2014]\s*" + number + r"\s*$"]]


def extension(text, some):
    """The extension that is written in a text, or ""."""
    for r in some:
        m = r.search(str(text or "")[:200])
        if m:
            return m.group(1)
    return ""


def _stored(store, key, clean, empty):
    r = store.one("SELECT data FROM phone_set WHERE key = ?", key)
    try:
        return clean(json.loads(r["data"])) if r else empty
    except (UserError, ValueError):
        return empty


def rules(store):
    return _stored(store, "rules", clean_rules, dict(RULES))


def save_rules(store, data, who, now):
    r = clean_rules(data)
    store.write(("INSERT OR REPLACE INTO phone_set VALUES ('rules', ?, ?, ?)", (json.dumps(r), who, now)))
    return r


def assign(store, device, number, who, now):
    """Somebody knows better. number: the extension, "" if the phone has none, None to recognize it from the name again."""
    d = store.one("SELECT id, created, category FROM device WHERE id = ?", device)
    if not d or d["category"] != "phone":
        raise UserError("that phone no longer exists")
    if number is None:
        store.write(("DELETE FROM phone_ext WHERE device = ?", (device,)))
        return
    if not isinstance(number, str) or not re.match(r"^([0-9]{2,8})?$", number.strip()):
        raise UserError("an extension has 2 to 8 digits")
    store.write(("INSERT OR REPLACE INTO phone_ext VALUES (?, ?, ?, ?, ?)", (device, d["created"], number.strip(), who, now)))


def clean_vendor(data):
    """Whom to ask when it is not the network, as it is stored, or UserError."""
    if not isinstance(data, dict) or set(data) - set(VENDOR):
        raise UserError("bad request")
    v = {k: _words(dict(VENDOR, **data)[k], 120, text) for k, text in (("name", "name"), ("email", "email address"), ("phone", "telephone number"), ("account", "customer number"))}
    if v["email"] and not re.match(r"^[^\s@,;?&]+@[^\s@,;?&]+\.[^\s@,;?&]+$", v["email"]):
        raise UserError("enter one email address")
    return v


def vendor(store):
    return _stored(store, "vendor", clean_vendor, dict(VENDOR))


def save_vendor(store, data, who, now):
    store.write(("INSERT OR REPLACE INTO phone_set VALUES ('vendor', ?, ?, ?)", (json.dumps(clean_vendor(data)), who, now)))


# --- voice networks ---------------------------------------------------------------------------------------------------------------------

def clean_net(data):
    """A voice network as it is stored, or UserError."""
    if not isinstance(data, dict) or set(data) - set(NET):
        raise UserError("bad request")
    n = dict(NET, **data)
    n["name"] = _words(n["name"], 60, "name")
    if not n["name"]:
        raise UserError("give the voice network a name")
    try:
        net = ipaddress.IPv4Network(str(n["subnet"]).strip())
    except ValueError:
        raise UserError("enter one network, such as 192.168.50.0/24")
    if not net.is_private or net.is_loopback or net.is_link_local or not 16 <= net.prefixlen <= 30:
        raise UserError("enter a private network from /16 to /30")
    n["subnet"] = str(net)
    if n["vlan"] is not None:
        _whole(n["vlan"], 1, 4094, "number of the VLAN")
    n["location"], n["department"] = _words(n["location"], 200, "location"), _words(n["department"], 200, "department")
    if not isinstance(n["fixed"], bool) or n["every"] not in EVERY or isinstance(n["every"], bool):
        raise UserError("bad request")
    n["gateway"] = _words(n["gateway"], 40, "gateway")
    if n["gateway"]:
        try:
            inside = ipaddress.IPv4Address(n["gateway"]) in net
        except ValueError:
            inside = False
        if not inside:
            raise UserError("the gateway has to be an address in %s" % net)
    for k, most, what in (("slow", 5000, "answer time"), ("slowest", 5000, "answer time"), ("loss", 100, "loss"), ("lossy", 100, "loss")):
        _whole(n[k], 1, most, "limit for the " + what)
    if n["slow"] > n["slowest"] or n["loss"] > n["lossy"]:
        raise UserError("the limit for a warning may not be above the critical one")
    n["without"] = _words(n["without"], 4000, "list of exceptions", True)
    try:
        addresses.parse(n["without"])
    except ValueError as e:
        raise UserError("the exceptions are addresses, or ranges such as 192.168.50.10-192.168.50.20: %s" % str(e)[:120])
    return n


def _clean_nets(data):
    if not isinstance(data, list) or len(data) > MOST:
        raise UserError("there are too many voice networks")
    return [clean_net(n) for n in data]


def nets(store):
    return _stored(store, "nets", _clean_nets, [])


def save_net(store, data, old, who, now):
    """Add a voice network, or replace the one with the network old."""
    n, some = clean_net(data), nets(store)
    if old and old not in [x["subnet"] for x in some]:
        raise UserError("that voice network no longer exists")
    rest = [x for x in some if x["subnet"] != old]
    for x in rest:
        if ipaddress.ip_network(x["subnet"]).overlaps(ipaddress.ip_network(n["subnet"])):
            raise UserError("%s has some of these addresses already" % x["name"])
    _keep(store, rest + [n], who, now)
    return n


def remove_net(store, net, who, now):
    some = nets(store)
    if net not in [x["subnet"] for x in some]:
        raise UserError("that voice network no longer exists")
    _keep(store, [x for x in some if x["subnet"] != net], who, now)


def _keep(store, some, who, now):
    some = _clean_nets(sorted(some, key=lambda n: ipaddress.ip_network(n["subnet"])))
    store.write(("INSERT OR REPLACE INTO phone_set VALUES ('nets', ?, ?, ?)", (json.dumps(some), who, now)))


class Nets:
    """Finds the voice network of an address."""

    def __init__(self, some):
        self.some = [(ipaddress.ip_network(n["subnet"]), addresses.parse(n["without"]), n) for n in some]

    def of(self, ip):
        """(network or None, was the address left out on purpose?)"""
        ip = unify.plain_ip(ip)
        for net, without, n in self.some if ip else ():
            if ipaddress.ip_address(ip) in net:
                return (None, True) if addresses.among(ip, without) else (n, False)
        return None, False


# --- the phones -------------------------------------------------------------------------------------------------------------------------

def _seats(app, now, people, macs):
    """{hardware address: where Cisco Meraki has seen it on a cable}. Whoever saw it last wins; a port says what it was set to and what it delivers."""
    x, out = app.links.services.get("meraki"), {}
    if not x or not x.on or not x.used():
        return out
    view = merakiview.View(app, now, people)
    macs, seats = sorted(macs), {}
    for i in range(0, len(macs), 500):
        some = macs[i:i + 500]
        for r in view.db.all("SELECT mac, serial, port, vlan, online, last FROM client WHERE wired = 1 AND port != '' AND mac IN (%s) ORDER BY online, last" % ",".join("?" * len(some)), *some):
            seats[r["mac"]] = r
    for mac, r in seats.items():
        dev, p = view.refs("dev").get(r["serial"]), view.refs("port").get("%s/%s" % (r["serial"], r["port"]))
        if not dev:
            continue
        port = view.port(p) if p else {}
        out[mac] = {"source": "meraki", "switch": dev["name"], "switch_key": "part:%d" % dev["id"], "switch_part": dev["id"], "switch_device": None, "tagged": [], "fault": False, "switch_status": merakiwatch.WORDS.get(dev["live"].get("status"), ("untested", "Not known"))[0], "port": r["port"], "port_part": p and p["id"],
                    "vlan": r["vlan"], "voice": port.get("voice"), "data": port.get("vlan"), "trunk": port.get("trunk"), "link": port.get("status"), "poe": port.get("poe"), "power": port.get("power"), "watts": port.get("watts"), "speed": port.get("speed") or "", "online": bool(r["online"]), "last": r["last"]}
    return out


def _snmp(app, now, macs):
    """{hardware address: the port at which a switch that is read with SNMP has learned it}, or where it was the last time it was seen on one."""
    ports, out, best = app.links.ports, {}, {}
    if not ports or not ports.on or not app.links.used() or not macs:
        return out
    db, store = app.links.db, app.monitor.store
    names, agents = {d["id"]: d["name"] for d in store.all("SELECT id, name FROM device")}, {a["device"]: a for a in db.all("SELECT device, worked, error FROM agent")}
    nics = {r["id"]: (r, unify.stored_json(r["state"])) for r in db.all("SELECT * FROM nic WHERE state IS NOT NULL")}
    for r, st in nics.values():
        if st.get("oper") == 1 and not ports.uplink(r, st) and (st.get("behind") or 0) <= FEW:
            for m in st.get("macs") or ():
                if m in macs and (m not in best or st["behind"] < best[m][1].get("behind", 0)):
                    best[m] = (r, st, True)
    for r in store.all("SELECT ref, data, seen FROM trail_state WHERE source = 'mac'"):
        at = r["ref"] in macs and r["ref"] not in best and nics.get(unify.stored_json(r["data"]).get("nic"))
        if at:
            best[r["ref"]] = at + (False,)
    for mac, (r, st, there) in best.items():
        a, poe = agents.get(r["device"]) or {}, st.get("poe") or {}
        fresh = not a.get("error") and a.get("worked") and now - a["worked"] < 3600
        if r["device"] not in names:
            continue
        out[mac] = {"source": "snmp", "switch": names[r["device"]], "switch_key": "device:%d" % r["device"], "switch_part": None, "switch_device": r["device"], "switch_status": "healthy" if fresh else "untested", "port": r["name"], "port_part": None, "nic": r["id"],
                    "vlan": None, "voice": None, "data": st.get("vlan"), "tagged": st.get("tagged") or [], "trunk": False, "link": "disabled" if st.get("admin") == 2 else {1: "connected", 2: "disconnected"}.get(st.get("oper")),
                    "poe": {"off": False, "unknown": None}.get(poe.get("state"), True) if poe else None, "power": {"delivering": True, "ready": False, "off": False, "fault": False}.get(poe.get("state")), "fault": poe.get("state") == "fault", "watts": poe.get("watts"),
                    "speed": "%g Mbit/s" % (st["speed"] / 1e6) if st.get("speed") else "", "online": there and fresh is True, "last": a.get("worked") or 0}
    return out


def _number(x):
    """The number of a VLAN, or None."""
    return int(x) if str(x or "").isdigit() else None


def _judge(p, net, away, twice, clash):
    """What is missing or does not fit, as keys of FLAWS. Only what is known counts: a switch that says nothing about a port is no fault of the phone."""
    out, seat = [], p["seat"]
    want = net and net["vlan"]
    if not p["address"]:
        out.append("address")
    if not p["mac"]:
        out.append("mac")
    if not p["extension"]:
        out.append("extension")
    if twice:
        out.append("twice")
    if clash:
        out.append("conflict")
    if p["address"] and not net and not away:
        out.append("outside")
    if not seat:
        return out + ["switch"]
    if seat["link"] in ("disconnected", "disabled"):
        out.append("down")
        if seat["poe"] and seat["power"] is False:         # a phone with a power supply of its own takes no power from the port, so this counts only without a link
            out.append("power")
    if want:
        if _number(seat["vlan"]) not in (None, want):
            out.append("vlan")
        elif not seat["trunk"] and want not in [_number(x) for x in [seat["voice"], seat["data"]] + seat["tagged"]] and (_number(seat["voice"]) or _number(seat["data"])):
            out.append("port")
    return out


def phones(app, now, people):
    """[phone]: every phone of the list with its extension, its network and its port. people: may this person see who uses it?"""
    store, links = app.monitor.store, app.links
    rows = store.all("SELECT * FROM device WHERE category = 'phone' AND state = 'known' ORDER BY name COLLATE NOCASE, id")
    rule, where = rules(store), Nets(nets(store))
    some, hand = readers(rule), {r["device"]: r for r in store.all("SELECT * FROM phone_ext")}
    glpi = links.services.get("glpi")
    book = inventory.Book(links, now) if glpi and glpi.on and links.used() else None
    owners, out = {}, []
    for d in store.all("SELECT id, ip, address FROM device WHERE state != 'ignored'"):
        for ip in {unify.plain_ip(d["ip"]), unify.plain_ip(d["address"])} - {"", None}:
            owners.setdefault(ip, set()).add(d["id"])
    for d in rows:
        known = book and book.rows.get(d["id"])
        a = known and book.assets.get(book.ref_of.get(d["id"]))
        cards = [n for n in a["nics"] if not n["virtual"]] or a["nics"] if a else []
        fact = {f: book.ours(known, f)[0] or "" for f in ("user", "maker", "model", "serial", "asset")} if known else {}
        ip = unify.plain_ip(d["ip"]) or unify.plain_ip(d["address"])
        mac = d["mac"] or next((n["mac"] for n in cards if n["mac"]), "")
        mine = hand.get(d["id"])
        mine = mine if mine and mine["born"] == d["created"] else None
        texts = {"name": d["name"], "glpi": a["host"] if a else "", "text": d["text"], "notes": d["notes"]}
        number, source = (mine["ext"], "hand") if mine else next(((e, f) for f in rule["fields"] for e in [extension(texts[f], some)] if e), ("", ""))
        out.append({"id": d["id"], "name": d["name"], "extension": number, "extension_from": source, "address": ip or next((i for n in cards for i in n["ips"] if "." in i), ""), "address_from": "seen" if ip and d["last"] else "list" if ip else "glpi", "mac": mac,
                    "maker": fact.get("maker") or kernel.vendor(mac) or "", "model": fact.get("model", ""), "serial": fact.get("serial", ""), "asset": fact.get("asset", ""), "user": fact.get("user", ""), "location": d["location"], "department": d["department"],
                    "verified": "yes" if a else "no", "glpi": glpi.link(a["ref"]) if a else "", "first": d["first"], "last": d["last"], "important": bool(d["important"])})
        if not out[-1]["address"]:
            out[-1]["address_from"] = ""
    macs, groups = {p["mac"] for p in out if p["mac"]}, {}
    seats = _seats(app, now, people, macs)
    for mac, x in _snmp(app, now, macs).items():
        if mac not in seats or x["online"] and not seats[mac]["online"]:          # whoever sees the phone now knows better than somebody who saw it before
            seats[mac] = x
    for p in out:
        if p["extension"]:
            groups.setdefault(p["extension"], []).append(p)
    for p in out:
        net, away = where.of(p["address"])
        p["seat"], p["net"], p["net_name"], p["vlan"] = seats.get(p["mac"]), net and net["subnet"], net["name"] if net else "", net and net["vlan"]
        same = [q for q in groups.get(p["extension"], ()) if q is not p]
        p["others"] = [{"id": q["id"], "name": q["name"]} for q in same]
        p["shared"] = p["extension"] in rule["shared"] or bool(same) and bool(p["user"]) and all(q["user"] == p["user"] for q in same)          # several phones of one person are no mistake
        p["flaws"] = _judge(p, net, away, same and not p["shared"], len(owners.get(p["address"], ())) > 1)
    for p in out if not people else ():
        p["user"] = ""
    return out


def directory(some):
    """[{"extension", "phones", "shared", "twice"}] in the order of the numbers."""
    out = {}
    for p in some:
        if p["extension"]:
            e = out.setdefault(p["extension"], {"extension": p["extension"], "phones": [], "shared": False, "twice": False})
            e["phones"].append({k: p[k] for k in ("id", "name", "user", "location", "department", "extension_from")})
            e["shared"], e["twice"] = e["shared"] or p["shared"], e["twice"] or "twice" in p["flaws"]
    return sorted(out.values(), key=lambda e: (int(e["extension"]), e["extension"]))


def find(some, text):
    """The phones that somebody means with an extension, a name, a person, an IP address or a hardware address."""
    text = " ".join(str(text or "").lower().split())
    if not text:
        return []
    bare = re.sub(r"[\s:.-]", "", text)
    number = re.match(r"^(?:extension|extn|ext|x)?\s*[.:#-]*\s*([0-9]{2,8})$", text)
    if number:
        exact = [p for p in some if p["extension"] == number.group(1)]
        if exact:
            return exact
    if re.match(r"^[0-9a-f]{12}$", bare):
        return [p for p in some if re.sub(r"[^0-9a-f]", "", p["mac"].lower()) == bare]
    if unify.plain_ip(text):
        return [p for p in some if p["address"] == unify.plain_ip(text)]
    return [p for p in some if all(w in " ".join((p["name"], p["user"], p["extension"], p["location"], p["department"])).lower() for w in text.split(" "))]
