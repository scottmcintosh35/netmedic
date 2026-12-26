#!/usr/bin/env python3
"""The connection to Zabbix, against a simulated server, and how records of other systems are joined with devices."""
import json
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim_services as sim  # noqa: E402
from netmedic import connections, unify, zabbix, zabbix_words  # noqa: E402
from netmedic.core import UserError  # noqa: E402
from test_connect import Installation  # noqa: E402
from test_web import Base  # noqa: E402

READER, WRITER = sim.Zabbix.TOKEN, sim.Zabbix.WRITER


class Matching(unittest.TestCase):
    def dev(self, i, name, address="", mac=None, ip=None):
        return {"id": i, "name": name, "address": address, "ip": ip, "mac": mac}

    def test_what_is_clear_is_joined(self):
        devices = [self.dev(1, "File server", "192.0.2.5"), self.dev(2, "Printer 2", mac="00:00:5e:00:53:01"), self.dev(3, "web-1.example.com", "web-1.example.com"), self.dev(4, "Core", "192.0.2.9", ip="192.0.2.9")]
        found, unclear = unify.match([{"ref": "a", "names": ["srv-7"], "addresses": ["192.0.2.5"], "macs": []}, {"ref": "b", "names": ["x"], "addresses": [], "macs": ["00:00:5E:00:53:01"]},
                                      {"ref": "c", "names": ["WEB-1"], "addresses": [], "macs": []}, {"ref": "d", "names": ["unknown"], "addresses": ["198.51.100.1"], "macs": []}], devices)
        self.assertEqual((found, unclear), ({"a": (1, "address"), "b": (2, "mac"), "c": (3, "name")}, {}))

    def test_in_doubt_nothing_is_joined(self):
        devices = [self.dev(1, "Printer"), self.dev(2, "printer"), self.dev(3, "One", "192.0.2.7"), self.dev(4, "Two", ip="192.0.2.7")]
        found, unclear = unify.match([{"ref": "a", "names": ["Printer"], "addresses": [], "macs": []}, {"ref": "b", "names": ["Two"], "addresses": ["192.0.2.7"], "macs": []}], devices)
        self.assertEqual((found, unclear), ({"b": (4, "address")}, {"a": [1, 2]}), "the name decides between two devices with one address")
        found, unclear = unify.match([{"ref": "a", "names": ["One"], "addresses": [], "macs": []}, {"ref": "b", "names": ["One"], "addresses": [], "macs": []}], devices[2:3])
        self.assertEqual((found, unclear), ({}, {"a": [3], "b": [3]}), "two records for one device")
        found, unclear = unify.match([{"ref": "a", "names": ["One"], "addresses": [], "macs": []}, {"ref": "b", "names": ["x"], "addresses": ["192.0.2.7"], "macs": []}], devices[2:3])
        self.assertEqual((found, unclear), ({}, {"a": [3], "b": [3]}), "the name says one thing and the address another")
        found, unclear = unify.match([{"ref": "a", "names": ["One"], "addresses": [], "macs": []}, {"ref": "b", "names": ["x"], "addresses": [], "macs": ["00:00:5e:00:53:01"]}], [self.dev(3, "One", mac="00:00:5e:00:53:01")])
        self.assertEqual((found, unclear), ({"b": (3, "mac")}, {"a": [3]}), "the hardware address decides")

    def test_addresses_that_every_machine_has_say_nothing(self):
        found, _ = unify.match([{"ref": "a", "names": ["x"], "addresses": ["127.0.0.1", "0.0.0.0", "::1", ""], "macs": []}], [self.dev(1, "NetMedic", "127.0.0.1")])
        self.assertEqual(found, {})
        self.assertEqual((unify.plain_ip("192.0.2.5/24"), unify.plain_ip("name"), unify.plain_ip(None)), ("192.0.2.5", "", ""))
        self.assertEqual([unify.category(*w) for w in (["Core Switch"], ["Printers"], ["", "Linux by Zabbix agent"], ["APC UPS"], ["Something"], ["Access Points"], ["Firewall"], ["Backup storage"])], ["switch", "printer", "server", "ups", "other", "access_point", "router", "storage"])

    def test_the_explanations(self):
        for name, part, test in (("Unavailable by ICMP ping", "no answer to its pings", "app"), ("Linux: Zabbix agent is not available (for 3m)", "does not report", "app"), ("Linux: FS [/var]: Space is critically low", "almost full", ""), ("Nginx: Service is down", "website or web server", "website"),
                                 ("Interface Gi1/0/3(Uplink): Link down", "lost its connection", ""), ("Cert: SSL certificate expires soon", "certificate", "website"), ("Linux: srv has been restarted (uptime < 10m)", "started again", ""), ("Interface eth0: High bandwidth usage", "almost fully used", "slow"),
                                 ("Interface eth0: Ethernet has changed to lower speed than it was before", "more slowly", ""), ("Linux: High memory utilization (>90% for 5m)", "memory", ""), ("Linux: Load average is too high", "processor", ""), ("Linux: High swap space usage", "too little memory", "")):
            x = zabbix_words.explain(name)
            self.assertIn(part, x["means"], name)
            self.assertEqual((x["test"], x["known"]), (test, True), name)
        x = zabbix_words.explain("Our own check 7")
        self.assertEqual(x["known"], False)
        for _, means, todo, test in zabbix_words.WORDS:
            self.assertTrue(means.endswith(".") and todo.endswith("."))
            self.assertIn(test, ("", "app", "website", "internet", "slow"))


