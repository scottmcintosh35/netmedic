"""Assets of GLPI become devices, also those that no scan has found: what would happen, doing it, and undoing it.

Every asset is exactly one thing here: a device already, or something that can be imported, or something that somebody has to
look at first, or it is left out for a reason that the page shows. An import only enters a device in the list. It is not watched
and not looked for, and as long as NetMedic has never seen it, it is not called offline.

When a scan later finds a machine that clearly is such a device, both become one: the device of the list stays, with everything
that people have written about it, and takes over what the scan has learned. Every import and every such joining can be undone.
"""
import hashlib
import json
import re
import secrets

from . import devices, inventory, matching, unify
from .core import UserError

GROUPS = [("computer", "Computers"), ("server", "Servers"), ("laptop", "Laptops"), ("printer", "Printers"), ("switch", "Switches"), ("router", "Routers"), ("firewall", "Firewalls"), ("access_point", "Wireless access points"), ("phone", "VoIP phones"),
          ("other", "Other network-connected equipment"), ("mobile", "Mobile phones"), ("plain", "Equipment without a sign of a network connection")]
USUAL = [k for k, _ in GROUPS if k not in ("mobile", "plain")]
CATEGORY = {"server": "server", "laptop": "laptop", "printer": "printer", "switch": "switch", "router": "router", "firewall": "router", "access_point": "access_point", "phone": "phone", "mobile": "phone"}
# What the type or the model of an asset may be called. The first that fits counts.
NETWORK = [("firewall", r"firewall|\bfw\d*\b|\butm\b|fortigate|sonicwall|palo.?alto|\basa\b"), ("access_point", r"access.?point|\bw?aps?\d*\b|wireless|wi-?fi|wlan"), ("switch", r"switch|\bsw\d*\b"), ("router", r"router|gateway|\brtr?\d*\b|\bwan\b")]
PORTABLE = re.compile(r"laptop|notebook|portable|convertible|detachable|tablet|ultrabook", re.I)
RACK = re.compile(r"server|rack.?mount|blade|hypervisor", re.I)
MOBILE = re.compile(r"smart.?phone|mobile|cell(?:ular| ?phone)|iphone|android|\bgsm\b", re.I)
CONNECTED = re.compile(r"network|\bip\b|camera|cctv|\bnvr\b|\bups\b|\bpdu\b|\bnas\b|storage|access.?point|wireless|wi-?fi|router|switch|server|gateway|voip|print|scanner|copier|controller|time clock|badge", re.I)
DO = [("new", "Can be imported"), ("adopt", "Found by a scan, waits for a name"), ("ask", "To review"), ("double", "Twice in GLPI"), ("imported", "Imported"), ("matched", "Matched with a device"), ("skip", "Skipped")]
WHY = {"refused": "Somebody has said that it belongs to no device", "removed": "It was imported before, and removed or undone here", "bare": "It has no name, serial number, asset tag or hardware address", "plain": "Nothing says that it has a network connection", "group": "This category is not chosen in the settings"}
KEPT = "used since then"
PAGE, CHUNK = 50, 400


def group_of(a):
    """The category of an asset for the import, one of GROUPS."""
    words, kind = " ".join((a["type"], a["model"])), a["kind"]
    if kind == "Computer":
        said = inventory.kind_of(a)
        return "server" if said == "server" or RACK.search(a["type"]) and said != "workstation" else "laptop" if said == "laptop" or PORTABLE.search(a["type"]) else "computer"
    if kind == "Printer":
        return "printer"
    if kind == "Phone":
        return "mobile" if MOBILE.search(words) else "phone"
    if kind == "NetworkEquipment":
        return next((k for w in (a["type"], a["model"], a["host"]) for k, pattern in NETWORK if re.search(pattern, w, re.I)), "other")
    if kind == "Monitor":
        return "plain"
    return "other" if any(n["mac"] or n["ips"] for n in a["nics"]) or CONNECTED.search(words) else "plain"


