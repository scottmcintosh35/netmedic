"""What several systems know about one device, which of them counts, and filling in what is missing here.

NetMedic, NetBox, Zabbix and GLPI may each say something about the same field. Nothing is mixed up: what the other systems say
is read where it is, what was taken over from GLPI is kept as a "fact" with its source and its date, and an order says which
source counts more for which field. What somebody has entered in NetMedic by hand always counts most.

Every value that was taken over is written down with the one before it, so that it can be undone. Nothing here deletes a device
or touches its address, its hardware address, or anything that was measured.
"""
import functools
import hashlib
import json
import re
import secrets
import time

from . import devices, matching, merakiwatch, unify
from .core import UserError
from .netbox import same

LABELS = [("name", "Name"), ("user", "Assigned user"), ("category", "Kind"), ("maker", "Manufacturer"), ("model", "Model"), ("serial", "Serial number"), ("asset", "Asset tag"), ("os", "Operating system"), ("cpu", "Processor"), ("memory", "Memory"), ("storage", "Storage"),
          ("location", "Location"), ("department", "Department"), ("status", "State"), ("entity", "Entity"), ("text", "Description")]
LABEL = dict(LABELS, state="In the list of devices", **{"import": "Import", "fold": "Joined with a found device", "ip": "IP address", "mac": "Hardware address", "address": "Entered address"})
CORE = {"name": 60, "category": 20, "location": 60, "department": 60, "text": 200}          # fields of the list of devices itself, and how long they may be
SHARED = ("category", "maker", "model", "serial", "asset", "os", "location", "department", "status")          # fields about which more than one system may know something
SOURCES = {"glpi": "GLPI", "netbox": "NetBox", "netmedic": "NetMedic", "zabbix": "Zabbix", "hand": "Entered by hand", "scan": "Found by a scan", "proxmox": "Proxmox VE", "meraki": "Cisco Meraki"}
NETWORK = ("switch", "router", "access_point", "ups")
PRIVATE = ("user", "text")                             # may name a person
KINDS = [("confirmed", "Confirmed matches"), ("possible", "Possible matches"), ("missing", "Information is missing"), ("conflict", "Conflicts"), ("absent", "Not in GLPI"), ("unseen", "Not seen lately"), ("synced", "Filled in from GLPI")]
MODES = [("missing", "Only fill in what is missing"), ("all", "Also replace what comes from a source that counts less"), ("force", "Take over everything that differs")]
IN_USE = {"active", "in use", "in production", "production", "in service", "deployed", "operational", "online"}          # NetBox and GLPI have words of their own for it
FOUND, KNOWN = "Found by a scan", "Known device"
PAGE, SHOWN = 50, 300


# --- what an asset says ----------------------------------------------------------------------------------------------------

def short_place(path, most):
    """The end of "Main office > Building 2 > Floor 3", as much of it as there is room for."""
    parts = [p.strip() for p in path.split(">") if p.strip()]
    while len(parts) > 1 and len(" > ".join(parts)) > most:
        parts.pop(0)
    return " > ".join(parts)[:most]


def size(mib):
    return "%g GB" % round(mib / 1024.0, 1) if mib < 1000 * 1024 else "%g TB" % round(mib / 1024.0 / 1024.0, 1)


def kind_of(a):
    """The category of an asset, or "" if GLPI does not say enough."""
    if a["kind"] in ("Printer", "Phone"):
        return a["kind"].lower()
    if a["kind"] == "Monitor":
        return ""
    said = unify.category(a["type"], a["model"]) if a["type"] or a["model"] else "other"
    if a["kind"] != "Computer":
        return "" if said == "other" else said
    if said in ("laptop", "workstation", "storage"):
        return said
    if re.search(r"server|esxi|hyper-v|proxmox", a["os"], re.I) or said == "server" and not re.search(r"windows (?:xp|vista|7|8|10|11)|mac ?os", a["os"], re.I):
        return "server"
    return "workstation" if re.search(r"windows|mac ?os", a["os"], re.I) or re.search(r"tower|\bmini\b|all.?in.?one|\bmicro\b|small form|space.?saving", a["type"], re.I) else ""


def values(a, s):
    """{field: value} of an asset, as NetMedic writes it. Fields about which GLPI says nothing are not in there."""
    system = a["os"] if not a["os_version"] or a["os_version"] in a["os"] else "%s %s" % (a["os"], a["os_version"])
    out = {"name": a["host"], "user": a["user"], "category": kind_of(a), "maker": a["maker"], "model": a["model"], "serial": a["serial"], "asset": a["asset"], "os": system.strip(), "cpu": a["cpu"], "memory": size(a["memory"]) if a["memory"] else "",
           "storage": ", ".join("%s %s" % (n, size(m)) for n, m in a["disks"][:6]), "location": a["location"], "department": a["entity"] if s["department"] == "entity" else a["department"], "status": a["status"], "entity": a["entity"], "text": a["comment"]}
    for k in ("location", "department"):
        out[k] = short_place(out[k], CORE[k])
    return {k: v[:CORE.get(k, 300)].strip() for k, v in out.items() if v}


def unnamed(d):
    """Has nobody given this device a name yet?"""
    return not d["name"] or bool(re.match(r"^(?:Device )?(?:\d+(?:\.\d+){3}|[0-9a-f]*:[0-9a-f:]+)$", d["name"], re.I))


