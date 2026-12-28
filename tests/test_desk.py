#!/usr/bin/env python3
"""Tickets in Zoho Desk, against a simulated service. No test talks to a real Zoho Desk."""
import json
import os
import re
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim_services as sim  # noqa: E402
from netmedic import connections, desk  # noqa: E402
from netmedic.core import UserError  # noqa: E402
from test_connect import Installation  # noqa: E402
from test_web import Base  # noqa: E402

FORM = {"on": True, "client_id": sim.Desk.CLIENT, "client_secret": sim.Desk.SECRET, "code": sim.Desk.CODE, "email": "network@example.com"}
SECRETS = (sim.Desk.SECRET, sim.Desk.CODE, "test-refresh", "test-access")


class Desk(Installation):
    def setUp(self):
        super().setUp()
        self.links = connections.installed(self.monitor, self.folder.name)
        self.addCleanup(self.links.stop)
        self.sim = sim.Desk()
        self.addCleanup(self.sim.close)
        os.environ[desk.SERVER] = self.sim.url
        self.addCleanup(os.environ.pop, desk.SERVER, None)
        self.d = self.links.services["desk"]
        self.links.hurry = lambda x: None
        self.monitor.on = True                             # as if the monitoring ran
        self.now = time.time()

    def on(self, **more):
        self.d.save(dict(FORM, **more))

    def case(self, name="File server", device=None, ago=1200, part="device", root=None, lasted=None, **more):
        """An incident as the monitoring makes it."""
        store, start = self.monitor.store, self.now - ago
        root = root or ("device:%d" % device if device else "service:" + name)
        t = store.one("SELECT id FROM target WHERE key = ?", root) or {"id": store.write(("INSERT INTO target (key, name, kind, created) VALUES (?, ?, ?, ?)", (root, name, part, start)))}
        end = None if lasted is None else start + lasted
        cid = store.write(("INSERT INTO cases (root, name, part, start, end, planned, site) VALUES (?, ?, ?, ?, ?, ?, ?)", (root, name, part, start, end, more.get("planned", 0), more.get("site", 0))))
        store.write(("INSERT INTO incident (target, kind, start, end, seen, detail, cid) VALUES (?, 'down', ?, ?, ?, ?, ?)", (t["id"], start, end, self.now, more.get("detail", "no answer from 192.0.2.21, token=abcdef123"), cid)))
        return cid

    def over(self, cid, ago=0):
        end = self.now - ago
        self.monitor.store.write(("UPDATE cases SET end = ? WHERE id = ?", (end, cid)), ("UPDATE incident SET end = ? WHERE cid = ?", (end, cid)))

    def make(self, kind, ref, **more):
        d = self.d.draft(kind, str(ref), self.now)
        more = {k.rstrip("_"): v for k, v in more.items()}
        return self.d.create("Ada", dict({k: d[k] for k in ("kind", "ref", "mark", "subject", "text", "agent", "priority", "category", "email", "attach")}, **more), self.now)

    def ticket(self, tid):
        return self.d.detail(tid)["ticket"]

    def sent(self):
        return sorted(self.sim.tickets.values(), key=lambda t: t["id"])

    def asked(self, what):
        return [a for a in self.sim.asked if what in a[1]]


