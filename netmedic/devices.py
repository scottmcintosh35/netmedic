"""The device inventory: what is in the network, who looks after it, when it was last seen, and what was done to it.

Devices are entered by hand, imported as CSV, or found by a scan. A scan looks only at networks that an administrator has
named. Important devices are watched like services; for all others NetMedic only notes when they were last there.
"""
import csv
import io
import ipaddress
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor

from . import cmd_path, dns, journal, kernel, localtime, notices, probe
from .cmd_link import is_there
from .core import UserError
from .privacy import safe_note
from .settings import host_name

CATEGORIES = [("server", "Server"), ("workstation", "Workstation"), ("laptop", "Laptop"), ("printer", "Printer"), ("switch", "Switch"), ("router", "Router or firewall"), ("access_point", "Access point"), ("phone", "Phone"),
              ("ups", "UPS"), ("storage", "Storage"), ("camera", "Camera"), ("other", "Other")]
FIELDS = ("name", "text", "category", "address", "mac", "location", "department", "notes", "important", "tell", "schedule")
MAX_DEVICES, MAX_SCAN, FORGET = 10000, 4096, 30 * 86400     # devices found by a scan that nobody named are forgotten after 30 days
COLUMNS = ["name", "description", "category", "address", "mac", "location", "department", "important", "messages", "expected days", "expected from", "expected to", "notes"]
STATUS = [("online", "Online"), ("offline", "Offline"), ("never", "Never seen"), ("inventory", "Inventory only"), ("awaiting", "Awaiting network discovery"), ("located", "Address known"), ("first", "Awaiting first check"), ("resting", "Off, as expected"), ("unknown", "Not known")]
UNSEEN = ("never", "inventory", "awaiting", "located", "first")            # NetMedic has never seen these, so it does not say that they are off
# Other programs call the columns differently. The first word is ours.
SYNONYMS = {"description": "text", "comments": "notes", "role": "category", "type": "category", "device role": "category", "ip address": "address", "ip": "address", "primary ip": "address", "host": "address", "hostname": "address", "mac address": "mac",
            "site": "location", "tenant": "department", "messages": "tell", "expected days": "days", "expected from": "from", "expected to": "to"}
WEEK = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


# --- entering ----------------------------------------------------------------------------------------------------

def clean_mac(text):
    digits = re.sub(r"[\s:.-]", "", text).lower()
    if not re.match(r"^[0-9a-f]{12}$", digits) or digits in ("0" * 12, "f" * 12):
        raise UserError("%s is not a hardware address such as 00:1a:2b:3c:4d:5e" % text[:40])
    return ":".join(digits[i:i + 2] for i in range(0, 12, 2))


def clean_schedule(data):
    """When a device is expected to be on: {"days": [0..6], "from": "08:00", "to": "18:00", "strict": tell if it is on at other times}, or None for always."""
    if data in (None, "", {}):
        return None
    if not isinstance(data, dict) or set(data) - {"days", "from", "to", "strict"}:
        raise UserError("bad request")
    days, out = data.get("days"), {}
    if not isinstance(days, list) or not days or any(isinstance(d, bool) or d not in range(7) for d in days):
        raise UserError("choose at least one day on which the device is expected to be on")
    for key in ("from", "to"):
        m = re.match(r"^(\d\d?):(\d\d)$", str(data.get(key, "")))
        if not m or int(m.group(1)) > 24 or int(m.group(2)) > 59 or int(m.group(1)) == 24 and m.group(2) != "00":
            raise UserError("enter the expected times such as 08:00 and 18:00")
        out[key] = "%02d:%s" % (int(m.group(1)), m.group(2))
    if out["from"] == out["to"]:
        raise UserError("the expected times must be different")
    if not isinstance(data.get("strict", False), bool):
        raise UserError("bad request")
    return dict(out, days=sorted(set(days)), strict=data.get("strict", False))


