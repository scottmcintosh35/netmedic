#!/usr/bin/env python3
"""The network map and the page of one device: every connection and every value says where it is known from, and nothing is made up."""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netmedic import devices, profile, topology  # noqa: E402
from netmedic.core import UserError  # noqa: E402
from netmedic.permissions import person  # noqa: E402
from test_about import SECRETS, Everything  # noqa: E402
from test_look import Look  # noqa: E402

ADMIN, READER = person("Ada", "administrator"), person("Sam", "technician")


class Map(Everything):
    """A switch with eight ports, and what was read from them is set by the test."""

    def setUp(self):
        super().setUp()
        self.d = lambda n: "device:%d" % n
        self.macs = {}

    def fill(self):
        super().fill()
        db = self.links.db
        self.nics = {r["name"]: r["id"] for r in db.all("SELECT id, name FROM nic WHERE device = ?", self.core)}
        for n in self.nics.values():
            self.port(n)

    def port(self, nic, **state):
        nic = self.nics.get(nic, nic)
        self.links.db.write(("UPDATE nic SET state = ?, note = ? WHERE id = ?", (json.dumps(dict({"oper": 1, "admin": 1, "look": "connected"}, **state)), state.pop("note", ""), nic)))

    def add(self, name, mac="", **more):
        n = self.device(name, more.pop("address", ""), **more)
        if mac:
            self.monitor.store.write(("UPDATE device SET mac = ? WHERE id = ?", (mac, n)))
        return n

    def map(self, who=ADMIN):
        return json.loads(json.dumps(topology.build(self.app, who, self.now)))

    def edge(self, a, b, d=None):
        return next((e for e in (d or self.map())["edges"] if {e["a"], e["b"]} == {a, b}), None)


