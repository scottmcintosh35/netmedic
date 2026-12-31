#!/usr/bin/env python3
"""Outages: one incident for one cause, a suspicion that never pretends to be certain, and nothing important that is kept back."""
import json
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netmedic import depends, incidents, localtime, outagebook, outages, settings, topology, web  # noqa: E402
from netmedic.core import UserError  # noqa: E402
from netmedic.permissions import Names, person  # noqa: E402
from test_monitor import BAD, GOOD, START, Base  # noqa: E402

ADA, SAM = person("ada", "technician"), person("sam", "standard")


class Net(Base):
    """fw - core - a (5 devices), b (3 devices). Only what "watch" names is tested by the monitoring."""
    watch = ("pc1", "pc2", "pc3", "pc4", "b1", "b2")
    extra = {}

    def setUp(self):
        super().setUp()
        self.set(monitor=True, monitor_parts=["devices"], **self.extra)
        self.clock, self.answer = START, {}
        for p in (mock.patch("time.time", lambda: self.clock), mock.patch.object(outages.devices, "look", self.look)):
            p.start()
            self.addCleanup(p.stop)
        self.app = web.App("a long password", self.dir)
        self.addCleanup(self.app.links.stop)
        self.addCleanup(self.app.look.close)
        self.m, self.d, store = self.app.monitor, {}, self.app.monitor.store
        self.made.append(self.m)
        self.addCleanup(self.close, self.m)
        kinds = dict({"fw": "firewall", "core": "switch", "a": "switch", "b": "switch"}, **{n: "workstation" for n in ("pc1", "pc2", "pc3", "pc4", "pc5", "b1", "b2", "b3")})
        for n, (name, category) in enumerate(kinds.items(), 1):
            cat = {"firewall": "router"}.get(category, category)
            self.d[name] = store.write(("INSERT INTO device (id, name, category, address, location, department, state, source, created, important, tell) VALUES (?, ?, ?, ?, ?, ?, 'known', 'hand', 1, ?, 1)",
                                        (n, name, cat, "192.0.2.%d" % n, "Hall" if name[0] in "pa" else "Cellar", "Sales" if name[0] == "p" else "", int(name in self.watch))))
        self.g = self.graph(kinds)
        self.app.depends.graph = self.g
        self.app.depends.due = 9e18
        with mock.patch.object(self.m, "_test"):
            self.m.sync(settings.current(), self.clock)
        self.m.side = mock.Mock(submit=lambda f, *a: f(*a))
        self.sent = []
        self.app.monitor.alerts.email.update(on=True, host="mail.example.com", sender="a@example.com", to=["it@example.com"])
        for t in self.m.targets.values():
            t.due = 9e18

    def key(self, name):
        return "device:%d" % self.d[name]

    def graph(self, kinds):
        g = depends.Graph()
        for n, k in kinds.items():
            g.node(self.key(n), n, k, location="Hall" if n[0] in "pa" else "Cellar", department="Sales" if n[0] == "p" else "")
        for x in "fw-core core-a core-b a-pc1 a-pc2 a-pc3 a-pc4 a-pc5 b-b1 b-b2 b-b3".split():
            a, b = x.split("-")
            g.link(self.key(a), self.key(b), "verified", [])
        return g.finish()

    def look(self, d, neighbours=None, pings=3):
        there = self.answer.get(d["name"], True)
        return there, "", None, d["address"]

    def run_for(self, minutes, down=()):
        """Test every part once a minute, and look at the whole six times in between."""
        for _ in range(minutes):
            for name in self.watch:
                t = self.m.targets[self.key(name)]
                self.m.finished(t, BAD if name in down else GOOD, self.clock, self.clock)
            for _ in range(6):
                self.clock += 10
                with self.m.lock:
                    self.m.mind.next = 0
                    self.m.mind.tick(settings.current(), self.clock)
                    self.m.alerts.tick(self.m, settings.current(), self.clock)

    def cases(self, cond="end IS NULL"):
        return self.m.store.all("SELECT c.*, o.* FROM cases c JOIN outage o ON o.cid = c.id WHERE %s ORDER BY c.id" % cond)

    def mails(self):
        return [(r["kind"], r["title"], json.loads(r["body"])["body"]) for r in self.m.store.all("SELECT * FROM message ORDER BY id")]

    def events(self, cid):
        return [(r["kind"], r["text"]) for r in self.m.store.all("SELECT * FROM case_event WHERE cid = ? ORDER BY time, id", cid)]


