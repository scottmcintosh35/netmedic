#!/usr/bin/env python3
"""Telephones: extensions in names, rules of an administrator, voice networks, the switch port, and who may see what. Everything is simulated."""
import json
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netmedic import devices, voip  # noqa: E402
from netmedic.core import UserError  # noqa: E402
from sim_meraki import PC, PHONE, SW2  # noqa: E402
from test_merakilink import Office  # noqa: E402
from test_signin import Helpers  # noqa: E402

NET = {"name": "Phones", "subnet": "198.51.100.0/24", "vlan": 20}


class Extensions(unittest.TestCase):
    def read(self, text, **rules):
        return voip.extension(text, voip.readers(voip.clean_rules(rules)))

    def test_the_ways_to_write_one(self):
        for text in ("Ada Example EXT. 2235", "Ada Example EXT 2235", "Ada Example Ext.2235", "Ada Example Extension 2235", "Ada Example x2235", "Reception - 2235", "Ada Example (ext: 2235)", "EXT-2235 Ada", "Ada x 2235", "Lobby \u2013 2235"):
            self.assertEqual(self.read(text), "2235", text)

    def test_what_is_no_extension(self):
        for text in ("", None, "Ada Example", "PDX2235", "Next 2235", "Room 2235", "555-2235", "Ada ext. 12", "Ada ext. 123456", "Phone 192.0.2.35", "00:00:5e:00:53:a1", "T54W", "Hall 2235 - old"):
            self.assertEqual(self.read(text), "", text)

    def test_the_number_of_digits(self):
        self.assertEqual((self.read("Ada x12", least=2), self.read("Ada ext 2235", most=3), self.read("Ada ext 2235", least=4, most=4)), ("12", "", "2235"))

    def test_own_rules(self):
        self.assertEqual(self.read("TEL-2235 Hall", patterns=["TEL-# *"]), "2235")
        self.assertEqual(self.read("tel-2235", patterns=["TEL-#"]), "2235")
        self.assertEqual(self.read("TEL-2235 Hall", patterns=["TEL-#"]), "", "the whole name has to fit")
        self.assertEqual(self.read("A (2235) ext 999", patterns=["* (#) *"]), "2235", "the own rule is asked first")
        self.assertEqual(self.read("a.c 2235", patterns=["a+c #"]), "", "signs mean only themselves")
        t = time.time()
        self.read("a" * 5000, patterns=["*a*a*b #"])
        self.assertLess(time.time() - t, 1)

    def test_rules_that_are_refused(self):
        for bad in ({"least": 1}, {"most": 9}, {"least": 5, "most": 4}, {"least": True}, {"fields": []}, {"fields": ["serial"]}, {"patterns": ["TEL"]}, {"patterns": ["# #"]}, {"patterns": ["*#"]}, {"patterns": ["* * * * #"]}, {"patterns": ["#"] * 21}, {"patterns": [5]}, {"shared": ["12a"]}, {"more": 1}, []):
            with self.assertRaises(UserError, msg=str(bad)):
                voip.clean_rules(bad)


class Networks(unittest.TestCase):
    def test_what_is_refused(self):
        voip.clean_net(NET)
        for bad in ({"name": ""}, {"subnet": "8.8.8.0/24"}, {"subnet": "192.168.50.1/24"}, {"subnet": "10.0.0.0/8"}, {"subnet": "fd00::/64"}, {"vlan": 0}, {"vlan": "20"}, {"gateway": "192.0.2.1"}, {"gateway": "x"}, {"every": 3}, {"every": True}, {"fixed": 1}, {"slow": 400}, {"loss": 50}, {"lossy": 101}, {"without": "x y"}, {"name": "a\nb"}, {"more": 1}):
            with self.assertRaises(UserError, msg=str(bad)):
                voip.clean_net(dict(NET, **bad))

    def test_which_network(self):
        w = voip.Nets([voip.clean_net(dict(NET, without="198.51.100.200-198.51.100.220"))])
        self.assertEqual((w.of("198.51.100.5")[0]["name"], w.of("198.51.100.210"), w.of("192.0.2.1"), w.of(""), w.of("x")), ("Phones", (None, True), (None, False), (None, False), (None, False)))