class Sources(Map):
    def test_nothing_is_known_without_a_source(self):
        d = self.map()
        self.assertEqual([e for e in d["edges"] if "device" in e["a"] + e["b"]], [])
        self.assertEqual(d["sources"], {"snmp": False, "netbox": False})
        self.assertEqual({n["name"] for n in d["nodes"]} & {"Core switch", "Till"}, {"Core switch", "Till"})
        self.assertGreaterEqual(d["loose"], 2)

    def test_a_device_that_introduces_itself(self):
        self.fill()
        self.port("Gi1/0/2", near={"name": "till", "by": "LLDP", "port": "eth0", "kind": "", "address": "192.0.2.61"}, speed=1e9, input=1000, output=2000)
        e = self.edge(self.d(self.core), self.d(self.till))
        self.assertEqual((e["basis"], e["ports"], e["health"], e["speed"]), ("verified", {self.d(self.core): ["Gi1/0/2"], self.d(self.till): ["eth0"]}, "healthy", 1e9))
        self.assertIn("introduced itself at port Gi1/0/2 (LLDP)", e["why"][0])

    def test_a_stranger_is_shown_but_is_no_device(self):
        self.fill()
        self.port("Gi1/0/2", near={"name": "Unknown Box", "by": "CDP", "kind": "access point"})
        d = self.map()
        n = next(n for n in d["nodes"] if n.get("stranger"))
        self.assertEqual((n["id"], n["kind"], n["status"]), ("near:unknown-box", "access_point", "untested"))
        self.assertEqual(self.edge(self.d(self.core), n["id"], d)["basis"], "verified")
        self.assertRaises(UserError, topology.connect, self.app, ADMIN, {"a": n["id"], "b": self.d(self.till)}, self.now)

    def test_what_a_switch_has_learned(self):
        self.fill()
        a, b, c = self.add("One", "02:00:00:00:00:01"), self.add("Two", "02:00:00:00:00:02"), self.add("Three", "02:00:00:00:00:03")
        self.port("Gi1/0/2", macs=["02:00:00:00:00:01"])
        self.port("Gi1/0/3", macs=["02:00:00:00:00:02", "02:00:00:00:00:99"])
        self.port("Gi1/0/4", macs=["02:00:00:00:00:03"], uplink=True)
        d = self.map()
        self.assertEqual([(e or {}).get("basis") for e in (self.edge(self.d(self.core), self.d(x), d) for x in (a, b, c))], ["verified", "inferred", None], "alone at a port; with something else; behind another switch")
        self.assertIn("together with 1 other", self.edge(self.d(self.core), self.d(b), d)["why"][0])

    def test_the_name_of_a_port_is_only_a_hint(self):
        self.fill()
        self.port("Gi1/0/2", alias="till")
        self.assertEqual(self.edge(self.d(self.core), self.d(self.till))["basis"], "inferred")
        self.port("Gi1/0/2", alias="till", oper=2)
        self.assertIsNone(self.edge(self.d(self.core), self.d(self.till)), "nothing is plugged in there")

    def test_a_cable_in_netbox_and_a_switch_that_sees_it_elsewhere(self):
        box = self.box
        super().fill()
        far = box.device("till", "192.0.2.61/24")
        near = next(x for x in box.tables["dcim/interfaces"].values() if x["name"] == "GigabitEthernet1/0/3")
        box.cable(near, box.nic(far, "eth0"), "C-7")
        self.links.services["netbox"].run()
        e = self.edge(self.d(self.core), self.d(self.till))
        self.assertEqual((e["basis"], e["label"], e["clash"], e["ports"][self.d(self.till)]), ("defined", "C-7", "", ["eth0"]))
        self.assertEqual(e["ports"][self.d(self.core)], ["Gi1/0/3"], "the short and the long name are the same port")
        self.port("Gi1/0/5", near={"name": "till", "by": "LLDP", "kind": ""})
        e = self.edge(self.d(self.core), self.d(self.till))
        self.assertEqual((e["basis"], e["ports"][self.d(self.core)]), ("verified", ["Gi1/0/5"]))
        self.assertIn("but the switch sees it at port Gi1/0/5", e["clash"])

    def test_the_state_of_a_connection_is_that_of_its_port(self):
        self.fill()
        near = {"name": "till", "by": "LLDP", "kind": ""}
        for state, wanted in (({}, "healthy"), ({"look": "fault", "words": ["Many errors"]}, "problem"), ({"look": "warning"}, "attention"), ({"oper": 2}, "problem"), ({"oper": 2, "admin": 2}, "untested")):
            self.port("Gi1/0/2", near=near, **state)
            self.assertEqual(self.edge(self.d(self.core), self.d(self.till))["health"], wanted, state)
        topology.connect(self.app, ADMIN, {"a": "internet", "b": self.d(self.till)}, self.now)
        self.assertEqual(self.edge("internet", self.d(self.till))["health"], "untested", "nobody measures it, and it says so")

    def test_an_incident_touches_its_devices(self):
        cid = self.case(self.d(self.till), name="Till")
        d = self.map()
        self.assertEqual([(i["id"], i["nodes"]) for i in d["incidents"]], [(cid, [self.d(self.till)])])


