#!/usr/bin/env python3
"""One device in one place: what NetBox, Zabbix, SNMP and NetMedic itself know about it. And the connections in a backup."""
import io
import json
import os
import sys
import time
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim_devices  # noqa: E402
import sim_services as sim  # noqa: E402
from netmedic import about, backup, connections, desk, devices, ports, system, unify, web  # noqa: E402
from netmedic.core import UserError  # noqa: E402
from test_connect import Installation  # noqa: E402
from test_web import Base  # noqa: E402

ADA = {"name": "Ada", "role": "administrator"}
SECRETS = (sim.NetBox.READER, sim.NetBox.WRITER, sim.Zabbix.TOKEN, sim.Zabbix.WRITER, sim.Desk.SECRET, "test-refresh", "maplesyrup", "another-test-word")


class Everything(Installation):
    """An installation with every connection and one switch that all of them know."""

    def setUp(self):
        super().setUp()
        self.monitor.stop() if hasattr(self.monitor, "stop") else None
        self.app = web.App("a long password", self.folder.name)
        self.addCleanup(self.app.links.stop)
        self.addCleanup(self.app.look.close)
        self.monitor, self.links = self.app.monitor, self.app.links
        self.links.hurry = lambda x: None
        self.box, self.zab, self.zoho = sim.NetBox(), sim.Zabbix(), sim.Desk()
        for x in (self.box, self.zab, self.zoho):
            self.addCleanup(x.close)
        os.environ[desk.SERVER] = self.zoho.url
        self.addCleanup(os.environ.pop, desk.SERVER, None)
        self.now = time.time()
        self.core, self.till = self.device("Core switch", "192.0.2.2", category="switch"), self.device("Till", "192.0.2.61")

    def fill(self):
        x = self.box.device("sw-core-1", "192.0.2.2/24", tenant="IT", role="Access switch", model="EX-24", serial="SN-1", asset_tag="A-1", location={"id": 1, "name": "Server room"}, rack={"id": 1, "name": "R1"}, position=20.0)
        self.box.nic(x, "GigabitEthernet1/0/3", description="Printer room", connected_endpoints=[{"id": 1, "name": "eth0", "device": {"id": 9, "name": "prn-1"}}], untagged_vlan={"id": 1, "vid": 20, "name": "Printers"})
        self.box.device("spare-1", "192.0.2.99/24")
        host = self.zab.host("sw-core", "192.0.2.2", "Network", type="Switch")
        self.zab.host("lab-1", "198.51.100.7", "Lab")
        self.event = self.zab.problem(host, "Interface Gi1/0/3(): Link down", 3, ago=600)
        self.zab.problem(host, "Unavailable by ICMP ping", 4, ago=90000, lasted=300)
        self.switch = sim_devices.Switch(ports=8)
        self.addCleanup(self.switch.agent.close)
        p, s = self.links.ports, self.links.services
        self.access = p.save_profile(None, {"name": "Switches", "version": "3", "user": "ada", "auth": "sha256", "auth_password": "maplesyrup", "priv": "", "priv_password": "", "context": "", "community": ""}) if "ada" in self.switch.agent.users else p.save_profile(None, {"name": "Switches", "version": "2c", "community": self.switch.agent.community})
        p.save({"on": True, "timeout": 1, "tries": 1})
        p.configure(self.core, {"profile": self.access, "address": "127.0.0.1", "port": self.switch.agent.port})
        p.read(self.core, True)
        s["zabbix"].save({"on": True, "url": self.zab.url, "token": sim.Zabbix.TOKEN, "write_token": sim.Zabbix.WRITER, "ack": True, "least": 1})
        s["netbox"].save({"on": True, "url": self.box.url, "token": sim.NetBox.READER, "write": True, "write_token": sim.NetBox.WRITER})
        s["desk"].save({"on": True, "client_id": sim.Desk.CLIENT, "client_secret": sim.Desk.SECRET, "code": sim.Desk.CODE, "email": "network@example.com"})
        for x in s.values():
            if x.on:                                       # GLPI has tests of its own, see test_glpi.py
                x.run()
                self.assertIsNone(x.state()["error"])

    def case(self, root, ago=600, lasted=None, name="Core switch"):
        store, start = self.monitor.store, self.now - ago
        t = store.one("SELECT id FROM target WHERE key = ?", root) or {"id": store.write(("INSERT INTO target (key, name, kind, created) VALUES (?, ?, 'device', ?)", (root, name, start)))}
        cid = store.write(("INSERT INTO cases (root, name, part, start, end, planned, site) VALUES (?, ?, 'device', ?, ?, 0, 0)", (root, name, start, None if lasted is None else start + lasted)))
        store.write(("INSERT INTO incident (target, kind, start, end, seen, cid) VALUES (?, 'down', ?, ?, ?, ?)", (t["id"], start, None if lasted is None else start + lasted, self.now, cid)))
        return cid

    def page(self, key=None, who=ADA):
        return json.loads(json.dumps(about.device(self.app, who, key or self.core, self.now)))


