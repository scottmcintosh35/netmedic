#!/usr/bin/env python3
"""Trace Connection, and the search that knows Cisco Meraki: ways are never invented, and nobody sees more than their account shows."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netmedic import finder, topology, tracing  # noqa: E402
from netmedic.core import UserError  # noqa: E402
from netmedic.permissions import person  # noqa: E402
from sim_meraki import LAPTOP, PC, PHONE, PRINTER, SW1, SW3  # noqa: E402
from test_merakilink import Office  # noqa: E402
from test_virtpages import Call, Forbidden  # noqa: E402
from test_virtwatch import ADMIN  # noqa: E402


class Traces(Office):
    def way(self, key, who=ADMIN):
        self.app.look.shelf.clear() if hasattr(self.app.look.shelf, "clear") else None
        return tracing.trace(self.app, who, key, self.clock)

    def net(self, mac):
        return self.x.db.one("SELECT net FROM client WHERE mac = ?", mac)["net"]

    def test_a_printer(self):
        p = self.device("Hall printer", mac=PRINTER)
        self.go()
        d = self.way("device:%d" % p)
        self.assertTrue(d["complete"], [h["name"] for h in d["hops"]])
        self.assertEqual((d["hops"][0]["name"], d["hops"][-1]["id"]), ("Hall printer", "internet"))
        first = d["hops"][0]["link"]
        self.assertEqual(first["basis"], "verified")
        c = self.x.db.one("SELECT * FROM client WHERE mac = ?", PRINTER)
        self.assertEqual((first["port_b"], str(first["vlan"])), (c["port"], c["vlan"]))
        self.assertIn("Cisco Meraki", first["source"])
        self.assertTrue(first["checked"] and first["speed"])
        self.assertIn("firewall", [h["kind"] for h in d["hops"]])
        for a, b in zip(d["hops"], d["hops"][1:]):         # every step is a connection of the map, or the seat of the client itself
            edges = {topology.pair(e["a"], e["b"]) for e in topology.cached(self.app, ADMIN, self.clock)["edges"]}
            self.assertIn(topology.pair(a["id"], b["id"]), edges)

    def test_a_computer_behind_a_phone(self):
        self.go()
        d = self.way((self.net(PC), PC))
        self.assertEqual([h["kind"] for h in d["hops"][:3]][1], "phone")
        self.assertEqual(d["hops"][0]["link"]["basis"], "inferred", "nobody has said that it is behind the phone")
        self.assertEqual(d["hops"][1]["link"]["basis"], "verified")
        self.assertFalse(d["sure"])
        p = self.way((self.net(PHONE), PHONE))
        self.assertEqual(p["hops"][0]["link"]["basis"], "verified")
        self.assertTrue(p["vlan"]["voice"])
        self.assertTrue(p["hops"][0]["link"]["power"])

    def test_through_a_stack(self):
        a = self.device("At the second switch", mac="00:00:5e:00:53:c9")
        self.go()
        row = dict(self.x.db.one("SELECT * FROM client WHERE mac = ?", PRINTER), mac="00:00:5e:00:53:c9", serial=SW3, port="9", name="B")
        self.x.db.write(("INSERT INTO client (%s) VALUES (%s)" % (", ".join(row), ", ".join("?" * len(row))), tuple(row.values())))
        d = self.way("device:%d" % a)
        self.assertEqual([h["name"] for h in d["hops"][1:3]], ["Floor 1 B", "Floor 1"])
        self.assertIn("form the stack", d["hops"][1]["link"]["why"][0])
        self.assertTrue(d["complete"])

    def test_wireless(self):
        self.go()
        d = self.way((self.net(LAPTOP), LAPTOP))
        self.assertEqual(d["hops"][1]["kind"], "access_point")
        self.assertTrue(d["hops"][0]["link"]["ssid"])
        self.assertTrue(d["complete"])

    def test_nothing_is_invented(self):
        a = self.device("Lonely box", mac="00:00:5e:00:53:e9")
        self.go()
        d = self.way("device:%d" % a)
        self.assertEqual((len(d["hops"]), d["complete"]), (1, False))
        self.assertIn("Nothing says", d["gap"])
        for w in self.x.db.all("SELECT * FROM wire"):
            self.x.db.write(("DELETE FROM wire WHERE a = ?", (w["a"],)))
        for p in self.x.db.parts("port"):
            if (p["live"].get("near") or {}).get("chassis"):
                p["live"].pop("near")
                self.x.db.write(("UPDATE part SET live = ? WHERE id = ?", (__import__("json").dumps(p["live"]), p["id"])))
        d = self.way((self.net(PRINTER), PRINTER))
        self.assertFalse(d["complete"], "the cables between the switches are not known any more")
        self.assertIn("is not known", d["gap"])

    def test_an_offline_client_is_shown_where_it_was_last(self):
        self.go()
        net = self.net(PRINTER)
        self.x.db.write(("UPDATE client SET online = 0 WHERE mac = ?", (PRINTER,)))
        d = self.way((net, PRINTER))
        first = d["hops"][0]["link"]
        self.assertEqual((d["past"], d["sure"], first["cls"], first["basis"]), (True, False, "Historical association", "inferred"))

    def test_a_written_down_connection(self):
        a, b = self.device("Desk"), self.device("Little switch")
        self.go()
        topology.connect(self.app, ADMIN, {"a": "device:%d" % a, "b": "device:%d" % b}, self.clock)
        topology.call_it(self.app, ADMIN, {"node": "device:%d" % b, "kind": "switch"}, self.clock)
        d = self.way("device:%d" % a)
        self.assertEqual([h["name"] for h in d["hops"]], ["Desk", "Little switch"])
        self.assertEqual((d["hops"][0]["link"]["basis"], d["hops"][0]["link"]["source"]), ("defined", ["Entered by hand"]))

    def test_without_meraki(self):
        a = self.device("Desk")
        self.assertEqual(len(self.way("device:%d" % a)["hops"]), 1)
        self.assertRaises(UserError, self.way, "device:9999")
        self.assertRaises(UserError, self.way, ("N_1", PC))

    def test_who_may(self):
        a = self.device("Desk", mac=PC)
        self.go()
        call = lambda who, rest, **q: tracing.route(Call(self.app, who, rest, q, None, self.clock), rest)          # noqa: E731
        self.assertTrue(call(ADMIN, "/device:%d" % a)["hops"])
        self.assertTrue(call(ADMIN, "/%d" % a)["hops"])
        self.assertTrue(call(ADMIN, "/client", net=self.net(PC), mac=PC.replace(":", "-"))["hops"])
        self.assertRaises(Forbidden, call, dict(ADMIN, can=ADMIN["can"] - {"technical details"}), "/device:%d" % a)
        self.assertRaises(Forbidden, call, dict(ADMIN, can=ADMIN["can"] - {"devices"}), "/device:%d" % a)


class Search(Office):
    def find(self, text, who=ADMIN):
        return {g["id"]: g["rows"] for g in finder.search(Call(self.app, who, "", {"q": text}, None, self.clock), text)["groups"]}

    def test_words(self):
        for t in ("00:00:5e:00:53:12", "00-00-5E-00-53-12", "0000.5e00.5312", "00005e005312", "00 00 5e 00 53 12"):
            self.assertEqual(finder.spoken(t.lower()), ["00:00:5e:00:53:12"], t)
        for t in ("ext. 2235", "ext 2235", "ext.2235", "extension 2235", "x2235"):
            self.assertEqual(finder.spoken(t), ["2235"], t)
        self.assertEqual(finder.spoken("hall printer"), ["hall", "printer"])
        self.assertEqual(finder.spoken("202612290101"), ["202612290101"], "a long number is a number")

    def test_devices_and_what_can_be_done(self):
        a = self.device("Reception", mac=PRINTER, address="192.168.50.21")
        self.go()
        for t in ("reception", PRINTER, PRINTER.replace(":", " "), PRINTER.replace(":", ""), PRINTER.upper().replace(":", "-")):
            r = self.find(t)["devices"][0]
            self.assertEqual(r["acts"]["device"], a, t)
        self.assertEqual(r["acts"]["at"]["port"], self.x.db.one("SELECT port FROM client WHERE mac = ?", PRINTER)["port"])
        self.assertIn("port", r["text"])

    def test_what_only_meraki_knows(self):
        self.go()
        r = self.find(PC.replace(":", ""))["cloud"]
        self.assertTrue(r[0]["acts"]["trace"].startswith("client?net="))
        self.assertEqual(self.find(SW1.lower())["cloud"][0]["acts"]["trace"][:2], "m:")
        sw = self.x.db.by_ref("dev")[SW1]
        r = self.find("%s port 1" % sw["name"])["cloud"]
        self.assertEqual([x["title"] for x in r], ["%s, port 1" % sw["name"]])
        vlan = next(p["data"]["vlan"] for p in self.x.db.parts("vlan"))
        r = self.find("vlan %s" % vlan)["cloud"]
        self.assertTrue(any(x["key"].startswith("vlan:") and str(vlan) in x["text"] for x in r), r)

    def test_who_may(self):
        self.go()
        self.assertNotIn("cloud", self.find(PC, dict(ADMIN, can=ADMIN["can"] - {"technical details"})))
        user = next(c["user"] for c in self.x.db.all("SELECT user FROM client WHERE user != ''"))
        self.assertTrue(self.find(user)["cloud"])
        self.assertNotIn("cloud", self.find(user, dict(ADMIN, can=ADMIN["can"] - {"people"})))
        self.assertNotIn("cloud", self.find(PC, person("x", "administrator", sites=[7])), "somebody of another location")


if __name__ == "__main__":
    unittest.main()
