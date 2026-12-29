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
import time

from . import addresslog, devices, inventory, journal, matching, unify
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
WHY = {"refused": "Somebody has said that it belongs to no device", "removed": "It was imported before, and removed or undone here", "bare": "It has no name, serial number, asset tag or hardware address", "plain": "Nothing says that it has a network connection", "group": "This category is not chosen in the settings",
       "network": "GLPI knows neither a hardware address nor an IP address, and the settings ask for one", "hidden": "Its device is ignored here"}
KEPT = "used since then"
PAGE, CHUNK, MOST = 50, 400, 20000                       # rows of a page; assets that are written in one step; assets in one request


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
    """Is this a device that was imported, and that was never seen since? It may have been looked for in vain."""
    return d["source"] == "glpi" and d["last"] is None


def fresh(book, d):
    """Can this imported device still turn out to be one that a scan has found? Also if something has answered at the address that GLPI has supplied: that does not say who it was."""
    return waiting(d) or d["source"] == "glpi" and not d["address"] and not d["mac"] and bool(d["ip"]) and book.given.get(d["id"]) == d["ip"]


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
    out, asked, twice, gone, chosen, clear = {}, {}, doubles(book.found), removed(book), set(book.s["groups"]), book.clear()
    refused = {ref for d, ref in book.refused if d is None}
    for x in book.open():
        if not another(book.rows[x["device"]], book.assets[x["ref"]], book, x):
            asked.setdefault(x["ref"], []).append(x)
    for ref, a in book.assets.items():
        group, device = group_of(a), book.joined.get(ref) or clear.get(ref, (None,))[0]          # the second: the next synchronization joins them
        if device:
            d = book.rows[device]
            row = {"do": "adopt" if d["state"] == "new" else "imported" if d["source"] == "glpi" else "matched", "why": "", "device": device}
        elif ref in refused:
            row = {"do": "skip", "why": "refused"}
        elif ref in book.hidden:
            row = {"do": "skip", "why": "hidden"}
        elif ref in gone:
            row = {"do": "skip", "why": "removed"}
        elif ref in asked:
            x = asked[ref][0]
            row = {"do": "ask", "why": "%s: %s" % (book.rows[x["device"]]["name"], x["text"]), "device": x["device"]}
        elif ref in twice:
            other, words = twice[ref]
            row = {"do": "double", "why": "%s has %s" % (called(book.assets[other]), words), "other": other}
        elif not (a["host"] or a["serial"] or a["asset"] or any(n["mac"] for n in a["nics"])):
            row = {"do": "skip", "why": "bare"}
        elif group not in chosen:
            row = {"do": "skip", "why": "plain" if group == "plain" else "group"}
        elif book.s["network"] and not wired(a):
            row = {"do": "skip", "why": "network"}
        else:
            row = {"do": "new", "why": ""}
        out[ref] = dict({"device": None}, group=group, **row)
    return out


def ready(rows):
    """The assets that are imported without a question."""
    return sorted(ref for ref, r in rows.items() if r["do"] in ("new", "adopt"))


def wired(a):
    """Does GLPI know anything about its network?"""
    return any(n["mac"] or n["ips"] for n in a["nics"])


# --- is it still what somebody has seen? ------------------------------------------------------------------------------------------
# A preview gives every asset a mark of its own: what would happen to it, and by which signs one recognizes the machine. When somebody
# confirms, each asset is compared with its own mark. Whatever else has changed in the meantime does not matter.

short = lambda x: hashlib.sha256(x.encode()).hexdigest()[:8]          # noqa: E731
MARK = re.compile(r"^(new|adopt|ask|double|imported|matched|skip):(\d{1,18}):([0-9a-f]{8}):([0-9a-f]{8}):([a-z_]{1,20}):((?:[0-9a-f]{8}(?:,[0-9a-f]{8}){0,3})?)$")


def mark(book, ref, r):
    a = book.assets[ref]
    return ":".join((r["do"], str(r["device"] or 0), short(a["host"]), short(matching.serial(a["serial"])), r["group"], ",".join(short(m) for m in sorted(book.found.own.get(ref, ()))[:4])))


