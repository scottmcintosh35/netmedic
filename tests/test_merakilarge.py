#!/usr/bin/env python3
"""A larger company at Cisco Meraki: 4 networks, 110 devices, 800 clients, 1,686 ports, with everything that can be missing or wrong. All of it is made up."""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from meraki_case import Case  # noqa: E402
from netmedic import merakisync, reporting  # noqa: E402
from sim_meraki import KEY, iso  # noqa: E402
from test_virtwatch import ADMIN  # noqa: E402

BAD, OLD = "00:00:5e:01:ff:01", 200 * 86400


def mac(kind, n):
    return "00:00:5e:%02x:%02x:%02x" % (kind, n >> 8, n & 255)


def large(g):
    """Fill the simulated Meraki. Returns the serial number of the access point where one client fails."""
    for d in (g.orgs, g.nets, g.devices, g.stacks, g.clients, g.links, g.vpn, g.vlans, g.spares, g.fails, g.signals):
        d.clear()
    del g.alerts[:], g.upgrades[:]
    g.org("100", "Example Company")
    for ref, name, types in (("N_1", "Main office", ("appliance", "switch", "wireless")), ("N_2", "Warehouse", ("appliance", "switch", "wireless")), ("N_3", "Branch", ("appliance", "switch", "wireless")), ("N_4", "New building", ("switch",))):
        g.net(ref, "100", name, types)
    wan = lambda n, status, ip: {"interface": "wan%d" % n, "status": status, "ip": ip, "gateway": "203.0.113.1", "publicIp": ip, "primaryDns": "192.0.2.53", "secondaryDns": None, "ipAssignedBy": "static"}          # noqa: E731
    for i, (net, ha) in enumerate((("N_1", (True, "primary")), ("N_1", (True, "spare")), ("N_2", (False, "primary")), ("N_3", (False, "primary")), ("N_3", (False, "primary")), ("N_2", (False, "primary")))):
        g.device("Q2AA-0000-%04d" % i, net, "Firewall %d" % i, "appliance", "MX85", mac(0x10, i), "192.0.2.%d" % (i + 1), ha=ha, uplinks=[wan(1, "active" if i != 1 else "ready", "203.0.113.%d" % (i + 10))])
    switches = []
    for i in range(60):
        s = "Q2BB-0000-%04d" % i
        g.switch(s, ("N_1", "N_1", "N_2", "N_3")[i % 4], "Switch %02d" % i, "MS225-24P", mac(0x11, i), "192.0.2.%d" % (i + 20), ports=24 if i else 30)
        switches.append(s)
    aps = []
    for i in range(44):
        s = "Q2CC-0000-%04d" % i
        g.device(s, ("N_1", "N_2", "N_3")[i % 3], "Access point %02d" % i, "wireless", "MR42" if i % 9 == 0 else "MR46", mac(0x12, i), "192.0.2.%d" % (i + 100), ssids=[("Staff", "5", 36), ("Guests", "2.4", 6)], busy={"5": 12.0, "2.4": 20.0}, tries={"assoc": 0, "auth": 1, "dhcp": 0, "dns": 0, "success": 99})
        aps.append(s)
        up = next(x for x in switches[i:] + switches[:i] if g.devices[x]["networkId"] == g.devices[s]["networkId"])
        port = str(20 - i % 4)
        g.plug(up, port, "1 Gbps" if i % 10 else "100 Mbps", poe=True, watts=9.0, type="trunk", out=4000.0)
        g.cable(g.devices[s]["networkId"], up, port, s, 0)
        g.devices[s]["cable"] = 1000                       # what the access point says: it contradicts the port sometimes
    for s in switches[-6:]:                                # not used for a long time
        g.devices[s].update(status="dormant")
    for n in range(800):
        wireless, i = n % 3 == 0, n
        serial = aps[i % 44] if wireless else switches[i % 50]
        net = g.devices[serial]["networkId"]
        name = "" if n % 7 == 0 else "f0a1b2c3-0000-4000-8000-%012x" % n if n % 11 == 0 else "Client %d" % n
        g.client(net, mac(0x20, n), name, "198.51.%d.%d" % (100 + n // 250, n % 250 + 1), serial, "" if wireless else str(n % 18 + 1), "10", "Staff" if wireless else None, status="Online" if n % 5 else "Offline")
        if not wireless and n % 5:
            g.plug(serial, n % 18 + 1, "1 Gbps")
        if wireless and n % 2:
            g.signals["k" + mac(0x20, n).replace(":", "")[-6:]] = None
    ap = aps[3]
    net = g.devices[ap]["networkId"]
    g.fail(net, BAD, ap, 840)
    g.fail(net, BAD, ap, 9, "assoc", "Association fail", every=3000)
    for i in range(5):
        g.fail(net, mac(0x20, 3 * i), ap, 1, "dhcp", "DHCP timeout", last=5000)
    g.devices[ap]["tries"] = {"assoc": 9, "auth": 840, "dhcp": 5, "dns": 0, "success": 310}
    for i in range(300):
        old = i >= 4
        g.alerts.append({"id": str(7000 + i), "categoryType": "connectivity", "network": {"id": "N_1", "name": "Main office"}, "startedAt": iso(time.time() - (OLD if old else 4000) - i * 60), "resolvedAt": iso(time.time() - OLD / 2) if old else None, "dismissedAt": None, "deviceType": "switch", "type": "vlan_mismatch", "title": "VLAN mismatch",
                         "description": 'The ports differ. <a href="https://documentation.meraki.com/MS/Port" onclick="x()">How to resolve this error</a><script>x()</script>', "severity": "warning", "scope": {"devices": [{"serial": switches[i % 40], "name": "Switch", "productType": "switch", "mac": mac(0x11, i % 40), "url": "", "lldp": None}]}})
    return ap


class Large(Case):
    def setUp(self):
        super().setUp()
        self.bad = large(self.g)

    def count(self, table, cond="1"):
        return self.x.db.one("SELECT count(*) AS n FROM %s WHERE %s" % (table, cond))["n"]

    def test_everything_together(self):
        self.g.hidden.append("/licenses")                   # this key may not read the licences
        self.go(2)
        there = {k: self.count("part", "gone IS NULL AND kind = '%s'" % k) for k in ("net", "dev", "port")}
        self.assertEqual(there, {"net": 4, "dev": 110, "port": 1686})
        self.assertEqual(self.count("client"), 800)
        before = (self.count("part"), self.count("client"), self.x.db.one("SELECT sum(n) AS n FROM fail")["n"], self.count("finding"))
        self.g.asked.clear()
        start = time.perf_counter()
        self.go(3)
        self.assertLess(time.perf_counter() - start, 40)
        self.assertEqual((self.count("part"), self.count("client"), self.x.db.one("SELECT sum(n) AS n FROM fail")["n"], self.count("finding")), before, "nothing twice")
        self.assertLess(len(self.g.asked), 200, "requests in three rounds")

        start = time.perf_counter()
        o = self.call("")
        self.assertLess(time.perf_counter() - start, 3)
        self.assertEqual((o["sums"]["devices"], o["sums"]["ports"]), (110, 1686))
        by = {n["name"]: n for n in o["nets"]}
        self.assertNotIn(by["New building"]["status"], ("healthy", "problem"), "a network without devices is neither healthy nor broken")
        self.assertEqual(o["wireless"]["sum"]["n"], 854)
        self.assertEqual(o["wireless"]["clients"][0]["mac"], BAD)

        ap = self.x.db.by_ref("dev")[self.bad]
        d = self.call("/failures", net=ap["data"]["net"], ap=ap["id"])
        self.assertIn("approximately 99%", d["says"])
        one = self.call("/failures/one", net=ap["data"]["net"], mac=BAD)
        self.assertEqual((one["known"], one["inventory"], one["matches"]), (None, False, []))

        kinds = {r["kind"] for r in self.x.db.all("SELECT kind FROM finding WHERE ended IS NULL")}
        self.assertLessEqual({"wifi", "client"}, kinds)
        for r in self.call("/devices/%d/signals" % ap["id"])["rows"]:
            self.assertEqual(r["weak"], False)
            self.assertTrue(r["signal"] == "ok" or r["snr"] is None and r["why"])

        pages = [self.call("/" + p) for p in ("networks", "devices", "ports", "aps", "clients", "alerts", "uplinks", "firmware", "sync", "failures", "review")] + [o, one, d]
        text = str(pages)
        for word in (KEY, "<script", "<a href", "onclick"):
            self.assertNotIn(word, text)
        self.assertEqual(self.call("/alerts", state="active", source="meraki")["total"], 4)
        self.assertEqual(sorted(a["name"].split(": ")[1] for a in self.call("/alerts", state="active", source="netmedic")["rows"]), ["connection speed mismatch"] * 5 + ["one client causes most of the failed connections"])
        self.assertEqual(self.call("/clients")["total"], 800)
        self.assertEqual(self.call("/clients", q="Client 766")["total"], 1)

        for k in ("devices", "ports", "wan", "wifi", "alerts", "failures"):          # also with findings, alerts and failures in them
            r = reporting.make(self.app, ADMIN, "meraki-" + k, lambda f: {"period": "7d", "hide": "0"}.get(f, ""), self.clock)
            words = str(r)
            self.assertNotRegex(words, r"<script|<a href|onclick", k)
            if k == "wifi":
                self.assertIn("What NetMedic recognized", words)
            if k == "failures":
                self.assertIn("approximately 99%", words)

    def test_a_part_that_fails_does_not_stop_the_rest(self):
        self.g.broken["N_2/clients"] = 500
        self.g.hidden.append("/wireless/failedConnections")
        self.x.run()
        self.x.also(self.clock)
        self.assertEqual(self.count("part", "kind = 'dev' AND gone IS NULL"), 110)
        self.assertGreater(self.count("client"), 300)
        self.assertEqual(self.count("client", "net = 'N_2'"), 0)
        self.assertFalse(merakisync.standing(self.x, self.clock)["text"] == "Disconnected")
        self.assertIsNone(self.call("/failures")["sum"])

    def test_the_limit_of_requests(self):
        self.g.limit, self.g.wait = 3, "1"
        from unittest import mock
        with mock.patch("netmedic.meraki_api.Budget.hold"):
            self.x.run()
        self.assertEqual(self.count("part", "kind = 'dev' AND gone IS NULL"), 110)


if __name__ == "__main__":
    unittest.main()
