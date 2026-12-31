#!/usr/bin/env python3
"""Ports of Cisco Meraki switches: load in each direction, findings, two speeds of one cable, and how sure a connection is. Everything is simulated."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netmedic import merakifind, merakiports, merakiwatch, settings  # noqa: E402
from meraki_case import Case  # noqa: E402
from sim_meraki import AP1, PC, PHONE, SW1, SW2, SW3  # noqa: E402

LOW = "1 Gigabit link failed, speed downshifted"


class Pure(unittest.TestCase):
    def test_shared_port_counts_and_neighbour(self):
        db, found = mock.Mock(), mock.Mock()
        rows = [dict(id=i, mac="02:00:00:00:00:0%d" % i) for i in range(1, 4)]
        db.all.return_value = [dict(mac=r["mac"], port="1", serial="switch", wired=True, name="PC", ip="") for r in rows]
        ports = {}
        merakiwatch._clients(db, rows, found, {"switch": "m:1"}, ports, set(), lambda ref: None, {}, 12345)
        self.assertIn("2 others", found.add.call_args_list[0][0][3])
        found.reset_mock()
        ports["switch/1"] = {"live": {"near": {"chassis": rows[0]["mac"]}}}
        merakiwatch._clients(db, rows, found, {"switch": "m:1"}, ports, set(), lambda ref: None, {}, 12345)
        self.assertEqual(found.add.call_args_list[1][0][:2], ("device:1", "device:2"))

    def test_directions_are_never_added_up(self):
        u = merakiports.load({"speed": "100 Mbps", "kbps": [140000, 82000, 58000]})
        self.assertEqual(u, {"in": 58.0, "out": 82.0, "most": 82.0})
        self.assertEqual(merakiports.load({"speed": "", "kbps": [1, 1, 0]})["most"], None)
        self.assertEqual(merakiports.load({"speed": "1 Gbps"})["most"], None)

    def test_expected_speed_needs_a_reason(self):
        port = lambda **q: {"data": {"link": q.pop("link", "Auto negotiate")}, "live": dict({"speed": "100 Mbps"}, **q)}          # noqa: E731
        self.assertEqual(merakiports.expected(port()), (None, ""))
        self.assertEqual(merakiports.expected(port(errors=[LOW]))[0], 1e9)
        self.assertEqual(merakiports.expected(port(link="1 Gigabit full duplex (forced)"))[0], 1e9)
        self.assertEqual(merakiports.expected(port(best={"speed": 1000000000, "time": 1}))[0], 1e9)

    def test_trend(self):
        rows = lambda *v: [[i * 3600, x] for i, x in enumerate(v)]          # noqa: E731
        self.assertEqual(merakifind.trend(rows(1, 1, 9, 9)), "Getting worse")
        self.assertEqual(merakifind.trend(rows(9, 9, 1, 1)), "Improving")
        self.assertEqual(merakifind.trend(rows(5, 5, 5, 5)), "Unchanged")
        self.assertEqual(merakifind.trend(rows(1, 9)), "")

    def test_how_sure_a_connection_is(self):
        c = {"mac": "a", "name": "PC", "port": "3", "wired": 1, "last": 1000}
        other = {"mac": "b", "name": "Phone", "port": "3", "wired": 1, "last": 1000}
        port = lambda **q: {"live": dict({"status": "connected"}, **q)}          # noqa: E731
        cls = lambda *a, **k: merakiports.classify(*a, **k)["cls"]          # noqa: E731
        self.assertEqual(cls(c, [], port(), False), "direct")
        self.assertEqual(cls(c, [], port(near={"chassis": "a"}), False), "direct")
        self.assertEqual(cls(c, [other], port(near={"chassis": "b"}), False), "through")
        self.assertEqual(cls(c, [other], port(), False), "possible")
        self.assertEqual(cls(c, [], port(uplink=True), False), "unconfirmed")
        self.assertEqual(cls(c, [], port(since=9000), False), "history")
        self.assertEqual(cls(dict(c, wired=0), [], None, False), "wireless")
        r = merakiports.classify(c, [other], port(near={"chassis": "ap"}), False, {"ap": "Access point 1"})
        self.assertEqual((r["cls"], r["between"]), ("possible", None))
        self.assertIn("Access point 1 has introduced itself", r["why"])


class Ports(Case):
    def port(self, serial=SW3, n="7"):
        return self.call("/devices/%d/port" % self.x.db.by_ref("dev")[serial]["id"], port=n)

    def kinds(self, **q):
        return {f["kind"]: f for f in self.port(**q)["findings"]}

    def test_a_link_that_fell_back(self):
        self.g.plug(SW3, 7, "100 Mbps", kbps=20.0, errors=[LOW])
        self.go()
        p = self.port()
        f = {x["kind"]: x for x in p["findings"]}["downshift"]
        self.assertEqual((f["sure"], f["severity"], p["expected"]["text"]), ("confirmed", "attention", "1 Gbps"))
        self.assertTrue(any("does not prove" in t for t in f["checks"]), f["checks"])
        self.assertTrue(any("cable test" in t and "never starts" in t for t in f["checks"]))
        self.x.watch.warn(self.clock)
        w = self.m.store.all("SELECT * FROM warning WHERE ended IS NULL AND key LIKE 'meraki:%'")
        self.assertEqual([x["key"].split(":")[1] for x in w], ["find"], "one warning for one problem")

    def test_a_slow_device_is_not_faulty(self):
        self.g.plug(SW3, 7, "100 Mbps", kbps=20.0)
        self.go()
        self.assertEqual(self.kinds(), {})

    def test_full_only_after_a_while(self):
        self.g.plug(SW3, 7, "100 Mbps", kbps=98000.0, out=90000.0)
        self.go()
        self.assertNotIn("full", self.kinds())
        self.go(8)
        f = self.kinds()["full"]
        self.assertIn("sends 90%", f["text"])
        p = self.port()
        self.assertEqual(p["used"], {"in": 8.0, "out": 90.0, "most": 90.0})
        self.assertEqual((round(p["day"]["outtop"]), round(p["day"]["intop"])), (90000, 8000))

    def test_both_directions_together_are_not_full(self):
        self.g.plug(SW3, 7, "100 Mbps", kbps=120000.0, out=60000.0)
        self.go(9)
        self.assertNotIn("full", self.kinds())

    def test_history_counts_each_part_of_the_time_once(self):
        self.g.plug(SW3, 7, kbps=100.0)
        self.go()
        a = self.x.db.one("SELECT sum(n) AS n FROM span WHERE port = ?", SW3 + "/7")["n"]
        self.x.db.write(("UPDATE job SET tried = 0 WHERE name = 'portuse'", ()))
        self.x.run()
        b = self.x.db.one("SELECT sum(n) AS n FROM span WHERE port = ?", SW3 + "/7")["n"]
        self.assertLessEqual(b - a, 1)

    def test_damaged_packets(self):
        self.g.plug(SW3, 7)
        self.g.devices[SW3]["ports"]["7"]["crc"] = 4000
        self.go()
        f = self.kinds()["errors"]
        self.assertEqual((f["severity"], f["sure"]), ("problem", "confirmed"))
        self.g.devices[SW3]["ports"]["7"]["crc"] = 20
        self.go(8, 1800)
        self.assertNotIn("errors", self.kinds())
        old = self.x.db.one("SELECT ended FROM finding WHERE key = ?", "errors:%s/7" % SW3)
        self.assertTrue(old["ended"], "it stays in the history")

    def test_a_link_that_comes_and_goes(self):
        for i in range(5):
            self.g.plug(SW3, 7)
            self.go()
            self.g.pull(SW3, 7)
            self.go()
        self.assertIn("flaps", self.kinds())
        self.assertGreaterEqual(self.port()["flaps"], 8)

    def test_half_duplex_and_power(self):
        self.g.plug(SW3, 7, "100 Mbps", duplex="half", errors=["PoE overload"])
        self.go()
        self.assertTrue({"duplex", "power"} <= set(self.kinds()))

    def test_changed_vlan(self):
        self.g.plug(SW3, 7)
        self.go()
        self.g.devices[SW3]["ports"]["7"]["vlan"] = 99
        self.x.db.write(("UPDATE job SET tried = 0 WHERE name = 'ports'", ()))
        self.go()
        f = self.kinds()["vlan"]
        self.assertEqual(f["severity"], "information")
        self.assertEqual(self.port()["history"][0]["kind"], "vlan")

    def test_speed_after_a_break_is_noticed(self):
        self.g.plug(SW3, 7, "1 Gbps")
        self.go()
        self.g.pull(SW3, 7)
        self.go()
        self.g.plug(SW3, 7, "100 Mbps")
        self.go()
        p = self.port()
        self.assertEqual({f["kind"]: f["sure"] for f in p["findings"]}, {"slower": "possible"})
        self.assertTrue(p["speedat"])
        self.assertEqual(p["findings"][0]["severity"], "information", "another device may be there now")

    def test_a_switch_that_does_not_count(self):
        self.g.broken["/devices/%s/switch/ports/statuses/packets" % SW1] = 404
        self.go()
        jobs = {r["error"] for r in self.x.db.all("SELECT error FROM job WHERE name = 'packets'")}
        self.assertEqual(jobs, {""})
        self.assertIsNone(self.port(SW1, "1")["counted"])
        self.assertTrue(self.port(SW2, "12")["counted"])

    def test_two_speeds_of_one_cable(self):
        self.go()
        ap = self.call("/devices/%d" % self.x.db.by_ref("dev")[AP1]["id"])
        self.assertEqual(ap["speeds"]["status"], "healthy", ap["speeds"])
        at = ap["uplink"]
        serial = next(p["ref"] for p in self.x.db.parts("dev") if p["id"] == at["id"])
        self.g.devices[serial]["ports"][at["port"]]["speed"] = "100 Mbps"
        self.go()
        p = self.port(serial, at["port"])
        s = p["speeds"]
        self.assertEqual((s["status"], s["switch"]["text"], s["ap"][0]["text"]), ("attention", "100 Mbps", "1 Gbps"))
        self.assertIn("Connection speed mismatch detected.", s["text"])
        self.assertTrue(s["switch"]["time"] and s["ap"][0]["time"] and s["switch"]["source"] != s["ap"][0]["source"])
        self.assertEqual(s["sure"], "possible", "the value of the access point is older than the change")
        self.assertTrue(any("older than the change" in t for t in s["notes"]))
        found = self.call("/devices/%d" % self.x.db.by_ref("dev")[AP1]["id"])["findings"]
        self.assertEqual([f["kind"] for f in found], ["speed"])

    def test_who_is_at_a_port(self):
        self.go()
        got = {c["mac"]: (c["cls"], c["behind"]) for c in self.port(SW2, "12")["clients"]}
        self.assertEqual(got[PHONE], ("direct", None))
        self.assertEqual(got[PC][0], "through")
        self.assertTrue(got[PC][1])

    def test_directions_on_the_map(self):
        h = merakiwatch.port_health({"live": {"status": "connected", "speed": "1 Gbps", "kbps": [30, 10, 20]}})
        self.assertEqual((h["input"], h["output"], h["text"]), (20000, 10000, "Healthy"))

    def test_every_setting_is_used(self):
        self.g.plug(SW3, 7, "100 Mbps", kbps=50000.0, out=45000.0)
        now = dict(settings.current(), meraki_port_busy=40, meraki_port_minutes=5)
        with mock.patch.object(settings, "current", lambda: now):
            self.go(3)
        self.assertIn("full", self.kinds())


if __name__ == "__main__":
    unittest.main()
