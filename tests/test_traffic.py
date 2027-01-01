#!/usr/bin/env python3
"""The reports about traffic (NetFlow, IPFIX, sFlow): reading them, counting, and who may see what. Everything is invented."""
import os
import random
import socket
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim_flows as sim  # noqa: E402
from netmedic import devices, flows, linkroutes, permissions, traffic, web  # noqa: E402
from netmedic.core import UserError  # noqa: E402
from test_virtpages import Call, Forbidden  # noqa: E402

PC, TV, SERVER, OUT, FAR = "192.168.50.10", "192.168.50.20", "192.168.50.2", "203.0.113.80", "198.51.100.25"
WEB = (OUT, PC, 6, 443, 51000, 9000, 9)
ASK = (PC, OUT, 6, 51000, 443, 1000, 5)
ADMIN = permissions.person("Ada", "administrator")


class Reading(unittest.TestCase):
    def read(self, data, r=None):
        return (r or flows.Reader()).read(data, "192.0.2.1", 1000.0)

    def test_every_kind(self):
        both = [WEB, ASK]
        for data, kind in ((sim.five(both), "NetFlow 5"), (sim.nine(both), "NetFlow 9"), (sim.ipfix(both), "IPFIX"), (sim.ipfix(both, text=b"name"), "IPFIX"), (sim.ipfix(both, text=b"x" * 300), "IPFIX")):
            self.assertEqual(self.read(data), (kind, both, False))
        for more in ({}, {"vlan": 20}, {"wide": True}, {"plain": True}):
            kind, got, sampled = self.read(sim.sflow(both, rate=10, **more))
            self.assertEqual((kind, sampled, got), ("sFlow 5", True, [WEB[:5] + (90000, 10), ASK[:5] + (10000, 10)]), more)

    def test_the_newer_addresses(self):
        f = ("2001:db8::1", "fd00::5", 17, 443, 50000, 700, 1)
        self.assertEqual(self.read(sim.nine([f], six=True))[1], [f])
        self.assertEqual(self.read(sim.sflow([f], rate=1))[1], [f])

    def test_templates(self):
        r = flows.Reader()
        self.assertEqual(self.read(sim.nine([WEB], template=False), r)[1], [])
        self.assertEqual(r.waiting, 1)
        self.read(sim.nine([]), r)
        self.assertEqual(self.read(sim.nine([WEB], template=False), r)[1], [WEB])
        self.assertEqual(self.read(sim.nine([WEB], template=False, domain=2), r)[1], [], "each part of a sender has its own")
        self.assertEqual(r.read(sim.nine([WEB], template=False), "192.0.2.77", 1000.0)[1], [], "and so has each sender")
        self.assertEqual(r.read(sim.nine([WEB], template=False), "192.0.2.1", 1000.0 + flows.KEPT + 1)[1], [], "an old one is not used any more")

    def test_samples_are_multiplied(self):
        self.assertEqual(self.read(sim.five([WEB], rate=100))[1:], ([WEB[:5] + (900000, 900)], True))
        r = flows.Reader()
        self.assertEqual(self.read(sim.nine([WEB], rate=100), r)[1:], ([WEB[:5] + (900000, 900)], True))
        self.assertEqual(self.read(sim.nine([WEB]), r)[1][0][5], 900000, "it was said once and stays")

    def test_nothing_twice(self):
        r = flows.Reader()
        self.assertEqual(self.read(sim.nine([WEB], way=1), r)[1], [WEB], "a sender that only counts what goes out")
        self.assertEqual(self.read(sim.nine([WEB], way=0), r)[1], [WEB])
        self.assertEqual(self.read(sim.nine([WEB], way=1), r)[1], [], "the same once more on its way out")

    def test_the_way_back(self):
        self.assertEqual(self.read(sim.ipfix([ASK], back=7777))[1], [ASK, (OUT, PC, 6, 443, 51000, 7777, 0)])

    def test_anything_may_come(self):
        rnd, good = random.Random(4), [sim.five([WEB] * 9), sim.nine([WEB] * 9, rate=5), sim.ipfix([WEB] * 5, back=5, text=b"abc"), sim.sflow([WEB] * 5), sim.sflow([WEB] * 3, wide=True, vlan=3)]
        r, start = flows.Reader(), time.perf_counter()
        for n in range(6000):
            d = bytearray(good[n % 5])
            for _ in range(rnd.randrange(1, 9)):
                d[rnd.randrange(len(d))] = rnd.choice((0, 255, rnd.randrange(256)))
            try:
                for f in r.read(bytes(d[:rnd.randrange(len(d) + 1)] if n % 3 == 0 else d), "192.0.2.1", 1000.0)[1]:
                    self.assertTrue(f[5] >= 0 and len(f) == 7)
            except flows.Strange:
                pass
        for d in (b"", b"\0", b"\0\x09", b"GET / HTTP/1.1", b"\0\0\0\5" + b"\xff" * 60, b"\0\x0a\xff\xff" + b"\0" * 1400, b"\xff" * 65000):
            try:
                r.read(d, "192.0.2.1", 1000.0)
            except flows.Strange:
                pass
        self.assertLess(time.perf_counter() - start, 20)
        for n in range(flows.TEMPLATES + 50):
            r.read(sim.nine([], domain=n), "192.0.2.1", 1000.0 + n)
        self.assertLessEqual(len(r.templates), flows.TEMPLATES)


