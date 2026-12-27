#!/usr/bin/env python3
"""Bringing assets of GLPI into the list of devices: what would happen, doing it, a later scan, and undoing it."""
import json
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim_glpi as sim  # noqa: E402
from netmedic import connections, devices, glpi_import, glpi_net, inventory, settings  # noqa: E402
from netmedic.core import UserError  # noqa: E402
from test_glpi import Accounts, Assets  # noqa: E402

MAC = "00:00:5e:00:53:%02x"


class Importing(Assets):
    def ready(self, **more):
        n = sim.example(self.sim)
        self.on(**more)
        self.round()
        return n

    def page(self, **more):
        return glpi_import.page(self.links, True, time.time(), **more)

    def bring(self, refs="all", groups=None, who="ada"):
        return glpi_import.apply(self.links, who, {"refs": refs, "groups": groups, "stamp": self.page()["stamp"]}, time.time())

    def undo(self, **body):
        return inventory.undo(self.links, "ada", body, time.time())

    def all(self):
        return self.monitor.store.all("SELECT * FROM device ORDER BY id")

    def named(self, name):
        rows = [d for d in self.all() if d["name"] == name]
        self.assertEqual(len(rows), 1, name)
        return rows[0]

    def do(self):
        return {r["name"].split(" (")[0]: (r["do"], r["why"]) for r in self.page()["rows"]}

    def status(self, d):
        self.links.changed()
        return devices.show(d, self.monitor, settings.current(), time.time())["status"]

    # --- importing

    def test_nothing_is_imported_by_itself(self):
        self.ready(bring="all")
        self.assertEqual(self.all(), [], "the preview comes first")
        p = self.page()
        self.assertEqual((p["ready"], p["total"]["missing"], p["total"]["imported"]), (6, 6, 0))
        self.assertEqual(next(r["network"] for r in p["rows"] if r["name"] == "PRN-F2"), ["00:00:5e:00:53:40", "192.0.2.140"])
        self.assertEqual(self.page(do="ready")["fit"], 6)
        self.assertEqual({g["key"]: g["total"] for g in p["groups"] if g["total"]}, {"computer": 1, "laptop": 1, "server": 1, "printer": 1, "switch": 1, "phone": 1})

    def test_an_import_enters_what_glpi_knows(self):
        n = self.ready()
        asked = len(self.sim.asked)
        r = self.bring()
        self.assertEqual(r["devices"], 6)
        self.assertEqual(len(self.sim.asked), asked, "GLPI is not even asked")
        d = self.named("PC-ACCT-10")
        self.assertEqual({k: d[k] for k in ("category", "address", "ip", "important", "state", "source", "department", "first", "last", "checked")}, {"category": "workstation", "address": "", "ip": None, "important": 0, "state": "known", "source": "glpi", "department": "Accounting", "first": None, "last": None, "checked": None})
        self.assertEqual({k: self.fact(d["id"])[k] for k in ("user", "maker", "model", "serial", "asset")}, {"user": "Dana Reed", "maker": "Example Computers", "model": "Micro 7010", "serial": "EXC7010A", "asset": "A-0110"})
        self.assertEqual({x["name"]: x["category"] for x in self.all()}, {"PC-ACCT-10": "workstation", "NB-SALES-04": "laptop", "srv-files-1.example.com": "server", "PRN-F2": "printer", "SW-CORE-1": "switch", "TEL-101": "phone"})
        self.assertEqual(self.refs()["Computer:%d" % n["pc"]], d["id"])
        self.assertEqual((self.page()["total"]["imported"], self.page()["ready"]), (6, 0))
        with self.assertRaises(UserError):
            self.bring()
        self.round()
        self.assertEqual(len(self.all()), 6, "a synchronization makes no second ones")

    def test_only_chosen_categories(self):
        self.ready(groups=["printer", "switch"])
        self.assertEqual(self.do()["TEL-101"], ("skip", glpi_import.WHY["group"]))
        self.assertEqual(self.bring(groups=["printer"])["devices"], 1)
        self.assertEqual([d["name"] for d in self.all()], ["PRN-F2"])
        self.assertEqual(self.page()["reasons"], [[glpi_import.WHY["group"], 4]])

    def test_the_preview_must_be_the_current_one(self):
        self.ready()
        old = self.page()["stamp"]
        self.sim.asset("Printer", "PRN-F3", serial="EXP400E")
        self.round()
        with self.assertRaisesRegex(UserError, "since the preview"):
            glpi_import.apply(self.links, "ada", {"refs": "all", "groups": None, "stamp": old}, time.time())
        for bad in ({}, {"refs": [], "groups": None, "stamp": ""}, {"refs": "all", "groups": ["nonsense"], "stamp": ""}, {"refs": [1], "groups": None, "stamp": ""}, {"refs": ["Computer:999999"], "groups": None, "stamp": ""}, []):
            with self.assertRaises(UserError):
                glpi_import.apply(self.links, "ada", bad, time.time())
        self.assertEqual(self.all(), [])

    def test_without_a_preview_the_synchronization_imports(self):
        self.ready(bring="all", preview=False)
        self.assertEqual(len(self.all()), 6)
        self.assertEqual({r["who"] for r in self.links.db.all("SELECT who FROM enrich WHERE field = 'import'")}, {"NetMedic"})
        self.on(bring="update", preview=False)
        self.sim.asset("Printer", "PRN-F3", serial="EXP400E")
        self.round()
        self.assertEqual(len(self.all()), 6)

    def test_what_a_scan_found_waits_for_the_preview(self):
        self.on(bring="found")
        sim.example(self.sim)
        key = self.found("Device 192.0.2.140", "192.0.2.140", "00:00:5e:00:53:40")
        self.round()
        self.assertEqual(self.row(key)["state"], "new")
        self.assertEqual(self.do()["PRN-F2"][0], "adopt")
        self.bring(["Printer:%s" % next(r for r in self.refs()).split(":")[1]])
        d = self.row(key)
        self.assertEqual((d["state"], d["name"], d["last"] is not None), ("known", "PRN-F2", True))
        self.assertEqual(len(self.all()), 1)

    def test_every_reason(self):
        a = self.sim.asset
        a("Computer", "PC-1", serial="SAME1")
        a("Computer", "PC-1B", serial="SAME1")
        a("Peripheral", "Desk lamp", type="Lamp")
        a("Peripheral", "Door camera", type="IP camera")
        a("Phone", "Cell of the van", type="Smartphone")
        a("Computer", "")
        known = self.device("PC-ACCT-07", "192.0.2.7")
        a("Computer", "PC-ACCT-07", serial="S7")
        shared = self.device("Reception", "192.0.2.9")
        a("Printer", "Front desk printer", serial="S9", nics=[("LAN", MAC % 0x99, ["192.0.2.9"])])
        self.on(kinds=["Computer", "Peripheral", "Phone", "Printer"])
        self.round()
        do = self.do()
        self.assertEqual([do[k][0] for k in ("PC-1", "PC-1B", "Desk lamp", "Door camera", "Cell of the van", "PC-ACCT-07", "Front desk printer")], ["double", "double", "skip", "new", "skip", "matched", "ask"])
        self.assertIn("the same serial number", do["PC-1"][1])
        self.assertIn("Reception", do["Front desk printer"][1])
        self.assertIn(("skip", glpi_import.WHY["bare"]), do.values())
        self.assertEqual(self.bring()["devices"], 1)
        t = self.page()["total"]
        self.assertEqual((t["total"], t["imported"], t["matched"], t["duplicates"], t["review"], t["skipped"]), (8, 1, 1, 2, 1, 3))
        self.assertEqual(t["total"], t["imported"] + t["matched"] + t["missing"], "every asset is counted once")
        ref = next(r["ref"] for r in self.page()["rows"] if r["name"] == "PC-1")
        self.assertEqual(self.bring([ref])["devices"], 1, "whoever has looked at it may import it")
        self.assertEqual((self.row(known)["name"], self.row(shared)["name"]), ("PC-ACCT-07", "Reception"))

    def test_groups(self):
        base = {"kind": "Computer", "type": "", "model": "", "host": "x", "os": "", "nics": []}
        for want, more in (("laptop", {"type": "Convertible"}), ("server", {"type": "Rack Mount Chassis"}), ("computer", {"type": "Mini PC"}), ("printer", {"kind": "Printer"}), ("mobile", {"kind": "Phone", "type": "Smartphone"}), ("phone", {"kind": "Phone", "type": "Desk phone"}), ("firewall", {"kind": "NetworkEquipment", "type": "Firewall"}),
                           ("access_point", {"kind": "NetworkEquipment", "host": "HQ-AP10"}), ("switch", {"kind": "NetworkEquipment", "host": "SW-2"}), ("router", {"kind": "NetworkEquipment", "type": "Router"}), ("other", {"kind": "NetworkEquipment"}), ("other", {"kind": "NetworkEquipment", "host": "apart"}), ("plain", {"kind": "Monitor"})):
            self.assertEqual(glpi_import.group_of(dict(base, **more)), want, more)

    def test_what_people_entered_stays(self):
        key = self.device("PC-ACCT-10", "192.0.2.110", location="My own words", department="Mine", notes="Do not touch", category="other")
        self.ready(bring="all", preview=False)
        d = self.row(key)
        self.assertEqual((d["name"], d["location"], d["department"], d["notes"], d["source"]), ("PC-ACCT-10", "My own words", "Mine", "Do not touch", "manual"))
        self.assertEqual(len(self.all()), 6)

    def test_a_full_list(self):
        self.ready()
        with mock.patch.object(devices, "MAX_DEVICES", 3):
            with self.assertRaisesRegex(UserError, "room for 3 more"):
                self.bring()
            self.assertEqual(self.all(), [])
            self.assertEqual(self.bring(groups=["printer", "switch"])["devices"], 2)

    # --- the statuses, and leaving imported devices alone

    def test_never_offline_and_never_looked_for(self):
        self.ready()
        self.sim.asset("Printer", "7", serial="ONLY-A-SERIAL")
        self.round()
        self.bring()
        self.assertEqual({self.status(d) for d in self.all() if d["name"] != "7"}, {"awaiting"})
        self.assertEqual(self.status(self.named("7")), "inventory")
        looked = []
        with mock.patch.object(devices.kernel, "neighbours", return_value=[]), mock.patch.object(devices, "look", lambda d, *x: looked.append(d["name"]) or (False, "", None, None)):
            self.monitor.devices._look(settings.current(), time.time())
            self.assertEqual(looked, [])
            self.assertEqual(devices.watched(self.monitor.store), [])
            d = self.named("PRN-F2")
            devices.look_now(self.monitor, d["id"], time.time())
        self.assertEqual((looked, self.status(self.row(d["id"]))), (["PRN-F2"], "never"))
        self.on(associate=False)
        self.assertEqual(self.status(self.named("SW-CORE-1")), "inventory", "nobody will look for it")
        self.g.save({"on": False})
        self.assertEqual(self.status(self.named("SW-CORE-1")), "inventory")

    # --- a scan finds it later

    def test_a_later_scan(self):
        self.ready()
        self.bring()
        d = self.named("PRN-F2")
        self.assertEqual(d["mac"], "00:00:5e:00:53:40")
        self.monitor.devices.enter([("192.0.2.140", "00:00:5e:00:53:40", None)], settings.current(), time.time())
        after = self.row(d["id"])
        self.assertEqual((after["ip"], after["last"] is not None, len(self.all())), ("192.0.2.140", True, 6))

    def test_one_of_several_network_cards(self):
        n = self.ready()
        self.bring()
        d = self.named("PC-ACCT-10")
        self.assertIsNone(d["mac"], "nobody knows which of its cards is in use")
        other = self.found("Device 192.0.2.111", "192.0.2.111", "00:00:5e:00:53:11")
        self.round()
        after = self.row(d["id"])
        self.assertEqual((after["name"], after["mac"], after["ip"], after["last"] is not None), ("PC-ACCT-10", "00:00:5e:00:53:11", "192.0.2.111", True))
        self.assertIsNone(self.row(other))
        self.assertEqual(self.refs()["Computer:%d" % n["pc"]], d["id"])
        r = self.links.db.one("SELECT * FROM enrich WHERE field = 'fold'")
        self.assertEqual((r["who"], r["device"]), ("NetMedic", d["id"]))
        self.assertEqual(self.undo(ids=[r["id"]])["values"], 1)
        back, again = self.row(d["id"]), self.row(other)
        self.assertEqual((back["mac"], back["last"], again["mac"], again["name"], again["state"]), (None, None, "00:00:5e:00:53:11", "Device 192.0.2.111", "new"))
        self.round()
        self.assertEqual(len(self.all()), 7, "what somebody has taken apart stays apart")

    def test_two_that_fit_need_a_person(self):
        self.ready()
        self.bring()
        self.found("Device 192.0.2.110", "192.0.2.110", "00:00:5e:00:53:10")
        self.found("Device 192.0.2.111", "192.0.2.111", "00:00:5e:00:53:11")
        self.round()
        self.assertEqual(len(self.all()), 8)
        self.assertEqual(len([x for x in inventory.Book(self.links).open() if x["second"]]), 2)

    def test_with_a_note_nobody_decides_alone(self):
        self.ready()
        self.bring()
        key = self.found("Device 192.0.2.111", "192.0.2.111", "00:00:5e:00:53:11")
        self.monitor.store.write(("UPDATE device SET notes = 'Under the desk' WHERE id = ?", (key,)))
        self.round()
        self.assertEqual(self.row(key)["notes"], "Under the desk")

    def test_not_joined_if_nobody_wants_it(self):
        self.ready(associate=False)
        self.bring()
        self.assertIsNone(self.named("PRN-F2")["mac"])
        self.found("Device 192.0.2.140", "192.0.2.140", "00:00:5e:00:53:40")
        self.round()
        self.assertEqual(len(self.all()), 7)

    def test_a_known_device_takes_over_by_hand(self):
        n = self.ready()
        self.bring()
        key, ref = self.device("The printer upstairs", "192.0.2.140", notes="Paper is in the closet"), "Printer:%d" % n["printer"]
        old = self.named("PRN-F2")
        self.assertEqual(inventory.associate(self.links, "ada", {"ref": ref, "device": key}, time.time()), key)
        self.assertIsNone(self.row(old["id"]))
        d = self.row(key)
        self.assertEqual((d["name"], d["notes"], self.refs()[ref]), ("The printer upstairs", "Paper is in the closet", key))
        r = self.links.db.one("SELECT * FROM enrich WHERE field = 'fold'")
        self.assertEqual(self.undo(ids=[r["id"]])["values"], 1)
        self.assertEqual((self.row(old["id"])["name"], self.row(key)["notes"]), ("PRN-F2", "Paper is in the closet"))

    def test_a_found_device_joined_by_hand(self):
        """The imported one stays, and the answer says which device it is now."""
        n = self.ready(associate=False)
        self.bring()
        d, key = self.named("PRN-F2"), self.found("Device 192.0.2.140", "192.0.2.140", "00:00:5e:00:53:40")
        self.assertEqual(inventory.associate(self.links, "ada", {"ref": "Printer:%d" % n["printer"], "device": key}, time.time()), d["id"])
        self.assertIsNone(self.row(key))
        self.assertEqual((self.row(d["id"])["mac"], self.row(d["id"])["ip"]), ("00:00:5e:00:53:40", "192.0.2.140"))

    def test_without_the_permission_nobody_is_named(self):
        self.ready()
        self.sim.asset("Computer", "PC-ACCT-10B (Dana Reed)", serial="EXC7010A", user=self.sim.user("dreed2", "Dana", "Reed"), comment="Belongs to Dana")
        self.g.save({"fields": self.g.set["fields"] + ["text"]})
        self.round()
        p = glpi_import.page(self.links, False, time.time())
        self.assertEqual(p["total"]["duplicates"], 2)
        self.assertNotIn("Dana", json.dumps(p))
        self.assertIn("Dana", json.dumps(self.page()))
        self.bring([r["ref"] for r in p["rows"]])
        kept = json.dumps(self.links.db.all("SELECT * FROM enrich WHERE field = 'import'"))
        self.assertNotIn("Dana", kept)
        self.assertNotIn("Dana", json.dumps(inventory.history(self.links, False)))

    # --- undoing

    def test_undoing_an_import(self):
        self.ready()
        r = self.bring()
        a, b = self.named("PRN-F2"), self.named("SW-CORE-1")
        self.monitor.store.write(("UPDATE device SET notes = 'New toner' WHERE id = ?", (a["id"],)))
        self.monitor.store.write(("UPDATE device SET last = ?, first = ? WHERE id = ?", (time.time(), time.time(), b["id"])))
        out = self.undo(batch=r["batch"])
        self.assertEqual((out["values"], sorted(x.split(":")[0] for x in out["kept"])), (4, ["PRN-F2", "SW-CORE-1"]))
        self.assertEqual(sorted(d["name"] for d in self.all()), ["PRN-F2", "SW-CORE-1"])
        self.assertEqual(self.do()["TEL-101"], ("skip", glpi_import.WHY["removed"]))
        self.on(bring="all", preview=False)
        self.round()
        self.assertEqual(len(self.all()), 2, "what somebody has undone does not come back by itself")
        ref = next(x["ref"] for x in self.page()["rows"] if x["name"] == "TEL-101")
        self.assertEqual(self.bring([ref])["devices"], 1)

    def test_a_deleted_import_stays_deleted(self):
        self.ready(bring="all", preview=False)
        d = self.named("TEL-101")
        devices.delete(self.monitor.store, d["id"])
        self.round()
        self.assertEqual(len(self.all()), 5)
        self.assertEqual(self.do()["TEL-101"][0], "skip")

    def test_the_history_keeps_imports(self):
        self.ready()
        self.bring()
        self.links.db.write(("UPDATE enrich SET time = ?", (1000,)))
        self.links.clean_up(settings.current(), time.time())
        self.assertEqual(len(self.links.db.all("SELECT * FROM enrich WHERE field = 'import'")), 6)

    # --- settings of an older version

    def test_the_switch_of_an_older_version(self):
        self.on()
        with open(self.g.path, encoding="utf-8") as f:
            whole = json.load(f)
        old = whole
        for k in ("bring", "preview", "associate", "groups", "version", "files"):
            old.pop(k, None)
        for adopt, want in ((True, ("found", False)), (False, ("update", True))):
            with open(self.g.path, "w", encoding="utf-8") as f:
                json.dump(dict(old, adopt=adopt), f)
            links = connections.installed(self.monitor, self.folder.name)
            self.addCleanup(links.stop)
            s = links.services["glpi"].set
            self.assertEqual((s["bring"], s["preview"], s["associate"], s["on"]), want + (True, True))


