#!/usr/bin/env python3
"""SNMP: the client, ports, health and traps, against simulated devices on 127.0.0.1."""
import json
import os
import socket
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim_devices as sim  # noqa: E402
from test_web import Base  # noqa: E402
from netmedic import connections, devices, mibs, monitoring, ports, settings, snmp, traps  # noqa: E402
from netmedic.ber import ber, ber_int  # noqa: E402
from netmedic.core import UserError  # noqa: E402

V2 = {"version": "2c", "community": "public"}
needs_library = unittest.skipUnless(snmp.Cipher, "the library cryptography is not installed")


def v3(name, **more):
    return dict(sim.USERS[name], version="3", **more)


class Client(unittest.TestCase):
    def setUp(self):
        self.mib = {"1.3.6.1.2.1.1.%d.0" % n: ("s", "value %d" % n) for n in range(1, 60)}
        self.agent = sim.Agent(self.mib)
        self.addCleanup(self.agent.close)

    def ask(self, access, timeout=0.3, tries=1):
        s = snmp.Snmp("127.0.0.1", access, self.agent.port, timeout, tries)
        self.addCleanup(s.sock.close)
        return s

    def fails(self, kind, access, **more):
        with self.assertRaises(snmp.SnmpError) as e:
            self.ask(access, **more).get("1.3.6.1.2.1.1.1.0")
        self.assertEqual(e.exception.kind, kind, e.exception)
        for secret in ("sign-in-secret", "encrypt-secret", "wrong-password"):
            self.assertNotIn(secret, str(e.exception))

    def test_keys_of_the_standard(self):
        """The examples of RFC 3414, appendix A.3."""
        engine = bytes(11) + b"\2"
        self.assertEqual(snmp._long_key("md5", "maplesyrup").hex(), "9faf3283884e92834ebc9847d8edd963")
        self.assertEqual(snmp.local_key("md5", "maplesyrup", engine).hex(), "526f5eed9fcce26f8964c2930787d82b")
        self.assertEqual(snmp._long_key("sha1", "maplesyrup").hex(), "9fb5cc0381497b3793528939ff788d5d79145211")
        self.assertEqual(snmp.local_key("sha", "maplesyrup", engine).hex(), "6695febc9288e36282235fc7151f128497b38f3f")

    def test_versions(self):
        for access in ({"version": "1", "community": "public"}, V2, v3("signed")) + ((v3("watcher"), v3("long"), v3("old")) if snmp.Cipher else ()):
            s = self.ask(access)
            self.assertEqual(s.get("1.3.6.1.2.1.1.1.0", "1.3.6.1.2.1.1.2.0"), {"1.3.6.1.2.1.1.1.0": b"value 1", "1.3.6.1.2.1.1.2.0": b"value 2"}, access)
            self.assertEqual(len(list(s.walk("1.3.6.1.2.1.1"))), 59, access)
            self.assertEqual({k: len(v) for k, v in s.columns("1.3.6.1.2.1.1.1", "1.3.6.1.2.1.1.59", "1.3.6.1.2.1.77").items()}, {"1.3.6.1.2.1.1.1": 1, "1.3.6.1.2.1.1.59": 1, "1.3.6.1.2.1.77": 0}, access)

    def test_what_is_wrong(self):
        self.fails("silent", dict(V2, community="wrong"))
        self.fails("user", v3("signed", user="nobody"))
        self.fails("password", v3("signed", auth_password="wrong-password"))
        self.fails("password", v3("signed", auth="sha256"))
        self.agent.versions = ("2c",)
        self.fails("silent", v3("signed"))
        self.agent.close()
        self.fails("closed", V2)

    @needs_library
    def test_what_is_wrong_with_the_encryption(self):
        self.fails("encryption", v3("watcher", priv_password="wrong-password"))
        self.fails("level", v3("watcher", priv=""))

    def test_without_the_library(self):
        old, snmp.Cipher = snmp.Cipher, None
        try:
            self.fails("encryption", v3("watcher"))
            self.assertTrue(self.ask(v3("signed")).get("1.3.6.1.2.1.1.1.0"))
        finally:
            snmp.Cipher = old

    def test_a_device_that_restarts(self):
        s = self.ask(v3("signed"))
        s.get("1.3.6.1.2.1.1.1.0")
        self.agent.boots, self.agent.started = 4, time.monotonic()
        self.assertTrue(s.get("1.3.6.1.2.1.1.1.0"), "the new clock is learned")
        self.agent.engine = b"\x80\x00\x1f\x88\x04new"
        self.assertTrue(s.get("1.3.6.1.2.1.1.1.0"), "and a new identity")

    def test_answers_of_others_do_not_count(self):
        """An answer that is not signed, although the request was, is not believed."""
        real = self.agent.answer

        def forged(data):
            m = snmp.read_message(data)
            if m["engine"] != self.agent.engine:
                return real(data)
            pdu = ber(snmp.RESPONSE, ber_int(m["id"]) + ber_int(0) + ber_int(0) + ber(0x30, ber(0x30, snmp.ber_oid("1.3.6.1.2.1.1.1.0") + ber(4, b"forged"))))
            return snmp.message3(m["id"], {"user": "signed"}, (None, None), self.agent.engine, self.agent.boots, 1000, pdu, False)
        self.agent.answer = forged
        self.fails("silent", v3("signed"))

    def test_an_old_answer_does_not_count(self):
        s = self.ask(v3("signed"))
        s.get("1.3.6.1.2.1.1.1.0")
        self.agent.started += 400                          # the clock of the answer is 400 seconds behind
        real = self.agent.answer
        self.agent.answer = lambda data: snmp.message3(snmp.read_message(data)["id"], v3("signed"), s.keys, self.agent.engine, 3, 600, self.agent.reply(*snmp.opened(snmp.read_message(data), None)[2]), False) if snmp.read_message(data)["engine"] else real(data)
        with self.assertRaises(snmp.SnmpError):
            s.get("1.3.6.1.2.1.1.1.0")

    def test_difficult_devices(self):
        s = self.ask(V2)
        self.agent.singles = True
        self.assertEqual(len(s.columns("1.3.6.1.2.1.1.1", "1.3.6.1.2.1.1.2")["1.3.6.1.2.1.1.2"]), 1)
        self.agent.reply = lambda tag, body, first=False: sim.Agent.reply(self.agent, snmp.GET, ber_int(int.from_bytes(body[2:2 + body[1]], "big")) + ber_int(0) + ber_int(0) + ber(0x30, ber(0x30, snmp.ber_oid("1.3.6.1.2.1.1.1.0") + b"\x05\x00")))
        self.assertLess(len(list(s.walk("1.3.6.1.2.1.1"))), 3, "a device that always answers the same does not make an endless loop")

    def test_never_writes(self):
        with open(snmp.__file__) as f:
            self.assertNotIn("0xA3", f.read(), "there is no way to send a SetRequest")

    def test_values(self):
        self.assertEqual(snmp.text(b"\x00\x1b\x54"), "00:1b:54")
        self.assertEqual(snmp.text(b"Uplink\0"), "Uplink")
        self.assertEqual(snmp.text(7), 7)
        self.assertEqual(snmp.oid_text(snmp.ber_oid("2.999.3")[2:]), "2.999.3")
        for junk in (b"", b"\x30", b"\x30\x03\x02\x01\x03", os.urandom(200), b"\x30\x82\xff\xff"):
            self.assertRaises(ValueError, snmp.read_message, junk)