def twins(book, ref):
    """All assets that seem to be the same machine as this one."""
    found, a = book.found, book.assets[ref]
    out = set(found.serials.get(matching.serial(a["serial"]), ())).union(*(found.hard[m] for m in found.own.get(ref, ()) if len(found.hard[m]) <= 50), *(found.names.get(n, ()) for n, _ in found.hosts(a) if matching.telling(n)))
    mine = matching.serial(a["serial"])
    return {o for o in out if o != ref and (not mine or not matching.serial(book.assets[o]["serial"]) or matching.serial(book.assets[o]["serial"]) == mine)}


def judge(book, rows, ref, seen):
    """(outcome, why) if this asset is not imported now, or None. seen: its mark in the preview."""
    if ref not in rows:
        return "skipped", "GLPI no longer has it, or the settings leave it out"
    r, a, (do, device, host, serial, group, macs) = rows[ref], book.assets[ref], MARK.match(seen).groups()
    name = book.rows[r["device"]]["name"] if r["device"] else ""
    if r["do"] in ("imported", "matched"):
        return "matched", "It belongs to a device already: %s" % name
    if r["do"] == "adopt" and (do != "adopt" or int(device) != r["device"]):
        return "matched", "A scan has found it in the meantime: %s" % name
    if r["do"] == "double":
        there = next((o for o in sorted(twins(book, ref)) if o in book.joined), None)
        if there or do != "double":
            return "duplicate", "The same machine is a device already: %s" % called(book.assets[there]) if there else "It is there twice now: %s" % r["why"]
    if r["do"] == "ask" and (do != "ask" or int(device) != r["device"]):
        return "skipped", "It needs a decision now: %s" % r["why"]
    if r["do"] == "skip" and do != "skip":
        return "skipped", WHY[r["why"]]
    new = [short(m) for m in book.found.own.get(ref, ())]
    changed = [w for w, x in (("name", host != short(a["host"])), ("serial number", serial != short(matching.serial(a["serial"]))), ("category", group != r["group"]), ("hardware address", macs and not set(macs.split(",")) & set(new))) if x]
    return ("skipped", "It has changed in GLPI since the preview: %s" % ", ".join(changed)) if changed else None


def tally(book, rows):
    """The numbers of the page for each category, and why assets were skipped."""
    keys = ("total", "imported", "matched", "missing", "ready", "ready_network", "review", "no_network", "duplicates", "conflicts", "never", "skipped")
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
        c["ready_network"] += r["do"] in ("new", "adopt") and wired(a)
        c["review"] += r["do"] == "ask"
        c["skipped"] += r["do"] == "skip"
        c["duplicates"] += r["do"] == "double"
        c["conflicts"] += ref in clash
        c["no_network"] += not wired(a)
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
    groups, total, reasons = tally(book, rows)
    q, s, info = (q or "").strip().lower()[:200], book.s, book.x.state()
    fit = [ref for ref, r in rows.items() if (not group or r["group"] == group) and (not do or r["do"] == do or do == "ready" and r["do"] in ("new", "adopt"))]
    if q:
        text = lambda a: " ".join([a[k] for k in ("host", "serial", "asset", "maker", "model", "type", "location", "department", "entity")] + ([a["user"], a["name"]] if people else []) + [n["mac"] + " " + " ".join(n["ips"]) for n in a["nics"]]).lower()          # noqa: E731
        fit = [ref for ref in fit if q in text(book.assets[ref])]
    fit.sort(key=lambda ref: (called(book.assets[ref]).lower(), ref))
    some = [line(book, rows, ref, people) for ref in fit[number * PAGE:(number + 1) * PAGE]]
    return {"now": now, "state": info, "groups": groups, "total": total, "reasons": reasons, "rows": some, "fit": len(fit), "page": number, "pages": (len(fit) + PAGE - 1) // PAGE, "ready": len(ready(rows)), "kinds": DO, "room": max(0, devices.MAX_DEVICES - links.monitor.store.one("SELECT count(*) AS n FROM device")["n"]),
            "settings": {k: s[k] for k in ("bring", "preview", "associate", "groups", "network")}, "totals": totals(info["info"]), "run": shown(book.x.importing) if (book.x.importing or {}).get("running") else None}


