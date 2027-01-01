#!/usr/bin/env python3
"""Diagnose Phone: each cause is named, what could not be checked is never called good, and silence alone is no fault. Everything is simulated."""
import json
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netmedic import devices, voip, voipdiag  # noqa: E402
from netmedic.core import UserError  # noqa: E402
from sim_meraki import PC, PHONE, SW2  # noqa: E402
from test_merakilink import Office  # noqa: E402

NET = {"name": "Phones", "subnet": "198.51.100.0/24", "vlan": 20}
ANSWERS = (True, "198.51.100.31 answers", types.SimpleNamespace(received=5, avg=4.0, loss=0.0, jitter=1.0), "198.51.100.31")
SILENT = (None, "198.51.100.31 does not answer ping, which alone proves nothing", None, "198.51.100.31")
GONE = (False, "198.51.100.31 does not answer", None, "198.51.100.31")


class Diagnose(Office):
    def setUp(self):
        super().setUp()
        self.key = devices.save(self.m.store, {"name": "Ada Example EXT. 2235", "category": "phone", "mac": PHONE, "address": "198.51.100.31"})
        self.go()
        voip.save_net(self.m.store, NET, "", "ada", 1)

    def live(self, kind, ref, **more):
        p = next(x for x in self.x.db.parts(kind) if x["ref"] == ref)
        self.x.db.write(("UPDATE part SET live = ? WHERE id = ?", (json.dumps(dict(p["live"], **more)), p["id"])))

    def run_it(self, found=ANSWERS, key=None):
        with mock.patch.object(devices, "look", lambda d, n=None, pings=3: found), mock.patch.object(voipdiag, "_ping", lambda ip, count=4: None):
            return voipdiag.diagnose(self.app, key or self.key, self.clock, True)

    def check(self, d, name):
        return next(r["status"] for r in d["checks"] if r["name"] == name)

    def test_everything_is_well(self):
        d = self.run_it()
        self.assertEqual((d["status"], d["title"], d["vendor"], d["confirmed"]), ("healthy", "No fault was found in the network", True, []))
        self.assertEqual([self.check(d, n) for n in ("Connection", "Lost pings", "Switch", "Port 12", "Power", "VLAN")], ["healthy"] * 6)
        self.assertIn("does not say that calls work", d["text"])
        self.assertIn("SIP registration", d["unknown"])
        self.assertEqual(list(dict.fromkeys(r["step"] for r in d["checks"])), voipdiag.STEPS)

    def test_silence_alone_is_no_fault(self):
        d = self.run_it(SILENT)
        self.assertEqual((d["status"], self.check(d, "Connection"), self.check(d, "Answer time and loss")), ("attention", "untested", "untested"))
        self.assertNotIn("Connection", " ".join(d["passed"]))

    def test_unplugged(self):
        self.live("port", SW2 + "/12", status="disconnected", power=False, watts=None)
        d = self.run_it(GONE)
        self.assertEqual((d["status"], d["title"], self.check(d, "Port 12"), self.check(d, "Power")), ("problem", "The phone is not connected", "problem", "problem"))
        self.assertIn("network cable", d["steps"][0])

    def test_an_own_power_supply_is_no_fault(self):
        self.live("port", SW2 + "/12", power=False, watts=None)
        d = self.run_it()
        self.assertEqual((d["status"], self.check(d, "Power")), ("healthy", "healthy"))

    def test_the_port_is_turned_off(self):
        self.live("port", SW2 + "/12", status="disabled")
        self.assertEqual(self.run_it(GONE)["title"], "The switch port is turned off")

    def test_the_switch_is_offline(self):
        self.live("dev", SW2, status="offline")
        d = self.run_it(GONE)
        self.assertEqual((d["title"], self.check(d, "Port 12"), self.check(d, "Power")), ("The switch is offline", "untested", "untested"))

    def test_the_wrong_vlan(self):
        voip.save_net(self.m.store, dict(NET, vlan=30), NET["subnet"], "ada", 1)
        d = self.run_it()
        self.assertEqual((d["title"], self.check(d, "VLAN")), ("The phone is in the wrong VLAN", "problem"))

    def test_slow_and_lossy(self):
        poor = ANSWERS[:2] + (types.SimpleNamespace(received=3, avg=150.0, loss=40.0, jitter=9.0), ANSWERS[3])
        d = self.run_it(poor)
        self.assertEqual((d["title"], self.check(d, "Answer time"), self.check(d, "Lost pings")), ("The connection is poor", "attention", "problem"))

    def test_nothing_is_known(self):
        key = devices.save(self.m.store, {"name": "Store room", "category": "phone"})
        d = voipdiag.diagnose(self.app, key, self.clock, True)
        self.assertEqual((d["status"], d["confirmed"]), ("untested", []))
        for name in ("Connection", "Addresses", "Switch port", "Power", "VLAN of the port"):
            self.assertEqual(self.check(d, name), "untested", name)

    def test_two_devices_with_one_address(self):
        devices.save(self.m.store, {"name": "A computer", "category": "workstation", "mac": PC, "address": "198.51.100.31"})
        self.assertEqual(self.run_it()["title"], "Two devices have the same address")

    def test_it_is_a_phone(self):
        with self.assertRaises(UserError):
            voipdiag.diagnose(self.app, 999, self.clock, True)


if __name__ == "__main__":
    unittest.main()
