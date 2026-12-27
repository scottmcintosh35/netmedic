#!/usr/bin/env python3
"""The status page for everybody, and what is known before somebody runs a test. Against a running server, and its rules one by one."""
import json
import os
import sqlite3
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netmedic import known, statuspage, workflows  # noqa: E402
from test_signin import Helpers  # noqa: E402

ADDRESS, DEVICE, INCIDENT = "192.0.2.77", "Core switch", 4711


class Pages(Helpers):
    """One server with a device that failed for an hour yesterday, one open incident here, and one at another location."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        now, db = time.time(), sqlite3.connect(os.path.join(cls.dir, "monitor.db"), timeout=10)
        with db:
            db.execute("INSERT INTO site (id, name, key, created, department) VALUES (1, 'Berlin', 'aa', ?, 'Sales')", (now,))
            db.execute("INSERT INTO device (id, name, category, address, mac, location, department, state, source, created, important) VALUES (1, ?, 'switch', ?, '00:00:5e:00:53:01', 'Cellar', 'IT', 'known', 'hand', ?, 1)", (DEVICE, ADDRESS, now - 9e6))
            db.execute("INSERT INTO device (id, name, category, address, mac, location, department, state, source, created) VALUES (2, 'Copier', 'printer', '192.0.2.78', '00:00:5e:00:53:02', 'Hall', 'IT', 'known', 'hand', ?)", (now - 9e6,))
            db.execute("INSERT INTO target (id, key, name, kind, created) VALUES (901, 'device:1', ?, 'device', ?)", (DEVICE, now - 9e6))
            db.execute("INSERT INTO span (target, planned, start, end) VALUES (901, 0, ?, ?)", (now - 5 * 86400, now))
            db.execute("INSERT INTO cases (id, site, root, name, part, start, end) VALUES (4710, 0, 'device:1', ?, 'device', ?, ?)", (DEVICE, now - 90000, now - 86400))
            db.execute("INSERT INTO incident (target, kind, start, end, seen, planned, detail, cid) VALUES (901, 'down', ?, ?, 0, 0, 'no answer from 192.0.2.77', 4710)", (now - 90000, now - 86400))
            db.execute("INSERT INTO cases (id, site, root, name, part, start) VALUES (?, 0, 'device:2', 'Copier', 'device', ?)", (INCIDENT, now - 1200))
            db.execute("INSERT INTO cases (id, site, root, name, part, start) VALUES (4712, 1, 'internet', 'Internet', 'internet', ?)", (now - 600,))
        db.close()

    def tearDown(self):
        d = self.ok("GET", "/api/page")
        for a in d["news"] + d["over"]:
            self.call("DELETE", "/api/page/news/%d" % a["id"], None, self.cookie)
        for o in d["offers"]:
            self.call("DELETE", "/api/page/offers/%d" % o["id"], None, self.cookie)
        self.ok("POST", "/api/page", {"audience": "private", "title": "Service status", "intro": ""})

    def offer(self, name, **more):
        return next(o["id"] for o in self.ok("POST", "/api/page/offers", dict({"name": name}, **more))["offers"] if o["name"] == name)

    def post(self, **more):
        before = {a["id"] for a in self.ok("GET", "/api/page")["news"]}
        return next(a["id"] for a in self.ok("POST", "/api/page/news", dict({"title": "Something is wrong"}, **more))["news"] if a["id"] not in before)

    def state(self, name):
        return next(o["state"] for o in self.ok("GET", "/api/page")["offers"] if o["name"] == name)

    def stranger(self):
        status, data, _ = self.call("GET", "/api/public/status")
        return status, json.loads(data)


class Status(Pages):
    def test_private_until_somebody_opens_it(self):
        self.add("Sam")
        sam = self.enter("Sam")
        self.assertEqual(self.stranger()[0], 401)
        self.assertIn("not open", self.refused("GET", "/api/public/status", None, sam, 403))
        self.assertFalse(self.ok("GET", "/api/session", cookie=sam)["status"])
        self.assertTrue(self.ok("GET", "/api/session")["status"], "an administrator sees it before the others")
        self.ok("POST", "/api/page", {"audience": "people"})
        self.assertEqual((self.stranger()[0], self.ok("GET", "/api/public/status", cookie=sam)["signed"]), (401, True))
        self.ok("POST", "/api/page", {"audience": "everyone"})
        status, d = self.stranger()
        self.assertEqual((status, d["signed"], self.call("GET", "/status")[0]), (200, False, 200))
        self.assertEqual(self.call("GET", "/api/page")[0], 401, "only the page itself is open")

    def test_strangers_learn_nothing_about_the_network(self):
        key = self.offer("Office network", parts=["device:1", "gateway"], text="Everything in the office")
        self.post(title="The office network is slow", offers=[key], incident=INCIDENT, text="We are working on it.")
        self.ok("POST", "/api/page", {"audience": "everyone"})
        status, d = self.stranger()
        text = json.dumps(d)
        for secret in (ADDRESS, DEVICE, "device:", "gateway", "administrator", str(INCIDENT), "4710", "#/incidents", "no answer", "Copier", "parts", '"who"', "netmedic-", self.ok("GET", "/api/session")["host"]):
            self.assertNotIn(secret, text)
        o = d["offers"][0]
        self.assertEqual(set(o), {"id", "name", "text", "icon", "state", "uptime", "days"})
        self.assertEqual([(r["offers"], r["whole"], round(r["end"] - r["start"])) for r in d["past"]], [(["Office network"], False, 3600)], "what failed, in the words of the page")
        self.assertTrue(98 < o["uptime"] < 100, o["uptime"])
        self.assertEqual(len(o["days"]), 30)
        self.assertIsNone(o["days"][0][1], "before it was watched, nothing is known")
        self.ok("POST", "/api/page", {"uptime": False, "history": False, "planned": False})
        d = self.stranger()[1]
        self.assertEqual((d["past"], d["planned"], d["offers"][0]["uptime"], d["offers"][0]["days"]), ([], [], None, []))
        link = self.ok("GET", "/api/public/status")["news"][0]["link"]
        self.assertEqual(link, "#/incidents/%d" % INCIDENT, "who may see incidents gets the way to it")

    def test_who_may_change_it(self):
        self.add("Tina", "technician")
        tina = self.enter("Tina")
        for method, path, body in (("GET", "/api/page", None), ("POST", "/api/page", {"audience": "everyone"}), ("POST", "/api/page/offers", {"name": "X"}), ("POST", "/api/page/news", {"title": "X"}), ("DELETE", "/api/page/news/1", None)):
            self.refused(method, path, body, tina, 403)
        role = next(r["id"] for r in self.ok("POST", "/api/access/roles", {"name": "Press office", "can": ["status page"]})["roles"] if r.get("label", r.get("name")) == "Press office")
        self.addCleanup(self.call, "DELETE", "/api/access/roles/" + role, None, self.cookie)
        self.add("Pia", role)
        pia = self.enter("Pia")
        self.ok("POST", "/api/page/news", {"title": "Everything is fine", "kind": "information"}, pia)
        self.assertEqual([a["who"] for a in self.ok("GET", "/api/page", cookie=pia)["news"]], ["Pia"])
        self.assertTrue([e for e in self.log(name="Pia") if "announcement" in e["text"]], "it is in the access log")

    def test_no_internal_address_gets_on_the_page(self):
        for path, body in (("/api/page/offers", {"name": "Server 10.1.2.3"}), ("/api/page/offers", {"name": "Files", "text": "on 192.168.1.5:445"}), ("/api/page/news", {"title": "Down", "text": "172.16.0.9 does not answer"}), ("/api/page", {"intro": "Call 10.0.0.1"})):
            self.assertIn("internal network", self.refused("POST", path, body))
        key = self.post(title="Version 1.2.3.4 is out")                                    # not an internal address, and it may be a version
        self.assertIn("internal network", self.refused("POST", "/api/page/news/%d/update" % key, {"text": "10.1.2.3 is back"}))

    def test_requests_that_make_no_sense(self):
        now = time.time()
        for body in ({}, {"name": ""}, {"name": "x" * 61}, {"name": "X", "icon": "skull"}, {"name": "X", "parts": ["device:999"]}, {"name": "X", "parts": "gateway"}, {"name": "X", "state": "fine"}, {"name": "X", "state": "major", "hours": 9999}, {"name": "X", "more": 1}):
            self.refused("POST", "/api/page/offers", body)
        for body in ({}, {"title": "X", "kind": "joke"}, {"title": "X", "offers": [99]}, {"title": "X", "start": "now"}, {"title": "X", "start": now, "end": now - 5}, {"title": "X", "kind": "maintenance", "start": now}, {"title": "X", "incident": 99999}, {"title": "X", "impact": "bad"}, {"title": "X", "who": "Ada"}):
            self.refused("POST", "/api/page/news", body)
        for body in ({"audience": "all"}, {"title": ""}, {"days": 5}, {"uptime": 1}, {"x": 1}):
            self.refused("POST", "/api/page", body)
        self.refused("POST", "/api/page/offers/999", {"name": "X"})
        self.refused("POST", "/api/page/news/999/update", {"text": "X", "done": False})
        self.refused("POST", "/api/page/offers/order", {"ids": [1, 2]})
        for method, path in (("POST", "/api/page/x"), ("GET", "/api/page/offers"), ("DELETE", "/api/page/offers"), ("DELETE", "/api/page")):
            self.refused(method, path, {} if method == "POST" else None, code=404)

    def test_announcements_change_what_a_service_shows(self):
        now, mail = time.time(), self.offer("Email", icon="mail")
        self.assertEqual(self.state("Email"), "unknown", "nothing is watched for it")
        key = self.post(offers=[mail], impact="slow")
        self.assertEqual(self.state("Email"), "slow")
        worse = self.post(offers=[mail], impact="major")
        self.assertEqual(self.state("Email"), "major", "the worse one counts")
        self.ok("POST", "/api/page/news/%d/update" % worse, {"text": "It works again.", "done": True})
        d = self.ok("GET", "/api/page")
        self.assertEqual((self.state("Email"), [a["updates"][0]["text"] for a in d["over"] if a["id"] == worse]), ("slow", ["It works again."]))
        self.ok("DELETE", "/api/page/news/%d" % key)
        self.post(kind="maintenance", offers=[mail], start=now - 60, end=now + 600)
        self.assertEqual(self.state("Email"), "maintenance")
        self.ok("POST", "/api/page/offers/%d" % mail, {"state": "operational", "hours": 1})
        self.assertEqual(self.state("Email"), "operational", "set by hand")
        self.ok("DELETE", "/api/page/offers/%d" % mail)
        self.assertEqual({len(a["offers"]) for a in self.ok("GET", "/api/page")["news"]}, {0}, "a service that is gone is in no announcement")

    def test_the_order_and_the_suggestions(self):
        a, b, c = (self.offer(n) for n in ("One", "Two", "Three"))
        self.assertEqual([o["id"] for o in self.ok("POST", "/api/page/offers/order", {"ids": [c, a, b]})["offers"]], [c, a, b])
        self.assertIn("already", self.refused("POST", "/api/page/offers", {"name": "one"}))
        d = self.ok("GET", "/api/page")
        self.assertIn("Internet", [s["name"] for s in d["suggested"]])
        for s in d["suggested"]:
            self.ok("POST", "/api/page/offers", s)
        self.assertEqual(self.ok("GET", "/api/page")["suggested"], [], "what is there is not suggested again")


class Rules(unittest.TestCase):
    def test_the_state_of_a_service(self):
        offer = lambda parts, **more: dict({"id": 1, "parts": json.dumps(parts), "state": "", "state_until": None, "slow": 1}, **more)
        live = {"a": "ok", "b": "ok", "down": "down", "down2": "down", "slow": "slow", "off": "maintenance", "?": "unknown"}
        for parts, want in ((["a", "b"], "operational"), (["a", "down"], "partial"), (["down", "down2"], "major"), (["down"], "major"), (["a", "slow"], "slow"), (["slow", "down"], "partial"), (["off"], "maintenance"), (["off", "a"], "operational"),
                            (["?"], "unknown"), ([], "unknown"), (["gone"], "unknown"), (["?", "a"], "operational"), (["?", "down"], "partial"), (["off", "down"], "partial")):
            self.assertEqual(statuspage._state(offer(parts), live, [], 100), want, parts)
        self.assertEqual(statuspage._state(offer(["slow"], slow=0), live, [], 100), "operational")
        self.assertEqual(statuspage._state(offer(["down"], state="operational", state_until=200), live, [], 100), "operational")
        self.assertEqual(statuspage._state(offer(["down"], state="operational", state_until=99), live, [], 100), "major", "what was set by hand ends by itself")
        news = [{"kind": "incident", "impact": "major", "ids": [1], "start": 200, "end": None}, {"kind": "maintenance", "impact": "", "ids": [2], "start": 0, "end": 500}]
        self.assertEqual(statuspage._state(offer(["a"]), live, news, 100), "operational", "not yet, and another service")

    def test_which_problem_an_incident_can_explain(self):
        services = {"m": {"id": "m", "name": "Company Email", "category": "Work", "icon": "mail", "type": "website"}, "w": {"id": "w", "name": "Intranet", "category": "Web", "icon": "globe", "type": "website"}, "p": {"id": "p", "name": "Copier", "category": "", "icon": "printer", "type": "printer"}}
        case = lambda root, part=None, site=0, name="": {"root": root, "part": part or root.partition(":")[0], "site": site, "name": name}
        fits = lambda problem, c, service=None: known._fits_case(c, problem, service, services, {1: "switch", 2: "printer", 3: "server"})
        for problem, c, want in (("email", case("service:m"), True), ("email", case("service:w"), False), ("website", case("service:w"), True), ("printer", case("service:p"), True), ("printer", case("device:2"), True), ("printer", case("device:1"), False), ("printer", case("internet"), False),
                                 ("internet", case("internet"), True), ("email", case("internet"), True), ("share", case("device:3"), True), ("app", case("service:m"), False), ("vpn", case("service:w"), False), ("email", case("service:zz", site=2, name="Mail server"), True), ("printer", case("service:zz", site=2, name="Mail server"), False)):
            self.assertEqual(fits(problem, c), want, (problem, c))
        self.assertFalse(fits("website", case("service:w"), "other"), "somebody asks about another website")
        self.assertEqual({w["id"] for w in workflows.WORKFLOWS} - set(known.FITS), {"health"})
        self.assertEqual(set(known.FITS), set(known.SUBJECT))


class Known(Pages):
    def test_before_a_test_the_page_says_what_is_known(self):
        self.add("Sam")
        sam = self.enter("Sam")
        d = self.ok("GET", "/api/known?problem=printer", cookie=sam)
        self.assertEqual([(r["title"], r["near"], r["link"]) for r in d["rows"]], [("Copier does not answer", True, "#/incidents/%d" % INCIDENT)])
        self.assertNotIn("192.0.2", json.dumps(d))
        d = self.ok("GET", "/api/known?problem=email", cookie=sam)
        self.assertEqual([(r["title"], r["place"], r["near"]) for r in d["rows"]], [("The internet cannot be reached", "Berlin", False)], "at another location, and it says where")
        self.assertEqual((d["others"], d["subject"]), (1, "email"))
        self.assertEqual(len(self.ok("GET", "/api/known", cookie=sam)["rows"]), 2)
        self.ok("POST", "/api/incidents/%d" % INCIDENT, {"acknowledge": True})
        self.assertEqual(self.ok("GET", "/api/known?problem=printer", cookie=sam)["rows"][0]["text"], "IT is currently investigating.")

    def test_what_it_has_written_comes_first_and_once(self):
        self.ok("POST", "/api/page", {"audience": "people"})
        key = self.offer("Printing", icon="printer")
        self.post(title="The copier waits for a new part", offers=[key], incident=INCIDENT, expected=time.time() + 3600)
        self.post(title="The canteen is closed", kind="information")
        rows = self.ok("GET", "/api/known?problem=printer")["rows"]
        self.assertEqual({r["title"] for r in rows}, {"The copier waits for a new part", "The canteen is closed"}, "the incident is not listed a second time")
        self.assertEqual([r["title"] for r in self.ok("GET", "/api/known?problem=email")["rows"] if r["near"]], ["The canteen is closed"])
        self.ok("POST", "/api/page", {"audience": "private"})
        self.add("Sam")
        self.assertEqual([r["title"] for r in self.ok("GET", "/api/known?problem=printer", cookie=self.enter("Sam"))["rows"]], ["Copier does not answer"], "what is private stays private")

    def test_only_the_own_locations(self):
        self.add("Bea", sites=[1])
        d = self.ok("GET", "/api/known", cookie=self.enter("Bea"))
        self.assertEqual([(r["title"], r["near"]) for r in d["rows"]], [("The internet cannot be reached", True)])


if __name__ == "__main__":
    unittest.main()