class Phones(Office):
    def phone(self, name, **more):
        return devices.save(self.m.store, dict({"name": name, "category": "phone"}, **more))

    def all(self, people=True):
        return {p["name"]: p for p in voip.phones(self.app, self.clock, people)}

    def net(self, **more):
        return voip.save_net(self.m.store, dict(NET, **more), "", "ada", 1)

    def test_the_port_of_the_switch(self):
        self.phone("Ada Example EXT. 2235", mac=PHONE, address="198.51.100.31")
        self.go()
        self.net()
        p = self.all()["Ada Example EXT. 2235"]
        self.assertEqual((p["extension"], p["extension_from"], p["net_name"], p["vlan"], p["flaws"]), ("2235", "name", "Phones", 20, []))
        s = p["seat"]
        self.assertEqual((s["source"], s["port"], s["vlan"], s["voice"], s["link"], s["poe"], s["power"], s["watts"], s["switch_status"]), ("meraki", "12", "20", 20, "connected", True, True, 3.2, "healthy"))

    def test_another_vlan_than_expected(self):
        self.phone("Hall x2001", mac=PHONE, address="198.51.100.31")
        self.go()
        self.net(vlan=30)
        self.assertEqual(self.all()["Hall x2001"]["flaws"], ["vlan"])
        voip.save_net(self.m.store, dict(NET, vlan=None), NET["subnet"], "ada", 1)
        self.assertEqual(self.all()["Hall x2001"]["flaws"], [], "nobody has said which VLAN it should be")

    def test_no_link_and_no_power(self):
        self.phone("Hall x2001", mac=PHONE, address="198.51.100.31")
        self.go()
        self.g.devices[SW2]["ports"]["12"].update(status="Disconnected", poe=False)
        p = [x for x in self.x.db.parts("port") if x["ref"] == SW2 + "/12"][0]
        self.x.db.write(("UPDATE part SET live = ? WHERE id = ?", (json.dumps(dict(p["live"], status="disconnected", power=False)), p["id"])))
        self.net()
        self.assertEqual(self.all()["Hall x2001"]["flaws"], ["down", "power"])

    def test_what_is_missing(self):
        self.phone("Store room")
        self.phone("Gate x2002", address="192.0.2.77")
        self.net()
        have = self.all()
        self.assertEqual(have["Store room"]["flaws"], ["address", "mac", "extension", "switch"])
        self.assertEqual(have["Gate x2002"]["flaws"], ["mac", "outside", "switch"])
        self.assertIsNone(have["Gate x2002"]["seat"], "nothing is known about the port, so nothing is said about it")

    def test_an_extension_on_two_phones(self):
        a, b = self.phone("Desk x2001"), self.phone("Other desk x2001")
        have = self.all()
        self.assertIn("twice", have["Desk x2001"]["flaws"])
        self.assertEqual(have["Desk x2001"]["others"], [{"id": b, "name": "Other desk x2001"}])
        voip.save_rules(self.m.store, {"shared": ["2001"]}, "ada", 1)
        self.assertNotIn("twice", self.all()["Desk x2001"]["flaws"], "an administrator has said that this is meant")
        voip.save_rules(self.m.store, {}, "ada", 1)
        voip.assign(self.m.store, a, "2009", "ada", 1)
        have = self.all()
        self.assertEqual((have["Desk x2001"]["extension"], have["Desk x2001"]["extension_from"], "twice" in have["Other desk x2001"]["flaws"]), ("2009", "hand", False))
        voip.assign(self.m.store, a, "", "ada", 1)
        self.assertEqual(self.all()["Desk x2001"]["extension"], "")
        voip.assign(self.m.store, a, None, "ada", 1)
        self.assertEqual(self.all()["Desk x2001"]["extension"], "2001")

    def test_one_address_for_two_devices(self):
        self.phone("Desk x2001", address="198.51.100.40")
        devices.save(self.m.store, {"name": "A computer", "category": "workstation", "address": "198.51.100.40"})
        self.assertIn("conflict", self.all()["Desk x2001"]["flaws"])

    def test_finding_one(self):
        self.phone("Ada Example x2235", mac=PHONE, address="198.51.100.31")
        self.phone("Hall x2236", mac=PC)
        some = list(self.all().values())
        for q, want in (("2235", "Ada Example x2235"), ("ext. 2236", "Hall x2236"), ("x2236", "Hall x2236"), ("ada", "Ada Example x2235"), ("198.51.100.31", "Ada Example x2235"), (PC.upper().replace(":", "-"), "Hall x2236"), ("example ada", "Ada Example x2235")):
            self.assertEqual([p["name"] for p in voip.find(some, q)], [want], q)
        self.assertEqual((voip.find(some, ""), voip.find(some, "9999")), ([], []))
        self.assertEqual([e["extension"] for e in voip.directory(some)], ["2235", "2236"])


class Web(Helpers):
    def test_who_may_do_what(self):
        for name, role in (("Sam", "standard"), ("Toni", "technician")):
            self.add(name, role)
        sam, toni = self.enter("Sam"), self.enter("Toni")
        key = self.ok("POST", "/api/devices", {"name": "Hall x2001", "category": "phone"})["id"]
        self.addCleanup(self.call, "DELETE", "/api/devices/%d" % key, None, self.cookie)
        self.refused("GET", "/api/phones", None, sam, 403)
        d = self.ok("GET", "/api/phones", None, toni)
        self.assertEqual((d["total"], d["phones"][0]["extension"], d["phones"][0]["user"]), (1, "2001", ""))
        self.assertIn("SIP registration", d["unknown"])
        for path, body in (("net", NET), ("rules", {})):
            self.refused("POST", "/api/phones/" + path, body, toni, 403)
        self.refused("GET", "/api/phones/settings", None, toni, 403)
        self.refused("GET", "/api/phones/quality?device=%d" % key, None, sam, 403)
        self.assertEqual(self.ok("GET", "/api/phones/quality?device=%d&span=7d" % key, None, toni)["sum"]["ms"], None)
        self.refused("GET", "/api/phones/quality?device=%d&span=2y" % key, None, toni)
        self.ok("POST", "/api/phones/net", NET)
        self.refused("POST", "/api/phones/net", dict(NET, name="Again"))
        d = self.ok("POST", "/api/phones/net?net=198.51.100.0/24", dict(NET, name="Voice"))
        self.assertEqual([n["name"] for n in d["nets"]], ["Voice"])
        self.refused("POST", "/api/phones/extension", {"device": key, "extension": "2002"}, sam, 403)
        self.ok("POST", "/api/phones/extension", {"device": key, "extension": "2002"}, toni)          # like every other change of a device
        self.refused("POST", "/api/phones/extension", {"device": key, "extension": "20x"})
        self.refused("POST", "/api/phones/extension", {"device": key})
        self.assertEqual(self.ok("GET", "/api/phones?q=2002")["phones"][0]["id"], key)
        self.refused("DELETE", "/api/phones/net?net=198.51.100.0/24", None, toni, 403)
        self.assertEqual(self.ok("DELETE", "/api/phones/net?net=198.51.100.0/24")["nets"], [])


if __name__ == "__main__":
    unittest.main()
