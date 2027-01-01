#!/usr/bin/env python3
"""The receiver for log messages (syslog) and the search in them. The messages are invented."""
import os
import socket
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netmedic import about, devices, logs, settings  # noqa: E402
from netmedic.core import UserError  # noqa: E402
from test_signin import Helpers  # noqa: E402
from test_snmp import Installation  # noqa: E402


class Reading(unittest.TestCase):
    def test_the_forms(self):
        for data, want in (
            (b"<134>1 1563249630.774247467 Office_switch events port 3 status changed from 1Gfdx to down", (6, "Office_switch", "events", "port 3 status changed from 1Gfdx to down")),
            (b'<165>1 2026-10-11T22:14:15.003Z fw.example.com ike 1234 ID47 [x@1 a="b ] \\" c"][y@1 d="e"] \xef\xbb\xbfTunnel is down', (5, "fw.example.com", "ike", "Tunnel is down")),
            (b"<11>1 2026-10-11T22:14:15Z - app - - - Stopped", (3, "", "app", "Stopped")),
            (b"<189>45: *Mar  1 18:46:11.123: %SYS-5-CONFIG_I: Configured from console", (5, "", "SYS-5-CONFIG_I", "Configured from console")),
            (b"<187>45: sw1: Mar  1 2026 18:46:11 UTC: %LINK-3-UPDOWN: Interface Gi1/0/3, changed state to down", (3, "sw1", "LINK-3-UPDOWN", "Interface Gi1/0/3, changed state to down")),
            (b"<34>Oct 11 22:14:15 server1 sshd[221]: Connection closed", (2, "server1", "sshd", "Connection closed")),
            (b"<30>Oct  1 02:14:15 server1 It has no tag", (6, "server1", "", "It has no tag")),
            (b"only a text", (5, "", "", "only a text")), (b"<999>odd", (5, "", "", "<999>odd")), (b"<14>\xff\x00\x1b[31mred\n", (6, "", "", "\ufffd [31mred")), (b"", (5, "", "", ""))):
            r = logs.read(data)
            self.assertEqual((r["level"], r["host"], r["app"], r["text"]), want, data)

    def test_passwords_are_replaced(self):
        for text, gone in (("login password=Example1 ok", "Example1"), ('"api_key": "abc def", x', "abc def"), ("snmp community: hush-hush", "hush-hush"), ("username ada secret 5 $1$abc$xyz", "$1$abc"), ("wifi_psk='one two' set", "one two"), ("user_password=Q7 end", "Q7")):
            got = logs.read(("<14>" + text).encode())["text"]
            self.assertNotIn(gone, got)
            self.assertIn(logs.HIDDEN, got)
        for text in ("Failed password for ada from 192.0.2.7 port 5022", "the key exchange failed", "token expired"):
            self.assertEqual(logs.read(text.encode())["text"], text)

    def test_nothing_takes_forever(self):
        for evil in (b"<14>1 - h a p m " + b"[" * 8000, b'<14>1 - h a p m [a b="' + b"\\" * 8000, b"<14>" + b"a_" * 4000, b"<14>" + b"%A" + b"-A" * 4000, b"<14>1: " * 1000, b"password=" * 900, b"<14>" + b"a-" * 4000 + b"password"):
            start = time.perf_counter()
            logs.read(evil)
            self.assertLess(time.perf_counter() - start, 0.5, evil[:30])


