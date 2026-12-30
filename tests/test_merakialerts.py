#!/usr/bin/env python3
"""Alerts of Cisco Meraki: texts without markup, which are open, and what people decide about them. Everything is simulated."""
import copy
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netmedic import merakiroutes, tickettext  # noqa: E402
from netmedic.core import UserError  # noqa: E402
from netmedic.merakitext import approved, described, plain  # noqa: E402
from netmedic.permissions import STANDARD, person  # noqa: E402
from sim_meraki import SW1, SW3, iso  # noqa: E402
from test_merakilink import Office  # noqa: E402
from test_virtpages import Call, Forbidden  # noqa: E402
from test_virtwatch import ADMIN  # noqa: E402

DOC = "https://documentation.meraki.com/MS/Port?a=1"


class Texts(unittest.TestCase):
    def test_a_link_to_the_documentation(self):
        s, links = plain('Native VLAN mismatch detected. <a href="https://documentation.meraki.com/MS/Port?a=1&amp;b=2" target="_blank">How to resolve this error</a>')
        self.assertEqual((s, links), ("Native VLAN mismatch detected.", [{"url": DOC + "&b=2", "text": "How to resolve this error"}]))

    def test_only_documentation_becomes_a_link(self):
        for url in ("javascript:alert(1)", "http://documentation.meraki.com/x", "https://documentation.meraki.com.example.net/x", "https://documentation.meraki.com@example.net/", "https://example.net/", "//documentation.meraki.com/x", "data:text/html,x", "https://documentation.meraki.com:8443/x", 'https://documentation.meraki.com/"onclick="x', "https://documentation.meraki.com/a b", "https://[bad", ""):
            self.assertEqual(approved(url), "", url)
            self.assertEqual(plain('<a href="%s">Read this</a>' % url.replace('"', "&quot;"))[1], [], url)
        self.assertEqual(approved(DOC), DOC)

    def test_nothing_of_the_markup_is_left(self):
        for raw, want in (("<script>alert(1)</script>Port down", "Port down"), ("<style>b{}</style><b>Port</b> down", "Port down"), ("Port <img src=x onerror=alert(1)>down", "Port down"), ("Port down<b", "Port down"), ("Port down <a href='x", "Port down"), ("&lt;b&gt;Port&lt;/b&gt; down", "Port down"), ("&amp;lt;script&amp;gt;bad()&amp;lt;/script&amp;gt;Port down", "Port down"),
                          ("Port&nbsp;1 &amp; 2", "Port 1 & 2"), ("loss > 5 % and delay < 3 ms", "loss > 5 % and delay < 3 ms"), ("<p>One</p><p>Two</p>", "One. Two"), ("<ul><li>One.</li><li>Two.</li></ul>", "One. Two."), ("Port\u202e down\x00", "Port down"), (None, ""), ("<!-- secret -->Port down", "Port down"), ("<![CDATA[x", ""), ("<<b>b>Port", None)):
            s = plain(raw)[0]
            if want is not None:
                self.assertEqual(s, want, raw)
            self.assertNotRegex(s, r"<[a-zA-Z/!]", raw)
        self.assertLessEqual(len(plain("word " * 900)[0]), 601)

    def test_a_title_is_not_said_twice(self):
        self.assertEqual(described("VLAN mismatch", "VLAN mismatch")[:2], ("VLAN mismatch", ""))
        self.assertEqual(described("VLAN mismatch", "<b>VLAN mismatch</b>: the ports differ.")[:2], ("VLAN mismatch", "The ports differ."))
        self.assertEqual(described("Down", "The port is down. The port is down.")[1], "The port is down.")
        self.assertEqual(described("Port", "Ports differ")[1], "Ports differ")