def clean(data, known=False):
    """A device as it may be stored, or UserError. known: NetMedic knows an address of it already, from a scan or from GLPI."""
    if not isinstance(data, dict) or set(data) - set(FIELDS):
        raise UserError("bad request")
    out = {}
    for key, limit, label in (("name", 60, "the name"), ("text", 200, "the description"), ("location", 60, "the location"), ("department", 60, "the department"), ("notes", 2000, "the notes")):
        v = data.get(key) or ""
        if not isinstance(v, str) or len(v) > limit or re.search(r"[\x00-\x09\x0b-\x1f\x7f]" if key == "notes" else r"[\x00-\x1f\x7f]", v):
            raise UserError("%s must be text of at most %d characters" % (label, limit))
        out[key] = safe_note(v.strip()) if key == "notes" else v.strip()
    if not out["name"]:
        raise UserError("the device needs a name")
    out["category"] = data.get("category") or "other"
    if out["category"] not in dict(CATEGORIES):
        raise UserError("unknown category: %s" % str(out["category"])[:40])
    address, mac = data.get("address") or "", data.get("mac") or ""
    if not isinstance(address, str) or not isinstance(mac, str) or len(address) > 253 or len(mac) > 40:
        raise UserError("bad request")
    out["address"], out["mac"] = host_name(address) if address.strip() else "", clean_mac(mac) if mac.strip() else None
    for key, default in (("important", False), ("tell", True)):
        if not isinstance(data.get(key, default), bool):
            raise UserError("bad request")
        out[key] = int(data.get(key, default))
    out["schedule"] = clean_schedule(data.get("schedule"))
    if out["important"] and not (out["address"] or out["mac"] or known):
        raise UserError("to watch %s, NetMedic needs its address or hardware address" % out["name"])
    return out


def save(store, data, key=None, source="manual", now=None):
    """Add a device, or change the one with this number."""
    old = store.one("SELECT * FROM device WHERE id = ?", key) if key else None
    now, out = now or time.time(), clean(data, bool(old and old["ip"]))
    if key and not old:
        raise UserError("that device no longer exists")
    if not key and store.one("SELECT count(*) AS n FROM device")["n"] >= MAX_DEVICES:
        raise UserError("there are already %d devices" % MAX_DEVICES)
    twin = out["mac"] and store.one("SELECT name FROM device WHERE mac = ? AND id != ?", out["mac"], key or 0)
    if twin:
        raise UserError("%s already has this hardware address" % twin["name"])
    values = [json.dumps(out[f]) if f == "schedule" and out[f] else out[f] for f in FIELDS]
    if old:
        moved = (old["address"], old["mac"]) != (out["address"], out["mac"])
        store.write(("UPDATE device SET %s, state = 'known'%s WHERE id = ?" % (", ".join(f + " = ?" for f in FIELDS), ", ip = NULL" if moved else ""), values + [key]))
        return key
    return store.write(("INSERT INTO device (%s, state, source, created) VALUES (%s, 'known', ?, ?)" % (", ".join(FIELDS), ", ".join("?" * len(FIELDS))), values + [source, now]))


def delete(store, key):
    if not store.one("SELECT 1 AS x FROM device WHERE id = ?", key):
        raise UserError("that device no longer exists")
    store.write(("DELETE FROM device WHERE id = ?", (key,)), ("DELETE FROM device_log WHERE device = ?", (key,)), ("DELETE FROM device_net WHERE device = ?", (key,)))


def set_state(store, key, state):
    """Keep a found device out of the list without being told about it again, or bring it back."""
    if state not in ("new", "ignored") or not store.one("SELECT 1 AS x FROM device WHERE id = ? AND state != 'known'", key):
        raise UserError("that device cannot be hidden")
    store.write(("UPDATE device SET state = ? WHERE id = ?", (state, key)))


def add_log(store, key, author, request, now):
    """One entry in the maintenance history."""
    text, when = request.get("text"), request.get("time", now)
    if set(request) - {"text", "time"} or not isinstance(text, str) or not text.strip() or len(text) > 1000:
        raise UserError("the entry must be text of at most 1000 characters")
    if isinstance(when, bool) or not isinstance(when, (int, float)) or not 0 < when <= now + 86400:
        raise UserError("the date must not be in the future")
    if not store.one("SELECT 1 AS x FROM device WHERE id = ?", key):
        raise UserError("that device no longer exists")
    store.write(("INSERT INTO device_log (device, time, author, text) VALUES (?, ?, ?, ?)", (key, when, author, safe_note("".join(c for c in text if c >= " " or c == "\n").strip()))))


# --- when it is expected to be on -------------------------------------------------------------------------------------

