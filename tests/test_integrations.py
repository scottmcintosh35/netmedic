#!/usr/bin/env python3
"""The same bad days for every connection: servers that hang, drip, break off, send nonsense, refuse, or ask to wait.

Whatever happens, what was read before stays, no text shows a password, nothing is written twice, and the next good answer ends the trouble."""
import json
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim_devices  # noqa: E402
import test_connect  # noqa: E402
import test_desk  # noqa: E402
import test_glpi  # noqa: E402
import test_netbox  # noqa: E402
import test_snmp  # noqa: E402
import test_zabbix  # noqa: E402
from netmedic import alerts, connections, early, journal, settings, sites, snmp, timelimit, traps  # noqa: E402

NONSENSE = {"a web page": (200, {"Content-Type": "text/html"}, b"<html><body>Please sign in</body></html>"), "nothing": (200, {}, b""), "a list": (200, {}, b"[]"), "an empty object": (200, {}, b"{}"), "another JSON": (200, {}, b'{"result": "x", "results": "x", "data": "x", "count": "x"}'),
            "rows of the wrong kind": (200, {}, b'{"result": [1, null, "x", {}], "results": [1, null, "x", {}], "data": [1, null, "x", {}], "count": 4, "next": null}'), "no text at all": (200, {}, b"\xff\xfe\x00\x01" * 50)}


class Trouble:
    """What has to be true for each of them. The classes below say which service it is."""
    tables = ("remote", "problem", "finding", "ticket", "ticket_about", "ticket_log", "link")

    def stored(self):
        skip = ("seen", "checked", "last")
        return {t: [{k: v for k, v in r.items() if k not in skip} for r in self.links.db.all("SELECT * FROM %s" % t)] for t in self.tables}

    def secrets(self):
        s = self.service()
        return [s.set[k] for k in s.secrets() if isinstance(s.set[k], str) and s.set[k]]

    def fails(self, how, *words):
        """One round that does not work. Nothing that was known may change."""
        s, before, began = self.service(), self.stored(), time.monotonic()
        self.sim.spoil = how
        with mock.patch.object(connections, "TIMEOUT", 0.5):
            s.run()
        took, state = time.monotonic() - began, s.state()
        self.sim.spoil = None
        self.assertTrue(state["error"], how)
        self.assertNotIn("internal error", state["error"], how)
        for w in words:
            self.assertIn(w, state["error"])
        self.assertLess(took, 4.5, how)
        self.assertEqual(self.stored(), before, "what was known stays (%s)" % (how,))
        self.assertEqual(state["status"], "attention", "it has worked before")
        self.assertGreater(state["next"], time.time() + 30, "it does not try again at once")
        shown = json.dumps([state, s.view(), journal.entries()])
        for secret in self.secrets():
            self.assertNotIn(secret, shown)
        return state

    def works(self):
        s = self.service()
        s.run()
        self.assertEqual((s.state()["error"], s.state()["status"]), (None, "healthy"))

    def test_a_server_that_hangs(self):
        self.ready()
        self.fails("hangs", "127.0.0.1")
        self.works()

    def test_a_server_that_sends_one_byte_after_the_other(self):
        """Each byte arrives in time. In 1.7.0, only the wait for the next one was limited, so such a server could keep the connection busy for hours."""
        self.ready()
        self.fails("drips", "127.0.0.1")
        self.works()

    def test_an_answer_that_breaks_off(self):
        self.ready()
        self.fails("breaks off")
        self.works()

    def test_nonsense(self):
        self.ready()
        for name, how in NONSENSE.items():
            with self.subTest(name):
                self.fails(how)
        self.works()

    def test_too_many_requests(self):
        self.ready()
        state = self.fails((429, {"Retry-After": "900"}, b'{"message": "slow down", "errorCode": "THRESHOLD_EXCEEDED"}'))
        self.assertGreater(state["next"], time.time() + 850)
        self.after_waiting()
        self.works()

    def after_waiting(self):
        pass

    def test_a_fault_of_the_server(self):
        self.ready()
        for status in (500, 502, 503):
            self.fails((status, {"Content-Type": "text/html"}, b"<h1>Fault</h1>"), "status %d" % status)
        self.works()

    def test_it_waits_longer_and_longer_and_starts_again(self):
        self.ready()
        waits = []
        for _ in range(4):
            waits.append(round(self.fails((500, {}, b""))["next"] - time.time()))
        self.assertEqual(waits, sorted(waits))
        self.assertLess(waits[-1], 3700)
        self.assertEqual(len([e for e in journal.entries() if e["source"] == self.service().title and "500" in e["text"]]), 1, "noted once, not at each try")
        self.works()
        self.assertEqual(self.links.db.one("SELECT fails FROM service WHERE name = ?", self.service().name)["fails"], 0)