class Access(Desk):
    def test_signing_in(self):
        steps = self.d.try_settings(dict(FORM))
        self.assertEqual([s["ok"] for s in steps], [True, True, True, None, True, True, None], steps)
        self.assertEqual(len(self.asked("/oauth")), 2, "the code is used once, then the access is renewed")
        self.on()                                          # with the same code, which Zoho would not take again
        self.assertTrue(self.d.set["refresh"].startswith("1000.test-refresh"))
        self.assertEqual((self.d.set["code"], self.d.set["org"], self.d.set["department"]), ("", self.sim.ORG, self.sim.IT), "what is clear is chosen")
        view = json.dumps(self.d.view())
        for s in SECRETS:
            self.assertNotIn(s, view)
        self.assertEqual(os.stat(self.d.path).st_mode & 0o777, 0o600)
        fields = {f["key"]: f for f in self.d.view()["fields"]}
        self.assertEqual((fields["department"]["choices"], fields["agent"]["choices"], fields["category"]["choices"], fields["high"]["choices"][0]), ([[self.sim.IT, "IT support"], [self.sim.SALES, "Sales"]], [[self.sim.ADA, "Ada Example"], [self.sim.BOB, "Bob"]], [["Hardware", "Hardware"], ["Network", "Network"]], ["High", "High"]))
        self.assertFalse({"refresh", "auto_since"} & set(fields))
        self.assertRaises(UserError, self.d.save, {"refresh": "1000.mine"})
        self.d.run()
        s = self.d.state()
        self.assertEqual((s["status"], s["info"]["org"], s["info"]["department"]), ("healthy", "Example Company", "IT support"))

    def test_the_access_is_renewed(self):
        self.on()
        self.d.run()
        n = len(self.asked("/oauth"))
        self.sim.tokens.clear()                            # Zoho no longer knows it
        self.d.run()
        self.assertEqual((self.d.state()["error"], len(self.asked("/oauth"))), (None, n + 1))
        self.d.token = (self.d.token[0], time.monotonic() - 1, self.d.token[2])
        self.d.run()
        self.assertEqual(len(self.asked("/oauth")), n + 2, "and in time, before it ends")
        self.sim.refresh.clear()
        self.d.token = ("", 0.0, "")
        self.d.run()
        self.assertIn("one-time code", self.d.state()["error"])

    def test_wrong_entries(self):
        self.assertRaisesRegex(UserError, "client ID", self.d.save, dict(FORM, client_id="x"))
        self.assertRaisesRegex(UserError, "client secret", self.d.save, dict(FORM, client_secret="wrong"))
        self.assertRaisesRegex(UserError, "no longer valid", self.d.save, dict(FORM, code="1000.old"))
        self.assertRaisesRegex(UserError, "email", self.d.save, dict(FORM, email="nobody"))
        self.assertRaisesRegex(UserError, "one-time code", self.d.save, dict(FORM, code=""))
        self.assertFalse(os.path.exists(self.d.path))
        for bad in ({"rules": [{"by": "place"}]}, {"rules": [{"by": "place", "is": "", "agent": "1", "priority": "", "category": ""}]}, {"rules": "x"}, {"department": 5}, {"skip_places": "x"}, {"auto_many": 0}):
            self.assertRaises(UserError, self.d.save, dict(FORM, on=False, **bad))
        self.assertFalse(any(s["ok"] for s in self.d.try_settings(dict(FORM, client_secret="wrong"))))

    def test_another_account(self):
        self.on()
        self.d.save({"region": "eu", "on": False})
        self.assertEqual((self.d.set["refresh"], self.d.set["client_secret"]), ("", ""), "the access never goes to another region")

    def test_without_the_right_to_read_technicians(self):
        self.sim.scopes.discard("agents")
        self.on()
        self.d.run()
        self.assertIsNone(self.d.state()["error"])
        self.assertIn(None, [s["ok"] for s in self.d.try_settings({}) if "technicians" in s["text"]])

    def test_nothing_happens_without_it(self):
        self.assertRaises(UserError, self.d.draft, "case", "1", self.now)
        self.assertFalse(self.d.due(self.now))
        self.assertEqual(self.sim.asked, [])