class Device(Everything):
    def test_without_any_connection(self):
        d = self.page()
        self.assertEqual({k: d[k] for k in ("name", "inventory", "monitoring", "ports", "traps", "cases", "runs")}, {"name": "Core switch", "inventory": None, "monitoring": None, "ports": None, "traps": None, "cases": [], "runs": []})
        self.assertFalse(os.path.exists(os.path.join(self.folder.name, connections.FILE)), "looking at a page makes no file")
        self.assertRaises(UserError, about.device, self.app, ADA, 999, self.now)
        self.assertEqual(about.case(self.app, self.case("device:%d" % self.core), self.now)["problems"], [])

    def test_everything_about_a_switch(self):
        self.fill()
        cid = self.case("device:%d" % self.core)
        self.case("device:%d" % self.till, name="Till")
        d = self.page()
        r = d["inventory"]["joined"]
        self.assertEqual((r["name"], r["how"], r["link"]), ("sw-core-1", "same address", self.links.services["netbox"].link(r["ref"])))
        self.assertEqual({k: v for k, v in r["rows"] if k in ("Model", "Serial number", "Asset tag", "Site", "Room", "Rack", "Belongs to")}, {"Model": "EX-24", "Serial number": "SN-1", "Asset tag": "A-1", "Site": "Main office", "Room": "Server room", "Rack": "rack R1, unit 20", "Belongs to": "IT"})
        self.assertIn(["Address", "192.0.2.2", "192.0.2.2", True], r["pairs"])
        self.assertIn(["Manufacturer and model", "Cisco SIM-9200-24P", "Example Networks EX-24", None], r["pairs"])
        self.assertTrue({f["field"] for f in d["inventory"]["findings"]} & {"Serial number"}, d["inventory"]["findings"])
        m = d["monitoring"]
        self.assertEqual((m["joined"]["name"], m["joined"]["groups"], [p["name"] for p in m["problems"]], [p["name"] for p in m["past"]], m["total"]), ("sw-core", ["Network"], ["Interface Gi1/0/3(): Link down"], ["Unavailable by ICMP ping"], 1))
        self.assertEqual((d["ports"]["ready"], d["ports"]["error"], d["ports"]["looks"].get("connected", 0) > 5, d["ports"]["checked"] > 3), (True, None, True, True))
        self.assertEqual([(c["id"], c["title"], c["end"]) for c in d["cases"]], [(cid, "Core switch does not answer", None)])
        self.assertEqual(self.page(self.till)["ports"], {"ready": False})
        text = json.dumps(d)
        for s in SECRETS:
            self.assertNotIn(s, text)

    def test_joining_by_hand(self):
        self.fill()
        d = self.page(self.till)
        self.assertEqual((d["inventory"]["joined"], [c[1] for c in d["inventory"]["choices"]]), (None, ["spare-1 (192.0.2.99)"]))
        ref = d["inventory"]["choices"][0][0]
        about.choose(self.app, ADA, self.till, {"service": "netbox", "ref": ref}, self.now)
        self.assertEqual(self.page(self.till)["inventory"]["joined"]["how"], "chosen by hand")
        about.choose(self.app, ADA, self.core, {"service": "netbox", "ref": None}, self.now)
        self.links.services["netbox"].run()
        self.assertEqual((self.page()["inventory"]["joined"], len(self.page()["inventory"]["choices"])), (None, 1), "it is not joined again by itself")
        for bad in ({}, {"service": "desk", "ref": None}, {"service": "netbox", "ref": 5}, {"service": "netbox", "ref": "device:999"}, {"service": "netbox", "ref": ref, "x": 1}):
            self.assertRaises(UserError, about.choose, self.app, ADA, self.core, bad, self.now)

    def test_an_incident(self):
        self.fill()
        self.links.traps.set["on"] = True                  # as if it listened
        self.links.db.write(("INSERT INTO trap (time, last, count, source, device, oid, title, text, category, severity, version, detail, mark) VALUES (?, ?, 1, '192.0.2.2', ?, '1.3', 'Link down', '', 'port', 'problem', '2c', '{}', 'x')", (self.now - 610, self.now - 610, self.core)))
        d = about.case(self.app, self.case("device:%d" % self.core), self.now)
        self.assertEqual(([p["event"] for p in d["problems"]], [t["title"] for t in d["traps"]]), ([self.event], ["Link down"]))
        self.assertEqual([(x["id"], x["record"], x["where"]) for x in d["devices"]], [(self.core, "Access switch, Main office, Example Networks EX-24", "Server room, rack R1")])
        old = about.case(self.app, self.case("device:%d" % self.core, ago=500000, lasted=60), self.now)
        self.assertEqual((old["problems"], old["traps"]), ([], []))

    def test_ports(self):
        self.fill()
        d = about.ports(self.links, ports.page(self.links.ports, self.core, True))
        p = next(p for p in d["ports"] if p["name"] == "Gi1/0/3")
        self.assertEqual({k: p["netbox"][k] for k in ("name", "text", "vlan", "far")}, {"name": "GigabitEthernet1/0/3", "text": "Printer room", "vlan": "20 Printers", "far": "prn-1 eth0"})
        self.assertEqual([(x["event"], x["port"]) for x in d["problems"]], [(self.event, p["id"])])
        self.assertNotIn("netbox", next(p for p in d["ports"] if p["name"] == "Gi1/0/4"))

    def test_tests_from_here(self):
        run = {"id": "0" * 16, "title": "ping", "command": "ping 192.0.2.2 -c 4", "started": self.now - 60, "ended": self.now - 50, "code": 0, "owner": "Ann", "status": "healthy", "verdict": "All answers came back"}
        for i, more in enumerate(({}, {"command": "", "problem": "app", "title": "Application", "result": {"target": "192.0.2.2:443", "headline": "It works"}}, {"command": "ping 192.0.2.20"}, {"started": self.now - 100 * 86400, "ended": self.now - 100 * 86400})):
            job = self.app._restore(dict(run, id="%016x" % i, **more))
            self.app.jobs[job.id] = job
        self.assertEqual([r["id"] for r in self.page()["runs"]], ["%016x" % 0, "%016x" % 1])
        self.assertEqual(self.page(who={"name": "Sam", "role": "standard"})["runs"], [], "of other people only with the right to it")
        self.assertEqual(about.aims({"command": "http https://Shop.example.com:8443/x", "result": None}) >= {"shop.example.com", "http"}, True)

    def test_system_health(self):
        keys = lambda: {r["key"]: r for r in system.view(self.app)["rows"] if r["key"].startswith("link:")}
        self.assertEqual(keys(), {})
        self.fill()
        self.assertEqual({k: r["status"] for k, r in keys().items()}, {"link:zabbix": "healthy", "link:netbox": "healthy", "link:desk": "healthy", "link:snmp": "healthy"})
        self.zab.close()
        self.links.services["zabbix"].run()
        r = keys()["link:zabbix"]
        self.assertEqual((r["status"], r["link"]), ("attention", "#/settings/connections?show=zabbix"))