class ByHand(Map):
    def test_entering_and_correcting(self):
        self.fill()
        a, b = self.d(self.core), self.d(self.till)
        topology.connect(self.app, ADMIN, {"a": b, "b": a, "label": "Wall socket 12", "speed": 1e9}, self.now)
        e = self.edge(a, b)
        self.assertEqual((e["basis"], e["label"], e["speed"], e["why"]), ("defined", "Wall socket 12", 1e9, ["Ada has entered it here."]))
        topology.connect(self.app, ADMIN, {"a": a, "b": b, "label": "Wall socket 13"}, self.now)
        self.assertEqual([x["label"] for x in self.map()["edges"] if {x["a"], x["b"]} == {a, b}], ["Wall socket 13"], "there is one line between two things")
        topology.disconnect(self.app, b, a)
        self.assertIsNone(self.edge(a, b))
        self.port("Gi1/0/2", near={"name": "till", "by": "LLDP", "kind": ""})
        topology.connect(self.app, ADMIN, {"a": a, "b": b, "off": True}, self.now)
        d = self.map()
        self.assertEqual((self.edge(a, b, d), [(h["a"], h["who"]) for h in d["hidden"]]), (None, [(a, "Ada")]), "a wrong one is hidden, and the page can bring it back")
        topology.disconnect(self.app, a, b)
        self.assertEqual(self.edge(a, b)["basis"], "verified")

    def test_a_new_device_with_an_old_number_gets_no_old_line(self):
        a, b = self.d(self.core), self.d(self.till)
        topology.connect(self.app, ADMIN, {"a": a, "b": b}, self.now)
        self.monitor.store.write(("UPDATE device SET created = created + 5 WHERE id = ?", (self.till,)))
        self.assertIsNone(self.edge(a, b))

    def test_things_that_are_no_devices(self):
        topology.node(self.app, ADMIN, {"name": "Box of the provider", "kind": "router", "location": "Cellar"}, self.now)
        n = next(n for n in self.map()["nodes"] if n["name"] == "Box of the provider")
        self.assertEqual((n["kind"], n["location"], n["status"]), ("router", "Cellar", "untested"))
        topology.connect(self.app, ADMIN, {"a": n["id"], "b": self.d(self.core)}, self.now)
        self.assertTrue(self.edge(n["id"], self.d(self.core)))
        topology.remove(self.app, int(n["id"].split(":")[1]))
        self.assertIsNone(self.edge(n["id"], self.d(self.core)))
        self.assertEqual(self.app.look.db.all("SELECT * FROM edge"), [])

    def test_what_is_refused(self):
        a = self.d(self.core)
        for bad in ({"a": a}, {"a": a, "b": a}, {"a": a, "b": "device:999"}, {"a": a, "b": "node:1; DROP TABLE edge"}, {"a": a, "b": 5}, {"a": a, "b": self.d(self.till), "speed": -1}, {"a": a, "b": self.d(self.till), "speed": True}, {"a": a, "b": self.d(self.till), "off": 1},
                    {"a": a, "b": self.d(self.till), "label": "x" * 81}, {"a": a, "b": self.d(self.till), "more": 1}):
            self.assertRaises(UserError, topology.connect, self.app, ADMIN, bad, self.now)
        for bad in ({}, {"name": ""}, {"name": "X", "kind": "site"}, {"name": "X\nY"}, {"name": "X", "more": 1}):
            self.assertRaises(UserError, topology.node, self.app, ADMIN, bad, self.now)
        for bad in ({"node": a, "kind": "spaceship"}, {"node": "internet", "kind": "router"}, {"node": a, "kind": "site"}):
            self.assertRaises(UserError, topology.call_it, self.app, ADMIN, bad, self.now)

    def test_what_a_device_is_drawn_as(self):
        kind = lambda: next(n["kind"] for n in self.map()["nodes"] if n["id"] == self.d(self.core))          # noqa: E731
        self.assertEqual(kind(), "core", "from its name")
        topology.call_it(self.app, ADMIN, {"node": self.d(self.core), "kind": "firewall"}, self.now)
        self.assertEqual(kind(), "firewall")
        topology.call_it(self.app, ADMIN, {"node": self.d(self.core), "kind": ""}, self.now)
        self.assertEqual(kind(), "core")

    def test_arrangements(self):
        db = self.app.look.db
        topology.arrange(db, READER, {"group": "", "places": {"internet": [10, 20.55]}})
        self.assertEqual((topology.places(db, READER, ""), topology.places(db, ADMIN, ""), topology.places(db, READER, "location")), (({"internet": [10, 20.6]}, "own"), ({}, ""), ({}, "")))
        self.assertRaises(UserError, topology.arrange, db, READER, {"group": "", "places": {"internet": [1, 1]}, "shared": True})
        topology.arrange(db, ADMIN, {"group": "", "places": {"internet": [5, 5]}, "shared": True})
        self.assertEqual((topology.places(db, READER, "")[1], topology.places(db, person("Ann", "technician"), "")), ("own", ({"internet": [5, 5]}, "shared")))
        topology.arrange(db, READER, {"group": ""})
        self.assertEqual(topology.places(db, READER, "")[1], "shared", "back to that of everybody")
        for bad in ({"group": "x"}, {"places": []}, {"places": {"internet": [1]}}, {"places": {"internet": [1, "2"]}}, {"places": {"internet": [1, 1e9]}}, {"places": {"internet": [True, 1]}}):
            self.assertRaises(UserError, topology.arrange, db, READER, bad)


