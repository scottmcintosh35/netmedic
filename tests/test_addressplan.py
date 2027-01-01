#!/usr/bin/env python3
"""The overview of addresses: what counts as taken or free, ranges that are given out automatically, warnings, and who may write something down."""
import os
import sys
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim_glpi as sim  # noqa: E402
from netmedic import addressplan, devices, settings  # noqa: E402
from netmedic.core import UserError  # noqa: E402
from test_glpi import Assets  # noqa: E402
from test_signin import Helpers  # noqa: E402

NET = "192.168.50.0/24"


class Plans(Assets):
    def setUp(self):
        super().setUp()
        self.now, self.store = time.time(), self.monitor.store
        self.app = types.SimpleNamespace(monitor=self.monitor, links=self.links)
        for name, got in (("addresses", []), ("routes", [{"gateway": "192.168.50.1"}])):
            p = mock.patch.object(addressplan.kernel, name, lambda got=got: got)
            p.start()
            self.addCleanup(p.stop)

    def plan(self, **more):
        return addressplan.save(self.store, dict({"subnet": NET}, **more), "ada", self.now)

    def put(self, name, ip, last=0):
        key = devices.save(self.store, {"name": name, "category": "other"})
        self.store.write(("UPDATE device SET ip = ?, last = ? WHERE id = ?", (ip, self.now - last if last is not None else None, key)))
        return key

    def one(self, net=NET, block=0, **s):
        return addressplan.one(self.app, dict(settings.current(), **s), net, block, self.now, True)

    def states(self):
        return {x["ip"].split(".")[3]: x["state"] for x in self.one()["cells"] if x["state"] != "free"}

    def test_what_is_taken(self):
        self.plan(pool="192.168.50.100-192.168.50.109", kept="192.168.50.200, 192.168.50.201")
        self.put("New", "192.168.50.10")
        self.put("Old", "192.168.50.11", 60 * 86400)
        self.put("Never", "192.168.50.12", None)
        self.put("One", "192.168.50.13")
        self.put("Two", "192.168.50.13")
        self.put("Laptop", "192.168.50.104")
        self.put("Elsewhere", "192.0.2.9")
        self.store.write(("INSERT INTO address_log (time, device, born, name, ip_before, ip_after, source) VALUES (?, 99, 1, 'Moved', '192.168.50.14', '192.168.50.10', 'scan')", (self.now - 86400,)),
                         ("INSERT INTO address_log (time, device, born, name, ip_before, ip_after, source) VALUES (?, 99, 1, 'Long ago', '192.168.50.15', '192.168.50.10', 'scan')", (self.now - 90 * 86400,)))
        d = self.one()
        want = dict({str(n): "pool" for n in range(100, 110)}, **{"1": "own", "10": "used", "11": "listed", "12": "listed", "13": "twice", "14": "left", "104": "used", "200": "kept", "201": "kept"})
        self.assertEqual({x["ip"].split(".")[3]: x["state"] for x in d["cells"] if x["state"] != "free"}, want)
        self.assertEqual((len(d["cells"]), d["blocks"], d["free"][:3]), (254, 1, ["192.168.50.2", "192.168.50.3", "192.168.50.4"]))
        c = d["network"]["count"]
        self.assertEqual((c["total"], c["pool"], c["pool_used"], c["kept"], c["fixed"], c["free"]), (254, 10, 1, 2, 242, 236))
        self.assertEqual(c["free"], sum(x["state"] == "free" for x in d["cells"]), "the number is that of the list")

    def test_what_glpi_says(self):
        n = self.sim.asset("Printer", "PRN-1", nics=[("eth0", "00:00:5e:00:53:31", ["192.168.50.31"])])
        self.sim.nets["192.168.50.31"] = ("255.255.255.0", "192.168.50.254", "Office")
        self.on()
        self.round()
        self.plan()
        self.assertEqual(self.states(), {"1": "own", "31": "listed", "254": "own"})
        self.assertEqual(next(x for x in self.one()["cells"] if x["ip"].endswith(".31"))["who"][0]["name"], "PRN-1")
        self.assertTrue(n)

    def test_networks_appear_by_themselves(self):
        s = dict(settings.current(), device_networks=["192.168.50.0/24", "10.20.0.0/16", "fd00::/64"])
        d = addressplan.view(self.app, s, self.now, False)
        self.assertEqual([(n["subnet"], n["saved"]) for n in d["networks"]], [("10.20.0.0/16", False), (NET, False)])
        big = self.one("10.20.0.0/16", 255, device_networks=s["device_networks"])
        self.assertEqual((big["blocks"], big["cells"][0]["ip"], big["cells"][-1]["ip"], big["network"]["count"]["total"]), (256, "10.20.255.0", "10.20.255.254", 65534))
        with self.assertRaises(UserError):
            self.one("192.168.51.0/24")

    def test_warnings(self):
        small = "192.168.50.0/29"                          # 1 to 6; the router has 1
        self.plan(subnet=small, warn=80, name="Lab")
        for n in (2, 3, 4):
            self.put("D%d" % n, "192.168.50.%d" % n)
        look = lambda: addressplan.warnings(self.app, settings.current(), self.now)          # noqa: E731
        self.assertEqual(look(), {})
        self.put("D5", "192.168.50.5")
        w = look()["addresses:fixed:" + small]
        self.assertEqual((w["title"], w["severity"]), ("Lab: only 1 address is free", "attention"))
        watch = addressplan.Watch(self.app)
        watch.tick(settings.current(), self.now)
        self.assertEqual(self.store.one("SELECT count(*) AS n FROM warning WHERE ended IS NULL")["n"], 1)
        self.put("D6", "192.168.50.6")
        self.assertEqual(look()["addresses:fixed:" + small]["severity"], "problem")
        self.plan(subnet=small, warn=0)
        watch.tick(settings.current(), self.now + 3601)
        self.assertEqual(self.store.one("SELECT count(*) AS n FROM warning WHERE ended IS NULL")["n"], 0)

    def test_what_may_be_entered(self):
        for bad in ({"subnet": "8.8.8.0/24"}, {"subnet": "10.0.0.0/8"}, {"subnet": "fd00::/64"}, {"subnet": "192.168.50.5/24"}, {"subnet": "x"}, {"pool": "192.168.51.1-192.168.51.9"}, {"pool": "192.168.50.9-192.168.50.1"}, {"kept": "abc"}, {"warn": 20}, {"warn": True}, {"name": "a\nb"}, {"more": 1}):
            with self.assertRaises(UserError, msg=str(bad)):
                self.plan(**bad)
        self.assertEqual(addressplan.size([(1, 10), (5, 20), (30, 30)], 3, 25), 18, "what overlaps counts once")


class Web(Helpers):
    def test_who_may_write_it_down(self):
        for name, role in (("Sam", "standard"), ("Toni", "technician")):
            self.assertEqual(self.call("POST", "/api/accounts", {"name": name, "role": role, "password": name + " long password"}, self.cookie)[0], 200)
        sam, toni = (self.sign_in(n, n + " long password") for n in ("Sam", "Toni"))
        plan = {"subnet": NET, "name": "Office", "pool": "192.168.50.100-192.168.50.199", "kept": "", "warn": 90}
        self.assertEqual([self.call("GET", "/api/plan", None, c)[0] for c in (sam, toni, self.cookie)], [403, 200, 200])
        self.assertEqual([self.call("POST", "/api/plan", plan, c)[0] for c in (sam, toni, self.cookie)], [403, 403, 200])
        self.assertEqual(self.call("GET", "/api/plan?net=" + NET, None, toni)[0], 200)
        self.assertEqual([self.call("DELETE", "/api/plan?net=" + NET, None, c)[0] for c in (toni, self.cookie, self.cookie)], [403, 200, 400])


if __name__ == "__main__":
    unittest.main()