class Reading(Installation):
    version = "7.0.33"

    def setUp(self):
        super().setUp()
        self.links = connections.installed(self.monitor, self.folder.name)
        self.addCleanup(self.links.stop)
        self.sim = sim.Zabbix(self.version)
        self.addCleanup(self.sim.close)
        self.z = self.links.services["zabbix"]
        self.web = self.sim.host("srv-web-1", "192.0.2.21", "Office", "Web server 1", location="Server room", type="Server")
        self.core = self.sim.host("sw-core", "192.0.2.2", "Office", type="Switch")
        self.other = self.sim.host("lab-1", "198.51.100.7", "Lab")

    def on(self, **more):
        self.z.save(dict({"on": True, "url": self.sim.url, "token": READER}, **more))

    def round(self):
        self.z.run()
        s = self.z.state()
        self.assertIsNone(s["error"])
        return s

    def problems(self, **more):
        return self.z.search(**dict({"state": ""}, **more))["problems"]

    def test_problems_come_and_go(self):
        d = self.device("Web", "192.0.2.21")
        old = self.sim.problem(self.web, "Nginx: Service is down", 4, ago=2 * 86400, lasted=600)
        self.sim.problem(self.web, "Something small", 1)
        self.sim.problem(self.web, "Too old", 4, ago=20 * 86400, lasted=60)
        now = self.sim.problem(self.core, "Interface Gi1/0/3: Link down", 3, ago=300)
        self.on()
        s = self.round()
        self.assertEqual((s["status"], s["info"]["version"], s["info"]["active"], s["info"]["hosts"], s["info"]["linked"]), ("healthy", "7.0.33" if self.version == "7.0.33" else self.version, 1, 3, 1))
        rows = {p["event"]: p for p in self.problems()}
        self.assertEqual(set(rows), {old, now}, "below the severity and before the first days are left out")
        self.assertEqual((rows[old]["device"], rows[old]["device_name"], round(rows[old]["end"] - rows[old]["start"]), rows[old]["level"]), (d, "Web", 600, "High"))
        self.assertEqual((rows[now]["device"], rows[now]["host"], rows[now]["end"], rows[now]["acked"], rows[now]["status"]), (None, "sw-core", None, False, "attention"))
        self.assertIn("/tr_events.php?triggerid=", rows[now]["link"])
        self.assertEqual([p["event"] for p in self.problems(state="active")], [now])
        self.assertEqual([p["event"] for p in self.problems(device=d)], [old])
        self.assertEqual(([p["event"] for p in self.problems(q="web")], [p["event"] for p in self.problems(q="link")], self.problems(q="%")), ([old], [now], []))
        self.sim.recover(now)
        third = self.sim.problem(self.web, "Linux: High CPU utilization", 2)
        self.round()
        rows = {p["event"]: p for p in self.problems()}
        self.assertTrue(rows[now]["end"])
        self.assertIsNone(rows[third]["end"])
        self.assertEqual((self.z.detail(third)["problem"]["before"], self.z.widget()["counts"]), (0, {"2": 1}))
        del self.sim.events[third]                         # the trigger was deleted
        self.round()
        self.assertTrue({p["event"]: p for p in self.problems()}[third]["end"])

    def test_a_problem_that_nobody_checks_any_more_is_over(self):
        e = self.sim.problem(self.web, "Nginx: Service is down", 4)
        self.on()
        self.round()
        self.sim._problems = lambda p: []                  # its trigger was turned off: problem.get does not name it any more
        self.round()
        p = {p["event"]: p for p in self.problems()}[e]
        self.assertTrue(p["end"] and p["cut"])

    def test_only_the_chosen_groups(self):
        self.sim.problem(self.web, "One")
        self.sim.problem(self.other, "Two")
        self.on(groups="Lab")
        self.assertEqual((self.round()["info"]["hosts"], [p["name"] for p in self.problems()]), (1, ["Two"]))
        self.z.save({"groups": "Lab\nNobody"})
        self.z.run()
        self.assertIn("no host group called Nobody", self.z.state()["error"])
        self.z.save({"groups": ""})
        self.round()
        self.assertEqual(len(self.problems()), 2, "older problems of the other groups are read as well")

    def test_errors_in_plain_words_and_without_the_token(self):
        self.on(token="wrong-token-value")
        self.z.run()
        s = self.z.state()
        self.assertEqual((s["error"], s["status"]), ("Zabbix does not accept the API token", "problem"))
        self.on()
        self.round()
        self.sim.down = 503
        self.z.run()
        s = self.z.state()
        self.assertIn("status 503", s["error"])
        self.assertEqual(s["status"], "attention")
        self.assertGreater(s["next"], time.time() + 30)
        self.sim.down = None
        self.z.save({"url": self.sim.url + "/elsewhere", "token": READER})
        self.z.run()
        self.assertIn("is the address right?", self.z.state()["error"])
        self.z.save({"url": self.sim.url + "/moved", "token": READER})
        self.z.run()
        self.assertIn("another address (evil.example.test)", self.z.state()["error"])
        stored = json.dumps([self.z.view(), self.z.search(), self.links.db.all("SELECT * FROM service")])
        self.assertNotIn(READER, stored)
        self.assertNotIn("wrong-token-value", stored)
        with self.assertRaises(UserError):
            self.z.save({"on": True, "url": "https://other.example.test"})          # the token does not go along to another address
        self.assertEqual(self.z.set["url"], self.sim.url + "/moved")

    def test_the_test_of_the_settings(self):
        form = {"on": True, "url": self.sim.url, "token": READER}
        steps = self.z.try_settings(form)
        self.assertEqual([s["ok"] for s in steps], [True, True, True])
        self.assertIn("It may see 3 hosts.", steps[1]["text"])
        self.assertFalse(os.path.exists(self.z.path), "a test stores nothing")
        self.assertFalse(self.z.on)
        self.assertEqual([s["text"] for s in self.z.try_settings(dict(form, token="x" * 20)) if s["ok"] is False], ["Zabbix does not accept the API token"])
        steps = self.z.try_settings(dict(form, send=True, ack=True, way="trapper", port=self.sim.trap_port))
        self.assertIn("Zabbix has no host with the technical name \"NetMedic\", or the token may not see it.", [s["text"] for s in steps if s["ok"] is False])
        self.sim.host_for_netmedic()
        steps = self.z.try_settings(dict(form, send=True, ack=True, way="trapper", port=self.sim.trap_port))
        self.assertEqual(([s["text"] for s in steps if s["ok"] is False], steps[-1]["ok"]), ([], True))
        self.assertEqual(self.sim.values, [], "a test sends no values")

    def test_acknowledging_is_only_done_by_people(self):
        e = self.sim.problem(self.web, "Nginx: Service is down", 4)
        self.on()
        self.round()
        with self.assertRaisesRegex(UserError, "turned off"):
            self.z.acknowledge("Ada", e, "I look at it")
        self.z.save({"ack": True})
        with self.assertRaisesRegex(UserError, "does not allow that"):
            self.z.acknowledge("Ada", e, "I look at it")
        self.assertEqual([(c["who"], c["ok"]) for c in self.links.changes("zabbix")], [("Ada", 0)])
        self.z.save({"write_token": WRITER})
        self.assertEqual((self.z.set["token"], self.z.set["write_token"]), (READER, WRITER))
        for bad in ("", "  ", "x" * 1501, None):
            with self.assertRaises(UserError):
                self.z.acknowledge("Ada", e, bad)
        self.z.acknowledge("Ada", e, "I look at it, password: hunter2")
        self.z.acknowledge("Bo", e, "Restarted")
        self.assertEqual([(m["action"], m["message"]) for m in self.sim.messages[e]], [("4", "Restarted (Bo, NetMedic)"), ("6", "I look at it, password: [hidden] (Ada, NetMedic)")])
        self.round()
        p = self.z.detail(e)["problem"]
        self.assertEqual((p["acked"], p["end"], [s["text"] for s in p["said"]]), (True, None, ["Restarted (Bo, NetMedic)", "I look at it, password: [hidden] (Ada, NetMedic)"]))
        self.sim.recover(e)
        self.round()
        with self.assertRaisesRegex(UserError, "over already"):
            self.z.acknowledge("Ada", e, "late")
        self.assertEqual([(c["who"], c["action"], c["target"], c["ok"]) for c in self.links.changes("zabbix")][:2], [("Bo", "Message added", "Web server 1: Nginx: Service is down", 1), ("Ada", "Problem acknowledged", "Web server 1: Nginx: Service is down", 1)])
        sent = [json.loads(a[4].decode()) for a in self.sim.asked if a[4]]
        self.assertEqual({q["params"]["action"] for q in sent if q["method"] == "event.acknowledge"}, {4, 6}, "nothing can close a problem")
        self.assertEqual({q["method"] for q in sent} - {"apiinfo.version", "problem.get", "event.get", "host.get", "hostgroup.get", "event.acknowledge"}, set())

    def test_reading_never_writes(self):
        self.sim.problem(self.web, "Nginx: Service is down", 5)
        self.on(ack=True, write_token=WRITER)
        for _ in range(3):
            self.round()
        self.assertEqual({json.loads(a[4].decode())["method"].split(".")[1] for a in self.sim.asked if a[4]}, {"get", "version"})

    def test_an_import_with_a_preview(self):
        d = self.device("Web", "192.0.2.21")
        self.device("Core", "192.0.2.2")
        self.device("Also core", "192.0.2.2")
        self.on()
        self.round()
        office = [g["id"] for g in self.z.host_groups() if g["name"] == "Office"]
        prn = self.sim.host("prn-2", "192.0.2.99", "Office", template="Printer by SNMP")
        rows = {r["name"]: r for r in self.z.preview(office)["rows"]}
        self.assertEqual((rows["Web server 1"]["do"], rows["Web server 1"]["device"], rows["sw-core"]["do"], sorted(c[1] for c in rows["sw-core"]["choices"]), rows["prn-2"]["do"], rows["prn-2"]["category"]), ("known", d, "ask", ["Also core", "Core"], "new", "printer"))
        before = len(self.monitor.store.all("SELECT * FROM device"))
        out = self.z.bring("Ada", {"groups": office, "department": "Sales", "rows": [{"ref": prn, "device": None}, {"ref": self.core, "device": rows["sw-core"]["choices"][0][0]}, {"ref": self.web, "device": None}]})
        self.assertEqual(out, {"added": 1, "joined": 1, "skipped": []})
        new = self.monitor.store.one("SELECT * FROM device WHERE name = 'prn-2'")
        self.assertEqual((new["address"], new["department"], new["category"], new["source"]), ("192.0.2.99", "Sales", "printer", "zabbix"))
        out = self.z.bring("Ada", {"groups": office, "rows": [{"ref": prn, "device": None}, {"ref": self.web, "device": None}]})
        self.assertEqual((out["added"], len(self.monitor.store.all("SELECT * FROM device"))), (0, before + 1), "nothing is imported twice")
        for bad in ({"rows": []}, {"groups": office, "rows": [{"ref": "99999"}]}, {"groups": ["x"], "rows": [{"ref": prn}]}, {"groups": office, "rows": [{"ref": prn, "device": True}]}):
            with self.assertRaises(UserError):
                self.z.bring("Ada", bad)

    def test_what_somebody_chose_stays(self):
        a, b = self.device("Web", "192.0.2.21"), self.device("Another")
        self.on()
        self.round()
        joined = lambda: unify.linked(self.links, "zabbix")[0]
        self.assertEqual(joined(), {self.web: a})
        unify.choose(self.links, "zabbix", self.web, None, time.time())
        self.round()
        self.assertEqual(joined(), {}, "it does not guess again")
        self.links.clean_up({"monitor_days": 90}, time.time())
        self.round()
        self.assertEqual(joined(), {})
        unify.choose(self.links, "zabbix", self.web, b, time.time())
        self.round()
        self.assertEqual(joined(), {self.web: b})

    def test_problems_and_incidents_find_each_other(self):
        d, now = self.device("Web", "192.0.2.21", important=True), time.time()
        t = self.monitor.store.target("device:%d" % d, "Web", "device", "server", now - 9000)
        cid = self.monitor.store.write(("INSERT INTO cases (root, name, part, start) VALUES (?, 'Web', 'device', ?)", ("device:%d" % d, now - 700)))
        self.monitor.store.write(("INSERT INTO incident (target, kind, start, seen, cid) VALUES (?, 'down', ?, ?, ?)", (t, now - 700, now, cid)))
        e = self.sim.problem(self.web, "Unavailable by ICMP ping", 4, ago=500)
        self.sim.problem(self.web, "Long ago", 4, ago=90000, lasted=60)
        self.sim.problem(self.core, "Elsewhere", 4, ago=500)
        self.on()
        self.round()
        p = {p["event"]: p for p in self.problems()}
        self.assertEqual([c["id"] for c in p[e]["cases"]], [cid])
        self.assertEqual([len(x["cases"]) for k, x in p.items() if k != e], [0, 0])
        self.assertEqual([x["event"] for x in unify.problems_of(self.links, self.monitor.store.one("SELECT * FROM cases WHERE id = ?", cid))], [e])