class Grouping(Net):
    def test_a_switch_that_nobody_watches(self):
        self.run_for(5)
        self.answer.update({n: False for n in ("a", "pc5")})
        self.run_for(6, ("pc1", "pc2", "pc3", "pc4"))
        c, = self.cases()
        self.assertEqual((c["suspect"], c["root_name"], c["confirmed"], c["severity"], c["total"]), (self.key("a"), "a", 1, "high", 5))
        self.assertGreaterEqual(c["confidence"], 90)
        (kind, title, body), = self.mails()
        self.assertEqual((kind, title), ("problem", "NetMedic: a does not answer"))
        self.assertIn("Also affected: pc2, pc3, pc4.", body)
        self.assertIn("Departments: Sales.", body)
        self.assertEqual(self.m.store.one("SELECT count(*) AS n FROM incident WHERE end IS NULL")["n"], 4, "each device keeps its own history")
        self.answer.clear()
        self.run_for(4)
        self.assertEqual(self.cases(), [])
        self.assertEqual([m[0] for m in self.mails()], ["problem", "recovered"])
        self.assertIn("Also over: pc2, pc3, pc4.", self.mails()[1][2])
        self.assertEqual([k for k, _ in self.events(c["cid"])].count("recovered"), 1)

    def test_only_a_suspicion(self):
        self.run_for(5)
        self.answer.update(a=None, pc5=None)
        self.run_for(6, ("pc1", "pc2", "pc3", "pc4"))
        c, = self.cases()
        self.assertEqual((c["root_name"], c["confirmed"]), ("a", 0))
        self.assertTrue(60 <= c["confidence"] <= 85, c["confidence"])
        title, body = self.mails()[0][1:]
        self.assertEqual(title, "NetMedic: Several parts behind a do not answer")
        self.assertIn("not confirmed", body)

    def test_a_switch_that_answers_is_not_the_cause(self):
        self.run_for(5)
        self.run_for(6, ("pc1", "pc2"))
        self.assertEqual(len(self.cases()), 2)
        self.assertEqual({c["root_name"] for c in self.cases()}, {"pc1", "pc2"})

    def test_others_behind_it_that_still_answer(self):
        self.answer.update(a=None)
        self.run_for(5)
        self.run_for(6, ("pc1", "pc2"))
        self.assertEqual(len(self.cases()), 2, "pc3 and pc4 answer, so the switch works")

    def test_what_has_nothing_to_do_with_it_is_told(self):
        self.run_for(5)
        self.answer.update(a=False, pc5=False)
        self.run_for(6, ("pc1", "pc2", "pc3", "pc4", "b1"))
        self.assertEqual({c["root_name"] for c in self.cases()}, {"a", "b1"})
        text = " ".join(m[1] + m[2] for m in self.mails())
        self.assertIn("a does not answer", text)
        self.assertIn("b1 does not answer", text)

    def test_two_switches_under_the_core(self):
        self.run_for(5)
        self.answer.update({n: False for n in ("core", "a", "b", "pc5", "b3")})
        self.run_for(6, self.watch)
        c, = self.cases()
        self.assertEqual((c["root_name"], c["severity"], c["total"]), ("core", "high", 10))

    def test_failures_far_apart_stay_apart(self):
        self.answer.update(a=None, pc5=None)
        self.run_for(5)
        self.run_for(30, ("pc1",))
        self.run_for(6, ("pc1", "pc2"))
        self.assertEqual(len(self.cases()), 2)

    def test_what_stays_down(self):
        self.run_for(5)
        self.answer.update(a=False, pc5=False)
        self.run_for(6, ("pc1", "pc2", "pc3", "pc4"))
        self.answer.clear()
        self.run_for(12, ("pc4",))
        c, = self.cases()
        self.assertEqual((c["name"], c["after"]), ("pc4", 1))
        self.assertEqual([m[1] for m in self.mails()], ["NetMedic: a does not answer", "NetMedic: pc4 does not answer, and 1 more"])
        self.assertIn("although a works again", self.events(c["cid"])[0][1])

    def test_turned_off(self):
        self.set(outage_detect=False)
        self.answer.update(a=False)
        self.run_for(5)
        self.run_for(6, ("pc1", "pc2"))
        self.assertEqual(len(self.cases()), 2)

    def test_every_message_if_somebody_wants_them(self):
        self.set(outage_suppress=False)
        self.answer.update(a=False, pc5=False)
        self.run_for(5)
        self.run_for(6, ("pc1", "pc2", "pc3", "pc4"))
        text = " ".join(m[2] for m in self.mails())
        self.assertEqual(self.m.store.one("SELECT count(*) AS n FROM incident WHERE alerted IS NOT NULL")["n"], 4, text)

    def test_maintenance(self):
        self.m.alerts.save_window({"name": "Work", "targets": [], "start": localtime.parts(self.clock - 60).strftime("%Y-%m-%dT%H:%M"), "minutes": 60, "repeat": "once"})
        self.answer.update(a=False, pc5=False)
        self.run_for(5)
        self.run_for(6, ("pc1", "pc2"))
        self.assertEqual(self.mails(), [])