def category_of(a, group):
    return CATEGORY.get(group) or inventory.kind_of(a) or ("workstation" if group == "computer" and re.search(r"desktop|tower|workstation|\bpc\b", a["type"], re.I) else "other")


def called(a):
    """A name that never contains a person: GLPI may say PC-10 (Dana Reed)."""
    return a["host"] or a["ref"].replace(":", " ")


def findable(a):
    """Is there a sign by which a later scan can recognize it? A scan sees hardware addresses, and names if there is a name server."""
    return any(n["mac"] and not n["virtual"] and not matching.made_up(n["mac"]) for n in a["nics"]) or any(matching.telling(short) for short, _ in matching.Assets.hosts(a))


def waiting(d):
    """Is this a device that was imported, and that nobody has looked for or seen since?"""
    return d["source"] == "glpi" and d["last"] is None and d["checked"] is None


def awaited(links):
    """The numbers of the imported devices that a later scan will be joined with."""
    g = links.services.get("glpi")
    if not (g and g.on and g.set["associate"] and links.used() and links.monitor.store):
        return frozenset()
    rows = {d["id"] for d in links.monitor.store.all("SELECT id, source, last, checked FROM device WHERE source = 'glpi' AND last IS NULL") if waiting(d)}
    if not rows:
        return frozenset()
    assets = g.assets()
    return frozenset(d for ref, d in unify.linked(links, "glpi")[0].items() if d in rows and ref in assets and findable(assets[ref]))


# --- what would happen ----------------------------------------------------------------------------------------------------------

def doubles(found):
    """{ref: (another one, words)} of assets that seem to be the same machine. Two different serial numbers mean two machines."""
    out = {}
    for sets, words in ((found.serials, "the same serial number"), (found.hard, "the same hardware address"), ({k: v for k, v in found.names.items() if matching.telling(k)}, "the same name")):
        for refs in sets.values():
            if 1 < len(refs) <= 50:
                known = {r: matching.serial(found.all[r]["serial"]) for r in refs}
                for r in refs:
                    other = next((o for o in sorted(refs) if o != r and (not known[r] or not known[o] or known[r] == known[o])), None)
                    if other:
                        out.setdefault(r, (other, words))
    return out


def removed(book):
    """The assets that were imported once, and whose device was deleted or whose import was undone."""
    return {r["ref"] for r in book.links.db.all("SELECT ref, device, born, undone FROM enrich WHERE field = 'import'") if r["undone"] or book.born.get(r["device"]) != r["born"]}


def another(d, a, book, entry):
    """Is an address that both have at a different time all there is, and are they clearly two machines?"""
    if set(entry["signs"]) != {"address"} or entry["conflict"]:
        return False
    own, mine = book.found.own.get(a["ref"]), book.devices.serials.get(d["id"])
    return bool(d["mac"] and own and d["mac"] not in own and not matching.made_up(d["mac"]) or mine and matching.serial(a["serial"]) and matching.serial(a["serial"]) not in mine)


def plan(book):
    """{ref: {"group", "do", "why", "device"}} of every asset; "do" is one of DO."""
    out, asked, twins, gone, chosen = {}, {}, doubles(book.found), removed(book), set(book.s["groups"])
    refused = {ref for d, ref in book.refused if d is None}
    for x in book.open():
        if not another(book.rows[x["device"]], book.assets[x["ref"]], book, x):
            asked.setdefault(x["ref"], []).append(x)
    for ref, a in book.assets.items():
        group, device = group_of(a), book.joined.get(ref)
        if device:
            d = book.rows[device]
            row = {"do": "adopt" if d["state"] == "new" else "imported" if d["source"] == "glpi" else "matched", "why": "", "device": device}
        elif ref in refused:
            row = {"do": "skip", "why": "refused"}
        elif ref in gone:
            row = {"do": "skip", "why": "removed"}
        elif ref in asked:
            x = asked[ref][0]
            row = {"do": "ask", "why": "%s: %s" % (book.rows[x["device"]]["name"], x["text"]), "device": x["device"]}
        elif ref in twins:
            other, words = twins[ref]
            row = {"do": "double", "why": "%s has %s" % (called(book.assets[other]), words), "other": other}
        elif not (a["host"] or a["serial"] or a["asset"] or any(n["mac"] for n in a["nics"])):
            row = {"do": "skip", "why": "bare"}
        elif group not in chosen:
            row = {"do": "skip", "why": "plain" if group == "plain" else "group"}
        else:
            row = {"do": "new", "why": ""}
        out[ref] = dict({"device": None}, group=group, **row)
    return out