class Network(Assets):
    """What the new API tells about ports and addresses."""

    def ready(self, api="2.3.0", scope=True, **more):
        self.sim.close()
        self.sim = sim.Glpi(api=api)
        self.addCleanup(self.sim.close)
        self.sim.graphql = scope
        n = sim.example(self.sim)
        self.connect(**more)
        return n

    def cards(self, kind, i):
        return {x["mac"]: x["ips"] for x in self.g.assets()["%s:%d" % (kind, i)]["nics"] if x["mac"]}

    def test_ports_of_everything(self):
        n = self.ready()
        info = self.round()
        self.assertEqual((info["hidden"], info["network"]["ports"]), ([], ""))
        self.assertEqual([list(self.cards(k, n[x])) for k, x in (("Printer", "printer"), ("NetworkEquipment", "switch"), ("Phone", "phone"))], [["00:00:5e:00:53:40"], ["00:00:5e:00:53:01"], ["00:00:5e:00:53:50"]])
        self.assertEqual(len(self.cards("Computer", n["pc"])), 3, "a card that two places name is one card")

    def test_without_the_scope(self):
        n = self.ready(scope=False)
        info = self.round()
        self.assertIn("graphql", info["network"]["ports"])
        self.assertEqual((info["assets"], info["hidden"], self.cards("Printer", n["printer"])), (6, ["network ports"], {}))
        self.assertIn("00:00:5e:00:53:10", self.cards("Computer", n["pc"]))
        steps = [s["text"] for s in self.g.try_settings({"url": self.sim.url})]
        self.assertTrue(any("does not have the scope \"graphql\"" in t for t in steps), steps)

    def test_ports_that_may_not_be_read(self):
        self.ready()
        self.sim.forbidden = {"NetworkPort"}
        self.assertEqual(self.round()["hidden"], ["network ports"])

    def test_an_older_new_api(self):
        self.ready(api="2.1.0")
        info = self.round()
        self.assertEqual(self.sim.questions, [])
        self.assertEqual(info["assets"], 6)

    def test_many_ports(self):
        n = self.ready()
        for i in range(20):
            self.sim.asset("Printer", "P-%d" % i, nics=[("LAN", MAC % (0x60 + i), [])])
        with mock.patch.object(glpi_net, "SIZE", 10):
            self.round()
        self.assertEqual(len(self.sim.questions), 3)
        self.assertEqual(sum(bool(a["nics"]) for a in self.g.assets().values() if a["kind"] == "Printer"), 21)
        self.assertTrue(self.cards("Printer", n["printer"]))

    def test_the_addresses_of_the_agents(self):
        n = self.ready()
        self.sim.agent("Computer", n["pc"], "192.0.2.110")
        self.sim.agent("Computer", n["laptop"], "198.51.100.1")
        self.sim.agent("Computer", n["server"], "198.51.100.1")
        self.round()
        ips = lambda x: [ip for c in self.g.assets()["Computer:%d" % n[x]]["nics"] for ip in c["ips"]]          # noqa: E731
        self.assertEqual((ips("pc"), ips("laptop"), ips("server")), (["192.0.2.110"], [], []), "the address of a router says nothing")
        self.sim.forbidden = {"Agent"}
        self.assertIn("agents", self.round()["network"])

    def test_inventory_files_only_on_request(self):
        n = self.ready()
        self.sim.agent("Computer", n["pc"], "192.0.2.110", networks=[{"description": "Ethernet", "mac": "00:00:5E:00:53:10", "ipaddress": "192.0.2.110"}, {"description": "Loopback", "ipaddress": "127.0.0.1"}, "nonsense"], users=[{"login": "very-private"}], softwares=[{"name": "secret-program"}])
        self.round()
        self.assertFalse(any("InventoryFile" in p for _, p, *_ in self.sim.asked))
        self.g.save({"files": True})
        self.round()
        self.assertEqual(self.cards("Computer", n["pc"])["00:00:5e:00:53:10"], ["192.0.2.110"])
        kept = json.dumps(self.g.assets())
        self.assertFalse("very-private" in kept or "secret-program" in kept)
        self.sim.asked.clear()
        self.round()
        self.assertFalse(any("InventoryFile" in p for _, p, *_ in self.sim.asked), "nothing has changed there")
        self.assertEqual(self.cards("Computer", n["pc"])["00:00:5e:00:53:10"], ["192.0.2.110"])

    def test_both_versions(self):
        n = self.ready(api="2.3.0 3.0.0")
        self.assertEqual((self.round()["api"], self.g.state()["info"]["offered"]), ("2.3.0", ["2.3.0", "3.0.0"]))
        two = self.g.assets()
        self.g.save({"version": "3"})
        self.links.db.write(("DELETE FROM remote WHERE service = ?", ("glpi",)))
        self.assertEqual(self.round()["api"], "3.0.0")
        self.assertEqual(self.g.assets(), two, "both tell the same")
        self.assertEqual(self.g.assets()["Computer:%d" % n["pc"]]["user"], "Dana Reed")
        steps = [s["text"] for s in self.g.try_settings({"url": self.sim.url})]
        self.assertTrue(any("in the versions 2.3.0 and 3.0.0. NetMedic uses 3.0.0" in t for t in steps), steps)

    def test_why_the_numbers_differ(self):
        for way in ("v1", "v2"):
            self.ready() if way == "v2" else (sim.example(self.sim), self.on())
            self.sim.asset("Computer", "Old one", is_deleted=True)
            self.sim.asset("Computer", "Template", is_template=True)
            info = self.round()
            t = info["totals"]["Computer"]
            self.assertEqual((t["trash"], t["read"], t["used"], t["outside"]), (1 if way == "v2" else 0, 3, 3, 0), way)
            self.assertEqual(t["total"], t["trash"] + t["templates"] + t["read"], "nothing is missing without a reason")
        self.assertEqual(t["total"], 5)
        self.g.save({"locations": "Floor 2"})
        t = self.round()["totals"]
        self.assertEqual((t["Computer"]["outside"], t["Computer"]["used"]), (2, 1))

    def test_merging(self):
        nic = lambda mac, *ips: {"name": "", "mac": mac, "ips": list(ips), "host": "", "virtual": False, "kind": ""}          # noqa: E731
        self.assertEqual([(x["mac"], x["ips"]) for x in glpi_net.merged([nic("a", "1")], [nic("a", "2"), nic("b")], [nic("", "2")], [nic("", "3")])], [("a", ["1", "2"]), ("b", []), ("", ["3"])])


