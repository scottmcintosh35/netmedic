"""Trusted static networks: where an IP address says which device it is.

An address alone proves nothing: with DHCP, another machine may have it tomorrow. In a network where every device has a fixed address
and GLPI has these written down, it is a good sign. An administrator names such a network and the kinds of devices in it. NetMedic then
joins an imported device with the one that a scan has found at the same address, if nothing speaks against it. Without somebody's look
at each pair, this happens only if an administrator has allowed it for this network. Every joining can be undone.
"""
import ipaddress
import json
import re

from . import addresses, glpi_import, inventory, kernel, matching, unify
from .core import UserError

WIDEST = {4: 16, 6: 48}
AGES = [(1, "1 day"), (3, "3 days"), (7, "7 days"), (14, "14 days"), (30, "30 days")]
LEAST = [(60, "The address fits"), (75, "The address and one more sign fit"), (90, "The address and two more signs fit")]
EMPTY = {"name": "", "subnet": "", "categories": [], "locations": [], "on": True, "auto": False, "least": 60, "age": 1, "without": ""}
MOST = 100


def clean(data):
    """A rule as it is stored, or UserError."""
    if not isinstance(data, dict) or set(data) - set(EMPTY):
        raise UserError("bad request")
    r = dict(EMPTY, **data)
    if not isinstance(r["name"], str) or not r["name"].strip() or len(r["name"]) > 60 or re.search(r"[\x00-\x1f\x7f]", r["name"]):
        raise UserError("give the network a name, such as Printers")
    r["name"] = r["name"].strip()
    try:
        net = ipaddress.ip_network(str(r["subnet"]).strip())
    except ValueError:
        raise UserError("enter one network, such as 192.168.50.0/24")
    if not net.is_private or net.is_loopback or net.is_link_local or net.prefixlen < WIDEST[net.version]:
        raise UserError("enter a private network that is not larger than /%d" % WIDEST[net.version])
    r["subnet"] = str(net)
    if not isinstance(r["categories"], list) or not r["categories"] or set(map(str, r["categories"])) - set(addresses.NAMES):
        raise UserError("choose at least one kind of device")
    r["categories"] = [k for k in addresses.NAMES if k in r["categories"]]
    if not isinstance(r["locations"], list) or len(r["locations"]) > 100 or any(not isinstance(x, str) or len(x) > 200 for x in r["locations"]):
        raise UserError("bad request")
    r["locations"] = list(dict.fromkeys(x.strip() for x in r["locations"] if x.strip()))
    if not isinstance(r["on"], bool) or not isinstance(r["auto"], bool) or r["least"] not in dict(LEAST) or r["age"] not in dict(AGES):
        raise UserError("bad request")
    if not isinstance(r["without"], str) or len(r["without"]) > 4000:
        raise UserError("the exceptions are too long")
    try:
        addresses.parse(r["without"])
    except ValueError as e:
        raise UserError("the exceptions are addresses, ranges such as 192.168.50.10-192.168.50.20, or networks: %s" % str(e)[:120])
    return r


def rules(links):
    """[rule] with "id", "who", "since", "last" and "matches"."""
    if not links.used():
        return []
    out = []
    for r in links.db.all("SELECT * FROM net_rule ORDER BY id"):
        try:
            out.append(dict(clean(unify.stored_json(r["data"])), id=r["id"], who=r["who"], since=r["since"], last=r["last"], matches=r["matches"]))
        except UserError:
            continue
    return out


def trusted(links):
    """{category: [network]} of the rules that are on."""
    out = {}
    for r in rules(links):
        if r["on"]:
            for k in r["categories"]:
                out.setdefault(k, []).append(ipaddress.ip_network(r["subnet"]))
    return out


def fits(rule, a, ip):
    """Does this rule speak about this asset with this address?"""
    from .glpi import below, lines
    x, net = ipaddress.ip_address(ip), ipaddress.ip_network(rule["subnet"])
    if x not in net or net.prefixlen < net.max_prefixlen - 1 and x in (net.network_address, net.broadcast_address):
        return False
    return addresses.group(a) in rule["categories"] and (not rule["locations"] or below(a["location"], lines("\n".join(rule["locations"])))) and not addresses.among(ip, addresses.parse(rule["without"]))