class Zabbix(Trouble, test_zabbix.Installation):
    def setUp(self):
        super().setUp()
        self.links = connections.installed(self.monitor, self.folder.name)
        self.addCleanup(self.links.stop)
        self.sim = test_zabbix.sim.Zabbix()
        self.addCleanup(self.sim.close)
        self.z = self.links.services["zabbix"]
        self.web, self.core = self.sim.host("srv-web-1", "192.0.2.21", "Office", "Web server 1"), self.sim.host("sw-core", "192.0.2.2", "Office")

    def service(self):
        return self.z

    def ready(self):
        self.sim.problem(self.web, "Nginx: Service is down", 4)
        self.sim.problem(self.core, "Link down", 3)
        self.device("Web", "192.0.2.21")
        self.z.save({"on": True, "url": self.sim.url, "token": test_zabbix.READER})
        self.works()
        self.assertEqual(len(self.stored()["problem"]), 2)

    def test_an_expired_token(self):
        self.ready()
        self.fails((200, {}, json.dumps({"jsonrpc": "2.0", "error": {"code": -32602, "message": "Invalid params.", "data": "API token expired."}, "id": 1}).encode()), "expired")
        self.fails((200, {}, json.dumps({"jsonrpc": "2.0", "error": {"code": -32602, "message": "Invalid params.", "data": "Not authorized."}, "id": 1}).encode()), "does not accept the API token")
        self.works()

    def test_maintenance_in_zabbix(self):
        """A problem that Zabbix hides during its maintenance is no active problem here either, and is one again afterwards."""
        self.ready()
        problem = next(k for k, e in self.sim.events.items() if e["host"] == self.web)
        counts = lambda: self.z.widget()["counts"]
        self.assertEqual(counts(), {"3": 1, "4": 1})
        self.sim.events[problem]["suppressed"] = "1"
        self.works()
        self.assertEqual((counts(), [p["name"] for p in self.z.widget()["problems"]]), ({"3": 1}, ["Link down"]))
        self.assertTrue(self.z.detail(problem)["problem"]["suppressed"], "the page of the problem says so")
        self.sim.events[problem]["suppressed"] = "0"
        self.works()
        self.assertEqual(counts(), {"3": 1, "4": 1})


class NetBox(Trouble, test_netbox.Inventory):
    def service(self):
        return self.n

    def ready(self):
        a, b = self.sim.device("srv-1", "192.0.2.21/24"), self.sim.device("srv-2", "192.0.2.22/24")
        self.device("Server 1", "192.0.2.21")
        self.on()
        self.works()
        self.assertGreater(len(self.stored()["remote"]), 1)

    def test_an_expired_token(self):
        self.ready()
        self.fails((403, {}, b'{"detail": "Token expired"}'), "expired")
        self.fails((403, {}, b'{"detail": "Invalid token"}'), "does not accept the API token")
        self.works()


