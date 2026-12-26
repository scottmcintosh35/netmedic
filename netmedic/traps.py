"""The receiver for SNMP traps: messages that devices send by themselves, for example when a UPS switches to its battery.

It is off until an administrator turns it on, and listens at the address and port that were chosen. What arrives is only a
hint: anybody who can reach the port can send versions 1 and 2c under a false address. So a trap never opens an incident by
itself. It makes NetMedic look at the device at once, and that reading decides.
"""
import errno
import hashlib
import hmac
import ipaddress
import json
import re
import socket
import threading
import time

from . import journal, kernel, notices, probe, snmp
from .connections import Service, clean
from .core import UserError

CATEGORIES = [("link", "Ports and links"), ("power", "Power and UPS"), ("environment", "Temperature and fans"), ("restart", "Restarts"), ("security", "Sign-in and security"), ("config", "Configuration"), ("network", "Routing and topology"), ("other", "Everything else")]
SEVERITIES = [("problem", "Problem"), ("attention", "Attention"), ("healthy", "Information")]
RANK = {"healthy": 0, "attention": 1, "problem": 2}
AGAIN, PAGE, KEEP_ROWS, PER_MINUTE = 600, 50, 50000, 120          # seconds in which the same thing is one entry; traps of one sender per minute
FIELDS = [
    ("traps", "on", "flag", False, "Receive SNMP traps", "Messages that switches, UPSs and other devices send by themselves.", None),
    ("traps", "listen", "line", "0.0.0.0", "Listen at this address", "0.0.0.0 is every IPv4 address of this server, :: is IPv6 as well.", None),
    ("traps", "port", "number", 162, "UDP port", "Usual is 162. Ports below 1024 need a right that the container does not have by default; use 1162 then and enter that port in the devices, or see the guide.", (1, 65535)),
    ("traps", "community", "secret", "", "Community that traps must carry", "For versions 1 and 2c. Without one, every community is accepted. Version 3 uses the saved access.", None),
    ("filter", "known", "flag", True, "Only from devices in the list", "Traps from other addresses are ignored.", None),
    ("filter", "least", "choice", "healthy", "Keep", "", [("healthy", "Everything"), ("attention", "Only what needs attention"), ("problem", "Only problems")]),
    ("filter", "categories", "many", [c[0] for c in CATEGORIES], "Kinds that are kept", "", CATEGORIES),
    ("filter", "skip", "numbers", [], "Devices whose traps are ignored", "", None),
    ("filter", "tell", "flag", True, "Show problems in the notification center", "Except during maintenance, and except for what NetMedic finds out by reading the device anyway.", None),
    ("filter", "days", "number", 30, "Keep traps for (days)", "", (1, 400)),
]
T, M2 = snmp.TRAPS, "1.3.6.1.2.1."
# event: (title, what it means, category, severity)
EVENTS = {
    T + "1": ("Started again after a loss of power", "The device was off or was restarted, and its settings may have changed.", "restart", "attention"),
    T + "2": ("Restarted", "The device started its SNMP service again, usually because the whole device was restarted.", "restart", "attention"),
    T + "3": ("Link lost", "The cable was unplugged, the other end was turned off, or the cable is damaged.", "link", "attention"),
    T + "4": ("Link is back", "The port has a connection again.", "link", "healthy"),
    T + "5": ("Wrong SNMP access", "Somebody asked this device with a wrong community or password. Often it is a monitoring program with old settings.", "security", "attention"),
    T + "6": ("Lost a routing neighbour", "A router next to it does not answer any more.", "network", "problem"),
    M2 + "17.0.1": ("Has become the root of the switch tree", "The switches have chosen a new center (spanning tree). After a change of cables that is normal.", "network", "attention"),
    M2 + "17.0.2": ("The switch tree has changed", "A link between switches or to a device came or went (spanning tree). Single ones are normal.", "network", "healthy"),
    M2 + "47.2.0.1": ("Its parts have changed", "A module, transceiver or power supply was added or removed.", "config", "healthy"),
    M2 + "105.0.1": ("Power for a connected device was switched", "Power over Ethernet was turned on or off at a port.", "power", "healthy"),
    M2 + "105.0.2": ("Little power is left for connected devices", "The switch gives out almost all the power that it has for phones, cameras and access points.", "power", "attention"),
    M2 + "105.0.3": ("Enough power again for connected devices", "The use of power is back below the limit.", "power", "healthy"),
    M2 + "33.2.1": ("Runs on its battery", "There is a power failure. The battery lasts for a limited time.", "power", "problem"),
    M2 + "33.2.2": ("Battery test finished", "The UPS has tested itself.", "power", "healthy"),
    M2 + "33.2.3": ("Reports an alarm", "Look at the page of the UPS; it says which one.", "power", "problem"),
    M2 + "33.2.4": ("An alarm is over", "The UPS has withdrawn an alarm.", "power", "healthy"),
    M2 + "15.7.1": ("A routing connection was set up", "Two routers exchange their routes again (BGP).", "network", "healthy"),
    M2 + "15.7.2": ("A routing connection was lost", "Two routers do not exchange their routes any more (BGP). Other networks may be out of reach.", "network", "problem"),
    M2 + "15.0.1": ("A routing connection was set up", "Two routers exchange their routes again (BGP).", "network", "healthy"),
    M2 + "15.0.2": ("A routing connection was lost", "Two routers do not exchange their routes any more (BGP). Other networks may be out of reach.", "network", "problem"),
    "1.3.6.1.4.1.9.9.13.3.0.1": ("Shuts itself down", "The switch or router is outside of its safe limits and turns itself off.", "environment", "problem"),
    "1.3.6.1.4.1.9.9.13.3.0.2": ("A voltage is outside of its limits", "A power supply may be failing.", "power", "problem"),
    "1.3.6.1.4.1.9.9.13.3.0.3": ("Too hot", "Check the fans and the air conditioning.", "environment", "problem"),
    "1.3.6.1.4.1.9.9.13.3.0.4": ("A fan has failed", "Without it, the device overheats sooner or later.", "environment", "problem"),
    "1.3.6.1.4.1.9.9.13.3.0.5": ("A power supply has failed", "The device now runs without a spare one.", "power", "problem"),
    "1.3.6.1.4.1.9.9.43.2.0.1": ("Its configuration was changed", "Somebody or a program changed the settings of the device.", "config", "healthy"),
    "1.3.6.1.4.1.318.0.1": ("The management card has lost its UPS", "The card does not reach the UPS any more. The state of the battery is unknown.", "power", "problem"),
    "1.3.6.1.4.1.318.0.2": ("Overloaded", "More is connected to the UPS than it can supply. At a power failure everything may go off.", "power", "problem"),
    "1.3.6.1.4.1.318.0.3": ("Its self-test failed", "Test it again; if it fails once more, replace the battery.", "power", "problem"),
    "1.3.6.1.4.1.318.0.4": ("Its battery is empty", "The connected devices go off at any moment.", "power", "problem"),
    "1.3.6.1.4.1.318.0.5": ("Runs on its battery", "There is a power failure. The battery lasts for a limited time.", "power", "problem"),
    "1.3.6.1.4.1.318.0.6": ("Raises the voltage", "The mains voltage is low. The UPS corrects it without using its battery.", "power", "healthy"),
    "1.3.6.1.4.1.318.0.7": ("Its battery is almost empty", "Shut down what is connected to it now.", "power", "problem"),
    "1.3.6.1.4.1.318.0.8": ("The management card reaches its UPS again", "", "power", "healthy"),
    "1.3.6.1.4.1.318.0.9": ("Mains power is back", "The UPS charges its battery again.", "power", "healthy"),
    "1.3.6.1.4.1.318.0.11": ("Its battery is charged again", "", "power", "healthy"),
}
MAKERS = {9: "Cisco", 318: "APC", 534: "Eaton", 674: "Dell", 6574: "Synology", 41112: "Ubiquiti", 29671: "Cisco Meraki", 8072: "Net-SNMP", 11: "HP", 2636: "Juniper", 12356: "Fortinet", 14988: "MikroTik", 3375: "F5"}
IFINDEX = "1.3.6.1.2.1.2.2.1.1"


