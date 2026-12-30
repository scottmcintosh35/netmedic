"""Devices that belong to an asset of GLPI, and whose network information is incomplete: what can be filled in, and doing it.

For every pair of device and asset, one row says what NetMedic knows, what GLPI says, and what could be done. Only what is clear is done
by itself: the pair is established, nothing contradicts, and no other device has the address. Everything else waits for a person.

An address from GLPI is written where the scan writes its own (device.ip), and marked as supplied. So it never replaces an address that
somebody has entered, a scan that sees the device somewhere else corrects it, and it never makes a device "online". Each repair is
written down with what was there before, in batches, and can be undone.
"""
import hashlib
import json
import secrets
import time

from . import addresses, addresslog, glpi_import, inventory, journal, matching, merakifind, netrules, unify
from .core import UserError

STATES = [("repair", "Can be repaired by itself"), ("review", "Somebody has to look"), ("cannot", "Cannot be repaired"), ("ok", "Complete"), ("ignored", "Ignored")]
SURE = {"manual": 100, "import": 100, "mac": 98, "serial": 95, "name": 80}          # how well a device and its asset belong together, by the way they were joined
AUTO, HIGH = 75, 90                                    # so sure must a repair be to happen by itself; what is called high confidence
RECENT = 86400                                         # what was seen within this time is not replaced by what GLPI says
PAGE, CHUNK, MOST, LISTED = 50, 400, 20000, 500
FLAGS = ("missing", "complete", "missing_ip", "missing_mac", "conflict", "multiple", "duplicate")
SORTS = ("name", "category", "maker", "model", "location", "department", "now_ip", "glpi_ip", "now_mac", "glpi_mac", "confidence", "state")
OUTCOMES = ("repaired", "skipped", "failed")
UPSERT = "INSERT OR REPLACE INTO device_net (device, born, given, time, url) VALUES (?, ?, ?, ?, ifnull((SELECT url FROM device_net WHERE device = ? AND born = ?), ''))"


def fresh_batch():
    return secrets.token_hex(6)


