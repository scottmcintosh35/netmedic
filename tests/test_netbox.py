#!/usr/bin/env python3
"""The connection to NetBox, against a simulated server: reading, comparing, and corrections that somebody has confirmed."""
import csv
import io
import json
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim_services as sim  # noqa: E402
from netmedic import connections, netbox, unify  # noqa: E402
from netmedic.core import UserError  # noqa: E402
from test_connect import Installation  # noqa: E402
from test_web import Base  # noqa: E402

READER, WRITER = sim.NetBox.READER, sim.NetBox.WRITER


class Inventory(Installation):
    def setUp(self):
        super().setUp()
        self.links = connections.installed(self.monitor, self.folder.name)
        self.addCleanup(self.links.stop)
        self.sim = sim.NetBox()
        self.addCleanup(self.sim.close)
        self.n = self.links.services["netbox"]
        self.links.hurry = lambda x: None                  # the tests synchronize themselves

    def on(self, **more):
        self.n.save(dict({"on": True, "url": self.sim.url, "token": READER}, **more))

    def writing(self, **more):
        self.on(write=True, write_token=WRITER, **more)

    def round(self):
        self.n.run()
        s = self.n.state()
        self.assertIsNone(s["error"])
        return s["info"]

    def open(self, state="open"):
        return {(f["kind"], f["field"], f["name"]): f for f in self.n.search(state=state)["findings"]}

    def row(self, key):
        return self.monitor.store.one("SELECT * FROM device WHERE id = ?", key)

    def sent(self, *methods):
        return [a for a in self.sim.asked if a[0] in (methods or ("POST", "PATCH", "PUT", "DELETE"))]


