#!/usr/bin/env python3
"""Bringing assets of GLPI into the list of devices: what would happen, doing it, a later scan, and undoing it."""
import json
import os
import sys
import threading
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


class Import(Assets):
    """What the tests of the import have in common."""

    def ready(self, **more):
        n = sim.example(self.sim)
        self.on(**more)
        self.round()
        return n

    def page(self, **more):
        return glpi_import.page(self.links, True, time.time(), **more)

    def preview(self, refs=(), groups=None, network=False):
        """What the page asks for before an import: all that is clear (groups None), or some assets."""
        return glpi_import.preview(self.links, True, {"groups": ([] if refs else [k for k, _ in glpi_import.GROUPS]) if groups is None else groups, "refs": list(refs), "network": network}, time.time())

    def marks(self, *a, **k):
        return {r["ref"]: r["mark"] for r in self.preview(*a, **k)["rows"]}

    def confirm(self, marks, who="ada"):
        return glpi_import.apply(self.links, who, {"assets": marks}, time.time())

    def bring(self, refs=(), **more):
        return self.confirm(self.marks(refs, **more))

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


class Importing(Import):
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
        self.assertEqual(r["imported"], 6)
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
        self.assertEqual(self.bring(groups=["printer"])["imported"], 1)
        self.assertEqual([d["name"] for d in self.all()], ["PRN-F2"])
        self.assertEqual(self.page()["reasons"], [[glpi_import.WHY["group"], 4]])

    def test_what_else_changes_does_not_matter(self):
        n = self.ready()
        seen = self.marks()
        self.sim.asset("Printer", "PRN-F3", serial="EXP400E")          # one more
        self.sim.change("Computer", n["laptop"], comment="has a new bag")
        self.round()
        self.found("Device 192.0.2.77", "192.0.2.77")
        r = self.confirm(seen)
        self.assertEqual([r[k] for k in glpi_import.OUTCOMES], [6, 0, 0, 0, 0])
        self.assertEqual(self.page()["ready"], 1, "the new one was not in the preview")

    def test_each_asset_is_looked_at_again(self):
        n = self.ready()
        seen = self.marks()
        self.sim.change("Computer", n["pc"], serial="ANOTHER1")
        self.sim.change("Printer", n["printer"], is_deleted=1)
        self.sim.asset("Computer", "SPARE-1", serial="EXR750C")          # the serial number of the server again
        key = self.found("sw-core-1", "192.0.2.2", "00:00:5e:00:53:01")
        phone = devices.save(self.monitor.store, {"name": "My phone", "address": "", "mac": "00:00:5e:00:53:50", "notes": "mine"}, None, "manual", time.time())
        self.round()
        r = self.confirm(seen)
        self.assertEqual([r[k] for k in ("imported", "matched", "skipped", "duplicate", "failed", "total", "done")], [1, 2, 2, 1, 0, 6, 6], r["rows"])
        why = {x["name"]: (x["outcome"], x["why"]) for x in r["rows"]}
        self.assertEqual(why["PC-ACCT-10"], ("skipped", "It has changed in GLPI since the preview: serial number"))
        self.assertEqual(why["Printer %d" % n["printer"]], ("skipped", "GLPI no longer has it, or the settings leave it out"))
        self.assertEqual(why["srv-files-1.example.com"][0], "duplicate")
        self.assertEqual(why["SW-CORE-1"], ("matched", "A scan has found it in the meantime: sw-core-1"))
        self.assertEqual(why["TEL-101"], ("matched", "It belongs to a device already: My phone"))
        self.assertEqual(sorted(d["name"] for d in self.all()), ["My phone", "NB-SALES-04", "sw-core-1"])
        self.assertEqual((self.row(key)["state"], self.named("My phone")["notes"], phone), ("new", "mine", self.named("My phone")["id"]))
        self.assertEqual({tuple(x[:1]) + (x[2],) for x in r["reasons"]}, {("matched", 1), ("skipped", 1), ("duplicate", 1)})

    def test_found_after_the_preview_and_before_any_synchronization(self):
        self.ready()
        seen = self.marks()
        key = self.found("Device 192.0.2.140", "192.0.2.140", "00:00:5e:00:53:40")
        self.on(bring="found")
        r = self.confirm(seen)
        self.assertEqual((r["imported"], r["matched"], len(self.all())), (5, 1, 6), "no second entry for the same machine")
        self.assertEqual((self.row(key)["state"], self.row(key)["name"]), ("known", "PRN-F2"), "the settings want found devices to become known")

    def test_a_scan_and_an_import_enter_the_same_machine(self):
        store, real, late = self.monitor.store, self.monitor.store.one, []

        def other():
            try:
                store.write(("INSERT INTO device (name, text, category, address, mac, state, source, created) VALUES ('PRN-F2', '', 'printer', '', ?, 'known', 'glpi', 1)", (MAC % 0x40,)))
            except UserError as e:                         # it comes too late, and the scan is not disturbed
                late.append(e)

        def one(sql, *args):
            out = real(sql, *args)
            if "count(*)" in sql and not late:             # the scan has looked, and is about to write
                late.append(threading.Thread(target=other))
                late[0].start()
                late[0].join(0.3)
            return out
        with mock.patch.object(store, "one", one):
            self.monitor.devices.enter([("192.0.2.140", MAC % 0x40, None), ("192.0.2.141", MAC % 0x41, None)], settings.current(), time.time())
        late[0].join(10)
        self.assertEqual([d["mac"] for d in self.all()], [MAC % 0x40, MAC % 0x41])

    def test_twice_in_glpi_is_imported_once(self):
        for name in ("PC-1", "PC-1B", "PC-1C"):
            self.sim.asset("Computer", name, serial="SAME1")
        self.on()
        self.round()
        refs = [r["ref"] for r in self.page()["rows"]]
        self.assertEqual(self.preview()["rows"], [], "none by itself")
        r = self.bring(refs)
        self.assertEqual((r["imported"], r["duplicate"], len(self.all())), (1, 2, 1))
        r = self.bring([r["ref"] for r in self.page(do="double")["rows"]])
        self.assertEqual((r["imported"], r["duplicate"], r["batch"]), (0, 2, None))

    def test_one_device(self):
        n = self.ready()
        r = self.bring(["Printer:%d" % n["printer"]])
        self.assertEqual((r["imported"], r["total"], [d["name"] for d in self.all()]), (1, 1, ["PRN-F2"]))
        self.assertEqual(self.undo(batch=r["batch"])["values"], 1)
        self.assertEqual(self.all(), [])

    def test_bad_requests(self):
        self.ready()
        good = self.marks()
        ref, mark = next(iter(good.items()))
        for bad in ({}, {"assets": {}}, {"assets": [ref]}, {"assets": {ref: "x"}}, {"assets": {ref: 1}}, {"assets": {ref: mark + "x"}}, {"refs": "all", "groups": None, "stamp": "x"}, []):
            with self.assertRaises(UserError):
                glpi_import.apply(self.links, "ada", bad, time.time())
        for bad in ({}, {"groups": ["nonsense"], "refs": [], "network": False}, {"groups": [], "refs": [1], "network": False}, {"groups": [], "refs": [], "network": 1}, []):
            with self.assertRaises(UserError):
                glpi_import.preview(self.links, True, bad, time.time())
        r = self.confirm({"Computer:999999": mark})
        self.assertEqual((r["imported"], r["skipped"]), (0, 1))
        self.assertEqual(self.all(), [])

    def test_only_with_network_information(self):
        self.sim.asset("Printer", "PRN-X1", serial="NOPE1")
        self.sim.asset("Printer", "PRN-X2", serial="YES1", nics=[("LAN", MAC % 1, [])])
        self.on()
        self.round()
        t = self.page()["total"]
        self.assertEqual((t["ready"], t["ready_network"]), (2, 1))
        self.assertEqual([r["name"] for r in self.preview(network=True)["rows"]], ["PRN-X2"])
        self.on(network=True, bring="all", preview=False)
        self.assertEqual(self.do()["PRN-X1"], ("skip", glpi_import.WHY["network"]))
        self.round()
        self.assertEqual([d["name"] for d in self.all()], ["PRN-X2"])

    def test_an_error_leaves_no_half_devices(self):
        self.ready()
        seen, real = self.marks(), self.links.db.write
        def broken(*steps):          # noqa: E306
            if any("'import'" in x[0] for x in steps):
                raise UserError("the disk is full")
            return real(*steps)
        with mock.patch.object(self.links.db, "write", broken):
            r = self.confirm(seen)
        self.assertEqual((r["failed"], r["imported"], r["batch"], r["running"]), (6, 0, None, False))
        self.assertEqual(r["reasons"], [["failed", "the disk is full", 6]])
        self.assertEqual(self.all(), [])
        self.assertEqual(self.confirm(seen)["imported"], 6, "and it can be tried again")

    def test_only_one_at_a_time(self):
        self.ready()
        seen = self.marks()
        x, _ = glpi_import.begin(self.links, "ada", {"assets": seen}, time.time())
        with self.assertRaisesRegex(UserError, "running already"):
            self.confirm(seen)
        self.links.db.write(("INSERT INTO enrich (batch, time, who, device, born, name, field, before, after, source, ref) VALUES (?, 1, '', 1, 1, '', 'import', '', '', 'glpi', '')", (x["id"],)))
        with self.assertRaisesRegex(UserError, "still running"):
            self.undo(batch=x["id"])

    def test_an_ignored_device_stays_ignored(self):
        self.ready()
        self.bring()
        d = self.named("PRN-F2")
        devices.decide(self.monitor.store, d["id"], "ignored") if hasattr(devices, "decide") else self.monitor.store.write(("UPDATE device SET state = 'ignored' WHERE id = ?", (d["id"],)))
        self.assertEqual(self.do()["PRN-F2"], ("skip", glpi_import.WHY["hidden"]))
        self.assertEqual(self.page()["ready"], 0)

    def test_without_a_preview_the_synchronization_imports(self):
        self.ready(bring="all", preview=False)
        self.assertEqual(len(self.all()), 6)
        self.assertEqual({r["who"] for r in self.links.db.all("SELECT who FROM enrich WHERE field = 'import'")}, {"NetMedic"})
        self.on(bring="update", preview=False)
        self.sim.asset("Printer", "PRN-F3", serial="EXP400E")
        self.round()
        self.assertEqual(len(self.all()), 6)

    def test_a_clear_match_becomes_known_by_itself(self):
        sim.example(self.sim)
        key, other = self.found("Device 192.0.2.140", "192.0.2.140", "00:00:5e:00:53:40"), self.found("Printer 2", "192.0.2.141")
        self.on(bring="found")                             # with the preview, which is about new entries
        self.round()
        d = self.row(key)
        self.assertEqual((d["state"], d["name"], self.row(other)["state"], len(self.all())), ("known", "PRN-F2", "new", 2))
        self.undo(batch=inventory.history(self.links, True)["batches"][0]["batch"])
        self.assertEqual(self.row(key)["state"], "new")
        self.round()
        self.assertEqual(self.row(key)["state"], "new", "what was undone stays so")

    def test_what_was_undone_can_be_confirmed_again(self, bring="found"):
        self.on(bring="update")
        sim.example(self.sim)
        key = self.found("Device 192.0.2.140", "192.0.2.140", "00:00:5e:00:53:40")
        now = lambda: (self.row(key)["state"], self.row(key)["name"])
        self.round()
        ref = next(r["ref"] for r in self.page()["rows"] if r["name"] == "PRN-F2")
        self.assertEqual(self.bring([ref])["imported"], 1)
        for b in inventory.history(self.links, True)["batches"]:          # the import, and the name that the synchronization has filled in
            self.undo(batch=b["batch"])
        self.on(bring=bring)
        self.round()
        self.assertEqual(now(), ("new", "Device 192.0.2.140"), "nothing does it by itself again")
        r = self.bring([ref])
        self.assertEqual((r["imported"], r["reasons"]), (1, []), "but somebody may")
        self.assertEqual(now(), ("known", "PRN-F2"))
        self.undo(batch=r["batch"])
        self.assertEqual(now(), ("new", "Device 192.0.2.140"))

    def test_what_was_undone_can_be_confirmed_again_if_nothing_is_imported_by_itself(self):
        self.test_what_was_undone_can_be_confirmed_again("update")

    def test_what_a_scan_found_waits_for_somebody(self):
        self.on(bring="update")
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
        self.assertEqual(self.bring()["imported"], 1)
        t = self.page()["total"]
        self.assertEqual((t["total"], t["imported"], t["matched"], t["duplicates"], t["review"], t["skipped"]), (8, 1, 1, 2, 1, 3))
        self.assertEqual(t["total"], t["imported"] + t["matched"] + t["missing"], "every asset is counted once")
        ref = next(r["ref"] for r in self.page()["rows"] if r["name"] == "PC-1")
        self.assertEqual(self.bring([ref])["imported"], 1, "whoever has looked at it may import it")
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
            self.assertEqual(self.bring(groups=["printer", "switch"])["imported"], 2)
            r = self.bring()
            self.assertEqual((r["imported"], r["skipped"], r["reasons"], len(self.all())), (1, 3, [["skipped", "The list of devices is full", 3]], 3))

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
        self.assertEqual(self.bring([ref])["imported"], 1)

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