def ready(book, rows):
    """The assets that are imported without a question, and a stamp of exactly this selection."""
    refs = sorted(ref for ref, r in rows.items() if r["do"] in ("new", "adopt"))
    stamp = hashlib.sha256(json.dumps([[ref, rows[ref]["do"], rows[ref]["group"], book.assets[ref]["host"]] for ref in refs]).encode()).hexdigest()[:24]
    return refs, stamp


def tally(book, rows):
    """The numbers of the page for each category, and why assets were skipped."""
    keys = ("total", "imported", "matched", "missing", "ready", "review", "no_network", "duplicates", "conflicts", "never", "skipped")
    count = {k: dict.fromkeys(keys, 0) for k, _ in GROUPS}
    clash = {ref for _, ref, _ in book.sort()["conflict"]}
    reasons = {}
    for ref, r in rows.items():
        a, c, d = book.assets[ref], count[r["group"]], book.rows.get(book.joined.get(ref))
        c["total"] += 1
        c["imported"] += r["do"] == "imported"
        c["matched"] += r["do"] == "matched"
        c["missing"] += r["do"] not in ("imported", "matched")          # one that waits under New is not among the known devices either
        c["ready"] += r["do"] in ("new", "adopt")
        c["review"] += r["do"] == "ask"
        c["skipped"] += r["do"] == "skip"
        c["duplicates"] += r["do"] == "double"
        c["conflicts"] += ref in clash
        c["no_network"] += not any(n["mac"] or n["ips"] for n in a["nics"])
        c["never"] += bool(d) and d["last"] is None
        if r["do"] == "skip":
            reasons[r["why"]] = reasons.get(r["why"], 0) + 1
    total = {k: sum(c[k] for c in count.values()) for k in keys}
    return [dict(c, key=k, name=n, chosen=k in book.s["groups"]) for k, n in GROUPS for c in [count[k]]], total, [[WHY[k], n] for k, n in sorted(reasons.items(), key=lambda x: -x[1])]


def page(links, people, now, q="", group="", do="", number=0):
    """Everything that the page Devices > GLPI > Import shows. Nothing is changed."""
    if group and group not in dict(GROUPS) or do and do not in dict(DO, ready=""):
        raise UserError("bad request")
    book = inventory.Book(links, now)
    rows = plan(book)
    refs, stamp = ready(book, rows)
    groups, total, reasons = tally(book, rows)
    q, s, info = (q or "").strip().lower()[:200], book.s, book.x.state()
    fit = [ref for ref, r in rows.items() if (not group or r["group"] == group) and (not do or r["do"] == do or do == "ready" and r["do"] in ("new", "adopt"))]
    if q:
        text = lambda a: " ".join([a[k] for k in ("host", "serial", "asset", "maker", "model", "type", "location", "department", "entity")] + ([a["user"], a["name"]] if people else []) + [n["mac"] + " " + " ".join(n["ips"]) for n in a["nics"]]).lower()          # noqa: E731
        fit = [ref for ref in fit if q in text(book.assets[ref])]
    fit.sort(key=lambda ref: (called(book.assets[ref]).lower(), ref))
    kinds, words = dict(devices.CATEGORIES), dict(DO)
    shown = [dict(inventory.plain(book.assets[ref], people), name=book.assets[ref]["name"] if people else called(book.assets[ref]), network=network(book.assets[ref]), link=book.x.link(ref), do=rows[ref]["do"], text=words[rows[ref]["do"]], why=WHY.get(rows[ref]["why"], rows[ref]["why"]), group=dict(GROUPS)[rows[ref]["group"]], category=kinds[category_of(book.assets[ref], rows[ref]["group"])],
                  device={"id": rows[ref]["device"], "name": book.rows[rows[ref]["device"]]["name"]} if rows[ref]["device"] else None, other=rows[ref].get("other")) for ref in fit[number * PAGE:(number + 1) * PAGE]]
    return {"now": now, "state": info, "groups": groups, "total": total, "reasons": reasons, "rows": shown, "fit": len(fit), "page": number, "pages": (len(fit) + PAGE - 1) // PAGE, "ready": len(refs), "stamp": stamp, "kinds": DO, "room": max(0, devices.MAX_DEVICES - links.monitor.store.one("SELECT count(*) AS n FROM device")["n"]),
            "settings": {k: s[k] for k in ("bring", "preview", "associate", "groups")}, "totals": totals(info["info"])}


