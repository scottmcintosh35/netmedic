"""Who uses how much of the network: the receiver for the reports that flows.py can read, what is kept of them, and what the pages show.

It is off until an administrator turns it on. What is counted lies in traffic.db, which is not in the backups and never grows beyond the
size that was chosen. There is no content of any connection in it. Who was connected with whom is kept for a shorter time, can be turned
off, and needs a permission of its own. Reports are not encrypted and prove nothing, so nothing here opens an incident.

A packet that passes two devices is reported by both. So what different senders say is never added up: the largest of them counts.
"""
import ipaddress
import os
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait

from . import addressplan, journal, probe
from .core import UserError
from .flows import Reader, Strange
from .receiver import Receiver
from .store import Database

HOUR, DAY, SLOT, SPARE = 3600, 86400, 300, 500 << 20        # seconds of the steps of the curve; bytes of the disk that stay free
BUFFER, PEERS, ROWS, EVERY = 40000, 200, 200, 20            # counters until they are written; partners of an address in one hour that are kept one by one; rows of a page; seconds between two times of writing
TABLES = ["""
CREATE TABLE total (start INTEGER NOT NULL, via TEXT NOT NULL, way TEXT NOT NULL, bytes INTEGER NOT NULL, PRIMARY KEY (start, via, way)) WITHOUT ROWID;
CREATE TABLE use (start INTEGER NOT NULL, via TEXT NOT NULL, ip TEXT NOT NULL, kind TEXT NOT NULL, down INTEGER NOT NULL, up INTEGER NOT NULL, PRIMARY KEY (start, via, ip, kind)) WITHOUT ROWID;
CREATE INDEX use_ip ON use (ip, start);
CREATE TABLE talk (start INTEGER NOT NULL, via TEXT NOT NULL, ip TEXT NOT NULL, peer TEXT NOT NULL, proto INTEGER NOT NULL, port INTEGER NOT NULL, down INTEGER NOT NULL, up INTEGER NOT NULL, PRIMARY KEY (start, via, ip, peer, proto, port)) WITHOUT ROWID;
CREATE INDEX talk_ip ON talk (ip, start);
CREATE INDEX talk_peer ON talk (peer, start);
CREATE TABLE via (ip TEXT PRIMARY KEY, kind TEXT NOT NULL, sampled INTEGER NOT NULL, first REAL NOT NULL, last REAL NOT NULL) WITHOUT ROWID;
"""]
FIELDS = [
    ("traffic", "on", "flag", False, "Receive reports about the traffic", "Firewalls, routers and switches send them by themselves (NetFlow 5 and 9, IPFIX, sFlow 5). They say who sent how much to whom, and never what.", None),
    ("traffic", "listen", "line", "0.0.0.0", "Listen at this address", "0.0.0.0 is every IPv4 address of this server, :: is IPv6 as well.", None),
    ("traffic", "port", "number", 2055, "UDP port", "The same one for all kinds of reports. Usual is 2055, and 6343 for sFlow.", (1, 65535)),
    ("keep", "known", "flag", True, "Only from devices in the list", "Reports from other addresses are ignored.", None),
    ("keep", "own", "text", "", "Networks that also belong to you", "Private addresses always count as yours. Enter others here, such as public addresses of your servers, one network in each line.", None),
    ("keep", "days", "number", 31, "Keep the amounts for", "days", (1, 400)),
    ("keep", "talk", "flag", True, "Also keep who was connected with whom", "The addresses that each device was connected with, by the hour. This says much about the people who use the devices. Only administrators see it, unless they allow it to others.", None),
    ("keep", "talk_days", "number", 7, "Keep the connections for", "days", (1, 90)),
    ("keep", "size", "number", 1000, "Use at most", "MB of the disk. The oldest entries are deleted first, connections before amounts.", (50, 50000)),
]
PRIVATE = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")))
# what a port is usually used for. NetMedic sees only the number, not what really goes over it.
KINDS = [("web", "Web", (80, 443, 8080, 8443)), ("files", "Shared files", (139, 445, 2049, 548, 20, 21, 111)), ("mail", "Email", (25, 110, 143, 465, 587, 993, 995)), ("remote", "Remote control", (22, 23, 3389, 5900, 5938, 5985, 5986)),
         ("voice", "Telephony (SIP)", (5060, 5061)), ("print", "Printing", (515, 631, 9100)), ("data", "Databases", (1433, 1521, 3306, 5432, 27017)), ("sign", "Directory and sign-in", (88, 389, 464, 636, 3268, 3269)), ("vpn", "VPN", (500, 1194, 1701, 1723, 4500, 51820)),
         ("net", "Services of the network", (53, 67, 68, 123, 137, 138, 161, 162, 514, 853, 5353)), ("other", "Other", ())]