class Pages(Look):
    def test_who_may_see_and_change_the_map(self):
        self.add("Stan")
        self.refused("GET", "/api/map", None, self.enter("Stan"), 403)
        self.add("Timo", "technician")
        self.add("Lina", "administrator", sites=[1])
        timo = self.enter("Timo")
        d = self.ok("GET", "/api/map", cookie=timo)
        self.assertFalse(d["may"])
        self.assertEqual(set(self.ok("GET", "/api/map?have=" + d["mark"], cookie=timo)), {"now", "mark"}, "what has not changed is not sent again")
        for path, body in (("edges", {"a": "device:1", "b": "device:2"}), ("edges/delete", {"a": "device:1", "b": "device:2"}), ("kind", {"node": "device:1", "kind": "router"}), ("nodes", {"name": "X"}), ("nodes/1", {"name": "X"})):
            self.refused("POST", "/api/map/" + path, body, timo, 403)
        self.refused("DELETE", "/api/map/nodes/1", None, timo, 403)
        lina = self.enter("Lina")
        self.refused("GET", "/api/map", None, lina, 403)
        self.refused("GET", "/api/device/1", None, lina, 403)

    def test_a_change_is_there_at_once_and_in_the_log(self):
        self.ok("GET", "/api/map")
        self.ok("POST", "/api/map/edges", {"a": "device:1", "b": "device:2", "label": "Test cable"})
        self.assertIn("Test cable", json.dumps(self.ok("GET", "/api/map")["edges"]))
        self.assertTrue([e for e in self.log() if "map" in e["text"].lower()], "administrators see who has changed it")
        self.ok("POST", "/api/map/edges/delete", {"a": "device:2", "b": "device:1"})
        self.assertNotIn("Test cable", json.dumps(self.ok("GET", "/api/map")["edges"]))

    def test_what_somebody_changes_is_on_every_page_at_once(self):
        """Pages are kept for some seconds, because several people ask for the same. Whoever has just changed something must not see how it was before."""
        widget = {"widgets": [{"id": "w1", "kind": "inventory", "w": 4, "h": 2}]}
        def pages():
            return [json.dumps(x) for x in (self.ok("GET", "/api/map")["nodes"], self.ok("GET", "/api/devices?page=1&q=freshly")["devices"], self.ok("GET", "/api/search?q=freshly"))]
        def count():
            return json.dumps(self.ok("POST", "/api/widgets", widget)["widgets"]["w1"]["data"])
        self.assertFalse([x for x in pages() if "Freshly added" in x])
        before = count()
        out = self.ok("POST", "/api/devices/import", {"csv": "name,address\nFreshly added,198.51.100.201\n", "apply": True})
        self.assertEqual(out["added"], 1, out)
        self.assertEqual(["Freshly added" in x for x in pages()], [True] * 3, "map, list and search")
        self.assertNotEqual(count(), before, "the widget counts it")
        key = next(d["id"] for d in self.ok("GET", "/api/devices")["devices"] if d["name"] == "Freshly added")
        self.ok("POST", "/api/devices/%d" % key, {"name": "Freshly renamed", "address": "198.51.100.201"})
        self.assertEqual(["Freshly renamed" in x for x in pages()], [True] * 3)
        self.ok("DELETE", "/api/devices/%d" % key)
        self.assertFalse([x for x in pages() if "Freshly" in x])
        self.assertEqual(count(), before)
        self.ok("POST", "/api/settings", {"site_name": "Upper town"})
        self.assertIn("NetMedic, Upper town", pages()[0])

    def test_notes_about_a_device(self):
        self.add("Timo", "technician")
        self.add("Tara", "technician")
        timo, tara = self.enter("Timo"), self.enter("Tara")
        self.ok("POST", "/api/device/1/notes", {"text": "The key is in room 7"}, timo)
        x = self.ok("GET", "/api/device/1", cookie=tara)["remarks"][0]
        self.assertEqual((x["who"], x["text"]), ("Timo", "The key is in room 7"))
        self.assertIn("only Timo", self.refused("DELETE", "/api/device/1/notes/%d" % x["id"], None, tara))
        self.refused("DELETE", "/api/device/2/notes/%d" % x["id"], None, timo)
        for bad in ({}, {"text": " "}, {"text": 5}, {"text": "x" * 2001}, {"text": "x", "who": "Ada"}):
            self.refused("POST", "/api/device/1/notes", bad, timo)
        self.refused("POST", "/api/device/999/notes", {"text": "x"}, timo)
        self.ok("DELETE", "/api/device/1/notes/%d" % x["id"])                              # an administrator may
        self.assertEqual(self.ok("GET", "/api/device/1")["remarks"], [])
        for method, path in (("GET", "/api/device/1/notes"), ("POST", "/api/device/1"), ("POST", "/api/device/1/history"), ("DELETE", "/api/device/1/notes"), ("GET", "/api/device/x")):
            self.refused(method, path, {} if method == "POST" else None, timo, 404)

    def test_with_the_device_go_its_notes(self):
        key = self.ok("POST", "/api/devices", {"name": "Old printer"})["id"]
        self.ok("POST", "/api/device/%d/notes" % key, {"text": "Broken"})
        self.ok("DELETE", "/api/devices/%d" % key)
        new = self.ok("POST", "/api/devices", {"name": "New printer"})["id"]
        self.addCleanup(self.call, "DELETE", "/api/devices/%d" % new, None, self.cookie)
        self.assertEqual(self.ok("GET", "/api/device/%d" % new)["remarks"], [])