def network(a):
    """The hardware addresses and the addresses of an asset, for showing them."""
    real = [n for n in a["nics"] if not n["virtual"]] or a["nics"]
    return list(dict.fromkeys(x for n in real for x in [n["mac"]] + n["ips"] if x))[:4]


def totals(info):
    """Why the numbers of GLPI are larger than those of the synchronization, for each kind of asset."""
    from .glpi_api import KINDS
    return [dict(t, name=dict(KINDS)[k], unknown=max(0, t["total"] - t["trash"] - t["templates"] - t["read"])) for k, t in (info.get("totals") or {}).items() if k in dict(KINDS)]


# --- doing it --------------------------------------------------------------------------------------------------------------------

def bring(links, book, rows, refs, who, now):
    """Enter these assets in the list of devices, many in one step. Returns (batch, how many)."""
    store, db, s, batch, n = links.monitor.store, links.db, book.s, secrets.token_hex(6), 0
    adopt, fresh = [r for r in refs if rows[r]["do"] == "adopt"], [r for r in refs if rows[r]["do"] != "adopt"]
    fields = ("id", "name", "text", "category", "address", "mac", "location", "department", "notes", "important", "tell", "state", "source", "created")
    for at in range(0, len(fresh), CHUNK):
        with store.lock:                                   # nobody else enters a device while the numbers are given out
            top, used = store.one("SELECT max(id) AS n FROM device")["n"] or 0, {d["mac"] for d in store.all("SELECT mac FROM device WHERE mac IS NOT NULL")}
            room = devices.MAX_DEVICES - store.one("SELECT count(*) AS n FROM device")["n"]
            first, then = [], []
            for ref in fresh[at:at + CHUNK][:max(0, room)]:
                a, top = book.assets[ref], top + 1
                own = sorted(m for m in book.found.own.get(ref, ()) if len(book.found.hard[m]) == 1 and m not in used)
                mac = own[0] if len(own) == 1 and s["associate"] else None          # of several nobody knows which one is in use; the next scan tells
                used.add(mac)
                theirs = {k: v for k, v in inventory.values(a, s).items() if k in s["fields"]}
                theirs["category"] = category_of(a, rows[ref]["group"]) if "category" in s["fields"] else "other"
                d = dict.fromkeys(fields, "")
                d.update({k: v[:inventory.CORE[k]] for k, v in theirs.items() if k in inventory.CORE}, id=top, name=called(a)[:60], mac=mac, important=0, tell=1, state="known", source="glpi", created=now)
                first.append(("INSERT INTO device (%s) VALUES (%s)" % (", ".join(fields), ", ".join("?" * len(fields))), [d[f] for f in fields]))
                then += [("DELETE FROM link WHERE service = 'glpi' AND (ref = ? OR device = ?)", (ref, top)), ("INSERT INTO link VALUES ('glpi', ?, ?, ?, 'import', ?)", (ref, top, now, now)), ("DELETE FROM fact WHERE device = ?", (top,)), ("DELETE FROM ignored WHERE device = ?", (top,)),
                         ("INSERT INTO enrich (batch, time, who, device, born, name, field, before, fact, after, source, ref) VALUES (?, ?, ?, ?, ?, ?, 'import', '', ?, ?, 'glpi', ?)", (batch, now, who, top, now, d["name"], json.dumps(dict(d, text="")), "From GLPI", ref))]          # a description may name a person, and is only kept where the others are
                then += [("INSERT INTO fact (device, born, field, value, source, ref, time, synced, who) VALUES (?, ?, ?, ?, 'glpi', ?, ?, ?, ?)", (top, now, k, d[k] if k in inventory.CORE else v, ref, now, now, who)) for k, v in theirs.items() if v and not (k == "category" and v == "other")]
            if not first:
                break
            store.write(*first)
            db.write(*then)
            n += len(first)
    for ref in adopt:
        device = book.joined[ref]
        n += any(r["field"] == "state" for r in inventory.put(book, device, [dict(r) for r in book.compare(book.rows[device], book.assets[ref]) if r["field"] == "state" or r["state"] == "missing" and r["field"] in s["fields"]], batch, who, now))
    if n:
        inventory.note(links, who, "Devices imported from GLPI", "%d device%s" % (n, "" if n == 1 else "s"))
        links.changed()
    return batch if n else None, n