class Counting(unittest.TestCase):
    def setUp(self):
        import tempfile
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        p = mock.patch.dict(os.environ, {"NETMEDIC_DATA": d.name})
        p.start()
        self.addCleanup(p.stop)
        self.app = web.App("local-test-only", d.name)
        self.addCleanup(self.app.links.close)
        self.store, self.links, self.x = self.app.monitor.store, self.app.links, self.app.links.traffic
        self.now = time.time() // 3600 * 3600 + 1800
        for name, address in (("Firewall", "192.0.2.1"), ("Switch", "192.0.2.2"), ("Reception PC", PC)):
            devices.save(self.store, {"name": name, "category": "server", "address": address})

    def send(self, *found, via="192.0.2.1", ago=0):
        self.x.arrived(sim.nine(list(found)), via, self.now - ago)

    def ask(self, rest="", who=ADMIN, **query):
        return linkroutes._traffic(Call(self.app, who, rest, query, None, self.now), rest)

    def rows(self, **query):
        return {r["ip"]: (r["down"], r["up"]) for r in self.ask(**query)["devices"]}

    def test_off_by_default(self):
        self.assertFalse(self.x.on)
        self.assertFalse(self.ask()["ready"])
        self.assertFalse(os.path.exists(os.path.join(self.links.data, "traffic.db")), "nothing is made by looking")

    def test_over_the_network(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.x.save({"on": True, "listen": "127.0.0.1", "port": port, "known": False})
        self.assertEqual(self.x.state()["status"], "healthy")
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as out:
            for _ in range(50):
                out.sendto(sim.five([WEB, ASK]), ("127.0.0.1", port))
            out.sendto(b"nonsense", ("127.0.0.1", port))
        for _ in range(100):
            if self.x.seen["accepted"] == 50 and self.x.seen["ignored"]:
                break
            time.sleep(0.05)
        self.now = time.time()
        self.assertEqual(self.rows(), {PC: (450000, 50000)})
        self.assertIn("neither", self.x.state()["info"]["strange"])
        self.x.save({"on": False})
        self.assertEqual(self.rows(), {PC: (450000, 50000)}, "what is there stays")

    def test_amounts(self):
        self.send(WEB, ASK, (SERVER, TV, 6, 445, 50001, 5000, 5), (OUT, FAR, 6, 443, 50000, 10 ** 9, 1))
        self.assertEqual(self.rows(), {PC: (9000, 1000), TV: (5000, 0), SERVER: (0, 5000)}, "what is between two outside addresses does not count")
        d = self.ask()
        self.assertEqual(d["sums"], [9000, 1000, 5000])
        self.assertEqual(dict(d["kinds"]), {"Web": 10000, "Shared files": 10000})
        top = d["devices"][0]
        self.assertEqual((top["name"], top["ip"], top["kind"], bool(top["device"])), ("Reception PC", PC, "Web", True))
        self.assertEqual(sum(p[1] or 0 for p in d["curve"]), 0, "the five minutes that are not over yet are not drawn")
        self.now += 300
        self.assertEqual(sum(p[1] or 0 for p in self.ask()["curve"]) * 300 / 8, 9000)
        self.now -= 300
        self.assertEqual(len(self.ask(q="reception")["devices"]), 1)
        self.send(WEB, ago=3 * 3600)
        self.assertEqual(self.rows()[PC], (18000, 1000))
        self.assertEqual(self.rows(hours=1)[PC], (9000, 1000))

    def test_nothing_known_is_not_zero(self):
        self.send(WEB, ago=7200)
        self.send((OUT, TV, 6, 443, 50000, 70, 1), ago=600)
        d, one = self.ask(hours=6), self.ask("/one", ip=PC, hours=6)
        known = {p[0]: p[1:] for p in d["curve"] if p[1] is not None}
        self.assertEqual(sorted(known), [self.now - 7200, self.now - 600], "only these five minutes had a report")
        self.assertEqual(known[self.now - 7200], [240, 0, 0])
        self.assertEqual(d["since"], self.now - 7200)
        hours = {p[0]: p[1:] for p in one["curve"]}
        self.assertEqual(hours[self.now - 1800 - 7200], [20, 0])
        self.assertEqual(hours[self.now - 1800 - 3600], [None, None])
        self.assertIsNone(one["curve"][0][1])
        self.assertTrue(all(p[1] is None for p in self.ask(hours=6, via="192.0.2.2")["curve"]), "the other sender has reported nothing")
        self.assertEqual(self.ask(hours=1)["since"], self.ask(hours=1)["start"])

    def test_access_points_are_marked(self):
        devices.save(self.store, {"name": "Access point 1", "category": "access_point", "address": TV})
        self.send(WEB, (OUT, TV, 6, 443, 50000, 70, 1))
        self.assertEqual({r["ip"]: r["point"] for r in self.ask()["devices"]}, {PC: False, TV: True})
        self.assertEqual([self.ask("/one", ip=i)["point"] for i in (PC, TV, OUT)], [False, True, False])

    def test_two_senders_are_not_added_up(self):
        self.send(WEB)
        self.send(WEB, WEB, via="192.0.2.2")
        self.send((OUT, TV, 6, 443, 50000, 70, 1), via="192.0.2.1")
        self.assertEqual(self.rows(), {PC: (18000, 0), TV: (70, 0)})
        self.assertEqual(self.rows(via="192.0.2.1"), {PC: (9000, 0), TV: (70, 0)})
        self.assertEqual([v["name"] for v in self.ask()["vias"]], ["Firewall", "Switch"])
        self.assertEqual(self.ask("/one", ip=PC)["peers"]["rows"][0]["down"], 18000)

    def test_with_whom(self):
        self.send(WEB, ASK, (SERVER, PC, 6, 445, 50001, 5000, 5), (PC, OUT, 1, 0, 0, 84, 1))
        d = self.ask("/one", ip=PC)
        self.assertEqual([(r["ip"], r["service"], r["down"], r["up"], r["inside"]) for r in d["peers"]["rows"]], [(OUT, "TCP 443 (HTTPS)", 9000, 1000, False), (SERVER, "TCP 445 (SMB)", 5000, 0, True), (OUT, "ICMP", 0, 84, False)])
        self.assertEqual((d["down"], d["up"]), (14000, 1084))
        other = self.ask("/one", ip=OUT)
        self.assertFalse(other["inside"])
        self.assertEqual([(r["name"], r["down"], r["up"]) for r in other["peers"]["rows"]], [("Reception PC", 9000, 1000), ("Reception PC", 0, 84)])
        self.assertRaises(UserError, self.ask, "/one", ip="1; DROP TABLE talk")

    def test_who_may_see_it(self):
        self.send(WEB, ASK)
        tech, plain = permissions.person("Tina", "technician"), permissions.person("Paul", "standard")
        self.assertEqual(self.rows(who=tech), {PC: (9000, 1000)})
        d = self.ask("/one", tech, ip=PC)
        self.assertIsNone(d["peers"])
        self.assertNotIn(OUT, str(d))
        self.assertRaises(Forbidden, self.ask, "/names", tech, ips=OUT)
        for rest in ("", "/one", "/names"):
            self.assertRaises(Forbidden, self.ask, rest, plain, ip=PC)
        self.assertIn("conversations", permissions.EVERYWHERE)

    def test_looking_is_written_down(self):
        self.send(WEB)
        with mock.patch.object(self.links, "audit") as audit:
            self.ask("/one", ip=PC)
            self.ask("/one", ip=PC)
            self.assertEqual(audit.call_count, 1)
            self.assertIn(PC, audit.call_args[0][1])
            self.assertEqual(audit.call_args[0][2], "Ada")

    def test_connections_can_be_turned_off(self):
        self.send(WEB)
        self.assertTrue(self.ask("/one", ip=PC)["peers"]["rows"])
        self.x.save({"talk": False})
        self.assertEqual(self.x.db.one("SELECT count(*) AS n FROM talk")["n"], 0, "what was kept is gone at once")
        self.send(WEB)
        self.assertIsNone(self.ask("/one", ip=PC)["peers"])
        self.assertEqual(self.rows()[PC], (18000, 0))

    def test_only_known_senders(self):
        self.send(WEB, via="192.0.2.99")
        self.assertEqual(self.x.seen["ignored"], 1)
        self.x.save({"known": False})
        self.send(WEB, via="192.0.2.99")
        self.assertEqual(self.rows(), {PC: (9000, 0)})

    def test_networks_of_ours(self):
        self.x.save({"own": "203.0.113.0/24, 198.51.100.0/24"})
        self.send((FAR, OUT, 6, 50000, 25, 400, 1))
        self.assertEqual(self.rows(), {FAR: (0, 400), OUT: (400, 0)})
        for bad in ("office", "0.0.0.0/0", "192.168.50.0/33"):
            self.assertRaises(UserError, self.x.save, {"own": bad})

    def test_a_scan_does_not_fill_the_file(self):
        self.x.trimmed = 0
        many = [(PC, "10.%d.%d.%d" % (n // 60000, n // 250 % 250, n % 250), 6, 40000, 9000 + n % 50, 60 + n, 1) for n in range(1200)]
        for n in range(0, 1200, 30):
            self.send(*many[n:n + 30], ago=3600)
        self.x.flush()
        self.x.trimmed = 0
        self.x.trim(self.now)
        self.assertEqual(self.x.db.one("SELECT count(*) AS n FROM talk WHERE ip = ?", PC)["n"], traffic.PEERS + 1)
        d = self.ask("/one", ip=PC)
        self.assertEqual(self.x.db.one("SELECT sum(up) AS n FROM talk WHERE ip = ?", PC)["n"], sum(f[5] for f in many), "nothing is lost of the sum")
        self.assertIn("Many others, each with little", [r["name"] for r in d["peers"]["rows"]])
        before = [tuple(r) for r in self.x.db.all("SELECT * FROM talk")]
        self.x.trimmed = 0
        self.x.trim(self.now)
        self.assertEqual(before, [tuple(r) for r in self.x.db.all("SELECT * FROM talk")], "a second time changes nothing")

    def test_old_entries_go(self):
        self.send(WEB, ago=10 * 86400)
        self.send(WEB, ago=40 * 86400)
        self.send(WEB)
        self.x.flush()
        self.x.clean_up(self.links, None, self.now, {})
        n = {t: self.x.db.one("SELECT count(*) AS n FROM " + t)["n"] for t in ("use", "talk", "total")}
        self.assertEqual(n, {"use": 2, "talk": 1, "total": 2})

    def test_the_file_stays_small(self):
        for hour in range(40):
            self.send(*[(PC, "10.0.%d.%d" % (hour, n), 6, 40000, 443, 60, 1) for n in range(25)], ago=hour * 3600)
        self.x.flush()
        was = self.x.db.size()
        self.x.set = dict(self.x.set, size=0)
        with mock.patch.object(type(self.x.db), "size", side_effect=[3, 2, 1, 0]):
            self.x.shrink()
        self.assertLess(self.x.db.size(), was)
        self.assertTrue(self.rows(), "the amounts stay as long as there are connections to delete")

    def test_the_disk_is_full(self):
        self.send(WEB)
        with mock.patch("shutil.disk_usage", return_value=mock.Mock(free=1000)):
            self.x.flush()
        self.x.set = dict(self.x.set, on=True)
        self.assertEqual(self.x.state()["text"], "Cannot be written")

    def test_deleted_with_the_settings(self):
        self.send(WEB)
        self.x.flush()
        self.x.forget()
        self.assertFalse(os.path.exists(os.path.join(self.links.data, "traffic.db")))

    def test_names_only_of_addresses(self):
        with mock.patch("netmedic.probe.reverse", side_effect=lambda ip: "web.example.com" if ip == OUT else None):
            self.assertEqual(self.ask("/names", ips="%s,%s" % (OUT, FAR))["names"], {OUT: "web.example.com", FAR: ""})
        self.assertRaises(UserError, self.ask, "/names", ips="example.com")


if __name__ == "__main__":
    unittest.main()