def expected(schedule, now):
    """Is the device expected to be on at this moment?"""
    if not schedule:
        return True
    d = localtime.parts(now)
    clock = lambda t: int(t[:2]) * 60 + int(t[3:])
    start, end, minute = clock(schedule["from"]), clock(schedule["to"]), d.hour * 60 + d.minute
    if start < end:
        return d.weekday() in schedule["days"] and start <= minute < end
    return d.weekday() in schedule["days"] and minute >= start or (d.weekday() - 1) % 7 in schedule["days"] and minute < end      # past midnight


def schedule_of(row):
    try:
        return json.loads(row["schedule"]) if row["schedule"] else None
    except ValueError:
        return None


# --- is it there ----------------------------------------------------------------------------------------------------------

def where_is(d, neighbours):
    """Its present address. A device whose hardware address is known is followed when its IP address changes."""
    for n in neighbours if d["mac"] else ():
        if n["mac"] == d["mac"] and ":" not in n["ip"] and n["state"] not in ("FAILED", "INCOMPLETE"):
            return n["ip"]
    return probe.lookup(d["address"]) if d["address"] else d["ip"]


def look(d, neighbours=None, pings=3):
    """(is it there or None if that cannot be told, words, PingStats or None, address)."""
    ip = where_is(d, kernel.attempt(kernel.neighbours) if neighbours is None else neighbours)
    if not ip:
        return None, "its address is not known", None, None
    st = probe.ping(ip, pings, 0.2, 1.0)
    try:
        r = kernel.route_get(ip)
        near = not r["gateway"] and r["iface"] != "lo"
    except kernel.Blocked:
        near = False                                       # whether it is in the same network cannot be seen, so silence proves nothing
    except OSError:
        return False, "there is no way to %s" % ip, st, ip
    known = kernel.neighbour(ip) if near else None
    if near and d["mac"] and known and known["mac"] and known["mac"] != d["mac"] and known["state"] not in ("FAILED", "INCOMPLETE"):
        return False, "another device (%s) uses its address %s" % (known["mac"], ip), None, ip
    if st.received:
        return True, "%s answers" % ip, st, ip
    if near:
        there = is_there(ip, r["iface"])
        return there, "%s %s" % (ip, "is present and ignores ping" if there else "does not answer"), None, ip
    return None, "%s does not answer ping, which alone proves nothing" % ip, st, ip


def check(d):
    """The test of a watched device, in the form of monitoring._result. rest: it does not have to be on now."""
    now, plan = time.time(), schedule_of(d)
    try:
        there, words, st, ip = look(d)
    except (OSError, UserError) as e:
        from .monitoring import failed_test
        r = failed_test(e)
        if r["unable"]:
            return dict(r, rest=False, early=False)
        there, words, st, ip = False, str(e), None, None
    rest = not expected(plan, now)
    good = there and st and st.received
    return {"ok": there, "words": words, "ms": st.avg if good else None, "loss": st.loss if good else None, "jitter": st.jitter if good else None, "ip": ip, "skip": rest and not there, "rest": rest and not there, "early": rest and bool(there) and plan["strict"]}


def given(store, d, ip):
    """Is this an address that only GLPI has supplied, and that nobody has entered?"""
    return not d["address"] and bool(store.one("SELECT 1 AS x FROM device_net WHERE device = ? AND born = ? AND given = ?", d["id"], d["created"], ip or ""))


def within(ip, networks_):
    """Is it in one of the networks in which NetMedic may look for devices?"""
    try:
        x = ipaddress.ip_address(ip or "")
    except ValueError:
        return False
    return any(x in ipaddress.ip_network(n) for n in networks_)


def watched(store):
    return store.all("SELECT * FROM device WHERE important = 1 AND state = 'known' AND (address != '' OR mac IS NOT NULL OR ip IS NOT NULL)")


def seen(store, d, ip, now):
    """What to write when a device was there. Its hardware address is learned if nobody has entered it. Not at an address that only GLPI has supplied: another machine may have it by now."""
    mac = d["mac"]
    if not mac and ip and ":" not in ip and not given(store, d, ip):
        n = kernel.attempt(kernel.neighbour, ip)
        if n and n["mac"] and n["state"] not in ("FAILED", "INCOMPLETE") and not store.one("SELECT 1 AS x FROM device WHERE mac = ?", n["mac"]):
            mac = n["mac"]
    return "UPDATE device SET last = ?, first = ifnull(first, ?), checked = ?, ip = ifnull(?, ip), mac = ifnull(mac, (SELECT ? WHERE NOT EXISTS (SELECT 1 FROM device WHERE mac = ?))) WHERE id = ?", (now, now, now, ip, mac, mac, d["id"])