class Watched(Net):
    watch = ("a", "pc1", "pc2", "b1")

    def test_a_watched_switch(self):
        self.run_for(5)
        self.answer.update(pc3=False, pc4=False, pc5=False)
        self.run_for(6, ("a", "pc1", "pc2"))
        c, = self.cases()
        self.assertEqual((c["name"], c["root_name"], c["confirmed"], c["total"]), ("a", "a", 1, 5))
        self.assertEqual([m[1] for m in self.mails()], ["NetMedic: a does not answer"])
        self.assertEqual({r["cause"] for r in self.m.store.all("SELECT cause FROM incident")}, {None, self.key("a")})

    def test_a_device_behind_it_is_noticed_first(self):
        self.run_for(5)
        self.run_for(1, ("pc1",))
        self.run_for(8, ("a", "pc1", "pc2"))
        self.assertEqual({c["root_name"] for c in self.cases()}, {"a"})
        self.assertIn("NetMedic: a does not answer", [m[1] for m in self.mails()])

    def test_a_restart_sends_nothing_twice(self):
        self.run_for(5)
        self.run_for(6, ("a", "pc1", "pc2"))
        self.app.depends.graph = None
        self.m.mind = outages.Outages(self.app)
        self.run_for(3, ("a", "pc1", "pc2"))
        self.assertEqual(len(self.mails()), 1)


class Second(Net):
    """a hangs on core and on b."""
    watch = ("a", "b", "core", "pc1")

    def graph(self, kinds):
        g = super().graph(kinds)
        g.link(self.key("a"), self.key("b"), "verified", [])
        g.link(self.key("fw"), self.key("b"), "verified", [])
        return g.finish()

    def test_one_way_is_left(self):
        self.run_for(5)
        self.run_for(6, ("core", "pc1"))
        self.assertEqual({c["root_name"] for c in self.cases()}, {"core", "pc1"})

    def test_both_ways_are_gone(self):
        self.run_for(5)
        self.run_for(4, ("core",))
        self.run_for(6, ("core", "b", "a", "pc1"))
        self.assertEqual({c["name"] for c in self.cases()}, {"core", "b"})
        self.assertEqual({p["name"] for p in self.m.store.parts(self.cases()[1]["cid"])}, {"b", "a", "pc1"})