class Reading(unittest.TestCase):
    """What is read from a switch, a UPS and a storage server."""

    def of(self, device):
        self.addCleanup(device.agent.close)
        s = snmp.Snmp("127.0.0.1", V2, device.agent.port, 1.0, 2)
        self.addCleanup(s.sock.close)
        return s, mibs.identify(s)

    def test_a_switch(self):
        sw = sim.Switch()
        s, who = self.of(sw)
        self.assertEqual((who["name"], who["vendor"], who["place"]), ("sw-office-1", "cisco", "Main office, rack 1"))
        self.assertAlmostEqual(who["uptime"], 12 * 86400, delta=5)
        self.assertEqual(mibs.hardware(s, who), {"model": "SIM-9200-24P", "serial": "SIM1234ABCD", "version": "17.9.4a", "maker": "Cisco"})
        names, now = mibs.names(s), mibs.counters(s)
        self.assertEqual(len([n for n in names.values() if n["port"]]), 26, "without the VLAN and the port channel")
        self.assertEqual((names[10101]["name"], names[10101]["alias"], now[10101]["oper"], now[10101]["speed"], now[10101]["wide"]), ("Gi1/0/1", "Reception", 1, 10 ** 9, True))
        self.assertGreater(now[10125]["in"], 2 ** 32, "a counter with 64 bits")
        self.assertEqual(mibs.duplex(s)[10101], "full")
        bridge = mibs.bridge_ports(s)
        vlans, called = mibs.vlans(s, who, bridge)
        self.assertEqual((vlans[10101], vlans[10125]["tagged"], called), ({"vlan": 10, "tagged": []}, [10], {10: "Office", 20: "Voice"}))
        ports, main = mibs.poe(s, who, names)
        self.assertEqual((ports[10103], ports[10104]["state"], main), ({"state": "delivering", "watts": 12.0}, "ready", {"budget": 370, "used": 23, "status": "healthy", "units": 1}))
        near = mibs.to_ports(mibs.neighbours(s, who), names, bridge)
        self.assertEqual([(i, x["name"], x["port"], x["kind"]) for i, x in near.items()], [(10125, "core-1", "Te1/0/1", "uplink")])
        macs = mibs.learned(s, who, bridge)
        self.assertEqual((macs[10102], len(macs[10125])), (["02:00:00:00:aa:02"], 30))
        health = {x["key"]: x for x in mibs.health(s, who)}
        self.assertEqual((health["cpu"]["value"], health["memory"]["value"], health["temperature:1"]["value"], health["fan:1"]["status"]), (17, 38, 41, "healthy"))
        sw.temperature[:] = 71, 3
        self.assertEqual({x["key"]: x for x in mibs.health(s, who)}["temperature:1"]["status"], "problem")
        self.assertEqual(sw.agent.set_seen, 0)

    def test_a_ups(self):
        ups = sim.Ups()
        s, who = self.of(ups)
        self.assertEqual((who["vendor"], mibs.hardware(s, who)), ("apc", {"maker": "APC", "model": "Smart-UPS 1500", "serial": "AS0123456789", "version": "UPS 09.8"}))
        read = lambda: {x["key"]: x for x in mibs.health(s, who)}
        h = read()
        self.assertEqual((h["output"]["text"], h["charge"]["value"], h["runtime"]["value"], h["load"]["value"], h["battery"]["status"]), ("Mains power", 100, 42, 38, "healthy"))
        ups.output, ups.charge, ups.minutes, ups.replace = 3, 60, 12, 2
        h = read()
        self.assertEqual((h["output"]["status"], h["output"]["state"], h["runtime"]["value"], h["battery"]["text"]), ("problem", "battery", 12, "Replace the battery"))
        self.assertEqual([n for n in mibs.names(s).values() if n["port"]], [])

    def test_a_printer(self):
        printer = sim.Printer()
        s, who = self.of(printer)
        h = {x["name"]: (x["group"], x["value"], x["text"]) for x in mibs.health(s, who)}
        self.assertEqual(h, {"Black Toner": ("supply", 42, ""), "Cyan Toner": ("supply", 5, ""), "Yellow Toner": ("supply", None, "Some is left"), "Drum Unit": ("supply", 60, ""), "Waste Toner Box (room left)": ("supply", 55, ""),
                             "Tray 2": ("paper", 50, ""), "Tray 3": ("paper", None, "Some is left")}, "the tray for single sheets is left out")
        for now, most, unit, want in ((-2, 100, 19, (None, "untested", "Unknown")), (7, -2, 13, (None, "healthy", "Some is left")), (120, 100, 19, (100, "healthy", "")), (None, 1, 1, (None, "untested", "Unknown")), (0, -2, 13, (0, "healthy", ""))):
            self.assertEqual(mibs.level(now, most, unit), want)
        self.assertEqual(printer.agent.set_seen, 0)

    def test_a_storage_server(self):
        nas = sim.Storage()
        s, who = self.of(nas)
        self.assertEqual((who["vendor"], mibs.hardware(s, who)["model"]), ("synology", "DS923+"), "although it calls itself a Linux machine")
        h = {x["key"]: x for x in mibs.health(s, who)}
        self.assertEqual((h["cpu"]["value"], h["memory"]["value"], h["raid:0"]["text"], h["drive:0"]["value"]), (16, 35, "Normal", 34), "without what Linux only keeps for later")
        nas.raid = 11
        self.assertIn("Degraded", {x["key"]: x for x in mibs.health(s, who)}["raid:0"]["text"])

    def test_an_eaton_and_the_standard_for_a_ups(self):
        b, u = mibs.EATON, mibs.UPS
        for oid, more, vendor in (("1.3.6.1.4.1.534.1", {b + "2.1.0": ("i", 1800), b + "2.4.0": ("i", 80), b + "2.5.0": ("i", 2), b + "4.1.0": ("i", 20), b + "4.5.0": ("i", 5)}, "eaton"),
                                  ("1.3.6.1.4.1.99999.1", {u + "2.1.0": ("i", 2), u + "2.3.0": ("i", 30), u + "2.4.0": ("i", 80), u + "4.1.0": ("i", 5), u + "4.4.1.5.1": ("i", 20)}, "standard")):
            class Device:
                agent = sim.Agent(dict(sim.system("ups", "UPS", oid, 100)[0], **more))
            s, who = self.of(Device)
            h = {x["key"]: x for x in mibs.health(s, who)}
            self.assertEqual((who["vendor"], h["output"]["state"], h["runtime"]["value"], h["charge"]["value"], h["load"]["value"]), (vendor, "battery", 30, 80, 20))

    def test_names_of_ports(self):
        for name, spot in (("Gi1/0/12", ("gi", 1, 0, 12)), ("TenGigabitEthernet2/1/4", ("tengigabitethernet", 2, 1, 4)), ("ge-0/0/7", ("ge", 0, 0, 7)), ("Ethernet1/48", ("ethernet", 1, 0, 48)), ("Slot: 0 Port: 5 Gigabit - Level", ("", 0, 0, 5)),
                           ("Port 9", ("port", 0, 0, 9)), ("swp12", ("swp", 0, 0, 12)), ("0/3", ("", 0, 0, 3)), ("mgmt", None)):
            self.assertEqual(mibs.spot(name), spot, name)