def alike(field, a, b):
    if field == "name":
        return bool(unify.names_of(a) & unify.names_of(b))
    if field == "location":                                # NetBox and people often write only the last part
        x, y = ([" ".join(p.split()).casefold() for p in v.split(">")] for v in (a, b))
        return x == y or x == y[-len(x):] or y == x[-len(y):]
    if field == "status" and {" ".join(v.split()).casefold() for v in (a, b)} <= IN_USE:
        return True
    if field == "os":                                      # "Windows 11" and "Windows 11 Pro 23H2"
        x, y = sorted((" ".join(v.split()).casefold() for v in (a, b)), key=len)
        return x == y or y.startswith(x + " ")
    return matching.serial(a) == matching.serial(b) if field == "serial" else same(a, b)


# --- everything at once --------------------------------------------------------------------------------------------------------

class Book:
    """Both lists, what belongs together, and what each system says: read once, and then asked as often as needed."""

    def __init__(self, links, now=None):
        self.links, self.now, self.x = links, now or time.time(), links.services["glpi"]
        self.s, db, store = self.x.set, links.db, links.monitor.store
        self.assets = self.x.assets()
        self.found, self.devices, joined, self.refused = matching.gather(links, self.assets)
        self.rows, self.born = self.devices.all, links.born()
        self.linked = {ref: d for ref, d in joined.items() if d in self.rows}          # also those whose asset is not read any more
        self.joined = {ref: d for ref, d in self.linked.items() if ref in self.assets}
        self.hidden = {ref for ref, d in joined.items() if d not in self.rows and d in self.born}          # somebody wants to see nothing of its device
        self.ref_of = {d: ref for ref, d in self.joined.items()}
        mine = lambda table: [r for r in db.all("SELECT * FROM " + table) if self.born.get(r["device"]) == r["born"]]
        self.facts, self.ignored = {}, {}
        for r in mine("fact"):
            self.facts.setdefault(r["device"], {})[r["field"]] = r
        for r in mine("ignored"):
            self.ignored[(r["device"], r["field"])] = (r["ours"], r["theirs"])
        self.others = {}                                   # {device: {field: {source: value}}}
        self.net = {}                                      # {device: {source: {"ips", "macs", "names"}}}
        self.given = {r["device"]: r["given"] for r in store.all("SELECT * FROM device_net") if self.born.get(r["device"]) == r["born"]} if store else {}
        self._netbox(db)
        self._zabbix(db)
        self._meraki()
        for r in db.all("SELECT device, born, state FROM agent"):
            hard = unify.stored_json(r["state"]).get("hardware") or {}
            self._say(r["device"], "netmedic", hard, ("maker", "model", "serial"))
        self._open = None

    def _say(self, device, source, data, fields):
        for f in fields:
            if data.get(f):
                self.others.setdefault(device, {}).setdefault(f, {})[source] = str(data[f])

    def _net(self, device, source, ips, macs, name):
        x = self.net.setdefault(device, {}).setdefault(source, {"ips": [], "macs": [], "names": []})
        for k, some in (("ips", (unify.plain_ip(ip) for ip in ips)), ("macs", macs), ("names", [name])):
            x[k] = list(dict.fromkeys(x[k] + [v for v in some if v]))
        if name:
            self.others.setdefault(device, {}).setdefault("name", {})[source] = str(name)[:300]

    def _records(self, db, service, kind):
        x = self.links.services.get(service)
        self.on = dict(getattr(self, "on", {}), **{service: bool(x and x.on)})
        if not (x and x.on):
            return []
        whose = unify.linked(self.links, service)[0]
        return [(whose[r["ref"]], r["ref"], unify.stored_json(r["data"])) for r in db.all("SELECT ref, data FROM remote WHERE service = ? AND kind = ?", service, kind) if r["ref"] in whose]

    def _netbox(self, db):
        self.documented = set()
        for device, ref, r in self._records(db, "netbox", "record"):
            self.documented.add(device)
            self._net(device, "netbox", [r.get("address")] + r.get("addresses", []), r.get("macs", []), r.get("name"))
            kind = unify.category(r.get("role"), r.get("model"), r.get("platform")) if r.get("kind") == "device" else "server"
            self._say(device, "netbox", dict(r, category="" if kind == "other" else kind, os=r.get("platform"), location=r.get("site"), status=r.get("state")), SHARED)

    def _zabbix(self, db):
        self.watched = set()
        for device, ref, r in self._records(db, "zabbix", "host"):
            if not r.get("off"):
                self.watched.add(device)
            self._net(device, "zabbix", [r.get("address")] + r.get("addresses", []), r.get("macs", []), r.get("host"))
            kind = unify.category(r.get("type"), r.get("model"))
            self._say(device, "zabbix", dict(r, category="" if kind == "other" else kind), ("category", "maker", "model", "serial", "asset", "os", "location"))

    def _meraki(self):
        x = self.links.services.get("meraki")
        if not x or not x.on or not x.used():
            return
        for device, p in merakiwatch.joined(self.links).items():
            d = p["data"]
            self._net(device, "meraki", [d["ip"]], [d["mac"]], p["name"])
            self._say(device, "meraki", {"category": merakiwatch.CATEGORY.get(d["type"], ""), "maker": "Cisco Meraki", "model": d["model"], "serial": p["ref"], "location": x.place(d["net"])}, ("category", "maker", "model", "serial", "location"))

    # --- which source counts

    def order(self, field, category):
        """The sources of a field, the one that counts most first."""
        rest = ["netbox", "netmedic", "meraki", "glpi", "zabbix"] if category in NETWORK else ["glpi", "netbox", "netmedic", "meraki", "zabbix"]
        first = self.s.get("first_" + field, "kind")
        return rest if first == "kind" else [first] + [x for x in rest if x != first]

    def rank(self, field, category, source):
        return -1 if source in ("hand", "scan") else self.order(field, category).index(source)

    def ours(self, d, field):
        """(value, source, fact or None) of what NetMedic says now."""
        fact, others = self.facts.get(d["id"], {}).get(field), self.others.get(d["id"], {}).get(field, {})
        if field in CORE:
            v = d[field] or ""
            if field == "category" and v == "other" or field == "name" and unnamed(d):
                v = ""
            if not v:
                return "", "", None
            if fact and fact["value"] == v:
                return v, fact["source"], fact
            source = next((x for x in ("netbox", "zabbix") if x in others and alike(field, v, others[x][:CORE[field]])), "")
            return v, source or ("scan" if d["state"] == "new" else "hand"), None
        if fact and fact["chosen"]:
            return fact["value"], fact["source"], fact
        have = dict(others, **({fact["source"]: fact["value"]} if fact else {}))
        if not have:
            return "", "", None
        source = min(have, key=lambda x: self.rank(field, d["category"], x))
        return have[source], source, fact if fact and source == fact["source"] else None

    def compare(self, d, a):
        """[{"field", "label", "ours", "source", "theirs", "state"}] of a device and its asset. state: missing (nothing here), update (it came from GLPI, and GLPI has a new value), weaker (another source says something else, and GLPI counts more),
        differs (another source says something else and counts more, or somebody has entered it), other (another name, which is often so on purpose), ignored, or same."""
        out, theirs = [], values(a, self.s)
        category = d["category"] if d["category"] != "other" else theirs.get("category", "other")
        for field, label in LABELS:
            v = theirs.get(field)
            if not v:
                continue
            ours, source, fact = self.ours(d, field)
            kept = self.facts.get(d["id"], {}).get(field)
            mine = kept["value"] if kept and field not in CORE and kept["source"] == "glpi" else ""          # what was taken over before, even if another source counts more
            if not ours:
                state = "missing"
            elif alike(field, ours, v) or mine and alike(field, mine, v) and mine == v:
                state = "same" if alike(field, ours, v) else "differs"
            elif mine or fact and fact["source"] == "glpi":
                state = "update"
            elif field == "name" and not (self.s.get("first_name") == "glpi" and source in ("netbox", "zabbix")):
                state = "other"
            else:
                state = "weaker" if source not in ("hand", "scan") and self.rank(field, category, "glpi") < self.rank(field, category, source) else "differs"
            if state != "same" and self.ignored.get((d["id"], field)) == (ours, v):
                state = "ignored"
            out.append({"field": field, "label": label, "ours": ours, "source": source, "theirs": v, "state": state})
        if d["state"] == "new":
            out.append({"field": "state", "label": LABEL["state"], "ours": FOUND, "source": "scan", "theirs": KNOWN, "state": "ignored" if (d["id"], "state") in self.ignored else "missing" if self.s["bring"] != "update" else "other"})
        return out

    def plan(self, device, mode="missing", fields=None):
        """What taking over from GLPI would change at one device: rows of compare()."""
        d, ref = self.rows.get(device), self.ref_of.get(device)
        if not d or not ref:
            return []
        want = set(self.s["fields"]) | {"state"} if fields is None else set(fields)
        states = {"missing": {"missing", "update"}, "all": {"missing", "update", "weaker"}, "force": {"missing", "update", "weaker", "differs", "ignored"} | ({"other"} if fields is not None else set())}[mode]
        if mode != "force" and fields is not None and "state" in want:
            states = states | {"other"}
        return [r for r in self.compare(d, self.assets[ref]) if r["field"] in want and r["state"] in states and not (r["state"] == "other" and r["field"] == "name" and mode != "force")]

    # --- the lists of the page

    def open(self):
        """[{"device", "ref", "text", "conflict"}]: pairs that somebody should look at."""
        if self._open is None:
            self._clear, self._open = matching.match(self.found, self.devices, self.linked, self.refused)
        return self._open

    def clear(self):
        """{ref: (device, how)}: pairs that clearly belong together, and that the next synchronization would join."""
        self.open()
        return {ref: x for ref, x in self._clear.items() if ref not in self.hidden}

    def late(self, d):
        return not d["last"] or d["last"] < self.now - self.s["silent"] * 86400

    def sort(self):
        """{kind: [(device or None, ref or None, words)]}."""
        out, asked, wanted = {k: [] for k, _ in KINDS}, {}, set()
        for x in self.open():
            asked.setdefault(x["device"], []).append(x)
            wanted.add(x["ref"])
            out["conflict" if x["conflict"] else "possible"].append((x["device"], x["ref"], x["text"]))
        how = {r["ref"]: r["how"] for r in self.links.db.all("SELECT ref, how FROM link WHERE service = 'glpi'")}
        chosen = set(self.s["fields"])
        for ref, device in self.joined.items():
            d, rows = self.rows[device], [r for r in self.compare(self.rows[device], self.assets[ref]) if r["field"] in chosen or r["field"] == "state"]
            why = unify.HOW.get(how.get(ref), "") if how.get(ref) == "manual" else matching.HOW.get(how.get(ref), unify.HOW.get(how.get(ref), ""))
            out["confirmed"].append((device, ref, why))
            few = [r["label"] for r in rows if r["state"] in ("missing", "update") and r["field"] != "state"]
            if few:
                out["missing"].append((device, ref, ", ".join(few)))
            bad = [r["label"] for r in rows if r["state"] in ("weaker", "differs")]
            if bad:
                out["conflict"].append((device, ref, "Both say something else about: " + ", ".join(bad)))
            if self.late(d):
                out["unseen"].append((device, ref, "The device was last seen on %s" % time.strftime("%Y-%m-%d", time.localtime(d["last"])) if d["last"] else "NetMedic has never seen the device"))
        for ref in self.assets:
            if ref not in self.joined and ref not in wanted:
                out["unseen"].append((None, ref, "No device in NetMedic fits it"))
        left_out = {short for r in self.links.db.all("SELECT name FROM remote WHERE service = 'glpi' AND kind = 'other'") for short in [matching.host(r["name"])[0]] if short}
        for k, d in self.rows.items():
            if k not in self.ref_of and k not in asked and (d["state"] == "known" or not self.late(d)):
                known = left_out & {short for short, _ in self.devices.hosts[k]}
                gone = k in self.linked.values()
                out["absent"].append((k, None, "Its asset is not among those that NetMedic reads" if gone or known else "GLPI has no asset that fits it"))
            if any(f["source"] == "glpi" for f in self.facts.get(k, {}).values()):
                out["synced"].append((k, self.ref_of.get(k), max(f["synced"] for f in self.facts[k].values())))
        return out

    def counts(self):
        return {k: len(v) for k, v in self.sort().items()}