class Backups(Everything):
    PASSWORD = "a password for the file"

    def names(self, name, password=None):
        with open(self.app.backups.path(name), "rb") as f:
            data = f.read()
        with zipfile.ZipFile(io.BytesIO(backup.unseal(data, password) if password else data)) as z:
            return json.loads(z.read("manifest.json")), b"\n".join(z.read(n) for n in z.namelist())

    def now_(self):
        return json.loads(json.dumps(self.links.for_backup(True)))

    def test_an_older_netmedic_can_read_a_backup_without_connections(self):
        m, _ = self.names(self.app.backups.make())
        self.assertEqual((m["format"], "connections" in m["parts"]), (2, False))

    def test_imported_devices(self):
        devices.save(self.monitor.store, {"name": "From NetBox"}, source="netbox")
        devices.save(self.monitor.store, {"name": "From Zabbix"}, source="zabbix")
        name = self.app.backups.make()
        self.app.backups.restore(name, ["devices"], None, "Ada")
        self.assertEqual({d["source"] for d in self.monitor.store.all("SELECT source FROM device")}, {"manual", "netbox", "zabbix"})

    def test_there_and_back(self):
        self.fill()
        links, b = self.links, self.app.backups
        nic = links.db.one("SELECT id FROM nic WHERE name = 'Gi1/0/3'")["id"]
        links.ports.setup_port(nic, {"note": "Printer room", "important": 1, "high": 80})
        before = self.now_()
        self.assertEqual((sorted(before["services"]), len(before["links"]), len(before["agents"]), len(before["ports"])), (["desk", "netbox", "snmp", "zabbix"], 2, 1, 1))
        name = b.make()
        m, text = self.names(name)
        self.assertEqual((m["format"], "connections" in m["parts"]), (3, True))
        for s in SECRETS + (self.switch.agent.community,):
            self.assertNotIn(s.encode(), text)
        part = lambda n, **more: next(p for p in b.preview(n, **more)["parts"] if p["part"] == "connections")
        self.assertEqual((part(name)["changes"], part(name)["warnings"]), ([], []))
        links.services["zabbix"].save({"on": False})
        links.ports.setup_port(nic, {"note": "", "important": 0, "high": 0})
        links.ports.configure(self.till, {"profile": self.access, "address": "127.0.0.1", "port": 9})
        unify.choose(links, "netbox", "device:2", self.till, self.now)
        self.assertEqual(part(name)["changes"], ["Zabbix: turned on", "Devices joined with entries of other systems: 2, now 3", "Devices read with SNMP: 1, now 2", "Ports with settings of their own: 1, now 0"])
        changed = self.now_()
        done = b.restore(name, ["connections"], None, "Ada")
        self.assertEqual(self.now_(), before, "with the secrets that were there")
        self.assertTrue(links.services["zabbix"].on)
        b.restore(done["safety"], ["connections"], None, "Ada")
        self.assertEqual(self.now_(), changed)

    @unittest.skipUnless(backup.Fernet, "cryptography is not installed")
    def test_on_a_new_server(self):
        self.fill()
        b, before = self.app.backups, self.now_()
        plain, sealed = b.make(), b.make(private=True, password=self.PASSWORD)
        self.assertNotIn(sim.Zabbix.TOKEN.encode(), self.names(plain)[1])
        self.assertIn(sim.Zabbix.TOKEN.encode(), self.names(sealed, self.PASSWORD)[1])
        for x in self.links.all():
            x.forget()
        self.assertEqual(self.now_()["services"], {})
        p = next(p for p in b.preview(plain)["parts"] if p["part"] == "connections")
        self.assertEqual(len(p["warnings"]), 4, p)
        self.assertEqual([c for c in p["changes"] if c.startswith(("Zabbix", "NetBox", "Zoho"))], ["Zabbix: changed", "NetBox: changed", "Zoho Desk: changed"])
        b.restore(plain, ["connections"], None, "Ada")
        self.assertEqual({k: x.on for k, x in self.links.services.items()}, {"zabbix": False, "netbox": False, "glpi": False, "desk": False, "meraki": False, "wazuh": False}, "nothing is on without its token")
        self.assertEqual((self.links.services["zabbix"].set["url"], self.links.services["netbox"].set["write"]), (self.zab.url, False))
        b.restore(sealed, ["connections"], self.PASSWORD, "Ada")
        self.assertEqual(self.now_(), before)
        self.links.services["zabbix"].run()
        self.assertIsNone(self.links.services["zabbix"].state()["error"])

    def test_the_history(self):
        self.fill()
        cid, d, b = self.case("device:%d" % self.core), self.links.services["desk"], self.app.backups
        make = lambda kind, ref: d.create("Ada", {k: v for k, v in d.draft(kind, str(ref), self.now).items() if k in ("kind", "ref", "mark", "subject", "text", "agent", "priority", "category", "email", "attach")}, self.now)
        first = make("case", cid)
        self.zoho.refuse = None
        self.links.db.write(("INSERT INTO ticket (mark, subject, state, created, who) VALUES ('NM-WAITS1', 'Waits', 'waiting', ?, 'Ada')", (self.now,)))
        name = b.make(history=True)
        later = make("device", self.till)
        self.links.db.note(self.now, "netbox", "Ada", "Serial number changed", "sw-core-1")
        n = len(self.links.changes("netbox"))
        p = next(p for p in b.preview(name)["parts"] if p["part"] == "history")
        self.assertIn("The recorded traffic of ports, traps and tickets are replaced as well", p["changes"])
        b.restore(name, ["history"], None, "Ada")
        rows = {r["id"]: r["state"] for r in self.links.db.all("SELECT id, state FROM ticket")}
        self.assertEqual((rows[first], rows[first + 1], later in rows), ("there", "withdrawn", False), "nothing old is sent after a restore")
        self.assertEqual(len(self.links.changes("netbox")), n, "what was written to other systems is never forgotten")
        self.assertEqual(self.links.ports.setups()[self.core]["port"], self.switch.agent.port)
        self.assertEqual([r["name"] for r in self.page()["inventory"]["joined"]["rows"][:0]], [])

    def test_a_history_without_connections(self):
        name = self.app.backups.make(history=True)         # from before there were any
        self.fill()
        cid, d = self.case("device:%d" % self.core), self.links.services["desk"]
        t = d.create("Ada", {k: v for k, v in d.draft("case", str(cid), self.now).items() if k in ("kind", "ref", "mark", "subject", "text", "agent", "priority", "category", "email", "attach")}, self.now)
        self.assertEqual(len(d.detail(t)["ticket"]["about"]), 1)
        self.app.backups.restore(name, ["history"], None, "Ada")
        self.assertEqual(self.links.db.all("SELECT * FROM ticket_about WHERE kind = 'case'"), [], "the number may mean another incident now")
        self.assertEqual(d.detail(t)["ticket"]["number"], "1001")

    def test_forged_ones_are_refused(self):
        self.fill()
        good = self.links.for_backup(True)
        self.assertEqual(self.links.checked(good), good)
        for change in (lambda c: c["services"].update(other={}), lambda c: c["services"]["zabbix"].update(url="file:///etc/passwd"), lambda c: c["services"]["zabbix"].update(strange=1), lambda c: c["services"]["desk"].update(refresh=["x"]), lambda c: c["services"]["snmp"]["profiles"].update({"../x": {}}),
                       lambda c: c["links"].append({"service": "zabbix"}), lambda c: c["links"][0].update(device="1"), lambda c: c["agents"][0].update(setup="[]"), lambda c: c["ports"].append({"device": 1}), lambda c: c.pop("links")):
            bad = json.loads(json.dumps(good))
            change(bad)
            with self.assertRaises((UserError, KeyError, TypeError, ValueError, AttributeError)):
                self.links.checked(bad)


