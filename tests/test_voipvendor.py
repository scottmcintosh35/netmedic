#!/usr/bin/env python3
"""The report for the telephone provider, switch ports that are read with SNMP, and the reports and the widget about phones. Everything is simulated."""
import json
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netmedic import devices, voip, voipdiag, voipvendor  # noqa: E402
from netmedic.core import UserError  # noqa: E402
from sim_meraki import PHONE  # noqa: E402
from test_merakilink import Office  # noqa: E402
from test_signin import Helpers  # noqa: E402

NET = {"name": "Phones", "subnet": "198.51.100.0/24", "vlan": 20}
OTHER = "00:00:5e:00:53:f7"
ANSWERS = (True, "198.51.100.31 answers", types.SimpleNamespace(received=5, avg=4.0, loss=0.0, jitter=1.0), "198.51.100.31")


class Base(Office):
    def setUp(self):
        super().setUp()
        voip.save_net(self.m.store, NET, "", "ada", 1)
        for p in (mock.patch.object(devices, "look", lambda d, n=None, pings=3: ANSWERS), mock.patch.object(voipdiag, "_ping", lambda ip, count=4: None)):
            p.start()
            self.addCleanup(p.stop)

    def phone(self, name, **more):
        return devices.save(self.m.store, dict({"name": name, "category": "phone"}, **more))


class Support(Base):
    def setUp(self):
        super().setUp()
        self.key = self.phone("Ada Example EXT. 2235", mac=PHONE, address="198.51.100.31", location="Hall")
        self.phone("Bob Sample EXT. 2235", address="198.51.100.32")
        self.go()

    def write(self, **more):
        return voipvendor.report(self.app, dict({"device": self.key, "reason": "No sound", "tried": "Another cable", "notes": "", "hide_network": False, "hide_people": False}, **more), "Toni Tester", self.clock, True)

    def test_what_is_in_it(self):
        voip.save_vendor(self.m.store, {"name": "Example Voice", "email": "help@example.com", "account": "C-77"}, "ada", 1)
        r = self.write()
        for want in ("For: Example Voice", "Customer number: C-77", "Technician: Toni Tester", "No sound", "Extension: 2235", "IP address: 198.51.100.31", PHONE, "port 12", "delivered, 3.2 W", "COULD NOT BE CHECKED", "SIP registration", "Another cable", "Employee: Not known"):
            self.assertIn(want, r["text"])
        self.assertTrue(r["subject"].startswith("Telephone problem, extension 2235: "))
        self.assertNotIn(": None\n", r["text"])

    def test_what_is_hidden(self):
        switch = next(iter(self.write()["text"].split("Switch and port: ")[1].split(", port")))
        typed = "Ada Example EXT. 2235 called Bob Sample EXT. 2235 from 192.0.2.9, seen by toni tester. 00-00-5E-00-53-A1 is at a port"
        text = self.write(hide_network=True, hide_people=True, notes=typed)["text"]
        whole = text.lower()
        for gone in ("ada example", "bob sample", "toni tester", "198.51.100", "192.0.2.9", PHONE, "00-00-5e", "VLAN 20"):
            self.assertNotIn(gone.lower(), whole)
        self.assertTrue(len(switch) >= 1)
        self.assertIn("Extension: 2235", text)
        text = self.write(hide_network=True)["text"]
        self.assertIn("Ada Example", text)
        self.assertNotIn("198.51.100", text)

    def test_hidden_in_other_ways_of_writing(self):
        text = self.write(hide_network=True, hide_people=True, notes="ada example and Bob Sample at 10:15:30, 2001:db8::5, fe80::1, 0000.5e00.53a1, 00005E0053A1, customer 123456789012")["text"]
        for gone in ("ada example", "bob sample", "2001:db8", "fe80", "0000.5e00", "00005e0053a1"):
            self.assertNotIn(gone, text.lower())
        for stays in ("10:15:30", "123456789012", "Extension: 2235", "Created: %s" % voipvendor.reports.when(self.clock)):
            self.assertIn(stays, text)
        self.assertEqual([voipvendor._bare(*x) for x in (("Smith x2001", "2001"), ("Hall - 2001", "2001"), ("Phone 2001", "2001"), ("Gate", ""))], ["Smith", "Hall", "", "Gate"])

    def test_what_is_refused(self):
        for bad in ({"reason": 5}, {"notes": "x" * 4001}, {"notes": "a\x00b"}, {"hide_people": 1}, {"device": True}, {"device": 999}, {"more": 1}):
            with self.assertRaises(UserError, msg=str(bad)):
                self.write(**bad)
        for bad in ({"email": "x"}, {"email": "a@b.example,c@d.example"}, {"email": "a@b.example?bcc=x@y.example"}, {"name": "a\nb"}, {"name": "x" * 121}, {"more": ""}, []):
            with self.assertRaises(UserError, msg=str(bad)):
                voip.clean_vendor(bad)