# --- taking over --------------------------------------------------------------------------------------------------------------

def put(book, device, rows, batch, who, now, chosen=False):
    """Write these rows of Book.plan() to one device. Returns those that were really written: somebody may have changed the device in the meantime."""
    links, d, ref = book.links, book.rows[device], book.ref_of[device]
    store, db, born, done = links.monitor.store, links.db, book.born[device], []
    for r in rows:
        field, after = r["field"], r["theirs"]
        old = book.facts.get(device, {}).get(field)
        before = d[field] or "" if field in CORE else old["value"] if old else ""
        if field == "category" and before == "other":
            before = ""
        log = ("INSERT INTO enrich (batch, time, who, device, born, name, field, before, fact, after, source, ref) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'glpi', ?)", (batch, now, who, device, born, d["name"], field, FOUND if field == "state" else before, json.dumps(old) if old else None, after, ref))
        fact = {"device": device, "born": born, "field": field, "value": after, "source": "glpi", "ref": ref, "time": now, "synced": now, "who": who, "chosen": int(chosen)}
        steps = [log, ("DELETE FROM ignored WHERE device = ? AND field = ?", (device, field))]
        if field != "state":
            steps.append(("INSERT OR REPLACE INTO fact (%s) VALUES (%s)" % (", ".join(fact), ", ".join("?" * len(fact))), list(fact.values())))
        with store.lock:                                   # nobody changes the device between looking and writing
            real = store.one("SELECT * FROM device WHERE id = ? AND created = ?", device, born)
            if not real or field == "state" and real["state"] != "new" or field in CORE and (real[field] or "") != (d[field] or ""):
                continue
            db.write(*steps)                               # first: if the server stops in between, it can still be seen and undone
            if field == "state":
                store.write(("UPDATE device SET state = 'known' WHERE id = ?", (device,)))
                d["state"] = "known"
            elif field in CORE:
                store.write(("UPDATE device SET %s = ? WHERE id = ?" % field, (after, device)))
                d[field] = after
        if field != "state":
            book.facts.setdefault(device, {})[field] = fact
        done.append(r)
    return done