class Alerts(Office):
    def setUp(self):
        super().setUp()
        self.first = self.g.alerts[0]
        self.first["description"] = 'VLAN mismatch. The ports differ. <a href="%s">How to resolve this error</a>' % DOC

    def call(self, path, who=ADMIN, body=None, method="POST", **query):
        c = Call(self.app, who, path, query, body, self.clock)
        if body is not None:
            c.method = method
        return merakiroutes._meraki(c, path)

    def rows(self, state="all", **q):
        return self.call("/alerts", state=state, **q)["rows"]

    def more(self, ref, **o):
        a = dict(copy.deepcopy(self.first), id=ref, **o)
        self.g.alerts.append(a)
        return a

    def again(self, minutes=6, *jobs):
        self.clock += minutes * 60
        for j in jobs:
            self.x.db.write(("UPDATE job SET tried = 0, worked = worked - 90000 WHERE name = ?", (j,)))
        self.go()

    def test_shown_without_markup_everywhere(self):
        self.go()
        for d in (self.call("/alerts"), self.call(""), self.call("/devices/%d" % self.x.db.by_ref("dev")[SW3]["id"])):
            self.assertNotIn("<a", repr(d))
            self.assertIn(DOC, repr(d))
        a = self.rows()[0]
        self.assertEqual((a["name"], a["text"], a["devices"][0]["port"], a["state"]), ("VLAN mismatch", "The ports differ.", "9", "active"))

    def test_over_only_when_meraki_says_so(self):
        began = self.clock - 200 * 86400
        self.first["startedAt"] = iso(began)
        self.go()
        a = self.rows()[0]
        self.assertTrue(a["old"])
        self.assertEqual(a["state"], "active")
        self.assertAlmostEqual(a["start"], began, delta=2)
        self.g.alerts = []
        self.again()
        a = self.rows()[0]
        self.assertEqual((a["state"], a["ended"]), ("resolved", "Not reported any more"))
        self.assertEqual(self.call("/alerts")["rows"], [])
        self.clock += 31 * 86400
        self.assertEqual(self.rows()[0]["state"], "historical")

    def test_an_alert_about_something_offline_is_not_over(self):
        self.go()
        self.g.devices[SW3]["status"] = "offline"
        self.g.alerts = []
        self.again()
        self.assertEqual(next(a for a in self.rows() if a["source"] == "meraki")["state"], "active")

    def test_a_failed_question_ends_nothing(self):
        self.go()
        self.g.alerts, self.g.broken = [], {"/assurance/alerts": 500}
        self.again()
        self.assertEqual(self.rows()[0]["state"], "active")

    def test_history_is_read(self):
        self.more("5002", resolvedAt=iso(self.clock - 86400), startedAt=iso(self.clock - 2 * 86400))
        self.more("5003", dismissedAt=iso(self.clock - 86400), startedAt=iso(self.clock - 2 * 86400))
        self.go()
        got = {a["ended"] for a in self.rows()}
        self.assertEqual(got, {"", "Resolved", "Dismissed in Cisco Meraki"})
        d = self.call("/alerts", state="todo")
        self.assertEqual((d["counts"]["all"], d["counts"]["active"], d["counts"]["resolved"], d["counts"]["historical"]), (3, 1, 1, 1))
        self.assertEqual(d["rows"][0]["times"], 3)

    def test_the_same_alert_twice_is_shown_once_in_the_overview(self):
        self.more("5002")
        self.go()
        self.assertEqual(len([a for a in self.call("")["alerts"] if a["name"] == "VLAN mismatch"]), 1)

    def test_acknowledge_and_take_back(self):
        self.go()
        key = self.rows()[0]["id"]
        d = self.call("/alerts/%d/ack" % key, body={"text": "Known, waits for a part"})
        self.assertEqual((d["state"], d["who"], d["note"]), ("acknowledged", ADMIN["name"], "Known, waits for a part"))
        self.assertEqual(self.call("/alerts")["total"], 0)
        self.again()
        self.assertEqual(self.rows("acknowledged")[0]["id"], key)
        self.call("/alerts/%d/unack" % key, body={})
        self.assertEqual(self.rows("active")[0]["id"], key)
        self.assertEqual(len(self.call("/alerts/%d" % key)["history"]), 2)

    def test_suppressed_for_a_time(self):
        self.go()
        key = self.rows()[0]["id"]
        for until in (None, True, self.clock - 5, self.clock + 400 * 86400, "tomorrow"):
            self.assertRaises(UserError, self.call, "/alerts/%d/suppress" % key, body={"until": until})
        self.call("/alerts/%d/suppress" % key, body={"until": self.clock + 3600, "text": "Rebuilding"})
        self.assertEqual(self.rows()[0]["state"], "suppressed")
        self.g.alerts[0]["id"] = "6001"                  # the same cause with a new number stays suppressed
        self.again()
        self.assertEqual(self.rows("active"), [])
        self.clock += 3700
        self.assertEqual(len(self.rows("active")), 1)

    def test_notes_and_who_may(self):
        self.go()
        key, viewer = self.rows()[0]["id"], person("Viewer", STANDARD)
        self.call("/alerts/%d/note" % key, body={"text": "Called the electrician"})
        self.assertEqual(self.call("/alerts/%d" % key)["history"][0]["text"], "Called the electrician")
        self.assertRaises(UserError, self.call, "/alerts/%d/note" % key, body={"text": " "})
        self.assertRaises(UserError, self.call, "/alerts/%d/remove" % key, body={})
        self.assertRaises(UserError, self.call, "/alerts/999/ack", body={})
        self.assertRaises(Forbidden, self.call, "/alerts/%d/ack" % key, who=viewer, body={})

    def test_maintenance(self):
        self.go()
        dev = self.x.db.by_ref("dev")[SW3]["id"]
        self.app.monitor.alerts.maintenance = lambda key, now: {"until": now + 60} if key == "mdevice:%d" % dev else None
        self.assertEqual(self.rows()[0]["state"], "maintenance")

    def test_filters(self):
        self.more("5002", severity="critical", categoryType="device_health", title="Fan failure", type="fan", scope={"devices": [{"serial": SW1, "name": "Core"}]})
        self.go()
        n = lambda **q: sorted(a["name"] for a in self.rows(**q))          # noqa: E731
        self.assertEqual(n(severity="problem"), ["Fan failure"])
        self.assertEqual(n(category="connectivity"), ["VLAN mismatch"])
        self.assertEqual(n(q="core"), ["Fan failure"])
        self.assertEqual(n(device=str(self.x.db.by_ref("dev")[SW1]["id"])), ["Fan failure"])
        self.assertEqual(n(net="N_2"), [])
        self.assertEqual(len(n(days="1")), 2)
        self.assertRaises(UserError, self.rows, "everything")
        self.assertRaises(UserError, self.rows, days="x")
        self.assertEqual(self.rows()[0]["name"], "Fan failure")

    def test_a_ticket_says_what_the_alert_says(self):
        self.go()
        f = tickettext.facts(self.app.links, "warning", str(tickettext.CLOUD + self.rows()[0]["id"]), self.clock)
        self.assertEqual((f["title"], f["meaning"], f["end"]), ("VLAN mismatch", "The ports differ.", None))
        self.assertIn("Documentation: " + DOC, f["found"])
        self.assertRaises(UserError, tickettext.facts, self.app.links, "warning", str(tickettext.CLOUD + 999), self.clock)


if __name__ == "__main__":
    unittest.main()