class Glpi(Trouble, test_glpi.Assets):
    """With the older API and a token."""
    tables = ("remote", "link", "fact", "enrich", "ignored")

    def service(self):
        return self.g

    def way(self):
        self.on()

    def ready(self):
        test_glpi.sim.example(self.sim)
        self.key = self.device("PC-ACCT-10", category="other")
        self.way()
        self.works()
        self.assertGreater(len(self.stored()["fact"]), 5)

    def test_a_part_that_is_missing_breaks_nothing(self):
        """The answers of GLPI depend on its version and on the rights of the user. Rows without what NetMedic expects are no reason to lose anything."""
        self.ready()
        whole, before = self.sim.answer, {r["field"] for r in self.stored()["fact"]}
        for gone in ("comment", "serial", "date_mod", "_networkports", "_keys_names", "user", "group", "location", "manufacturer", "model"):
            def less(method, path, query, headers, body):
                status, answer, more = whole(method, path, query, headers, body)
                return status, [{k: v for k, v in x.items() if k != gone} if isinstance(x, dict) else x for x in answer] if isinstance(answer, list) else answer, more
            with self.subTest(gone):
                self.sim.answer = less
                self.works()
                self.assertEqual({r["field"] for r in self.stored()["fact"]}, before)
                self.assertEqual(self.monitor.store.one("SELECT name FROM device WHERE id = ?", self.key)["name"], "PC-ACCT-10")
        self.sim.answer = whole
        self.works()


class GlpiOAuth(Glpi):
    """With the new API: once while the access is valid, and once when it has to be renewed first."""

    def way(self):
        self.connect()

    def fails(self, how, *words):
        super().fails(how, *words)
        refresh, self.g.access.now = self.g.set["refresh"], ("", 0.0, "")
        state = super().fails(how, *words)
        self.assertEqual(self.g.set["refresh"], refresh, "a bad day of the server does not cost the access")
        return state


class ZohoDesk(Trouble, test_desk.Desk):
    def service(self):
        return self.d

    def ready(self):
        self.file = self.device("File server", "192.0.2.21", location="Server room")
        self.on()
        self.make("case", self.case(device=self.file))
        self.works()
        self.assertEqual([(t["state"], t["status"]) for t in self.stored()["ticket"]], [("there", "Open")])

    def after_waiting(self):
        self.d.rest = 0.0

    def test_an_expired_access(self):
        self.ready()
        self.sim.tokens.clear()
        self.sim.refresh.clear()
        before = self.stored()
        self.d.run()
        self.assertIn("one-time code", self.d.state()["error"])
        self.assertEqual(self.stored(), before)

    def test_a_ticket_in_bad_hands(self):
        """Whatever the answer to a new ticket is: it is made once, or it is known that nobody knows."""
        self.ready()
        for n, how in enumerate(list(NONSENSE.values()) + ["breaks off"]):
            cid = self.case("Other %d" % n, self.device("Other %d" % n, "192.0.2.%d" % (100 + n)))
            made = len(self.sim.tickets)
            self.sim.spoil = how
            with mock.patch.object(connections, "TIMEOUT", 0.5):
                tid = self.make("case", cid)
            self.sim.spoil = None
            self.assertEqual((len(self.sim.tickets), self.ticket(tid)["state"]), (made + 1, "unsure"), how)
            self.d.work(self.now + 90)
            self.assertEqual((len(self.sim.tickets), self.ticket(tid)["state"], bool(self.ticket(tid)["number"])), (made + 1, "there", True), how)


