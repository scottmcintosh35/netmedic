"""How full each network is: which addresses are taken, which are free, and a warning before one runs out.

Nothing is sent for this. It puts together what is known already: the list of devices, scans, GLPI, and the history of addresses. "Free"
means that nobody knows a device there. A device that hides from scans and is in no list can still have the address, so the page says so.
An administrator may write down which addresses a DHCP server gives out, and which ones are kept for something.
"""
import ipaddress
import json
import re

from . import addresses, kernel, netrules, unify
from .core import UserError

EMPTY = {"name": "", "subnet": "", "pool": "", "kept": "", "warn": 0}
WIDEST, BLOCK, MOST, FRESH = 16, 256, 100, 30 * 86400          # FRESH: for how long an address counts as in use after it was last seen
WORDS = {"used": "In use", "listed": "Taken, but not seen lately", "left": "Was in use until lately", "twice": "Several devices", "pool": "Given out automatically", "kept": "Kept for something", "own": "Router or NetMedic", "free": "Free"}


def network(text):
    """A network that can be looked at here, or None."""
    try:
        net = ipaddress.ip_network(str(text).strip())
    except ValueError:
        return None
    return net if net.version == 4 and WIDEST <= net.prefixlen <= 30 else None


def ranges(text, net, what):
    """[(first, last)] as numbers, each of them inside the network."""
    if not isinstance(text, str) or len(text) > 4000:
        raise UserError("the %s are too long" % what)
    try:
        found = addresses.parse(text)
    except ValueError as e:
        raise UserError("the %s are addresses, or ranges such as 192.168.50.100-192.168.50.199: %s" % (what, str(e)[:120]))
    if any(a.version != 4 or a not in net or b not in net for a, b in found):
        raise UserError("the %s have to be inside %s" % (what, net))
    return [(int(a), int(b)) for a, b in found]


def clean(data):
    """A plan as it is stored, or UserError."""
    if not isinstance(data, dict) or set(data) - set(EMPTY):
        raise UserError("bad request")
    p = dict(EMPTY, **data)
    net = network(p["subnet"])
    if not net or not net.is_private:
        raise UserError("enter one private network from /%d to /30, such as 192.168.50.0/24" % WIDEST)
    if not isinstance(p["name"], str) or len(p["name"]) > 60 or re.search(r"[\x00-\x1f\x7f]", p["name"]):
        raise UserError("the name is too long, or has characters that are not allowed")
    if isinstance(p["warn"], bool) or not isinstance(p["warn"], int) or p["warn"] and not 50 <= p["warn"] <= 100:
        raise UserError("the limit must be from 50 to 100 %, or 0 for no warning")
    ranges(p["pool"], net, "addresses that are given out automatically")
    ranges(p["kept"], net, "kept addresses")
    return dict(p, name=p["name"].strip(), subnet=str(net), pool=p["pool"].strip(), kept=p["kept"].strip())


def plans(store):
    """{network: plan} of what an administrator has written down."""
    out = {}
    for r in store.all("SELECT * FROM address_plan ORDER BY net"):
        try:
            out[r["net"]] = clean(json.loads(r["data"]))
        except (UserError, ValueError):
            continue
    return out


def save(store, data, who, now):
    p = clean(data)
    if not store.one("SELECT 1 AS x FROM address_plan WHERE net = ?", p["subnet"]) and store.one("SELECT count(*) AS n FROM address_plan")["n"] >= MOST:
        raise UserError("there are %d networks already" % MOST)
    store.write(("INSERT OR REPLACE INTO address_plan VALUES (?, ?, ?, ?)", (p["subnet"], json.dumps(p), who, now)))
    return p


def remove(store, net):
    """What was written down about a network is deleted. Nothing else changes."""
    if not store.one("SELECT 1 AS x FROM address_plan WHERE net = ?", net):
        raise UserError("nothing is written down about that network")
    store.write(("DELETE FROM address_plan WHERE net = ?", (net,)))