class Reading(Inventory):
    def test_what_is_read(self):
        x = self.sim.device("sw-core-1", "192.0.2.2/24", tenant="Accounting", role="Access switch", model="EX-24", serial="SN-1", asset_tag="A-1", location={"id": 1, "name": "Server room"}, rack={"id": 1, "name": "R1"}, position=12.0, face={"value": "front", "label": "Front"})
        self.sim.mac("00:00:5e:00:53:01", self.sim.nic(x, "mgmt"))
        vm = self.sim.device("vm-web", "192.0.2.50/24", vm=True)
        self.sim.tables["dcim/sites"][1]["region"] = {"id": 9, "name": "North"}
        d = self.device("Core", mac="00:00:5e:00:53:01")
        self.on()
        info = self.round()
        self.assertEqual({k: info[k] for k in ("version", "devices", "vms", "addresses", "sites", "linked", "hidden", "chosen")}, {"version": "4.7.8", "devices": 1, "vms": 1, "addresses": 2, "sites": 1, "linked": 1, "hidden": [], "chosen": False})
        r = self.n.records()["device:%d" % x["id"]]
        self.assertEqual([r[k] for k in ("name", "address", "maker", "model", "serial", "asset", "site", "room", "rack", "position", "face", "region", "department", "role", "macs")], ["sw-core-1", "192.0.2.2", "Example Networks", "EX-24", "SN-1", "A-1", "Main office", "Server room", "R1", 12.0, "Front", "North", "Accounting", "Access switch", ["00:00:5e:00:53:01"]])
        self.assertEqual(unify.linked(self.links, "netbox")[0], {"device:%d" % x["id"]: d})
        self.assertEqual(self.n.link("device:%d" % x["id"]), "%s/dcim/devices/%d/" % (self.sim.url, x["id"]))
        self.assertEqual(self.n.link("vm:%d" % vm["id"]), "%s/virtualization/virtual-machines/%d/" % (self.sim.url, vm["id"]))
        self.assertEqual([(i["name"], i["owner_name"], i["device_name"]) for i in self.n.inventory("ip")["rows"]], [("192.0.2.2", "sw-core-1", "Core"), ("192.0.2.50", "vm-web", None)])
        self.assertEqual([len(self.n.inventory(k)["rows"]) for k in ("record", "site", "tenant", "role", "region")], [2, 1, 1, 2, 0])
        self.assertEqual([i["name"] for i in self.n.inventory("record", "SN-1")["rows"]], ["sw-core-1"])
        self.assertEqual(self.sent(), [], "reading changes nothing")
        self.assertEqual({a[3]["Authorization"] for a in self.sim.asked}, {"Bearer " + READER})

    def test_many_entries_come_in_pages(self):
        for i in range(620):
            self.sim.put("dcim/devices", name="d%d" % i, status={"value": "active", "label": "Active"}, site=None, tenant=None, role=None, tags=[], primary_ip4=None)
        self.on()
        self.assertEqual(self.round()["devices"], 620)
        self.assertEqual([a[2]["offset"][0] for a in self.sim.asked if a[1] == "/api/dcim/devices/"], ["0", "250", "500"], "the address of the next page is not taken from the answer")

    def test_only_what_was_chosen(self):
        self.sim.device("a", "192.0.2.1/24", tenant="Accounting", tags=("netmedic",))
        self.sim.device("b", "192.0.2.2/24", site="Warehouse", status="offline")
        self.sim.device("c", "192.0.2.3/24", role="Printer", site="Warehouse", vm=True)
        names = lambda: sorted(r["name"] for r in self.n.records().values())
        for choice, want in (({"sites": "warehouse"}, ["b", "c"]), ({"tenants": "Accounting"}, ["a"]), ({"roles": "Server\nPrinter"}, ["a", "b", "c"]), ({"tags": "netmedic"}, ["a"]), ({"statuses": ["offline", "inventory"]}, ["b"]), ({"vms": False}, ["a", "b"]), ({"sites": "Main office\nWarehouse", "roles": "Printer"}, ["c"])):
            self.on(**dict({"sites": "", "tenants": "", "roles": "", "tags": "", "statuses": [], "vms": True}, **choice))
            self.round()
            self.assertEqual(names(), want, choice)
        self.on(sites="Nowhere")
        self.n.run()
        self.assertIn("no site called Nowhere", self.n.state()["error"])

    def test_what_the_choice_leaves_out_is_not_undocumented(self):
        self.device("b", "192.0.2.2")
        self.device("other name", "192.0.2.3")
        self.device("new", "192.0.2.4")
        self.sim.device("b", "192.0.2.77/24", site="Warehouse")
        self.sim.device("c", "192.0.2.3/24", site="Warehouse")
        self.sim.device("a", "192.0.2.1/24")
        self.on(sites="Main office")
        self.round()
        self.assertEqual([k for k in self.open() if k[0] == "undocumented"], [("undocumented", "", "new")])

    def test_errors_in_plain_words(self):
        self.on(token="nbt_wrong0000001.wrong-token-value")
        self.n.run()
        s = self.n.state()
        self.assertEqual((s["error"], s["status"]), ("NetBox does not accept the API token", "problem"))
        self.on()
        self.sim.device("a", "192.0.2.1/24")
        self.sim.unreadable = {"dcim/mac-addresses", "dcim/regions"}
        self.assertEqual(self.round()["hidden"], ["regions", "hardware addresses"])
        self.sim.unreadable = {"dcim/devices"}
        self.n.run()
        self.assertIn("may not do that in NetBox (dcim/devices)", self.n.state()["error"])
        self.assertEqual(len(self.n.records()), 1, "what was read before stays")
        self.sim.unreadable, self.sim.down = set(), 502
        self.n.run()
        self.assertIn("status 502", self.n.state()["error"])
        self.sim.down, self.sim.version = None, "3.7.8"
        self.n.run()
        self.assertIn("needs 4.0 or newer", self.n.state()["error"])
        everything = json.dumps([self.n.view(), self.n.search(), self.links.db.all("SELECT * FROM service"), self.links.db.all("SELECT * FROM change")])
        for secret in (READER, WRITER, "wrong-token-value"):
            self.assertNotIn(secret, everything)

    def test_the_settings(self):
        for bad, words in (({"on": True, "url": self.sim.url}, "API token"), ({"on": True, "url": "http://netbox.example.test/?a=1", "token": "x"}, "no \\?"), ({"write": True}, "token of their own"), ({"write": True, "token": READER, "write_token": READER}, "another token")):
            with self.assertRaisesRegex(UserError, words):
                self.n.save(bad)
        self.on(url=self.sim.url + "/api/")
        self.assertEqual(self.n.set["url"], self.sim.url)
        with self.assertRaises(UserError):
            self.n.save({"url": "https://other.example.test"})
        form = {"on": True, "url": self.sim.url, "token": READER, "write": True, "write_token": WRITER}
        self.sim.device("a", "192.0.2.1/24")
        self.assertEqual([s["ok"] for s in self.n.try_settings(form)], [True, True, True, True, True, None])
        self.assertEqual([s["text"] for s in self.n.try_settings(dict(form, write_token="nbt_no0000000001.no")) if s["ok"] is False], ["NetBox does not accept the API token"])
        self.sim.unreadable = {"ipam/ip-addresses", "tenancy/tenants"}
        steps = self.n.try_settings(form)
        self.assertTrue(any("address conflicts are not found" in s["text"] for s in steps) and any("may not read tenants" in s["text"] for s in steps))
        self.assertEqual(self.sent(), [])

    def test_ports_and_interfaces(self):
        for a, b in (("GigabitEthernet1/0/3", "Gi1/0/3"), ("TenGigabitEthernet1/1/1", "Te1/1/1"), ("Gi 1/0/3", "gi1/0/3"), ("Ethernet1/3", "Eth1/3"), ("FastEthernet0/1", "Fa0/1"), ("Port 7", "port-7")):
            self.assertEqual(netbox.port_key(a), netbox.port_key(b))
        self.assertNotEqual(netbox.port_key("Gi1/0/3"), netbox.port_key("Te1/0/3"))
        self.assertNotEqual(netbox.port_key("Gi1/0/3"), netbox.port_key("Gi1/0/13"))
        d = self.device("sw", "192.0.2.2")
        x = self.sim.device("sw", "192.0.2.2/24")
        self.sim.nic(x, "GigabitEthernet1/0/3", description="Camera", untagged_vlan={"id": 1, "vid": 20, "name": "Cameras"}, connected_endpoints=[{"id": 5, "name": "eth0", "device": {"id": 8, "name": "cam-1"}}])
        self.on()
        self.links.ports.setups = lambda: {d: {}}
        self.links.ports.set = dict(self.links.ports.set, on=True)
        self.round()
        nics = self.n.nic_of("device:%d" % x["id"])
        self.assertEqual({k: nics[netbox.port_key("Gi1/0/3")][k] for k in ("text", "vlan", "far", "name")}, {"text": "Camera", "vlan": "20 Cameras", "far": "cam-1 eth0", "name": "GigabitEthernet1/0/3"})