class Slow(test_connect.Installation):
    """Everything else that waits for a server: webhooks, reports of a location, and the measurement of the speed."""

    def setUp(self):
        super().setUp()
        self.site = test_desk.sim.Site()
        self.addCleanup(self.site.close)
        self.site.answer, self.site.spoil = lambda *a: (200, {}, {}), "drips"

    def ends(self, what, *args):
        began = time.monotonic()
        with self.assertRaises((OSError, connections.UserError)):
            what(*args)
        self.assertLess(time.monotonic() - began, 3)

    def limited(self, module):
        whole = timelimit.Whole
        return mock.patch.object(module, "Whole", lambda con, seconds: whole(con, 0.5))

    def test_a_webhook_whose_answer_never_begins(self):
        self.site.spoil = "hangs"
        with self.limited(alerts):
            self.ends(alerts.send_webhook, dict(alerts.WEBHOOK, on=True, url=self.site.url), "t", "b", [], "h")

    def test_a_report_to_the_main_netmedic(self):
        with self.limited(sites):
            self.ends(sites.Sites(self.monitor).send, {}, dict(settings.current(), offline=False), time.time(), {"id": 1, "key": "ab" * 32, "address": self.site.url, "plain": True, "fingerprint": ""})

    def test_the_measurement_of_the_speed(self):
        with self.limited(early):
            self.ends(early.download, self.site.url + "/file", 5, 10 ** 7)


class Snmp(test_snmp.Installation):
    """Devices that are read with SNMP. Every message is a datagram, so any of them can be lost."""

    def ready(self, **more):
        self.sw = sim_devices.Switch()
        self.key = self.device("Office switch", self.sw, dict(sim_devices.USERS["signed"], version="3"), **more)
        self.ports.set["timeout"] = 0.3                    # shorter than somebody can choose: everything is on this computer
        self.ports.read(self.key)
        self.known = self.links.db.all("SELECT device, name, ifindex, role FROM nic ORDER BY id")
        self.assertEqual(len(self.known), 28)

    def fails(self, word):
        with self.assertRaisesRegex(connections.UserError, word) as e:
            self.ports.read(self.key)
        shown = json.dumps([str(e.exception), self.page(self.key), self.ports.view(), journal.entries()])
        self.assertNotIn("sign-in-secret", shown)
        self.assertNotIn("changed-password", shown)
        self.assertEqual(self.links.db.all("SELECT device, name, ifindex, role FROM nic ORDER BY id"), self.known, "what was known stays")

    def test_a_password_that_was_changed_on_the_device(self):
        self.ready()
        good, self.sw.agent.users = self.sw.agent.users, {"signed": dict(sim_devices.USERS["signed"], auth_password="changed-password")}
        for _ in range(4):
            self.fails("password")
        self.assertEqual(list(self.warnings()), ["silent"], "said once")
        self.assertGreater(self.ports.live[self.key].due - time.monotonic(), 200, "it does not go on asking at the usual pace")
        self.sw.agent.users = {}
        self.fails("user")
        self.sw.agent.users = good
        self.ports.read(self.key)
        self.assertEqual((self.warnings(), self.page(self.key)["error"]), ({}, None))
        self.assertEqual(self.links.db.one("SELECT fails FROM agent")["fails"], 0)

    def test_lost_messages(self):
        self.ready()
        answer, n = self.sw.agent.answer, []

        def lossy(data):
            n.append(1)
            return answer(data) if len(n) % 3 else None
        self.sw.agent.answer = lossy
        self.ports.save({"tries": 3})
        self.ports.read(self.key)
        self.assertIsNone(self.page(self.key)["error"])

    def test_nonsense(self):
        self.ready()
        answer = self.sw.agent.answer
        for junk in (b"", b"\x30\x01", os.urandom(200), b"<html></html>"):
            self.sw.agent.answer = lambda data, junk=junk: junk or b"\x00"
            began = time.monotonic()
            self.fails("answer")
            self.assertLess(time.monotonic() - began, 4)
        self.sw.agent.answer = answer
        self.ports.read(self.key)

    def test_nobody_may_see_it_in_the_file_for_everybody(self):
        self.ready()
        with open(os.path.join(self.folder.name, "connect.db"), "rb") as f:
            self.assertNotIn(b"sign-in-secret", f.read())