def known(app, s):
    """[(network, plan)]: those of an administrator, those that are scanned, and the trusted ones with fixed addresses."""
    mine, out = plans(app.monitor.store), {}
    for net, p in mine.items():
        out[net] = dict(p, saved=True)
    rules = [(r["subnet"], r["name"]) for r in netrules.rules(app.links) if r["on"]]
    for text, name in rules + [(n, "") for n in s["device_networks"]]:
        net = network(text)
        if net and str(net) not in out:
            out[str(net)] = dict(EMPTY, subnet=str(net), name=name, saved=False)
    return sorted(((ipaddress.ip_network(k), p) for k, p in out.items()), key=lambda x: x[0])


def number(ip):
    """An IPv4 address as a number, or None."""
    try:
        x = ipaddress.ip_address(str(ip or "").strip())
        return int(x) if x.version == 4 else None
    except ValueError:
        return None


class Taken:
    """Who has which address, from everything that is known: read once for all networks."""

    def __init__(self, app, now):
        store, self.who, self.left, self.own = app.monitor.store, {}, {}, {}
        for d in store.all("SELECT id, name, address, ip, last, state FROM device"):
            for n in {number(d["address"]), number(d["ip"])} - {None}:
                self.who.setdefault(n, {})["device:%d" % d["id"]] = {"id": d["id"], "name": d["name"], "last": d["last"], "fresh": bool(d["last"] and now - d["last"] < FRESH)}
        glpi = app.links.services.get("glpi")
        if glpi and glpi.on and app.links.used():
            joined = unify.linked(app.links, "glpi")[0]
            there = {d["id"] for d in store.all("SELECT id FROM device")}
            for a in glpi.assets().values():
                device = joined.get(a["ref"])
                for card in a["nics"]:
                    for ip in card["ips"] if not card.get("virtual") else ():
                        n = number(ip)
                        if n is not None and not (device in there and "device:%d" % device in self.who.get(n, {})):
                            self.who.setdefault(n, {}).setdefault("device:%d" % device if device in there else a["ref"], {"id": device if device in there else None, "name": a["host"], "last": None, "fresh": False})
                    for net in (card.get("nets") or {}).values():
                        gate = number(net[1])
                        if gate is not None:
                            self.own.setdefault(gate, "Router, as GLPI says")
        for r in store.all("SELECT ip_before, name, max(time) AS t FROM address_log WHERE time > ? AND ip_before != '' AND ip_before != ip_after GROUP BY ip_before", now - FRESH):
            n = number(r["ip_before"])
            if n is not None and n not in self.who:
                self.left[n] = (r["name"], r["t"])
        for a in kernel.attempt(kernel.addresses) or ():
            n = number(a["address"])
            if n is not None:
                self.own[n] = "NetMedic"
        for r in kernel.attempt(kernel.routes) or ():
            n = number(r.get("gateway"))
            if n is not None:
                self.own.setdefault(n, "Router of NetMedic")

    def state(self, n, pool, kept):
        """(state, [who]) of one address."""
        who = list(self.who.get(n, {}).values())
        if sum(w["fresh"] for w in who) > 1:
            return "twice", who
        if who:
            return "used" if any(w["fresh"] for w in who) else "listed", who
        if n in self.own:
            return "own", [{"id": None, "name": self.own[n], "last": None}]
        inside = lambda l: any(a <= n <= b for a, b in l)          # noqa: E731
        if inside(kept):
            return "kept", []
        if inside(pool):
            return "pool", []
        if n in self.left:
            return "left", [{"id": None, "name": self.left[n][0], "last": self.left[n][1]}]
        return "free", []


def span(net):
    """The first and the last address that a device can have."""
    return int(net.network_address) + 1, int(net.broadcast_address) - 1


def size(l, first, last):
    """How many addresses ranges cover, each of them once."""
    total, at = 0, first - 1
    for a, b in sorted(l):
        a, b = max(a, at + 1, first), min(b, last)
        if b >= a:
            total, at = total + b - a + 1, b
    return total