class Power(Net):
    """pc5 is a UPS behind switch a, and feeds a and b."""
    watch = ("a", "b", "pc5", "pc1")

    def graph(self, kinds):
        g = super().graph(kinds)
        for sw in "ab":
            g.need(self.key(sw), self.key("pc5"), "power", "manual", [])
        return g

    def test_only_its_switch_has_failed(self):
        self.run_for(5)
        self.run_for(8, ("a", "pc5", "pc1"))
        c, = self.cases()
        self.assertEqual((c["root_name"], c["confirmed"]), ("a", 1))

    def test_the_ups_has_failed(self):
        self.run_for(5)
        self.run_for(8, ("a", "b", "pc5", "pc1"))
        c, = self.cases()
        self.assertEqual((c["root_name"], c["confirmed"]), ("pc5", 0))
        self.assertIn("is reached through a", c["data"])
        self.assertEqual(len(self.mails()), 1)
        self.run_for(20)
        self.assertEqual(self.cases(), [])

    def test_it_becomes_clear_later(self):
        self.run_for(5)
        self.run_for(3, ("a", "pc5", "pc1"))
        self.run_for(8, ("a", "b", "pc5", "pc1"))
        self.assertEqual({c["root_name"] for c in self.cases()}, {"pc5"})
        self.run_for(20, ("b",))                           # power is back, and one switch is not
        self.assertEqual([c["root_name"] for c in self.cases()], ["b"])


class Unstable(Net):
    watch = ("pc1",)

    def test_it_comes_and_goes(self):
        self.run_for(3)
        for _ in range(6):
            self.run_for(4, ("pc1",))
            self.run_for(4)
        self.assertLessEqual(len([m for m in self.mails() if m[0] == "problem"]), 4)
        n = len(self.mails())
        c = self.cases("1")[-1]
        self.assertGreaterEqual(c["flaps"], 4)
        self.assertIn("flapping", [k for k, _ in self.events(c["cid"])])
        self.run_for(15)
        self.assertEqual([m[0] for m in self.mails()[n:]], ["recovered"])


class Escalation(Net):
    watch = ("pc1", "a")
    extra = {"escalate_after": 10, "escalate_to": ["boss@example.com"], "escalate_again": 30, "escalate_least": "high"}

    def test_nobody_reacts(self):
        self.run_for(5)
        self.run_for(45, ("a", "pc1"))
        rows = self.m.store.all("SELECT * FROM message WHERE kind = 'escalation' ORDER BY id")
        self.assertEqual([json.loads(r["body"]).get("to") for r in rows], [["boss@example.com"], None])
        self.assertIn("Nobody has reacted: a does not answer", rows[0]["title"])

    def test_somebody_has_reacted(self):
        self.run_for(5)
        self.run_for(6, ("a", "pc1"))
        incidents.change(self.m.store, self.cases()[0]["cid"], "ada", {"acknowledge": True}, self.clock)
        self.run_for(40, ("a", "pc1"))
        self.assertEqual(self.m.store.all("SELECT * FROM message WHERE kind = 'escalation'"), [])

    def test_it_is_not_bad_enough(self):
        self.run_for(5)
        self.run_for(40, ("pc1",))
        self.assertEqual(self.m.store.all("SELECT * FROM message WHERE kind = 'escalation'"), [])