def note(links, who, text, detail):
    links.audit("data", text, who, detail)
    links.monitor.refresh()


def automatic(links, now, only=None):
    """After a synchronization: fill in, as the settings say, and only at devices that clearly belong to an asset. Returns how many values were written."""
    x, book = links.services["glpi"], Book(links, now)
    batch, n, at = secrets.token_hex(6), 0, 0
    for device, ref in sorted(book.ref_of.items()):
        if only is not None and device != only:
            continue
        if x.set["auto"] != "off":
            rows = book.plan(device, x.set["auto"])        # with "state": a found device that clearly is an asset becomes a known one, if the settings want that
            done = put(book, device, rows, batch, "NetMedic", now)
            n, at = n + len(done), at + bool(done)
        theirs = values(book.assets[ref], x.set)
        same_ = [f for f, r in book.facts.get(device, {}).items() if r["source"] == "glpi" and r["synced"] != now and theirs.get(f) == r["value"]]
        links.db.write(*[("UPDATE fact SET synced = ?, ref = ? WHERE device = ? AND field = ?", (now, ref, device, f)) for f in same_]) if same_ else None
    if n:
        note(links, "NetMedic", "Devices filled in from GLPI", "%d values at %d device%s" % (n, at, "" if at == 1 else "s"))
    return n


def _wish(book, body):
    """(mode, fields, [devices]) of a request."""
    if not isinstance(body, dict) or set(body) - {"devices", "mode", "fields", "stamp"} or body.get("mode") not in dict(MODES):
        raise UserError("bad request")
    fields, which = body.get("fields"), body.get("devices")
    if fields is not None and (not isinstance(fields, list) or not fields or any(f not in LABEL or f in ("ip", "mac", "address") for f in fields)):
        raise UserError("choose at least one field")
    if which == "all":
        which = sorted(book.ref_of)
    elif not isinstance(which, list) or not which or len(which) > 20000 or any(isinstance(k, bool) or not isinstance(k, int) for k in which):
        raise UserError("choose at least one device")
    return body["mode"], fields, [k for k in dict.fromkeys(which) if k in book.ref_of]