def line(book, rows, ref, people):
    """One asset for the page."""
    a, r = book.assets[ref], rows[ref]
    return dict(inventory.plain(a, people), name=a["name"] if people else called(a), network=network(a), link=book.x.link(ref), do=r["do"], text=dict(DO)[r["do"]], why=WHY.get(r["why"], r["why"]), group=dict(GROUPS)[r["group"]], category=dict(devices.CATEGORIES)[category_of(a, r["group"])],
                device={"id": r["device"], "name": book.rows[r["device"]]["name"]} if r["device"] else None, other=r.get("other"))


def preview(links, people, body, now):
    """What would happen to these assets, each with its mark. body: {"groups": all that is clear in these categories, "refs": and these, "network": of the categories only what has network information}. Nothing is changed."""
    if not isinstance(body, dict) or set(body) != {"groups", "refs", "network"} or not all(isinstance(body[k], list) and all(isinstance(x, str) for x in body[k]) for k in ("groups", "refs")) or not isinstance(body["network"], bool) or set(body["groups"]) - set(dict(GROUPS)) or len(body["refs"]) > MOST:
        raise UserError("bad request")
    book = inventory.Book(links, now)
    rows = plan(book)
    refs = {r for r in ready(rows) if rows[r]["group"] in body["groups"] and (not body["network"] or wired(book.assets[r]))} | {r for r in body["refs"] if r in rows}
    keep = ("ref", "name", "maker", "model", "location", "category", "group", "network", "do", "text", "why", "device")
    out = [dict({k: v for k, v in line(book, rows, ref, people).items() if k in keep}, mark=mark(book, ref, rows[ref]), free=rows[ref]["do"] not in ("imported", "matched")) for ref in sorted(refs, key=lambda ref: (called(book.assets[ref]).lower(), ref))]
    return {"now": now, "rows": out, "gone": [r for r in dict.fromkeys(body["refs"]) if r not in rows], "room": max(0, devices.MAX_DEVICES - links.monitor.store.one("SELECT count(*) AS n FROM device")["n"])}


def network(a):
    """The hardware addresses and the addresses of an asset, for showing them."""
    real = [n for n in a["nics"] if not n["virtual"]] or a["nics"]
    return list(dict.fromkeys(x for n in real for x in [n["mac"]] + n["ips"] if x))[:4]


def totals(info):
    """Why the numbers of GLPI are larger than those of the synchronization, for each kind of asset."""
    from .glpi_api import KINDS
    return [dict(t, name=dict(KINDS)[k], unknown=max(0, t["total"] - t["trash"] - t["templates"] - t["read"])) for k, t in (info.get("totals") or {}).items() if k in dict(KINDS)]


# --- doing it --------------------------------------------------------------------------------------------------------------------

def join(links, book, now):
    """What a scan has found and clearly is one of the assets belongs to it from now on, as after a synchronization. Then nobody enters it a second time. Returns the list as it is then."""
    clear = {ref: x for ref, x in book.clear().items() if x[0] in book.born}
    if not clear:
        return book
    for ref, (device, how) in clear.items():
        links.db.link("glpi", ref, device, book.born[device], how, now)
    return inventory.Book(links, now)


