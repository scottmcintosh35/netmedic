#!/usr/bin/env python3
"""Wireless clients of Cisco Meraki: who fails to connect and why, signals that are missing, names, and possible assets. Everything is simulated."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from meraki_case import Case  # noqa: E402
from netmedic import early, makers, merakifail, merakifind, merakiradio, reporting, tickettext  # noqa: E402
from netmedic.core import UserError  # noqa: E402
from netmedic.merakiread import moment, tried  # noqa: E402
from sim_meraki import AP1, AP2, LAPTOP, PC, PRINTER  # noqa: E402
from test_virtpages import Call  # noqa: E402
from test_virtwatch import ADMIN  # noqa: E402

LOST, OTHER, PHONE2 = "00:00:5e:00:63:01", "00:00:5e:00:63:02", "02:00:5e:00:63:03"


class Failing(Case):
    def setUp(self):
        super().setUp()
        self.g.fails = {}

    def flood(self):
        """One device with an old password: 840 + 9 failures; five others fail once."""
        self.g.fail("N_1", LOST, AP1, 840)
        self.g.fail("N_1", LOST, AP1, 9, "assoc", "Association fail", every=3000)
        for i in range(5):
            self.g.fail("N_1", "00:00:5e:00:64:%02x" % i, AP1, 1, "dhcp", "DHCP timeout", last=4000 + i)
        self.g.devices[AP1]["tries"] = {"assoc": 9, "auth": 840, "dhcp": 5, "dns": 0, "success": 310}

    def fails(self, **q):
        return self.call("/failures", **q)

    def ap(self, serial=AP1):
        return self.x.db.by_ref("dev")[serial]["id"]

    def test_leading_client_has_a_different_reason(self):
        self.g.fail("N_1", LOST, AP1, 30, "dns", "DNS timeout")
        self.g.fail("N_1", LOST, AP1, 25, "assoc", "Association fail")
        self.g.fail("N_1", OTHER, AP1, 45)
        self.go()
        d = self.fails(net="N_1", ap=self.ap())
        self.assertEqual(d["sum"]["reason"], "psk")
        self.assertIn("name lookup", d["says"])
        finding = next(x for x in self.call("/devices/%d" % self.ap())["findings"] if x["kind"] == "wifi")
        self.assertEqual(finding["checks"], merakifail.WHY["dns"][3])
        report = str(reporting.make(self.app, ADMIN, "meraki-failures", lambda f: {"period": "7d", "hide": "0"}.get(f, ""), self.clock))
        self.assertIn(merakifail.WHY["dns"][3][0], report)
        self.assertNotIn(merakifail.WHY["psk"][3][0], report, "the report advises the same as the pages")

    def test_equal_counts_have_no_leader(self):
        for mac in (LOST, OTHER):
            self.g.fail("N_1", mac, AP1, 15)
        self.go()
        self.assertIn("2 clients account", self.fails(net="N_1")["says"])

    def test_unknown_steps_stay_unknown(self):
        for step in (None, "futureStep"):
            e = tried([dict(ts="2026-12-29T00:00:01Z", failureStep=step, clientMac=LOST)])[0]
            self.assertEqual(e["step"], "unknown")
            if step:
                self.assertIn(step.lower(), e["type"].lower())
            g = merakifail.add_up([dict(e, first=1, last=2, n=10, net="N_1")], lambda r: 0)[0]
            self.assertEqual(merakifail.main_reason(g), ("unknown", 10))
            self.assertIn("event log", merakifail.sentence(g))

    def test_live_filters_match_groups(self):
        self.flood()
        self.go()
        for q in (LOST.upper().replace(":", "-"), LOST.replace(":", ""), "5E0063"):
            f = dict(net="N_1", q=q, step="assoc", least="9")
            self.assertEqual(self.fails(**f)["sum"]["n"], 9)
            self.assertEqual(self.call("/failures/single", **f)["total"], 9)
            f["least"] = "10"
            self.assertIsNone(self.fails(**f)["sum"])
            self.assertEqual(self.call("/failures/single", **f)["total"], 0)
        self.assertEqual(self.call("/failures/single", net="N_1", least="2", step="dhcp")["total"], 0)

    def test_one_client_causes_nearly_everything(self):
        self.flood()
        self.go()
        d = self.fails(net="N_1", ap=self.ap())
        self.assertEqual(d["says"], "One client accounts for approximately 99% of wireless connection failures on this access point. Check the client's saved wireless credentials before troubleshooting the access point.")
        self.assertEqual((d["sum"]["n"], d["sum"]["clients"], d["rows"][0]["mac"], d["rows"][0]["n"], d["rows"][0]["share"]), (854, 6, LOST, 849, 99))
        self.assertEqual((d["tries"]["failed"], d["tries"]["success"], d["tries"]["percent"], d["notes"]), (854, 310, 73.4, []))
        self.assertEqual(d["rows"][0]["reason"], "psk")
        self.assertIn("seconds", d["rows"][0]["often"])
        self.assertEqual(sum(n for _, n in d["curve"]["points"]), 854)
        found = self.call("/devices/%d" % self.ap())["findings"]
        self.assertEqual([f["kind"] for f in found], ["wifi"])
        self.assertIn("one client causes most", found[0]["title"])
        self.assertNotIn("attack", str(found).lower())
        self.x.watch.warn(self.clock)
        w = [x for x in self.m.store.all("SELECT * FROM warning WHERE ended IS NULL AND key LIKE 'meraki:%'")]
        self.assertEqual(len(w), 1, [x["title"] for x in w])

    def test_measured_and_unrecognized_warnings(self):
        self.flood()
        self.go()
        self.x.watch.warn(self.clock)
        warning = self.m.store.one("SELECT id, basis FROM warning WHERE key LIKE 'meraki:find:%'")
        self.assertEqual(warning["basis"], "measured")

        def visible(technical):
            return [row for row in early.view(self.m, technical, self.clock)["warnings"] if row["id"] == warning["id"]]

        self.assertEqual(visible(True)[0]["basis_text"], "Inferred from measurements")
        self.assertFalse(visible(False))
        self.m.store.write(("UPDATE warning SET basis = ?, ended = ? WHERE id = ?", ("future", self.clock, warning["id"])))
        self.assertEqual(visible(True)[0]["basis_text"], "Source unknown")
        self.assertFalse(visible(False))

    def test_a_share_needs_the_same_records(self):
        self.flood()
        self.g.devices[AP1]["tries"] = {"assoc": 0, "auth": 3000, "dhcp": 0, "dns": 0, "success": 100}
        self.go()
        d = self.fails(net="N_1", ap=self.ap())
        self.assertTrue(any("Shares are computed from the records alone" in t for t in d["notes"]), d["notes"])
        self.assertTrue(any(k == "Uncertain" for k, _ in self.call("/devices/%d" % self.ap())["findings"][0]["measured"]))

    def test_many_clients_are_a_common_cause(self):
        for i in range(12):
            self.g.fail("N_1", "00:00:5e:00:64:%02x" % i, (AP1, AP2)[i % 2], 8, "dhcp", "DHCP timeout")
        self.go()
        d = self.fails(net="N_1")
        self.assertIn("12 different clients", d["says"])
        self.assertIn("no address (dhcp)", d["says"])
        kinds = {r["kind"]: r["severity"] for r in self.x.db.all("SELECT kind, severity FROM finding WHERE ended IS NULL")}
        self.assertEqual(kinds.get("ssid"), "problem", kinds)
        self.assertNotIn("client", kinds)

    def test_filters_and_groups(self):
        self.flood()
        self.g.fail("N_1", OTHER, AP2, 30, "auth", "802.1X auth fail", ssid=1)
        self.go()
        self.assertEqual(self.fails(net="N_1", ap=self.ap(AP2))["sum"]["n"], 30, "only what belongs to the access point")
        self.assertEqual(self.fails(net="N_2")["sum"], None)
        self.assertEqual(self.fails(org="200")["sum"], None)
        self.assertEqual(self.fails(ssid="1")["sum"]["n"], 30)
        self.assertEqual(self.fails(step="assoc")["sum"]["n"], 9)
        self.assertEqual(self.fails(reason="radius")["rows"][0]["mac"], OTHER)
        self.assertEqual({r["mac"] for r in self.fails(least="20")["rows"]}, {LOST, OTHER})
        self.assertEqual(self.fails(q="0000.5e00.6302")["sum"]["n"], 30)
        self.assertEqual(self.fails(mac="00-00-5E-00-63-02")["sum"]["n"], 30)
        self.assertEqual(self.fails(maker="nobody")["sum"], None)
        self.assertEqual([r["apid"] for r in self.fails(by="ap")["rows"]], [self.ap(), self.ap(AP2)])
        self.assertEqual(self.fails(by="ssid")["total"], 2)
        self.assertEqual(self.fails(by="reason")["rows"][0]["type"], "WPA-PSK auth fail")
        self.assertIsNone(self.fails(step="assoc")["tries"], "other numbers must not be compared with it")
        now = int(self.clock)
        self.assertEqual(self.fails(**{"from": str(now - 7 * 86400), "to": str(now)})["window"][2], False)
        for bad in ({"range": "1y"}, {"by": "x"}, {"from": str(now), "to": str(now - 9)}):
            self.assertRaises(UserError, self.fails, **bad)

    def test_single_failures(self):
        self.flood()
        self.go()
        d = self.call("/failures/single", net="N_1", ap=self.ap(), step="dhcp")
        self.assertEqual((d["total"], d["rows"][0]["type"]), (5, "DHCP timeout"))
        self.assertRaises(UserError, self.call, "/failures/single")

    def test_nothing_is_counted_twice(self):
        self.flood()
        self.go()
        self.x.db.write(("UPDATE job SET tried = 0 WHERE name = 'failures'", ()))
        self.go()
        self.assertEqual(self.x.db.one("SELECT sum(n) AS n FROM fail")["n"], 854)

    def test_a_client_that_was_never_connected(self):
        self.flood()
        self.go()
        d = self.call("/failures/one", net="N_1", mac=LOST)
        self.assertEqual((d["sum"]["n"], d["known"], d["inventory"], d["device"]), (849, None, False, None))
        self.assertEqual([r["n"] for r in d["reasons"]], [840, 9])
        self.assertTrue(any("saved wireless credentials" in t for t in d["checks"]))
        text = merakifail.Failures(self.view()).text("N_1", LOST)
        self.assertIn("No matching inventory record. This device may have attempted to connect without completing authentication.", text)
        self.assertNotIn("0123456789abcdef", text)
        self.assertRaises(UserError, self.call, "/failures/one", net="N_1", mac="00:00:5e:00:63:77")
        f = tickettext.facts(self.links, "warning", str(d["ticket"]), self.clock)
        self.assertTrue(any("849" in t for t in f["found"]), f["found"])
        self.assertIn("Hardware address", " ".join(f["found"]))

    def view(self):
        from netmedic.merakiview import View
        return View(self.app, self.clock, True)

    def test_a_name_and_a_note(self):
        self.flood()
        self.go()
        self.post("/who/name", {"mac": LOST, "name": "Label printer in the hall"})
        self.post("/who/note", {"mac": LOST, "text": "Asked for it on site"})
        d = self.call("/failures/one", net="N_1", mac=LOST)
        self.assertEqual((d["name"], d["from"], d["words"][0]["text"]), ("Label printer in the hall", "Entered in NetMedic", "Asked for it on site"))
        self.assertEqual(self.fails(q="label printer")["sum"]["n"], 849)
        self.post("/who/name", {"mac": LOST, "name": ""})
        self.assertNotEqual(self.call("/failures/one", net="N_1", mac=LOST)["name"], "Label printer in the hall")

    def test_overview(self):
        self.flood()
        self.go()
        w = self.call("")["wireless"]
        self.assertEqual((w["sum"]["n"], w["clients"][0]["mac"], w["clients"][0]["share"]), (854, LOST, 99))

    def test_elsewhere_in_netmedic(self):
        """The page of the device, tickets, outages and reports know it too."""
        self.flood()
        self.go()
        store = self.m.store
        store.write(("INSERT INTO device (name, category, address, mac, ip, state, source, created) VALUES ('Scanner', 'other', '192.0.2.77', ?, '192.0.2.77', 'known', 'hand', ?)", (LOST, self.clock)))
        n = store.one("SELECT id FROM device WHERE name = 'Scanner'")["id"]
        self.assertEqual({f["kind"] for f in self.call("/about", device=str(n))["rows"]}, {"client", "wifi"})
        self.assertEqual(len(self.call("/about", address="192.0.2.77")["rows"]), 2)
        self.assertEqual(self.call("/about", address="192.0.2.99")["rows"], [])
        store.write(("DELETE FROM device WHERE id = ?", (n,)))
        from netmedic import finder
        hits = [r for g in finder.search(Call(self.app, ADMIN, "", {}, None, self.clock), "0000.5e00.6301")["groups"] for r in g["rows"]]
        self.assertTrue(any("one=1" in (r["link"] or "") for r in hits), hits)
        store.write(("INSERT INTO device (id, name, category, address, mac, ip, state, source, created) VALUES (?, 'Scanner', 'other', '192.0.2.77', ?, '192.0.2.77', 'known', 'hand', ?)", (n, LOST, self.clock)))
        self.assertTrue(any("Cisco Meraki" in t for t in tickettext.facts(self.links, "device", str(n), self.clock)["found"]))
        self.assertEqual(self.call("/failures/one", net="N_1", mac=LOST)["name"], "Scanner")

    def test_records_that_may_not_be_read(self):
        self.g.hidden.append("/wireless/failedConnections")
        self.g.devices[AP1]["tries"] = {"assoc": 0, "auth": 90, "dhcp": 0, "dns": 0, "success": 10}
        self.go()
        d = self.fails(net="N_1")
        self.assertIsNone(d["sum"])
        self.assertIn("reading access", d["read"]["bad"][0]["text"])
        self.x.watch.warn(self.clock)
        w = self.m.store.one("SELECT * FROM warning WHERE key LIKE 'meraki:failed:%'")
        self.assertIn("not known whether this is one client or many", w["text"])


class Signals(Case):
    def rows(self):
        return {r["mac"]: r for r in self.call("/devices/%d/signals" % self.x.db.by_ref("dev")[AP1]["id"])["rows"]}

    def ref(self, mac=LAPTOP):
        return next(c["id"] for c in self.g.clients["N_1"] if c["mac"] == mac)

    def test_a_value(self):
        self.go()
        r = self.rows()[LAPTOP]
        self.assertEqual((r["signal"], r["quality"], r["band"], r["channel"], r["ap"]), ("ok", "Good", "5", 36, "AP Lobby"))
        self.assertTrue(r["at"] and r["rssi"] < 0)

    def test_empty_values_are_never_weak(self):
        self.g.signals = {self.ref(): None, LAPTOP: None}
        self.go()
        r = self.rows()[LAPTOP]
        self.assertEqual((r["signal"], r["snr"], r["rssi"], r["weak"], r["quality"]), ("none", None, None, False, ""))
        self.assertIn("Other clients", r["why"])

    def test_a_model_without_values(self):
        self.g.signals = {self.ref(): None, LAPTOP: None, AP1: None}
        self.go()
        r = self.rows()[LAPTOP]
        self.assertEqual((r["signal"], r["signal_text"]), ("unsupported", "Unsupported by this model"))
        self.assertIn("MR46", r["why"])

    def test_the_hardware_address_helps(self):
        self.g.signals = {self.ref(): None, LAPTOP: [(33, -58, 9)]}
        self.go()
        self.assertEqual(self.rows()[LAPTOP]["snr"], 33)

    def test_an_old_value(self):
        self.g.signals = {self.ref(): [(12, -80, 600)]}
        self.go()
        r = self.rows()[LAPTOP]
        self.assertEqual((r["signal"], r["snr"], r["signal_text"]), ("old", 12, "No recent measurement"))

    def test_reasons_of_a_refusal(self):
        self.go()
        self.x.answers.clear()
        self.g.hidden.append("/wireless/signalQualityHistory")
        self.assertEqual(self.rows()[LAPTOP]["signal"], "denied")
        self.g.hidden.clear()
        self.x.answers.clear()
        self.g.broken["/wireless/signalQualityHistory"] = 500
        self.assertEqual(self.rows()[LAPTOP]["signal"], "away")

    def test_a_new_client_has_to_wait(self):
        ask = lambda path, q: []          # noqa: E731
        c = {"net": "N_1", "ref": "k1", "mac": LAPTOP, "first": 10000}
        self.assertEqual(merakiradio.measure(ask, c, None, 10100, moment)["state"], "waiting")
        self.assertEqual(merakiradio.measure(ask, c, None, 99000, moment)["state"], "none")

    def test_read_in_the_background(self):
        self.go()
        self.assertTrue(self.x.db.one("SELECT snr FROM signal WHERE mac = ?", LAPTOP)["snr"])
        self.x.save(dict({k: v for k, v in self.x.set.items() if k != "key"}, signals=0, failures=0, packets=0))
        self.g.asked.clear()
        self.go(3)
        self.assertFalse([a for a in self.g.asked if "signalQuality" in a[1] or "failedConn" in a[1] or "/packets" in a[1]])


class Names(Case):
    def one(self, mac):
        return next(r for r in self.call("/clients", q=mac)["rows"] if r["mac"] == mac)

    def test_numbers_are_no_names(self):
        self.assertFalse(makers.telling("f0a1b2c3-0000-4000-8000-0123456789ab"))
        self.assertFalse(makers.telling("00:00:5E:00:53:01"))
        self.assertFalse(makers.telling("00005e005301"))
        self.assertTrue(makers.telling("LAPTOP-7"))

    def test_where_a_name_comes_from(self):
        self.g.client("N_1", OTHER, "f0a1b2c3-0000-4000-8000-0123456789ab", "192.0.2.9", AP1, "", "1", "Staff")
        self.g.client("N_1", PHONE2, PHONE2, "192.0.2.10", AP1, "", "1", "Staff")
        self.go()
        r = self.one(OTHER)
        self.assertEqual((r["name_from"], r["raw"][0]), ("Manufacturer of the network card", "f0a1b2c3-0000-4000-8000-0123456789ab"))
        r = self.one(PHONE2)
        self.assertEqual((r["name"], r["maker"], r["random"]), (PHONE2, "Randomized address", True))
        self.assertEqual(self.one(LAPTOP)["name_from"], "Cisco Meraki")
        rows = self.call("/clients", sort="name")["rows"]
        self.assertEqual([r["name"].lower() for r in rows], sorted(r["name"].lower() for r in rows))

    def assets(self, **more):
        a = lambda **x: dict({"kind": "Printer", "name": "Printer", "host": "", "label": "", "user": "", "maker": "", "model": "", "serial": "", "asset": "", "os": "", "type": "", "status": "", "location": "", "department": "", "nics": []}, **x)          # noqa: E731
        nic = lambda mac, *ips: {"name": "", "mac": mac, "ips": list(ips), "host": "", "kind": "", "virtual": False}          # noqa: E731
        self.links.services["glpi"].assets = lambda: {"Printer:1": a(name="Copier A", maker="ICANN Copiers", location="Main office"), "Printer:2": a(name="Copier B", maker="ICANN Copiers", location="Elsewhere"), "Printer:3": a(name="Copier C", maker="Other", location="Main office", nics=[nic("00:00:5e:00:63:00")]),
                                                      "Computer:4": a(kind="Computer", name="Laptop of the front desk", host="FRONT", nics=[nic(LAPTOP), nic(PC)])}
        type(self.links.services["glpi"]).on
        self.links.services["glpi"].set["on"] = True

    def test_possible_assets_are_never_joined(self):
        self.assets()
        self.g.fail("N_1", LOST, AP1, 200)
        self.x.save(dict({k: v for k, v in self.x.set.items() if k != "key"}, places=[{"net": "N_1", "place": "Main office"}]))
        self.go()
        d = self.call("/failures/one", net="N_1", mac=LOST)
        by = {m["ref"]: m for m in d["matches"]}
        self.assertIn("Printer:1", by)
        self.assertNotIn("Printer:2", by, "the manufacturer alone is not enough")
        self.assertIn("USB", " ".join(by["Printer:1"]["no"]))
        self.assertIn("right beside", " ".join(by["Printer:3"]["why"]))
        self.assertFalse(d["inventory"])
        self.assertNotIn("Copier", d["name"])
        self.assertNotIn("confirmed", {m["sure"] for m in d["matches"]})
        self.post("/who/asset", {"mac": LOST, "ref": "Printer:3", "yes": True})
        d = self.call("/failures/one", net="N_1", mac=LOST)
        self.assertEqual((d["name"], d["from"], d["matches"][0]["sure"], d["inventory"]), ("Copier C", "GLPI", "confirmed", True))
        self.post("/who/asset", {"mac": LOST, "ref": "Printer:3", "yes": False})
        d = self.call("/failures/one", net="N_1", mac=LOST)
        self.assertNotIn("Printer:3", {m["ref"] for m in d["matches"]})

    def test_several_addresses_of_one_asset(self):
        self.assets()
        self.go()
        self.assertEqual((self.one(LAPTOP)["name_from"], self.one(PC)["name"]), ("GLPI", "Laptop of the front desk"))

    def test_a_confirmed_name_is_better_than_that_of_meraki(self):
        self.go()
        self.post("/who/name", {"mac": PRINTER, "name": "Our printer"})
        self.assertEqual(self.one(PRINTER)["name"], "Our printer")
        self.assertRaises(UserError, self.post, "/who/asset", {"mac": PRINTER, "ref": "Printer:77", "yes": True})


if __name__ == "__main__":
    unittest.main()