class Plan:
    """Every device that belongs to an asset, and what could be repaired. Nothing is changed."""

    def __init__(self, links, now, only=None):
        self.links, self.now, self.book = links, now, inventory.Book(links, now)
        book, store = self.book, links.monitor.store
        self.s, self.trusted = book.s, netrules.trusted(links)
        self.how = {r["ref"]: r["how"] for r in links.db.all("SELECT ref, how FROM link WHERE service = 'glpi'")}
        self.owners, self.hardware = {}, {}                # all devices, also the ignored ones
        for d in store.all("SELECT id, ip, address, mac FROM device"):
            for ip in {unify.plain_ip(d["ip"]), unify.plain_ip(d["address"])} - {""}:
                self.owners.setdefault(ip, set()).add(d["id"])
            if d["mac"]:
                self.hardware[d["mac"]] = d["id"]
        self.found = {}                                    # {ref: [pairs with another device that a scan has found]}
        for x in book.open():
            if x["second"] and x["ref"] in book.joined:
                self.found.setdefault(x["ref"], []).append(x)
        self.by_rule = {}
        for rule in netrules.rules(links):
            if rule["on"]:
                for r in netrules.candidates(links, rule, now, book):
                    self.by_rule.setdefault(r["ref"], dict(r, rule=rule))
        self.rows = {}
        for ref, key in book.joined.items():
            if (only is None or key in only) and not (book.assets[ref]["kind"] == "Monitor"):
                r = self.row(ref, key)
                if r:
                    self.rows[key] = r

    def first(self, field, default):
        chosen = self.s.get("first_" + field, "kind")
        return default if chosen == "kind" else chosen

    def row(self, ref, key):
        book, s = self.book, self.s
        a, d, g = book.assets[ref], book.rows[key], addresses.group(book.assets[ref])
        if not g or d["state"] == "ignored":
            return None
        some = addresses.all_of(a, s, self.trusted.get(g, ()), d)
        given = book.given.get(key, "")
        hinted = bool(given) and given == d["ip"] and not d["address"]
        cards = [n for n in a["nics"] if n["mac"] and not addresses.inside(n, a)]
        macs = {n["mac"] for n in cards}
        best = some[0] if some else None
        mine = best["mac"] if best and best["mac"] else next(iter(macs)) if len(macs) == 1 else ""
        if not mine:                                       # without the virtual ones, there may be just one
            real = {n["mac"] for n in cards if not n["virtual"]}
            mine = next(iter(real)) if len(real) == 1 else ""
        now_ip, ips = d["address"] or d["ip"] or "", {x["ip"] for x in some}
        out = {"device": key, "ref": ref, "name": d["name"], "group": g, "maker": a["maker"], "model": a["model"], "location": d["location"] or a["location"], "department": d["department"] or a["department"], "now_ip": now_ip, "glpi_ip": best["ip"] if best else "", "glpi_ips": [x["ip"] for x in some],
               "found_ip": d["ip"] if d["last"] and d["ip"] else "", "now_mac": d["mac"] or "", "glpi_mac": mine if not d["mac"] or d["mac"] not in macs else d["mac"], "confidence": SURE.get(self.how.get(ref), 80), "do": [], "state": "ok", "text": "", "why": "", "conflict": "", "other": None, "source": "glpi", "interface": best["interface"] if best else "",
               "flags": [f for f, on in (("missing_ip", not now_ip), ("missing_mac", not d["mac"]), ("multiple", len(some) > 1)) if on]}
        self.decide(out, a, d, some, macs, ips, hinted)
        if out["conflict"] and "conflict" not in out["flags"]:
            out["flags"].append("conflict")
        if out["state"] in ("repair", "review") and book.ignored.get((key, "net")) == self.sides(out):
            out.update(state="ignored", text="Somebody has decided to leave it as it is", do=[])
        out["mark"] = hashlib.sha256(json.dumps([ref, key, d["created"], now_ip, out["now_mac"], out["glpi_ip"], out["glpi_mac"], out["do"], out["other"], out["conflict"]]).encode()).hexdigest()[:24]
        return out

    @staticmethod
    def sides(r):
        """(ours, theirs) as they are noted when somebody ignores a suggestion. It comes back when one of them changes."""
        return "%s %s" % (r["now_ip"], r["now_mac"]), "%s %s %s" % (r["glpi_ip"], r["glpi_mac"], r["other"]["id"] if r["other"] else "")

    def decide(self, out, a, d, some, macs, ips, hinted):
        """What could be done, and what speaks against it."""
        book, s, ref, key = self.book, self.s, out["ref"], d["id"]
        review = lambda text, do=(), **more: out.update(more, state="review" if s["net_review"] or do else "ok", text=text, do=list(do))          # noqa: E731
        mac_fact = book.facts.get(key, {}).get("mac")
        from_glpi = bool(mac_fact and mac_fact["source"] == "glpi" and mac_fact["value"] == d["mac"])
        seen_now = bool(d["last"] and self.now - d["last"] < RECENT)
        serials, theirs = book.devices.serials[key], matching.serial(a["serial"])
        other = next((k for k in [self.hardware.get(out["glpi_mac"])] if k and k != key), None) if out["glpi_mac"] and not d["mac"] else None
        # 1. It may not be the same machine at all.
        if serials and theirs and theirs not in serials:
            out["conflict"] = "NetMedic knows the serial number %s, and GLPI says %s" % (", ".join(sorted(serials)), a["serial"])
            return review("Check whether this device and this asset are the same machine")
        if d["mac"] and macs and d["mac"] not in macs and not (from_glpi and not seen_now):
            out["conflict"] = "The device has the hardware address %s, and GLPI knows only %s" % (d["mac"], ", ".join(sorted(macs)[:3]))
            if not out["now_ip"]:
                return review("Two different hardware addresses: an address from GLPI may belong to another machine")
            return review("Check the network ports of the asset in GLPI")
        # 2. A scan has found the same machine as a second device.
        found = self.found.get(ref, [])
        if found:
            x, new = found[0], book.rows[found[0]["device"]]
            sign = next((k for k in ("mac", "serial", "name") if k in x["signs"]), "")
            out.update(other={"id": new["id"], "name": new["name"]}, confidence=min(out["confidence"], SURE.get(sign, 60)), found_ip=new["ip"] or out["found_ip"])
            out["flags"].append("duplicate")
            why = x["text"]
            if len(found) > 1 or x["conflict"]:
                out["conflict"] = x["text"] if x["conflict"] else "%d found devices fit this asset" % len(found)
                return review("Compare both entries, and join the right one at Devices > GLPI")
            if not glpi_import.fresh(book, d) or new["state"] != "new" or new["source"] != "found" or glpi_import.busy(self.links, new):
                return review("The same machine is in the list twice (%s). There is a history on both sides, so somebody has to join them at Devices > GLPI" % why)
            out.update(why="Both belong together: " + why, do=["join"], text="Join with %s, which a scan has found at %s" % (new["name"], new["ip"]))
            out["state"] = "repair" if out["confidence"] >= AUTO else "review"
            return None
        rule = self.by_rule.get(ref)
        if rule:
            new = rule["gone"]
            out.update(other={"id": new["id"], "name": new["name"]}, confidence=rule["confidence"], found_ip=new["ip"], why="Both belong together: " + "; ".join(rule["why"]), do=["join"], state="review", text="Join with %s, which a scan has found at the same static address" % new["name"])
            out["flags"].append("duplicate")
            return None
        do, words = [], []
        # 3. The address.
        want, source = out["glpi_ip"], "glpi"
        chosen = self.first("ip", "scan")
        if chosen in ("netbox", "zabbix", "proxmox") and not d["address"]:          # somebody has decided that another system counts more
            told = next((x for x in [addresses.possible(v, v6=s["net_v6"]) for v in book.net.get(key, {}).get(chosen, {}).get("ips", ())] if x), "")
            if told and told != want:
                want, source = told, chosen
        manual = unify.plain_ip(d["address"])
        if d["address"]:
            if manual and ips and manual not in ips:
                out["conflict"] = "Somebody has entered %s here, and GLPI says %s" % (manual, out["glpi_ip"])
                if s["net_manual"]:
                    words.append("What was entered by hand stays")
                else:
                    do.append("address")
                    words.append("Replace the entered address with the one from GLPI, if you select it")
        elif want and s["net_ip"] and want != d["ip"]:
            taken = self.owners.get(want, set()) - {key}
            twice = book.found.ips.get(want, set()) - {ref} if source == "glpi" else set()
            stale = bool(d["ip"]) and (hinted or chosen in ("glpi", "netbox", "zabbix", "proxmox")) and not seen_now
            if d["ip"] and not stale:                      # NetMedic has seen it somewhere else
                static = any(addresses.among(want, [(n[0], n[-1])]) for n in self.trusted.get(out["group"], ()))
                if d["ip"] not in ips and (static or hinted):
                    out["conflict"] = "NetMedic has seen the device at %s, and GLPI says %s" % (d["ip"], want)
                    words.append("The address that was seen stays. Correct the entry in GLPI if it is an old one")
                elif d["ip"] not in ips:
                    out["why"] = "NetMedic sees it at %s, GLPI has %s written down. Addresses change; the one that was seen counts" % (d["ip"], want)
            elif taken:
                who = book.rows.get(min(taken))
                out["conflict"] = "%s already has the address %s" % (who["name"] if who else "An ignored device", want)
                out["flags"].append("duplicate")
                words.append("Two devices cannot have the same address. If they are the same machine, join them at Devices > GLPI")
                if who and who["state"] == "new" and len(taken) == 1:
                    out["other"] = {"id": who["id"], "name": who["name"]}
            elif twice:
                out["conflict"] = "In GLPI, %s has the address %s as well" % (glpi_import.called(book.assets[min(twice)]), want)
                words.append("Only one of them can be right. Correct it in GLPI")
            else:
                do.append("ip")
                out.update(source=source, glpi_ip=want if source == "glpi" else out["glpi_ip"], new_ip=want)
                words.append("%s the address %s%s" % ("Replace %s with" % d["ip"] if d["ip"] else "Fill in", want, "" if source == "glpi" else " from " + inventory.SOURCES[source]))
                out["why"] = "GLPI says so: " + some[0]["why"] if source == "glpi" else "The settings let %s count most for addresses" % inventory.SOURCES[source]
        # 4. The hardware address.
        if s["net_mac"] and out["glpi_mac"] and out["glpi_mac"] != d["mac"] and not out["conflict"]:
            shared = (book.found.hard.get(out["glpi_mac"], set()) | book.found.soft.get(out["glpi_mac"], set())) - {ref}
            if other:
                who = book.rows.get(other)
                out["conflict"] = "%s already has the hardware address %s" % (who["name"] if who else "An ignored device", out["glpi_mac"])
                out["flags"].append("duplicate")
                words.append("Check which of both is this asset")
                do = []
            elif shared:
                out["conflict"] = "In GLPI, %s has the hardware address %s as well" % (glpi_import.called(book.assets[min(shared)]), out["glpi_mac"])
                words.append("A docking station or a copied entry has the address of another one. Correct it in GLPI")
                do = [x for x in do if x != "mac"]
            else:
                do.append("mac")
                words.append("%s the hardware address %s" % ("Replace %s with" % d["mac"] if d["mac"] else "Fill in", out["glpi_mac"]))
        out["do"], out["text"] = do, ". ".join(words)
        if out["conflict"]:
            return review(out["text"], [x for x in do if x == "address"])
        if do:
            out["state"] = "repair" if out["confidence"] >= AUTO else "review"
        elif not out["now_ip"] or not d["mac"]:
            short = [w for w, on in (("IP address", not out["now_ip"]), ("hardware address", not d["mac"])) if on]
            if out["now_ip"]:                              # the next look at the device brings its hardware address, if it is near
                out.update(state="ok", text="GLPI has no hardware address for it")
            else:
                ports = "ports" in a or bool(a["nics"])
                out.update(state="cannot", text="GLPI has no %s for this asset. Enter it at the network port of the asset in GLPI, or here by hand" % " and no ".join(short) if ports else "The network ports of this asset could not be read from GLPI")
        return None

    def wanted(self, r):
        """What may happen by itself with this row, as the settings say."""
        s = self.s
        if r["state"] != "repair" or r["confidence"] < AUTO:
            return []
        return [x for x in r["do"] if x == "join" and s["associate"] or x == "ip" and s["net_fill_ip"] or x == "mac" and s["net_fill_mac"]]