def part(links, marks, batch, who, now):
    """Import a few assets, each after a last look at it. marks: {ref: mark}. Returns [(ref, name, outcome, why)].
    While this runs, no synchronization joins anything and no scan enters a device, so what is true at the look is still true at the writing."""
    store, db, out, fresh, adopt = links.monitor.store, links.db, [], [], []
    with links.services["glpi"].deciding, store.lock:
        book = join(links, inventory.Book(links, now), now)
        rows, s, taken = plan(book), book.s, set()
        room = devices.MAX_DEVICES - store.one("SELECT count(*) AS n FROM device")["n"]
        for ref, seen in marks.items():
            no = judge(book, rows, ref, seen)
            if not no and rows[ref]["do"] == "double":
                other = next((o for o in sorted(twins(book, ref)) if o in taken), None)
                no = ("duplicate", "The same machine was imported just now: %s" % called(book.assets[other])) if other else None
            if not no and rows[ref]["do"] != "adopt" and len(fresh) >= room:
                no = ("skipped", "The list of devices is full")
            if no:
                if rows.get(ref, {}).get("do") == "adopt" and s["bring"] != "update" and s["auto"] != "off":
                    known(book, ref, batch, who, now)
                out.append((ref, called(book.assets[ref]) if ref in book.assets else ref.replace(":", " ")) + no)
                continue
            taken.add(ref)
            (adopt if rows[ref]["do"] == "adopt" else fresh).append(ref)
        enter(links, book, rows, fresh, batch, who, now)
        out += [(ref, called(book.assets[ref]), "imported", "") for ref in fresh]
        for ref in adopt:
            out.append((ref, called(book.assets[ref])) + (("imported", "") if known(book, ref, batch, who, now, True) else ("skipped", "Somebody has changed its device just now")))
    return out


def known(book, ref, batch, who, now, asked=False):
    """A device that a scan has found, and that clearly is this asset, gets its name and what is missing, and leaves New.
    What somebody has undone stays so, unless somebody has asked for exactly this asset again."""
    device, s = book.joined[ref], book.s
    rows = [dict(r) for r in book.compare(book.rows[device], book.assets[ref]) if r["field"] == "state" and (asked or r["state"] != "ignored") or r["field"] in s["fields"] and (r["state"] == "missing" or asked and r["state"] == "ignored" and not r["ours"])]
    return any(r["field"] == "state" for r in inventory.put(book, device, rows, batch, who, now))


def enter(links, book, rows, refs, batch, who, now):
    """Write these assets into the list of devices, in one step. Somebody holds the lock of the list."""
    store, db, s = links.monitor.store, links.db, book.s
    fields = ("id", "name", "text", "category", "address", "mac", "location", "department", "notes", "important", "tell", "state", "source", "created")
    top, used, first, then, ids = store.one("SELECT max(id) AS n FROM device")["n"] or 0, {d["mac"] for d in store.all("SELECT mac FROM device WHERE mac IS NOT NULL")}, [], [], []
    for ref in refs:
        a, top = book.assets[ref], top + 1
        own = sorted(m for m in book.found.own.get(ref, ()) if len(book.found.hard[m]) == 1 and m not in used)
        mac = own[0] if len(own) == 1 and s["associate"] else None          # of several nobody knows which one is in use; the next scan tells
        used.add(mac)
        theirs = {k: v for k, v in inventory.values(a, s).items() if k in s["fields"]}
        theirs["category"] = category_of(a, rows[ref]["group"]) if "category" in s["fields"] else "other"
        d = dict.fromkeys(fields, "")
        d.update({k: v[:inventory.CORE[k]] for k, v in theirs.items() if k in inventory.CORE}, id=top, name=called(a)[:60], mac=mac, important=0, tell=1, state="known", source="glpi", created=now)
        ids.append(top)
        first.append(("INSERT INTO device (%s) VALUES (%s)" % (", ".join(fields), ", ".join("?" * len(fields))), [d[f] for f in fields]))
        then += [("DELETE FROM link WHERE service = 'glpi' AND (ref = ? OR device = ?)", (ref, top)), ("INSERT INTO link VALUES ('glpi', ?, ?, ?, 'import', ?)", (ref, top, now, now)), ("DELETE FROM fact WHERE device = ?", (top,)), ("DELETE FROM ignored WHERE device = ?", (top,)),
                 ("INSERT INTO enrich (batch, time, who, device, born, name, field, before, fact, after, source, ref) VALUES (?, ?, ?, ?, ?, ?, 'import', '', ?, ?, 'glpi', ?)", (batch, now, who, top, now, d["name"], json.dumps(dict(d, text="")), "From GLPI", ref))]          # a description may name a person, and is only kept where the others are
        then += [("INSERT INTO fact (device, born, field, value, source, ref, time, synced, who) VALUES (?, ?, ?, ?, 'glpi', ?, ?, ?, ?)", (top, now, k, d[k] if k in inventory.CORE else v, ref, now, now, who)) for k, v in theirs.items() if v and not (k == "category" and v == "other")]
    if first:
        store.write(*first)
        try:
            db.write(*then)
        except Exception:                                  # a device without its asset would be imported again
            store.write(*[("DELETE FROM device WHERE id = ? AND source = 'glpi'", (k,)) for k in ids])
            raise


