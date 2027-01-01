#!/usr/bin/env python3
"""Simulated SNMP devices for the tests: a switch, a UPS and a storage server that answer versions 1, 2c and 3.

python3 tests/sim_devices.py PORT    starts all of them on 127.0.0.1, on PORT and the two after it, for the browser tests.
What they know is in the documentation under "Compatibility"; the numbers of the objects are those of the published MIBs.
"""
import bisect
import os
import socket
import struct
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from netmedic import snmp  # noqa: E402
from netmedic.ber import ber, ber_int, ber_items  # noqa: E402

KIND = {"i": 2, "s": 4, "o": 6, "ip": 0x40, "c32": 0x41, "g": 0x42, "t": 0x43, "c64": 0x46}
USERS = {"watcher": {"user": "watcher", "auth": "sha256", "auth_password": "sign-in-secret", "priv": "aes", "priv_password": "encrypt-secret"},
         "signed": {"user": "signed", "auth": "sha", "auth_password": "sign-in-secret", "priv": ""},
         "long": {"user": "long", "auth": "sha512", "auth_password": "sign-in-secret", "priv": "aes256", "priv_password": "encrypt-secret"},
         "old": {"user": "old", "auth": "md5", "auth_password": "sign-in-secret", "priv": "aes", "priv_password": "encrypt-secret"}}
IF, IFX = "1.3.6.1.2.1.2.2.1.", "1.3.6.1.2.1.31.1.1.1."