class Older(Reading):
    """The same with Zabbix 6.0: another way to sign in, and other names in the answers."""
    version = "6.0.49"


class Sending(Installation):
    def setUp(self):
        super().setUp()
        self.links = connections.installed(self.monitor, self.folder.name)
        self.addCleanup(self.links.stop)
        self.sim = sim.Zabbix()
        self.addCleanup(self.sim.close)
        self.z = self.links.services["zabbix"]
        now = time.time()
        self.router, self.mail = self.monitor.store.target("gateway", "Router", "gateway", "gateway", now), self.monitor.store.target("service:ab12", "Company Email", "service", "mail", now)

    def sample(self, target, ok, ms, ago=0.0, loss=None):
        self.monitor.store.write(("INSERT INTO sample VALUES (?, ?, ?, ?, ?, NULL)", (target, time.time() - ago, ok, ms, loss)))

    def send(self):
        self.z.send_round()
        return self.z.send_state()

    def check_way(self, way):
        self.z.save({"on": True, "url": self.sim.url, "token": READER, "send": True, "way": way, "port": self.sim.trap_port})
        self.sample(self.router, 1, 1.25, 3, 0.0)
        self.assertIn("Is there a host with this technical name", self.send()["error"])
        self.sim.host_for_netmedic()
        s = self.send()
        self.assertEqual((s["error"], s["info"]["waiting"]), (None, True), "Zabbix has to make the items first")
        self.assertEqual({t["{#NAME}"] for t in self.sim.targets}, {"Router", "Company Email"})
        self.sim.make_items()
        self.sample(self.mail, 0, None, 1)
        s = self.send()
        self.assertEqual((s["error"], s["info"]["waiting"], s["info"]["sent"], s["info"]["refused"]), (None, False, 4, 0))
        got = {k: float(v) for k, v, _ in self.sim.values if "[" in k}
        self.assertEqual(got, {"netmedic.up[gateway]": 1.0, "netmedic.ms[gateway]": 1.25, "netmedic.loss[gateway]": 0.0, "netmedic.up[service:ab12]": 0.0})
        n = len(self.sim.values)
        self.sample(self.mail, 1, 80)
        s = self.send()
        self.assertEqual((s["info"]["sent"], len(self.sim.values) - n), (2, 3), "only what is new, and that it still sends")
        changes = [(c["who"], c["action"], c["target"], c["detail"]) for c in self.links.changes("zabbix")]
        self.assertEqual(changes, [("NetMedic", "Measurements sent", "NetMedic", "6 values")], "one entry a day")

    def test_over_the_api(self):
        self.check_way("api")

    def test_to_the_trapper_port(self):
        self.check_way("trapper")
        self.assertFalse([a for a in self.sim.asked if b"history.push" in a[4]])

    def test_nothing_is_lost_while_zabbix_is_away(self):
        self.sim.host_for_netmedic()
        self.z.save({"on": True, "url": self.sim.url, "token": READER, "send": True})
        self.send()
        self.sim.make_items()
        self.send()
        self.sim.down = 502
        self.sample(self.router, 1, 2.0)
        s = self.send()
        self.assertIn("status 502", s["error"])
        self.sim.down = None
        self.sample(self.router, 1, 3.0)
        self.assertEqual(self.send()["error"], None)
        self.assertEqual([v for k, v, _ in self.sim.values if k == "netmedic.ms[gateway]"], ["2.000", "3.000"])

    def test_old_versions_need_the_trapper(self):
        self.sim.version = "6.4.10"
        self.z.save({"on": True, "url": self.sim.url, "token": READER, "send": True})
        self.assertIn("choose the trapper port", self.send()["error"])

    def test_what_netmedic_sent_does_not_come_back_as_a_problem(self):
        host, other = self.sim.host_for_netmedic(), self.sim.host("srv", "192.0.2.1", "Office")
        self.sim.problem(host, "NetMedic: Router does not work", 4)
        e = self.sim.problem(other, "Nginx: Service is down", 4)
        self.z.save({"on": True, "url": self.sim.url, "token": READER, "send": True})
        self.z.run()
        self.assertEqual([p["event"] for p in self.z.search()["problems"]], [e])
        self.assertEqual([t["name"] for t in self.z.things()], ["srv"])

    def test_it_is_off_until_somebody_allows_it(self):
        self.z.save({"on": True, "url": self.sim.url, "token": READER})
        self.monitor.on = True
        self.z.also(time.time())
        self.assertFalse(self.z.sending)
        self.assertEqual([a for a in self.sim.asked if b"history.push" in a[4]], [])

    def test_the_template(self):
        text = zabbix.template()
        for part in ("netmedic.targets", "netmedic.up[{#KEY}]", "netmedic.ms[{#KEY}]", "netmedic.loss[{#KEY}]", "netmedic.version", "version: '6.0'"):
            self.assertIn(part, text)
        ids = [x.split("uuid: ")[1].strip() for x in text.split("\n") if "uuid: " in x]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(all(len(i) == 32 and i[12] == "4" and i[16] in "89ab" for i in ids))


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

    def test_from_the_settings_to_a_problem(self):
        z = sim.Zabbix()
        self.addCleanup(z.close)
        host = z.host("srv-web-1", "192.0.2.21", "Office")
        e = z.problem(host, "Nginx: Service is down", 4)
        form = {"on": True, "url": z.url, "token": READER, "write_token": WRITER, "ack": True}
        self.ask("GET", "/api/zabbix", status=400)
        self.ask("POST", "/api/connections/zabbix/test", form, self.toni, 403)
        self.assertTrue(all(s["ok"] is not False for s in self.ask("POST", "/api/connections/zabbix/test", form)["steps"]))
        d = self.ask("POST", "/api/connections/zabbix", form)
        self.assertEqual({f["key"]: f.get("set") for f in d["fields"] if f["kind"] == "secret"}, {"token": True, "write_token": True})
        for _ in range(100):
            d = self.ask("GET", "/api/zabbix", cookie=self.toni)
            if d["problems"]:
                break
            time.sleep(0.1)
        self.assertEqual([p["event"] for p in d["problems"]], [e])
        session = self.ask("GET", "/api/session")
        self.assertEqual((session["links"], session["widgets"]), (["zabbix"], ["zabbix"]))
        self.assertEqual((self.ask("GET", "/api/session", cookie=self.sam)["widgets"]), [])
        self.ask("GET", "/api/zabbix", cookie=self.sam, status=403)
        self.ask("POST", "/api/zabbix/" + e, {"acknowledge": "x"}, self.sam, 403)
        d = self.ask("POST", "/api/zabbix/" + e, {"acknowledge": "I look at it"}, self.toni)
        self.assertEqual((d["problem"]["acked"], z.messages[e][0]["message"]), (True, "I look at it (Toni, NetMedic)"))
        self.assertEqual(self.ask("GET", "/api/zabbix/widget", cookie=self.toni)["counts"], {"4": 1})
        self.assertIn(b"zabbix_export:", self.ask("GET", "/api/connections/zabbix/template"))
        self.ask("GET", "/api/connections/zabbix/groups", cookie=self.toni, status=403)
        groups = [g["id"] for g in self.ask("GET", "/api/connections/zabbix/groups")["groups"]]
        self.assertEqual(self.ask("POST", "/api/connections/zabbix/preview", {"groups": groups})["rows"][0]["do"], "new")
        self.assertEqual(self.ask("POST", "/api/connections/zabbix/import", {"groups": groups, "rows": [{"ref": host, "device": None}]})["added"], 1)
        hosts = self.ask("GET", "/api/connections/zabbix/hosts")["rows"]
        self.assertEqual((hosts[0]["device_name"], hosts[0]["how"]), ("srv-web-1", "imported"))
        log = {(r["text"], r["name"]) for r in self.ask("GET", "/api/access/log")["events"]}
        self.assertTrue({("Connection changed", "administrator"), ("Problem acknowledged in Zabbix", "Toni"), ("Devices imported from Zabbix", "administrator")} <= log, log)
        for method, path, body, status in (("GET", "/api/zabbix/999", None, 400), ("GET", "/api/zabbix/abc", None, 404), ("POST", "/api/zabbix/" + e, {"close": True}, 400), ("GET", "/api/zabbix?least=9", None, 400), ("GET", "/api/connections/zabbix/nothing", None, 404)):
            self.ask(method, path, body, status=status)
        self.ask("DELETE", "/api/connections/zabbix")
        self.ask("GET", "/api/zabbix", status=400)


if __name__ == "__main__":
    unittest.main()
