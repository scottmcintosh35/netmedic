#!/usr/bin/env python3
"""The addresses at the network ports in GLPI: reading them for every kind of asset, filling them in at devices that were imported before, joining, reviewing, undoing."""
import json
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim_glpi as sim  # noqa: E402
from netmedic import addresses, addresslog, connections, devices, glpi_api, glpi_ports, inventory, linkhealth, netrules, phone_match, repair, settings, trail  # noqa: E402
from netmedic.core import UserError  # noqa: E402
from test_glpi import Accounts  # noqa: E402
from test_glpi_import import MAC, Import  # noqa: E402

NEW = {"net_on": True, "user_token": sim.TOKEN}          # OAuth, and the older API next to it


class Net(Import):
    def plan(self, only=None):
        return repair.Plan(self.links, time.time(), only).rows

    def of(self, name):
        return self.plan()[self.named(name)["id"]]

    def repair(self, *names, **body):
        rows = self.plan()
        marks = {str(k): r["mark"] for k, r in rows.items() if r["name"] in names or not names and r["do"] and r["state"] == "repair"}
        return repair.apply(self.links, "ada", dict({"marks": marks}, **body), time.time())

    def old_import(self, *assets, **settings_):
        """What version 1.12.0 left behind: the assets are imported, and the addresses at their ports were not read. Then the settings of now."""
        self.connect(net_on=False)
        self.round()
        self.bring()
        self.assertEqual([d["ip"] for d in self.all()], [None] * len(self.all()))
        self.connect(**dict(NEW, **settings_))

    def status(self, d):
        self.links.changed()
        return devices.show(d, self.monitor, dict(settings.current(), monitor=True), time.time())["status"]

    def log(self, key):
        return addresslog.of(self.monitor.store, key)["rows"]


class Printer(Net):
    """The confirmed fault: a printer has a port with a hardware address and an IP address in GLPI, and here only the first."""

    def test_an_imported_printer_gets_its_address(self):
        n = self.sim.asset("Printer", "PRN-ONE", serial="EXPONE", maker="Example Print", model="LaserPro 400", nics=[("LAN", MAC % 0x77, ["192.0.2.77"])])
        ref = "Printer:%d" % n
        self.old_import()
        old = self.named("PRN-ONE")
        self.assertEqual((old["mac"], old["ip"], old["address"]), (MAC % 0x77, None, ""))
        store = self.monitor.store
        store.write(("UPDATE device SET notes = 'Contract 7', important = 0 WHERE id = ?", (old["id"],)))
        devices.add_log(store, old["id"], "ada", {"text": "New drum"}, time.time())
        target = store.target("device:%d" % old["id"], "PRN-ONE", "device", "printer", time.time())
        store.write(("INSERT INTO span (target, planned, start, end) VALUES (?, 0, ?, ?)", (target, time.time() - 9000, time.time() - 8000)))
        before = store.all("SELECT * FROM span")
        info = self.round()
        now = self.named("PRN-ONE")
        self.assertEqual((now["ip"], now["address"], now["mac"]), ("192.0.2.77", "", MAC % 0x77), "the address came with the synchronization")
        self.assertEqual({k: now[k] for k in now if k not in ("ip",)}, dict({k: old[k] for k in old if k not in ("ip",)}, notes="Contract 7"), "everything else is as it was, also the number")
        self.assertEqual(len(self.all()), 1, "no second device")
        self.assertEqual(self.refs(), {ref: old["id"]})
        self.assertEqual((store.all("SELECT * FROM span"), len(store.all("SELECT * FROM device_log"))), (before, 1))
        self.assertNotIn(self.status(now), ("online", "offline"), "GLPI does not know whether it is on")
        self.assertIsNone(now["last"])
        self.assertEqual((info["addresses"]["filled"], info["addresses"]["problem"]), (1, ""))
        # once more: nothing changes, and nothing is written down again
        rows, log = self.all(), self.links.db.all("SELECT * FROM enrich")
        info = self.round()
        self.assertEqual((self.all(), self.links.db.all("SELECT * FROM enrich"), info["addresses"]["filled"]), (rows, log, 0))
        # only a check that has worked makes it online
        with mock.patch.object(devices, "look", lambda d, *a, **k: (True, "answers", None, d["ip"])):
            devices.look_now(self.monitor, old["id"], time.time())
        self.assertEqual(self.status(self.named("PRN-ONE")), "online")

    def test_a_scan_has_found_the_same_printer(self):
        self.sim.asset("Printer", "PRN-ONE", nics=[("LAN", MAC % 0x77, ["192.0.2.77"])])
        self.old_import()
        old = self.named("PRN-ONE")
        store = self.monitor.store
        store.write(("UPDATE device SET mac = NULL WHERE id = ?", (old["id"],)))          # as if the scan had come before the hardware address was known
        found = self.found("npi77", "192.0.2.77", MAC % 0x77)
        self.round()
        d = self.row(old["id"])
        self.assertIsNone(self.row(found))
        self.assertEqual((d["name"], d["ip"], d["mac"]), ("PRN-ONE", "192.0.2.77", MAC % 0x77))
        self.assertIsNotNone(d["last"])
        batch = inventory.history(self.links, True)["batches"][0]
        self.assertEqual(self.undo(batch=batch["batch"])["values"], 1)
        self.assertEqual(len(self.all()), 2, "both are there again")
        self.round()
        self.assertEqual(len(self.all()), 2, "and stay apart")

    def test_filling_in_can_be_turned_off(self):
        self.sim.asset("Printer", "PRN-ONE", nics=[("LAN", MAC % 0x77, ["192.0.2.77"])])
        for off in ({"net_fill_ip": False}, {"net_existing": False}, {"net_on": False}, {"auto": "off"}, {"net_kinds": ["switch"]}, {"net_ip": False}):
            with self.subTest(off):
                self.old_import(**off)
                self.round()
                self.assertIsNone(self.named("PRN-ONE")["ip"])
                self.monitor.store.write(("DELETE FROM device", ()))
                self.links.db.write(("DELETE FROM enrich", ()))