class Large(Importing):
    """5,600 assets, some of them known, twice or unclear. NETMEDIC_TIMES=1 prints how long each step takes."""

    def timed(self, words, do):
        at = time.perf_counter()
        out = do()
        took = time.perf_counter() - at
        if os.environ.get("NETMEDIC_TIMES"):
            print("%7.0f ms  %s" % (took * 1000, words), flush=True)
        self.assertLess(took, 60, words)
        return out

    def test_thousands(self):
        kinds = ["Computer", "Computer", "NetworkEquipment", "Printer", "Phone"]
        mac = lambda n: "00:00:5e:%02x:%02x:%02x" % (n >> 16 & 255, n >> 8 & 255, n & 255)          # noqa: E731
        for n in range(5500):
            self.sim.asset(kinds[n % 5], "ASSET-%05d" % n, maker="Example", model="Model %d" % (n % 40), serial="SER%06d" % n, type="Switch" if n % 5 == 2 else "", location="Building %d" % (n % 30), nics=[("LAN", mac(n), ["10.%d.%d.%d" % (n >> 16, n >> 8 & 255, n & 255)])])
        for n in range(100):                               # the same serial number again
            self.sim.asset("Computer", "COPY-%05d" % n, serial="SER%06d" % n)
        self.monitor.store.write(*[("INSERT INTO device (name, text, category, address, mac, state, source, created, notes) VALUES (?, '', 'other', '', ?, 'known', 'manual', ?, 'mine')", ("Known %d" % n, mac(n), time.time())) for n in range(1000, 1500)])
        self.on(url=self.sim.url)
        self.timed("Synchronize 5,600 assets", self.round)
        p = self.timed("The page with the preview", self.page)
        self.assertEqual({k: p["total"][k] for k in ("total", "matched", "duplicates", "ready", "imported")}, {"total": 5600, "matched": 500, "duplicates": 200, "ready": 4900, "imported": 0})
        r = self.timed("Import 4,900 devices", self.bring)
        self.assertEqual((r["devices"], len(self.all())), (4900, 5400))
        macs = [d["mac"] for d in self.all() if d["mac"]]
        self.assertEqual(len(macs), len(set(macs)))
        self.assertEqual(self.monitor.store.one("SELECT count(*) AS n FROM device WHERE important = 1 OR checked IS NOT NULL OR last IS NOT NULL")["n"], 0, "nothing is watched or looked for")
        now = time.time()
        with mock.patch.object(devices, "look", side_effect=AssertionError("it was looked for")):
            self.monitor.store.write(("UPDATE device SET state = 'ignored' WHERE source = 'manual'", ()))
            self.monitor.devices._look(settings.current(), now)
            self.monitor.store.write(("UPDATE device SET state = 'known' WHERE source = 'manual'", ()))

        def listed():
            out = devices.view(self.monitor, settings.current(), now, False)
            inventory.decorate(self.links, out["devices"], True, now)
            return out
        self.links.changed()
        out = self.timed("The list of 5,400 devices, from the beginning", listed)
        for by in ("name", "ip", "serial"):
            some = self.timed("Sorted by " + by, lambda: devices.narrow(dict(out), lambda k: {"sort": by}.get(k, "")))
        self.assertEqual((some["fit"], some["counts"]["unseen"], some["counts"]["offline"]), (5400, 5400, 0))
        self.timed("The page with the preview, after the import", self.page)
        self.timed("Synchronize again", self.round)
        self.assertEqual(len(self.all()), 5400, "no second ones")
        for n in range(0, 200):                            # a scan sees them; each is one of the imported devices
            self.assertEqual(self.monitor.store.one("SELECT count(*) AS n FROM device WHERE mac = ?", mac(n + 300))["n"], 1)
        self.timed("A scan finds 200 of them", lambda: self.monitor.devices.enter([("10.0.%d.%d" % (n >> 8, n & 255), mac(n), None) for n in range(300, 500)], settings.current(), now))
        self.assertEqual((len(self.all()), self.monitor.store.one("SELECT count(*) AS n FROM device WHERE last IS NOT NULL")["n"]), (5400, 200))
        back = self.timed("Undo the import", lambda: self.undo(batch=r["batch"]))
        self.assertEqual((back["values"], len(self.all())), (4700, 700), "what was seen since then stays")
        self.assertEqual(self.monitor.store.one("SELECT count(*) AS n FROM device WHERE notes = 'mine'")["n"], 500)