def encode(kind, v):
    v = v() if callable(v) else v
    if kind == "s":
        body = v if isinstance(v, bytes) else str(v).encode()
    elif kind == "o":
        return snmp.ber_oid(v)
    elif kind == "ip":
        body = socket.inet_aton(v)
    elif kind == "i":
        return ber_int(int(v))
    else:
        v = int(v) % (1 << (64 if kind == "c64" else 32))
        body = v.to_bytes(v.bit_length() // 8 + 1, "big")
    return ber(KIND[kind], body)


class Agent:
    """One device on a port of 127.0.0.1. mib: {OID: (kind, value or function)}; it may be changed while it runs."""

    def __init__(self, mib, port=0, community="public", users=USERS, versions=("1", "2c", "3"), engine=b"\x80\x00\x1f\x88\x04sim", singles=False):
        self.mib, self.community, self.users, self.versions, self.engine, self.singles = dict(mib), community, users, versions, engine, singles
        self.boots, self.started, self.silent, self.asked, self.set_seen = 3, time.monotonic() - 1000, False, 0, 0          # set_seen: requests that wanted to change something
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", port))
        self.port = self.sock.getsockname()[1]
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def close(self):
        self.silent = True
        try:
            self.sock.shutdown(socket.SHUT_RDWR)           # wakes the thread that waits; until then the port would stay open
        except OSError:
            pass
        self.sock.close()
        self.thread.join(2)

    def _run(self):
        while True:
            try:
                data, who = self.sock.recvfrom(65535)
            except OSError:
                return
            try:
                out = None if self.silent else self.answer(data)
            except (ValueError, IndexError):
                continue
            if out:
                try:
                    self.sock.sendto(out, who)
                except OSError:
                    return

    def answer(self, data):
        self.asked += 1
        m = snmp.read_message(data)
        if m["version"] != 3:
            if {0: "1", 1: "2c"}[m["version"]] not in self.versions or m["community"] != self.community.encode():
                return None
            return ber(0x30, ber_int(m["version"]) + ber(4, m["community"]) + self.reply(*m["pdu"], first=m["version"] == 0))
        if "3" not in self.versions:
            return None
        clock, user = int(time.monotonic() - self.started), self.users.get(m["user"].decode())

        def report(n, access=None, keys=(None, None)):
            pdu = ber(snmp.REPORT, ber_int(0) + ber_int(0) + ber_int(0) + ber(0x30, ber(0x30, snmp.ber_oid(snmp.USM + "%d.0" % n) + encode("c32", 1))))
            return snmp.message3(m["id"], access or {"user": m["user"].decode()}, keys, self.engine, self.boots, clock, pdu, False)
        if m["engine"] != self.engine:
            return report(4)
        if not user:
            return report(3)
        keys = snmp.keys_of(user, self.engine)
        if (m["flags"] & 1, bool(m["flags"] & 2)) != (1, bool(user["priv"])):
            return report(1)
        if not snmp.signed(data, m, user["auth"], keys[0]):
            return report(5)
        if m["boots"] != self.boots or abs(m["time"] - clock) > snmp.WINDOW:
            return report(2, dict(user, priv=""), (keys[0], None))
        try:
            _, _, pdu = snmp.opened(m, keys[1])
        except (ValueError, IndexError):
            return report(6)
        return snmp.message3(m["id"], user, keys, self.engine, self.boots, clock, self.reply(*pdu), False)

    def reply(self, tag, body, first=False):
        rid, a, b, binds = list(ber_items(body))[:4]
        whole = lambda x: int.from_bytes(x[1], "big")
        wanted = [snmp.oid_text(list(ber_items(vb))[0][1]) for _, vb in ber_items(binds[1])]
        out, done = [], lambda rows, error=0, index=0: ber(snmp.RESPONSE, ber(2, rid[1]) + ber_int(error) + ber_int(index) + ber(0x30, b"".join(ber(0x30, snmp.ber_oid(o) + v) for o, v in rows)))
        table = sorted((tuple(map(int, o.split("."))), o) for o in list(self.mib))
        after = lambda oid: (lambda n: table[n][1] if n < len(table) else None)(bisect.bisect_right(table, (tuple(map(int, oid.split("."))), "~")))
        if tag == snmp.GET:
            for n, o in enumerate(wanted):
                if o not in self.mib and first:
                    return done([(w, b"\x05\x00") for w in wanted], 2, n + 1)
                out.append((o, encode(*self.mib[o]) if o in self.mib else b"\x80\x00"))
        elif tag == snmp.NEXT:
            for n, o in enumerate(wanted):
                x = after(o)
                if not x and first:
                    return done([(w, b"\x05\x00") for w in wanted], 2, n + 1)
                out.append((x, encode(*self.mib[x])) if x else (o, b"\x82\x00"))
        elif tag == snmp.BULK:
            if self.singles and len(wanted) > 1:           # some devices answer only the first column
                wanted = wanted[:1]
            for _ in range(min(whole(b), 60)):
                row = []
                for n, o in enumerate(wanted):
                    x = after(o)
                    row.append((x, encode(*self.mib[x])) if x else (o, b"\x82\x00"))
                    wanted[n] = x or o
                out += row
        else:
            self.set_seen += 1
            return done([], 5, 1)
        return done(out)

    def trap(self, port, oid, values=(), version="2c", community=None, user="watcher", enterprise=None, inform=False):
        """Send a trap to a port of 127.0.0.1. values: [(OID, kind, value)]."""
        up, binds = int((time.monotonic() - self.started) * 100), b"".join(ber(0x30, snmp.ber_oid(o) + encode(k, v)) for o, k, v in values)
        community = (community or self.community).encode()
        if version == "1":
            generic = int(oid.rsplit(".", 1)[1]) - 1 if oid.startswith(snmp.TRAPS) else 6
            head = snmp.ber_oid(enterprise or oid.rsplit(".0.", 1)[0] if generic == 6 else "1.3.6.1.4.1.8072") + encode("ip", "127.0.0.1") + ber_int(generic) + ber_int(int(oid.rsplit(".", 1)[1]) if generic == 6 else 0) + encode("t", up)
            data = ber(0x30, ber_int(0) + ber(4, community) + ber(snmp.TRAP1, head + ber(0x30, binds)))
        else:
            binds = ber(0x30, snmp.ber_oid("1.3.6.1.2.1.1.3.0") + encode("t", up)) + ber(0x30, snmp.ber_oid("1.3.6.1.6.3.1.1.4.1.0") + snmp.ber_oid(oid)) + binds
            pdu = ber(snmp.INFORM if inform else snmp.TRAP2, ber_int(4711) + ber_int(0) + ber_int(0) + ber(0x30, binds))
            if version == "3":
                access = self.users[user]
                data = snmp.message3(99, access, snmp.keys_of(access, self.engine), self.engine, self.boots, int(time.monotonic() - self.started), pdu, False)
            else:
                data = ber(0x30, ber_int(1) + ber(4, community) + pdu)
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.settimeout(2)
            s.sendto(data, ("127.0.0.1", port))
            return s.recv(65535) if inform else None
        finally:
            s.close()


def system(name, descr, oid, seconds, location="", started=None):
    started = started or [time.time() - seconds]
    base = "1.3.6.1.2.1.1."
    return {base + "1.0": ("s", descr), base + "2.0": ("o", oid), base + "3.0": ("t", lambda: (time.time() - started[0]) * 100), base + "4.0": ("s", "it@example.com"), base + "5.0": ("s", name), base + "6.0": ("s", location)}, started


class Switch:
    """A switch whose ports can be plugged and unplugged. Traffic grows with the time; `rate` is in bytes per second."""

    def __init__(self, ports=24, uplinks=2, name="sw-office-1", port=0, vendor="9", start=10101, **more):
        self.rows, self.t0 = {}, time.time()
        mib, self.started = system(name, "Simulated switch, 24 ports, software 7.4.2", "1.3.6.1.4.1.%s.1.1208" % vendor, 12 * 86400, "Main office, rack 1")
        self.agent = Agent(mib, port, **more)
        put = self.agent.mib
        for n in range(1, ports + uplinks + 1):
            up = n > ports
            key = start + n - 1
            r = self.rows[n] = {"index": key, "oper": 1 if n <= 14 or n == ports + 1 else 2, "admin": 1, "speed": 10000 if up else 1000, "rate_in": 1500 * n, "rate_out": 4000 * n, "in": 5 * 10 ** 11 if up else n * 10 ** 8, "out": 7 * 10 ** 11 if up else n * 10 ** 8,
                                "in_errors": 0, "out_errors": 0, "in_discards": 0, "out_discards": 0, "duplex": 3, "change": 100.0 * n, "alias": "Uplink to core" if up else {1: "Reception", 2: "Printer 2nd floor", 3: "Meeting room"}.get(n, ""), "vlan": 10 if n < 9 else 20, "watts": 0, "poe": 2}
            label = "%s1/0/%d" % ("GigabitEthernet", n) if not up else "TenGigabitEthernet1/1/%d" % (n - ports)
            short = label.replace("TenGigabitEthernet", "Te").replace("GigabitEthernet", "Gi")
            look = lambda field, r=r: lambda: r[field]
            count = lambda field, rate, r=r: lambda: r[field] + (r[rate] * (time.time() - self.t0) if r["oper"] == 1 else 0)
            put.update({IF + "1.%d" % key: ("i", key), IF + "2.%d" % key: ("s", label), IF + "3.%d" % key: ("i", 6), IF + "4.%d" % key: ("i", 1500), IF + "5.%d" % key: ("g", lambda r=r: min(r["speed"] * 10 ** 6, 2 ** 32 - 1) if r["oper"] == 1 else 0),
                        IF + "6.%d" % key: ("s", bytes([0, 0x1b, 0x54, 0, 1, n])), IF + "7.%d" % key: ("i", look("admin")), IF + "8.%d" % key: ("i", look("oper")), IF + "9.%d" % key: ("t", lambda r=r: r["change"] * 100),
                        IF + "10.%d" % key: ("c32", count("in", "rate_in")), IF + "13.%d" % key: ("c32", look("in_discards")), IF + "14.%d" % key: ("c32", look("in_errors")), IF + "16.%d" % key: ("c32", count("out", "rate_out")),
                        IF + "19.%d" % key: ("c32", look("out_discards")), IF + "20.%d" % key: ("c32", look("out_errors")), IFX + "1.%d" % key: ("s", short), IFX + "6.%d" % key: ("c64", count("in", "rate_in")), IFX + "10.%d" % key: ("c64", count("out", "rate_out")),
                        IFX + "15.%d" % key: ("g", lambda r=r: r["speed"] if r["oper"] == 1 else 0), IFX + "18.%d" % key: ("s", look("alias")), IFX + "19.%d" % key: ("t", 0), "1.3.6.1.2.1.10.7.2.1.19.%d" % key: ("i", lambda r=r: r["duplex"] if r["oper"] == 1 else 1),
                        "1.3.6.1.2.1.17.1.4.1.2.%d" % n: ("i", key), "1.3.6.1.2.1.17.7.1.4.5.1.1.%d" % n: ("g", look("vlan"))})
            if not up:
                put.update({"1.3.6.1.2.1.105.1.1.1.3.1.%d" % n: ("i", 1), "1.3.6.1.2.1.105.1.1.1.6.1.%d" % n: ("i", look("poe")), "1.3.6.1.2.1.105.1.1.1.10.1.%d" % n: ("i", 4), "1.3.6.1.4.1.9.9.402.1.2.1.9.1.%d" % n: ("g", lambda r=r: r["watts"] * 1000)})
        for n, watts in ((2, 4), (3, 12), (5, 7)):
            self.rows[n].update(poe=3, watts=watts)
        for key, name_, type_ in ((1, "Vlan1", 53), (5000, "Port-channel1", 161)):
            put.update({IF + "1.%d" % key: ("i", key), IF + "2.%d" % key: ("s", name_), IF + "3.%d" % key: ("i", type_), IF + "7.%d" % key: ("i", 1), IF + "8.%d" % key: ("i", 1), IFX + "1.%d" % key: ("s", name_)})
        put.update({"1.3.6.1.2.1.105.1.3.1.1.2.1": ("g", 370), "1.3.6.1.2.1.105.1.3.1.1.3.1": ("i", 1), "1.3.6.1.2.1.105.1.3.1.1.4.1": ("g", lambda: sum(r["watts"] for r in self.rows.values())),
                    "1.3.6.1.2.1.17.7.1.4.3.1.1.10": ("s", "Office"), "1.3.6.1.2.1.17.7.1.4.3.1.1.20": ("s", "Voice")})
        bits = lambda f: bytes(sum(0x80 >> i for i in range(8) if f(8 * b + i + 1)) for b in range((ports + uplinks + 7) // 8))
        for vlan in (10, 20):
            put["1.3.6.1.2.1.17.7.1.4.3.1.2.%d" % vlan] = ("s", lambda v=vlan: bits(lambda n: n > ports or n in self.rows and self.rows[n]["vlan"] == v))
            put["1.3.6.1.2.1.17.7.1.4.3.1.4.%d" % vlan] = ("s", lambda v=vlan: bits(lambda n: n in self.rows and self.rows[n]["vlan"] == v))
        self.neighbour(ports + 1, "core-1", "Te1/0/1", b"\x28\x00", "Core switch")          # bridge and router
        for n, mac in ((1, "02000000aa01"), (2, "02000000aa02"), (5, "02000000aa05")):
            self.learned(mac, n)
        for n in range(30):
            self.learned("02000000bb%02x" % n, ports + 1)
        ent = "1.3.6.1.2.1.47.1.1.1.1."
        put.update({ent + "5.1": ("i", 3), ent + "7.1": ("s", "Switch 1"), ent + "2.1": ("s", "24 port switch"), ent + "9.1": ("s", "16.12.4"), ent + "10.1": ("s", "17.9.4a"), ent + "11.1": ("s", "SIM1234ABCD"), ent + "12.1": ("s", "Cisco"), ent + "13.1": ("s", "SIM-9200-24P")})
        env = "1.3.6.1.4.1.9.9.13.1."
        self.temperature, self.fan, self.supply = [41, 1], [1], [1]
        put.update({env + "3.1.2.1": ("s", "Switch 1, inlet"), env + "3.1.3.1": ("g", lambda: self.temperature[0]), env + "3.1.4.1": ("i", 65), env + "3.1.6.1": ("i", lambda: self.temperature[1]), env + "4.1.2.1": ("s", "Switch 1, fan 1"), env + "4.1.3.1": ("i", lambda: self.fan[0]),
                    env + "5.1.2.1": ("s", "Switch 1, power supply A"), env + "5.1.3.1": ("i", lambda: self.supply[0]), "1.3.6.1.4.1.9.9.109.1.1.1.1.8.1": ("g", 17), "1.3.6.1.4.1.9.9.48.1.1.1.2.1": ("s", "Processor"), "1.3.6.1.4.1.9.9.48.1.1.1.5.1": ("g", 300 * 10 ** 6), "1.3.6.1.4.1.9.9.48.1.1.1.6.1": ("g", 500 * 10 ** 6)})

    def neighbour(self, n, name, port, caps=b"\x20\x00", descr=""):
        base, key = "1.0.8802.1.1.2.1.4.1.1.", "0.%d.1" % n
        self.agent.mib.update({base + "4." + key: ("i", 4), base + "5." + key: ("s", bytes([2, 0, 0, 0, 0xcc, n])), base + "6." + key: ("i", 5), base + "7." + key: ("s", port), base + "8." + key: ("s", port), base + "9." + key: ("s", name), base + "10." + key: ("s", descr), base + "12." + key: ("s", caps),
                               "1.0.8802.1.1.2.1.3.7.1.2.%d" % n: ("i", 5), "1.0.8802.1.1.2.1.3.7.1.3.%d" % n: ("s", self.agent.mib[IFX + "1.%d" % self.rows[n]["index"]][1])})

    def learned(self, mac, n, vlan=10):
        self.agent.mib["1.3.6.1.2.1.17.7.1.2.2.1.2.%d.%s" % (vlan, ".".join(str(x) for x in bytes.fromhex(mac)))] = ("i", n)

    def plug(self, n, on):
        """Plug a cable in, or pull it out."""
        r = self.rows[n]
        gone = time.time() - self.t0
        if r["oper"] == 1 and not on:
            r["in"], r["out"] = r["in"] + r["rate_in"] * gone, r["out"] + r["rate_out"] * gone
        elif on and r["oper"] != 1:
            r["in"], r["out"] = r["in"] - r["rate_in"] * gone, r["out"] - r["rate_out"] * gone
        r["oper"], r["change"] = 1 if on else 2, time.time() - self.started[0]

    def restart(self):
        """All counters begin anew, as after a loss of power."""
        self.started[0] = self.t0 = time.time() - 5
        self.agent.boots += 1
        self.agent.started = time.monotonic() - 5
        for r in self.rows.values():
            r.update({"in": 0, "out": 0, "in_errors": 0, "out_errors": 0, "in_discards": 0, "out_discards": 0, "change": 1})


class Ups:
    """A UPS of APC: PowerNet-MIB."""

    def __init__(self, port=0, **more):
        mib, _ = system("ups-rack-1", "APC Web/SNMP Management Card", "1.3.6.1.4.1.318.1.3.27", 90 * 86400, "Main office, rack 1")
        self.output, self.battery, self.charge, self.minutes, self.replace = 2, 2, 100, 42, 1
        b = "1.3.6.1.4.1.318.1.1.1."
        mib.update({b + "1.1.1.0": ("s", "Smart-UPS 1500"), b + "1.2.1.0": ("s", "UPS 09.8"), b + "1.2.3.0": ("s", "AS0123456789"), b + "2.1.1.0": ("i", lambda: self.battery), b + "2.2.1.0": ("g", lambda: self.charge), b + "2.2.2.0": ("g", 27),
                    b + "2.2.3.0": ("t", lambda: self.minutes * 6000), b + "2.2.4.0": ("i", lambda: self.replace), b + "3.2.1.0": ("g", 231), b + "4.1.1.0": ("i", lambda: self.output), b + "4.2.3.0": ("g", 38)})
        self.agent = Agent(mib, port, **more)


class Printer:
    """A color printer: Printer-MIB."""

    def __init__(self, port=0, **more):
        mib, _ = system("printer-2nd-floor", "Example Printer X200", "1.3.6.1.4.1.11.2.3.9.1", 20 * 86400, "Main office, floor 2")
        a, b = "1.3.6.1.2.1.43.11.1.1.", "1.3.6.1.2.1.43.8.2.1."
        self.levels, self.paper = [4200, 300, -3, 60, 55], [0, 250, -3]          # black, cyan (5%), yellow, drum in percent, used toner: room left
        for n, (name, kind, unit, most) in enumerate((("Black Toner\x00", 3, 13, 10000), ("Cyan Toner", 3, 13, 6000), ("Yellow Toner", 3, 13, -2), ("Drum Unit", 3, 19, -2), ("Waste Toner Box", 4, 19, 100)), 1):
            mib.update({a + "4.1.%d" % n: ("i", kind), a + "6.1.%d" % n: ("s", name), a + "7.1.%d" % n: ("i", unit), a + "8.1.%d" % n: ("i", most), a + "9.1.%d" % n: ("i", lambda n=n: self.levels[n - 1])})
        for n, (name, kind, most) in enumerate((("Single sheets", 5, 50), ("Tray 2", 3, 500), ("Tray 3", 3, 500)), 1):
            mib.update({b + "2.1.%d" % n: ("i", kind), b + "8.1.%d" % n: ("i", 8), b + "9.1.%d" % n: ("i", most), b + "10.1.%d" % n: ("i", lambda n=n: self.paper[n - 1]), b + "13.1.%d" % n: ("s", name)})
        self.agent = Agent(mib, port, **more)


class Storage:
    """A storage server of Synology. It calls itself a Linux machine, as the real ones do."""

    def __init__(self, port=0, **more):
        mib, _ = system("nas-1", "Linux nas-1 4.4.302+", "1.3.6.1.4.1.8072.3.2.10", 30 * 86400)
        b, host = "1.3.6.1.4.1.6574.", "1.3.6.1.2.1.25."
        self.raid, self.disk = 1, 1
        mib.update({b + "1.1.0": ("i", 1), b + "1.2.0": ("i", 39), b + "1.3.0": ("i", 1), b + "1.4.1.0": ("i", 1), b + "1.4.2.0": ("i", 1), b + "1.5.1.0": ("s", "DS923+"), b + "1.5.2.0": ("s", "2340SIM000001"), b + "1.5.3.0": ("s", "DSM 7.2-64570"),
                    b + "2.1.1.2.0": ("s", "Disk 1"), b + "2.1.1.5.0": ("i", lambda: self.disk), b + "2.1.1.6.0": ("i", 34), b + "3.1.1.2.0": ("s", "Volume 1"), b + "3.1.1.3.0": ("i", lambda: self.raid),
                    host + "3.3.1.2.1": ("i", 12), host + "3.3.1.2.2": ("i", 20), host + "2.3.1.2.1": ("o", host + "2.1.2"), host + "2.3.1.3.1": ("s", "Physical memory"), host + "2.3.1.4.1": ("i", 1024), host + "2.3.1.5.1": ("i", 4000000), host + "2.3.1.6.1": ("i", 3000000),
                    host + "2.3.1.2.6": ("o", host + "2.1.1"), host + "2.3.1.3.6": ("s", "Memory buffers"), host + "2.3.1.4.6": ("i", 1024), host + "2.3.1.6.6": ("i", 200000), host + "2.3.1.2.7": ("o", host + "2.1.1"), host + "2.3.1.3.7": ("s", "Cached memory"), host + "2.3.1.4.7": ("i", 1024), host + "2.3.1.6.7": ("i", 1400000),
                    IF + "1.1": ("i", 1), IF + "2.1": ("s", "eth0"), IF + "3.1": ("i", 6), IF + "7.1": ("i", 1), IF + "8.1": ("i", 1), IFX + "1.1": ("s", "eth0"), IFX + "6.1": ("c64", 10 ** 12), IFX + "10.1": ("c64", 10 ** 12), IFX + "15.1": ("g", 1000)})
        self.agent = Agent(mib, port, **more)


if __name__ == "__main__":
    first = int(sys.argv[1]) if len(sys.argv) > 1 else 16100
    switch, ups, nas = Switch(port=first), Ups(port=first + 1), Storage(port=first + 2)
    print("switch 127.0.0.1:%d, UPS :%d, storage :%d" % (first, first + 1, first + 2), flush=True)
    end = time.time() + float(sys.argv[2]) if len(sys.argv) > 2 else None
    while not end or time.time() < end:                    # commands for the tests: "plug 3 0", "errors 5 400", "battery"
        time.sleep(1)
        path = os.environ.get("SIM_COMMANDS")
        if path and os.path.exists(path):
            with open(path) as f:
                lines = f.read().split("\n")
            os.unlink(path)
            for words in (x.split() for x in lines if x.strip()):
                if words[0] == "plug":
                    switch.plug(int(words[1]), words[2] == "1")
                elif words[0] == "errors":
                    switch.rows[int(words[1])]["in_errors"] += int(words[2])
                elif words[0] == "battery":
                    ups.output, ups.charge, ups.minutes = 3, 64, 17
                elif words[0] == "trap":
                    switch.agent.trap(int(words[1]), snmp.TRAPS + "3", [(IF + "1.10103", "i", 10103)])