class Receiving(Installation):
    def setUp(self):
        super().setUp()
        self.logs, self.now = logs.Logs(self.links, self.ports), time.time()
        self.links.logs = self.logs
        self.addCleanup(self.logs.close)
        self.switch = devices.save(self.monitor.store, {"name": "Office switch", "category": "switch", "address": "127.0.0.1"})
        self.other = devices.save(self.monitor.store, {"name": "Firewall", "category": "router", "address": "192.0.2.1"})

    def add(self, text, level=6, source="127.0.0.1", ago=0):
        self.logs.arrived(("<%d>%s" % (8 + level, text)).encode(), source, self.now - ago)

    def texts(self, **search):
        return [r["text"] for r in self.logs.search(**search)["lines"]]

    def test_over_the_network(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.addCleanup(s.close)
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        self.logs.save({"on": True, "listen": "127.0.0.1", "port": port})
        self.assertIn("Another program", self.logs.error)
        s.close()
        self.logs.tick(None, time.time())
        self.assertEqual(self.logs.state()["status"], "healthy")
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as out:
            for n in range(200):
                out.sendto(b"<14>line %d" % n, ("127.0.0.1", port))
        for _ in range(100):
            if self.logs.search()["total"] == 200:
                break
            time.sleep(0.05)
        d = self.logs.search()
        self.assertEqual((d["total"], len(d["lines"]), d["more"], d["lines"][0]["name"], d["lines"][0]["text"]), (200, 100, True, "Office switch", "line 199"))
        self.assertEqual(self.logs.search(before=d["lines"][-1]["id"])["lines"][0]["text"], "line 99")
        self.logs.save({"on": False})
        self.assertEqual(self.logs.state()["text"], "Turned off")
        self.assertEqual(self.logs.search()["total"], 200, "what is there stays")

    def test_search(self):
        self.add("Port 3 down 100%", 3)
        self.add("Port 4 up", 6, ago=30)
        self.add("VPN_tunnel up", 5, "192.0.2.1", ago=7200)
        self.assertEqual(self.texts(q="port"), ["Port 4 up", "Port 3 down 100%"])
        self.assertEqual(self.texts(q="port -up"), ["Port 3 down 100%"])
        self.assertEqual(self.texts(q="100%"), ["Port 3 down 100%"])
        self.assertEqual(self.texts(q="N_t"), ["VPN_tunnel up"])
        self.assertEqual(self.texts(q="firewall"), ["VPN_tunnel up"])
        self.assertEqual(self.texts(level=4), ["Port 3 down 100%"])
        self.assertEqual(self.texts(device=self.other), ["VPN_tunnel up"])
        self.assertEqual(self.texts(start=self.now - 9000, end=self.now - 3600), ["VPN_tunnel up"])
        self.assertEqual(self.texts(start=self.now - 60, q="up"), ["Port 4 up"])
        for bad in ({"q": "x" * 201}, {"level": 9}):
            self.assertRaises(UserError, self.logs.search, **bad)

    def test_what_is_kept(self):
        self.add("unknown", source="192.0.2.99")
        self.add("only for finding errors", 7)
        self.assertEqual(self.logs.search()["total"], 0)
        self.logs.save({"known": False, "least": "4", "skip": [self.other]})
        self.add("unknown", 4, source="192.0.2.99")
        self.add("notice", 5)
        self.add("skipped", 1, source="192.0.2.1")
        self.assertEqual([(r["name"], r["device"]) for r in self.logs.search()["lines"]], [("192.0.2.99", None)])
        for _ in range(logs.Logs.per_minute + 5):
            self.logs.arrived(b"", "192.0.2.50", 6000.0)
        self.assertTrue(self.logs._too_many("192.0.2.50", 6000.0))

    def test_a_deleted_device(self):
        self.add("from the old one")
        self.logs.flush()
        self.monitor.store.write(("UPDATE device SET created = created + 5 WHERE id = ?", (self.switch,)))
        self.assertIsNone(self.logs.search()["lines"][0]["device"], "the number belongs to another device now")
        self.assertEqual(self.texts(device=self.switch), [])

    def test_the_file_stays_small(self):
        self.logs.set["size"] = 1
        for n in range(6000):
            self.add("%d %s" % (n, "x" * 400))
        self.logs.flush()
        self.logs.clean_up(None, settings.current(), self.now, {})
        self.assertLessEqual(self.logs.db.size(), 1 << 20)
        self.assertTrue(self.texts()[0].startswith("5999 "), "the newest stay")
        self.add("old", ago=20 * 86400)
        self.assertEqual(self.texts(start=1, q="old"), ["old"])
        self.logs.clean_up(None, settings.current(), self.now, {})
        self.assertEqual(self.texts(start=1, q="old"), [])

    def test_a_full_disk(self):
        self.logs.set["on"] = True
        with mock.patch("shutil.disk_usage", lambda p: mock.Mock(free=1 << 20)):
            self.add("lost")
            self.logs.flush()
        self.assertIn("almost full", self.logs.state()["error"])
        self.add("kept")
        self.assertEqual(self.texts(), ["kept"])
        self.assertIsNone(self.logs.state()["error"])

    def test_an_incident(self):
        self.logs.set["on"] = True
        for text, level, ago in (("long before", 2, 5000), ("fan failed", 3, 1100), ("small talk", 6, 1000), ("power lost", 2, 950), ("long after", 2, 10)):
            self.add(text, level, ago=ago)
        cid = self.monitor.store.write(("INSERT INTO cases (root, name, part, start, end) VALUES (?, 'Office switch', 'device', ?, ?)", ("device:%d" % self.switch, self.now - 1000, self.now - 800)))
        app = mock.Mock(links=self.links, monitor=self.monitor)
        d = about.case(app, cid, self.now)
        self.assertEqual([r["text"] for r in d["logs"]["lines"]], ["fan failed", "power lost"])
        self.assertEqual(d["logs"]["from"], int(self.now - 1000) - 600)

    def test_forget(self):
        self.add("x")
        self.logs.flush()
        self.logs.forget()
        self.assertFalse(os.path.exists(os.path.join(self.links.data, "logs.db")))
        self.assertEqual(self.logs.search()["total"], 0)


class Rights(Helpers):
    def test_who_may_read(self):
        self.add("Sam", "standard")
        self.add("Toni", "technician")
        self.refused("GET", "/api/logs", None, self.enter("Sam"), 403)
        self.assertEqual(self.ok("GET", "/api/logs", None, self.enter("Toni"))["lines"], [])
        self.refused("POST", "/api/connections/logs", {"on": True}, self.enter("Toni"), 403)
        self.assertEqual(self.ok("POST", "/api/connections/logs", {"days": 7})["on"], False)
        self.refused("POST", "/api/connections/logs", {"port": 70000}, self.cookie, 400)
        self.refused("GET", "/api/logs?level=8", None, self.cookie, 400)


if __name__ == "__main__":
    unittest.main()