class ByHand(Desk):
    def setUp(self):
        super().setUp()
        self.file = self.device("File server", "192.0.2.21", location="Server room", department="IT")
        self.on(high="High", low="Low")

    def test_from_an_incident(self):
        cid = self.case(device=self.file)
        d = self.d.draft("case", str(cid), self.now)
        self.assertEqual((d["subject"], d["priority"], d["department"], d["same"]), ("File server does not answer (Server room)", "High", "IT support", []))
        for part in ("Affected: File server (server, PRIVATE-IP-1)", "Location: Server room", "Department: IT", "Still going on, for 20 min so far", "What was found", "What you can do\n1. ", "incident %d" % cid):
            self.assertIn(part, d["text"])
        self.assertNotIn("192.0.2.21", d["text"])
        self.assertNotIn("abcdef123", d["text"])
        self.assertEqual(self.sent(), [], "nothing is sent for the preview")
        tid = self.make("case", cid, subject="File server down <b>", text="Please look.\n<script>alert(1)</script> password: hunter2", agent=self.sim.ADA)
        t, = self.sent()
        self.assertRegex(t["subject"], r"^File server down <b> \[NM-[0-9A-F]{6}\]$")
        self.assertEqual((t["departmentId"], t["contact"], t["priority"], t["assigneeId"], t.get("category")), (self.sim.IT, {"lastName": "NetMedic", "email": "network@example.com"}, "High", self.sim.ADA, None))
        self.assertEqual(t["description"], "Please look.<br>&lt;script&gt;alert(1)&lt;/script&gt; password: [hidden]")
        x = self.ticket(tid)
        self.assertEqual((x["number"], x["state"], x["state_text"], x["assignee"], x["who"], x["auto"], x["devices"]), ("1001", "there", "Open", "Ada Example", "Ada", False, [[self.file, "File server"]]))
        self.assertTrue(x["link"].startswith(self.sim.url))
        self.assertEqual((x["about"][0]["link"], x["log"][-1]["action"]), ("#/incidents/%d" % cid, "Ticket created"))
        change, = self.links.changes("desk")
        self.assertEqual((change["who"], change["action"], change["ok"]), ("Ada", "Ticket created", 1))
        self.assertNotIn("hunter2", json.dumps(self.links.db.all("SELECT * FROM change") + self.links.db.all("SELECT * FROM ticket")))

    def test_internal_addresses_only_if_allowed(self):
        cid = self.case(device=self.file)
        self.d.save({"addresses": True})
        text = self.d.draft("case", str(cid), self.now)["text"]
        self.assertIn("192.0.2.21", text)
        self.assertNotIn("abcdef123", text)

    def test_one_incident_one_ticket(self):
        cid = self.case(device=self.file)
        d = self.d.draft("case", str(cid), self.now)
        body = {k: d[k] for k in ("kind", "ref", "mark", "subject", "text", "agent", "priority", "category", "email", "attach")}
        a, b = self.d.create("Ada", body, self.now), self.d.create("Ada", body, self.now)
        self.assertEqual((a, len(self.sent())), (b, 1), "pressed twice")
        self.assertRaisesRegex(UserError, "about this already: #1001", self.make, "case", cid)
        self.assertEqual([t["number"] for t in self.d.draft("case", str(cid), self.now)["same"]], ["1001"])
        r = self.d.related("case", str(cid), self.now)
        self.assertEqual((r["blocked"], len(r["tickets"]), self.d.search(None, device=self.file)["total"]), (True, 1, 1))
        self.sim.change(1001, status="Closed", statusType="Closed")
        self.d.run()
        self.make("case", cid)                             # somebody closed it too early
        self.assertEqual(len(self.sent()), 2)

    def test_what_zabbix_reports_is_the_same_trouble(self):
        cid = self.case(device=self.file)
        z = self.links.services["zabbix"]
        z.set = dict(z.set, on=True, url="https://zabbix.example.com", token="test-token-zabbix-reader")
        self.links.db.link("zabbix", "10", self.file, self.links.born()[self.file], "address", self.now)
        self.links.db.write(("INSERT INTO problem (event, trigger, host, name, severity, start, data, seen) VALUES ('77', '5', '10', 'Unavailable by ICMP ping', 4, ?, ?, ?)", (self.now - 1100, json.dumps({"hosts": [{"id": "10", "host": "srv", "name": "srv-files"}]}), self.now)))
        text = self.d.draft("case", str(cid), self.now)["text"]
        self.assertIn("Problems in Zabbix now\n- Unavailable by ICMP ping (High", text)
        self.make("case", cid)
        self.assertRaisesRegex(UserError, "already", self.make, "zabbix", 77)
        self.assertTrue(self.d.related("zabbix", "77", self.now)["blocked"])

    def test_what_zoho_refuses(self):
        cid = self.case(device=self.file)
        self.sim.refuse = (422, "INVALID_DATA", ["priority"])
        self.assertRaisesRegex(UserError, "does not accept: priority", self.make, "case", cid)
        self.assertEqual((self.d.search(None, state="all")["total"], self.links.db.all("SELECT * FROM ticket_about")), (0, []), "somebody corrects it and tries again")
        self.sim.refuse = (403, "SCOPE_MISMATCH", [])
        self.assertRaisesRegex(UserError, "lacks a permission", self.make, "case", cid)
        self.sim.refuse = None
        self.make("case", cid)
        for bad in ({"subject": " "}, {"text": ""}, {"email": "x"}, {"agent": "123"}, {"mark": "x"}, {"attach": 1}, {"ref_": "99"}, {"kind_": "other"}):
            self.assertRaises(UserError, self.make, "device", self.file, **bad)

    def test_zoho_cannot_be_reached(self):
        cid = self.case(device=self.file)
        self.sim.wait = 300
        tid = self.make("case", cid)
        x = self.ticket(tid)
        self.assertEqual((x["state"], x["state_text"], x["status"], round(x["next"] - self.now)), ("waiting", "Waiting to be sent", "attention", 300))
        n = len(self.sim.asked)
        self.d.work(self.now + 400)
        self.assertEqual(len(self.sim.asked), n, "Zoho is left alone as long as it asked for")
        self.sim.wait, self.d.rest = None, 0.0
        self.d.work(self.now + 100)
        self.assertEqual(self.sent(), [])
        self.d.work(self.now + 400)
        self.assertEqual((len(self.sent()), self.ticket(tid)["state"], self.ticket(tid)["error"]), (1, "there", None))

    def test_a_broken_connection_makes_no_second_ticket(self):
        cid = self.case(device=self.file)
        self.sim.broken = 1
        tid = self.make("case", cid)
        self.assertEqual((self.ticket(tid)["state"], len(self.sent())), ("unsure", 1))
        self.assertRaisesRegex(UserError, "already", self.make, "case", cid)
        self.d.work(self.now + 61)
        self.assertEqual((self.ticket(tid)["state"], self.ticket(tid)["number"], len(self.sent())), ("there", "1001", 1))

    def test_a_ticket_that_did_not_arrive_is_sent_again(self):
        cid = self.case(device=self.file)
        self.sim.broken = 1
        tid = self.make("case", cid)
        self.sim.tickets.clear()
        for s in (61, 200):
            self.d.work(self.now + s)
            self.assertEqual(len(self.sent()), 0, "not at the first look")
        self.d.work(self.now + 201)
        self.assertEqual((len(self.sent()), self.ticket(tid)["state"]), (1, "there"))

    def test_the_program_was_stopped_while_sending(self):
        tid = self.make("case", self.case(device=self.file))
        self.links.db.write(("UPDATE ticket SET state = 'sending', ref = NULL, number = NULL, data = json_set(data, '$.body', json('{\"subject\": \"x\"}'))", ()))
        self.d.work(self.now + 60)
        self.assertEqual(self.ticket(tid)["state"], "sending")
        self.d.work(self.now + 200)
        self.assertEqual((self.ticket(tid)["state"], len(self.sent())), ("there", 1))

    def test_terminal_report(self):
        self.make("device", self.file, terminal="Probe 172.16.64.5 <script> password: hunter2")
        (_, public, _, body), = self.sim.files
        self.assertEqual(public, "false")
        self.assertIn(b"guided-terminal.html", body)
        for value in (b"172.16.64.5", b"<script>", b"hunter2"):
            self.assertNotIn(value, body)

    def test_terminal_results_for_a_ticket_that_is_there(self):
        tid = self.make("device", self.file)
        self.sim.files.clear()
        self.d.attach("Toni", tid, "Reply from 192.168.50.5 <img src=x> password: hunter2", self.now)
        (ref, public, _, body), = self.sim.files
        self.assertEqual((ref, public), (self.sent()[0]["id"], "false"))
        for value in (b"192.168.50.5", b"<img", b"hunter2"):
            self.assertNotIn(value, body)
        self.assertEqual([(x["who"], x["action"]) for x in self.ticket(tid)["log"]][0], ("Toni", "Diagnostics attached"))
        for wrong in ("", "x" * 16001, None):
            self.assertRaises(UserError, self.d.attach, "Toni", tid, wrong, self.now)
        self.assertRaises(UserError, self.d.attach, "Toni", 99, "x", self.now)

    def test_the_report(self):
        cid = self.case(device=self.file)
        tid = self.make("case", cid, attach=True)
        (ref, public, kind, body), = self.sim.files
        self.assertEqual((ref, public, kind.split(";")[0]), (self.sent()[0]["id"], "false", "multipart/form-data"))
        self.assertIn(b'name="file"; filename="NM-INCIDENT-%d.html"' % cid, body)
        self.assertIn(b"File server does not answer", body)
        for secret in (b"192.0.2.21", b"abcdef123"):
            self.assertNotIn(secret, body)
        self.assertIn("Report attached", [x["action"] for x in self.ticket(tid)["log"]])
        self.assertNotIn("report", json.loads(self.links.db.one("SELECT data FROM ticket")["data"]))

    def test_other_beginnings(self):
        store = self.monitor.store
        wid = store.write(("INSERT INTO warning (key, kind, severity, basis, title, text, link, first, last) VALUES ('snmp:1:power', 'health', 'problem', 'read', 'UPS runs on battery', 'It has 20 minutes left.', ?, ?, ?)", ("#/devices/%d" % self.file, self.now - 500, self.now)))
        d = self.d.draft("warning", str(wid), self.now)
        self.assertEqual((d["subject"], d["priority"]), ("UPS runs on battery (Server room)", "High"))
        d = self.d.draft("device", str(self.file), self.now)
        self.assertEqual((d["subject"], d["priority"], d["report"]), ("Problem with File server (Server room)", "Low", False))
        self.assertIn("UPS runs on battery", d["text"])
        self.links.db.write(("INSERT INTO nic (device, name, ifindex, note, state, seen) VALUES (?, 'Gi1/0/7', 7, 'Printer', ?, ?)", (self.file, json.dumps({"port": 1, "look": "fault", "oper": 2, "words": ["No connection although it is important"], "since": self.now - 50}), self.now)))
        d = self.d.draft("port", "1", self.now)
        self.assertEqual(d["subject"], "Port Gi1/0/7 of File server: fault (Server room)")
        self.assertIn("Description of the port: Printer", d["text"])
        run = {"id": "ab" * 8, "started": self.now - 60, "ended": self.now, "status": "problem", "title": "ping", "note": "nothing works", "verdict": "", "result": {"headline": "The website does not open", "meaning": "It does not answer.", "actions": ["Try another website."], "findings": [], "target": "192.0.2.21:443", "problem": "A website does not open"}}
        d = self.d.draft("run", run["id"], self.now, run)
        self.assertEqual((d["subject"], d["report"]), ("The website does not open (Server room)", True))
        self.assertIn("In the user's words: nothing works", d["text"])
        for kind, ref in (("run", "x"), ("case", "99"), ("zabbix", "5"), ("warning", "99"), ("port", "99"), ("device", "99"), ("device", "1 OR 1"), ("x", "1")):
            self.assertRaises(UserError, self.d.draft, kind, ref, self.now)

    def test_rules(self):
        self.device("Kiosk", "192.0.2.90", location="Warehouse", category="workstation")
        self.d.save({"agent": self.sim.ADA, "rules": [{"by": "place", "is": "warehouse", "agent": self.sim.BOB, "priority": "", "category": "Hardware"}, {"by": "kind", "is": "server", "agent": "", "priority": "Medium", "category": ""}]})
        d = self.d.draft("device", "2", self.now)
        self.assertEqual((d["agent"], d["priority"], d["category"]), (self.sim.BOB, "Low", "Hardware"))
        d = self.d.draft("case", str(self.case(device=self.file)), self.now)
        self.assertEqual((d["agent"], d["priority"], d["category"]), (self.sim.ADA, "Medium", ""))

    def test_a_ticket_that_is_there_already(self):
        _, t, _ = self.sim._make({"subject": "Users complain", "departmentId": self.sim.IT, "contact": {"email": "x@example.com"}})
        cid = self.case(device=self.file)
        self.assertRaisesRegex(UserError, "no ticket #5", self.d.link, "Ada", "case", str(cid), "5", self.now)
        self.assertRaises(UserError, self.d.link, "Ada", "case", str(cid), "5 OR 1", self.now)
        tid = self.d.link("Ada", "case", str(cid), "#" + t["ticketNumber"], self.now)
        self.assertEqual((self.ticket(tid)["subject"], self.d.related("case", str(cid), self.now)["blocked"]), ("Users complain", True))
        other = self.case("Printer", ago=900)
        self.assertEqual(self.d.link("Ada", "case", str(other), t["ticketNumber"], self.now), tid)
        self.assertEqual(len(self.ticket(tid)["about"]), 2)
        self.assertRaisesRegex(UserError, "already", self.make, "case", cid)

    def test_notes(self):
        tid = self.make("device", self.file)
        self.d.note("Toni", tid, "I am there. password: hunter2", self.now)
        (ref, c), = self.sim.comments
        self.assertEqual((ref, c), (self.sent()[0]["id"], {"content": "I am there. password: [hidden]\n\n(Toni, NetMedic)", "isPublic": False, "contentType": "plainText"}))
        self.sim.refuse = (403, "FORBIDDEN", [])
        self.assertRaisesRegex(UserError, "may not do that", self.d.note, "Toni", tid, "Again", self.now)
        self.assertEqual([(x["who"], x["action"]) for x in self.ticket(tid)["log"]][:2], [("Toni", "Private note: failed"), ("Toni", "Private note")])
        self.assertRaises(UserError, self.d.note, "Toni", tid, " ", self.now)

    def test_withdrawing(self):
        self.sim.down, self.d.token = 503, ("", 0.0, "")
        tid = self.make("device", self.file)
        self.assertEqual(self.ticket(tid)["state"], "waiting", "without access nothing was sent")
        self.sim.down = None
        self.d.withdraw("Ada", tid, self.now)
        self.d.work(self.now + 9999)
        self.assertEqual((self.sent(), self.ticket(tid)["state"]), ([], "withdrawn"))
        self.assertRaises(UserError, self.d.withdraw, "Ada", self.make("device", self.file), self.now)