class Pages(Base):
    """Who may see it, through the web server."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for name, role in (("Sam", "standard"), ("Toni", "technician")):
            assert cls.call("POST", "/api/accounts", {"name": name, "role": role, "password": name + " long password"}, cls.cookie)[0] == 200
        cls.sam, cls.toni = (cls.sign_in(n, n + " long password") for n in ("Sam", "Toni"))

    def test_rights(self):
        self.assertEqual(self.call("POST", "/api/devices", {"name": "Till", "address": "192.0.2.5", "category": "other"}, self.cookie)[0], 200)
        n = json.loads(self.call("GET", "/api/devices", cookie=self.cookie)[1])["devices"][0]["id"]
        for path, cookie, status in (("/api/about/%d" % n, self.toni, 200), ("/api/about/%d" % n, self.sam, 403), ("/api/about/%d" % n, None, 401), ("/api/about/999", self.toni, 400), ("/api/about/case/1", self.sam, 403), ("/api/about/case/999", self.toni, 400), ("/api/about/x", self.toni, 404), ("/api/about", self.toni, 404)):
            self.assertEqual(self.call("GET", path, cookie=cookie)[0], status, path)
        self.assertEqual(self.call("POST", "/api/about/%d" % n, {"service": "netbox", "ref": None}, self.sam)[0], 403)
        self.assertEqual(self.call("POST", "/api/about/%d" % n, {"service": "netbox", "ref": None}, self.toni)[0], 400)


if __name__ == "__main__":
    unittest.main()