def more_signs(book, a, d):
    """What else says that a found device is this asset: [words]. None of it would be enough alone."""
    out, maker = [], kernel.vendor(d["mac"]) or ""
    first = lambda w: re.sub(r"[^a-z0-9]", "", (w or "").lower().split(" ")[0]) if w else ""          # noqa: E731
    if first(maker) and len(first(maker)) > 1 and first(maker) == first(a["maker"]):
        out.append("its hardware address was given out to %s, which is the manufacturer in GLPI" % maker)
    mine, theirs = {h for h, _ in book.devices.hosts[d["id"]]}, {h for h, _ in matching.Assets.hosts(a)}
    if mine & theirs:
        out.append("both are called %s" % sorted(mine & theirs)[0])
    said = book.others.get(d["id"], {}).get("model", {})
    if any(a["model"] and v.lower() == a["model"].lower() for v in said.values()):
        out.append("both are of the model %s" % a["model"])
    return out


def candidates(links, rule, now, book=None):
    """[{"ref", "keep", "gone", "ip", "confidence", "why"}]: an imported device that was never seen, and the found one that is at its fixed address. Everything that speaks against a pair leaves it out."""
    book = book or inventory.Book(links, now)
    twice, owners, hardware, out = glpi_import.doubles(book.found), {}, {}, []
    for d in links.monitor.store.all("SELECT id, ip, address, mac FROM device"):
        for ip in {unify.plain_ip(d["ip"]), unify.plain_ip(d["address"])} - {""}:
            owners.setdefault(ip, set()).add(d["id"])
        if d["mac"]:
            hardware.setdefault(d["mac"], set()).add(d["id"])
    for ref, key in sorted(book.joined.items()):
        a, old = book.assets[ref], book.rows[key]
        if ref in twice or not glpi_import.fresh(book, old) or glpi_import.busy(links, old):
            continue
        some = addresses.all_of(a, book.s)
        if len(some) != 1 or old["address"] or old["ip"] not in (None, "", some[0]["ip"]):
            continue                                       # of several addresses, nobody knows which one a scan has seen
        ip = some[0]["ip"]
        if not fits(rule, a, ip) or book.found.ips.get(ip) != {ref} or len(owners.get(ip, set()) - {key}) != 1:
            continue
        new = book.rows.get(next(iter(owners[ip] - {key})))
        if not new or new["state"] != "new" or new["source"] != "found" or new["ip"] != ip or new["address"] or new["id"] in book.linked.values() or glpi_import.busy(links, new):
            continue
        if not new["last"] or now - new["last"] > rule["age"] * 86400 or (new["id"], ref) in book.refused or (None, ref) in book.refused:
            continue
        macs = ({n["mac"] for n in a["nics"] if not n["virtual"]} | {old["mac"], new["mac"]}) - {None, ""}
        if len(macs) > 1 or any(hardware.get(m, set()) - {key, new["id"]} or (book.found.hard.get(m, set()) | book.found.soft.get(m, set())) - {ref} for m in macs):
            continue
        serials = set(book.devices.serials[new["id"]]) | set(book.devices.serials[key]) | {matching.serial(a["serial"])} - {""}
        signs = matching.signs(new, book.found, book.devices)
        if len(serials) > 1 or any(r != ref and {"mac", "serial", "name"} & set(s) for r, s in signs.items()):
            continue
        more = more_signs(book, a, new)
        sure = min(90, 60 + 15 * len(more))
        if sure < rule["least"]:
            continue
        out.append({"ref": ref, "keep": old, "gone": new, "ip": ip, "confidence": sure, "why": ["GLPI has the address %s written down for it alone, and a scan has found one device there" % ip, "%s is a trusted static network (%s)" % (rule["subnet"], rule["name"])] + more})
    return out


def join(links, rule, rows, who, batch, now):
    """Join these pairs. Returns how many were really joined."""
    n = sum(bool(glpi_import.one(links, r["keep"], r["gone"], r["ref"], who, batch, now, "Trusted static network %s" % rule["name"])) for r in rows)
    links.db.write(("UPDATE net_rule SET last = ?, matches = matches + ? WHERE id = ?", (now, n, rule["id"])))
    return n


def automatic(links, now, batch):
    """After a synchronization: only what an administrator has allowed, and only devices that were found since then."""
    n = 0
    for rule in rules(links):
        if rule["on"] and rule["auto"]:
            with links.monitor.store.lock:
                n += join(links, rule, [r for r in candidates(links, rule, now) if r["gone"]["created"] > rule["since"]], "NetMedic", batch, now)
    if n:
        links.changed()
        inventory.note(links, "NetMedic", "Joined by trusted static addresses", "%d device%s" % (n, "" if n == 1 else "s"))
    return n