class Installation(unittest.TestCase):
    """A data folder with a monitor that does not run by itself."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        os.environ["NETMEDIC_DATA"] = self.folder.name
        self.addCleanup(os.environ.pop, "NETMEDIC_DATA", None)
        self.monitor = monitoring.Monitor(self.folder.name)
        self.links = connections.Connections(self.monitor, self.folder.name)
        self.ports = ports.Ports(self.links)
        self.traps = traps.Traps(self.links, self.ports)
        self.links.parts += [self.ports, self.traps]
        self.addCleanup(self.links.close)
        self.addCleanup(self.traps.close)

    def device(self, name, sim_, access=V2, **setup):
        """Enter a simulated device and let it be read."""
        self.addCleanup(sim_.agent.close)
        key = devices.save(self.monitor.store, {"name": name, "address": "127.0.0.1", "category": "switch"})
        if not self.ports.profiles:
            self.access = self.ports.save_profile(None, dict(access, name="Switches"))
            self.ports.save({"on": True, "timeout": 1, "tries": 1})
        self.ports.configure(key, dict({"profile": self.access, "address": "127.0.0.1", "port": sim_.agent.port}, **setup))
        return key

    def page(self, key):
        return ports.page(self.ports, key, True)

    def warnings(self):
        return {w["key"].split(":", 2)[2].rsplit(":", 1)[0] if w["kind"] == "port" else w["key"].split(":", 2)[2]: w for w in self.monitor.store.all("SELECT * FROM warning WHERE ended IS NULL")}

    def back(self, key, seconds):
        """As if the last reading was some seconds ago."""
        x = self.ports.live[key]
        x.time -= seconds
        x.ticks -= int(seconds * 100)


class Counting(unittest.TestCase):
    def test_counters(self):
        G = 10 ** 9
        self.assertEqual(ports.moved(100, 400, 60, True, G), 300)
        self.assertIsNone(ports.moved(400, 100, 60, True, G), "a counter with 64 bits that is smaller was set back")
        self.assertEqual(ports.moved(2 ** 32 - 100, 200, 60, False, 10 ** 8), 300, "once around")
        self.assertIsNone(ports.moved(100, 200, 60, False, G), "at 1 Gbit/s it may have gone round twice in a minute")
        self.assertEqual(ports.moved(100, 200, 20, False, G), 100)
        self.assertIsNone(ports.moved(5 * 10 ** 8, 100, 60, False, 10 ** 7), "it was set back, not once around: the line is too slow for that")
        self.assertIsNone(ports.moved(0, 10 ** 15, 60, True, G), "more than the line can carry")
        self.assertIsNone(ports.moved(None, 5, 60, True, G))
        self.assertEqual((ports.grown(5, 9), ports.grown(9, 5)), (4, None))

    def test_restarts(self):
        self.assertFalse(ports.restarted(100, 6100, 60))
        self.assertTrue(ports.restarted(10 ** 8, 500, 60))
        self.assertFalse(ports.restarted(2 ** 32 - 1000, 5000, 60), "its clock starts over after 497 days")

    def test_faceplates(self):
        rows = [{"id": n, "name": "Gi1/0/%d" % n, "index": n} for n in range(1, 25)] + [{"id": 30 + n, "name": "Te1/1/%d" % n, "index": 100 + n} for n in (1, 2)]
        a, b = ports.faceplate(rows)
        self.assertEqual((a["rows"][0][:3], a["rows"][1][:3], b["rows"], b["name"]), ([1, 3, 5], [2, 4, 6], [[31, 32]], "Module 1"))
        self.assertEqual(ports.faceplate(rows, "halves")[0]["rows"][0], list(range(1, 13)))
        self.assertEqual(ports.faceplate(rows, "one")[0]["rows"], [list(range(1, 25))])
        two = ports.faceplate([{"id": u * 100 + n, "name": "Gi%d/0/%d" % (u, n), "index": u * 100 + n} for u in (2, 1) for n in range(1, 13)])
        self.assertEqual([b["name"] for b in two], ["Unit 1", "Unit 2"])
        self.assertEqual(ports.faceplate([{"id": 1, "name": "wan", "index": 1}])[0]["rows"], [[1]])
        self.assertEqual(ports.faceplate([]), [])


class Watching(Installation):
    def test_reading_a_switch(self):
        sw = sim.Switch()
        key = self.device("Office switch", sw)
        self.ports.read(key)
        p = self.page(key)
        by = {x["name"]: x for x in p["ports"]}
        self.assertEqual((len(p["ports"]), len(p["others"]), len(p["blocks"]), p["identity"]["model"], p["error"]), (26, 2, 2, "SIM-9200-24P", None))
        self.assertEqual((by["Gi1/0/1"]["look"], by["Gi1/0/20"]["look"], by["Te1/1/1"]["uplink"], by["Te1/1/1"]["near"]["name"], by["Gi1/0/1"]["input"]), ("connected", "empty", True, "core-1", None))
        self.assertEqual(p["missing"], ["Battery (UPS)"])
        self.back(key, 60)
        for r in sw.rows.values():
            r["in"] += 7500000                             # 7.5 MB in the last minute: 1 Mbit/s
        self.ports.read(key)
        by = {x["name"]: x for x in self.page(key)["ports"]}
        self.assertAlmostEqual(by["Gi1/0/1"]["input"], 10 ** 6, delta=10 ** 5)
        self.assertAlmostEqual(by["Gi1/0/1"]["used"], 0.1, delta=0.02)
        h = ports.history(self.ports, key, by["Gi1/0/1"]["id"], "1h")
        self.assertEqual(len(h["points"]), 1)
        self.assertAlmostEqual(ports.history(self.ports, key, by["Gi1/0/1"]["id"], "24h")["points"][0]["input"], 10 ** 6, delta=10 ** 5)
        self.assertRaises(UserError, ports.history, self.ports, key, 999, "1h")
        self.assertEqual(self.warnings(), {})

    def test_a_restart_makes_no_traffic(self):
        sw = sim.Switch()
        key = self.device("Office switch", sw)
        self.ports.read(key)
        self.back(key, 60)
        self.ports.read(key)
        sw.restart()
        self.ports.read(key)
        p = self.page(key)
        self.assertEqual([e["text"] for e in p["events"]], ["The device was started again"], "links that come back with it are no events")
        self.assertIsNone({x["name"]: x for x in p["ports"]}["Gi1/0/1"]["input"])

    def test_an_important_port(self):
        sw = sim.Switch()
        key = self.device("Office switch", sw)
        self.ports.read(key)
        self.assertEqual([t[1] for t in self.ports.targets], ["Office switch, port Te1/1/1 (Uplink to core)"], "a recognized uplink")
        now = time.time()
        self.monitor.sync(settings.current(), now)
        self.ports.read(key)
        t = next(t for t in self.monitor.targets.values())
        self.assertEqual((t.kind, t.state()), ("port", "healthy"))
        sw.plug(25, False)
        self.ports.read(key)
        self.assertIsNone(t.down, "once is not enough")
        self.ports.read(key)
        self.assertTrue(t.down)
        case = self.monitor.store.one("SELECT * FROM cases")
        self.assertEqual((case["part"], case["end"]), ("port", None))
        self.assertEqual({x["name"]: x for x in self.page(key)["ports"]}["Te1/1/1"]["look"], "fault")
        self.assertEqual(self.warnings(), {}, "the outage is one thing, not two")
        self.assertEqual(self.monitor.store.db.execute("SELECT kind FROM target").fetchone()[0], "device", "version 1.6.0 can still read the file")
        sw.plug(25, True)
        self.ports.read(key)
        self.assertIsNone(t.down)
        nic = {x["name"]: x for x in self.page(key)["ports"]}
        self.assertEqual({x["kind"] for x in self.page(key)["events"]}, {"up", "down"})
        self.ports.setup_port(nic["Te1/1/1"]["id"], {"important": 2})
        self.assertEqual(self.ports.targets, [])
        self.ports.setup_port(nic["Gi1/0/3"]["id"], {"important": 1, "note": "Camera"})
        self.assertEqual([t[1] for t in self.ports.targets], ["Office switch, port Gi1/0/3 (Camera)"])
        for bad in ({"role": "x"}, {"high": 5}, {"watch": 1}, {"other": 1}):
            self.assertRaises(UserError, self.ports.setup_port, nic["Gi1/0/3"]["id"], bad)

    def test_warnings_of_ports(self):
        sw = sim.Switch()
        key = self.device("Office switch", sw)
        self.ports.read(key)
        self.back(key, 60)
        sw.rows[3]["in_errors"], sw.rows[5]["duplex"], sw.rows[25]["in"] = 500, 2, sw.rows[25]["in"] + 70 * 10 ** 9
        self.ports.read(key, True)
        looks = {x["name"]: (x["look"], x["words"]) for x in self.page(key)["ports"]}
        self.assertEqual([looks[n][0] for n in ("Gi1/0/3", "Gi1/0/5", "Te1/1/1", "Gi1/0/1")], ["warning", "warning", "warning", "connected"])
        self.assertEqual(set(self.warnings()), {"errors", "busy"}, "half duplex of an ordinary port is only shown")
        for n in range(3):
            sw.plug(4, False)
            self.ports.read(key)
            sw.plug(4, True)
            self.ports.read(key)
        self.assertIn("flap", self.warnings())
        self.assertIn("came and went 6 times", self.warnings()["flap"]["text"])

    def test_unused_ports_are_left_alone(self):
        sw = sim.Switch()
        key = self.device("Office switch", sw)
        self.ports.read(key)
        sw.plug(7, False)
        for _ in range(3):
            self.ports.read(key)
        self.assertEqual((self.warnings(), len(self.ports.targets)), ({}, 1))

    def test_slower_than_before(self):
        sw = sim.Switch()
        key = self.device("Office switch", sw)
        self.ports.read(key)
        sw.rows[25]["speed"] = 1000
        self.ports.read(key)
        self.assertIn("Before, it was 10 Gbit/s", self.warnings()["speed"]["text"])
        self.assertIn("1 Gbit/s instead of 10 Gbit/s", self.page(key)["events"][0]["text"])

    def test_a_power_failure(self):
        ups = sim.Ups()
        key = self.device("UPS", ups)
        self.ports.read(key)
        self.assertEqual((self.warnings(), self.page(key)["missing"][:2]), ({}, ["Ports", "Traffic counters"]))
        ups.output, ups.charge, ups.minutes = 3, 70, 20
        self.ports.read(key)
        w = self.warnings()["output"]
        self.assertEqual((w["severity"], w["level"]), ("problem", 0))
        self.assertIn("about 20 more minutes", w["text"])
        ups.charge = 15
        self.ports.read(key)
        self.assertEqual(self.warnings()["output"]["level"], 1, "it is announced again when it gets urgent")
        ups.output = 2
        self.ports.read(key)
        self.assertEqual(self.warnings(), {})
        self.assertTrue(self.monitor.store.one("SELECT 1 AS x FROM notice WHERE kind = 'recovered'"))

    def test_toner(self):
        printer = sim.Printer()
        key = self.device("Printer", printer)
        self.ports.read(key)
        w = self.warnings()
        self.assertEqual([(k, x["title"], x["level"]) for k, x in w.items()], [("supply:1.2", "Printer: Cyan Toner is nearly empty", 0)])
        self.assertEqual(w["supply:1.2"]["text"], "5% is left. Have a new one ready.")
        printer.levels[1], printer.levels[4], printer.paper[1] = 0, 0, 0
        self.ports.read(key)
        self.assertEqual({k: (x["title"], x["level"]) for k, x in self.warnings().items()}, {"supply:1.2": ("Printer: Cyan Toner is empty", 1), "supply:1.5": ("Printer: Waste Toner Box is full", 1)}, "no word about paper")
        printer.levels[1] = printer.levels[4] = 6000
        self.ports.read(key)
        self.assertEqual(self.warnings(), {})
        self.ports.save({"supply": 50})
        self.ports.read(key)
        self.assertEqual(list(self.warnings()), ["supply:1.1"])

    def test_maintenance(self):
        ups = sim.Ups()
        key = self.device("UPS", ups)
        self.monitor.alerts.windows = [{"id": "a", "name": "Work", "repeat": "daily", "start": "00:00", "minutes": 1440, "days": [], "targets": ["device:%d" % key]}]
        ups.output = 3
        self.ports.read(key)
        self.assertEqual(self.warnings(), {})
        self.monitor.alerts.windows = []
        self.ports.read(key)
        self.assertIn("output", self.warnings())

    def test_a_device_that_falls_silent(self):
        ups = sim.Ups()
        key = self.device("UPS", ups)
        ups.replace = 2
        self.ports.read(key)
        ups.agent.silent = True
        for n in range(3):
            self.assertRaises(UserError, self.ports.read, key)
        self.assertEqual(set(self.warnings()), {"silent", "battery"}, "what was wrong before is not over")
        self.assertIn("no SNMP answer", self.page(key)["error"])
        ups.agent.silent = False
        self.ports.read(key)
        self.assertEqual(set(self.warnings()), {"battery"})

    def test_passwords_stay_here(self):
        p = self.ports.save_profile(None, dict(sim.USERS["signed"], name="Signed", version="3"))
        self.assertNotIn("sign-in-secret", json.dumps(self.ports.view()))
        self.assertEqual(os.stat(self.ports.path).st_mode & 0o777, 0o600)
        self.ports.save_profile(p, {"name": "New name"})
        self.assertEqual(self.ports.profiles[p]["auth_password"], "sign-in-secret", "an empty field keeps it")
        with self.assertRaises(UserError):
            self.ports.save_profile(p, {"user": "other"})  # it belongs to the old user
        again = ports.Ports(self.links)
        self.assertEqual(again.profiles, self.ports.profiles)
        for bad in ({"name": "x", "version": "3", "user": "u", "auth": "sha", "auth_password": "short", "priv": ""}, {"name": "x", "version": "2c"}, {"name": "x", "version": "4"}, {"name": "x", "version": "3", "user": "u", "auth": "sha", "auth_password": "long enough", "priv": "aes256", "priv_password": "long enough"}, {"name": ""}, {"name": "x", "bad": 1}, []):
            self.assertRaises(UserError, self.ports.save_profile, None, bad)

    def test_trying_an_access(self):
        sw = sim.Switch()
        self.addCleanup(sw.agent.close)
        ok = self.ports.try_access({"profile": dict(sim.USERS["signed"], version="3"), "address": "127.0.0.1", "port": sw.agent.port})
        self.assertEqual([s["ok"] for s in ok], [True] * 4)
        self.assertIn("26 ports", ok[2]["text"])
        bad = self.ports.try_access({"profile": dict(sim.USERS["signed"], version="3", auth_password="wrong-password"), "address": "127.0.0.1", "port": sw.agent.port})
        self.assertEqual((len(bad), bad[0]["ok"]), (1, False))
        self.assertIn("refuses the password", bad[0]["text"])
        self.assertNotIn("wrong-password", bad[0]["text"])

    def test_a_deleted_device(self):
        sw = sim.Switch()
        key = self.device("Office switch", sw)
        self.ports.read(key)
        store = self.monitor.store
        devices.delete(store, key)
        self.links.clean_up(settings.current(), time.time())
        self.assertTrue(store.one("SELECT 1 AS x FROM sqlite_master"))
        devices.save(store, {"name": "Another one", "address": "127.0.0.2"})        # it gets the same number
        self.links.clean_up(settings.current(), time.time())
        for t in ("agent", "nic", "traffic", "traffic_slot", "nic_event"):
            self.assertEqual(self.links.db.one("SELECT count(*) AS n FROM " + t)["n"], 0, t)
        self.assertEqual(self.ports.setups(), {})

    def test_in_the_background(self):
        sw = sim.Switch()
        key = self.device("Office switch", sw)
        for _ in range(50):
            self.links.tick(settings.current(), time.time())
            time.sleep(0.05)
            if self.links.db.one("SELECT worked FROM agent")["worked"]:
                break
        else:
            self.fail("it was not read")
        self.assertEqual(self.ports.state()["status"], "healthy")
        self.ports.save({"on": False})
        self.assertIsNone(self.links.tick(settings.current(), time.time()))
        self.assertEqual((self.ports.targets, self.page(key)["on"]), ([], False))


class Traps(Installation):
    def listen(self, **more):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        self.traps.save(dict({"on": True, "listen": "127.0.0.1", "port": port}, **more))
        self.assertIsNone(self.traps.error)
        return port

    def wait(self, n, **search):
        for _ in range(60):
            found = self.traps.search(**search)
            if found["total"] >= n:
                return found["traps"]
            time.sleep(0.03)
        self.fail("%d instead of %d traps; %s" % (found["total"], n, self.traps.seen))

    def test_receiving(self):
        sw = sim.Switch()
        key = self.device("Office switch", sw)
        self.ports.read(key)
        port, link = self.listen(), [(sim.IF + "1.10103", "i", 10103)]
        for version in ("1", "2c", "2c"):
            sw.agent.trap(port, snmp.TRAPS + "3", link, version)
        t, = self.wait(1)
        for _ in range(60):
            t, = self.wait(1)
            if t["count"] == 3:
                break
            time.sleep(0.03)
        self.assertEqual((t["title"], t["count"], t["name"], t["category"], t["severity"]), ("Link lost: port Gi1/0/3 (Meeting room)", 3, "Office switch", "link", "attention"))
        self.assertTrue(sw.agent.trap(port, "1.3.6.1.4.1.318.0.5", [("1.3.6.1.4.1.318.2.3.3.0", "s", "UPS: On battery power")], inform=True), "an INFORM gets its answer")
        t = self.wait(2)[0]
        self.assertEqual((t["title"], t["severity"]), ("Runs on its battery", "problem"))
        self.assertIn("On battery power", t["text"])
        sw.agent.trap(port, "1.3.6.1.4.1.99999.7.0.3")
        self.assertIn("does not know this event", self.wait(3)[0]["text"])
        self.assertEqual(len(self.wait(1, q="meeting room")), 1)
        self.assertEqual(self.traps.search(q="office", severity="problem")["total"], 1)

    def test_version_3(self):
        sw = sim.Switch()
        self.device("Office switch", sw, dict(sim.USERS["signed"], version="3"))
        port = self.listen()
        sw.agent.trap(port, snmp.TRAPS + "2", version="3", user="signed")
        self.assertEqual(self.wait(1)[0]["version"], "3")
        sw.agent.users = {"signed": dict(sim.USERS["signed"], auth_password="wrong-password")}
        sw.agent.trap(port, snmp.TRAPS + "1", version="3", user="signed")
        time.sleep(0.3)
        self.assertEqual((self.traps.search()["total"], self.traps.seen["ignored"]), (1, 1))

    def test_filters(self):
        sw = sim.Switch()
        key = self.device("Office switch", sw)
        port = self.listen(community="right-one", least="attention", categories=["link", "security"])
        send = lambda n, c="right-one": sw.agent.trap(port, snmp.TRAPS + str(n), community=c)
        send(3, "wrong-one")
        send(4)                                            # only information
        send(1)                                            # another category
        send(5)
        self.assertEqual([t["title"] for t in self.wait(1)], ["Wrong SNMP access"])
        self.traps.save({"skip": [key]})
        send(3)
        time.sleep(0.3)
        self.assertEqual(self.traps.search()["total"], 1)
        self.assertNotIn("right-one", json.dumps(self.traps.view()))

    def test_unknown_senders(self):
        port = self.listen()
        a = sim.Agent({})
        self.addCleanup(a.close)
        a.trap(port, snmp.TRAPS + "2")
        time.sleep(0.2)
        self.assertEqual(self.traps.search()["total"], 0)
        self.traps.save({"known": False})
        a.trap(port, snmp.TRAPS + "2")
        self.assertIsNone(self.wait(1)[0]["name"])
        for junk in (b"", b"\x30\x01", os.urandom(300)):
            self.assertIsNone(self.traps.arrived(junk, "192.0.2.1", time.time()))
        for _ in range(traps.PER_MINUTE + 5):
            self.traps.arrived(b"", "192.0.2.9", 6000.0)
        self.assertTrue(self.traps._too_many("192.0.2.9", 6000.0))

    def test_the_port_is_in_use(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.addCleanup(s.close)
        s.bind(("127.0.0.1", 0))
        self.traps.save({"on": True, "listen": "127.0.0.1", "port": s.getsockname()[1]})
        self.assertIn("Another program", self.traps.error)
        self.assertEqual(self.traps.state()["status"], "problem")
        s.close()
        self.traps.tick(None, time.time())
        self.assertIsNone(self.traps.error, "it tries again by itself")
        self.assertIn("NET_BIND_SERVICE", self.traps.why(OSError(13, "Permission denied"), "0.0.0.0", 162))
        self.assertRaises(UserError, self.traps.save, {"listen": "everywhere"})

    def test_what_belongs_together(self):
        """A trap makes NetMedic read the device; the outage is one incident, and the trap is shown with it."""
        sw = sim.Switch()
        key = self.device("Office switch", sw)
        self.ports.read(key)
        self.monitor.sync(settings.current(), time.time())
        port = self.listen()
        self.ports.live[key].due = time.monotonic() + 500
        sw.plug(25, False)
        sw.agent.trap(port, snmp.TRAPS + "3", [(sim.IF + "1.10125", "i", 10125)])
        self.wait(1)
        time.sleep(0.05)
        self.assertLess(self.ports.live[key].due - time.monotonic(), 2)
        self.ports.read(key)
        self.ports.read(key)
        case = self.monitor.store.one("SELECT id, start FROM cases")
        self.assertEqual(self.wait(1)[0]["incident"], case["id"])
        self.assertEqual(len(self.traps.during(key, case["start"], time.time())), 1)
        self.assertEqual(self.monitor.store.one("SELECT count(*) AS n FROM notice WHERE tag LIKE 'trap:%'")["n"], 0)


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
        self.assertNotIn(b"sign-in-secret", data)
        self.assertNotIn(b"quite-secret", data)
        return json.loads(data)

    def test_from_the_settings_to_the_ports(self):
        sw = sim.Switch()
        self.addCleanup(sw.agent.close)
        profile = dict({"name": "Switches", "version": "3"}, **sim.USERS["signed"])
        d = self.ask("POST", "/api/connections/snmp/profiles", profile)
        key = d["saved"]
        self.assertEqual((d["profiles"][0]["name"], d["profiles"][0]["auth_password_set"], "auth_password" in d["profiles"][0]), ("Switches", True, False))
        steps = self.ask("POST", "/api/connections/snmp/try", {"id": key, "address": "127.0.0.1", "port": sw.agent.port})["steps"]
        self.assertTrue(all(s["ok"] for s in steps), steps)
        self.ask("POST", "/api/connections/snmp", {"on": True, "timeout": 1, "tries": 2})
        self.assertIn("snmp", self.ask("GET", "/api/session")["links"])
        device = self.ask("POST", "/api/devices", {"name": "Office switch", "address": "127.0.0.1", "category": "switch"})["id"]
        path = "/api/ports/%d" % device
        self.assertFalse(self.ask("GET", path)["ready"])
        setup = {"profile": key, "address": "127.0.0.1", "port": sw.agent.port}
        self.ask("POST", path, setup, self.toni, 403)
        self.ask("POST", path, setup)
        d = self.ask("POST", path + "/read", {}, self.toni)
        self.assertEqual((len(d["ports"]), d["error"], d["setup"], d["may"]), (26, None, None, False), "a technician sees the ports, not how one signs in")
        nic = d["ports"][2]["id"]
        d = self.ask("POST", "%s/%d" % (path, nic), {"note": "Camera", "watch": True}, self.toni)
        self.assertEqual(d["ports"][2]["note"], "Camera")
        self.assertEqual(self.ask("GET", "%s/%d?period=1h" % (path, nic))["points"], [])
        for method, p, body, who, status in (("GET", path, None, self.sam, 403), ("GET", "/api/traps", None, self.sam, 403), ("GET", "/api/connections", None, self.sam, 403), ("GET", "/api/connections/snmp", None, self.toni, 403), ("POST", "/api/connections/snmp/try", {}, self.toni, 403), ("DELETE", "/api/connections/snmp", None, self.toni, 403),
                                             ("DELETE", "/api/connections/snmp/profiles/" + key, None, None, 400), ("GET", "/api/connections/other", None, None, 404), ("GET", path + "/99999", None, None, 400), ("GET", "/api/ports/99999", None, None, 400), ("GET", path + "/%d?period=9y" % nic, None, None, 400)):
            self.ask(method, p, body, who, status)
        self.assertEqual({x["id"]: x["status"] for x in self.ask("GET", "/api/connections", cookie=self.toni)["connections"]}["snmp"], "healthy")
        log = self.ask("GET", "/api/access/log")["events"]
        texts = {(r["text"], r["detail"]) for r in log}
        self.assertIn(("Connection changed", "snmp, on, timeout, tries"), texts)
        self.assertIn(("SNMP access saved", "Switches"), texts)
        self.assertNotIn("secret", json.dumps(log))
        self.ask("DELETE", path)
        self.ask("DELETE", "/api/connections/snmp/profiles/" + key)
        self.assertFalse(self.ask("GET", path)["ready"])

    def test_traps_over_the_web(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        d = self.ask("POST", "/api/connections/traps", {"on": True, "listen": "127.0.0.1", "port": port, "known": False, "community": "quite-secret"})
        self.assertEqual((d["status"], next(f for f in d["fields"] if f["key"] == "community")["set"]), ("healthy", True))
        a = sim.Agent({})
        self.addCleanup(a.close)
        a.trap(port, snmp.TRAPS + "3", community="quite-secret")
        for _ in range(50):
            d = self.ask("GET", "/api/traps?q=link", cookie=self.toni)
            if d["total"]:
                break
            time.sleep(0.05)
        self.assertEqual(d["traps"][0]["title"], "Link lost")
        d = self.ask("DELETE", "/api/connections/traps")
        self.assertEqual((d["on"], self.ask("GET", "/api/traps")["total"]), (False, 0))


if __name__ == "__main__":
    unittest.main()