class Profile(Everything):
    def page(self, key=None, who=ADMIN):
        return json.loads(json.dumps(profile.build(self.app, who, key or self.core, self.now)))

    def rows(self, d):
        return {r["key"]: (r["value"], r["source"]) for r in d["rows"]}

    def test_without_any_connection(self):
        d = self.page()
        rows = self.rows(d)
        self.assertEqual((rows["category"][0], rows["serial"], rows["rack"], rows["model"]), ("Switch", (None, ""), (None, ""), (None, "")))
        self.assertEqual((d["systems"], d["up"], d["interfaces"], d["counts"]), ([], None, False, {"incidents": 0, "notes": 0, "tickets": 0}))
        self.assertRaises(UserError, profile.build, self.app, ADMIN, 999, self.now)

    def test_every_value_says_where_it_is_from(self):
        self.fill()
        d = self.page()
        rows = self.rows(d)
        self.assertEqual((rows["serial"], rows["asset"]), (("SN-1", "NetBox"), ("A-1", "NetBox")))
        self.assertEqual((rows["rack"][0].split(", ")[:2], rows["rack"][1]), (["R1", "unit 20"], "NetBox"))
        self.assertEqual([s["service"] for s in d["systems"]][:2], ["zabbix", "netbox"])
        self.assertTrue(all(s["link"].startswith("http") for s in d["systems"]))
        self.assertGreater(d["up"], 0)
        self.assertEqual((d["up_from"], d["interfaces"]), ("Read with SNMP", True))
        for text in (json.dumps(d), json.dumps(profile.history(self.app, ADMIN, self.core, self.now)), json.dumps(profile.performance(self.app, ADMIN, self.core, "24h", self.now))):
            for s in SECRETS:
                self.assertNotIn(s, text)

    def test_what_an_account_may_do(self):
        self.fill()
        self.assertEqual({k for k, v in self.page()["may"].items() if v} >= {"maintenance", "ticket", "test", "report"}, True)
        d = self.page(who=READER)
        self.assertEqual((d["may"]["maintenance"], d["may"]["connections"], d["may"]["test"]), (False, False, True))

    def test_the_health_is_kept(self):
        self.fill()
        db = self.app.look.db
        self.assertTrue(db.all("SELECT * FROM gauge WHERE device = ?", self.core), "a reading with SNMP leaves its values")
        db.write(("DELETE FROM gauge", ()))
        keep = profile.Recorder(self.app.look)
        born = devices.load(self.monitor, self.core, None, self.now)["created"]
        cpu = lambda *v: [{"group": "cpu", "value": x, "unit": "%"} for x in v] + [{"group": "fan", "value": 3000, "unit": "rpm"}, {"group": "cpu", "value": None, "unit": "%"}]          # noqa: E731
        base = self.now // 1800 * 1800
        for at, v in ((base - 3600, (10, 30)), (base - 3590, (50,)), (base - 1800, (20,))):
            keep(self.core, born, cpu(*v), at)
        self.assertEqual([(r["part"], r["start"] - base, r["n"], r["total"], r["top"]) for r in db.all("SELECT * FROM gauge ORDER BY start")], [("cpu", -3600, 2, 80.0, 50.0), ("cpu", -1800, 1, 20.0, 20.0)])
        chart = next(c for c in profile.performance(self.app, ADMIN, self.core, "24h", self.now)["charts"] if c["key"] == "cpu")
        self.assertEqual([p[1] for p in chart["data"]["series"][0]["points"]], [40.0, 20.0])
        db.write(("UPDATE gauge SET born = born + 1", ()))
        self.assertFalse([c for c in profile.performance(self.app, ADMIN, self.core, "24h", self.now)["charts"] if c["key"] == "cpu" and c["data"]["shape"] == "lines"], "of an older device with the same number")
        keep.cleaned = 0
        keep(self.core, born, cpu(1), base + 40 * 86400)
        self.assertEqual(db.one("SELECT count(*) AS n FROM gauge")["n"], 1, "after 31 days it is gone")
        self.assertEqual(profile.gauges([{"group": "battery", "value": 90, "unit": "%"}, {"group": "battery", "value": 40, "unit": "%"}, {"group": "temperature", "value": True, "unit": "°C"}]), {"battery": 40})

    def test_what_is_not_measured_is_named_and_not_drawn(self):
        d = profile.performance(self.app, ADMIN, self.till, "24h", self.now)
        self.assertEqual((d["charts"], d["figures"], len(d["missing"])), ([], [], 3))
        self.assertRaises(UserError, profile.performance, self.app, ADMIN, self.till, "5y", self.now)

    def test_everything_that_happened(self):
        self.monitor.store.write(("UPDATE device SET created = created - 700000", ()))
        self.fill()
        cid = self.case("device:%d" % self.core)
        self.case("device:%d" % self.core, ago=800000, lasted=60)
        self.case("device:%d" % self.till, name="Till")
        d = profile.history(self.app, ADMIN, self.core, self.now)
        self.assertEqual([r["link"] for r in d["rows"] if r["kind"] == "incident"], ["#/incidents/%d" % cid], "not that of an older device with the same number, and not that of another one")
        self.assertEqual(sum(r["kind"] == "zabbix" for r in d["rows"]), 2)
        self.assertEqual([r["time"] for r in d["rows"]], sorted((r["time"] for r in d["rows"]), reverse=True))
        self.assertEqual({r["kind"] for r in profile.history(self.app, ADMIN, self.core, self.now, "zabbix")["rows"]}, {"zabbix"})
        self.assertRaises(UserError, profile.history, self.app, ADMIN, self.core, self.now, "nothing")


if __name__ == "__main__":
    unittest.main(verbosity=1)