class Follow(Desk):
    def setUp(self):
        super().setUp()
        self.file = self.device("File server", "192.0.2.21", location="Server room")

    def test_how_far_it_is(self):
        self.on()
        tid = self.make("device", self.file)
        self.assertEqual(self.d.widget(None)["free"], 1)
        self.sim.change(1001, status="On Hold", statusType="On Hold", assigneeId=self.sim.BOB, priority="Low")
        self.d.run()
        x = self.ticket(tid)
        self.assertEqual((x["state_text"], x["assignee"], x["priority"], x["closed"]), ("On Hold", "Bob", "Low", False))
        self.assertIn(("Status", "On Hold, before: Open"), [(e["action"], e["text"]) for e in x["log"]])
        self.assertEqual((self.d.widget(None)["open"], self.d.widget(None)["free"], self.d.state()["info"]["open"]), (1, 0, 1))
        self.sim.change(1001, status="Closed", statusType="Closed")
        self.d.run()
        self.assertEqual((self.ticket(tid)["closed"], self.d.search(None)["total"], self.d.search(None, state="closed")["total"], self.d.widget(None)["open"]), (True, 0, 1, 0))
        self.sim.change(1001, status="Open", statusType="Open")
        self.d.run()
        self.assertTrue(self.ticket(tid)["closed"], "a closed one is looked at once a day")
        self.links.db.write(("UPDATE ticket SET checked = 0", ()))
        self.d.run()
        self.assertFalse(self.ticket(tid)["closed"])
        self.sim.tickets.clear()
        self.d.run()
        self.assertEqual((self.ticket(tid)["state"], self.d.state()["error"]), ("gone", None))
        self.assertEqual({a[0] for a in self.sim.asked if "/tickets/" in a[1]}, {"GET"}, "looking changes nothing")

    def test_the_end_is_noted_once(self):
        self.on(note=True)
        cid = self.case(device=self.file, ago=3600)
        tid = self.make("case", cid)
        self.d.work(self.now)
        self.assertEqual(self.sim.comments, [])
        self.over(cid, 0)
        self.d.work(self.now + 300)
        self.assertEqual(self.sim.comments, [], "it may come back")
        self.d.work(self.now + 700)
        self.d.work(self.now + 720)
        (_, c), = self.sim.comments
        self.assertFalse(c["isPublic"])
        for part in ("The problem is over", "Lasted: 1 h", "Technical reason: ", "File server does not answer"):
            self.assertIn(part, c["content"])
        self.assertNotIn("abcdef123", c["content"])
        self.assertEqual((self.sent()[0]["status"], self.ticket(tid)["closed"]), ("Open", False), "NetMedic never closes a ticket")
        self.assertEqual(self.ticket(tid)["log"][0]["action"], "Note about the recovery")

    def test_no_note_when_it_is_off_or_closed(self):
        self.on()
        cid = self.case(device=self.file)
        self.make("case", cid)
        self.over(cid, 5000)
        self.d.work(self.now)
        self.d.save({"note": True})
        self.sim.change(1001, status="Closed", statusType="Closed")
        self.d.run()
        self.d.work(self.now + 1)
        self.assertEqual(self.sim.comments, [])

    def test_the_note_waits_for_zoho(self):
        self.on(note=True)
        cid = self.case(device=self.file)
        tid = self.make("case", cid)
        self.over(cid, 700)
        self.sim.wait = 60
        self.d.work(self.now)
        self.assertEqual((self.sim.comments, self.ticket(tid)["state"]), ([], "there"))
        self.sim.wait, self.d.rest = None, 0.0
        self.d.work(self.now + 61)
        self.d.work(self.now + 200)
        self.assertEqual(len(self.sim.comments), 1)