def count(net, p, taken):
    """The numbers of one network. Only addresses about which something is known are looked at, so a large network is as quick as a small one."""
    first, last = span(net)
    pool, kept = ranges(p["pool"], net, "pool"), ranges(p["kept"], net, "kept addresses")
    total, inside = last - first + 1, lambda n, l: any(a <= n <= b for a, b in l)
    some = {n: taken.state(n, pool, kept)[0] for n in set(taken.who) | set(taken.left) | set(taken.own) if first <= n <= last}
    out = {k: sum(v == k for v in some.values()) for k in ("used", "listed", "left", "twice", "own")}
    given = size(pool, first, last)
    busy = sum(inside(n, pool) and v in ("used", "listed", "twice", "own") for n, v in some.items())
    plain = size(pool + kept, first, last)
    fixed = total - plain                                  # neither given out automatically nor kept
    gone = sum(not inside(n, pool) and not inside(n, kept) for n in some)
    out.update(total=total, pool=given, pool_used=busy, pool_share=round(100.0 * busy / given, 1) if given else None, kept=plain - given, fixed=fixed, free=max(0, fixed - gone), share=round(100.0 * gone / fixed, 1) if fixed > 0 else None)
    return out


def status(p, c):
    """(state, words) of a network with the limit that somebody has chosen for it."""
    limit, worst = p["warn"] or 90, max(c["share"] or 0, c["pool_share"] or 0)
    if c["free"] == 0 and c["fixed"] > 0 or c["pool_share"] == 100:
        return "problem", "No fixed address is free" if c["free"] == 0 and c["fixed"] > 0 else "All addresses that are given out automatically are taken"
    return ("attention", "Almost full") if worst >= limit else ("healthy", "Enough is free")


def view(app, s, now, may):
    """All networks with their numbers."""
    taken, out = Taken(app, now), []
    for net, p in known(app, s):
        c = count(net, p, taken)
        st, words = status(p, c)
        out.append(dict(p, count=c, status=st, text=words))
    return {"now": now, "networks": out, "may": may, "scanned": s["device_networks"], "last": app.monitor.devices.last_scan}


def one(app, s, text, block, now, may):
    """One network, address by address: a part of 256 at a time, and the next free ones."""
    wanted = network(text)
    found = next(((net, p) for net, p in known(app, s) if net == wanted), None) if wanted else None
    if not found:
        raise UserError("that network is not in the list")
    net, p = found
    taken, (first, last) = Taken(app, now), span(net)
    pool, kept = ranges(p["pool"], net, "pool"), ranges(p["kept"], net, "kept addresses")
    blocks = max(1, net.num_addresses // BLOCK)
    block = min(blocks - 1, max(0, block))
    start, cells, free = int(net.network_address) + block * BLOCK, [], []
    for n in range(max(first, start), min(last, start + BLOCK - 1) + 1):
        state, who = taken.state(n, pool, kept)
        cells.append({"ip": str(ipaddress.ip_address(n)), "state": state, "who": who[:5]})
    for n in range(first, last + 1):
        if len(free) >= 10:
            break
        if taken.state(n, pool, kept)[0] == "free":
            free.append(str(ipaddress.ip_address(n)))
    c = count(net, p, taken)
    st, words = status(p, c)
    return {"now": now, "network": dict(p, count=c, status=st, text=words), "cells": cells, "block": block, "blocks": blocks, "free": free, "words": WORDS, "may": may}


def warnings(app, s, now):
    """{key: warning} of the networks for which somebody has chosen a limit."""
    out, rows = {}, [(net, p) for net, p in known(app, s) if p["saved"] and p["warn"]]
    taken = Taken(app, now) if rows else None
    for net, p in rows:
        c, name = count(net, p, taken), p["name"] or str(net)
        for key, share, free, what in (("fixed", c["share"], c["free"], "fixed addresses"), ("pool", c["pool_share"], c["pool"] - c["pool_used"], "addresses that are given out automatically")):
            if share is not None and share >= p["warn"]:
                out["addresses:%s:%s" % (key, net)] = {"kind": "health", "severity": "problem" if free <= 0 else "attention", "basis": "read", "title": "%s: %s" % (name, "no address is free any more" if free <= 0 else "only %d %s free" % (free, "address is" if free == 1 else "addresses are")),
                                                      "text": "%.0f%% of the %s in %s are taken. New devices get no address when none is left. Delete what is not there any more from the list, or make the network larger." % (share, what, net), "link": "#/addresses?net=%s" % net, "level": 1 if free <= 0 else 0}
    return out


class Watch:
    """Looks once an hour whether a network runs out of addresses."""

    def __init__(self, app):
        self.app, self.due = app, 0

    def tick(self, s, now):
        if now >= self.due and self.app.monitor.store:
            self.due = now + 3600
            self.app.monitor.early.put(("addresses:",), warnings(self.app, s, now), s, now)