def save(links, who, body, now, key=None):
    """body: a rule, and "approve": an administrator has read what automatic matching means. A rule that says something else afterwards needs it again."""
    if not isinstance(body, dict) or not isinstance(body.get("approve", False), bool):
        raise UserError("bad request")
    r = clean({k: v for k, v in body.items() if k != "approve"})
    old = next((x for x in rules(links) if x["id"] == key), None)
    if key and not old:
        raise UserError("that network no longer exists")
    if not key and len(rules(links)) >= MOST:
        raise UserError("there are already %d networks" % MOST)
    wide = ("subnet", "categories", "locations", "least", "age", "without")
    since, by = (old["since"], old["who"]) if old and old["auto"] and all(old[k] == r[k] for k in wide) else (now, who)
    if r["auto"] and since == now and body.get("approve") is not True:
        raise UserError("confirm that NetMedic may join devices in this network by their address alone")
    if r["auto"] and not links.services["glpi"].set["associate"]:
        raise UserError("turn on \"Reconcile matching network discoveries by itself\" in the settings of GLPI first")
    if key:
        links.db.write(("UPDATE net_rule SET data = ?, who = ?, since = ? WHERE id = ?", (json.dumps(r), by, since, key)))
    else:
        key = links.db.write(("INSERT INTO net_rule (data, who, since, last, matches) VALUES (?, ?, ?, NULL, 0)", (json.dumps(r), by, since)))
    links.audit("settings", "Trusted static network changed" if old else "Trusted static network added", who, "%s, %s, %s%s" % (r["name"], r["subnet"], "automatic matching allowed" if r["auto"] else "each pair is looked at", "" if r["on"] else ", off"))
    return key


def delete(links, who, key):
    old = next((x for x in rules(links) if x["id"] == key), None)
    if not old:
        raise UserError("that network no longer exists")
    links.db.write(("DELETE FROM net_rule WHERE id = ?", (key,)))
    links.audit("settings", "Trusted static network deleted", who, "%s, %s" % (old["name"], old["subnet"]))


def view(links):
    from . import phone_match
    places = sorted({a["location"] for a in links.services["glpi"].assets().values() if a["location"]}, key=str.lower)
    return {"rules": rules(links), "categories": addresses.GROUPS, "ages": AGES, "least": LEAST, "empty": EMPTY, "places": places[:2000], "phones": phone_match.status(links)}


def mark(r):
    import hashlib
    return hashlib.sha256(json.dumps([r["ref"], r["ip"], r["keep"]["id"], r["keep"]["created"], r["gone"]["id"], r["gone"]["created"], r["gone"]["mac"], r["confidence"]]).encode()).hexdigest()[:24]


def preview(links, key, people, now):
    rule = next((x for x in rules(links) if x["id"] == key), None)
    if not rule:
        raise UserError("that network no longer exists")
    book = inventory.Book(links, now)
    rows = sorted(candidates(links, rule, now, book), key=lambda r: addresses.order(r["ip"]))
    return {"now": now, "rule": rule, "rows": [{"mark": mark(r), "name": inventory.plain(book.assets[r["ref"]], people)["name"], "device": r["keep"]["id"], "location": book.assets[r["ref"]]["location"], "ip": r["ip"], "found": r["gone"]["name"], "mac": r["gone"]["mac"], "last": r["gone"]["last"], "confidence": r["confidence"], "why": r["why"]} for r in rows]}


def apply(links, who, key, body, now):
    """Join the pairs that somebody has looked at, each after a last look."""
    from .repair import fresh_batch
    marks = body.get("marks") if isinstance(body, dict) and set(body) == {"marks"} else None
    if not isinstance(marks, list) or not marks or len(marks) > 20000 or not all(isinstance(m, str) for m in marks):
        raise UserError("choose at least one pair of a new preview")
    with links.services["glpi"].deciding, links.monitor.store.lock:
        rule = next((x for x in rules(links) if x["id"] == key), None)
        if not rule or not rule["on"]:
            raise UserError("that network no longer exists, or it is turned off")
        batch = fresh_batch()
        n = join(links, rule, [r for r in candidates(links, rule, now) if mark(r) in set(marks)], who, batch, now)
    if n:
        links.changed()
        inventory.note(links, who, "Joined by static addresses", "%s: %d device%s" % (rule["name"], n, "" if n == 1 else "s"))
    return {"count": n, "skipped": len(set(marks)) - n, "batch": batch if n else None}