KIND, WORDS = {p: k for k, _, ports in KINDS for p in ports}, {k: t for k, t, _ in KINDS}
NAMES = {20: "FTP", 21: "FTP", 22: "SSH", 23: "Telnet", 25: "SMTP", 53: "DNS", 67: "DHCP", 68: "DHCP", 80: "HTTP", 88: "Kerberos", 110: "POP3", 123: "NTP", 137: "NetBIOS", 138: "NetBIOS", 139: "NetBIOS", 143: "IMAP", 161: "SNMP", 162: "SNMP traps", 389: "LDAP", 443: "HTTPS", 445: "SMB", 465: "SMTP", 500: "IPsec",
         514: "Syslog", 515: "LPD", 548: "AFP", 587: "SMTP", 631: "IPP", 636: "LDAPS", 853: "DNS over TLS", 993: "IMAPS", 995: "POP3S", 1194: "OpenVPN", 1433: "SQL Server", 1521: "Oracle", 2049: "NFS", 3306: "MySQL", 3389: "Remote Desktop", 4500: "IPsec", 5060: "SIP", 5061: "SIP", 5353: "mDNS", 5432: "PostgreSQL",
         5900: "VNC", 8080: "HTTP", 8443: "HTTPS", 9100: "Printer", 51820: "WireGuard"}
PROTO = {1: "ICMP", 2: "IGMP", 6: "TCP", 17: "UDP", 47: "GRE", 50: "ESP", 58: "ICMPv6", 89: "OSPF", 132: "SCTP"}


def service(proto, a, b):
    """The port of the service: the known one of the two, or else the lower one, because programs choose high ones for themselves."""
    if proto not in (6, 17, 132):
        return 0
    known = [p for p in (a, b) if p in KIND]
    return min(known) if known else min(a, b) or max(a, b)


def kind_of(proto, port):
    return "vpn" if proto in (47, 50, 51) else KIND.get(port, "other")


def networks(text):
    out = []
    for word in text.replace(",", " ").split():
        try:
            out.append(ipaddress.ip_network(word, strict=False))
        except ValueError:
            raise UserError("%s is not a network such as 192.168.1.0/24" % word[:60])
    if len(out) > 100 or any(n.prefixlen < (8 if n.version == 4 else 16) for n in out):
        raise UserError("enter at most 100 networks, and none that is larger than a /8")
    return out


class File(Database):
    file, schema, tables, words = "traffic.db", 1, TABLES, "The file with the traffic"