def alone(do):
    """For whatever decides which device is which asset: one after the other, and never in the middle of a synchronization or an import."""
    @functools.wraps(do)
    def f(links, *args, **more):
        with links.services["glpi"].deciding:
            return do(links, *args, **more)
    return f


def preview(links, body, people, now):
    """What would change, before anything does: (for the page, and for apply())."""
    book = Book(links, now)
    mode, fields, which = _wish(book, body)
    plans = [(k, book.plan(k, mode, fields)) for k in which]
    plans = [(k, p) for k, p in plans if p]
    stamp = hashlib.sha256(json.dumps([[k, [[r["field"], r["ours"], r["theirs"]] for r in p]] for k, p in plans]).encode()).hexdigest()[:24]
    rows = [{"device": k, "name": book.rows[k]["name"], "asset": book.assets[book.ref_of[k]]["host"], "changes": [veil(shown(r), people) for r in p]} for k, p in plans[:SHOWN]]
    fields_ = {}
    for _, p in plans:
        for r in p:
            fields_[r["label"]] = fields_.get(r["label"], 0) + 1
    return {"now": now, "rows": rows, "devices": len(plans), "values": sum(len(p) for _, p in plans), "asked": len(which), "fields": sorted(fields_.items(), key=lambda x: -x[1]), "stamp": stamp}, (book, plans, mode)


@alone
def apply(links, who, body, now):
    """Carry out what the preview has shown, and only that."""
    out, (book, plans, mode) = preview(links, {k: v for k, v in body.items() if k != "stamp"} if isinstance(body, dict) else body, True, now)
    if body.get("stamp") != out["stamp"]:
        raise UserError("something has changed since the preview; look at it again")
    batch, n, at = secrets.token_hex(6), 0, 0
    for device, rows in plans:
        done = put(book, device, rows, batch, who, now, mode == "force")
        n, at = n + len(done), at + bool(done)
    if n:
        note(links, who, "Devices filled in from GLPI", "%d values at %d device%s" % (n, at, "" if at == 1 else "s"))
    return {"values": n, "devices": at, "batch": batch if n else None, "left": out["values"] - n}


@alone
def undo(links, who, body, now):
    """Give devices back what they had before. body: {"batch": …} or {"ids": […]}. What was changed again since then stays."""
    db, store = links.db, links.monitor.store
    if isinstance(body, dict) and set(body) == {"batch"} and isinstance(body["batch"], str):
        if (links.services["glpi"].repairing or {"running": False})["running"] and links.services["glpi"].repairing["id"] == body["batch"]:
            raise UserError("this repair is still running; wait until it is done")
        if (links.services["glpi"].importing or {"running": False})["running"] and links.services["glpi"].importing["id"] == body["batch"]:
            raise UserError("this import is still running; wait until it is done")
        rows = db.all("SELECT * FROM enrich WHERE batch = ? AND undone IS NULL ORDER BY id DESC", body["batch"])
    elif isinstance(body, dict) and set(body) == {"ids"} and isinstance(body["ids"], list) and 0 < len(body["ids"]) <= 1000 and all(isinstance(i, int) and not isinstance(i, bool) for i in body["ids"]):
        rows = [r for i in sorted(set(body["ids"]), reverse=True) for r in db.all("SELECT * FROM enrich WHERE id = ? AND undone IS NULL", i)]
    else:
        raise UserError("bad request")
    if not rows:
        raise UserError("that was undone already, or it is no longer known")
    from . import repair
    n, kept, names, gone, net = 0, [], set(), {}, set()
    whole = [r for r in rows if r["field"] in ("import", "fold")]          # a whole device, and not a value
    if whole:
        from . import glpi_import
        n, kept = glpi_import.undo(links, who, whole, now)
        names = set(range(n))
    for r in rows:
        if r["field"] in ("import", "fold"):
            continue
        device, field, before, after = r["device"], r["field"], r["before"], r["after"]
        if field in ("ip", "mac", "address"):
            with store.lock:
                d = repair.back(links, r, who, now)
            if d:
                n, net = n + 1, net | {device}
                names.add(d["name"])
            else:
                kept.append("%s: %s" % (r["name"], LABEL[field]))
            continue
        old = unify.stored_json(r["fact"]) if r["fact"] else None
        with store.lock:
            d = store.one("SELECT * FROM device WHERE id = ? AND created = ?", device, r["born"])
            fact = db.one("SELECT * FROM fact WHERE device = ? AND field = ?", device, field)
            now_is = None if not d else (KNOWN if d["state"] == "known" else FOUND) if field == "state" else d[field] or "" if field in CORE else fact["value"] if fact else ""
            if now_is != after:
                kept.append("%s: %s" % (d["name"] if d else r["name"], LABEL.get(field, field)))
                continue
            steps = [("UPDATE enrich SET undone = ?, undone_by = ? WHERE id = ?", (now, who, r["id"])), ("DELETE FROM fact WHERE device = ? AND field = ?", (device, field))]
            if old:
                steps.append(("INSERT INTO fact (%s) VALUES (%s)" % (", ".join(old), ", ".join("?" * len(old))), list(old.values())))
            if field == "state":
                store.write(("UPDATE device SET state = 'new' WHERE id = ?", (device,)))
            elif field in CORE:
                store.write(("UPDATE device SET %s = ? WHERE id = ?" % field, (before or ("other" if field == "category" else ""), device)))
            db.write(*steps)
        n += 1
        names.add(d["name"])
        gone.setdefault(device, {})[field] = after
    if n:                                                  # otherwise the next synchronization would fill it in again; it may, as soon as GLPI says something new
        book = Book(links, now)
        db.write(*[("INSERT OR REPLACE INTO ignored VALUES (?, ?, ?, ?, ?, ?, ?)", (k, book.born[k], r["field"], r["ours"], r["theirs"], who, now)) for k, fields in gone.items() if k in book.ref_of for r in book.compare(book.rows[k], book.assets[book.ref_of[k]]) if fields.get(r["field"]) == r["theirs"]])
        if net:
            repair.leave(links, net, who, now)
        note(links, who, "Import from GLPI undone" if whole else "Information from GLPI undone", "%d values at %d device%s" % (n, len(names), "" if len(names) == 1 else "s"))
    return {"values": n, "kept": kept[:20], "more": max(0, len(kept) - 20)}