class Book(Net):
    """What people do about an outage, and how it is shown."""

    def setUp(self):
        super().setUp()
        self.run_for(5)
        self.answer.update({n: False for n in ("a", "pc5")})
        self.run_for(6, ("pc1", "pc2", "pc3", "pc4"))
        self.down = ("pc1", "pc2", "pc3", "pc4")
        self.names, self.cid = Names({0: "Here"}), self.cases()[0]["id"]

    def act(self, cid=None, who=ADA, **body):
        outagebook.act(self.app, cid or self.cid, who, body, self.clock)

    def one(self, cid=None, who=ADA):
        return json.loads(json.dumps(outagebook.detail(self.app, who, incidents.load(self.m.store, cid or self.cid, self.names, who is ADA, self.clock), self.clock)))

    def list(self, **f):
        return outagebook.overview(self.app, ADA, self.names, f, 0, self.clock)

    def test_the_page_of_one(self):
        d = self.one()
        x = d["outage"]
        self.assertEqual((d["title"], x["root_name"], x["confirmed"], x["total"], x["places"], x["departments"], x["severity"]), ("a does not answer", "a", True, 5, ["Hall"], ["Sales"], "high"))
        self.app.depends.graph = None          # as after a start, before anything else has asked for it
        with mock.patch.object(depends, "build", return_value=self.g):
            self.assertEqual(self.one()["outage"]["tree"]["up"], x["tree"]["up"])
        self.assertEqual([u["name"] for u in x["tree"]["up"]], ["fw", "core"])
        self.assertEqual((x["tree"]["down"]["state"], [(k["name"], k["state"]) for k in x["tree"]["down"]["children"]]), ("cause", [("pc%d" % n, "silent" if n < 5 else "expected") for n in (1, 2, 3, 4, 5)]))
        self.assertEqual(x["course"][0]["kind"], "began")
        self.assertEqual([e["time"] for e in x["course"]], sorted(e["time"] for e in x["course"]))
        self.assertTrue(x["reasons"] and x["steps"])
        self.assertEqual(x["address"], "192.0.2.%d" % self.d["a"], "the guided test needs it")

    def test_what_was_confirmed_stays_confirmed_when_it_comes_back(self):
        self.answer.clear()
        self.run_for(1, self.down)
        self.clock += 60
        self.run_for(1, self.down)
        x = self.one()["outage"]
        self.assertEqual((x["confirmed"], self.one()["title"]), (True, "a does not answer"))
        self.assertIn("a itself answers again by now.", [r["text"] for r in x["reasons"]])
        self.run_for(5)
        self.assertEqual((self.one()["state"], self.one()["title"], self.one()["outage"]["confirmed"]), ("recovered", "a does not answer", True))

    def test_who_may_only_read_sees_the_plain_facts(self):
        self.assertNotIn("outage", self.one(who=SAM))

    def test_a_person_takes_it(self):
        self.assertRaises(UserError, self.act, assign="nobody we know")
        self.act(assign="ada")
        self.act(severity="critical")
        self.act(acknowledge=True)
        self.act(note="The cable is loose")
        self.run_for(2, self.down)
        x = self.one()["outage"]
        self.assertEqual((x["assignee"], x["severity"], x["severity_by"]), ("ada", "critical", "ada"), "what somebody has decided stays")
        self.assertEqual([e["kind"] for e in x["course"] if e["who"] == "ada"], ["assigned", "severity", "acknowledged", "note"])
        self.act(assign=None)
        self.assertIsNone(self.one()["outage"]["assignee"])
        for bad in ({"severity": "huge"}, {"assign": "ada", "severity": "low"}, {"x": 1}, {"reopen": True}, {"apart": []}, {"apart": ["device:99"]}, {"into": self.cid}, {"into": 999}, {"into": True}):
            self.assertRaises(UserError, self.act, **bad)

    def test_solved_and_opened_again(self):
        self.answer.clear()
        self.run_for(5)
        self.act(resolution="New power supply")
        self.assertEqual(self.one()["state"], "resolved")
        self.act(reopen=True)
        d = self.one()
        self.assertEqual((d["state"], d["resolution"]), ("recovered", None))
        self.assertIn("New power supply", d["note_list"][-1]["text"])
        self.assertIn("reopened", [e["kind"] for e in d["outage"]["course"]])
        self.assertIn("recovered", [e["kind"] for e in d["outage"]["course"]])

    def test_taken_apart_and_put_together_by_hand(self):
        self.act(apart=[self.key("pc4")])
        self.run_for(5, self.down)
        cases = self.cases()
        self.assertEqual(len(cases), 2, "nothing puts it back by itself")
        other = next(c["id"] for c in cases if c["cid"] != self.cid)
        self.assertEqual([p["name"] for p in self.one(other)["affected"]], ["pc4"])
        self.assertIn({"id": other, "title": self.one(other)["title"]}, self.one()["outage"]["open"])
        self.act(other, into=self.cid)
        self.run_for(5, self.down)
        self.assertEqual([c["cid"] for c in self.cases()], [self.cid])
        self.assertIn("by hand by ada", " ".join(t for _, t in self.events(self.cid)))

    def test_the_overview(self):
        d = self.list()
        self.assertEqual((d["total"], d["sum"]["active"], d["sum"]["affected"], d["sum"]["places"], d["locations"], d["departments"]), (1, 1, 5, 1, ["Hall"], ["Sales"]))
        r, = d["rows"]
        self.assertEqual((r["title"], r["cause"], r["confirmed"], r["severity"], r["places"]), ("a does not answer", "a", True, "high", ["Hall"]))
        found = lambda **f: self.list(**f)["total"]
        self.assertEqual([found(q="pc2"), found(q="nothing"), found(location="Hall"), found(location="Cellar"), found(department="Sales"), found(severity="high"), found(severity="low"), found(assignee="-"), found(assignee="ada"), found(category="switch"), found(category="phone"), found(view="recent")], [1, 0, 1, 0, 1, 1, 0, 1, 0, 1, 0, 0])
        self.assertEqual((found(q="#%d" % self.cid), found(q="%"), found(start=int(self.clock) - 9), found(end=1)), (1, 0, 1, 0))
        for k in outagebook.SORTS:
            self.assertEqual((found(sort=k), found(sort="-" + k)), (1, 1))
        for bad in ({"sort": "1; DROP"}, {"view": "x"}, {"severity": "x"}):
            self.assertRaises(UserError, self.list, **bad)
        self.answer.clear()
        self.run_for(5)
        d = self.list(view="recent")
        self.assertEqual((d["total"], d["sum"]["active"], d["sum"]["recent"]), (1, 0, 1))
        self.assertGreater(d["sum"]["recover"], 60)
        self.assertGreater(d["sum"]["detect"], 0)

    def test_the_report_and_the_file(self):
        paper = outagebook.report(self.one(), self.app, self.clock)
        self.assertEqual([p["title"] for p in paper], ["Confirmed cause", "Reasons", "What depends on it", "Course"])
        _, rows = outagebook.rows(self.app, self.names, {}, self.clock)
        self.assertIn("a does not answer", outagebook.export(rows, self.clock))

    def test_what_changed_before(self):
        self.app.trail.add(self.clock - 1200, "firmware", "Firmware", "1", "2", "snmp", self.d["a"])
        self.app.trail.add(self.clock - 1200, "place", "Location", "x", "y", "list", self.d["b1"])
        d = outagebook.changes(self.app, self.cid, 3600, self.clock)
        self.assertEqual([(r["part"], r["relation"]) for r in d["rows"]], [("Firmware", "The suspected cause itself"), ("Location", "Somewhere else")])
        self.assertEqual(outagebook.changes(self.app, self.cid, 60, self.clock)["total"], 0)
        self.assertEqual([e["text"] for e in self.one()["outage"]["course"] if e["kind"] == "change"], ["a: Firmware: 2, before: 1 (SNMP)"])

    def test_the_map_knows_what_is_lost(self):
        suspect, lost, _ = outagebook.touched(self.app, {"id": self.cid})
        self.assertEqual((suspect, len(lost)), (self.key("a"), 6))
        c, = topology.build(self.app, person("ada", "administrator"), self.clock)["incidents"]
        self.assertEqual((c["suspect"], c["title"], self.key("pc5") in c["nodes"]), (self.key("a"), "a does not answer", True))


if __name__ == "__main__":
    unittest.main()