# --- the work in the background ----------------------------------------------------------------------------------------------

def networks(rows):
    return [n for n in (ipaddress.ip_network(r) for r in rows)]


class Devices:
    """Notes when each device was last seen, and scans the networks that an administrator has named."""

    def __init__(self, monitor):
        self.monitor, self.due, self.busy, self.last_scan, self.error = monitor, {}, set(), None, None

    def tick(self, s, now):
        """Start what is due. The monitor holds its lock."""
        jobs = dict({"look": s["device_look"] * 60} if s["device_look"] else {}, **({"scan": s["device_scan"] * 3600} if s["device_scan"] and s["device_networks"] else {}))
        for name, every in jobs.items():
            self.due.setdefault(name, now + (30 if name == "look" else 90))
            if self.due[name] <= now and name not in self.busy:
                self.due[name] = now + every
                self.start(name, s)
        for name in set(self.due) - set(jobs):
            del self.due[name]

    def start(self, name, s):
        if name in self.busy:
            raise UserError("a scan is already running")
        self.busy.add(name)
        self.monitor.side.submit(self._run, name, s)

    def _run(self, name, s):
        try:
            getattr(self, "_" + name)(s, time.time())
        except UserError as e:
            self.error = str(e) if name == "scan" else self.error
            journal.note("devices", e, "warning")
        except Exception:
            journal.trouble("devices")
        finally:
            self.busy.discard(name)

    def _look(self, s, now):
        """Are the devices there that nobody watches? One ping each, and what the address table knows."""
        store, table = self.monitor.store, kernel.attempt(kernel.neighbours)
        rows = store.all("SELECT * FROM device WHERE important = 0 AND state != 'ignored' AND (address != '' OR mac IS NOT NULL OR ip IS NOT NULL)")
        # What was only imported is not looked for until somebody wants it, or GLPI has supplied an address in a network that an administrator has named.
        hints = {r["device"]: r["given"] for r in store.all("SELECT device, given FROM device_net WHERE given != ''")}
        rows = [d for d in rows if d["last"] or d["checked"] or d["address"] or within(d["ip"], s["device_networks"]) or d["source"] != "glpi" and hints.get(d["id"]) != d["ip"]]

        def one(d):
            try:
                there, ip = (None, None) if self.monitor.stopping else look(d, table, 1)[::3]
                return seen(store, d, ip, now) if there else ("UPDATE device SET checked = ? WHERE id = ?", (now, d["id"]))
            except (OSError, UserError):
                return "UPDATE device SET checked = ? WHERE id = ?", (now, d["id"])
        with ThreadPoolExecutor(max(16, min(64, len(rows) // 20))) as pool:
            for n in range(0, len(rows), 200):             # together: each time something is stored, the disk has to confirm it
                steps = list(pool.map(one, rows[n:n + 200]))
                if self.monitor.stopping:
                    return
                store.write(*steps)
        store.write(("DELETE FROM device WHERE state = 'new' AND ifnull(last, created) < ?", (now - FORGET,)))

    def _scan(self, s, now):
        found = {}
        for net in networks(s["device_networks"]):
            hosts = [str(h) for h in net.hosts()]
            for ip, h in cmd_path.sweep(hosts, 1.0, pause=0.004).items():
                found[ip] = h
        table = {n["ip"]: n["mac"] for n in kernel.attempt(kernel.neighbours) if n["mac"] and n["state"] not in ("FAILED", "INCOMPLETE")}
        own = {a["address"] for a in kernel.attempt(kernel.addresses)} or probe.own_addresses(s["device_networks"])
        ask = all(dns.permitted(ip) for ip, _ in dns.resolvers())
        with ThreadPoolExecutor(16) as pool:
            names = dict(zip(found, pool.map(lambda ip: probe.reverse(ip) if ask else None, found)))
        self.enter([(ip, table.get(ip), names[ip]) for ip in found if ip not in own], s, now)
        self.last_scan, self.error = now, None

    def enter(self, found, s, now):
        """Compare what a scan found with the list. found: [(address, hardware address or None, name or None)]."""
        store, new = self.monitor.store, []
        first = not store.one("SELECT 1 AS x FROM device WHERE source = 'found'")
        for ip, mac, name in sorted(found, key=lambda f: ipaddress.ip_address(f[0])):
            with store.lock:                               # an import may enter the same machine at this moment
                # An address that only GLPI has supplied does not prove which machine it is: with a hardware address that nobody knows, it becomes an entry of its own, and somebody or a rule decides.
                d = mac and store.one("SELECT * FROM device WHERE mac = ?", mac) or store.one("SELECT * FROM device WHERE mac IS NULL AND (address = ? OR ip = ? AND id NOT IN (SELECT device FROM device_net WHERE given = device.ip)) ORDER BY last IS NULL, id" if mac else "SELECT * FROM device WHERE address = ? OR ip = ? ORDER BY last IS NULL, id", ip, ip)
                if d:
                    store.write(seen(store, d, ip, now))
                    continue
                if store.one("SELECT count(*) AS n FROM device")["n"] >= MAX_DEVICES:
                    break
                maker = kernel.vendor(mac)
                title = (name or "").split(".")[0][:60] or ("Device %s" % ip)
                text = "Uses a made-up hardware address, as phones and laptops do for privacy" if maker == "(locally administered)" else "Made by %s" % maker if maker else ""
                store.write(("INSERT INTO device (name, text, category, address, mac, ip, state, source, created, first, last, checked) VALUES (?, ?, 'other', '', ?, ?, 'new', 'found', ?, ?, ?, ?)", (title, text, mac, ip, now, now, now, now)))
            new.append((title, ip, mac))
        if new and (first or s["device_unknown"]):
            title = "%d device%s found" % (len(new), " was" if len(new) == 1 else "s were") if first else "An unknown device is in the network" if len(new) == 1 else "%d unknown devices are in the network" % len(new)
            body = "This was the first scan. Give the devices that you know a name; then NetMedic can tell you when a new one appears." if first else "Look at the list of devices. If you know it, give it a name. If nobody does, find out what it is."
            notices.add(store, now, "device", "healthy" if first else "attention", title, body, "\n".join("%s, %s, %s" % (n, ip, mac or "hardware address not known") for n, ip, mac in new[:30]), link="#/devices?show=new", technical=True)
            alerts = self.monitor.alerts
            if not first and s["alert_devices"] and alerts.channels():
                alerts.queue("device", "NetMedic: " + title, "%s.\n%s%s" % (title, body, alerts.signature()), now, [{"event": "unknown device", "count": len(new)}], quiet=s)

    def noticed(self, t, r, now, s):
        """The result of a watched device: note when it was there, and say if it is on when it should be off."""
        d, store = t.what, self.monitor.store
        if r["ok"]:
            store.write(seen(store, d, r["ip"], now))
        else:
            store.write(("UPDATE device SET checked = ? WHERE id = ?", (now, d["id"])))
        if r.get("early"):
            tag = "unexpected:%d:%s" % (d["id"], localtime.parts(now).strftime("%Y-%m-%d"))
            if not store.one("SELECT 1 AS x FROM notice WHERE tag = ?", tag):
                title, body = "%s is on although it should be off" % d["name"], "It answers outside the hours in which it is expected to be on."
                notices.add(store, now, "device", "attention", title, body, device=d["id"], link="#/devices/%d" % d["id"], tag=tag, technical=True)
                alerts = self.monitor.alerts
                if d["tell"] and alerts.channels():
                    alerts.queue("device", "NetMedic: " + title, "%s.\n%s%s" % (title, body, alerts.signature()), now, [{"event": "unexpected", "device": d["name"]}], quiet=s)


# --- what the pages show ---------------------------------------------------------------------------------------------------------

def status(d, target, s, now, awaited=False):
    """(one of STATUS, words). awaited: it was imported, and the next scan may find it. A device that was never seen is not offline, unless somebody has it watched."""
    if target and target.time and not target.last["skip"]:
        st = target.state()
        if st != "untested":
            return ("offline" if st == "problem" else "online"), {"problem": "Does not answer", "attention": "Did not answer just now"}.get(st, "Answers")
    if not expected(schedule_of(d), now):
        return "resting", "Off, as expected"
    if not d["last"]:
        if d["checked"]:
            return "never", "Looked for, but never seen"
        if d["ip"] and not d["address"] and d["source"] == "glpi":
            if s["monitor"] and (d["important"] or s["device_look"] and within(d["ip"], s["device_networks"])):
                return "first", "GLPI has supplied its address. NetMedic has not looked there yet"
            return "located", "GLPI has supplied its address. NetMedic does not look there by itself: %s" % ("the regular look at the devices is turned off" if within(d["ip"], s["device_networks"]) else "it is in none of the networks that may be scanned")
        if awaited:
            return "awaiting", "Imported. A scan of the network has not found it yet"
        if d["source"] == "glpi" or not (d["address"] or d["mac"] or d["ip"]):
            return "inventory", "Only in the list. NetMedic does not look for it"
        return "never", "Not looked for yet"
    if s["monitor"] and now - d["last"] < max(1500, s["device_look"] * 150):
        return "online", "Seen a moment ago"
    if d["checked"] and d["checked"] > d["last"] and now - d["checked"] < max(1500, s["device_look"] * 150):
        return "offline", "Not seen at the last look"
    return "unknown", "Not looked for lately"


def show(d, monitor, s, now):
    t = monitor.targets.get("device:%d" % d["id"])
    st, words = status(d, t, s, now, d["source"] == "glpi" and not d["last"] and not d["checked"]
                       and (not d["ip"] or d["address"]) and d["id"] in monitor.awaited())
    return dict({k: d[k] for k in ("id", "name", "text", "category", "address", "mac", "ip", "location", "department", "notes", "state", "source", "created", "first", "last")}, important=bool(d["important"]), tell=bool(d["tell"]), schedule=schedule_of(d), status=st, status_text=words, vendor=kernel.vendor(d["mac"]))


def look_now(monitor, key, now):
    """Somebody wants to know if a device is there. An imported one is looked for from now on. Returns the words of the result."""
    store = monitor.store
    d = store.one("SELECT * FROM device WHERE id = ?", key)
    if not d:
        raise UserError("that device no longer exists")
    if not (d["address"] or d["mac"] or d["ip"]):
        raise UserError("NetMedic knows neither an address nor a hardware address of it; enter one first")
    there, words, _, ip = look(d, None, 1)
    store.write(seen(store, d, ip, now) if there else ("UPDATE device SET checked = ? WHERE id = ?", (now, key)))
    return words


def scan_state(monitor, s, may_scan):
    job = monitor.devices
    return {"networks": s["device_networks"], "every": s["device_scan"], "running": "scan" in job.busy, "last": job.last_scan, "error": job.error, "allowed": may_scan}


def view(monitor, s, now, may_scan):
    store = monitor.store
    rows = [show(d, monitor, s, now) for d in store.all("SELECT * FROM device ORDER BY name COLLATE NOCASE, id")]
    return {"now": now, "watching": monitor.on, "devices": rows, "categories": CATEGORIES, "columns": COLUMNS, "scan": scan_state(monitor, s, may_scan)}


SORTS = ("name", "user", "ip", "mac", "maker", "model", "serial", "asset", "location", "department", "category", "verified", "last", "status", "warranty")


def sort_key(d, by, kinds):
    """What a row is sorted by, or "" if that is not known."""
    facts, other = d.get("facts") or {}, d.get("glpi") or {}
    if by == "ip":
        text = d["ip"] or d["address"] or other.get("ip") or ""
        try:
            ip = ipaddress.ip_address(text)
            return (ip.version, int(ip), "")
        except ValueError:
            return (9, 0, text.lower()) if text else ""
    if by == "last":
        return d["last"]
    if by == "verified":
        return {"yes": 0, "review": 1}.get(d.get("verified"), 2)
    if by == "status":
        return [k for k, _ in STATUS].index(d["status"])
    v = kinds.get(d["category"], "") if by == "category" else (d["mac"] or other.get("mac")) if by == "mac" else facts.get(by) if by in ("user", "maker", "model", "serial", "asset") else d.get("warranty") if by == "warranty" else d[by]
    return [int(x) if x.isdigit() else x for x in re.split(r"([0-9]+)", v.lower())] if v else ""          # PC-9 before PC-10; the parts take turns, so a number is only compared with a number


def narrow(out, get, most=100):
    """One page of the list, narrowed by what somebody looks for. The numbers above it are about all devices. get: gives the values of the address."""
    rows, kinds, show_ = out["devices"], dict(CATEGORIES), get("show")
    if show_ not in ("", "new", "ignored") or get("status") not in ["", "important", "unseen"] + [k for k, _ in STATUS] or get("category") not in [""] + list(kinds) or get("sort") not in ("",) + SORTS or get("verified") not in ("", "yes", "no", "review"):
        raise UserError("bad request")
    by = {k: [d for d in rows if d["state"] == k] for k in ("known", "new", "ignored")}
    pool, words = by[show_ or "known"], get("q").lower().split()[:10]
    text = lambda d: " ".join(str(x) for x in [d[k] or "" for k in ("name", "text", "address", "ip", "mac", "vendor", "location", "department", "notes")] + [kinds.get(d["category"], "")] + list((d.get("facts") or {}).values()) + list((d.get("glpi") or {}).values())[1:]).lower()          # noqa: E731
    fit = [d for d in pool if (not get("category") or d["category"] == get("category")) and (not get("status") or (d["important"] if get("status") == "important" else d["status"] in UNSEEN if get("status") == "unseen" else d["status"] == get("status"))) and
           (not get("verified") or d.get("verified", "no") == get("verified")) and (not get("location") or d["location"] == get("location")) and (not get("department") or d["department"] == get("department"))]
    fit = [d for d in fit for t in [text(d)] if all(w in t for w in words)] if words else fit
    if get("sort"):                                        # what is not known comes last in both directions
        known, missing = [], []
        for d in fit:
            key = sort_key(d, get("sort"), kinds)
            if key in ("", None):
                missing.append(d)
            else:
                known.append((key, d))
        known.sort(key=lambda pair: pair[0], reverse=get("order") == "down")
        fit = [d for _, d in known] + missing
    pages = max(1, (len(fit) + most - 1) // most)
    page = min(pages - 1, max(0, int(get("page")) if get("page").isdigit() and len(get("page")) < 7 else 0))
    named = lambda f: sorted({d[f] for d in by["known"] if d[f]}, key=str.lower)          # noqa: E731
    return dict(out, devices=fit[page * most:(page + 1) * most], fit=len(fit), pool=len(pool), page=page, pages=pages, locations=named("location"), departments=named("department"),
                counts={"known": len(by["known"]), "new": len(by["new"]), "ignored": len(by["ignored"]), "online": sum(d["status"] == "online" for d in by["known"]), "offline": sum(d["status"] == "offline" for d in by["known"]), "unseen": sum(d["status"] in UNSEEN for d in by["known"])}, statuses=STATUS)


def brief(store):
    """The names of all devices, for choosing one, and the places that were entered."""
    rows = store.all("SELECT id, name, address, ip, state, location, department FROM device ORDER BY name COLLATE NOCASE, id")
    named = lambda f: sorted({d[f] for d in rows if d[f]}, key=str.lower)          # noqa: E731
    return {"devices": [{k: d[k] for k in ("id", "name", "address", "ip", "state")} for d in rows], "locations": named("location"), "departments": named("department")}


def load(monitor, key, s, now):
    store = monitor.store
    d = store.one("SELECT * FROM device WHERE id = ?", key)
    if not d:
        raise UserError("that device no longer exists")
    return dict(show(d, monitor, s, now), now=now, categories=CATEGORIES, log=store.all("SELECT id, time, author, text FROM device_log WHERE device = ? ORDER BY time DESC, id DESC", key),
                incidents=store.all("SELECT id, start, end FROM cases WHERE site = 0 AND root = ? ORDER BY start DESC LIMIT 20", "device:%d" % key))


# --- CSV --------------------------------------------------------------------------------------------------------------------------------

def export(store):
    """All named devices as CSV. A text that a spreadsheet would take for a formula gets an apostrophe in front."""
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\r\n")
    w.writerow(COLUMNS)
    for d in store.all("SELECT * FROM device WHERE state = 'known' ORDER BY name COLLATE NOCASE, id"):
        plan = schedule_of(d) or {}
        row = [d["name"], d["text"], d["category"], d["address"], d["mac"] or "", d["location"], d["department"], "yes" if d["important"] else "no", "yes" if d["tell"] else "no", " ".join(WEEK[x] for x in plan.get("days", [])), plan.get("from", ""), plan.get("to", ""), d["notes"]]
        w.writerow(["'" + c if c[:1] in ("=", "+", "-", "@", "\t") else c for c in row])
    return "\ufeff" + out.getvalue()


def _flag(text, default):
    t = text.strip().lower()
    if t in ("", "yes", "no", "true", "false", "1", "0", "x"):
        return default if t == "" else t in ("yes", "true", "1", "x")
    raise UserError("%s must be yes or no" % text[:20])


def read_csv(text):
    """[(line, device)] and [(line, what is wrong)] of a CSV file: commas, semicolons or tabs, with the names of the columns in the first line."""
    text = text.lstrip("\ufeff")
    head = text.split("\n", 1)[0]
    mark = max(",;\t", key=head.count)
    rows, good, bad = csv.reader(io.StringIO(text), delimiter=mark), [], []
    try:
        names = [SYNONYMS.get(c.strip().lower().replace("_", " "), c.strip().lower()) for c in next(rows, [])]
        if "name" not in names:
            raise UserError("The first line must name the columns, and one of them must be \"name\".")
        for cells in rows:
            line = rows.line_num
            if not any(c.strip() for c in cells):
                continue
            x = {}
            for n, c in zip(names, cells):
                x.setdefault(n, (c[1:] if c[:2] in ("'=", "'+", "'-", "'@") else c).strip())
            try:
                days = [d[:3].lower() for d in re.split(r"[\s,;/]+", x.get("days", "")) if d]
                if set(days) - set(WEEK):
                    raise UserError("expected days must be words such as mon tue wed")
                category = x.get("category", "").lower().replace(" ", "_")
                kinds = {k: k for k, _ in CATEGORIES}
                kinds.update({l.lower().replace(" ", "_"): k for k, l in CATEGORIES})
                category = next((kinds[c] for c in (category, category[:-1], category[:-2]) if c in kinds), category)          # "switches" are switches too
                if category and category not in kinds:
                    raise UserError("unknown category: %s" % category[:40])
                address = x.get("address", "").split("/")[0]                                     # some programs write 10.0.0.5/24
                data = {"name": x.get("name", ""), "text": x.get("text", ""), "category": category or "other", "address": address, "mac": x.get("mac", ""), "location": x.get("location", ""),
                        "department": x.get("department", ""), "notes": x.get("notes", ""), "important": _flag(x.get("important", ""), False), "tell": _flag(x.get("tell", ""), True),
                        "schedule": {"days": [WEEK.index(d) for d in days], "from": x.get("from", ""), "to": x.get("to", "")} if days or x.get("from") or x.get("to") else None}
                clean(data)
                good.append((line, data))
            except UserError as e:
                bad.append({"line": line, "error": str(e)})
    except csv.Error as e:
        raise UserError("this is not a CSV file: %s" % e)
    return good, bad


def import_csv(store, text, apply, now):
    """Add or change devices from CSV: all of them, or none if a line is wrong. Without `apply`, only say what would happen."""
    if not isinstance(text, str) or not text.strip():
        raise UserError("the file is empty")
    good, bad = read_csv(text)
    if len(good) > MAX_DEVICES:
        raise UserError("the file has more than %d devices" % MAX_DEVICES)
    known, plan, used = store.all("SELECT * FROM device"), [], {}
    for line, x in good:
        c = clean(x)
        same = next((d for d in known if c["mac"] and d["mac"] == c["mac"]), None) or next((d for d in known if c["address"] and d["address"] == c["address"]), None) or next((d for d in known if d["state"] == "known" and d["name"].lower() == c["name"].lower()), None)
        mark = ("device", same["id"]) if same else ("mac", c["mac"]) if c["mac"] else None
        if mark and mark in used:
            bad.append({"line": line, "error": "this is the same device as in line %d" % used[mark]})
        used[mark] = line
        if same:
            x = dict(x, mac=c["mac"] or same["mac"] or "")                                          # an empty column does not delete what was learned
        plan.append((x, same))
    changed = lambda x, d: any((json.dumps(v) if k == "schedule" and v else v) != d[k] for k, v in clean(x).items()) or d["state"] != "known"
    out = {"added": sum(1 for _, d in plan if not d), "changed": sum(1 for x, d in plan if d and changed(x, d)), "same": sum(1 for x, d in plan if d and not changed(x, d)), "errors": sorted(bad, key=lambda b: b["line"])[:50], "done": False}
    if apply and not bad:
        for x, d in plan:
            save(store, x, d and d["id"], "csv", now)
        out["done"] = True
    return out