class Snmp(Base):
    """A switch that only SNMP knows."""

    def setUp(self):
        super().setUp()
        self.links.ports.save({"on": True})
        self.switch = devices.save(self.m.store, {"name": "Old switch", "category": "switch", "address": "192.0.2.5"})
        self.key = self.phone("Gate x2001", mac=OTHER, address="198.51.100.40")
        self.links.db.write(("INSERT INTO agent (device, born, setup, worked) VALUES (?, 1, '{}', ?)", (self.switch, self.clock - 60)))
        self.nic = self.links.db.write(("INSERT INTO nic (device, name, ifindex, seen, state) VALUES (?, 'Gi1/0/4', 4, 1, '{}')", (self.switch,)))

    def port(self, **more):
        st = dict({"oper": 1, "admin": 1, "macs": [OTHER], "behind": 1, "vlan": 10, "tagged": [20], "speed": 1e9, "poe": {"state": "delivering", "watts": 4.1}, "words": []}, **more)
        self.links.db.write(("UPDATE nic SET state = ? WHERE id = ?", (json.dumps(st), self.nic)))
        return next(p for p in voip.phones(self.app, self.clock, True) if p["id"] == self.key)

    def test_the_port(self):
        p = self.port()
        s = p["seat"]
        self.assertEqual((s["source"], s["switch"], s["port"], s["link"], s["power"], s["watts"], s["speed"], s["online"], p["flaws"]), ("snmp", "Old switch", "Gi1/0/4", "connected", True, 4.1, "1000 Mbit/s", True, []))
        self.assertEqual(self.port(tagged=[30])["flaws"], ["port"], "the port knows neither as its own nor as a tagged VLAN")

    def test_a_port_with_many_devices_is_none_of_a_phone(self):
        self.assertIsNone(self.port(behind=12)["seat"])
        self.assertIsNone(self.port(uplink=True)["seat"])

    def test_unplugged(self):
        self.m.store.write(("INSERT INTO trail_state VALUES ('mac', ?, ?, ?, 0)", (OTHER, json.dumps({"device": self.switch, "nic": self.nic}), self.clock - 900)))
        p = self.port(oper=2, macs=[], behind=0, poe={"state": "ready", "watts": None})
        self.assertEqual((p["seat"]["online"], p["flaws"]), (False, ["down", "power"]))
        with mock.patch.object(devices, "look", lambda d, n=None, pings=3: (False, "no answer", None, "198.51.100.40")):
            self.assertEqual(voipdiag.diagnose(self.app, self.key, self.clock, True)["title"], "The phone is not connected")

    def test_a_fault_of_the_power(self):
        self.port(poe={"state": "fault", "watts": None})
        d = voipdiag.diagnose(self.app, self.key, self.clock, True)
        self.assertEqual(d["title"], "The phone gets no power")

    def test_everything_is_well(self):
        self.port()
        self.links.db.write(*[("INSERT INTO nic_event (device, nic, time, kind, text) VALUES (?, ?, ?, 'down', '')", (self.switch, self.nic, self.clock - 60 * n)) for n in range(1, 6)])
        d = voipdiag.diagnose(self.app, self.key, self.clock, True)
        status = {r["name"]: r["status"] for r in d["checks"]}
        self.assertEqual((status["Switch"], status["Port Gi1/0/4"], status["Power"], status["VLAN of the port"], status["Interruptions"]), ("healthy", "healthy", "healthy", "healthy", "attention"))

    def test_an_old_reading_proves_nothing(self):
        self.links.db.write(("UPDATE agent SET worked = ?", (self.clock - 86400,)))
        self.port()
        status = {r["name"]: r["status"] for r in voipdiag.diagnose(self.app, self.key, self.clock, True)["checks"]}
        self.assertEqual((status["Switch"], status["Port Gi1/0/4"], status["Power"]), ("untested", "untested", "untested"))


class Reports(Helpers):
    def setUp(self):
        super().setUp()
        self.keys = [self.ok("POST", "/api/devices", {"name": n, "category": "phone", "address": ip, "mac": mac, "location": "Hall"})["id"] for n, ip, mac in (("Desk x2001", "198.51.100.41", "00:00:5e:00:53:e1"), ("Gate x2001", "198.51.100.42", "00:00:5e:00:53:e2"))]
        for k in self.keys:
            self.addCleanup(self.call, "DELETE", "/api/devices/%d" % k, None, self.cookie)

    def text(self, key, **more):
        return self.call("GET", "/api/reports/%s?%s" % (key, "&".join("%s=%s" % x for x in dict({"format": "csv", "download": 1}, **more).items())), None, self.cookie)[1].decode("utf-8-sig")

    def test_private_details_are_left_out(self):
        for hide in (0, 1):
            data = self.text("phones", hide=hide)
            self.assertIn("Desk x2001", data)
            self.assertEqual(("198.51.100.41" in data, "00:00:5e:00:53:e1" in data), (not hide, not hide))

    def test_what_is_wrong(self):
        data = self.text("phone-problems")
        self.assertIn(voip.FLAWS["twice"], data)
        self.assertEqual(len(data.strip().splitlines()), 3)

    def test_the_support_report_needs_rights(self):
        self.add("Sam", "standard")
        self.add("Toni", "technician")
        body = {"device": self.keys[0], "reason": "", "tried": "", "notes": "", "hide_network": True, "hide_people": True}
        self.refused("POST", "/api/phones/support", body, self.enter("Sam"), 403)
        self.refused("POST", "/api/phones/vendor", {"name": "X"}, self.enter("Toni"), 403)
        self.assertEqual(self.ok("POST", "/api/phones/vendor", {"name": "Example Voice"})["vendor"]["name"], "Example Voice")


if __name__ == "__main__":
    unittest.main()