class Automatic(Desk):
    def setUp(self):
        super().setUp()
        self.file = self.device("File server", "192.0.2.21", location="Server room")

    def start(self, **more):
        self.on(auto=True, **more)
        self.d.set["auto_since"] = self.now - 7200         # it was turned on two hours ago

    def test_off_until_it_is_turned_on(self):
        self.on()
        self.case(device=self.file)
        self.d.work(self.now)
        self.assertEqual(self.sent(), [])
        self.d.save({"auto": True})
        self.d.work(self.now)
        self.assertEqual(self.sent(), [], "only what begins after that")
        self.d.save({"auto_wait": 20})
        self.assertGreater(self.d.set["auto_since"], self.now - 5)

    def test_one_ticket_for_one_incident(self):
        self.start(high="High")
        cid = self.case(device=self.file, ago=300)
        self.d.work(self.now)
        self.assertEqual(self.sent(), [], "not before it lasted long enough")
        self.d.work(self.now + 301)
        t, = self.sent()
        self.assertRegex(t["subject"], r"^File server does not answer \(Server room\) \[NM-")
        self.assertEqual((t["priority"], t["contact"]["email"]), ("High", "network@example.com"))
        self.sim.change(1001, status="Closed", statusType="Closed")
        self.d.run()
        self.d.work(self.now + 4000)
        self.assertEqual(len(self.sent()), 1, "also when somebody has closed it")
        x = self.d.search(None, state="all")["tickets"][0]
        self.assertEqual((x["auto"], x["who"], x["about"][0]["link"]), (True, "NetMedic", "#/incidents/%d" % cid))

    def test_a_ticket_by_hand_counts(self):
        self.start()
        self.make("case", self.case(device=self.file))
        self.d.work(self.now)
        self.assertEqual(len(self.sent()), 1)

    def test_over_before_it_was_sent(self):
        self.start()
        cid = self.case(device=self.file)
        self.sim.wait = 60
        self.d.work(self.now)
        self.over(cid)
        self.sim.wait, self.d.rest = None, 0.0
        self.d.work(self.now + 70)
        self.assertEqual((self.sent(), self.d.search(None, state="all")["tickets"][0]["state"]), ([], "dropped"))
        self.monitor.store.write(("UPDATE cases SET end = NULL", ()))          # the same incident goes on
        self.d.work(self.now + 90)
        self.assertEqual(len(self.sent()), 1)

    def test_what_is_left_out(self):
        kiosk = self.device("Kiosk", "192.0.2.90", location="Warehouse")
        self.device("Till", "192.0.2.91", location="Shop")
        self.start(skip_devices=[kiosk], skip_places=["shop"], skip_parts=["service:abc"])
        self.case("Kiosk", kiosk)
        self.case("Till", 3)
        self.case("Mail", root="service:abc", part="service")
        self.case("Planned", root="internet", part="internet", planned=1)
        self.case("Far away", root="internet", part="internet", site=4)
        self.d.work(self.now)
        self.assertEqual(self.sent(), [])
        self.d.save({"skip_devices": []})
        self.d.set["auto_since"] = self.now - 7200
        self.d.work(self.now)
        self.assertEqual(len(self.sent()), 1)

    def test_maintenance(self):
        self.start()
        self.case(device=self.file)
        self.monitor.alerts.maintenance = lambda key, now: {"name": "x"} if key == "device:%d" % self.file else None
        self.d.work(self.now)
        self.assertEqual(self.sent(), [])
        del self.monitor.alerts.maintenance
        self.sim.wait = 60
        self.d.work(self.now)
        self.sim.wait, self.d.rest = None, 0.0
        self.monitor.alerts.maintenance = lambda key, now: {"name": "x"}
        self.d.work(self.now + 61)
        self.assertEqual((self.sent(), self.d.search(None)["tickets"][0]["state"]), ([], "waiting"), "maintenance has begun in the meantime")
        del self.monitor.alerts.maintenance
        self.d.work(self.now + 400)
        self.assertEqual(len(self.sent()), 1)

    def test_failures_that_belong_together(self):
        app, far = self.device("Application server", "192.0.2.22", location="Server room"), self.device("Kiosk", "192.0.2.90", location="Warehouse")
        self.start()
        self.case(device=self.file, ago=700)
        self.case("Application server", app, ago=650)
        self.case("Kiosk", far, ago=640)
        self.d.work(self.now)
        self.assertEqual(sorted(re.sub(r" \[.*", "", t["subject"]) for t in self.sent()), ["File server does not answer, and 1 more (Server room)", "Kiosk does not answer (Warehouse)"])
        late = self.device("Storage", "192.0.2.23", location="Server room")
        self.case("Storage", late, ago=300)
        self.d.work(self.now + 310)
        self.assertEqual((len(self.sent()), len(self.sim.comments)), (2, 1))
        self.assertIn("Also affected:\n- Storage does not answer, since ", self.sim.comments[0][1]["content"])
        later = self.device("Camera", "192.0.2.24", location="Server room")
        self.case("Camera", later, ago=-1200)
        self.d.work(self.now + 2000)
        self.assertEqual(len(self.sent()), 3, "too late to belong to it")

    def test_a_widespread_outage(self):
        self.start(auto_group=0)
        for n in range(7):
            self.case("Device %d" % n, self.device("Device %d" % n, "192.0.2.%d" % (100 + n), location="Room %d" % n))
        self.d.work(self.now)
        t, = self.sent()
        self.assertRegex(t["subject"], r"^Widespread outage: Device 0 does not answer, and 6 more")
        self.assertIn("Device 6 does not answer.", t["description"])

    def test_not_too_many(self):
        self.start(auto_group=0, auto_many=2)
        for n in range(4):
            self.case("Device %d" % n, self.device("Device %d" % n, "192.0.2.%d" % (100 + n), location="Room %d" % n))
        self.d.work(self.now)
        self.d.work(self.now + 1)
        self.assertEqual(len(self.sent()), 2)
        self.assertEqual(sum(len(t["about"]) for t in self.d.search(None)["tickets"]), 4, "the rest is added to the newest one")

    def test_warnings(self):
        store = self.monitor.store
        for n, severity in enumerate(("problem", "attention")):
            store.write(("INSERT INTO warning (key, kind, severity, basis, title, text, link, first, last) VALUES (?, 'health', ?, 'read', ?, 'Look at it.', '#/warnings', ?, ?)", ("k%d" % n, severity, "Warning %d" % n, self.now - 700, self.now)))
        self.start()
        self.d.work(self.now)
        self.assertEqual(self.sent(), [])
        self.d.set["auto_least"] = "problem"
        self.d.work(self.now)
        self.assertEqual(len(self.sent()), 1)
        self.d.set["auto_least"] = "attention"
        self.d.work(self.now)
        self.assertEqual(len(self.sent()), 2)

    def test_problems_of_zabbix(self):
        z = self.links.services["zabbix"]
        z.set = dict(z.set, on=True, url="https://zabbix.example.com", token="test-token-zabbix-reader")
        self.links.db.link("zabbix", "10", self.file, self.links.born()[self.file], "address", self.now)
        put = lambda event, host, severity, name: self.links.db.write(("INSERT INTO problem (event, trigger, host, name, severity, start, data, seen) VALUES (?, '5', ?, ?, ?, ?, ?, ?)", (event, host, name, severity, self.now - 1100, json.dumps({"hosts": [{"id": host, "host": "h" + host, "name": "h" + host}]}), self.now)))
        put("77", "10", 4, "Unavailable by ICMP ping")
        put("78", "11", 4, "Disk is full")
        put("79", "11", 3, "High CPU utilization")
        cid = self.case(device=self.file)
        self.start(auto_zabbix=4, auto_group=0)
        self.d.work(self.now)
        self.d.work(self.now + 1)
        self.assertEqual(sorted(re.sub(r" \[.*", "", t["subject"]) for t in self.sent()), ["File server does not answer (Server room)", "h11: Disk is full"], "what NetMedic has seen too is one ticket")
        self.assertTrue(self.d.related("zabbix", "77", self.now)["tickets"])
        self.assertTrue(cid)