@alone
def ignore(links, who, body, now):
    """A difference is all right as it is, until one of the sides changes. Or, with "ref", this pair does not belong together."""
    book = Book(links, now)
    d = book.rows.get(body.get("device")) if isinstance(body, dict) and not isinstance(body.get("device"), bool) else None
    if not d or set(body) not in ({"device", "field", "on"}, {"device", "ref", "on"}) or not isinstance(body["on"], bool):
        raise UserError("bad request")
    if "ref" in body:
        if body["ref"] not in book.assets:
            raise UserError("that asset no longer exists")
        field, ours, theirs = "asset:" + body["ref"], "", body["ref"]
        if book.ref_of.get(d["id"]) == body["ref"] and body["on"]:
            links.db.write(("DELETE FROM link WHERE service = 'glpi' AND ref = ?", (body["ref"],)))
    else:
        row = next((r for r in book.compare(d, book.assets[book.ref_of[d["id"]]]) if r["field"] == body["field"]), None) if d["id"] in book.ref_of else None
        if not row:
            raise UserError("there is no such difference any more")
        field, ours, theirs = row["field"], row["ours"], row["theirs"]
    links.db.write(("INSERT OR REPLACE INTO ignored VALUES (?, ?, ?, ?, ?, ?, ?)", (d["id"], book.born[d["id"]], field, ours, theirs, who, now)) if body["on"] else ("DELETE FROM ignored WHERE device = ? AND field = ?", (d["id"], field)))
    links.audit("data", ("Difference to GLPI left as it is" if "ref" not in body else "Does not belong to an asset of GLPI") if body["on"] else "Difference to GLPI is shown again", who, "%s, %s" % (d["name"], LABEL.get(field) or body.get("ref")))


@alone
def associate(links, who, body, now):
    """Somebody says which asset a device is. device None: the asset belongs to no device."""
    if isinstance(body, dict) and set(body) == {"ref", "device", "review"}:
        with links.services["glpi"].deciding, links.monitor.store.lock:
            if type(body["device"]) is not int or not isinstance(body["ref"], str):
                raise UserError("bad request")
            book = Book(links, now)
            mark = phone_review(book, body["ref"], body["device"])
            if not mark or mark != body["review"]:
                raise UserError("The discovery or phone has changed. Check both records again.")
            return associate(links, who, {"ref": body["ref"], "device": body["device"]}, now)
    if not isinstance(body, dict) or set(body) != {"ref", "device"}:
        raise UserError("bad request")
    if body["device"] is not None and isinstance(body["ref"], str) and isinstance(body["device"], int):
        from . import glpi_import
        if glpi_import.replaced(links, body["ref"], body["device"], who, now) == "kept":          # the imported device has taken over what the scan had found
            kept = unify.linked(links, "glpi")[0][body["ref"]]
            links.changed()
            automatic(links, now, kept)
            links.audit("data", "Joined with an asset of GLPI", who, body["ref"])
            return kept
    unify.pair_by_hand(links, "glpi", body, now)
    if body["device"] is not None:
        links.changed()
        links.db.write(("DELETE FROM ignored WHERE device = ? AND field = ?", (body["device"], "asset:" + body["ref"])))
        automatic(links, now, body["device"])
    links.audit("data", "Joined with an asset of GLPI" if body["device"] is not None else "An asset of GLPI belongs to no device", who, body["ref"])
    return body["device"]


# --- what the pages show -------------------------------------------------------------------------------------------------------

def shown(r):
    """A row of compare() for the page: the words instead of the keys."""
    kinds = dict(devices.CATEGORIES)
    return dict(r, ours=kinds.get(r["ours"], r["ours"]) if r["field"] == "category" else r["ours"], theirs=kinds.get(r["theirs"], r["theirs"]) if r["field"] == "category" else r["theirs"], source=SOURCES.get(r["source"], ""))


def veil(r, people):
    """Who uses a device is only for those who may see it. For others the row says that there is something, and no more."""
    return r if people or r["field"] not in PRIVATE else dict(r, **{k: "Hidden" for k in ("ours", "theirs", "before", "after") if r.get(k)})


