#!/usr/bin/env python3
"""The history of changes: observed or done here, never guessed who, and an interruption never looks like a removal."""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netmedic import devices, settings, trail  # noqa: E402
from test_map import ADMIN, Map  # noqa: E402


class Trail(Map):
    def setUp(self):
        super().setUp()
        self.t, self.store = self.app.trail, self.monitor.store
        self.t.devices(self.now)

    def rows(self, **cond):
        return [(r["kind"], r["part"], r["before"], r["after"], r["basis"], r["who"], r["name"]) for r in self.store.all("SELECT * FROM trail ORDER BY id") if all(r[k] == v for k, v in cond.items())]

    def edit(self, key, **changes):
        d = self.store.one("SELECT * FROM device WHERE id = ?", key)
        devices.save(self.store, dict({k: d[k] or "" for k in ("name", "address", "mac", "location", "department", "category")}, **changes), key)


class Devices(Trail):
    def test_the_first_look_says_nothing(self):
        self.assertEqual(self.rows(), [])
        self.t.devices(self.now)
        self.assertEqual(self.rows(), [])

    def test_somebody_changes_a_device(self):
        self.edit(self.till, location="Hall", name="Till 1")
        self.t.done(ADMIN, "POST", "/api/devices/%d" % self.till, ("data", "Device saved", ""), self.now)
        self.assertEqual(self.rows(), [("name", "Name", "Till", "Till 1", "administrative", "Ada", "Till 1"), ("place", "Location", None, "Hall", "administrative", "Ada", "Till 1")])

    def test_what_nobody_was_seen_doing_has_no_name(self):
        self.edit(self.till, location="Hall")
        self.t.devices(self.now, all_fields=False)
        self.assertEqual(self.rows(), [], "somebody may just be doing it")
        self.t.devices(self.now)
        self.assertEqual(self.rows()[0][4:6], ("observed", ""))
        self.assertIn("not recorded", self.store.one("SELECT text FROM trail")["text"])

    def test_added_and_removed(self):
        n = self.device("New one", "192.0.2.90")
        self.t.done(ADMIN, "POST", "/api/devices", None, self.now)
        devices.delete(self.store, n)
        self.t.done(ADMIN, "DELETE", "/api/devices/%d" % n, None, self.now)
        self.assertEqual([(r[0], r[3], r[5], r[6]) for r in self.rows()], [("device", "added", "Ada", "New one"), ("device", "removed", "Ada", "New one")])

    def test_another_address(self):
        self.store.write(("UPDATE device SET ip = '192.0.2.61' WHERE id = ?", (self.till,)))
        self.t.devices(self.now)
        self.store.write(("UPDATE device SET ip = '192.0.2.62' WHERE id = ?", (self.till,)))
        self.t.devices(self.now)
        self.assertEqual(self.rows(), [("address", "IP address", "192.0.2.61", "192.0.2.62", "observed", "", "Till")])

    def test_what_is_not_wanted_is_not_recorded(self):
        settings.save(os.path.join(self.folder.name, "settings.json"), {"change_kinds": ["vlan"]})
        self.edit(self.till, location="Hall")
        self.t.devices(self.now)
        self.assertEqual(self.rows(), [])

    def test_settings(self):
        settings.save(os.path.join(self.folder.name, "settings.json"), {"monitor_fail_after": 5, "escalate_to": ["boss@example.com"], "site_text": "Upstairs"})
        self.t.done(ADMIN, "POST", "/api/settings", ("settings", "Settings changed", ""), self.now)
        text = json.dumps(self.rows())
        self.assertIn('"3", "5", "administrative", "Ada"', text)
        self.assertNotIn("boss@", text)
        self.assertEqual({r[0] for r in self.rows()}, {"monitoring", "admin"})

    def test_a_connection(self):
        self.t.done(ADMIN, "POST", "/api/connections/zabbix", ("settings", "Connection changed", "zabbix, token, url"), self.now)
        self.assertEqual([r[0] for r in self.rows()], ["connection"])

    def test_telling(self):
        settings.save(os.path.join(self.folder.name, "settings.json"), {"change_tell": ["place"]})
        self.t.tell(settings.current(), self.now)
        self.edit(self.till, location="Hall", name="Till 9")
        self.t.devices(self.now)
        self.t.tell(settings.current(), self.now)
        self.t.tell(settings.current(), self.now)
        self.assertEqual([n["title"] for n in self.store.all("SELECT title FROM notice")], ["Till 9: Location: Hall"])