class Large(Import):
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
        seen = self.timed("The preview of 4,900", self.marks)
        r = self.timed("Import 4,900 devices", lambda: self.confirm(seen))
        self.assertEqual((r["imported"], len(self.all())), (4900, 5400))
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


class Busy(Import):
    """Importing while synchronizations and scans go on without a pause. NETMEDIC_BUSY=5500 takes so many assets."""

    def test_while_everything_else_goes_on(self):
        mac = lambda n: "00:00:5e:%02x:%02x:%02x" % (n >> 16 & 255, n >> 8 & 255, n & 255)          # noqa: E731
        ip = lambda n: "10.%d.%d.%d" % (n >> 16, n >> 8 & 255, n & 255)          # noqa: E731
        many = int(os.environ.get("NETMEDIC_BUSY") or 1500)
        for n in range(many):
            self.sim.asset(["Computer", "Printer", "Phone"][n % 3], "ASSET-%05d" % n, serial="SER%06d" % n, nics=[("LAN", mac(n), [ip(n)])])
        mine = devices.save(self.monitor.store, {"name": "Entered by hand", "address": "", "mac": mac(77), "notes": "mine"}, None, "manual", time.time())
        self.on(bring="found")
        self.round()
        seen, s, stop, wrong, rounds = self.marks(), settings.current(), threading.Event(), [], []

        def again(job):
            def f():
                n = 0
                while not stop.is_set():
                    try:
                        job(n)
                    except Exception as e:
                        wrong.append(repr(e))
                        return
                    n += 1
            return threading.Thread(target=f)

        def scan(n):                                       # finds machines that GLPI knows, some of them only by their address, and strangers
            for k in range(n * 6, n * 6 + 6):
                self.monitor.devices.enter([(ip(many - 500 + k % 400), mac(many - 500 + k % 400) if k % 3 else None, None), ("10.9.%d.%d" % (k >> 8 & 255, k & 255), "00:00:5e:ff:%02x:%02x" % (k >> 8 & 255, k & 255), None)], s, time.time())
            time.sleep(0.01)

        def sync(n):
            self.sim.asset("Printer", "LATER-%05d" % n, serial="LATE%05d" % n)
            self.round()
            rounds.append(n)
        others = [again(scan), again(sync)]
        for t in others:
            t.start()
        try:
            while not rounds and not wrong:                # the preview is old by now
                time.sleep(0.05)
            r = self.confirm(seen)
        finally:
            stop.set()
            for t in others:
                t.join(60)
        self.assertEqual(wrong, [])
        self.assertEqual((r["done"], r["failed"], sum(r[k] for k in glpi_import.OUTCOMES)), (len(seen), 0, len(seen)), r["reasons"])
        self.assertGreater(r["imported"], many - 600, r["reasons"])
        self.round()
        rows, links = self.all(), self.refs()
        self.assertEqual(len(links), len(set(links.values())), "one device for one asset")
        for what in ("mac", "name"):
            have = [d[what] for d in rows if d[what] and not (what == "name" and d["state"] == "new")]
            self.assertEqual(len(have), len(set(have)), what)
        self.assertEqual({links["%s" % x["ref"]] for x in r["rows"] if x["outcome"] == "matched"} - {d["id"] for d in rows}, set())
        d = self.row(mine)
        self.assertEqual((d["name"], d["notes"], d["state"], d["source"]), ("Entered by hand", "mine", "known", "manual"))
        n = len([d for d in rows if d["source"] == "glpi"])
        x = self.undo(batch=r["batch"])
        self.assertGreater(x["values"], many - 1000)
        self.assertLess(len([d for d in self.all() if d["source"] == "glpi"]), n - many + 1000)
        self.assertEqual(self.row(mine)["notes"], "mine")