class Comparing(Inventory):
    def test_the_differences(self):
        d = self.device("File server", "192.0.2.77", location="Warehouse", department="Sales")
        x = self.sim.device("file server", "192.0.2.21/24", tenant="Accounting", serial="SN-OLD")
        self.links.db.write(("INSERT INTO agent (device, born, setup, state) VALUES (?, ?, '{}', ?)", (d, self.row(d)["created"], json.dumps({"hardware": {"serial": "SN-NEW"}}))))
        self.on()
        self.assertEqual(self.round()["open"], 4)
        rows = self.open()
        got = {k[1]: (f["ours"], f["theirs"]) for k, f in rows.items() if k[0] == "differs"}
        self.assertEqual(got, {"Address": ("192.0.2.77", "192.0.2.21"), "Location": ("Warehouse", "Main office"), "Department": ("Sales", "Accounting"), "Serial number": ("SN-NEW", "SN-OLD")})
        self.assertEqual([k for k in rows if k[0] != "differs"], [], [k for k in rows])

    def test_what_is_the_same_is_no_difference(self):
        self.device("sw-core-1", "192.0.2.2", location="Main Office, server room", department="accounting")
        self.device("vm", "192.0.2.9")
        x = self.sim.device("SW-CORE-1.example.com", "192.0.2.1/24", tenant="Accounting")
        self.sim.address("192.0.2.2/24", self.sim.nic(x, "vlan10"))          # one of its other addresses
        self.sim.device("VM", "192.0.2.9/24", site="", vm=True)
        self.on(fields=[k for k, _ in netbox.COMPARED])
        self.assertEqual((self.round()["open"], self.open()), (0, {}))

    def test_outdated_and_undocumented(self):
        now, day = time.time(), 86400
        gone, back, new = self.device("Gone", "192.0.2.5"), self.device("Back", "192.0.2.6"), self.device("New one", "192.0.2.7")
        for key, last, checked in ((gone, now - 45 * day, now - 60), (back, now - 60, now - 60), (new, now, now)):
            self.monitor.store.write(("UPDATE device SET created = ?, last = ?, checked = ? WHERE id = ?", (now - 90 * day, last, checked, key)))
        scanned = self.monitor.store.write(("INSERT INTO device (name, category, ip, state, source, created, last) VALUES ('printer.example', 'other', '192.0.2.8', 'new', 'found', ?, ?)", (now, now)))
        self.sim.device("gone", "192.0.2.5/24")
        self.sim.device("back", "192.0.2.6/24", status="offline")
        self.sim.device("never-entered", "192.0.2.99/24")
        self.sim.device("patch-panel")                     # no address: nothing that NetMedic could look after
        self.on(fields=["status"])
        self.round()
        rows = self.open()
        self.assertEqual({(k[0], k[2]) for k in rows}, {("outdated", "Gone"), ("differs", "Back"), ("undocumented", "New one"), ("undocumented", "printer.example"), ("missing", "never-entered")})
        self.assertTrue(rows[("outdated", "State", "Gone")]["ours"].startswith("not seen since "))
        self.assertIn("Nobody has given it a name yet", rows[("undocumented", "", "printer.example")]["text"])
        self.monitor.store.write(("UPDATE device SET checked = ? WHERE id = ?", (now - 20 * day, gone)), ("DELETE FROM device WHERE id = ?", (scanned,)))
        self.round()
        self.assertNotIn(("outdated", "State", "Gone"), self.open(), "nobody has looked for it lately, so nobody knows")
        self.assertEqual(self.open("solved")[("outdated", "State", "Gone")]["stage"], "Gone by itself")

    def test_conflicting_addresses_are_only_for_review(self):
        a, b = self.device("One", "192.0.2.5"), self.device("Two", "192.0.2.5")
        c = self.device("Notebook", "192.0.2.21")
        self.sim.device("srv", "192.0.2.21/24")
        x = self.sim.device("notebook", "192.0.2.30/24")
        self.sim.address("192.0.2.50/24", self.sim.nic(x, "a"))
        self.sim.address("192.0.2.50/32")
        for vrf, role, status in (("lab", None, "active"), (None, "vrrp", "active"), (None, None, "deprecated")):
            self.sim.address("192.0.2.30/24", vrf=vrf, role=role, status=status)          # these may be there twice
        self.writing(fields=["status"])
        self.n.run()
        unify.choose(self.links, "netbox", "device:%d" % x["id"], c, time.time())
        self.round()
        rows = {f["name"]: f for f in self.n.search(kind="conflict")["findings"]}
        self.assertEqual(set(rows), {"192.0.2.5", "192.0.2.21", "192.0.2.50"})
        self.assertEqual((rows["192.0.2.5"]["ours"], rows["192.0.2.21"]["text"], rows["192.0.2.50"]["theirs"]), ("One, Two", "Notebook uses this address, but NetBox gives it to srv.", "notebook, nobody"))
        for f in rows.values():
            self.assertEqual(self.n.detail(f["id"])["options"], [])
            for do in ("write", "take"):
                with self.assertRaisesRegex(UserError, "not possible"):
                    self.n.decide("Ada", f["id"], {"do": do})
        self.assertEqual(self.sent(), [])

    def test_left_as_it_is_until_it_changes(self):
        d = self.device("Web", "192.0.2.5", location="Hall 2")
        self.sim.device("web", "192.0.2.5/24")
        self.on()
        self.round()
        key = self.open()[("differs", "Location", "Web")]["id"]
        self.n.decide("Ada", key, {"do": "reject"})
        self.round()
        self.assertEqual((self.open(), self.open("rejected")[("differs", "Location", "Web")]["by"]), ({}, "Ada"))
        self.n.decide("Ada", key, {"do": "reopen"})
        self.assertEqual(len(self.open()), 1)
        self.n.decide("Ada", key, {"do": "reject"})
        self.monitor.store.write(("UPDATE device SET location = 'Hall 3' WHERE id = ?", (d,)))
        self.round()
        self.assertEqual(self.open()[("differs", "Location", "Web")]["ours"], "Hall 3", "it is another difference now")
        self.monitor.store.write(("UPDATE device SET location = 'Main office' WHERE id = ?", (d,)))
        self.round()
        self.assertEqual(self.open(), {})
        self.assertEqual(self.sent(), [])

    def test_the_report(self):
        self.device("=HYPERLINK(1)", "192.0.2.5")
        self.sim.device("web, \"new\"", "192.0.2.6/24")
        self.on()
        self.round()
        rows = list(csv.reader(io.StringIO(self.n.export().lstrip("\ufeff"))))
        self.assertEqual([r[:5] for r in rows], [["kind", "name", "field", "NetMedic", "NetBox"], ["Not in NetBox", "'=HYPERLINK(1)", "", "192.0.2.5", ""], ["Not in NetMedic", "web, \"new\"", "", "", "192.0.2.6"]])
        self.assertEqual([len(r) for r in rows], [12] * 3)

    def test_turned_off_there_is_nothing(self):
        self.device("Web", "192.0.2.5")
        self.on(compare=False)
        self.assertEqual((self.round()["open"], self.open()), (0, {}))