OUTCOMES = ("imported", "matched", "skipped", "duplicate", "failed")
LISTED = 500                                               # so many assets that were not imported are named one by one


def begin(links, who, body, now):
    """Somebody has confirmed a preview. body: {"assets": {ref: mark}}. Returns the state of the import, which work() goes on with."""
    marks = body.get("assets") if isinstance(body, dict) and set(body) == {"assets"} else None
    if not isinstance(marks, dict) or not marks:
        raise UserError("choose at least one asset. If NetMedic was updated just now, load this page again")
    if len(marks) > MOST or any(len(r) > 200 or not isinstance(m, str) or not MARK.match(m) for r, m in marks.items()):
        raise UserError("bad request")
    g = links.services["glpi"]
    with g.deciding:
        if g.importing and g.importing["running"]:
            raise UserError("an import is running already; wait until it is done")
        g.importing = dict({k: 0 for k in OUTCOMES}, id=secrets.token_hex(6), who=who, started=now, ended=None, running=True, total=len(marks), done=0, batch=None, reasons={}, rows=[])
        return g.importing, marks


def work(links, x, marks, now):
    """The import itself, a part after the other. Between two parts others get their turn. Never raises."""
    refs, bad = list(marks), 0
    try:
        for at in range(0, len(refs), CHUNK):
            some, why = refs[at:at + CHUNK], "NetMedic was stopped before it got to it" if links.monitor.stopping else "It went wrong before that already" if bad > 1 else ""
            if not why:
                try:
                    out = part(links, {r: marks[r] for r in some}, x["id"], x["who"], now)
                except UserError as e:
                    why, bad = str(e), bad + 1
                except Exception as e:
                    journal.trouble("GLPI import")
                    why, bad = "Internal error: %s" % type(e).__name__, bad + 1
            for ref, name, outcome, text in [(r, r.replace(":", " "), "failed", why) for r in some] if why else out:
                x[outcome] += 1
                if outcome != "imported":
                    kind = (outcome, text.split(":")[0])
                    x["reasons"][kind] = x["reasons"].get(kind, 0) + 1
                    if len(x["rows"]) < LISTED:
                        x["rows"].append({"ref": ref, "name": name, "outcome": outcome, "why": text})
            x["done"] = at + len(some)
            time.sleep(0.005)                              # whoever waits for the lock gets it now
        if links.db.one("SELECT 1 AS x FROM enrich WHERE batch = ?", x["id"]):
            x["batch"] = x["id"]
        inventory.note(links, x["who"], "Devices imported from GLPI", "%d device%s; %s" % (x["imported"], "" if x["imported"] == 1 else "s", ", ".join("%d %s" % (x[k], k) for k in OUTCOMES[1:])))
        if x["imported"]:                                  # and their addresses, as after a synchronization
            from . import repair
            repair.automatic(links, now, {r["device"] for r in links.db.all("SELECT device FROM enrich WHERE batch = ? AND field IN ('import', 'state')", x["id"])})
    except Exception:
        journal.trouble("GLPI import")
    finally:
        links.changed()
        x.update(running=False, ended=time.time())


def shown(x):
    """The state of an import, for the page."""
    return dict(x, reasons=[[k, text, n] for (k, text), n in sorted(list(x["reasons"].items()), key=lambda r: -r[1])][:20], rows=list(x["rows"])) if x else None


def apply(links, who, body, now):
    """Import at once and wait for it."""
    x, marks = begin(links, who, body, now)
    work(links, x, marks, now)
    return shown(x)


def launch(links, who, body, now):
    """Import in the background; the page asks how far it is."""
    x, marks = begin(links, who, body, now)
    links.submit(work, links, x, marks, now)
    return shown(x)