def apply(links, who, body, now):
    """What somebody has chosen on the page. body: {"refs": "all" for everything that is clear, or [ref], "groups": only these or None, "stamp"}."""
    if not isinstance(body, dict) or set(body) != {"refs", "groups", "stamp"} or not (body["refs"] == "all" or isinstance(body["refs"], list) and 0 < len(body["refs"]) <= devices.MAX_DEVICES and all(isinstance(r, str) for r in body["refs"])):
        raise UserError("choose at least one asset")
    if body["groups"] is not None and (not isinstance(body["groups"], list) or not body["groups"] or any(g not in dict(GROUPS) for g in body["groups"])):
        raise UserError("choose at least one category")
    g = links.services["glpi"]
    with g.lock:
        book = inventory.Book(links, now)
        rows = plan(book)
        refs, stamp = ready(book, rows)
        if body["refs"] == "all":
            if body["stamp"] != stamp:
                raise UserError("something has changed since the preview; look at it again")
        else:                                              # one by one, somebody may also import what NetMedic would leave alone
            refs = [r for r in dict.fromkeys(body["refs"]) if r in rows and rows[r]["do"] not in ("imported", "matched")]
        if body["groups"] is not None:
            refs = [r for r in refs if rows[r]["group"] in body["groups"]]
        if not refs:
            raise UserError("there is nothing to import any more; look at the list again")
        fresh = sum(1 for r in refs if rows[r]["do"] != "adopt")
        room = devices.MAX_DEVICES - links.monitor.store.one("SELECT count(*) AS n FROM device")["n"]
        if fresh > room:
            raise UserError("the list of devices has room for %d more, and these are %d; choose fewer categories" % (max(0, room), fresh))
        batch, n = bring(links, book, rows, refs, who, now)
    return {"devices": n, "batch": batch}


def automatic(links, now):
    """After a synchronization: join what a scan has found with what was imported, and import if the settings say so."""
    s = links.services["glpi"].set
    links.changed()
    if s["associate"]:
        fold(links, now)
    if s["bring"] == "all" and not s["preview"]:
        book = inventory.Book(links, now)
        rows = plan(book)
        refs = [r for r in ready(book, rows)[0] if rows[r]["do"] == "new"]
        if refs:
            bring(links, book, rows, refs, "NetMedic", now)


# --- a scan has found what was imported -------------------------------------------------------------------------------------------