class Deciding(Inventory):
    def difference(self, field, **more):
        return next(f["id"] for f in self.n.search(**more)["findings"] if f["field"] == field)

    def test_take_over_into_netmedic(self):
        d = self.device("Web", "192.0.2.5", location="Hall 2", notes="Keep me", important=True, schedule={"days": [0, 1], "from": "08:00", "to": "18:00"})
        self.sim.device("web", "192.0.2.6/24", tenant="Sales")
        self.on()
        self.round()
        for field, column, want in (("Location", "location", "Main office"), ("Department", "department", "Sales"), ("Address", "address", "192.0.2.6")):
            self.n.decide("Ada", self.difference(field), {"do": "take"})
            self.assertEqual(self.row(d)[column], want)
        self.assertEqual((self.row(d)["notes"], self.row(d)["important"], json.loads(self.row(d)["schedule"])["from"]), ("Keep me", 1, "08:00"))
        self.assertEqual((self.sent(), len(self.open("done"))), ([], 3))
        self.assertEqual([(c["who"], c["action"], c["target"], c["before"], c["after"]) for c in self.links.changes("netbox")][-1], ("Ada", "Taken over into NetMedic", "Web: Location", "Hall 2", "Main office"))
        self.round()
        self.assertEqual((self.open(), len(self.open("done"))), ({}, 3))

    def test_writing_is_off_until_it_is_allowed(self):
        self.device("Web", "192.0.2.5", location="Warehouse")
        self.sim.device("web", "192.0.2.5/24")
        self.sim.named("dcim/sites", "Warehouse")
        self.on()
        self.round()
        key = self.difference("Location")
        self.assertEqual([o["do"] for o in self.n.detail(key)["options"]], ["take"])
        with self.assertRaisesRegex(UserError, "not possible"):
            self.n.decide("Ada", key, {"do": "write"})
        self.writing()
        self.assertEqual([o["do"] for o in self.n.detail(key)["options"]], ["take", "write"], "NetBox is the source for where a device belongs")
        for _ in range(3):
            self.round()
        self.assertEqual(self.sent(), [], "nothing is written by itself")

    def test_correct_one_field(self):
        d = self.device("Web", "192.0.2.5", location="Warehouse", department="Sales")
        x, other = self.sim.device("web", "192.0.2.5/24", tenant="Accounting"), self.sim.device("other", "192.0.2.6/24")
        self.sim.named("dcim/sites", "Warehouse")
        self.sim.named("tenancy/tenants", "Sales")
        self.links.db.write(("INSERT INTO agent (device, born, setup, state) VALUES (?, ?, '{}', ?)", (d, self.row(d)["created"], json.dumps({"hardware": {"serial": "SN-NEW"}}))))
        self.writing()
        self.round()
        before = dict(other)
        for field in ("Location", "Department", "Serial number"):
            self.n.decide("Ada", self.difference(field), {"do": "write"})
        self.assertEqual((x["site"]["name"], x["tenant"]["name"], x["serial"], x["name"], other), ("Warehouse", "Sales", "SN-NEW", "web", before))
        asked = self.sent()
        self.assertEqual([(a[0], a[1], sorted(json.loads(a[4].decode()))) for a in asked], [("PATCH", "/api/dcim/devices/%d/" % x["id"], sorted(["changelog_message", k])) for k in ("site", "tenant", "serial")], "one field each time")
        self.assertEqual({a[3]["Authorization"] for a in asked}, {"Bearer " + WRITER})
        self.assertTrue(all(a[3].get("If-Match") for a in asked))
        self.assertEqual(set(self.sim.messages), {"NetMedic: Ada"})
        c = self.links.changes("netbox")[0]
        self.assertEqual((c["who"], c["action"], c["target"], c["before"], c["after"], c["ok"]), ("Ada", "Entry corrected in NetBox", "web: Serial number", "", "SN-NEW", 1))
        self.round()
        self.assertEqual((self.open()), {("missing", "", "other"): self.open()[("missing", "", "other")]})

    def test_the_state(self):
        now = time.time()
        d = self.device("Web", "192.0.2.5")
        self.monitor.store.write(("UPDATE device SET created = ?, last = ?, checked = ? WHERE id = ?", (now - 90 * 86400, now - 50 * 86400, now, d)))
        x = self.sim.device("web", "192.0.2.5/24")
        self.writing(fields=["status"])
        self.round()
        self.n.decide("Ada", self.difference("State"), {"do": "write"})
        self.assertEqual(x["status"]["value"], "offline")
        self.monitor.store.write(("UPDATE device SET last = ? WHERE id = ?", (now, d)))
        self.round()
        self.n.decide("Ada", self.difference("State"), {"do": "write"})
        self.assertEqual(x["status"]["value"], "active")

    def test_somebody_else_was_faster(self):
        self.device("Web", "192.0.2.5", location="Warehouse")
        x = self.sim.device("web", "192.0.2.5/24")
        for name in ("Warehouse", "Third"):
            self.sim.named("dcim/sites", name)
        self.writing()
        self.round()
        key = self.difference("Location")
        self.sim.change("dcim/devices", x, {"site": self.sim.named("dcim/sites", "Third")["id"]})
        with self.assertRaisesRegex(UserError, "changed in NetBox in the meantime"):
            self.n.decide("Ada", key, {"do": "write"})
        self.assertEqual((x["site"]["name"], self.sent()), ("Third", []))
        self.round()
        fresh = self.n._fresh
        self.n._fresh = lambda ref: fresh(ref)[:2] + ('W/"old"',)          # changed between reading and writing
        with self.assertRaisesRegex(UserError, "in the meantime"):
            self.n.decide("Ada", key, {"do": "write"})
        self.assertEqual((x["site"]["name"], self.links.changes("netbox")[0]["ok"], len(self.open())), ("Third", 0, 1))

    def test_another_address(self):
        self.device("Web", "192.0.2.77")
        x = self.sim.device("web", "192.0.2.5/24")
        self.writing(fields=["address"])
        self.round()
        self.n.decide("Ada", self.difference("Address"), {"do": "write"})
        self.assertEqual(x["primary_ip4"]["address"], "192.0.2.77/24")
        rows = {a["address"]: a["assigned_object"]["device"]["name"] for a in self.sim.tables["ipam/ip-addresses"].values()}
        self.assertEqual(rows, {"192.0.2.5/24": "web", "192.0.2.77/24": "web"}, "the old address stays")
        self.assertIn("the old address 192.0.2.5 is still at the interface", self.open("done")[("differs", "Address", "Web")]["result"])
        self.round()
        self.assertEqual(self.open(), {})

    def test_an_address_that_is_there_already(self):
        self.device("Web", "192.0.2.77")
        x = self.sim.device("web", "192.0.2.5/24")
        a = self.sim.address("192.0.2.77/28")
        self.writing(fields=["address"])
        self.round()
        other = self.sim.device("other")
        a.update(assigned_object_type="dcim.interface", assigned_object_id=99, assigned_object={"id": 99, "device": {"id": other["id"], "name": "other"}})
        with self.assertRaisesRegex(UserError, "gives the address 192.0.2.77 to other"):
            self.n.decide("Ada", self.difference("Address"), {"do": "write"})
        a.update(assigned_object_type=None, assigned_object_id=None, assigned_object=None)
        self.n.decide("Ada", self.difference("Address"), {"do": "write"})
        self.assertEqual((x["primary_ip4"]["address"], a["assigned_object"]["device"]["name"], len(self.sim.tables["ipam/ip-addresses"])), ("192.0.2.77/28", "web", 2))

    def test_what_netbox_refuses(self):
        d = self.device("Web", "192.0.2.5", location="Hall 9")
        self.sim.device("web", "192.0.2.5/24")
        self.links.db.write(("INSERT INTO agent (device, born, setup, state) VALUES (?, ?, '{}', ?)", (d, self.row(d)["created"], json.dumps({"hardware": {"serial": "refused"}}))))
        self.writing()
        self.round()
        with self.assertRaisesRegex(UserError, "no site called Hall 9; make it there first"):
            self.n.decide("Ada", self.difference("Location"), {"do": "write"})
        with self.assertRaisesRegex(UserError, "NetBox says: serial: This serial is not allowed"):
            self.n.decide("Ada", self.difference("Serial number"), {"do": "write"})
        c = self.links.changes("netbox")
        self.assertEqual([(x["ok"], x["detail"]) for x in c], [(0, "NetBox says: serial: This serial is not allowed.")])
        self.assertEqual(len(self.open()), 2)
        self.n.save({"write_token": "nbt_testreader99.nobody"})
        with self.assertRaisesRegex(UserError, "does not accept the API token"):
            self.n.decide("Ada", self.difference("Serial number"), {"do": "write"})

    def test_a_new_entry(self):
        d = self.device("New one", "192.0.2.7", category="switch", location="Main office")
        self.sim.device("web", "192.0.2.5/24", role="Access switch")
        self.sim.put("ipam/prefixes", prefix="192.0.2.0/26")
        self.writing()
        self.round()
        key = self.open()[("undocumented", "", "New one")]["id"]
        form = self.n.detail(key)["options"][0]["form"]
        self.assertEqual((dict(form["sites"])[form["site"]], dict(form["roles"])[form["role"]], form["address"], [t[1] for t in form["types"]]), ("Main office", "Access switch", "192.0.2.7", ["Example Networks SRV-1"]))
        body = {"do": "create", "name": "sw-new", "type": form["types"][0][0], "role": form["role"], "site": form["site"], "tenant": "", "serial": "SN-9", "address": "192.0.2.7", "interface": "vlan1"}
        for bad, words in (({"name": ""}, "needs a name"), ({"type": "999"}, "choose the device type"), ({"site": 1}, "choose the site"), ({"name": "WEB"}, "already has an entry called web"), ({"address": "192.0.2.5"}, "gives the address 192.0.2.5 to web"), ({"address": "there"}, "not an IP address"), ({"other": 1}, "bad request")):
            with self.assertRaisesRegex(UserError, words):
                self.n.decide("Ada", key, dict(body, **bad))
        self.assertEqual(self.sent(), [])
        self.n.decide("Ada", key, body)
        x = next(x for x in self.sim.tables["dcim/devices"].values() if x["name"] == "sw-new")
        self.assertEqual((x["serial"], x["status"]["value"], x["primary_ip4"]["address"], [i["name"] for i in self.sim.tables["dcim/interfaces"].values() if i["device"]["name"] == "sw-new"]), ("SN-9", "active", "192.0.2.7/26", ["vlan1"]))
        self.assertEqual(unify.linked(self.links, "netbox")[0]["device:%d" % x["id"]], d)
        with self.assertRaisesRegex(UserError, "decided this already"):
            self.n.decide("Bo", key, body)
        self.round()
        self.assertNotIn(("undocumented", "", "New one"), self.open())
        self.assertEqual([c["action"] for c in reversed(self.links.changes("netbox"))], ["Device entered in NetBox", "Interface entered in NetBox", "Address entered in NetBox", "Entry corrected in NetBox"])

    def test_import_and_join(self):
        self.device("Printer", "")
        self.device("printer", "")
        self.sim.device("printer", "192.0.2.9/24", role="Printer")
        x = self.sim.device("srv-9", "192.0.2.10/24", tenant="Sales")
        self.on()
        self.round()
        rows = self.open()
        self.assertEqual({k[0] for k in rows}, {"unclear", "missing"})
        self.n.decide("Ada", rows[("missing", "", "srv-9")]["id"], {"do": "import"})
        new = self.monitor.store.one("SELECT * FROM device WHERE name = 'srv-9'")
        self.assertEqual((new["address"], new["location"], new["department"], new["source"], unify.linked(self.links, "netbox")[0]["device:%d" % x["id"]]), ("192.0.2.10", "Main office", "Sales", "netbox", new["id"]))
        key = rows[("unclear", "", "Printer")]["id"]
        choice = self.n.detail(key)["options"][0]["choices"]
        self.assertEqual(choice[0][1], "printer (192.0.2.9)")
        self.n.decide("Ada", key, {"do": "link", "ref": choice[0][0]})
        self.round()
        self.assertEqual({(k[0], k[2]) for k in self.open()}, {("differs", "Printer"), ("undocumented", "printer")})

    def test_a_decision_survives_a_round_that_began_before(self):
        self.device("Web", "192.0.2.5", location="Hall 2")
        self.sim.device("web", "192.0.2.5/24")
        self.on()
        self.round()
        began = time.time()
        self.n.decide("Ada", self.difference("Location"), {"do": "take"}, began + 1)
        self.monitor.store.write(("UPDATE device SET location = 'Hall 2'", ()))
        self.n.compare(began)
        self.assertEqual(self.open(), {})
        self.n.compare(began + 2)
        self.assertEqual(len(self.open()), 1)