class Categories(Net):
    def test_every_kind_of_asset(self):
        """In one inventory, with all kinds; the ports of all of them come in a few requests."""
        kinds = [("Computer", "PC-1", {"type": "Desktop", "os": "Windows 11 Pro"}, "computer"), ("Computer", "NB-1", {"type": "Laptop"}, "laptop"), ("Computer", "SRV-1", {"type": "Rack Mount Chassis", "os": "Debian 12"}, "server"), ("Computer", "VM-1", {"type": "KVM", "os": "Debian 12"}, "virtual"),
                 ("Printer", "PRN-1", {}, "printer"), ("Printer", "SCAN-1", {"type": "Network scanner"}, "scanner"), ("NetworkEquipment", "SW-1", {"type": "Switch"}, "switch"), ("NetworkEquipment", "RT-1", {"type": "Router"}, "router"), ("NetworkEquipment", "FW-1", {"type": "Firewall"}, "firewall"),
                 ("NetworkEquipment", "AP-1", {"type": "Access point"}, "access_point"), ("Phone", "TEL-1", {"type": "VoIP phone"}, "phone"), ("Peripheral", "CAM-1", {"type": "IP Camera"}, "camera"), ("Peripheral", "UPS-1", {"type": "UPS"}, "ups"), ("Peripheral", "NAS-1", {"type": "Network storage"}, "storage"),
                 ("NetworkEquipment", "GW-SMS", {"type": "Modem"}, "other")]
        for n, (kind, name, more, _) in enumerate(kinds):
            self.sim.asset(kind, name, serial="EXS%04d" % n, nics=[("eth0", MAC % (0x10 + n), ["192.0.2.%d" % (10 + n)])], **more)
        self.old_import(kinds=[k for k, _ in glpi_api.KINDS if k != "Monitor"])
        self.sim.asked.clear()
        info = self.round()
        a = self.g.assets()
        self.assertEqual({x["host"]: addresses.group(x) for x in a.values()}, {name: g for _, name, _, g in kinds})
        got = {d["name"]: (d["ip"], d["mac"]) for d in self.all()}
        self.assertEqual({k: got.get(k) for _, k, _, _ in kinds}, {name: ("192.0.2.%d" % (10 + n), MAC % (0x10 + n)) for n, (_, name, _, _) in enumerate(kinds)})
        ports = [p for _, p, q, *_ in [x if len(x) > 2 else x + (None,) for x in self.sim.asked] if "apirest" in p and any(k in p for k in sim.NAMES.values())]
        self.assertLessEqual(len(ports), 6, "one list for each kind, and no question for a single asset: %s" % ports)
        self.assertEqual({g["key"]: (g["assets"], g["with_ip"], g["with_mac"], g["ports"], g["ips"]) for g in info["addresses"]["groups"]}, {g: (1, 1, 1, 1, 1) for _, _, _, g in kinds})

    def test_thousands_come_in_parts(self):
        for i in range(730):
            self.sim.asset("Printer", "PRN-%04d" % i, serial="SN%05d" % i, nics=[("LAN", "00:00:5e:01:%02x:%02x" % divmod(i, 256), ["10.1.%d.%d" % (i // 250, i % 250 + 1)])])
        self.connect(**NEW)
        self.round()
        self.bring()
        self.assertEqual(len([d for d in self.all() if d["ip"]]), 730)
        lists = [x for x in self.sim.asked if "apirest.php/Printer" in x[1]]
        self.assertLessEqual(len(lists), 9)

    def test_several_interfaces(self):
        self.sim.asset("Computer", "SRV-MANY", type="Server", os="Debian 12", nics=[("lo", "", ["127.0.0.1"]), ("docker0", "00:00:5e:00:53:d0", ["172.17.0.1"]), ("eth0", MAC % 1, ["192.0.2.31", "192.0.2.32"]), ("eth1", MAC % 2, ["198.51.100.31", "169.254.3.4", "2001:db8::31"]), ("tun0", "", ["10.8.0.2"])])
        self.connect(**dict(NEW, net_v6=True))
        self.round()
        self.bring()
        r = self.of("SRV-MANY")
        self.assertEqual((r["now_ip"], r["glpi_ips"]), ("192.0.2.31", ["192.0.2.31", "192.0.2.32", "198.51.100.31", "2001:db8::31"]))
        self.assertIn("multiple", r["flags"])
        self.connect(**dict(NEW, net_v6=False))
        self.round()
        self.assertEqual(self.of("SRV-MANY")["glpi_ips"], ["192.0.2.31", "192.0.2.32", "198.51.100.31"])

    def test_only_ipv6(self):
        self.sim.asset("Printer", "PRN-SIX", nics=[("LAN", MAC % 6, ["fe80::1", "2001:db8::6"])])
        self.connect(**NEW)
        self.round()
        self.bring()
        self.assertIsNone(self.named("PRN-SIX")["ip"])
        self.connect(**dict(NEW, net_v6=True))
        self.round()
        self.assertEqual(self.named("PRN-SIX")["ip"], "2001:db8::6")

    def test_a_virtual_machine_keeps_its_virtual_interface(self):
        self.sim.asset("Computer", "VM-APP", type="VMware", os="Debian 12", nics=[("vEthernet (LAN)", "00:00:5e:00:53:9a", ["192.0.2.154"])])
        self.connect(**NEW)
        self.round()
        self.bring()
        self.assertEqual(self.named("VM-APP")["ip"], "192.0.2.154")

    def test_what_no_device_can_have(self):
        for ip, mask in (("127.0.0.1", ""), ("0.0.0.0", ""), ("169.254.1.1", ""), ("224.0.0.5", ""), ("255.255.255.255", ""), ("192.0.2.0", "255.255.255.0"), ("192.0.2.255", "255.255.255.0"), ("fe80::1", ""), ("::1", ""), ("::", ""), ("ff02::1", ""), ("words", "")):
            self.assertEqual(addresses.possible(ip, mask, True), "", ip)
        self.assertEqual([addresses.possible("192.0.2.0"), addresses.possible("10.0.0.255", "255.255.0.0"), addresses.possible("2001:db8::1"), addresses.possible("2001:db8::1", v6=True)], ["192.0.2.0", "10.0.0.255", "", "2001:db8::1"])

    def test_the_management_interface_of_a_switch(self):
        self.sim.asset("NetworkEquipment", "SW-A", type="Switch", nics=[("Vlan 30", MAC % 0x31, ["198.51.100.1"]), ("mgmt0", MAC % 0x30, ["192.0.2.30"])])
        self.connect(**NEW)
        self.round()
        self.bring()
        self.assertEqual(self.named("SW-A")["ip"], "192.0.2.30")

    def test_subnet_vlan_name_and_switch(self):
        sw = self.sim.asset("NetworkEquipment", "SW-A", type="Switch", nics=[("Gi1/0/7", MAC % 0x30, [])])
        p = self.sim.asset("Printer", "PRN-V", nics=[("LAN", MAC % 0x40, ["192.0.2.40"])])
        self.sim.nets["192.0.2.40"], self.sim.names[self.sim.plug(p)] = ("255.255.255.0", "192.0.2.1", "Printers"), ("prn-v", "example.com")
        self.sim.cables[self.sim.plug(p)] = self.sim.plug(sw)
        self.sim.vlan(self.sim.plug(p), 20, "Printers")
        self.connect(**NEW)
        info = self.round()
        card = next(n for n in self.g.assets()["Printer:%d" % p]["nics"] if n["ips"])
        self.assertEqual((card["nets"], card["vlans"], card["at"], card["host"]), ({"192.0.2.40": ["255.255.255.0", "192.0.2.1", "Printers"]}, [[20, "Printers", False]], ["NetworkEquipment:%d" % sw, "Gi1/0/7"], "prn-v.example.com"))
        self.assertEqual((info["addresses"]["vlans"], info["addresses"]["names"]), (1, 1))
        self.sim.forbidden = {"NetworkPort_Vlan", "Vlan"}          # a pity, and no more
        self.assertEqual((self.round()["addresses"]["problem"], self.round()["addresses"]["vlans"]), ("", None))


class Troubles(Net):
    def printer(self):
        self.sim.asset("Printer", "PRN-ONE", nics=[("LAN", MAC % 0x77, ["192.0.2.77"])])

    def test_no_right_to_read_ports(self):
        """The account reads assets, but not their network ports. That is no success, and what was known stays."""
        self.printer()
        self.connect(**NEW)
        self.round()
        self.bring()
        self.round()
        before = self.g.assets(), self.all(), self.monitor.store.all("SELECT * FROM address_log")
        self.sim.forbidden = {"NetworkPort"}
        x = self.round()["addresses"]
        self.assertEqual((x["cause"], x["problem"], x["kept"]), ("permission", "This user may read the assets, but not their network ports", True))
        self.assertIn("Network equipment", x["help"])
        self.assertEqual(self.g.state()["status"], "attention")
        self.assertEqual((self.all(), self.monitor.store.all("SELECT * FROM address_log")), before[1:])
        self.assertEqual([n["ips"] for a in self.g.assets().values() for n in a["nics"]], [["192.0.2.77"]])
        h = next(r for r in linkhealth.view(self.links, time.time()) if r["id"] == "glpi")
        self.assertTrue(any("Network equipment" in a for a in h["advice"]))
        steps = self.g.try_settings({})
        self.assertTrue(any(s["ok"] is False and "Network equipment" in s["text"] for s in steps), steps)

    def test_the_older_way_alone_without_the_right(self):
        self.printer()
        self.on(net_on=True)
        self.round()
        self.bring()
        self.assertEqual(self.named("PRN-ONE")["ip"], "192.0.2.77")
        self.sim.forbidden = {"NetworkPort"}
        x = self.round()["addresses"]
        self.assertEqual((x["cause"], [n["ips"] for a in self.g.assets().values() for n in a["nics"]]), ("permission", [["192.0.2.77"]]))

    def test_only_oauth(self):
        self.printer()
        self.connect()
        self.assertIsNone(self.round()["addresses"], "nobody has asked for the ports")
        self.connect(net_on=True)
        x = self.round()["addresses"]
        self.assertEqual(x["cause"], "token")
        self.assertIn("API token", x["problem"])
        self.assertEqual(len(self.g.assets()), 1, "the assets are there all the same")

    def test_the_older_api_is_off_or_refuses_the_token(self):
        self.printer()
        self.connect(**NEW)
        self.round()
        self.bring()
        for change in ({"legacy": False}, {"by_token": False}):
            with self.subTest(change), mock.patch.multiple(self.sim, **change):
                x = self.round()["addresses"]
                self.assertEqual((x["cause"], x["kept"]), ("older", True))
                self.assertNotIn(sim.TOKEN, json.dumps(x))
        self.assertEqual(self.named("PRN-ONE")["ip"], "192.0.2.77")

    def test_one_kind_fails(self):
        self.printer()
        self.sim.asset("NetworkEquipment", "SW-A", type="Switch", nics=[("mgmt0", MAC % 0x30, ["192.0.2.30"])])
        self.connect(**NEW)
        real = self.sim._legacy

        def answer(method, path, *rest):
            return (500, ["ERROR", "broken"], {}) if path == "NetworkEquipment" else real(method, path, *rest)
        self.sim._legacy = answer
        with mock.patch.object(glpi_ports.time, "sleep"):
            x = self.round()["addresses"]
        self.assertEqual((x["cause"], list(x["errors"])), ("part", ["NetworkEquipment"]))
        self.bring()
        self.assertEqual((self.named("PRN-ONE")["ip"], self.named("SW-A")["ip"]), ("192.0.2.77", None))
        self.sim._legacy = real
        self.round()
        self.assertEqual(self.named("SW-A")["ip"], "192.0.2.30", "the next time brings the rest")

    def test_asked_again_and_asked_to_wait(self):
        self.printer()
        self.connect(**NEW)
        self.sim.trouble = [("Printer", 503), ("Printer", 429, {"Retry-After": "7"})]
        waits = []
        c = glpi_ports.Ports
        with mock.patch.object(c, "__init__", lambda x, s, stopped=lambda: False, real=c.__init__: real(x, s, stopped, waits.append)):
            self.assertEqual(self.round()["addresses"]["problem"], "")
        self.assertEqual(waits, [2, 7])
        self.assertEqual(self.sim.trouble, [])

    def test_lists_without_ports(self):
        self.printer()
        self.connect(**NEW)
        self.sim.bare_lists = True
        self.assertEqual(self.round()["addresses"]["ips"], 1, "several at once, by their numbers")

    def test_cancelled(self):
        self.printer()
        self.connect(**NEW)
        self.round()
        before, real = self.g.assets(), self.g.tell

        def tell(text, *more):
            real(text, *more)
            if text.startswith("Reading the ports"):
                self.g.stopped = True
        with mock.patch.object(self.g, "tell", tell):
            self.assertIn("cancelled", self.fails())
        self.assertEqual(self.g.assets(), before)
        self.assertIsNone(self.g.progress)
        self.round()

    def test_not_read_every_time(self):
        self.printer()
        self.connect(**dict(NEW, net_every=1440))
        self.round()
        self.sim.asked.clear()
        x = self.round()["addresses"]
        self.assertEqual((x["cached"], x["ips"]), (True, 1))
        self.assertFalse(any("apirest" in q[1] for q in self.sim.asked))
        self.g.anew = True
        self.assertFalse(self.round()["addresses"]["cached"])

    def test_only_questions(self):
        self.printer()
        self.connect(**NEW)
        self.sim.asked.clear()
        self.round()
        self.assertEqual({(m, p.rsplit("/", 1)[-1]) for m, p, *_ in self.sim.asked if m != "GET"}, {("POST", "changeActiveEntities"), ("POST", "GraphQL")} | {(m, p.rsplit("/", 1)[-1]) for m, p, *_ in self.sim.asked if p.endswith("/token")})


class Decisions(Net):
    def ready(self, *assets, **more):
        for kind, name, x in assets:
            self.sim.asset(kind, name, **x)
        self.connect(**dict(NEW, **more))
        self.round()
        self.bring()

    def test_a_manual_address_stays(self):
        self.ready(("Printer", "PRN-ONE", {"nics": [("LAN", MAC % 0x77, ["192.0.2.77"])]}))
        d = self.named("PRN-ONE")
        devices.save(self.monitor.store, {"name": "PRN-ONE", "address": "192.0.2.99", "mac": MAC % 0x77, "category": "printer"}, d["id"])
        self.round()
        r = self.of("PRN-ONE")
        self.assertEqual((self.row(d["id"])["address"], r["state"], r["do"]), ("192.0.2.99", "review", []))
        self.assertIn("192.0.2.99", r["conflict"])
        self.connect(**dict(NEW, net_manual=False))
        self.round()
        r = self.of("PRN-ONE")
        self.assertEqual((self.row(d["id"])["address"], r["state"], r["do"]), ("192.0.2.99", "review", ["address"]), "never by itself")
        out = self.repair("PRN-ONE")
        self.assertEqual((out["repaired"], self.row(d["id"])["address"]), (1, "192.0.2.77"))
        self.undo(batch=out["batch"])
        self.assertEqual(self.row(d["id"])["address"], "192.0.2.99")

    def test_the_same_address_twice(self):
        self.ready(("Printer", "PRN-A", {"serial": "AAAA1", "nics": [("LAN", MAC % 1, ["192.0.2.5"])]}), ("Printer", "PRN-B", {"serial": "BBBB1", "nics": [("LAN", MAC % 2, ["192.0.2.5"])]}))
        self.assertEqual([d["ip"] for d in self.all()], [None, None])
        r = self.of("PRN-A")
        self.assertEqual(r["state"], "review")
        self.assertIn("PRN-B has the address 192.0.2.5 as well", r["conflict"])

    def test_another_device_has_the_address(self):
        self.ready(("Printer", "PRN-A", {"nics": [("LAN", MAC % 1, ["192.0.2.5"])]}), net_fill_ip=False)
        self.device("Other", "192.0.2.5")
        self.connect(**NEW)
        self.round()
        r = self.of("PRN-A")
        self.assertEqual((r["state"], r["conflict"], self.named("PRN-A")["ip"]), ("review", "Other already has the address 192.0.2.5", None))

    def test_the_same_hardware_address_twice(self):
        self.ready(("Computer", "PC-A", {"serial": "AAAA1", "nics": [("Dock", MAC % 9, ["192.0.2.5"])]}), ("Computer", "PC-B", {"serial": "BBBB1", "nics": [("Dock", MAC % 9, ["192.0.2.6"])]}))
        r = self.of("PC-A")
        self.assertEqual((r["state"], r["now_mac"], r["now_ip"]), ("review", "", ""))
        self.assertIn("hardware address", r["conflict"])
        self.found("dock", "192.0.2.8", MAC % 9)
        self.round()
        self.assertEqual(len(self.all()), 3, "nobody is joined by a shared hardware address")

    def test_other_serial_numbers(self):
        self.ready(("NetworkEquipment", "SW-A", {"type": "Switch", "serial": "GLPI111", "nics": [("mgmt0", "", ["192.0.2.30"])]}), net_fill_ip=False)
        d = self.named("SW-A")
        self.links.db.write(("INSERT INTO agent (device, born, setup, state) VALUES (?, ?, '{}', ?)", (d["id"], d["created"], json.dumps({"hardware": {"serial": "REAL222"}}))))
        r = self.of("SW-A")
        self.assertEqual((r["state"], r["do"]), ("review", []))
        self.assertIn("REAL222", r["conflict"])

    def test_missing_hardware_addresses(self):
        self.ready(("Printer", "PRN-A", {"nics": [("LAN", MAC % 1, ["192.0.2.5"])]}), associate=False)          # then an import leaves the hardware address out, and the synchronization fills it in
        d = self.named("PRN-A")
        self.assertEqual((d["mac"], d["ip"]), (MAC % 1, "192.0.2.5"))
        rows = self.links.db.all("SELECT field, before, after, batch FROM enrich WHERE device = ? AND field IN ('ip', 'mac')", d["id"])
        self.assertEqual(sorted((r["field"], r["before"], r["after"]) for r in rows), [("ip", "", "192.0.2.5"), ("mac", "", MAC % 1)])
        self.undo(batch=rows[0]["batch"])
        d = self.row(d["id"])
        self.assertEqual((d["mac"], d["ip"]), (None, None))
        self.round()
        self.assertEqual(self.of("PRN-A")["state"], "ignored", "what somebody has undone is not done again")
        self.assertIsNone(self.row(d["id"])["ip"])

    def test_addresses_that_change(self):
        """With DHCP, GLPI has an old address. What NetMedic sees counts, and a scan elsewhere corrects a hint."""
        self.ready(("Computer", "NB-A", {"type": "Laptop", "nics": [("eth0", MAC % 1, ["192.0.2.5"])]}))
        d = self.named("NB-A")
        self.assertEqual(d["ip"], "192.0.2.5")
        self.monitor.devices.enter([("192.0.2.88", MAC % 1, None)], settings.current(), time.time())
        self.assertEqual((self.row(d["id"])["ip"], len(self.all())), ("192.0.2.88", 1))
        self.round()
        r = self.of("NB-A")
        self.assertEqual((self.row(d["id"])["ip"], r["state"], r["conflict"]), ("192.0.2.88", "ok", ""))
        # another machine gets the address that GLPI has for this one: it is not taken for it
        self.ready(("Computer", "NB-B", {"type": "Laptop", "nics": [("eth0", "", ["192.0.2.6"])]}))
        b = self.named("NB-B")
        self.monitor.devices.enter([("192.0.2.6", MAC % 0x66, None)], settings.current(), time.time())
        self.assertEqual((self.row(b["id"])["mac"], self.row(b["id"])["last"], len(self.all())), (None, None, 3))
        self.round()
        self.assertEqual(len(self.all()), 3, "an address alone joins nothing")

    def test_glpi_has_a_new_address(self):
        self.ready(("Printer", "PRN-A", {"nics": [("LAN", MAC % 1, ["192.0.2.5"])]}))
        n = next(iter(self.sim.tables["Printer"]))
        self.sim.ports[("Printer", n)] = [("Ethernet", "LAN", MAC % 1, ["192.0.2.9"])]
        self.round()
        d = self.named("PRN-A")
        self.assertEqual(d["ip"], "192.0.2.9")
        self.assertEqual([(r["ip_before"], r["ip_after"], r["source"], r["verified"]) for r in self.log(d["id"])], [("192.0.2.5", "192.0.2.9", "glpi", False), ("", "192.0.2.5", "glpi", False)])
        self.monitor.store.write(("UPDATE device SET last = ? WHERE id = ?", (time.time(), d["id"])))          # now it was seen there
        self.sim.ports[("Printer", n)] = [("Ethernet", "LAN", MAC % 1, ["192.0.2.10"])]
        self.round()
        self.assertEqual(self.named("PRN-A")["ip"], "192.0.2.9")
        self.assertIn("192.0.2.10", self.of("PRN-A")["conflict"])

    def test_which_source_counts_more(self):
        self.ready(("Printer", "PRN-A", {"nics": [("LAN", MAC % 1, ["192.0.2.5"])]}), first_ip="glpi")
        d = self.named("PRN-A")
        old = time.time() - 5 * 86400
        self.monitor.store.write(("UPDATE device SET ip = '192.0.2.70', last = ?, first = ? WHERE id = ?", (time.time(), old, d["id"])))
        self.round()
        self.assertEqual(self.row(d["id"])["ip"], "192.0.2.70", "it is there right now")
        self.monitor.store.write(("UPDATE device SET last = ? WHERE id = ?", (old, d["id"])))
        self.connect(**dict(NEW, first_ip="kind"))
        self.round()
        self.assertEqual(self.row(d["id"])["ip"], "192.0.2.70", "as usual, what was seen counts")
        self.connect(**dict(NEW, first_ip="glpi"))
        self.round()
        self.assertEqual(self.row(d["id"])["ip"], "192.0.2.5")


class Bulk(Net):
    def many(self, n=30):
        for i in range(n):
            self.sim.asset("Printer", "PRN-%02d" % i, serial="SER%04d" % i, location="Floor %d" % (i % 2), nics=[("LAN", MAC % (i + 1), ["192.0.2.%d" % (i + 1)])])
        self.connect(**dict(NEW, net_fill_ip=False))
        self.round()
        self.bring()

    def test_repair_and_undo(self):
        self.many()
        p = repair.page(self.links, {}, time.time())
        self.assertEqual({k: p["sums"][k] for k in ("assets", "linked", "complete", "missing_ip", "missing_mac", "repair", "review", "fixed", "cannot")}, {"assets": 30, "linked": 30, "complete": 0, "missing_ip": 30, "missing_mac": 0, "repair": 30, "review": 0, "fixed": 0, "cannot": 0})
        self.assertEqual(repair.pick(self.links, {"location": "Floor 1"}, time.time())["count"], 15)
        self.assertEqual(repair.page(self.links, {"q": "192.0.2.7"}, time.time())["fit"], 1)
        marks = repair.pick(self.links, {}, time.time())["marks"]
        x = repair.preview(self.links, {"marks": marks}, time.time())
        self.assertEqual((x["count"], x["ips"], x["skipped"]), (30, 30, 0))
        a, b = self.named("PRN-03"), self.named("PRN-04")
        self.monitor.store.write(("UPDATE device SET address = '198.51.100.3' WHERE id = ?", (a["id"],)))          # somebody was faster
        self.device("New one", "192.0.2.5")
        before = {d["id"]: d for d in self.all()}
        x = repair.apply(self.links, "ada", {"marks": marks}, time.time())
        self.assertEqual((x["repaired"], x["skipped"], x["failed"], x["done"]), (28, 2, 0, 30))
        self.assertEqual({r["name"] for r in x["rows"] if r["outcome"] == "skipped"}, {"PRN-03", "PRN-04"})
        self.assertTrue(all(r["text"] for r in x["rows"]))
        self.assertIsNone(self.row(b["id"])["ip"])
        self.assertEqual(self.named("PRN-10")["ip"], "192.0.2.11")
        self.assertEqual(repair.page(self.links, {}, time.time())["last"]["devices"], 28)
        self.assertEqual({(r["who"], r["batch"]) for r in self.log(self.named("PRN-10")["id"])}, {("ada", x["batch"])})
        self.assertEqual(self.undo(batch=x["batch"]), {"values": 28, "kept": [], "more": 0})
        self.assertEqual({d["id"]: d for d in self.all()}, before)
        self.round()
        self.assertEqual(repair.page(self.links, {}, time.time())["sums"]["ignored"], 28)
        with self.assertRaises(UserError):
            self.undo(batch=x["batch"])

    def test_ignore_and_show_again(self):
        self.many(3)
        marks = repair.pick(self.links, {}, time.time())["marks"]
        self.assertEqual(repair.ignore(self.links, "ada", {"marks": marks, "on": True}, time.time())["count"], 3)
        self.assertEqual(repair.pick(self.links, {}, time.time())["count"], 0)
        marks = {str(k): r["mark"] for k, r in self.plan().items()}
        repair.ignore(self.links, "ada", {"marks": marks, "on": False}, time.time())
        self.assertEqual(repair.pick(self.links, {}, time.time())["count"], 3)

    def test_the_file(self):
        self.many(2)
        self.sim.asset("Printer", "=cmd()", nics=[("LAN", MAC % 0x50, ["192.0.2.80"])])
        self.round()
        self.bring()
        out = repair.export(self.links, {}, time.time())
        self.assertEqual(len(out.strip().split("\n")), 4)
        self.assertNotIn("\n=cmd", out)
        self.assertNotIn(sim.TOKEN, out)

    def test_a_check_at_once(self):
        self.many(3)
        with mock.patch.object(devices, "look", lambda d, *a, **k: (d["ip"] != "192.0.2.2", "", None, d["ip"])):
            x = self.repair(check=True)
        self.assertEqual((x["repaired"], x["checked"], x["answered"]), (3, 3, 2))
        self.assertEqual([self.status(d) for d in self.all()], ["online", "never", "online"])

    def test_bad_requests(self):
        for body in ({}, {"marks": {}}, {"marks": {"1": "x"}}, {"marks": {"x": "a" * 24}}, {"marks": []}, {"marks": {"1": "a" * 24}, "check": 1}, {"other": 1}, []):
            with self.subTest(body), self.assertRaises(UserError):
                repair.apply(self.links, "ada", body, time.time())
        self.connect(**NEW)
        with self.assertRaises(UserError):
            repair.page(self.links, {"state": "x"}, time.time())


class Rules(Net):
    RULE = {"name": "Printers", "subnet": "192.168.50.0/24", "categories": ["printer"], "locations": [], "on": True, "auto": False, "least": 60, "age": 1, "without": ""}

    def setUp(self):
        super().setUp()
        for i in range(1, 7):
            self.sim.asset("Printer", "PRN-%d" % i, location="Main office > Floor %d" % (i % 2), nics=[("LAN", "", ["192.168.50.%d" % (i + 10)])])
        self.sim.asset("Computer", "PC-1", type="Desktop", nics=[("LAN", "", ["192.168.50.70"])])
        self.connect(**NEW)
        self.round()
        self.bring()
        self.key = {i: self.found("npi%d" % i, "192.168.50.%d" % (i + 10), "00:00:5e:00:54:%02x" % i) for i in range(1, 7)}
        self.found("pc", "192.168.50.70", "00:00:5e:00:54:70")

    def save(self, key=None, **more):
        return netrules.save(self.links, "ada", dict(self.RULE, **more), time.time(), key)

    def rows(self, key):
        return [r["ip"][11:] for r in netrules.preview(self.links, key, True, time.time())["rows"]]

    def test_by_hand(self):
        k = self.save()
        x = netrules.preview(self.links, k, True, time.time())
        self.assertEqual(self.rows(k), ["11", "12", "13", "14", "15", "16"])
        self.assertIn("trusted static network", " ".join(x["rows"][0]["why"]))
        self.round()
        self.assertEqual(len(self.all()), 14, "without a permission, nothing happens by itself")
        self.assertEqual(self.of("PRN-1")["state"], "review", "and Network Repair proposes it")
        out = netrules.apply(self.links, "ada", k, {"marks": [r["mark"] for r in x["rows"][:4]]}, time.time())
        self.assertEqual((out["count"], out["skipped"], len(self.all())), (4, 0, 10))
        self.assertEqual((self.named("PRN-1")["mac"], self.named("PRN-1")["ip"]), ("00:00:5e:00:54:01", "192.168.50.11"))
        self.assertEqual(netrules.rules(self.links)[0]["matches"], 4)
        self.assertEqual(self.undo(batch=out["batch"])["values"], 4)
        self.assertEqual(len(self.all()), 14)

    def test_what_is_left_out(self):
        self.assertEqual(self.rows(self.save(without="192.168.50.11\n192.168.50.13-192.168.50.14")), ["12", "15", "16"])
        self.assertEqual(self.rows(self.save(locations=["Floor 1"])), ["11", "13", "15"])
        self.assertEqual(self.rows(self.save(least=75)), [])
        self.monitor.store.write(("UPDATE device SET last = ? WHERE id = ?", (time.time() - 2 * 86400, self.key[1])), ("UPDATE device SET notes = 'x' WHERE id = ?", (self.key[2],)), ("UPDATE device SET state = 'known' WHERE id = ?", (self.key[3],)))
        self.device("Third", "192.168.50.14")
        self.assertEqual(self.rows(self.save()), ["15", "16"])
        self.assertEqual(self.rows(self.save(age=7)), ["11", "15", "16"])
        self.assertEqual(self.rows(self.save(categories=["computer"])), ["70"])

    def test_by_itself_only_with_a_permission(self):
        with self.assertRaises(UserError):
            self.save(auto=True)
        k = self.save(auto=True, approve=True)
        self.round()
        self.assertEqual(len(self.all()), 14, "only what was found since then")
        self.sim.asset("Printer", "PRN-9", nics=[("LAN", "", ["192.168.50.90"])])
        self.round()
        self.bring()
        self.found("npi9", "192.168.50.90", "00:00:5e:00:54:90")
        self.round()
        self.assertEqual(self.named("PRN-9")["mac"], "00:00:5e:00:54:90")
        r = netrules.rules(self.links)[0]
        self.assertEqual((r["matches"], r["who"]), (1, "ada"))
        self.save(k, auto=True, name="Printers 2")
        with self.assertRaises(UserError):                 # a wider rule needs a new permission
            self.save(k, auto=True, subnet="192.168.0.0/16")

    def test_what_makes_no_sense(self):
        for bad in ({"name": ""}, {"subnet": "8.8.8.0/24"}, {"subnet": "192.168.50.1/24"}, {"subnet": "10.0.0.0/8"}, {"subnet": "x"}, {"categories": []}, {"categories": ["x"]}, {"least": 1}, {"age": 2}, {"without": "x"}, {"without": "192.168.50.9-192.168.50.1"}, {"on": 1}, {"other": 1}):
            with self.subTest(bad), self.assertRaises(UserError):
                self.save(**bad)

    def test_the_static_phones_stay(self):
        self.save()
        self.assertEqual(phone_match.status(self.links), {"subnet": None, "associate": True})


class Updating(Net):
    def file(self, **values):
        with open(self.g.path, "w", encoding="utf-8") as f:
            json.dump(dict({"on": True, "url": "https://glpi.example.com"}, **values), f)
        self.g.load()
        return self.g.set

    def test_the_setting_for_phones(self):
        s = self.file(client_id="c", client_secret="s", refresh="r", user_token="t", phone_ips=True)
        self.assertEqual((s["net_on"], s["net_kinds"], s["net_fill_ip"], s["user_token"], s["client_id"], s["on"], glpi_api.ways(s)), (True, [k for k, _ in addresses.GROUPS], True, "t", "c", True, ["v2"]))
        self.g.save({"every": 60})
        self.g.load()
        self.assertTrue(self.g.set["net_on"])
        self.assertIs(self.g.stored()["phone_ips"], True, "1.12.0 would still read the phones")
        self.g.save({"net_on": False})
        self.g.load()
        self.assertFalse(self.g.set["net_on"])
        self.assertNotIn("phone_ips", self.g.stored())

    def test_a_new_connection_proposes_it(self):
        shown = lambda: next(f["value"] for f in self.g.view()["fields"] if f["key"] == "net_on")          # noqa: E731
        self.assertTrue(shown())
        self.connect(net_on=False)
        self.assertFalse(shown())

    def test_the_token_is_used_again_without_the_access(self):
        s = dict(self.g.set, net_on=True, api="auto", user_token="t", client_id="c", client_secret="s", refresh="r")
        self.assertEqual(glpi_api.ways(s), ["v2"])
        self.assertEqual(glpi_api.ways(dict(s, refresh="")), ["v1"])
        self.assertEqual(glpi_api.ways(dict(s, refresh="", user_token="")), [])

    def test_nobody_gets_something_new_unasked(self):
        self.assertFalse(self.file(client_id="c", client_secret="s", refresh="r")["net_on"])
        self.assertFalse(self.file(client_id="c", client_secret="s", refresh="r", user_token="t")["net_on"])
        self.assertTrue(self.file(user_token="t")["net_on"], "the older API has told all addresses before as well")
        self.g.save({"net_on": False})
        self.g.load()
        self.assertFalse(self.g.set["net_on"], "and what somebody has turned off stays off")
        stored = self.g.for_backup(True)
        self.assertFalse(self.g.fitting(stored)[0]["net_on"])

    def test_a_backup_of_an_older_version(self):
        out, _ = self.g.fitting({"on": True, "url": "https://glpi.example.com", "client_id": "c", "client_secret": "s", "refresh": "r", "user_token": "t", "phone_ips": True})
        self.assertTrue(out["net_on"])
        self.assertNotIn("phone_ips", out)

    def test_rules_in_a_backup(self):
        netrules.save(self.links, "ada", dict(Rules.RULE), 1000.0)
        out = self.links.for_backup(True)
        self.links.db.write(("DELETE FROM net_rule", ()))
        self.links.restore(self.links.checked(json.loads(json.dumps(out))))
        self.assertEqual([r["name"] for r in netrules.rules(self.links)], ["Printers"])


class History(Net):
    def test_who_had_this_address(self):
        store = self.monitor.store
        k = self.device("Old PC", "192.0.2.5")
        addresslog.sync(store, 1000.0)
        store.write(("UPDATE device SET address = '192.0.2.6' WHERE id = ?", (k,)))
        addresslog.sync(store, 2000.0, "ada")
        addresslog.sync(store, 3000.0)
        rows = addresslog.search(store, "192.0.2.5")["rows"]
        self.assertEqual([(r["ip_before"], r["ip_after"], r["who"], r["source"], r["there"]) for r in rows], [("192.0.2.5", "192.0.2.6", "ada", "hand", True), ("", "192.0.2.5", "", "start", True)])
        devices.delete(store, k)
        addresslog.sync(store, 4000.0)
        self.assertEqual([r["there"] for r in addresslog.search(store, "192.0.2.")["rows"]], [False, False], "also of a device that is gone")
        self.assertEqual(addresslog.search(store, "%")["total"], 0)

    def test_what_changed(self):
        self.sim.asset("Printer", "PRN-ONE", nics=[("LAN", MAC % 0x77, ["192.0.2.77"])])
        self.old_import()

        class App:
            monitor, links, depends = self.monitor, self.links, mock.Mock()
        t = trail.Trail(App)
        t.devices(time.time())
        self.round()
        t.devices(time.time())
        t.devices(time.time())
        rows = self.monitor.store.all("SELECT part, before, after, source, who, text FROM trail WHERE kind = 'address'")
        self.assertEqual(len(rows), 1, rows)
        self.assertEqual((rows[0]["part"], rows[0]["before"], rows[0]["after"], rows[0]["source"], rows[0]["who"]), ("IP address", None, "192.0.2.77", "glpi", "NetMedic"))
        self.assertIn("batch", rows[0]["text"])


class Pages(Accounts):
    """Over HTTP: what each role may do, and the network information on the page of a device."""

    def test_roles_and_the_way_through(self):
        self.ask("POST", "/api/connections/glpi", self.settings(user_token=sim.TOKEN, api="v1", net_on=True, net_fill_ip=False))
        self.ask("POST", "/api/glpi/now", {})
        for _ in range(100):
            d = self.ask("GET", "/api/glpi/import")
            if d["ready"]:
                break
            time.sleep(0.1)
        body = {"assets": {r["ref"]: r["mark"] for r in self.ask("POST", "/api/glpi/import/preview", {"groups": [g["key"] for g in d["groups"]], "refs": [], "network": False})["rows"]}}
        r = self.ask("POST", "/api/glpi/import", body)
        while r["running"]:
            time.sleep(0.05)
            r = self.ask("GET", "/api/glpi/import/run")["run"]
        page = self.ask("GET", "/api/glpi/network")
        self.assertEqual((page["sums"]["linked"], page["sums"]["repair"], page["may"]), (6, 6, True))
        self.assertFalse(self.ask("GET", "/api/glpi/network", cookie=self.toni)["may"])
        marks = self.ask("GET", "/api/glpi/network/pick")["marks"]
        for method, path, sent in (("GET", "/pick", None), ("GET", "/run", None), ("POST", "/preview", {"marks": marks}), ("POST", "/repair", {"marks": marks}), ("POST", "/ignore", {"marks": marks, "on": True}), ("POST", "/read", {}), ("POST", "/stop", {})):
            self.ask(method, "/api/glpi/network" + path, sent, self.toni, 403)
        for method, path, sent in (("GET", "/api/glpi/rules", None), ("POST", "/api/glpi/rules", Rules.RULE), ("POST", "/api/glpi/cancel", {})):
            self.ask(method, path, sent, self.toni, 403)
        self.ask("GET", "/api/glpi/network", cookie=self.sam, status=403)
        self.ask("GET", "/api/addresses?q=192.0.2.140", cookie=self.sam, status=403)
        self.assertEqual(self.ask("POST", "/api/glpi/network/preview", {"marks": marks})["count"], 6)
        r = self.ask("POST", "/api/glpi/network/repair", {"marks": marks})
        while r["running"]:
            time.sleep(0.05)
            r = self.ask("GET", "/api/glpi/network/run")["run"]
        self.assertEqual((r["repaired"], r["skipped"], r["failed"]), (6, 0, 0))
        d = next(x for x in self.ask("GET", "/api/devices")["devices"] if x["name"] == "PRN-F2")
        self.assertEqual((d["ip"], d["status"]), ("192.0.2.140", "located"))
        n = self.ask("GET", "/api/device/%d" % d["id"])["network"]
        self.assertEqual({k: n[k] for k in ("ip", "ip_source", "observed", "configured", "mac", "interface", "url", "manual")}, {"ip": "192.0.2.140", "ip_source": "GLPI", "observed": "", "configured": ["192.0.2.140"], "mac": "00:00:5e:00:53:40", "interface": "Management", "url": "https://192.0.2.140", "manual": False})
        self.assertIn("supplied", n["badges"])
        self.assertNotIn("verified", n["badges"])
        path = "/api/device/%d" % d["id"]
        self.assertEqual(self.ask("POST", path + "/web", {"url": "http://192.0.2.140:8080/admin"})["network"]["url"], "http://192.0.2.140:8080/admin")
        for bad in ("javascript:alert(1)", "https://user:pw@192.0.2.140/", "ftp://192.0.2.140", "https://a b"):
            self.ask("POST", path + "/web", {"url": bad}, status=400)
        n = self.ask("POST", path + "/primary", {"address": "192.0.2.141"})["network"]
        self.assertEqual((n["ip"], n["manual"], "manual" in n["badges"]), ("192.0.2.141", True, True))
        for bad in ("127.0.0.1", "words", "169.254.1.1", "192.0.2.2"):
            self.ask("POST", path + "/primary", {"address": bad}, status=400)
        self.ask("POST", path + "/primary", {"address": ""})
        rows = self.ask("GET", path + "/addresses")["rows"]
        self.assertEqual([x["ip_after"] for x in rows], ["192.0.2.141", "192.0.2.140", ""], "going back keeps the address until there is a better one")
        self.assertEqual(self.ask("GET", "/api/addresses?q=192.0.2.140")["rows"][0]["device"], d["id"])
        self.assertEqual(self.ask("POST", "/api/glpi/rules", Rules.RULE)["rules"][0]["name"], "Printers")
        self.ask("DELETE", "/api/glpi/rules/1")
        text = json.dumps([page, n, self.ask("GET", "/api/connections")])
        self.assertNotIn(sim.TOKEN, text)


if __name__ == "__main__":
    unittest.main()