def recognize(oid):
    """What an event means, or None. Some devices write a 0 before the last number and some do not."""
    head, _, last = oid.rpartition(".")
    return EVENTS.get(oid) or EVENTS.get("%s.0.%s" % (head, last)) or (EVENTS.get("%s.%s" % (head[:-2], last)) if head.endswith(".0") else None)


def port_of(values):
    """The ifIndex that a trap about a link names, or None."""
    for oid, v in values:
        if oid.startswith(IFINDEX) and isinstance(v, int):
            return v
    for oid, v in values:
        m = re.match(r"^1\.3\.6\.1\.2\.1\.(?:2\.2\.1|31\.1\.1\.1)\.\d+\.(\d+)$", oid)
        if m:
            return int(m.group(1))
    return None


def words_of(values):
    """Texts that a device sent along, such as the message of a UPS."""
    texts = [snmp.text(v) for _, v in values if isinstance(v, bytes)]
    return "; ".join(dict.fromkeys(t.strip()[:200] for t in texts if isinstance(t, str) and len(t.strip()) > 3 and not re.match(r"^([0-9a-f]{2}:)+[0-9a-f]{2}$", t)))[:600]


class Traps(Service):
    name, title, fields, where = "traps", "SNMP traps", FIELDS, ()
    groups = [("traps", "Receiver", "Many devices can send a message by themselves when something happens. Enter the address of this server and the port as the destination in the devices."), ("filter", "What is kept", "")]

    def __init__(self, links, ports):
        self.ports, self.sock, self.thread, self.at, self.error, self.stop_ = ports, None, None, None, None, False
        self.counts, self.clocks, self.seen, self.dropped, self.devices, self.looked = {}, {}, {"accepted": 0, "ignored": 0, "last": None}, 0, {}, 0.0
        super().__init__(links)
        self.monitor = links.monitor

    def check(self, s):
        try:
            ipaddress.ip_address(s["listen"])
        except ValueError:
            raise UserError("enter an address of this server, or 0.0.0.0 for all of them")
        return s

    def save(self, data):
        with self.lock:
            out = self.check(clean(self.fields, data, self.set))
            from .settings import write_json
            write_json(self.path, {k: v for k, v in out.items() if v != {f[1]: f[3] for f in self.fields}[k]})
            self.set, self.damaged = out, False
        self.close()
        if self.on:
            self.tick(None, time.time())
        self.links.wake()

    def restore(self, stored):
        self.close()
        if stored is not None:
            return super().restore(stored)
        if os.path.exists(self.path):                      # the messages that arrived stay
            os.unlink(self.path)
        self.load()

    # --- listening

    def close(self):
        sock, thread, self.sock, self.thread, self.at = self.sock, self.thread, None, None, None
        if sock:
            sock.close()
            if thread and thread is not threading.current_thread():
                thread.join(2)

    rest = close

    def tick(self, s, now):
        where = (self.set["listen"], self.set["port"])
        if self.sock and self.at == where and self.thread.is_alive():
            return
        self.close()
        family = socket.AF_INET6 if ":" in where[0] else socket.AF_INET
        sock = socket.socket(family, socket.SOCK_DGRAM)
        try:
            if family == socket.AF_INET6:
                sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0 if where[0] == "::" else 1)
            sock.bind(where)
            sock.settimeout(0.5)
        except OSError as e:
            sock.close()
            error = self.why(e, *where)
            if error != self.error:
                journal.note("SNMP traps", error, "warning")
            self.error = error
            return
        self.error, self.sock, self.at = None, sock, where
        self.thread = threading.Thread(target=self._listen, args=(sock,), daemon=True)
        self.thread.start()

    @staticmethod
    def why(e, address, port):
        """Why it cannot listen, in words that help."""
        if e.errno == errno.EADDRINUSE:
            try:
                owners = kernel.socket_owners()
                who = sorted({owners[x["inode"]].split("[")[0] for x in kernel.udp_sockets() if x["lport"] == port and x["inode"] in owners})
            except (OSError, ValueError):
                who = []
            return "Another program on this server already receives on UDP port %d%s. Stop that program, or choose another port here and in the devices." % (port, " (%s)" % ", ".join(who) if who else "; often it is snmptrapd or a monitoring system such as Zabbix")
        if e.errno in (errno.EACCES, errno.EPERM):
            return "NetMedic may not use UDP port %d, because ports below 1024 need a special right. Use port 1162 here and in the devices, or allow NET_BIND_SERVICE for the container (see the guide)." % port
        if e.errno == errno.EADDRNOTAVAIL:
            return "This server does not have the address %s." % address
        return "The receiver cannot listen at %s, port %d: %s" % (address, port, e.strerror or e)

    def _listen(self, sock):
        while self.sock is sock:
            try:
                data, peer = sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                return
            try:
                self.arrived(data, peer[0].replace("::ffff:", "").split("%")[0], time.time(), lambda out: sock.sendto(out, peer))
            except UserError as e:
                journal.note("SNMP traps", e, "warning")
            except Exception:
                journal.trouble("SNMP traps")

    # --- what arrives

    def _device(self, source, now):
        """The device of the list that has this address, or None."""
        if not 0 <= now - self.looked < 30:
            store, self.looked, found = self.monitor.store, now, {}
            for d in store.all("SELECT id, name, address, ip FROM device WHERE state != 'ignored'") if store else ():
                for a in (d["ip"], d["address"]):
                    if a:
                        found.setdefault(a, d)
            for key, setup in self.ports.setups().items():
                try:
                    ip = str(ipaddress.ip_address(setup["address"]))
                except ValueError:
                    try:
                        ip = probe.lookup(setup["address"])
                    except (OSError, UserError):
                        continue
                d = store and store.one("SELECT id, name, address, ip FROM device WHERE id = ?", key)
                if d:
                    found[ip] = d
            self.devices = found
        return self.devices.get(source)

    def _too_many(self, source, now):
        minute, n = self.counts.get(source, (0, 0))
        n = n + 1 if minute == now // 60 else 1
        if len(self.counts) > 5000:
            self.counts.clear()
        self.counts[source] = (now // 60, n)
        if n == PER_MINUTE + 1:
            journal.note("SNMP traps", "%s sends more than %d traps in a minute; the rest is dropped" % (source, PER_MINUTE), "warning")
        return n > PER_MINUTE

    def _open(self, data):
        """(version, tag, content of the message, the message) if it is genuine as far as its version can prove that. Raises ValueError."""
        m = snmp.read_message(data)
        if m["version"] != 3:
            wanted = self.set["community"].encode()
            if wanted and not hmac.compare_digest(m["community"], wanted):
                raise ValueError("community")
            return {0: "1", 1: "2c"}[m["version"]], m["pdu"][0], m["pdu"][1], m
        for p in self.ports.profiles.values():
            if p["version"] != "3" or p["user"].encode() != m["user"]:
                continue
            sign, hide = snmp.keys_of(p, m["engine"])
            if bool(m["flags"] & 1) != bool(sign) or bool(m["flags"] & 2) != bool(hide) or sign and not snmp.signed(data, m, p["auth"], sign):
                continue
            last = self.clocks.get(m["engine"], (0, 0))
            if sign and (m["boots"] < last[0] or m["boots"] == last[0] and m["time"] < last[1] - snmp.WINDOW):
                raise ValueError("an old message, sent once more")
            _, _, (tag, body) = snmp.opened(m, hide)
            if sign:
                if len(self.clocks) > 5000:
                    self.clocks.clear()
                self.clocks[m["engine"]] = max(last, (m["boots"], m["time"]))
            return "3", tag, body, m
        raise ValueError("nobody with this user and these passwords is saved")

    def arrived(self, data, source, now, answer=None):
        """One message. Returns the number of its entry, or None if it was ignored."""
        if self._too_many(source, now):
            return self._ignore()
        d = self._device(source, now)
        if self.set["known"] and not d or d and d["id"] in self.set["skip"]:
            return self._ignore()
        try:
            version, tag, body, m = self._open(data)
            t = snmp.read_trap(tag, body)
        except (ValueError, IndexError, snmp.SnmpError):
            return self._ignore()
        if t["answer"] is not None and version == "2c" and answer:
            answer(snmp.confirm(data, m, t["answer"]))     # the sender waits for it and would repeat its message
        known = recognize(t["oid"])
        maker = re.match(r"^1\.3\.6\.1\.4\.1\.(\d+)", t["oid"])
        title, text, category, severity = known or ("Message from %s" % MAKERS.get(int(maker.group(1)), "the device") if maker else "Unknown message", "NetMedic does not know this event. The number of the event helps to find it in the documentation of the manufacturer.", "other", "healthy")
        if RANK[severity] < RANK[self.set["least"]] or category not in self.set["categories"]:
            return self._ignore()
        self.seen.update(accepted=self.seen["accepted"] + 1, last=now)
        nic, index = None, port_of(t["values"]) if category == "link" else None
        if index is not None:
            nic = d and self.links.db.one("SELECT id, name, note, state FROM nic WHERE device = ? AND ifindex = ?", d["id"], index)
            alias = nic and (nic["note"] or json.loads(nic["state"] or "{}").get("alias"))
            title += ": port %s" % (nic["name"] + (" (%s)" % alias if alias else "") if nic else index)
        said = words_of(t["values"]) if category != "link" else ""
        text = (text + (" It says: \"%s\"." % said if said else "")).strip()
        mark = hashlib.sha256(json.dumps([source, t["oid"], index if index is not None else [[o, str(v)] for o, v in t["values"] if not isinstance(v, int) or v < 10000]]).encode()).hexdigest()[:32]
        db, planned = self.links.db, bool(d and self.monitor.alerts.maintenance("device:%d" % d["id"], now))
        old = db.one("SELECT id FROM trap WHERE mark = ? AND last > ? ORDER BY id DESC LIMIT 1", mark, now - AGAIN)
        detail = json.dumps({"values": [[o, snmp.text(v)] for o, v in t["values"][:40]], "uptime": t["uptime"]})[:8000]
        if old:
            db.write(("UPDATE trap SET last = ?, count = count + 1, detail = ? WHERE id = ?", (now, detail, old["id"])))
            key = old["id"]
        else:
            key = db.write(("INSERT INTO trap (time, last, source, device, oid, title, text, category, severity, version, detail, mark, planned) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (now, now, source, d and d["id"], t["oid"], title[:200], text[:1500], category, severity, version, detail, mark, int(planned))))
        read = bool(d and self.ports.on and self.ports.setups().get(d["id"], {}).get("on"))
        if read:
            self.ports.hurry(d["id"])                      # what it says is checked at once
        if severity == "problem" and not old and not planned and self.set["tell"] and self.monitor.store and not (read and category in ("link", "power", "environment")):
            notices.add(self.monitor.store, now, "device", "problem", "%s: %s" % (d["name"] if d else source, title[:1].lower() + title[1:]), text, t["oid"], device=d and d["id"], link="#/traps?id=%d" % key, tag="trap:" + mark, technical=True)
        return key

    def _ignore(self):
        self.seen["ignored"] += 1

    # --- what the pages show

    def state(self):
        status, words = ("problem", "The settings are damaged; save them again") if self.damaged else ("untested", "Turned off") if not self.on else ("problem", "Cannot listen") if self.error else ("healthy", "Listening on UDP port %d" % self.set["port"]) if self.sock else ("untested", "Starting")
        return {"id": self.name, "title": self.title, "on": self.on, "status": status, "text": words, "worked": self.seen["last"], "tried": None, "error": self.error if self.on else None, "next": None, "busy": False, "info": dict(self.seen)}

    def search(self, q="", device=None, severity="", category="", days=None, page=0, names=None, key=None):
        if severity not in [""] + [s[0] for s in SEVERITIES] or category not in [""] + [c[0] for c in CATEGORIES] or len(q) > 200:
            raise UserError("bad request")
        out = {"now": time.time(), "state": self.state(), "categories": CATEGORIES, "severities": SEVERITIES, "traps": [], "total": 0, "page": page, "pages": 0, "devices": []}
        if not self.links.used():
            return out
        db, store, where, values = self.links.db, self.monitor.store, ["1"], []
        names = {d["id"]: d["name"] for d in store.all("SELECT id, name FROM device")} if store else {}
        for word in q.split()[:8]:
            like = "%" + word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            hits = [str(i) for i, n in names.items() if word.lower() in n.lower()]
            where.append("(title LIKE ? ESCAPE '\\' OR text LIKE ? ESCAPE '\\' OR source LIKE ? ESCAPE '\\' OR oid LIKE ? ESCAPE '\\' OR detail LIKE ? ESCAPE '\\'%s)" % (" OR device IN (%s)" % ",".join(hits) if hits else ""))
            values += [like] * 5
        for field, v in (("id = ?", key), ("device = ?", device), ("severity = ?", severity or None), ("category = ?", category or None), ("last >= ?", days and time.time() - days * 86400)):
            if v is not None:
                where.append(field)
                values.append(v)
        where = " AND ".join(where)
        total = db.one("SELECT count(*) AS n FROM trap WHERE " + where, *values)["n"]
        rows = db.all("SELECT * FROM trap WHERE %s ORDER BY last DESC, id DESC LIMIT %d OFFSET %d" % (where, PAGE, page * PAGE), *values)
        cases = store.all("SELECT id, root, name, start, end FROM cases WHERE site = 0 AND (root LIKE 'device:%' OR root LIKE 'port:%') AND ifnull(end, 9e18) > ?", min([r["time"] for r in rows] or [0]) - AGAIN) if store else []
        for r in rows:
            r["name"], r["detail"], r["planned"] = names.get(r["device"]), json.loads(r["detail"] or "{}"), bool(r["planned"])
            r["incident"] = next((c["id"] for c in cases if r["device"] and c["root"].split(":")[1] == str(r["device"]) and c["start"] - AGAIN <= r["last"] and r["time"] <= (c["end"] or 9e18) + AGAIN), None)
            r.pop("mark")
        return dict(out, traps=rows, total=total, pages=(total + PAGE - 1) // PAGE, devices=[[i, names[i]] for i in sorted({x["device"] for x in db.all("SELECT DISTINCT device FROM trap WHERE device IS NOT NULL")} & set(names), key=lambda i: names[i].lower())])

    def during(self, device, start, end):
        """The traps of a device around an incident."""
        return self.links.db.all("SELECT id, time, last, count, title, severity FROM trap WHERE device = ? AND last >= ? AND time <= ? ORDER BY time LIMIT 20", device, start - AGAIN, end + AGAIN) if self.links.used() else []

    def clean_up(self, db, s, now, born):
        db.write(("DELETE FROM trap WHERE last < ?", (now - self.set["days"] * 86400,)), ("DELETE FROM trap WHERE id <= (SELECT max(id) FROM trap) - ?", (KEEP_ROWS,)))
        if born:
            gone = [r["device"] for r in db.all("SELECT DISTINCT device FROM trap WHERE device IS NOT NULL") if r["device"] not in born]
            for d in gone:
                db.write(("UPDATE trap SET device = NULL WHERE device = ?", (d,)))

    def forget(self):
        self.close()
        super().forget()
        if self.links.used():
            self.links.db.write(("DELETE FROM trap", ()))