class Importing(Inventory):
    def test_a_preview_and_no_duplicates(self):
        d = self.device("Web", "192.0.2.5")
        self.sim.device("web", "192.0.2.5/24", tags=("a",))
        x = self.sim.device("sw-1", "192.0.2.6/24", role="Access switch", tenant="Sales", site="Warehouse", tags=("a", "b"))
        self.sim.device("vm-1", "192.0.2.7/24", vm=True, status="planned")
        self.on()
        self.round()
        c = self.n.choices()
        self.assertEqual((c["sites"], c["tenants"], c["roles"], c["tags"], c["states"], c["total"]), (["Main office", "Warehouse"], ["Sales"], ["Access switch", "Server"], ["a", "b"], ["Active", "Planned"], 3))
        names = lambda **want: [r["name"] for r in self.n.preview(want)["rows"]]
        self.assertEqual((names(), names(site="Warehouse"), names(tag="b"), names(vms=False), names(state="Planned"), names(tenant="Sales", role="Server")), (["sw-1", "vm-1", "web"], ["sw-1"], ["sw-1"], ["sw-1", "web"], ["vm-1"], []))
        rows = {r["name"]: r for r in self.n.preview({})["rows"]}
        self.assertEqual((rows["web"]["do"], rows["sw-1"]["do"], rows["sw-1"]["category"], rows["sw-1"]["location"], rows["sw-1"]["department"], rows["vm-1"]["off"]), ("known", "new", "switch", "Warehouse", "Sales", True))
        bring = lambda: unify.bring(self.links, "netbox", "NetBox", "Ada", self.n.preview({})["rows"], {"rows": [{"ref": r["ref"], "device": None} for r in rows.values()]}, time.time())
        self.assertEqual(bring(), {"added": 2, "joined": 0, "skipped": []})
        self.assertEqual(bring(), {"added": 0, "joined": 0, "skipped": []})
        x["name"] = "sw-renamed"                           # the number is what counts
        self.round()
        self.assertEqual(bring()["added"], 0)
        self.assertEqual(len(self.monitor.store.all("SELECT * FROM device")), 3)
        self.assertEqual(self.row(d)["source"], "manual")