class Traps(test_snmp.Installation):
    listen, wait = test_snmp.Traps.listen, test_snmp.Traps.wait

    def notices(self):
        return self.monitor.store.all("SELECT * FROM notice WHERE tag LIKE 'trap:%'")

    def ready(self, **more):
        self.ups = sim_devices.Ups()
        self.key = self.device("UPS", self.ups, dict(sim_devices.USERS["signed"], version="3"))
        self.ports.save({"on": False})                     # so that the traps speak for themselves
        self.port = self.listen(tell=True, **more)

    def message(self, oid="1.3.6.1.4.1.318.0.5", boots=3, clock=1000):
        user = sim_devices.USERS["signed"]
        ber, whole = sim_devices.ber, sim_devices.ber_int
        binds = ber(0x30, snmp.ber_oid("1.3.6.1.2.1.1.3.0") + sim_devices.encode("t", 5)) + ber(0x30, snmp.ber_oid("1.3.6.1.6.3.1.1.4.1.0") + snmp.ber_oid(oid))
        pdu = ber(snmp.TRAP2, whole(1) + whole(0) + whole(0) + ber(0x30, binds))
        return snmp.message3(7, user, snmp.keys_of(user, b"\x80\x00\x1f\x88\x04sim"), b"\x80\x00\x1f\x88\x04sim", boots, clock, pdu, False)

    def test_said_once_and_again_after_a_while(self):
        self.ready()
        now = time.time()
        first = self.traps.arrived(self.message(clock=1000), "127.0.0.1", now)
        self.assertEqual({self.traps.arrived(self.message(clock=1000 + n), "127.0.0.1", now + n) for n in range(1, 6)}, {first})
        self.assertEqual((self.traps.search()["traps"][0]["count"], len(self.notices())), (6, 1))
        later = self.traps.arrived(self.message(clock=9000), "127.0.0.1", now + 5 + traps.AGAIN + 1)
        self.assertNotEqual(first, later)
        self.assertEqual([(n["count"], n["last"]) for n in self.notices()], [(2, now + 5 + traps.AGAIN + 1)], "the notice counts on, and is unread again")

    def test_a_message_sent_once_more_by_somebody_else(self):
        self.ready()
        now = time.time()
        old = self.message(clock=1000)
        self.assertTrue(self.traps.arrived(old, "127.0.0.1", now))
        self.assertTrue(self.traps.arrived(self.message(clock=5000), "127.0.0.1", now + 4000))
        self.assertIsNone(self.traps.arrived(old, "127.0.0.1", now + 4001))
        self.assertTrue(self.traps.arrived(self.message(boots=4, clock=1), "127.0.0.1", now + 4002), "after a restart its clock begins again")
        self.assertIsNone(self.traps.arrived(self.message(clock=5001), "127.0.0.1", now + 4003))

    def test_maintenance(self):
        self.ready()
        self.monitor.alerts.windows = [{"id": "a", "name": "Work", "repeat": "daily", "start": "00:00", "minutes": 1440, "days": [], "targets": ["device:%d" % self.key]}]
        self.assertTrue(self.traps.arrived(self.message(), "127.0.0.1", time.time()))
        self.assertEqual((self.traps.search()["traps"][0]["planned"], self.notices()), (True, []), "it is kept, and nobody is told")
        self.monitor.alerts.windows = []

    def test_what_is_over_is_no_problem(self):
        self.ready()
        self.assertTrue(self.traps.arrived(self.message(snmp.TRAPS + "4"), "127.0.0.1", time.time()))
        self.assertEqual(self.notices(), [])

    def test_after_a_restart(self):
        self.ready()
        self.assertTrue(self.traps.arrived(self.message(), "127.0.0.1", time.time()))
        self.traps.close()
        again = traps.Traps(self.links, self.ports)
        self.addCleanup(again.close)
        self.assertEqual((again.set, again.search()["total"]), (self.traps.set, 1))
        self.assertNotEqual(again.arrived(self.message(clock=1001), "127.0.0.1", time.time()), None)
        self.assertEqual((again.search()["total"], len(self.notices())), (1, 1), "the same event is not announced again")


if __name__ == "__main__":
    unittest.main()