# --- doing it ------------------------------------------------------------------------------------------------------------------------

def put(plan, r, do, who, batch, now):
    """Repair one device. Somebody holds both locks. Returns "" or why it was not done."""
    links, book, key = plan.links, plan.book, r["device"]
    store, db, d, ref = links.monitor.store, links.db, book.rows[key], r["ref"]
    real = store.one("SELECT * FROM device WHERE id = ? AND created = ?", key, d["created"])
    if not real or any(real[k] != d[k] for k in ("address", "ip", "mac", "state")):
        return "The device was changed just now"
    if "join" in do:
        other = book.rows.get(r["other"]["id"])
        return "" if other and glpi_import.one(links, d, other, ref, who, batch, now, r["why"]) else "The found device was changed just now"
    first, then, after = [], [], dict(d)
    log = lambda field, before, value, more: first.append(("INSERT INTO enrich (batch, time, who, device, born, name, field, before, fact, after, source, ref) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (batch, now, who, key, d["created"], d["name"], field, before or "", json.dumps(more), value, r["source"] if field == "ip" else "glpi", ref)))          # noqa: E731
    for x in do:
        if x == "ip":
            value = r.get("new_ip") or r["glpi_ip"]
            if store.one("SELECT 1 AS x FROM device WHERE id != ? AND (ip = ? OR address = ?)", key, value, value):
                return "Another device has the address %s now" % value
            log("ip", d["ip"], value, {"given": book.given.get(key, ""), "first": d["first"], "last": d["last"], "checked": d["checked"]})
            then += [("UPDATE device SET ip = ?, checked = NULL WHERE id = ?", (value, key)), (UPSERT, (key, d["created"], value, now, key, d["created"]))]
            after["ip"] = value
        elif x == "mac":
            value = r["glpi_mac"]
            if store.one("SELECT 1 AS x FROM device WHERE mac = ? AND id != ?", value, key):
                return "Another device has the hardware address %s now" % value
            log("mac", d["mac"], value, book.facts.get(key, {}).get("mac"))
            first.append(("INSERT OR REPLACE INTO fact (device, born, field, value, source, ref, time, synced, who, chosen) VALUES (?, ?, 'mac', ?, 'glpi', ?, ?, ?, ?, 0)", (key, d["created"], value, ref, now, now, who)))
            then.append(("UPDATE device SET mac = ? WHERE id = ?", (value, key)))
            after["mac"] = value
        elif x == "address":
            log("address", d["address"], r["glpi_ip"], None)
            then.append(("UPDATE device SET address = ?, ip = NULL WHERE id = ?", (r["glpi_ip"], key)))
            after.update(address=r["glpi_ip"], ip=None)
    first.append(("DELETE FROM ignored WHERE device = ? AND field = 'net'", (key,)))
    db.write(*first)                                       # first: if the server stops in between, it can still be seen and undone
    store.write(*then, addresslog.entry(d, addresslog.now_is(d), addresslog.now_is(after), r["source"], now, who, r["text"] or "Repair", batch))
    book.rows[key] = after
    return ""


def automatic(links, now, only=None):
    """After a synchronization: repair what is clear, as far as the settings allow it. Returns how many devices were repaired."""
    g = links.services["glpi"]
    s, n, batch = g.set, 0, fresh_batch()
    if not s["net_on"] or s["auto"] == "off" or not s["net_existing"] and only is None:
        return 0
    with g.deciding, links.monitor.store.lock:
        plan = Plan(links, now, only)
        for r in plan.rows.values():
            do = plan.wanted(r)
            if do and not g.cancelled():
                n += not put(plan, r, do, "NetMedic", batch, now)
    if n:
        inventory.note(links, "NetMedic", "Network addresses filled in from GLPI", "%d device%s" % (n, "" if n == 1 else "s"))
        links.changed()
    return n


def back(links, r, who, now):
    """Undo one "ip", "mac" or "address" of the list of changes. Somebody holds the lock of the devices. Returns if it was done."""
    store, db, field = links.monitor.store, links.db, r["field"]
    d = store.one("SELECT * FROM device WHERE id = ? AND created = ?", r["device"], r["born"])
    if not d or (d[field] or "") != r["after"] or field == "ip" and d["address"] or field == "mac" and r["before"] and store.one("SELECT 1 AS x FROM device WHERE mac = ? AND id != ?", r["before"], d["id"]):
        return None
    old, after, steps, more = unify.stored_json(r["fact"] or "{}") or {}, dict(d), [], [("UPDATE enrich SET undone = ?, undone_by = ? WHERE id = ?", (now, who, r["id"]))]
    if field == "ip":
        after["ip"] = r["before"] or None
        steps += [("UPDATE device SET ip = ? WHERE id = ?", (after["ip"], d["id"])), (UPSERT, (d["id"], d["created"], old.get("given") or "", now, d["id"], d["created"]))]
        if old.get("last") is None:                        # what was "seen" since then was seen at the address that is wrong
            steps.append(("UPDATE device SET first = NULL, last = NULL, checked = ? WHERE id = ?", (old.get("checked"), d["id"])))
    elif field == "mac":
        after["mac"] = r["before"] or None
        steps.append(("UPDATE device SET mac = ? WHERE id = ?", (after["mac"], d["id"])))
        more.append(("DELETE FROM fact WHERE device = ? AND field = 'mac'", (d["id"],)))
        if old.get("field"):
            more.append(("INSERT INTO fact (%s) VALUES (%s)" % (", ".join(old), ", ".join("?" * len(old))), list(old.values())))
    else:
        after.update(address=r["before"], ip=None)
        steps.append(("UPDATE device SET address = ?, ip = NULL WHERE id = ?", (r["before"], d["id"])))
    store.write(*steps, addresslog.entry(d, addresslog.now_is(d), addresslog.now_is(after), "undo", now, who, "The repair was undone", r["batch"]))
    db.write(*more)
    return d


def leave(links, keys, who, now):
    """After undoing: the next synchronization does not do the same again, until one of the sides changes."""
    plan = Plan(links, now, set(keys))
    steps = [("INSERT OR REPLACE INTO ignored VALUES (?, ?, 'net', ?, ?, ?, ?)", (k, plan.book.born[k]) + plan.sides(r) + (who, now)) for k, r in plan.rows.items() if r["state"] in ("repair", "review")]
    if steps:
        links.db.write(*steps)


# --- the page ------------------------------------------------------------------------------------------------------------------------

def plan(links, now):
    """Working it out takes a moment with thousands of devices, so turning a page does not do it again."""
    g = links.services["glpi"]
    key = (links.monitor.store.one("SELECT total(id) AS a, count(*) AS b, total(ifnull(last, 0)) AS c FROM device"), links.db.one("SELECT max(id) AS a, count(undone) AS b FROM enrich"), links.db.one("SELECT count(*) AS a, max(time) AS b FROM ignored"), links.db.one("SELECT count(*) AS a, max(time) AS b FROM link"), (links.db.one("SELECT worked FROM service WHERE name = 'glpi'") or {}).get("worked"), json.dumps([g.set[k] for k in sorted(g.set) if k not in g.secrets()], default=str), [r["id"] for r in netrules.rules(links)])
    old = getattr(g, "planned", None)
    if old and old[0] == key and now - old[1] < 20:
        return old[2]
    g.planned = (key, now, Plan(links, now))
    return g.planned[2]


def _whole(r):
    return bool(r["now_ip"] and r["now_mac"]) and not r["conflict"]


def narrow(rows, f):
    """The rows that fit what somebody has chosen on the page."""
    q = (f.get("q") or "").strip().lower()[:200]
    if f.get("state") and f["state"] not in dict(STATES) or f.get("flag") and f["flag"] not in FLAGS or f.get("group") and f["group"] not in addresses.NAMES:
        raise UserError("bad request")
    fits = lambda r: (not f.get("state") or r["state"] == f["state"]) and (not f.get("flag") or f["flag"] in r["flags"] or f["flag"] == "missing" and bool({"missing_ip", "missing_mac"} & set(r["flags"])) or f["flag"] == "complete" and _whole(r)) and (not f.get("group") or r["group"] == f["group"]) and (not f.get("location") or r["location"] == f["location"]) and (not f.get("high") or r["confidence"] >= HIGH) and \
        (not q or q in " ".join([r[k] or "" for k in ("name", "maker", "model", "location", "department", "now_ip", "found_ip", "now_mac", "glpi_mac")] + r["glpi_ips"]).lower())          # noqa: E731
    return [r for r in rows if fits(r)]


def sums(plan):
    """The numbers at the top of the page."""
    rows, db = list(plan.rows.values()), plan.links.db
    has = lambda f: sum(f in r["flags"] for r in rows)          # noqa: E731
    fixed = db.one("SELECT count(DISTINCT device) AS n FROM enrich WHERE undone IS NULL AND field IN ('ip', 'mac', 'address', 'fold')")["n"]
    state = lambda k: sum(r["state"] == k for r in rows)          # noqa: E731
    return {"assets": len(plan.book.assets), "linked": len(rows), "complete": sum(map(_whole, rows)), "missing_ip": has("missing_ip"), "missing_mac": has("missing_mac"), "conflict": has("conflict"), "multiple": has("multiple"), "duplicate": has("duplicate"),
            "repair": state("repair"), "review": state("review"), "fixed": fixed, "cannot": state("cannot"), "ignored": state("ignored")}


def shown(r):
    return dict(r, category=addresses.NAMES[r["group"]], state_text=dict(STATES)[r["state"]], can=bool(r["do"]) and r["state"] in ("repair", "review"))


def ordered(rows, by="name", down=False):
    by = by if by in SORTS else "name"
    rank = {k: n for n, (k, _) in enumerate(STATES)}
    key = {"confidence": lambda r: r["confidence"], "state": lambda r: rank[r["state"]], "now_ip": lambda r: addresses.order(r["now_ip"]), "glpi_ip": lambda r: addresses.order(r["glpi_ip"]), "category": lambda r: addresses.NAMES[r["group"]].lower()}.get(by, lambda r: str(r[by] or "").lower())
    return sorted(sorted(rows, key=lambda r: (r["name"].lower(), r["device"])), key=key, reverse=down)


def page(links, f, now):
    """What Devices > GLPI > Network Repair shows. Nothing is changed."""
    g, book = links.services["glpi"], plan(links, now)
    fit = ordered(narrow(book.rows.values(), f), f.get("sort") or "state", f.get("order") == "down")
    n = f.get("page") or 0
    info = g.state().get("info") or {}
    return {"now": now, "on": g.set["net_on"], "sums": sums(book), "rows": [shown(r) for r in fit[n * PAGE:(n + 1) * PAGE]], "fit": len(fit), "page": n, "pages": (len(fit) + PAGE - 1) // PAGE, "states": STATES, "groups": [[k, w] for k, w in addresses.GROUPS if any(r["group"] == k for r in book.rows.values())],
            "locations": sorted({r["location"] for r in book.rows.values() if r["location"]}, key=str.lower), "read": info.get("addresses"), "run": progress(g.repairing) if g.repairing else None, "sync": g.progress, "busy": g.busy, "last": last_batch(links), "high": HIGH}


def last_batch(links):
    r = links.db.one("SELECT batch, time, who, count(DISTINCT device) AS devices FROM enrich WHERE field IN ('ip', 'mac', 'address', 'fold') AND undone IS NULL GROUP BY batch ORDER BY max(id) DESC LIMIT 1")
    return dict(r) if r and r["batch"] else None


def pick(links, f, now):
    """{device: mark} of everything that can be repaired and fits, over all pages; for "select all"."""
    rows = [r for r in narrow(plan(links, now).rows.values(), f) if r["do"] and r["state"] == "repair"]
    return {"marks": {str(r["device"]): r["mark"] for r in rows}, "count": len(rows)}


def _marks(body, more=()):
    marks = body.get("marks") if isinstance(body, dict) and set(body) == {"marks"} | set(more) else None
    if not isinstance(marks, dict) or not marks or len(marks) > MOST or any(not k.isdigit() or len(k) > 12 or not isinstance(m, str) or len(m) != 24 for k, m in marks.items()):
        raise UserError("choose at least one device")
    return {int(k): m for k, m in marks.items()}


def preview(links, body, now):
    """What would happen to the chosen devices, before anything does."""
    marks, book = _marks(body), Plan(links, now)
    rows, gone = [], []
    for key, mark in marks.items():
        r = book.rows.get(key)
        why = judge(r, mark)
        (gone if why else rows).append(dict(shown(r) if r else {"device": key, "name": "Device %d" % key}, why_not=why))
    count = lambda x: sum(x in r["do"] for r in rows)          # noqa: E731
    rows = ordered(rows)
    return {"now": now, "rows": rows[:LISTED], "count": len(rows), "gone": gone[:LISTED], "skipped": len(gone), "cloud": [[r["name"], t] for r in rows[:40] for t in merakifind.lines(links, r["device"])[:2]][:20], "ips": count("ip"), "macs": count("mac"), "joins": count("join"), "replaced": count("address") + sum(1 for r in rows if "ip" in r["do"] and r["now_ip"]), "low": sum(r["confidence"] < HIGH for r in rows), "marks": {str(r["device"]): r["mark"] for r in rows}}


def judge(r, mark):
    """Why a row cannot be repaired as it was shown, or ""."""
    if not r:
        return "The device or its asset no longer exists, or they no longer belong together"
    if r["mark"] != mark:
        return "It has changed since the preview%s" % (": " + r["conflict"] if r["conflict"] else "")
    if not r["do"] or r["state"] not in ("repair", "review"):
        return r["conflict"] or r["text"] or "There is nothing to repair any more"
    return ""


def begin(links, who, body, now):
    marks = _marks({"marks": body.get("marks")} if isinstance(body, dict) and set(body) <= {"marks", "check"} else {})
    if not isinstance(body.get("check", False), bool):
        raise UserError("bad request")
    g = links.services["glpi"]
    with g.deciding:
        if g.repairing and g.repairing["running"]:
            raise UserError("a repair is running already; wait until it is done")
        g.repairing = dict({k: 0 for k in OUTCOMES}, id=fresh_batch(), who=who, started=now, ended=None, running=True, stop=False, check=body.get("check", False), checked=0, answered=0, total=len(marks), done=0, batch=None, reasons={}, rows=[])
        return g.repairing, marks


def work(links, x, marks, now):
    """The repair itself, a part after the other, each after a new look. Between two parts others get their turn. Never raises."""
    g, keys, fixed = links.services["glpi"], list(marks), []
    try:
        for at in range(0, len(keys), CHUNK):
            some, why, out = keys[at:at + CHUNK], "NetMedic was stopped before it got to it" if links.monitor.stopping else "It was cancelled before it got to it" if x["stop"] else "", []
            if not why:
                try:
                    with g.deciding, links.monitor.store.lock:
                        plan = Plan(links, now, set(some))
                        for key in some:
                            r = plan.rows.get(key)
                            no = judge(r, marks[key]) or put(plan, r, r["do"], x["who"], x["id"], now)
                            out.append((key, r["name"] if r else "Device %d" % key, "skipped" if no else "repaired", no or r["text"]))
                except UserError as e:
                    why = str(e)
                except Exception as e:
                    journal.trouble("Network repair")
                    why = "Internal error: %s" % type(e).__name__
            done = {k for k, *_ in out}
            out += [(k, "Device %d" % k, "failed", why) for k in some if k not in done]
            for key, name, outcome, text in out:
                x[outcome] += 1
                if outcome == "repaired":
                    fixed.append(key)
                else:
                    kind = (outcome, text.split(":")[0])
                    x["reasons"][kind] = x["reasons"].get(kind, 0) + 1
                if len(x["rows"]) < LISTED:
                    x["rows"].append({"device": key, "name": name, "outcome": outcome, "text": text})
            x["done"] = at + len(some)
            time.sleep(0.005)                              # whoever waits for the lock gets it now
        if fixed:
            x["batch"] = x["id"]
        inventory.note(links, x["who"], "Network information repaired", "%d device%s; %d skipped, %d failed" % (x["repaired"], "" if x["repaired"] == 1 else "s", x["skipped"], x["failed"]))
        links.changed()
        if x["check"]:
            connectivity(links, x, fixed)
    except Exception:
        journal.trouble("Network repair")
    finally:
        x.update(running=False, ended=time.time())


def connectivity(links, x, keys):
    """The administrator wants to know at once if the repaired devices answer. Only this makes one of them "online"."""
    from concurrent.futures import ThreadPoolExecutor

    from . import devices
    store = links.monitor.store

    def one(key):
        if not (x["stop"] or links.monitor.stopping):
            try:
                devices.look_now(links.monitor, key, time.time())
            except (OSError, UserError):
                pass
            d = store.one("SELECT last, checked FROM device WHERE id = ?", key)
            x["checked"] += 1
            x["answered"] += bool(d and d["last"] and d["last"] >= x["started"])
    with ThreadPoolExecutor(16) as pool:
        list(pool.map(one, keys))


def progress(x):
    """The state of a repair, for the page."""
    return dict({k: v for k, v in x.items() if k != "stop"}, reasons=[[k, text, n] for (k, text), n in sorted(list(x["reasons"].items()), key=lambda r: -r[1])][:20], rows=list(x["rows"])) if x else None


def launch(links, who, body, now):
    x, marks = begin(links, who, body, now)
    links.submit(work, links, x, marks, now)
    return progress(x)


def apply(links, who, body, now):
    """Repair at once and wait for it."""
    x, marks = begin(links, who, body, now)
    work(links, x, marks, now)
    return progress(x)


def ignore(links, who, body, now):
    """Leave these devices as they are, until one of the sides changes; or show the suggestions again."""
    if not isinstance(body, dict) or not isinstance(body.get("on"), bool):
        raise UserError("bad request")
    marks = _marks(body, ("on",))
    with links.services["glpi"].deciding:
        plan = Plan(links, now, set(marks))
        rows = [r for k, r in plan.rows.items() if r["state"] in (("repair", "review") if body["on"] else ("ignored",))]
        steps = [("INSERT OR REPLACE INTO ignored VALUES (?, ?, 'net', ?, ?, ?, ?)", (r["device"], plan.book.born[r["device"]]) + plan.sides(r) + (who, now)) if body["on"] else ("DELETE FROM ignored WHERE device = ? AND field = 'net'", (r["device"],)) for r in rows]
        if steps:
            links.db.write(*steps)
    links.audit("data", "Network suggestions ignored" if body["on"] else "Network suggestions shown again", who, "%d device%s" % (len(rows), "" if len(rows) == 1 else "s"))
    return {"count": len(rows)}


def export(links, f, now):
    from .virtview import table
    rows = ordered(narrow(plan(links, now).rows.values(), f), f.get("sort") or "state", f.get("order") == "down")
    return table(["Device", "Category", "Manufacturer", "Model", "Location", "Department", "IP address in NetMedic", "IP address in GLPI", "Discovered IP address", "Hardware address in NetMedic", "Hardware address in GLPI", "Confidence %", "State", "Proposed action", "Conflict", "Explanation"],
                 [[r["name"], addresses.NAMES[r["group"]], r["maker"], r["model"], r["location"], r["department"], r["now_ip"], " ".join(r["glpi_ips"]), r["found_ip"], r["now_mac"], r["glpi_mac"], r["confidence"], dict(STATES)[r["state"]], r["text"], r["conflict"], r["why"]] for r in rows])


# --- for the Health Center ------------------------------------------------------------------------------------------------------------

def statistics(links, now):
    """[{...}] for each category: how complete the network information is. Counted once after each synchronization."""
    plan, out = Plan(links, now), {}
    book, twice_ip, twice_mac = plan.book, plan.book.found.ips, plan.book.found.hard
    fixed = {r["device"] for r in links.db.all("SELECT DISTINCT device FROM enrich WHERE undone IS NULL AND field IN ('ip', 'mac', 'address', 'fold')")}
    zero = dict.fromkeys(("assets", "with_ip", "with_mac", "missing_ip", "missing_mac", "several", "ports", "names", "ips", "same_ip", "same_mac", "repaired", "review"), 0)
    for ref, a in book.assets.items():
        g = addresses.group(a)
        if not g:
            continue
        t, cards = out.setdefault(g, dict(zero)), a["nics"]
        ips, macs = {ip for n in cards for ip in n["ips"]}, {n["mac"] for n in cards if n["mac"]}
        t["assets"] += 1
        t["with_ip" if ips else "missing_ip"] += 1
        t["with_mac" if macs else "missing_mac"] += 1
        t["several"] += len([n for n in cards if n["mac"] or n["ips"]]) > 1
        ports = a.get("ports") or []
        t["ports"] += len(ports)
        t["names"] += sum(1 for n in ports if n["host"])
        t["ips"] += sum(len(n["ips"]) for n in ports)
        t["same_ip"] += any(len(twice_ip.get(ip, ())) > 1 for ip in ips if addresses.possible(ip))
        t["same_mac"] += any(len(twice_mac.get(m, ())) > 1 for m in macs)
        key = book.joined.get(ref)
        t["repaired"] += key in fixed
        t["review"] += plan.rows.get(key, {}).get("state") == "review"
    return [dict(out[k], key=k, name=n) for k, n in addresses.GROUPS if k in out]