class Pages(Base):
    """Through the web server, with an account for each role."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for name, role in (("Sam", "standard"), ("Toni", "technician")):
            assert cls.call("POST", "/api/accounts", {"name": name, "role": role, "password": name + " long password"}, cls.cookie)[0] == 200
        cls.sam, cls.toni = (cls.sign_in(n, n + " long password") for n in ("Sam", "Toni"))

    def ask(self, method, path, body=None, cookie=None, status=200):
        got, data, _ = self.call(method, path, body, cookie or self.cookie)
        self.assertEqual(got, status, (path, data))
        for secret in (READER, WRITER):
            self.assertNotIn(secret.encode(), data)
        return json.loads(data) if data[:1] in b"{[" else data

    def test_from_the_settings_to_a_correction(self):
        n = sim.NetBox()
        self.addCleanup(n.close)
        x = n.device("web", "192.0.2.5/24", site="Main office")
        n.named("dcim/sites", "Warehouse")
        self.ask("POST", "/api/devices", {"name": "Web", "address": "192.0.2.5", "category": "server", "location": "Warehouse"})
        form = {"on": True, "url": n.url, "token": READER, "write": True, "write_token": WRITER}
        self.ask("GET", "/api/netbox", status=400)
        self.assertTrue(all(s["ok"] is not False for s in self.ask("POST", "/api/connections/netbox/test", form)["steps"]))
        self.ask("POST", "/api/connections/netbox", form, self.toni, 403)
        d = self.ask("POST", "/api/connections/netbox", form)
        self.assertEqual({f["key"]: f["set"] for f in d["fields"] if f["kind"] == "secret"}, {"token": True, "write_token": True})
        for _ in range(100):
            d = self.ask("GET", "/api/netbox", cookie=self.toni)
            if d["findings"]:
                break
            time.sleep(0.1)
        f = d["findings"][0]
        self.assertEqual((f["field"], f["ours"], f["theirs"], d["may"]), ("Location", "Warehouse", "Main office", False))
        self.ask("GET", "/api/netbox", cookie=self.sam, status=403)
        self.ask("POST", "/api/netbox/" + f["id"], {"do": "write"}, self.toni, 403)
        self.assertEqual(x["site"]["name"], "Main office")
        self.assertEqual([o["do"] for o in self.ask("GET", "/api/netbox/" + f["id"], cookie=self.toni)["options"]], ["take", "write"])
        d = self.ask("POST", "/api/netbox/" + f["id"], {"do": "write"})
        self.assertEqual((x["site"]["name"], d["finding"]["state"], d["finding"]["by"]), ("Warehouse", "done", "administrator"))
        self.assertIn(b"Warehouse", self.ask("GET", "/api/netbox/export?state=done", cookie=self.toni))
        self.assertEqual(self.ask("GET", "/api/netbox/records?kind=site", cookie=self.toni)["total"], 2)
        self.assertEqual(self.ask("GET", "/api/connections/netbox/changes")["changes"][0]["after"], "Warehouse")
        self.assertIn(self.ask("GET", "/api/connections/netbox/choices")["sites"], (["Main office"], ["Warehouse"]))
        rows = self.ask("POST", "/api/connections/netbox/preview", {})["rows"]
        self.assertEqual(rows[0]["do"], "known")
        self.assertEqual(self.ask("POST", "/api/connections/netbox/import", {"want": {}, "rows": [{"ref": rows[0]["ref"], "device": None}]})["added"], 0)
        self.assertEqual(self.ask("GET", "/api/connections/netbox/hosts")["rows"][0]["how"], "same address")
        log = {(r["text"], r["name"]) for r in self.ask("GET", "/api/access/log")["events"]}
        self.assertTrue({("Entry corrected in NetBox", "administrator"), ("Connection changed", "administrator")} <= log, log)
        for method, path, body, status in (("GET", "/api/netbox/0123456789ab", None, 400), ("GET", "/api/netbox/abc", None, 404), ("GET", "/api/netbox?kind=x", None, 400), ("GET", "/api/netbox/records?kind=x", None, 400), ("DELETE", "/api/netbox/" + f["id"], None, 404), ("POST", "/api/netbox/" + f["id"], {"do": "_decided"}, 400), ("POST", "/api/netbox", {}, 404)):
            self.ask(method, path, body, status=status)
        self.ask("DELETE", "/api/connections/netbox")
        self.ask("GET", "/api/netbox", status=400)


if __name__ == "__main__":
    unittest.main()