def plain(a, people):
    """An asset for the page. Without the permission, nothing in it names a person."""
    keep = ("ref", "kind", "maker", "model", "serial", "asset", "type", "status", "location", "department", "entity", "inventoried", "bought", "warranty", "supplier")
    out = {k: a[k] for k in keep}
    out.update(name=a["name"] if people else a["host"], host=a["host"], user=a["user"] if people else None, login=a["login"] if people else None, addresses=[ip for n in a["nics"] for ip in n["ips"]][:8], macs=[n["mac"] for n in a["nics"] if n["mac"]][:8])
    return out


def _device(d):
    return {k: d[k] for k in ("id", "name", "address", "ip", "mac", "state", "last", "category")}


def search(links, kind, q, page, people, now):
    """One list of the page Devices > GLPI."""
    if kind not in dict(KINDS):
        raise UserError("bad request")
    book = Book(links, now)
    lists, x, q = book.sort(), book.x, (q or "").strip().lower()[:200]
    rows = lists[kind]
    if q:
        def fits(device, ref):
            d, a = book.rows.get(device) or {}, book.assets.get(ref) or {}
            words = [d.get(k) for k in ("name", "address", "ip", "mac", "location", "department")] + [a.get(k) for k in ("host", "serial", "asset", "maker", "model", "location", "department", "entity")] + ([a.get(k) for k in ("name", "user", "login")] if people else [])
            words.extend(ip for n in a.get("nics", []) for ip in n["ips"])
            return any(q in str(w).lower() for w in words if w)
        rows = [r for r in rows if fits(r[0], r[1])]
    rows = sorted(rows, key=lambda r: ((book.rows[r[0]]["name"] if r[0] else book.assets[r[1]]["host"]).lower(), r[1] or ""))
    out = []
    for device, ref, words in rows[page * PAGE:(page + 1) * PAGE]:
        a = book.assets.get(ref)
        out.append({"device": _device(book.rows[device]) if device else None, "asset": dict(plain(a, people), link=x.link(ref)) if a else None, "text": words if kind != "synced" else "", "synced": words if kind == "synced" else None, "joined": bool(device and book.ref_of.get(device) == ref and ref)})
    return {"now": now, "kind": kind, "rows": out, "total": len(rows), "page": page, "pages": (len(rows) + PAGE - 1) // PAGE, "counts": {k: len(v) for k, v in lists.items()}, "kinds": KINDS, "state": x.state(), "modes": MODES, "fields": LABELS + [("state", LABEL["state"])], "chosen": x.set["fields"], "auto": x.set["auto"]}


def phone_review(book, ref, device):
    """Bind confirmation to both rows and the actual address shown during review."""
    from .glpi_import import busy, fresh
    old = book.rows.get(book.joined.get(ref))
    new = book.rows.get(device)
    if not old or not new or not ref.startswith("Phone:") or not fresh(book, old):
        return None
    if new["state"] != "new" or new["source"] != "found" or device in book.linked.values() or not new["ip"]:
        return None
    if busy(book.links, old) or busy(book.links, new):
        return None
    return [old["id"], old["created"], old["name"], new["created"], new["ip"], new["mac"]]


def pair(links, device, ref, people, now):
    """Both sides of one pair next to each other."""
    book = Book(links, now)
    d, a = book.rows.get(device), book.assets.get(ref)
    if not d or not a:
        raise UserError("that device or that asset no longer exists")
    others = book.others.get(device, {})
    rows = []
    for r in book.compare(d, a):
        more = [[SOURCES[s], v if r["field"] != "category" else dict(devices.CATEGORIES).get(v, v)] for s, v in sorted(others.get(r["field"], {}).items()) if SOURCES[s] != SOURCES.get(r["source"])]
        rows.append(dict(veil(shown(r), people), others=more, first=SOURCES[book.order(r["field"], d["category"])[0]] if r["field"] in SHARED else ""))
    known = {r["field"] for r in rows}
    for field, label in LABELS:                            # what only NetMedic knows
        v, source, _ = book.ours(d, field)
        if field not in known and v:
            rows.append(dict(veil(shown({"field": field, "label": label, "ours": v, "source": source, "theirs": "", "state": "only"}), people), others=[], first=""))
    signs = matching.signs(d, book.found, book.devices).get(ref, {})
    joined = book.ref_of.get(device) == ref
    network = [{"name": n["name"], "mac": n["mac"], "ips": n["ips"], "virtual": n["virtual"], "here": bool(n["mac"]) and n["mac"] == d["mac"]} for n in a["nics"]]
    return {"review": phone_review(book, ref, device), "now": now, "device": _device(d), "asset": dict(plain(a, people), link=book.x.link(ref)), "joined": joined, "taken": None if joined else next(({"id": k, "name": book.rows[k]["name"]} for r, k in book.joined.items() if r == ref), None), "rows": rows, "signs": [[k in ("mac", "serial", "name"), signs[k]] for k in ("mac", "serial", "name", "like", "address") if k in signs],
            "against": next((x["text"] for x in book.open() if x["device"] == device and x["ref"] == ref and x["conflict"]), ""), "network": network, "refused": (device, ref) in book.refused, "modes": MODES}


def history(links, people, page=0, device=None, most=PAGE):
    """What was taken over, and what was undone: newest first, one entry for each time."""
    db = links.db
    cond, more = ("WHERE device = ?", [device]) if device else ("", [])
    total = db.one("SELECT count(DISTINCT batch) AS n FROM enrich " + cond, *more)["n"]
    out = []
    for b in db.all("SELECT batch, max(id) AS last FROM enrich %s GROUP BY batch ORDER BY last DESC LIMIT ? OFFSET ?" % cond, *(more + [most, page * most])):
        rows = db.all("SELECT * FROM enrich WHERE batch = ? %s ORDER BY name COLLATE NOCASE, id" % ("AND device = ?" if device else ""), *([b["batch"]] + more))
        kinds = dict(devices.CATEGORIES)
        word = lambda r, v: kinds.get(v, v) if r["field"] == "category" else v
        out.append({"batch": b["batch"], "time": rows[0]["time"], "who": rows[0]["who"], "devices": len({r["device"] for r in rows}), "values": len(rows), "undone": sum(1 for r in rows if r["undone"]), "undone_by": next((r["undone_by"] for r in rows if r["undone_by"]), None),
                    "rows": [veil({"id": r["id"], "device": r["device"], "name": r["name"], "field": r["field"], "label": LABEL.get(r["field"], r["field"]), "before": word(r, r["before"]), "after": word(r, r["after"]), "undone": r["undone"], "undone_by": r["undone_by"]}, people) for r in rows[:SHOWN]]})
    return {"batches": out, "total": total, "page": page, "pages": (total + most - 1) // most}


def badges(links):
    """{device: ["glpi", "netbox", "zabbix", "snmp", "desk"]}: which other systems know a device. Only of connections that are turned on."""
    if not links.used():
        return {}
    db, out = links.db, {}
    on = lambda name: name in links.services and links.services[name].on
    for name, kind in (("glpi", "record"), ("netbox", "record"), ("zabbix", "host")):
        if on(name):
            there = {r["ref"]: r["data"] for r in db.all("SELECT ref, %s AS data FROM remote WHERE service = ? AND kind = ?" % ("data" if name == "zabbix" else "''"), name, kind)}
            for ref, device in unify.linked(links, name)[0].items():
                if ref in there and not (name == "zabbix" and unify.stored_json(there[ref]).get("off")):
                    out.setdefault(device, []).append(name)
    if links.ports and links.ports.on:
        for device in links.ports.setups():
            out.setdefault(device, []).append("snmp")
    if on("meraki"):
        for device in merakiwatch.joined(links):
            out.setdefault(device, []).append("meraki")
    if on("desk"):
        for r in db.all("SELECT DISTINCT a.ref FROM ticket_about a JOIN ticket t ON t.id = a.ticket WHERE a.kind = 'device' AND t.closed = 0 AND t.state = 'there'"):
            out.setdefault(int(r["ref"]), []).append("desk")
    return out


def decorate(links, rows, people, now):
    """Add to the rows of the list of devices which systems know them, and what these say about them, for looking something up."""
    marks, x = badges(links), links.services.get("glpi")
    book = Book(links, now) if x and x.on and links.used() else None
    asked = {o["device"] for o in book.open()} if book else ()
    for r in rows:
        r["badges"] = marks.get(r["id"], [])
        d = book and book.rows.get(r["id"])
        if d and (d["id"] in book.facts or d["id"] in book.others):
            r["facts"] = {f: v for f in ("user", "maker", "model", "serial", "asset", "os") if people or f not in PRIVATE for v in [book.ours(d, f)[0]] if v}
        a = d and book.assets.get(book.ref_of.get(d["id"]))
        if d:
            r["verified"] = "yes" if a else "review" if d["id"] in asked else "no"
        if a:                                              # only for reading: an address in GLPI may be an old one, so it is never entered in the list
            real = [n for n in a["nics"] if not n["virtual"]] or a["nics"]
            r["warranty"] = a.get("warranty", "")
            r["glpi"] = {"link": x.link(a["ref"]), "ip": "" if d["address"] or d["ip"] else next((ip for n in real for ip in n["ips"]), ""), "mac": "" if d["mac"] else next((n["mac"] for n in real if n["mac"]), "")}
    return rows


def about(links, d, people, now):
    """What the page of a device shows: every field with its source, and the asset behind it."""
    book = Book(links, now)
    d = book.rows.get(d["id"])
    if not d:
        return {"rows": [], "asset": None, "open": [], "conflicts": [], "last": None}
    ref, rows = book.ref_of.get(d["id"]), []
    a = book.assets.get(ref)
    compared = {r["field"]: r for r in book.compare(d, a)} if a else {}
    for field, label in LABELS:
        v, source, fact = book.ours(d, field)
        if field in ("name", "text") or not v and compared.get(field, {}).get("state", "ignored") == "ignored":
            continue
        c = compared.get(field)
        r = shown({"field": field, "label": label, "ours": v, "source": source, "theirs": c["theirs"] if c and c["state"] not in ("same",) else ""})
        service = links.db.one("SELECT worked FROM service WHERE name = ?", source) if source in ("netbox", "zabbix") else None
        rows.append(dict(veil(r, people), synced=fact["synced"] if fact else service and service["worked"], state=c["state"] if c else "only"))
    facts = [f for f in book.facts.get(d["id"], {}).values() if f["source"] == "glpi"]
    return {"rows": rows, "asset": dict(plain(a, people), link=book.x.link(ref)) if a else None, "open": [dict(plain(book.assets[x["ref"]], people), text=x["text"]) for x in book.open() if x["device"] == d["id"]][:5], "conflicts": [r["label"] for r in compared.values() if r["state"] in ("weaker", "differs") and r["field"] in book.s["fields"]],
            "last": max([f["synced"] for f in facts] or [None], key=lambda t: t or 0)}