class Systems(Trail):
    def setUp(self):
        super().setUp()
        self.fill()
        self.store.write(("DELETE FROM trail", ()))
        self.box_ = self.links.services["netbox"]

    def test_a_field_in_netbox(self):
        rows = {r["ref"]: r for r in map(lambda r: dict(r, data=json.loads(r["data"])), self.links.db.all("SELECT * FROM remote WHERE service = 'netbox' AND kind = 'record'"))}
        ref = next(k for k, r in rows.items() if r["name"] == "sw-core-1")
        data = dict(rows[ref]["data"], rack="R7")
        self.links.db.write(("UPDATE remote SET data = ? WHERE ref = ?", (json.dumps(data), ref)))
        self.t.read("netbox", self.now, {})
        self.assertEqual(self.rows(), [("place", "Rack", "R1", "R7", "observed", "", "Core switch")])

    def without(self, name):
        self.links.db.write(("DELETE FROM remote WHERE service = 'netbox' AND kind = 'record' AND name = ?", (name,)))

    def test_missing_once_is_not_removed(self):
        self.without("spare-1")
        self.t.read("netbox", self.now, {})
        self.t.read("netbox", self.now, {})
        self.assertEqual(self.rows(), [])
        self.t.read("netbox", self.now, {})
        self.assertEqual([(r[0], r[3], r[6]) for r in self.rows()], [("device", "removed", "spare-1")])

    def test_an_incomplete_reading_removes_nothing(self):
        self.without("spare-1")
        for _ in range(5):
            self.t.read("netbox", self.now, {"cut": True})
            self.t.read("netbox", self.now, {"hidden": ["devices"]})
        self.without("sw-core-1")
        for _ in range(5):
            self.t.read("netbox", self.now, {})
        self.assertEqual(self.rows(), [], "nothing at all came: that is a mistake, not an empty network")

    def test_it_comes_back(self):
        row = self.links.db.one("SELECT * FROM remote WHERE name = 'spare-1'")
        self.without("spare-1")
        self.t.read("netbox", self.now, {})
        self.t.read("netbox", self.now, {})
        self.links.db.write(("INSERT INTO remote VALUES (?, ?, ?, ?, ?, ?)", tuple(row.values())))
        self.t.read("netbox", self.now, {})
        self.without("spare-1")
        self.t.read("netbox", self.now, {})
        self.t.read("netbox", self.now, {})
        self.assertEqual(self.rows(), [])

    def test_another_choice_is_no_removal(self):
        self.without("spare-1")
        self.box_.set["sites"] = ["main"]
        for _ in range(4):
            self.t.read("netbox", self.now, {})
        self.assertEqual(self.rows(), [])

    def test_a_virtual_machine_moves(self):
        put = lambda host: self.links.db.write(("INSERT OR REPLACE INTO remote VALUES ('netbox', 'record', 'vm:7', 'web-1', ?, 1)", (json.dumps({"ref": "vm:7", "kind": "vm", "host": host}),)))
        self.links.db.write(("INSERT INTO remote VALUES ('netbox', 'record', 'device:70', 'pve-1', '{}', 1)", ()), ("INSERT INTO remote VALUES ('netbox', 'record', 'device:71', 'pve-2', '{}', 1)", ()))
        put("device:70")
        self.t.read("netbox", self.now, {})
        self.store.write(("DELETE FROM trail", ()))
        put("device:71")
        self.t.read("netbox", self.now, {})
        self.assertEqual(self.rows(), [("vm", "Host", "pve-1", "pve-2", "observed", "", "web-1")])

    def test_a_backup_job_in_zabbix(self):
        add = lambda end: self.links.db.write(("INSERT OR REPLACE INTO problem (event, trigger, host, name, severity, start, end, acked, suppressed, data, seen) VALUES ('77', '1', '1', 'Backup job failed', 4, ?, ?, 0, 0, '{}', ?)", (self.now, end, self.now)))
        self.t.problems(self.now)
        add(None)
        self.t.problems(self.now + 60)
        self.t.problems(self.now + 120)
        add(self.now + 180)
        self.t.problems(self.now + 200)
        self.assertEqual([(r[0], r[2], r[3]) for r in self.rows()], [("backup", None, "problem"), ("backup", "problem", "over")])