def busy(links, d):
    """Is there more about a device than its row in the list? Then no program decides what becomes of it."""
    store, db = links.monitor.store, links.db
    return bool(d["important"] or d["notes"] or d["schedule"] or store.one("SELECT 1 AS x FROM device_log WHERE device = ?", d["id"]) or store.one("SELECT 1 AS x FROM cases WHERE site = 0 AND root = ?", "device:%d" % d["id"]) or
                db.one("SELECT 1 AS x FROM agent WHERE device = ? AND born = ?", d["id"], d["created"]) or db.one("SELECT 1 AS x FROM link WHERE device = ? AND born = ? AND service != 'glpi'", d["id"], d["created"]) or db.one("SELECT 1 AS x FROM ticket_about WHERE kind = 'device' AND ref = ?", str(d["id"])) or
                links.remarked(d["id"]))


def fold(links, now):
    """Join found devices with the imported ones that they clearly are. If two fit the same one, somebody has to decide."""
    book, by = inventory.Book(links, now), {}
    for x in book.open():
        if x["second"] and x["ref"] in book.joined:
            by.setdefault(x["ref"], []).append(book.rows[x["device"]])
    n, batch = 0, secrets.token_hex(6)
    for ref, found in by.items():
        d = book.rows[book.joined[ref]]
        if len(found) == 1 and waiting(d) and found[0]["state"] == "new" and found[0]["source"] == "found" and not busy(links, found[0]):
            n += one(links, d, found[0], ref, "NetMedic", batch, now)
    if n:
        inventory.note(links, "NetMedic", "Imported devices found in the network", "%d device%s" % (n, "" if n == 1 else "s"))
        links.changed()
    return n


NET = ("mac", "ip", "first", "last", "checked")          # what a scan has learned about a device


def one(links, keep, gone, ref, who, batch, now):
    """The device `gone` is the same as `keep`: its row is written down for undoing, and leaves the list. Returns if it was done."""
    store, db = links.monitor.store, links.db
    with store.lock:
        a, b = (store.one("SELECT * FROM device WHERE id = ? AND created = ?", d["id"], d["created"]) for d in (keep, gone))
        if not a or not b or any(a[k] != keep[k] or b[k] != gone[k] for k in NET):
            return False
        new = {k: a[k] if gone["source"] == "glpi" else b[k] if b[k] is not None else a[k] for k in NET}
        if gone["source"] == "glpi" and not a["mac"]:
            new["mac"] = b["mac"]
        db.write(("INSERT INTO enrich (batch, time, who, device, born, name, field, before, fact, after, source, ref) VALUES (?, ?, ?, ?, ?, ?, 'fold', ?, ?, ?, 'glpi', ?)", (batch, now, who, a["id"], a["created"], a["name"], "Two entries", json.dumps({"gone": dict(b, text="") if b["source"] == "glpi" else b, "had": {k: a[k] for k in NET}, "got": new}), "One, with %s" % b["name"], ref)),
                 ("DELETE FROM fact WHERE device = ?", (b["id"],)), ("DELETE FROM ignored WHERE device = ?", (b["id"],)), ("DELETE FROM link WHERE device = ? AND born = ?", (b["id"], b["created"])))
        store.write(("DELETE FROM device WHERE id = ?", (b["id"],)), ("UPDATE device SET %s WHERE id = ?" % ", ".join(k + " = ?" for k in NET), [new[k] for k in NET] + [a["id"]]))
    return True


def replaced(links, ref, device, who, now):
    """Somebody has joined an asset with a device. If a device that was only imported had it before, that one is the same machine and leaves the list. Call it before the link is changed."""
    store, old = links.monitor.store, unify.linked(links, "glpi")[0].get(ref)
    a, b = (store.one("SELECT * FROM device WHERE id = ?", k) if k else None for k in (device, old))
    if not a or not b or old == device or not waiting(b) or busy(links, b):
        return False
    if a["state"] == "new" and a["source"] == "found" and not busy(links, a):          # then the one of the list stays, as after a scan
        return one(links, b, a, ref, who, secrets.token_hex(6), now) and "kept"
    return one(links, a, b, ref, who, secrets.token_hex(6), now)