class ImportPages(Accounts):
    def test_static_permissions(self):
        self.ask("POST", "/api/connections/glpi", self.settings(user_token=sim.TOKEN, api="v1"))
        path = "/api/glpi/phones"
        self.assertIsNone(self.ask("GET", path)["subnet"])
        body = {"subnet": "172.16.64.0/24"}
        self.assertEqual(self.ask("POST", path + "/preview", body)["rows"], [])
        self.ask("POST", path + "/apply", body, status=400)
        for action in ("preview", "apply", "disable"):
            self.ask("POST", path + "/" + action, body, self.toni, 403)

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
        want = {"groups": [g["key"] for g in d["groups"]], "refs": [], "network": False}
        toni = self.ask("GET", "/api/glpi/import", cookie=self.toni)
        self.assertEqual((toni["may"], toni["run"]), (False, None))
        for cookie in (self.sam, self.toni):
            for method, path, sent in (("POST", "/api/glpi/import/preview", want), ("GET", "/api/glpi/import/run", None), ("POST", "/api/glpi/import", {"assets": {}})):
                self.ask(method, path, sent, cookie, 403)
        self.assertIsNone(self.ask("GET", "/api/glpi/import/run")["run"])
        self.ask("POST", "/api/glpi/import", {"refs": "all", "groups": None, "stamp": "x"}, status=400)
        body = {"assets": {r["ref"]: r["mark"] for r in self.ask("POST", "/api/glpi/import/preview", want)["rows"]}}
        self.ask("POST", "/api/glpi/import", body, self.sam, 403)
        self.ask("GET", "/api/glpi/import", cookie=self.sam, status=403)
        self.ask("GET", "/api/glpi/import?do=nonsense", status=400)
        r = self.ask("POST", "/api/glpi/import", body)
        for _ in range(100):
            if not r["running"]:
                break
            time.sleep(0.1)
            r = self.ask("GET", "/api/glpi/import/run")["run"]
        self.assertEqual((r["running"], r["done"], r["imported"], r["failed"]), (False, 6, 6, 0))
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
        for status, count in (("online", "online"), ("offline", "offline"), ("unseen", "unseen"), ("", "known")):          # the tile and the list that it opens
            x = self.ask("GET", "/api/devices?page=0&status=" + status)
            self.assertEqual(x["fit"], x["counts"][count], status)
        self.assertEqual(self.ask("GET", "/api/glpi/history")["batches"][0]["rows"][0]["label"], "Import")
        self.assertEqual(self.ask("POST", "/api/glpi/undo", {"batch": r["batch"]})["values"], 6)
        self.assertEqual(self.ask("GET", "/api/devices?page=0")["pool"], 0)


if __name__ == "__main__":
    unittest.main()