def automatic(links, now):
    """After a synchronization: join what a scan has found with what was imported, and import if the settings say so."""
    s = links.services["glpi"].set
    links.changed()
    if s["associate"]:
        fold(links, now)
    if s["bring"] == "all" and not s["preview"]:
        book = inventory.Book(links, now)
        rows, batch, n = plan(book), secrets.token_hex(6), 0
        refs = [r for r in ready(rows) if rows[r]["do"] == "new"]
        for at in range(0, len(refs), CHUNK):
            n += sum(x[2] == "imported" for x in part(links, {r: mark(book, r, rows[r]) for r in refs[at:at + CHUNK]}, batch, "NetMedic", now))
        if n:
            inventory.note(links, "NetMedic", "Devices imported from GLPI", "%d device%s" % (n, "" if n == 1 else "s"))
            links.changed()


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
        if len(found) == 1 and fresh(book, d) and found[0]["state"] == "new" and found[0]["source"] == "found" and not busy(links, found[0]):
            n += one(links, d, found[0], ref, "NetMedic", batch, now)
    if n:
        inventory.note(links, "NetMedic", "Imported devices found in the network", "%d device%s" % (n, "" if n == 1 else "s"))
        links.changed()
    return n


NET = ("mac", "ip", "first", "last", "checked")          # what a scan has learned about a device


def one(links, keep, gone, ref, who, batch, now, why=""):
    """The device `gone` is the same as `keep`: its row is written down for undoing, and leaves the list. Returns if it was done."""
    store, db = links.monitor.store, links.db
    with store.lock:
        a, b = (store.one("SELECT * FROM device WHERE id = ? AND created = ?", d["id"], d["created"]) for d in (keep, gone))
        if not a or not b or any(a[k] != keep[k] or b[k] != gone[k] for k in NET):
            return False
        new = {k: a[k] if gone["source"] == "glpi" else b[k] if b[k] is not None else a[k] for k in NET}
        if gone["source"] == "glpi" and not a["mac"]:
            new["mac"] = b["mac"]
        if a["last"] and b["last"]:                        # both were seen: at first by the one, and lately by the other
            new.update(first=min(a["first"] or a["last"], b["first"] or b["last"]), last=max(a["last"], b["last"]))
        db.write(("INSERT INTO enrich (batch, time, who, device, born, name, field, before, fact, after, source, ref) VALUES (?, ?, ?, ?, ?, ?, 'fold', ?, ?, ?, 'glpi', ?)", (batch, now, who, a["id"], a["created"], a["name"], "Two entries", json.dumps({"gone": dict(b, text="") if b["source"] == "glpi" else b, "had": {k: a[k] for k in NET}, "got": new}), "One, with %s" % b["name"], ref)),
                 ("DELETE FROM fact WHERE device = ?", (b["id"],)), ("DELETE FROM ignored WHERE device = ?", (b["id"],)), ("DELETE FROM link WHERE device = ? AND born = ?", (b["id"], b["created"])))
        store.write(("DELETE FROM device WHERE id = ?", (b["id"],)), ("UPDATE device SET %s WHERE id = ?" % ", ".join(k + " = ?" for k in NET), [new[k] for k in NET] + [a["id"]]),
                    addresslog.entry(a, addresslog.now_is(a), addresslog.now_is(dict(a, **new)), "merge", now, who, why or "%s and %s are the same machine" % (a["name"], b["name"]), batch, bool(new["last"])))
    return True


def replaced(links, ref, device, who, now):
    """Somebody has joined an asset with a device. If a device that was only imported had it before, that one is the same machine and leaves the list. Call it before the link is changed."""
    store, old = links.monitor.store, unify.linked(links, "glpi")[0].get(ref)
    a, b = (store.one("SELECT * FROM device WHERE id = ?", k) if k else None for k in (device, old))
    if not a or not b or old == device or not (waiting(b) or b["source"] == "glpi" and not b["mac"] and b["ip"] and devices.given(store, b, b["ip"])) or busy(links, b):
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