# --- undoing -----------------------------------------------------------------------------------------------------------------------

def touched(links, d, was, facts):
    """Has somebody done something with an imported device since then, or has NetMedic seen it?"""
    return d["last"] is not None or busy(links, d) or bool(d["address"]) or any((d[k] or "") != (was.get(k) or "") and (d[k] or "") != facts.get(k) for k in inventory.CORE)


def undo(links, who, rows, now):
    """rows: of the list of changes, "import" or "fold". Returns (how many, [what stays as it is])."""
    store, db, n, kept = links.monitor.store, links.db, 0, []
    done = lambda r: ("UPDATE enrich SET undone = ?, undone_by = ? WHERE id = ?", (now, who, r["id"]))          # noqa: E731
    for r in (r for r in rows if r["field"] == "fold"):
        x = unify.stored_json(r["fact"])
        with store.lock:
            d = store.one("SELECT * FROM device WHERE id = ? AND created = ?", r["device"], r["born"])
            gone = x["gone"]
            free = not store.one("SELECT 1 AS x FROM device WHERE id = ?", gone["id"])
            if not d or d["mac"] != x["got"]["mac"] or gone["mac"] and store.one("SELECT 1 AS x FROM device WHERE mac = ? AND id != ?", gone["mac"], d["id"]):
                kept.append("%s: %s" % (r["name"], KEPT))
                continue
            seen = {k: d[k] for k in ("ip", "last", "checked")} if gone["source"] != "glpi" else {}          # also what was learned since then
            row = dict(gone, **seen, id=gone["id"] if free else (store.one("SELECT max(id) AS n FROM device")["n"] + 1))
            back = {k: x["had"][k] for k in NET} if gone["source"] != "glpi" else {"mac": x["had"]["mac"]}
            steps = [("UPDATE device SET %s WHERE id = ?" % ", ".join(k + " = ?" for k in back), list(back.values()) + [d["id"]]), ("INSERT INTO device (%s) VALUES (%s)" % (", ".join(row), ", ".join("?" * len(row))), list(row.values()))]
            store.write(*steps)
            apart = row["id"] if gone["source"] != "glpi" else d["id"]          # the two are not joined again by themselves
            db.write(done(r), ("INSERT OR REPLACE INTO ignored VALUES (?, ?, ?, '', ?, ?, ?)", (apart, row["created"] if apart == row["id"] else d["created"], "asset:" + r["ref"], r["ref"], who, now)))
            if gone["source"] == "glpi":
                db.link("glpi", r["ref"], row["id"], row["created"], "import", now)
        n += 1
    brought = [r for r in rows if r["field"] == "import"]
    for at in range(0, len(brought), CHUNK):
        with store.lock:
            first, then = [], []
            for r in brought[at:at + CHUNK]:
                d = store.one("SELECT * FROM device WHERE id = ? AND created = ?", r["device"], r["born"])
                facts = {f["field"]: f["value"] for f in db.all("SELECT field, value FROM fact WHERE device = ? AND source = 'glpi'", r["device"])}
                if d and touched(links, d, unify.stored_json(r["fact"]), facts):
                    kept.append("%s: %s" % (d["name"], KEPT))
                    continue
                then.append(done(r))
                if d:
                    first.append(("DELETE FROM device WHERE id = ?", (d["id"],)))
                    then += [("DELETE FROM %s WHERE device = ?" % t, (d["id"],)) for t in ("fact", "ignored")] + [("DELETE FROM link WHERE device = ? AND born = ?", (d["id"], d["created"]))]
                    n += 1
            db.write(*then) if then else None
            store.write(*first) if first else None
    if n:
        links.changed()
    return n, kept