class Traffic(Receiver):
    name, title, fields, where = "traffic", "Traffic by device", FIELDS, ()
    groups = [("traffic", "Receiver", "Enter the address of this server and the port in your firewall, router or switch, as the collector for NetFlow, IPFIX or sFlow. The reports are sent without encryption and without a proof of who sent them."), ("keep", "What is kept", "")]
    per_minute, high, others = 60000, 2055, "another collector for NetFlow"

    def __init__(self, links, ports):
        self.file, self.guard, self.full, self.grown, self.trimmed = None, threading.RLock(), None, 0, 0
        self.reader, self.mine, self.own, self.told = Reader(), {}, [], {}
        self.fresh()
        super().__init__(links, ports)
        self.own = self._own()

    def fresh(self):
        self.totals, self.uses, self.talks, self.vias, self.flushed = {}, {}, {}, {}, time.time()

    def check(self, s):
        networks(s["own"])
        return super().check(s)

    def _own(self):
        try:
            return networks(self.set["own"])
        except UserError:
            return []

    def save(self, data):
        super().save(data)
        self.own, self.mine = self._own(), {}
        if not self.set["talk"] and self.used():           # turned off: what was kept goes at once
            with self.guard:
                self.talks = {}
                self.db.write(("DELETE FROM talk", ()))

    # --- the file

    def used(self):
        return bool(self.file) or os.path.exists(os.path.join(self.links.data, File.file))

    @property
    def db(self):
        with self.guard:
            if not self.file:
                self.file = File(self.links.data)
                if self.file.note_text:
                    journal.note(self.title, self.file.note_text, "warning")
            return self.file

    def close(self):
        super().close()
        with self.guard:
            self.flush()
            if self.file:
                self.file.close()
                self.file = None

    rest = close

    def forget(self):
        super().forget()
        with self.guard:
            self.fresh()
            if self.file:
                self.file.close()
                self.file = None
            for end in ("", "-journal"):
                if os.path.exists(os.path.join(self.links.data, File.file + end)):
                    os.unlink(os.path.join(self.links.data, File.file + end))

    # --- what arrives

    def inside(self, ip):
        """Is this an address of ours? Remembered, because it is asked for every flow."""
        found = self.mine.get(ip)
        if found is None:
            try:
                a = ipaddress.ip_address(ip)
                found = any(a in n for n in PRIVATE if n.version == a.version) or any(a in n for n in self.own if n.version == a.version)
            except ValueError:
                found = False
            if len(self.mine) > 100000:
                self.mine.clear()
            self.mine[ip] = found
        return found

    def arrived(self, data, source, now, answer=None):
        if self._too_many(source, now) or self.set["known"] and not self._device(source, now):
            return self._ignore()
        try:
            kind, found, sampled = self.reader.read(data, source, now)
        except Strange as e:
            self.seen["strange"] = str(e)
            return self._ignore()
        with self.guard:
            self.seen.update(accepted=self.seen["accepted"] + 1, last=now)
            self.vias[source] = (kind, int(sampled), now)
            self.count(found, source, now)
            if len(self.uses) + len(self.talks) >= BUFFER:
                self.flush()

    def count(self, found, via, now):
        """Add flows up. Traffic between two addresses that are not ours is not counted: it is the same once more, behind the address translation of the firewall."""
        hour, slot, keep = int(now // HOUR) * HOUR, int(now // SLOT) * SLOT, self.set["talk"]
        for a, b, proto, sport, dport, size, _ in found:
            ours, theirs = self.inside(a), self.inside(b)
            if not ours and not theirs:
                continue
            key = (slot, via, "in" if theirs and not ours else "out" if ours and not theirs else "local")
            self.totals[key] = self.totals.get(key, 0) + size
            port = service(proto, sport, dport)
            kind = kind_of(proto, port)
            for ip, peer, mine, way in ((a, b, ours, 1), (b, a, theirs, 0)):
                if not mine:
                    continue
                self.uses.setdefault((hour, via, ip, kind), [0, 0])[way] += size
                if keep:
                    self.talks.setdefault((hour, via, ip, peer, proto, port), [0, 0])[way] += size

    def idle(self, now):
        if (self.uses or self.vias) and not 0 <= now - self.flushed < EVERY:
            self.flush()

    def flush(self):
        """Write what was counted, many counters at once."""
        with self.guard:
            totals, uses, talks, vias = self.totals, self.uses, self.talks, self.vias
            self.fresh()
            if not vias and not uses:
                return
            if shutil.disk_usage(self.links.data).free < SPARE:
                if not self.full:
                    self.full = "The disk of the NetMedic server is almost full, so the traffic is not counted."
                    journal.note(self.title, self.full, "warning")
                return
            self.full = None
            add = " ON CONFLICT DO UPDATE SET down = down + excluded.down, up = up + excluded.up"
            try:
                self.db.write(*[("INSERT INTO via VALUES (?, ?, ?, ?, ?) ON CONFLICT (ip) DO UPDATE SET kind = excluded.kind, sampled = excluded.sampled, last = excluded.last", (ip, k, s, t, t)) for ip, (k, s, t) in vias.items()],
                              *[("INSERT INTO total VALUES (?, ?, ?, ?) ON CONFLICT (start, via, way) DO UPDATE SET bytes = bytes + excluded.bytes", k + (v,)) for k, v in totals.items()],
                              *[("INSERT INTO use VALUES (?, ?, ?, ?, ?, ?)" + add.replace("CONFLICT", "CONFLICT (start, via, ip, kind)"), k + tuple(v)) for k, v in uses.items()],
                              *[("INSERT INTO talk VALUES (?, ?, ?, ?, ?, ?, ?, ?)" + add.replace("CONFLICT", "CONFLICT (start, via, ip, peer, proto, port)"), k + tuple(v)) for k, v in talks.items()])
            except UserError as e:
                self.full = str(e)
                raise
            self.grown += len(uses) + len(talks)
            self.trim(time.time())
            if self.grown >= 50000:
                self.grown = 0
                self.shrink()

    def trim(self, now):
        """When an hour is over: of an address with very many partners only the largest stay one by one, the rest is one sum. Otherwise a single scan of the network would fill the file."""
        hour = int(now // HOUR) * HOUR - HOUR
        if self.trimmed == hour:
            return
        since, self.trimmed = self.trimmed or hour - DAY, hour
        for r in self.db.all("SELECT start, via, ip FROM talk WHERE start > ? AND start <= ? GROUP BY start, via, ip HAVING count(*) > ?", since - 1, hour, PEERS + 1):
            key = (r["start"], r["via"], r["ip"])
            small = self.db.all("SELECT peer, proto, port, down, up FROM talk WHERE start = ? AND via = ? AND ip = ? ORDER BY peer = '', down + up DESC LIMIT -1 OFFSET ?", *key, PEERS)
            self.db.write(("DELETE FROM talk WHERE start = ? AND via = ? AND ip = ? AND (peer, proto, port) NOT IN (SELECT peer, proto, port FROM talk WHERE start = ? AND via = ? AND ip = ? ORDER BY peer = '', down + up DESC LIMIT ?)", key + key + (PEERS,)),
                          ("INSERT INTO talk VALUES (?, ?, ?, '', 0, 0, ?, ?)", key + (sum(x["down"] for x in small), sum(x["up"] for x in small))))

    def shrink(self):
        """Delete the oldest hours until the file is as small as it has to be."""
        most, db = self.set["size"] << 20, self.db
        for _ in range(2000):
            if db.size() <= most:
                return
            for table in ("talk", "use"):
                first, last = (db.one("SELECT %s(start) AS t FROM %s" % (f, table))["t"] for f in ("min", "max"))
                if first is not None and first < last:
                    db.write(("DELETE FROM %s WHERE start < ?" % table, (first + max(HOUR, (last - first) // 20 // HOUR * HOUR),)))
                    break
            else:
                return

    def clean_up(self, links, s, now, born):
        if not self.used():
            return
        old = now - self.set["days"] * DAY
        self.db.write(("DELETE FROM talk WHERE start < ?", (now - min(self.set["talk_days"], self.set["days"]) * DAY,)), ("DELETE FROM use WHERE start < ?", (old,)), ("DELETE FROM total WHERE start < ?", (old,)), ("DELETE FROM via WHERE last < ?", (old,)))
        self.shrink()
        with self.db.lock:
            self.db.db.execute("PRAGMA incremental_vacuum").fetchall()

    # --- what the pages show

    def state(self):
        out = super().state()
        if self.on and not self.error:
            if self.full:
                out.update(status="problem", text="Cannot be written", error=self.full)
            elif self.reader.waiting and not self.reader.templates:
                out.update(text="Waiting for the description of the records, which comes every few minutes")
        return dict(out, info=dict(self.seen, size=self.db.size() if self.used() else 0))

    def names(self, app, now):
        """A function: address -> (name, number of the device or None). It is who has the address now, which may have been another one before."""
        there, clients = addressplan.Taken(app, now), {}
        meraki = app.links.services.get("meraki")
        if meraki and meraki.on and meraki.used():
            for r in meraki.db.all("SELECT ip, name, mac FROM client WHERE ip != '' ORDER BY ifnull(last, 0)"):
                if r["name"] and r["name"] != r["mac"]:
                    clients[r["ip"]] = r["name"]

        points = {addressplan.number(a) for r in app.monitor.store.all("SELECT address, ip FROM device WHERE category = 'access_point'") for a in (r["address"], r["ip"])}
        if meraki and meraki.on:
            points |= {addressplan.number(r["data"].get("ip")) for r in meraki.parts("dev") if r["data"].get("type") == "wireless"}

        def name(ip):
            n = addressplan.number(ip)
            who = sorted(there.who.get(n, {}).values(), key=lambda w: (not w["fresh"], w["id"] is None)) if n is not None else []
            return (who[0]["name"], who[0]["id"]) if who else (clients[ip], None) if ip in clients else (there.own.get(n, ""), None)
        name.points = points - {None}                      # access points: a wireless network can hide all its devices behind one
        return name

    def _largest(self, table, keys, start, where="", values=()):
        """{key: (down, up)} since start. Senders are not added up: for each key, the one that saw the most counts."""
        out = {}
        for r in self.db.all("SELECT %s, via, sum(down) AS down, sum(up) AS up FROM %s WHERE start >= ? %s GROUP BY %s, via" % (keys, table, where, keys), start, *values):
            key, v = tuple(r[k] for k in keys.split(", ")), (r["down"], r["up"])
            if sum(v) > sum(out.get(key, (-1, 0))):
                out[key] = v
        return out

    def _begin(self, app, now, hours, via, may):
        start = int((now - hours * HOUR) // HOUR) * HOUR
        out = {"now": now, "state": self.state(), "start": start, "hours": hours, "via": via, "vias": [], "talk": self.set["talk"], "may": may, "ready": False}
        self.flush()                                       # also makes the file, if something has arrived
        if not self.used():
            return out, None
        name = self.names(app, now)
        for r in self.db.all("SELECT * FROM via ORDER BY last DESC"):
            out["vias"].append({"ip": r["ip"], "name": name(r["ip"])[0] or r["ip"], "kind": r["kind"], "sampled": bool(r["sampled"]), "last": r["last"]})
        begun = self.db.one("SELECT min(start) AS t FROM total WHERE ? = '' OR via = ?", via, via)["t"]
        first = self.db.one("SELECT min(first) AS t FROM via WHERE ? = '' OR ip = ?", via, via)["t"]
        since = start if begun is None else first if first and begun <= first < begun + SLOT else begun    # the sender says it more exactly, as long as it is the same five minutes
        return dict(out, ready=bool(out["vias"]), since=max(start, since)), name

    def _curve(self, rows, start, now, step, keys, via):
        """[[time, bits per second of each key]]: 0 where others had traffic, None where no report came at all, so that nothing is known."""
        found = {int((r["start"] - start) // step): {} for r in self.db.all("SELECT DISTINCT start FROM total WHERE start >= ? AND (? = '' OR via = ?)", start, via, via)}
        for r in rows:
            found.setdefault(int((r["start"] - start) // step), {})[r["k"]] = r["v"]
        return [[start + n * step, *(round(found[n].get(k, 0) * 8 / step) if n in found else None for k in keys)] for n in range(int((now - start) // step) + (now - start < step))]          # the step that is not over yet would look like a fall

    def overview(self, app, now, hours=24, via="", q="", may=False):
        """Which devices use the most, and how it was over time."""
        out, name = self._begin(app, now, hours, via, may)
        if not out["ready"]:
            return dict(out, devices=[], kinds=[], curve=[], sums=[0, 0, 0], total=0)
        where, values = ("AND via = ?", (via,)) if via else ("", ())
        per = {}
        for (ip, kind), v in self._largest("use", "ip, kind", out["start"], where, values).items():
            per.setdefault(ip, {})[kind] = v
        rows, kinds = [], {}
        for ip, ks in per.items():
            n, device = name(ip)
            down, up = sum(v[0] for v in ks.values()), sum(v[1] for v in ks.values())
            if q and q.lower() not in (n + " " + ip).lower():
                continue
            rows.append({"ip": ip, "name": n or ip, "device": device, "point": addressplan.number(ip) in name.points, "down": down, "up": up, "kind": WORDS[max(ks, key=lambda k: sum(ks[k]))]})
            for k, v in ks.items():
                kinds[k] = kinds.get(k, 0) + sum(v)
        rows.sort(key=lambda r: (-r["down"] - r["up"], r["ip"]))
        step = SLOT if hours <= 24 else HOUR if hours <= 168 else 6 * HOUR
        flow = self.db.all("SELECT at AS start, way AS k, max(v) AS v FROM (SELECT (start - ?) / ? * ? + ? AS at, via, way, sum(bytes) AS v FROM total WHERE start >= ? %s GROUP BY at, via, way) GROUP BY at, way" % where, out["start"], step, step, out["start"], out["start"], *values)
        sums = {r["k"]: r["v"] for r in self.db.all("SELECT way AS k, max(v) AS v FROM (SELECT via, way, sum(bytes) AS v FROM total WHERE start >= ? %s GROUP BY via, way) GROUP BY way" % where, out["start"], *values)}
        return dict(out, devices=rows[:ROWS], total=len(rows), kinds=sorted(([WORDS[k], v] for k, v in kinds.items()), key=lambda x: -x[1]), curve=self._curve(flow, out["start"], now, step, ("in", "out", "local"), via), step=step, sums=[sums.get(k, 0) for k in ("in", "out", "local")])

    def one(self, app, now, ip, hours=24, via="", may=False):
        """One address: how much over time, for what, and with whom, if that may be seen."""
        try:
            ip = str(ipaddress.ip_address(ip))
        except ValueError:
            raise UserError("bad request")
        out, name = self._begin(app, now, hours, via, may)
        out.update(ip=ip, name=ip, device=None, inside=self.inside(ip), kinds=[], curve=[], down=0, up=0, peers=None)
        if not out["ready"]:
            return out
        n, out["device"] = name(ip)
        out.update(name=n or ip, point=addressplan.number(ip) in name.points)
        where, values = "AND ip = ?" + (" AND via = ?" if via else ""), (ip,) + ((via,) if via else ())
        ks = self._largest("use", "kind", out["start"], where, values)
        step = HOUR if hours <= 168 else 6 * HOUR
        flow = self.db.all("SELECT at AS start, max(down) AS down, max(up) AS up FROM (SELECT (start - ?) / ? * ? + ? AS at, via, sum(down) AS down, sum(up) AS up FROM use WHERE start >= ? %s GROUP BY at, via) GROUP BY at" % where, out["start"], step, step, out["start"], out["start"], *values)
        curve = self._curve([{"start": r["start"], "k": k, "v": r[k]} for r in flow for k in ("down", "up")], out["start"], now, step, ("down", "up"), via)
        out.update(kinds=sorted(([WORDS[k], *v] for (k,), v in ks.items()), key=lambda x: -x[1] - x[2]), down=sum(v[0] for v in ks.values()), up=sum(v[1] for v in ks.values()), curve=curve, step=step)
        return dict(out, peers=self.peers(name, out["start"], ip, via)) if may and self.set["talk"] else out

    def note(self, who, ip, now):
        """Looking at the connections of somebody's device is itself written down in the access log, once an hour for each address."""
        if not 0 <= now - self.told.get((who, ip), -HOUR) < HOUR:
            if len(self.told) > 5000:
                self.told.clear()
            self.told[(who, ip)] = now
            self.links.audit("data", "Looked at the connections of %s" % ip, who)

    def peers(self, name, start, ip, via):
        """With whom an address was connected. An address that is not ours is looked up from the other side; received and sent are always those of our device."""
        if self.inside(ip):
            other, where = "peer", "AND ip = ?"
        else:
            other, where = "ip", "AND peer = ?"
        found = self._largest("talk", other + ", proto, port", start, where + (" AND via = ?" if via else ""), (ip,) + ((via,) if via else ()))
        rows = sorted(found.items(), key=lambda x: -sum(x[1]))
        out = []
        for (who, proto, port), (down, up) in rows[:ROWS]:
            n, device = name(who) if who else ("Many others, each with little", None)
            out.append({"ip": who, "name": n, "device": device, "inside": bool(who) and self.inside(who), "service": "" if not who else ("%s %d" % (PROTO.get(proto, proto), port) if port else PROTO.get(proto, "Protocol %d" % proto)) + (" (%s)" % NAMES[port] if port in NAMES else ""),
                        "down": down, "up": up})
        return {"rows": out, "total": len(rows)}

    @staticmethod
    def lookup(ips):
        """{address: its name in the DNS}. Only when somebody asks for it: the question goes to the name server of this computer."""
        try:
            ips = list(dict.fromkeys(str(ipaddress.ip_address(x)) for x in ips))[:30]
        except ValueError:
            raise UserError("bad request")
        pool = ThreadPoolExecutor(10)
        jobs = {ip: pool.submit(probe.reverse, ip) for ip in ips}
        wait(jobs.values(), 5)
        pool.shutdown(wait=False)
        return {ip: (j.result() or "") if j.done() and not j.exception() else "" for ip, j in jobs.items()}