class Pages(Base):
    """Through the web server, with an account for each role."""

    @classmethod
    def setUpClass(cls):
        cls.sim = sim.Desk()
        cls.addClassCleanup(cls.sim.close)
        os.environ[desk.SERVER] = cls.sim.url
        cls.addClassCleanup(os.environ.pop, desk.SERVER, None)
        super().setUpClass()
        for name, role in (("Sam", "standard"), ("Toni", "technician")):
            assert cls.call("POST", "/api/accounts", {"name": name, "role": role, "password": name + " long password"}, cls.cookie)[0] == 200
        cls.sam, cls.toni = (cls.sign_in(n, n + " long password") for n in ("Sam", "Toni"))

    def ask(self, method, path, body=None, cookie=None, status=200):
        got, data, _ = self.call(method, path, body, cookie or self.cookie)
        self.assertEqual(got, status, (path, data))
        for secret in SECRETS:
            self.assertNotIn(secret.encode(), data)
        return json.loads(data)

    def test_from_the_settings_to_a_note(self):
        self.ask("GET", "/api/tickets", status=400)
        self.ask("POST", "/api/connections/desk", FORM, self.toni, 403)
        self.assertTrue(all(s["ok"] is not False for s in self.ask("POST", "/api/connections/desk/test", FORM)["steps"]))
        d = self.ask("POST", "/api/connections/desk", FORM)
        self.assertTrue(d["connected"])
        self.assertIn("Desk.tickets.CREATE", d["scopes"])
        self.assertIn("desk", self.ask("GET", "/api/session", cookie=self.toni)["widgets"])
        self.ask("POST", "/api/devices", {"name": "Till", "address": "192.0.2.5", "category": "other"})
        n = next(x["id"] for x in self.ask("GET", "/api/devices")["devices"] if x["name"] == "Till")
        about = "?kind=device&ref=%d" % n
        for path in ("", "/widget", "/draft" + about, "/about" + about):
            self.ask("GET", "/api/tickets" + path, cookie=self.sam, status=403)
        self.assertEqual(self.ask("GET", "/api/tickets/about" + about, cookie=self.toni)["may"], True)
        d = self.ask("GET", "/api/tickets/draft" + about, cookie=self.toni)
        body = {k: d[k] for k in ("kind", "ref", "mark", "subject", "text", "agent", "priority", "category", "email", "attach")}
        self.ask("POST", "/api/tickets", body, self.sam, 403)
        t = self.ask("POST", "/api/tickets", body, self.toni)["ticket"]
        self.assertEqual((t["number"], t["who"], t["devices"]), ("1001", "Toni", [[n, "Till"]]))
        path = "/api/tickets/%d" % t["id"]
        self.ask("POST", path, {"note": "Working on it"}, self.sam, 403)
        self.assertEqual(self.ask("POST", path, {"note": "Working on it"}, self.toni)["ticket"]["log"][0]["text"], "Working on it")
        self.assertEqual(self.ask("POST", path, {"look": True}, self.toni)["ticket"]["state_text"], "Open")
        for bad in ({"withdraw": True}, {"close": True}, {}, {"note": "a", "look": True}):
            self.ask("POST", path, bad, self.toni, 400)
        self.ask("DELETE", path, status=404)
        self.assertEqual(self.ask("GET", "/api/tickets?q=till&device=%d" % n, cookie=self.toni)["total"], 1)
        self.assertEqual(self.ask("GET", "/api/tickets/widget", cookie=self.toni)["open"], 1)
        self.ask("POST", "/api/tickets/link", {"kind": "device", "ref": str(n), "number": "1001"}, self.toni)
        self.ask("GET", "/api/tickets/draft?kind=run&ref=" + "0" * 16, cookie=self.toni, status=400)
        texts = json.dumps(self.ask("GET", "/api/access/log"))
        self.assertIn("Ticket created in Zoho Desk", texts)
        self.assertEqual(self.ask("GET", "/api/connections/desk/changes")["changes"][-1]["who"], "Toni")


if __name__ == "__main__":
    unittest.main()
