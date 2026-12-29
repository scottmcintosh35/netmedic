#!/usr/bin/env python3
"""The pages about Cisco Meraki: what they show, who may see and change what. Everything is simulated."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netmedic import merakiroutes, merakiview  # noqa: E402
from netmedic.core import UserError  # noqa: E402
from netmedic.permissions import allowed, person  # noqa: E402
from sim_meraki import AP1, KEY, LAPTOP, MX1, MX2, MXB, PC, PHONE, PRINTER, SW1, SW2, SW3  # noqa: E402
from test_merakilink import Office  # noqa: E402
from test_virtpages import Call, Forbidden  # noqa: E402
from test_virtwatch import ADMIN  # noqa: E402


class Pages(Office):
    def get(self, path="", who=ADMIN, body=None, **query):
        c = Call(self.app, who, path, query, body, self.clock)
        d = merakiroutes._meraki(c, path)
        return c.file if c.file is not None else d

    def id(self, ref, kind="dev"):
        return next(p["id"] for p in self.x.db.parts(kind) if p["ref"] == ref)

    def test_nothing_is_connected(self):
        for path in ("", "/devices", "/ports", "/clients", "/vlans", "/portlog", "/events", "/review"):
            d = self.get(path)
            self.assertFalse(d["ready"], path)
            self.assertFalse(d.get("rows"), path)

    def test_the_overview(self):
        self.go()
        d = self.get()
        s = d["sums"]
        self.assertEqual((s["devices"], s["online"], s["offline"]), (8, 8, 0))
        self.assertEqual((s["clients"], s["wired"], s["wireless"]), (4, 3, 1))
        self.assertEqual((s["ports"], s["used"]), (72, 7))
        self.assertEqual((s["wans"], s["wans_up"]), (5, 5))
        self.assertEqual((s["vpns"], s["vpns_up"], s["upgrades"]), (3, 3, 1))
        self.assertAlmostEqual(s["watts"], 24.2, 1)
        self.assertEqual(self.get(org="200")["sums"]["devices"], 1)
        self.assertEqual(self.get(org="200")["sums"]["clients"], 0)
        self.assertEqual(self.get(type="wireless")["sums"]["devices"], 2)
        self.assertEqual(d["pairs"][0]["on"], "Firewall A")
        self.assertEqual(d["alerts"][0]["severity"], "attention")

    def test_every_page_answers(self):
        self.go()
        for path in ("/devices", "/switches", "/aps", "/appliances", "/networks", "/organizations", "/ports", "/clients", "/uplinks", "/vpn", "/vlans", "/firmware", "/portlog", "/events", "/alerts", "/history", "/review"):
            d = self.get(path)
            self.assertTrue(d["ready"], path)
            self.assertNotIn(KEY, repr(d), path)
        for kind, sorts in merakiroutes.SORTS.items():
            for s in sorts:
                self.assertTrue(self.get("/" + kind, sort=s)["rows"], (kind, s))
                self.assertTrue(self.get("/" + kind, sort="-" + s)["rows"], (kind, s))
        for s in ("name", "status", "speed", "traffic", "watts", "since"):
            self.assertEqual(self.get("/ports", sort="-" + s)["total"], 72)
        for s in ("name", "ip", "vlan", "last", "usage", "maker", "status", "ssid", "at"):
            self.assertEqual(self.get("/clients", sort=s)["total"], 4)
        for p in self.x.db.parts("dev"):
            self.assertEqual(self.get("/devices/%d" % p["id"])["serial"], p["ref"])
        self.assertRaises(UserError, self.get, "/ports", sort="secret")
        self.assertRaises(UserError, self.get, "/clients", sort="user; drop")

    def test_filters(self):
        self.go()
        names = lambda path, **q: sorted(r["name"] for r in self.get(path, **q)["rows"])          # noqa: E731
        self.assertEqual(names("/devices", q="floor"), ["Floor 1", "Floor 1 B"])
        for text in ("00:00:5e:00:53:12", "00-00-5E-00-53-12", "0000.5e00.5312", "00005e005312", "00 00 5e 00 53 12"):
            self.assertEqual(names("/devices", q=text), ["Floor 1"], text)
        self.assertEqual(names("/clients", q="5e-00-53-" + PRINTER[-2:]), ["PRN-HALL"])
        self.assertEqual(names("/clients", way="wireless"), ["LAPTOP-7"])
        self.assertEqual(names("/clients", vlan="20"), ["SIP-T54W"])
        self.assertEqual(names("/clients", at=self.id(SW2)), ["PC-RECEPTION", "PRN-HALL", "SIP-T54W"])
        self.assertEqual(names("/clients", q="100%"), [])
        count = lambda **q: self.get("/ports", **q)["total"]          # noqa: E731
        self.assertEqual((count(look="off"), count(look="uplink"), count(look="poe"), count(look="trunk") > 0), (1, 2, 3, True))
        self.assertEqual(self.get("/ports", q="pc-reception")["rows"][0]["port"], "12")
        self.assertEqual(self.get("/ports", vlan="20")["rows"][0]["port"], "12")
        self.assertEqual(self.get("/networks", place="nowhere")["rows"], [])

    def test_the_picture_of_a_switch(self):
        self.go()
        d = self.get("/devices/%d" % self.id(SW2))
        by = {r["id"]: r["port"] for r in d["rows"]}
        blocks = [[[by[i] for i in row] for row in b["rows"]] for b in d["face"]]
        self.assertEqual(blocks[0], [["1", "3", "5", "7", "9", "11"], ["2", "4", "6", "8", "10", "12"]])
        self.assertEqual(blocks[2], [["25", "26", "27", "28"]])
        self.assertEqual({m["name"]: m["role"] for m in d["stacked"]["members"]}, {"Floor 1": "active", "Floor 1 B": "member"})
        looks = {r["port"]: r["look"] for r in d["rows"]}
        self.assertEqual((looks["12"], looks["1"]), ("connected", "empty"))
        other = {r["port"]: r["look"] for r in self.get("/devices/%d" % self.id(SW3))["rows"]}
        self.assertEqual((other["5"], other["6"]), ("off", "empty"), "a port that is off or empty has no error")

    def test_pictures_of_many_models(self):
        port = lambda n: {"id": n, "port": str(n)}          # noqa: E731
        def shape(model, n):
            return [(b["name"], [len(r) for r in b["rows"]]) for b in merakiview.face(model, [port(i + 1) for i in range(n)])]
        self.assertEqual(shape("MS120-8LP", 10), [("Ports", [8]), ("SFP and uplink ports", [2])])
        self.assertEqual(shape("MS355-16X", 20)[-1], ("SFP and uplink ports", [4]))
        self.assertEqual(len(shape("MS210-48FP", 52)), 5)
        self.assertEqual(shape("MS425-32", 34), [("SFP+ ports", [6, 6]), ("SFP+ ports", [6, 6]), ("SFP+ ports", [4, 4]), ("SFP and uplink ports", [2])])
        self.assertEqual(shape("Something new", 5), [("Ports", [5])])
        slot = merakiview.face("C9300-24P", [port(i + 1) for i in range(24)] + [{"id": 90, "port": "1_C9300-NM-8X_1"}, {"id": 91, "port": "1_C9300-NM-8X_2"}])
        self.assertEqual(slot[-1], {"name": "Module C9300-NM-8X", "rows": [[90, 91]]})
        for model, n in (("MS120-8", 10), ("MS355-16X", 20), ("MS225-24P", 28), ("MS350-48", 52), ("C9300-24P", 24), ("", 7)):
            seen = [i for b in merakiview.face(model, [port(i + 1) for i in range(n)]) for r in b["rows"] for i in r]
            self.assertEqual(sorted(seen), list(range(1, n + 1)), model)

    def test_one_port_with_a_phone_and_a_computer(self):
        self.go()
        d = self.get("/devices/%d/port" % self.id(SW2), port="12")
        by = {c["mac"]: c for c in d["clients"]}
        self.assertEqual(set(by), {PHONE, PC})
        self.assertEqual(by[PHONE]["basis"], "verified")
        self.assertEqual((by[PC]["basis"], by[PC]["behind"]), ("inferred", "SIP-T54W"), "nobody claims that the computer is directly at the switch")
        self.assertEqual((d["vlan"], d["voice"], d["watts"], d["near"]["name"]), (10, 20, 3.2, "SIP-T54W"))
        self.assertEqual(self.get("/devices/%d/port" % self.id(SW1), port="1")["leads"]["name"], "Floor 1")
        self.assertRaises(UserError, self.get, "/devices/%d/port" % self.id(SW2), port="99")
        self.assertEqual(by[PC]["user"], "d.reed")

    def test_what_meraki_is_asked_only_when_somebody_looks(self):
        self.go()
        sw, ap = self.id(SW2), self.id(AP1)
        self.assertTrue(self.get("/devices/%d/use" % sw, port="12")["points"])
        self.assertTrue([r for r in self.get("/devices/%d/packets" % sw, port="12")["rows"] if "CRC" in r["name"]])
        self.assertEqual(self.get("/devices/%d/signals" % ap)["rows"][0]["mac"], LAPTOP)
        one = self.get("/clients/one", net="N_1", mac=LAPTOP, wireless=1)
        self.assertTrue(one["points"] and one["events"])
        self.assertTrue(self.get("/failures", net="N_1")["rows"])
        self.assertTrue(self.get("/events", net="N_1", kind="switch")["rows"])
        n = len(self.g.asked)
        self.get("/devices/%d/packets" % sw, port="24")
        self.assertEqual(len(self.g.asked), n, "the answer for all ports is kept for a moment")
        self.assertTrue(self.get("/devices/%d/direct" % sw)["url"].startswith("https://"))

    def test_who_may_do_what(self):
        self.go()
        plain = person("paul", "standard")
        with self.assertRaises(Forbidden):
            self.get(who=plain)
        with self.assertRaises(Forbidden):
            self.get("/clients", who=plain)
        for p in (mock.patch.object(merakiroutes, "allowed", lambda who, what: what != "people" and allowed(who, what)),):
            p.start()
            self.addCleanup(p.stop)
        port = self.get("/devices/%d/port" % self.id(SW2), port="12")
        self.assertTrue(all(c["user"] == "" for c in port["clients"]))
        self.assertNotIn("d.reed", repr(self.get("/clients")) + self.get("/clients/export"))
        self.assertEqual(self.get("/clients", q="d.reed")["total"], 0, "nobody finds out by searching")

    def test_joining_by_hand(self):
        self.go()
        a = self.device("My switch")
        self.get("/devices/%d/device" % self.id(SW1), body={"device": a})
        self.assertEqual(self.joined(), {a: SW1})
        self.assertEqual(self.get("/devices/%d" % self.id(SW1))["linked"]["name"], "My switch")
        self.get("/devices/%d/device" % self.id(SW1), body={"device": None})
        self.assertEqual(self.joined(), {})
        self.assertRaises(UserError, self.get, "/devices/%d/device" % self.id(SW1), body={"device": True})

    def test_an_import_makes_each_device_once(self):
        self.go()
        d = self.get("/review")
        self.assertEqual((len(d["rows"]), d["joined"]), (8, 0))
        body = {"rows": [{"ref": r["ref"], "device": None} for r in d["rows"]]}
        self.assertEqual(self.get("/review/import", body=body)["added"], 8)
        self.assertEqual(self.get("/review/import", body=body)["added"], 0)
        n = self.m.store.one("SELECT count(*) AS n FROM device WHERE state = 'known'")["n"]
        self.go()
        self.assertEqual(self.get("/review")["joined"], 8)
        self.assertEqual(self.m.store.one("SELECT count(*) AS n FROM device WHERE state = 'known'")["n"], n)

    def test_internet_or_inside(self):
        self.go()
        say = lambda net="N_1": next(r for r in self.get("/networks")["rows"] if r["netref"] == net)          # noqa: E731
        self.assertEqual(say()["status"], "healthy")
        self.g.devices[SW3]["status"] = "offline"
        self.go()
        self.assertIn("inside", say()["text"])
        self.assertEqual(self.get("/switches", health="problem")["total"], 1)
        for d in self.g.devices.values():
            d["status"] = "offline"
        self.go()
        self.assertIn("nobody can tell", say()["text"])

    def test_the_pair_of_appliances(self):
        self.go()
        self.assertTrue(self.get("/devices/%d" % self.id(MX1))["active"])
        self.assertFalse(self.get("/devices/%d" % self.id(MX2))["active"])
        self.assertIsNone(self.get("/devices/%d" % self.id(MXB))["active"], "one alone has no spare")
        self.g.devices[MX2]["status"] = "offline"
        self.go()
        p = self.get("/appliances")["pairs"][0]
        self.assertEqual((p["status"], "no spare" in p["state"]), ("attention", True))

    def test_history_of_ports(self):
        self.go()
        self.g.pull(SW2, "24")
        self.g.clients["N_1"] = [c for c in self.g.clients["N_1"] if c["mac"] != PRINTER]
        self.g.plug(SW2, 20, "100 Mbps")
        self.g.client("N_1", PRINTER, "PRN-HALL", "192.0.2.78", SW2, "20", "30")
        self.go(2)
        for q in ("PRN-HALL", PRINTER.upper().replace(":", "-"), "192.0.2.77"):
            d = self.get("/portlog", q=q)
            self.assertEqual({s["port"] for s in d["seats"]} >= {"24"}, True, q)
        self.assertIn("moved", {e["kind"] for e in self.get("/portlog", q="PRN-HALL")["events"]})
        self.assertTrue(self.get("/portlog", kind="moved")["total"])
        self.assertRaises(UserError, self.get, "/portlog", kind="x")
        self.assertEqual(self.get("/portlog", q="PRN-HALL", net="N_2")["total"], 0)

    def test_tables_for_spreadsheets(self):
        self.go()
        self.x.db.write(("UPDATE client SET name = '=1+1' WHERE mac = ?", (PRINTER,)))
        text = self.get("/clients/export")
        self.assertIn("'=1+1", text)
        self.assertEqual(len(self.get("/ports/export").splitlines()), 73)
        self.assertIn("Core switch", self.get("/devices/export"))

    def test_nothing_is_sent_that_changes_something(self):
        self.go()
        sw = self.id(SW2)
        self.get("/devices/%d/use" % sw, port="12")
        for path in ("/devices", "/ports", "/devices/%d/port" % sw, "/clients"):
            self.assertIs(self.get(path, body={"enabled": False}), merakiroutes.MISSING)
        self.assertTrue(all(m == "GET" for m in [a[0] for a in self.g.asked]))


if __name__ == "__main__":
    unittest.main()