for _name in [n for n in dir(Importing) if n.startswith("test_")]:
    setattr(Large, _name, None)


class ImportPages(Accounts):
    """Over HTTP: who may do what, and the list with its columns."""

    def test_from_the_preview_to_the_undo(self):
        self.ask("POST", "/api/connections/glpi", self.settings(user_token=sim.TOKEN, api="v1"))
        self.ask("POST", "/api/glpi/now", {})
        for _ in range(100):
            d = self.ask("GET", "/api/glpi/import")
            if d["ready"]:
                break
            time.sleep(0.1)
        self.assertEqual((d["ready"], d["may"], d["people"]), (6, True, True))
        body = {"refs": "all", "groups": None, "stamp": d["stamp"]}
        self.ask("POST", "/api/glpi/import", body, self.sam, 403)
        self.ask("GET", "/api/glpi/import", cookie=self.sam, status=403)
        self.ask("GET", "/api/glpi/import?do=nonsense", status=400)
        r = self.ask("POST", "/api/glpi/import", body)
        self.assertEqual(r["devices"], 6)
        d = self.ask("GET", "/api/devices?page=0&sort=model&show=")
        self.assertEqual([x["facts"]["model"] for x in d["devices"]], ["ES-48", "LaserPro 400", "Latitude 5440", "Micro 7010", "PowerRack 750", "V45"])
        self.assertEqual((d["counts"]["unseen"], d["counts"]["offline"]), (6, 0))
        self.assertEqual({(x["status"], x["verified"]) for x in d["devices"]}, {("awaiting", "yes")})
        x = next(x for x in d["devices"] if x["name"] == "PC-ACCT-10")
        self.assertEqual((x["glpi"]["ip"], x["address"], x["ip"]), ("192.0.2.110", "", None))
        self.assertTrue(x["glpi"]["link"].startswith(self.sim.url + "/front/computer.form.php?id="))
        for column in devices.SORTS:
            up, down = ([x["name"] for x in self.ask("GET", "/api/devices?page=0&sort=%s&order=%s" % (column, order))["devices"]] for order in ("", "down"))
            self.assertEqual(sorted(up), sorted(down), column)
        self.assertEqual([x["name"] for x in self.ask("GET", "/api/devices?page=0&sort=name&order=down")["devices"]][0], "TEL-101")
        self.assertEqual(self.ask("GET", "/api/devices?page=0&status=awaiting&verified=yes&q=192.0.2.110")["fit"], 1)
        self.ask("GET", "/api/devices?page=0&sort=nonsense", status=400)
        self.assertEqual(self.ask("GET", "/api/glpi/history")["batches"][0]["rows"][0]["label"], "Import")
        self.assertEqual(self.ask("POST", "/api/glpi/undo", {"batch": r["batch"]})["values"], 6)
        self.assertEqual(self.ask("GET", "/api/devices?page=0")["pool"], 0)


if __name__ == "__main__":
    unittest.main()