class Switch(Trail):
    def setUp(self):
        super().setUp()
        self.fill()
        self.store.write(("DELETE FROM trail", ()))
        self.nic = {"id": self.nics["Gi1/0/2"], "name": "Gi1/0/2"}
        self.base = {"oper": 1, "admin": 1, "speed": 1e9, "duplex": "full", "vlan": 10, "tagged": [], "macs": [], "poe": {"state": "delivering", "watts": 6.0}}

    def see(self, before=None, after=None, **new):
        self.t.switch(self.core, before or {}, after or {}, [(self.nic, dict(self.base), dict(self.base, **new))], self.now)
        return [(r[0], r[1], r[2], r[3]) for r in self.rows()]

    def test_ports(self):
        self.assertEqual(self.see(), [])
        self.assertEqual(self.see(vlan=20), [("vlan", "VLAN of port Gi1/0/2", "10", "20")])
        self.assertEqual(self.see(duplex="half", speed=1e8)[1:], [("link", "Speed of port Gi1/0/2", "1 Gbit/s", "100 Mbit/s"), ("link", "Duplex of port Gi1/0/2", "full", "half")])
        self.assertEqual(self.see(poe={"state": "delivering", "watts": 7.0})[3:], [])
        self.assertEqual(self.see(poe={"state": "delivering", "watts": 25.0})[3:], [("poe", "Power over Ethernet of port Gi1/0/2", "6.0 W", "25.0 W")])
        self.assertEqual(self.see(oper=2, admin=2, speed=None, duplex=None)[4:], [("link", "Configuration of port Gi1/0/2", "on", "off")])

    def test_what_could_not_be_read_is_no_change(self):
        self.assertEqual(self.see(vlan=None, duplex=None, speed=None, poe=None), [])

    def test_firmware_and_storage(self):
        d = {"key": "raid:1", "group": "storage", "name": "Volume 1", "words": ""}
        got = self.see({"hardware": {"version": "15.2"}, "health": [dict(d, status="healthy")]}, {"hardware": {"version": "15.4"}, "health": [dict(d, status="problem", words="Degraded")]})
        self.assertEqual(got, [("firmware", "Firmware", "15.2", "15.4"), ("storage", "Volume 1", "good", "Degraded")])

    def test_a_device_moves_to_another_port(self):
        mac = "02:00:00:00:00:61"
        self.store.write(("UPDATE device SET mac = ? WHERE id = ?", (mac, self.till)))
        see = lambda name, n=1, **more: self.t.switch(self.core, {}, {}, [({"id": self.nics[name], "name": name}, {}, dict({"oper": 1, "macs": [mac], "behind": n}, **more))], self.now)
        see("Gi1/0/2")
        see("Gi1/0/2")
        self.assertEqual(self.rows(), [])
        see("Gi1/0/4", uplink=True)
        self.assertEqual(self.rows(), [])
        see("Gi1/0/3")
        self.assertEqual(self.rows(), [("port", "Switch port", "Gi1/0/2 of Core switch", "Gi1/0/3 of Core switch", "observed", "", "Till")])
        see("Gi1/0/5", near={"name": "ap-hall", "kind": "access point"})
        self.assertEqual(self.rows()[1][:4], ("wireless", "Access point", "Gi1/0/3 of Core switch", "ap-hall"))


class Pages(Trail):
    def test_search_and_export(self):
        self.edit(self.till, location="Hall")
        self.t.devices(self.now)
        self.t.add(self.now - 5000, "gateway", "Address of the router", "192.0.2.1", "192.0.2.254", "test", name="Router")
        look = lambda **f: [r["name"] for r in trail.search(self.store, f, self.now)["rows"]]
        self.assertEqual(look(), ["Till", "Router"])
        self.assertEqual((look(q="hall"), look(q="254"), look(kind="place"), look(device=self.till), look(end=self.now - 100), look(sort="name")), (["Till"], ["Router"], ["Till"], ["Till"], ["Router"], ["Router", "Till"]))
        rows = trail.search(self.store, {}, self.now)["rows"]
        self.assertIn("not known", trail.export(rows, "csv"))
        self.assertEqual(trail.safe_cell("=1+1"), "'=1+1")
        self.assertEqual(json.loads(trail.export(rows, "json"))["changes"][0]["name"], "Till")

    def test_next_to_an_incident(self):
        self.app.depends.renew(self.now)
        cid = self.case("device:%d" % self.core, ago=600)
        self.t.add(self.now - 900, "firmware", "Firmware", "1", "2", "snmp", self.core)
        self.t.add(self.now - 700, "place", "Location", "a", "b", "list", self.till)
        self.t.add(self.now - 90000, "firmware", "Firmware", "0", "1", "snmp", self.core)
        c = self.store.one("SELECT * FROM cases WHERE id = ?", cid)
        d = trail.around(self.app, c, None, 3600, self.now)
        self.assertEqual([(r["part"], r["rank"], r["during"], round(r["apart"])) for r in d["rows"]], [("Firmware", 0, False, 300), ("Location", 5, False, 100)])
        self.assertEqual(trail.around(self.app, c, None, 100000, self.now)["total"], 3)
        self.assertEqual([r["incidents"] for r in trail.search(self.store, {"kind": "firmware"}, self.now)["rows"]], [[cid], []])


if __name__ == "__main__":
    unittest.main()
