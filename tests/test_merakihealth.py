#!/usr/bin/env python3
"""How networks of Cisco Meraki are judged, pairs of appliances, and kinds of addresses. Everything is simulated."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netmedic import merakiwatch, settings  # noqa: E402
from netmedic.core import UserError  # noqa: E402
from meraki_case import Case  # noqa: E402
from sim_meraki import AP1, MX1, MX2, MXB, SW1, SW3  # noqa: E402


class Health(Case):
    def test_all_is_well(self):
        self.go()
        h = self.health()
        self.assertEqual((h["status"], h["issues"]), ("healthy", []), h)
        self.assertEqual((h["counts"]["healthy"], h["counts"]["counted"]), (2, 2))
        self.assertTrue(h["rules"])

    def test_an_empty_network_is_no_problem(self):
        self.g.net("N_9", "100", "Nothing here", ["switch"])
        self.go()
        r, h = self.net("N_9"), self.health()
        self.assertEqual((r["key"], r["status"], r["state"]), ("empty", "untested", "No devices"))
        self.assertEqual((h["status"], h["counts"]["empty"], h["counts"]["unknown"]), ("healthy", 1, 0))
        self.save(empties=True)
        h = self.health()
        self.assertEqual((h["status"], h["counts"]["unknown"]), ("untested", 1))

    def test_missing_information_is_neither_healthy_nor_a_failure(self):
        self.go()
        self.x.db.write(("UPDATE job SET worked = worked - 90000 WHERE name = 'status' AND scope = '200'", ()))
        h = self.health()
        self.assertEqual((h["status"], h["counts"]["unknown"], h["counts"]["problem"]), ("untested", 1, 0))
        self.assertIn("cannot be judged", h["text"])

    def test_uplinks_that_may_not_be_read(self):
        self.g.hidden = ["/appliance/uplink/statuses"]
        self.go()
        self.assertEqual((self.net()["status"], self.net()["key"]), ("untested", "nodata"))

    def test_the_most_important_comes_first(self):
        self.g.devices[AP1]["status"] = "alerting"
        self.g.devices[MXB]["status"] = "offline"
        self.g.devices[SW3]["status"] = "offline"
        self.go()
        h = self.health()
        self.assertEqual(h["status"], "problem")
        self.assertIn("Nothing answers", h["issues"][0]["title"])
        self.assertTrue(h["issues"][0]["step"])
        self.assertGreater(len(h["issues"]), 1)
        self.assertEqual([i["score"] for i in h["issues"]], sorted((i["score"] for i in h["issues"]), reverse=True))

    def test_a_network_without_alerts_stays_visible(self):
        self.save(quiet=["N_2"])
        self.g.devices[MXB]["status"] = "offline"
        self.go()
        h = self.health()
        self.assertEqual((h["status"], h["counts"]["quiet"]), ("healthy", 1))
        self.assertTrue(self.net("N_2")["quiet"])
        self.assertEqual(self.net("N_2")["status"], "problem")
        self.assertFalse([k for k in self.x.watch.states if k == "mdevice:%d" % self.x.db.by_ref("dev")[MXB]["id"]])


class Pairs(Case):
    def test_configured_and_inferred(self):
        self.go()
        p = self.pair()
        self.assertEqual((p["key"], p["status"], p["on"], p["inferred"]), ("healthy", "healthy", "Firewall A", True))
        self.assertEqual([(m["name"], m["role"], m["configured"], m["work"]) for m in p["members"]], [("Firewall A", "primary", True, "Active"), ("Firewall B", "spare", True, "Standby")])
        self.assertEqual(p["virtual"], [{"port": "WAN1", "ip": "203.0.113.9"}])
        self.assertTrue(p["members"][0]["why"])

    def test_without_evidence_nobody_is_called_active(self):
        self.g.devices[MX2]["uplinks"][0]["status"] = "active"
        self.g.vpn = {}
        self.go()
        p = self.pair()
        self.assertEqual((p["on"], {m["work"] for m in p["members"]}, p["status"]), (None, {"Unknown"}, "healthy"))
        self.assertIn("unknown", p["note"])

    def test_the_spare_one_works(self):
        self.go()
        self.g.devices[MX1]["uplinks"] = [dict(u, status="failed") for u in self.g.devices[MX1]["uplinks"]]
        self.g.devices[MX2]["uplinks"][0]["status"] = "active"
        self.g.vpn = {}
        self.again()
        self.assertEqual((self.pair()["key"], self.pair()["status"]), ("failover", "attention"))

    def test_dual_active_only_if_meraki_says_so(self):
        self.first.update(type="dual_active", title="Dual active appliances", description="", scope={"devices": [{"serial": MX1, "name": "Firewall A"}]})
        self.g.alerts = [self.first]
        self.go()
        self.assertEqual((self.pair()["key"], self.pair()["status"]), ("dual", "problem"))

    def test_not_configured(self):
        self.g.spares["N_1"] = {"enabled": False, "spareSerial": None}
        self.go()
        self.assertEqual(self.pair()["key"], "off")

    def test_a_spare_that_is_off_on_purpose(self):
        self.g.devices[MX2]["status"] = "offline"
        self.go()
        p = self.pair()
        self.assertEqual((p["key"], p["state"]), ("spare", "Spare offline"))
        warned = lambda: [k for k in merakiwatch.warnings(self.x, settings.current(), self.clock) if k.startswith("meraki:spare")]          # noqa: E731
        self.assertTrue(warned())
        self.assertEqual(self.net()["status"], "problem")
        for body in ({}, {"text": " "}, {"text": "x", "until": 5}, {"text": "x", "more": 1}):
            self.assertRaises(UserError, self.call, "/pairs/%d/known" % p["id"], body=body)
        self.call("/pairs/%d/known" % p["id"], body={"text": "Kept in the cupboard"})
        p = self.pair()
        self.assertEqual((p["known"]["text"], p["state"], p["status"]), ("Kept in the cupboard", "Spare offline", "attention"))          # still to be seen
        self.assertEqual((self.net()["status"], "known exception" in self.net()["text"]), ("healthy", True))
        self.assertFalse(warned())
        self.g.devices[MX1]["status"], self.g.devices[MX2]["status"] = "offline", "online"          # something else is news
        self.again()
        self.assertIsNone(self.pair()["known"])
        self.g.devices[MX1]["status"], self.g.devices[MX2]["status"] = "online", "offline"
        self.again()
        self.call("/pairs/%d/news" % p["id"], body={})
        self.assertIsNone(self.pair()["known"])


class Addresses(Case):
    def test_each_kind_has_its_name(self):
        self.go()
        got = lambda ref: {(a["kind"], a["ip"]) for a in self.call("/devices/%d" % self.x.db.by_ref("dev")[ref]["id"])["addresses"]}          # noqa: E731
        a = got(MX1)
        self.assertIn(("LAN", "192.0.2.1"), a)
        self.assertIn(("Virtual IP WAN1", "203.0.113.9"), a)
        self.assertIn("WAN1", {k for k, _ in a})
        self.assertIn(("Management", "192.0.2.11"), got(SW1))
        self.assertFalse({k for k, _ in got(SW1)} & {"LAN", "WAN1"})

    def test_without_vlans_the_single_network(self):
        self.g.devices[MXB]["lanIp"] = None
        self.go()
        d = self.call("/devices/%d" % self.x.db.by_ref("dev")[MXB]["id"])
        self.assertIn(("LAN", "192.168.50.1"), {(a["kind"], a["ip"]) for a in d["addresses"]})
        self.assertEqual(self.call("/appliances", q="192.168.50.1")["total"], 1)


if __name__ == "__main__":
    unittest.main()
