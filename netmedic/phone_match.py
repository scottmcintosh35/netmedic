"""Review static voice addresses separately from normal identity matching."""
import hashlib
import ipaddress
import json
import secrets
import time

from . import glpi_import, inventory, matching, unify
from .core import UserError


def network(value):
    try:
        net = ipaddress.IPv4Network(str(value))
        if 20 <= net.prefixlen <= 30 and any(net.subnet_of(ipaddress.IPv4Network(x)) for x in
                                              ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
            return net
    except ValueError:
        pass
    raise UserError("Enter one private IPv4 network from /20 to /30, for example 172.16.64.0/24.")


def rule(links):
    return links.db.one("SELECT * FROM phone_rule WHERE url = ?", links.services["glpi"].set["url"])


def status(links):
    return dict(subnet=(rule(links) or {}).get("subnet"), associate=links.services["glpi"].set["associate"])


def candidates(links, net, now, since=0):
    book = inventory.Book(links, now)
    duplicates = glpi_import.doubles(book.found)
    owners, hardware = {}, {}
    for d in links.monitor.store.all("SELECT id, ip, address, mac FROM device"):
        for ip in {unify.plain_ip(d["ip"]), unify.plain_ip(d["address"])} - {""}:
            owners.setdefault(ip, set()).add(d["id"])
        if d["mac"]:
            hardware.setdefault(d["mac"], set()).add(d["id"])
    for ref, key in book.joined.items():
        a, old = book.assets[ref], book.rows[key]
        if not ref.startswith("Phone:") or glpi_import.group_of(a) != "phone" or ref in duplicates:
            continue
        if not glpi_import.fresh(book, old) or old["address"] or old["category"] != "phone":
            continue
        ips = {ip for n in a["nics"] for ip in n["ips"] if "." in ip and unify.plain_ip(ip) == ip and ":" not in ip}
        if len(ips) != 1 or old["ip"] not in (None, "", *ips):          # the synchronization may have entered the address already
            continue
        ip = ips.pop()
        addr = ipaddress.IPv4Address(ip)
        if addr not in net or addr in (net.network_address, net.broadcast_address):
            continue
        if book.found.ips.get(ip) != {ref} or len(owners.get(ip, set()) - {key}) != 1:
            continue
        device = next(iter(owners[ip] - {key}))
        new = book.rows.get(device)
        if not new or new["ip"] != ip or new["address"] or new["category"] not in ("other", "phone"):
            continue
        if new["created"] <= since or not new["last"] or now - new["last"] > 86400:
            continue
        if (device, ref) in book.refused or (None, ref) in book.refused:
            continue
        review = inventory.phone_review(book, ref, device)
        if not review:
            continue
        macs = {n["mac"] for n in a["nics"]} | {old["mac"], new["mac"]}
        macs -= {None, ""}
        if len(macs) > 1 or any(hardware.get(m, set()) - {key, device} or
                                (book.found.hard.get(m, set()) | book.found.soft.get(m, set())) - {ref} for m in macs):
            continue
        signs = matching.signs(new, book.found, book.devices)
        if set(signs) != {ref} or "address" not in signs[ref]:
            continue
        serials = set(book.devices.serials[device]) | set(book.devices.serials[key])
        if matching.serial(a["serial"]):
            serials.add(matching.serial(a["serial"]))
        if len(serials) > 1:
            continue
        identity = [str(net), links.services["glpi"].set["url"], ref, device, review, new["name"],
                    a["name"], a["location"], sorted(serials), sorted(macs)]
        mark = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
        yield mark, old, new, a


def merge(links, who, rows, now):
    batch = secrets.token_hex(6)
    count = sum(glpi_import.one(links, old, new, a["ref"], who, batch, now) for _, old, new, a in rows)
    if count:
        links.changed()
        inventory.note(links, who, "Joined static phones", "%d phones, batch %s" % (count, batch))
    return dict(count=count, batch=batch if count else None)


def process(links, who, action, body, people, now):
    g = links.services["glpi"]
    with g.deciding, links.monitor.store.lock:
        if action == "disable":
            links.db.write(("DELETE FROM phone_rule", ()))
            inventory.note(links, who, "Disabled automatic static phone matching", "")
            return status(links)
        net = network(body.get("subnet"))
        rows = list(candidates(links, net, now))
        if action == "preview":
            return dict(rows=[dict(mark=m, ip=d["ip"], name=inventory.plain(a, people)["name"] or a["ref"],
                                   location=a["location"], last=d["last"], mac=d["mac"])
                              for m, _, d, a in sorted(rows, key=lambda x: ipaddress.IPv4Address(x[2]["ip"]))])
        marks = body.get("marks")
        if action != "apply" or not isinstance(marks, list) or not marks or not all(isinstance(m, str) for m in marks):
            raise UserError("Select phones from a fresh preview.")
        selected = set(marks)
        auto = body.get("auto") is True
        if auto and not g.set["associate"]:
            raise UserError("Enable automatic association in GLPI settings first.")
        result = merge(links, who, [r for r in rows if r[0] in selected], now)
        if auto and result["count"] == len(selected):
            links.db.write(("INSERT OR REPLACE INTO phone_rule VALUES (1, ?, ?, ?)", (g.set["url"], str(net), time.time())))
            inventory.note(links, who, "Enabled automatic static phone matching", str(net))
        return dict(result, skipped=len(selected) - result["count"], **status(links))


def automatic(links, now):
    # Called under the GLPI decision lock after a complete sync.
    saved = rule(links)
    if saved:
        with links.monitor.store.lock:
            merge(links, "NetMedic", list(candidates(links, network(saved["subnet"]), now, saved["since"])), now)
