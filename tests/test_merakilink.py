#!/usr/bin/env python3
"""Cisco Meraki in the rest of NetMedic: devices of the list, incidents, warnings, the map and What Changed. Everything is simulated."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim_meraki as sim  # noqa: E402
from netmedic import inventory, meraki, meraki_api, merakiwatch, profile, settings, topology, unify  # noqa: E402
from sim_meraki import AP1, KEY, LAPTOP, MX1, PC, PHONE, PRINTER, SW1, SW2, SW3  # noqa: E402
from test_virtual import Box  # noqa: E402
from test_virtwatch import ADMIN, Whole  # noqa: E402


class Office(Whole):
    """A complete NetMedic that is connected with a simulated Meraki."""

    def setUp(self):
        for p in (mock.patch.object(meraki, "Vault", Box), mock.patch.object(meraki_api.Budget, "turn", lambda s: None)):
            p.start()
            self.addCleanup(p.stop)
        super().setUp()
        self.x = self.links.services["meraki"]
        self.g = sim.sample()
        self.addCleanup(self.g.close)
        self.sims = [self.x]
        self.x.save({"on": True, "url": self.g.url, "key": KEY, "clients": 10})

    def go(self, minutes=1, step=300):
        for _ in range(minutes):
            self.x.run()
            self.assertIsNone(self.x.state()["error"])
            self.x.also(self.clock)
            self.app.depends.graph = __import__("netmedic.depends", fromlist=["build"]).build(self.app, self.clock)
            self.app.depends.due = 9e18
            with mock.patch.object(self.m, "_test"):
                self.m.sync(settings.current(), self.clock)
            self.x.watch.said = set()
            for _ in range(6):
                self.clock += step / 6.0
                self.x.also(self.clock)
                with self.m.lock:
                    self.m.mind.next = 0
                    self.m.mind.tick(settings.current(), self.clock)
                    self.m.alerts.tick(self.m, settings.current(), self.clock)

    def joined(self):
        self.x.watch.pairs = (0.0, {})
        return {d: p["ref"] for d, p in merakiwatch.joined(self.links).items()}

    def serial(self, device, text):
        """GLPI knows this serial number."""
        born = self.links.born()[device]
        self.links.db.write(("INSERT INTO fact (device, born, field, value, source, ref, time, synced, who, chosen) VALUES (?, ?, 'serial', ?, 'glpi', '1', 1, 1, '', 0)", (device, born, text)))


class Matching(Office):
    def test_by_serial_number_and_hardware_address(self):
        a, b, c = self.device("Closet switch"), self.device("Another name", mac="00:00:5e:00:53:13"), self.device("Floor 1")
        self.serial(a, "q2aa 0001 0002")
        self.go()
        self.assertEqual(self.joined(), {a: SW2, b: SW3}, "the same name alone is not enough")
        self.assertEqual({r["how"] for r in self.links.db.all("SELECT how FROM link WHERE service = 'meraki'")}, {"serial", "mac"})
        rows = {r["ref"]: r for r in unify.plan(self.links, "meraki", merakiwatch.things(self.x))["rows"]}
        self.assertEqual((rows[SW2]["do"], rows[SW1]["do"]), ("known", "new"))
        self.assertEqual(self.m.store.one("SELECT name FROM device WHERE id = ?", a)["name"], "Closet switch", "what somebody has entered stays")
        self.assertTrue(c)

    def test_a_name_alone_waits_for_somebody(self):
        a = self.device("Core switch")
        self.go()
        self.assertEqual(self.joined(), {})
        row = next(r for r in unify.plan(self.links, "meraki", merakiwatch.things(self.x))["rows"] if r["ref"] == SW1)
        self.assertEqual((row["do"], row["device"], row["why"]), ("join", a, "same name"))

    def test_signs_that_contradict_each_other(self):
        a, b = self.device("One"), self.device("Two", mac="00:00:5e:00:53:12")
        self.serial(a, SW2)
        self.go()
        self.assertEqual(self.joined(), {})
        row = next(r for r in unify.plan(self.links, "meraki", merakiwatch.things(self.x))["rows"] if r["ref"] == SW2)
        self.assertEqual((row["do"], [c[0] for c in row["choices"]]), ("ask", [a, b]))

    def test_new_devices_are_only_added_when_somebody_wants_it(self):
        self.go()
        self.assertEqual(self.m.store.one("SELECT count(*) AS n FROM device")["n"], 0)
        a = self.device("Core switch")
        self.x.save({"auto_add": True, "places": [{"net": "N_1", "place": "Head office"}]})
        self.go()
        rows = {d["name"]: d for d in self.m.store.all("SELECT * FROM device")}
        self.assertEqual(len(rows), 8, "one of them is not clear and waits")
        self.assertEqual((rows["Floor 1"]["category"], rows["Floor 1"]["location"], rows["Floor 1"]["address"], rows["Firewall A"]["category"]), ("switch", "Head office", "192.0.2.12", "router"))
        self.go(3)
        self.assertEqual(self.m.store.one("SELECT count(*) AS n FROM device")["n"], 8, "no second one, however often it is read")
        self.assertNotIn(a, self.joined())

    def test_what_the_device_page_says(self):
        a = self.device("Closet", mac="00:00:5e:00:53:12")
        self.go()
        self.assertIn("meraki", inventory.badges(self.links)[a])
        d = profile.build(self.app, ADMIN, a, self.clock)
        rows = {r["key"]: (r["value"], r["source"]) for r in d["rows"]}
        self.assertEqual((rows["maker"], rows["model"], rows["serial"]), (("Cisco Meraki", "Cisco Meraki"), ("MS225-24P", "Cisco Meraki"), (SW2, "Cisco Meraki")))


class Watching(Office):
    def test_a_switch_fails_and_comes_back(self):
        a = self.device("Floor one", mac="00:00:5e:00:53:12")
        self.go()
        self.assertEqual(self.cases(), [])
        self.assertEqual(sum(t.kind == "mdevice" for t in self.m.targets.values()), 8)
        self.g.devices[SW2]["status"] = self.g.devices[AP1]["status"] = "offline"
        self.go(2)
        found = self.cases()
        self.assertEqual([(c["name"], c["end"]) for c in found], [("Floor 1", None)], "the access point behind it belongs to the same incident")
        self.assertEqual(merakiwatch.device_of(self.links, found[0]["root"]), a)
        self.g.devices[SW2]["status"] = self.g.devices[AP1]["status"] = "online"
        self.go(2)
        self.assertEqual(self.cases("end IS NULL"), [])

    def test_uplink_and_vpn(self):
        self.go()
        self.g.devices[MX1]["uplinks"][0].update(status="failed")
        self.g.vpn["N_2"]["merakiVpnPeers"][0]["reachability"] = "unreachable"
        self.go(2)
        self.assertEqual(sorted(c["name"] for c in self.cases("end IS NULL")), ["Branch North", "Firewall A, WAN1"])
        self.assertEqual([t.kind for t in self.m.targets.values() if t.key.startswith("mwan")], ["mwan"] * 5)

    def test_a_poor_uplink(self):
        self.go()
        self.g.devices[MX1]["uplinks"][0].update(loss=12.0, delay=200.0)
        self.go(2)
        t = next(t for t in self.m.targets.values() if t.name == "Firewall A, WAN1")
        self.assertTrue(t.slow and not t.down)

    def test_the_spare_appliance(self):
        self.go(1)
        warned = lambda: [k for k, w in merakiwatch.warnings(self.x, settings.current(), self.clock).items() if k.startswith("meraki:spare")]          # noqa: E731
        said = lambda: next(iter(w["title"] for k, w in merakiwatch.warnings(self.x, settings.current(), self.clock).items() if k.startswith("meraki:spare")))          # noqa: E731
        self.assertEqual(warned(), [])
        self.g.devices[sim.MX2]["status"] = "offline"
        self.go(1)
        self.assertIn("Firewall B, the spare appliance, is offline", said())
        self.g.devices[sim.MX2]["status"], self.g.devices[sim.MX1]["status"] = "online", "offline"
        self.go(1)
        self.assertIn("Firewall B is in use", said())
        self.g.devices[sim.MX1]["status"] = "online"
        self.go(1)
        self.assertEqual(warned(), [])

    def test_an_uplink_that_never_worked_is_none(self):
        self.g.devices[MX1]["uplinks"][1].update(status="not connected")
        self.go()
        self.assertNotIn("Firewall A, WAN2", [t.name for t in self.m.targets.values()])

    def test_a_silent_meraki_is_no_outage(self):
        self.go()
        self.g.broken = {".": 500}
        for _ in range(8):
            self.x.run()
            self.clock += 900
            self.x.also(self.clock)
            with mock.patch.object(self.m, "_test"):
                self.m.sync(settings.current(), self.clock)
        self.assertEqual(self.cases(), [])
        self.assertEqual(self.x.state()["status"], "problem")

    def test_not_watched_when_turned_off(self):
        self.go()
        self.x.save({"incidents": False})
        self.go()
        self.assertEqual([t for t in self.m.targets.values() if t.kind[0] == "m"], [])
        self.x.save({"incidents": True})
        self.go()
        self.assertTrue(self.x.watch.targets)
        self.x.save({"on": False})
        self.links.tick(settings.current(), self.clock)
        self.assertEqual(self.x.watch.targets, [])

    def test_early_warnings(self):
        self.g.devices[AP1]["busy"] = {"5": 91.0}
        self.g.devices[AP1]["tries"] = {"assoc": 0, "auth": 60, "dhcp": 2, "dns": 0, "success": 38}
        self.g.devices[SW3]["ports"]["7"].update(status="Connected", errors=["Very high proportion of CRC errors"])
        self.g.licence["expirationDate"] = "Jan 9, 2020 UTC"
        self.go()
        self.x.watch.warn(self.clock)
        found = {w["key"].split(":")[1]: w for w in self.m.store.all("SELECT * FROM warning WHERE ended IS NULL AND key LIKE 'meraki:%'")}
        self.assertEqual(set(found), {"busy", "failed", "find", "licence"})
        self.assertIn("signing in", found["failed"]["text"])
        self.assertIn("Very high proportion of CRC errors", found["find"]["text"])
        self.assertIn("port 7", found["find"]["title"])


class Picture(Office):
    def edges(self):
        return {(e["a"], e["b"]): e for e in topology.build(self.app, ADMIN, self.clock)["edges"]}

    def test_the_map(self):
        phone, pc, printer, laptop = self.device("Desk phone", mac=PHONE), self.device("Reception PC", mac=PC), self.device("Hall printer", mac=PRINTER), self.device("Laptop 7", mac=LAPTOP)
        self.go()
        m = {ref: "m:%d" % p["id"] for ref, p in self.x.db.by_ref("dev").items()}
        d = topology.build(self.app, ADMIN, self.clock)
        kinds = {n["id"]: (n["kind"], n["location"], n["status"]) for n in d["nodes"]}
        self.assertEqual((kinds[m[SW1]], kinds[m[MX1]], kinds[m[AP1]]), (("core", "Main office", "healthy"), ("firewall", "Main office", "healthy"), ("access_point", "Main office", "healthy")))
        e = {frozenset((x["a"], x["b"])): x for x in d["edges"]}
        to = lambda a, b: e.get(frozenset((a, b)))          # noqa: E731
        k = lambda n: "device:%d" % n          # noqa: E731
        self.assertEqual((to(m[SW1], m[SW2])["basis"], to(m[SW1], m[SW2])["ports"][m[SW1]], to(m[SW1], m[SW2])["ports"][m[SW2]], to(m[SW1], m[SW2])["speed"]), ("verified", ["1"], ["25"], 10 ** 10))
        self.assertEqual((to(m[SW2], k(phone))["basis"], to(m[SW2], k(phone))["ports"][m[SW2]]), ("verified", ["12"]), "the phone has introduced itself")
        self.assertIsNone(to(m[SW2], k(pc)), "the computer is not directly at the switch")
        self.assertEqual(to(k(phone), k(pc))["basis"], "inferred")
        self.assertIn("probably connected behind it", to(k(phone), k(pc))["why"][0])
        self.assertEqual((to(m[SW2], k(printer))["basis"], to(m[AP1], k(laptop))["basis"], to(m[MX1], "internet")["basis"]), ("verified",) * 3)

    def test_two_at_one_port_without_an_introduction(self):
        phone, pc = self.device("Desk phone", mac=PHONE), self.device("Reception PC", mac=PC)
        self.g.devices[SW2]["ports"]["12"]["lldp"] = []
        self.go()
        m = "m:%d" % self.x.db.by_ref("dev")[SW2]["id"]
        e = {frozenset((x["a"], x["b"])): x for x in topology.build(self.app, ADMIN, self.clock)["edges"]}
        for d in (phone, pc):
            self.assertEqual(e[frozenset((m, "device:%d" % d))]["basis"], "inferred")

    def test_the_router_of_this_server_is_the_appliance(self):
        self.go()
        mx = "m:%d" % self.x.db.by_ref("dev")[MX1]["id"]
        self.assertEqual(merakiwatch.router(self.links, "192.0.2.1"), mx)
        self.assertIsNone(merakiwatch.router(self.links, "192.0.2.200"))


class Changes(Office):
    def rows(self):
        return [(r["kind"], r["part"], r["before"], r["after"], r["name"]) for r in self.m.store.all("SELECT * FROM trail WHERE source = 'meraki' ORDER BY id")]

    def test_what_changed(self):
        self.device("Hall printer", mac=PRINTER)
        self.go(2)
        self.assertEqual(self.rows(), [])
        self.g.pull(SW2, 24)
        self.g.plug(SW3, 7, vlan=30)
        self.g.client("N_1", PRINTER, "PRN-HALL", "192.0.2.77", SW3, "7", "30")
        self.g.devices[SW2]["ports"]["12"]["voiceVlan"] = 99
        self.g.devices[SW2]["edited"] = True
        self.clock += 3600
        self.go()
        self.assertEqual(self.rows(), [("vlan", "Voice VLAN of port 12", "20", "99", "Floor 1"), ("port", "Switch port", "port 24 of Floor 1", "port 7 of Floor 1 B", "Hall printer")])


if __name__ == "__main__":
    unittest.main(verbosity=2)
