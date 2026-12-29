#!/usr/bin/env python3
"""The pages about the virtualization: what they show, who may see and change what, and the capacity planning."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netmedic import endpoints, virtplan, virtroutes, virtview  # noqa: E402
from netmedic.core import UserError  # noqa: E402
from netmedic.permissions import person  # noqa: E402
from sim_virtual import SECRET, Backup, Cluster  # noqa: E402
from test_virtwatch import ADMIN, Whole  # noqa: E402

DAY, GB = 86400, 1 << 30


class Forbidden(Exception):
    pass


class Call(endpoints.Call):
    def __init__(self, app, who, path, query, body, now):
        self.sent, self.file = body, None
        handler = mock.Mock(command="GET" if body is None else "POST")
        handler.reply = lambda status, d: Forbidden(status)
        handler.send_file = lambda name, kind, data: setattr(self, "file", data.decode("utf-8-sig"))
        super().__init__(handler, app, who, path, {k: [str(v)] for k, v in query.items()})
        self.now = now

    def body(self, limit=65536):
        return self.sent


class Pages(Whole):
    def setUp(self):
        super().setUp()
        self.a, self.b, self.p = Cluster(osds=6), Cluster("lab", nodes=2), Backup()
        self.addCleanup(self.p.close)
        for i in range(100, 170):
            self.a.guest(i, "vm-%d" % i, node="node%d" % (1 + i % 3))
        self.a.guest(100, "vm-100", node="node1", mac="bc:24:11:00:01:00")
        self.b.guest(100, "same number", kind="lxc")
        self.a.ha(100)
        self.a.storage("local", "node1", 30, 100)
        self.p.store("main")
        self.p.snap("main", "vm", 100, 3600, text="vm-100")
        self.x, self.y = self.cluster(self.a, place="Hall"), self.cluster(self.b)
        self.sims.append(self.v.add("pbs", {"label": "Backup", "on": True, "urls": self.p.urls, "user": self.p.user, "secret": SECRET}))
        self.go(1)

    def get(self, path="", who=ADMIN, body=None, **query):
        c = Call(self.app, who, path, query, body, self.clock)
        d = virtroutes._virtual(c, path)
        return c.file if c.file is not None else d

    def id(self, kind, name):
        return next(p["id"] for p in self.v.db.parts(kind) if p["name"] == name)

    def test_the_overview_adds_up_all_clusters(self):
        d = self.get()
        self.assertEqual([c["name"] for c in d["clusters"]], ["lab", "sample"])
        s = d["sums"]
        self.assertEqual((s["nodes"], s["online"], s["vms"], s["vms_up"], s["lxcs"], s["osds"], s["osds_up"]), (5, 5, 70, 70, 1, 6, 6))
        self.assertEqual((d["guard"]["protected"], d["pve"], d["pbs"], d["stale"]), (1, 2, 1, []))
        self.assertEqual([c["name"] for c in self.get(cluster="pve-2")["clusters"]], ["lab"])
        self.assertEqual([c["name"] for c in self.get(place="Hall")["clusters"]], ["sample"])

    def test_lists_have_pages_filters_and_an_order(self):
        d = self.get("/guests")
        self.assertEqual((len(d["rows"]), d["total"], d["pages"]), (50, 71, 2))
        self.assertEqual(len(self.get("/guests", page=1)["rows"]), 21)
        self.assertEqual(self.get("/guests", sort="-vmid")["rows"][0]["vmid"], 169)
        self.assertEqual([r["name"] for r in self.get("/guests", type="lxc")["rows"]], ["same number"])
        self.assertEqual([r["cluster"] for r in self.get("/guests", q="100", sort="name")["rows"]], ["lab", "sample"], "one number in two clusters")
        self.assertEqual(self.get("/guests", node="node1", cluster="pve-1")["total"], sum(i % 3 == 0 for i in range(100, 170)) + 1)
        self.assertEqual([r["name"] for r in self.get("/guests", backup="protected")["rows"]], ["vm-100"])
        self.assertEqual(self.get("/nodes", sort="-running")["total"], 5)
        for path, more in (("/guests", {"sort": "secret"}), ("/capacity", {"range": "9d"}), ("/history", {"part": 1, "metric": "x"}), ("/nodes/99999", {})):
            with self.assertRaises(UserError):
                self.get(path, **more)

    def test_details(self):
        n = self.get("/nodes/%d" % self.id("node", "node1"))
        self.assertEqual((n["ip"], n["impact"]["ha"], n["impact"]["guests"]), ("192.0.2.11", 1, len(n["members"])))
        self.assertTrue(n["url"].endswith("/#v1:0:=node%2Fnode1"), n["url"])
        g = self.get("/guests/%d" % self.id("guest", "vm-100"))
        self.assertEqual((g["vmid"], g["node"], g["guard"]["status"], g["groups"][0]["store"], g["host"]), (100, "node1", "protected", "main", self.id("node", "node1")))
        c = self.get("/clusters/%d" % self.id("cluster", "sample"))
        self.assertEqual((c["quorate"], len(c["members"]), c["place"]), (True, 3, "Hall"))
        self.assertNotIn(SECRET, repr([n, g, c, self.get(), self.get("/backups")]))

    def test_every_page_answers(self):
        for path in ("", "/clusters", "/nodes", "/guests", "/ha", "/storage", "/ceph", "/backups", "/protection", "/tasks", "/alerts", "/history", "/capacity", "/review"):
            d = self.get(path)
            self.assertIsInstance(d, dict, path)
            self.assertEqual(d["pve"], 2)
        ceph, = self.get("/ceph")["rows"]
        self.assertEqual((len(ceph["osds"]), ceph["usable"]["copies"], ceph["manager"] != ""), (6, 3, True))
        self.assertEqual(self.get("/ha")["sums"]["all"], 1)
        self.assertIs(self.get("/nothing"), virtroutes.MISSING)

    def test_nothing_is_connected(self):
        for x in list(self.v.all()):
            self.v.remove(x)
        for path in ("", "/clusters", "/nodes", "/guests", "/ha", "/storage", "/ceph", "/backups", "/protection", "/tasks", "/alerts", "/history", "/capacity", "/review"):
            self.assertEqual(self.get(path)["pve"], 0, path)

    def test_a_cluster_that_is_silent_is_marked(self):
        self.a.ends[0].down = 503
        self.clock += 1200
        self.go(1)
        d = self.get("/nodes", cluster="pve-1")
        self.assertTrue(all(r["stale"] and r["status"] != "healthy" for r in d["rows"]))
        self.assertEqual([x["id"] for x in d["stale"]], ["pve-1"])
        self.assertEqual(self.get()["clusters"][1]["status"], "problem")
        self.assertFalse(any(r["stale"] for r in self.get("/nodes", cluster="pve-2")["rows"]), "the other one is not disturbed")

    def test_who_may_do_what(self):
        tech, plain = person("tina", "technician"), person("paul", "standard")
        self.assertEqual((self.get(who=tech)["may"], self.get(who=tech)["edit"]), (False, True))
        with self.assertRaises(Forbidden):
            self.get(who=plain)
        g = self.id("guest", "vm-100")
        for path, body in (("/protection/rules", {"default": "test"}), ("/guests/%d/policy" % g, {"policy": "critical"}), ("/protection/pair", {"guest": g, "group": 1, "yes": True})):
            with self.assertRaises(Forbidden):
                self.get(path, tech, body)
        self.get("/guests/%d/policy" % g, ADMIN, {"policy": "excluded"})
        self.assertEqual(self.get("/guests/%d" % g)["guard"]["status"], "excluded")
        self.get("/protection/rules", ADMIN, {"default": "test", "policies": {}, "rules": []})
        self.assertEqual(self.get("/protection")["rules"]["default"], "test")

    def test_joining_with_a_device_by_hand(self):
        d, g = self.device("old name"), self.id("guest", "vm-101")
        self.get("/guests/%d/device" % g, ADMIN, {"device": d})
        self.assertEqual(self.get("/guests/%d" % g)["linked"]["name"], "old name")
        self.get("/guests/%d/device" % g, ADMIN, {"device": None})
        self.assertIsNone(self.get("/guests/%d" % g)["linked"])
        self.go(1)
        self.assertIsNone(self.get("/guests/%d" % g)["linked"], "it is not guessed again")

    def test_an_import_makes_each_device_once(self):
        g = str(self.id("guest", "vm-102"))
        body = {"service": "pve-1", "rows": [{"ref": g, "device": None}]}
        self.assertEqual(self.get("/review/import", ADMIN, body)["added"], 1)
        self.assertEqual(self.get("/review/import", ADMIN, body)["added"], 0)
        self.assertEqual(self.m.store.one("SELECT count(*) AS n FROM device")["n"], 1)

    def test_tables_for_spreadsheets(self):
        self.a.guests[103]["name"] = "=evil()"
        self.go(1)
        text = self.get("/guests/export")
        self.assertEqual(len(text.strip().splitlines()), 72)
        self.assertIn("'=evil()", text)
        text = self.get("/protection/export")
        self.assertIn("Protected", text)
        self.assertIn("Whether a restore works is only known", text)

    def test_the_failure_of_a_node(self):
        r = {x["cluster"]: x for x in self.get("/capacity")["failure"]}
        self.assertEqual((r["sample"]["quorum"], r["lab"]["quorum"]), (True, False), "one of two nodes has no majority")


class Forecasts(unittest.TestCase):
    def points(self, days, start, growth, noise=0):
        return [(i * DAY, start + growth * i + (noise if i % 2 else -noise), 0) for i in range(days)]

    def test_a_straight_line(self):
        r = virtplan.forecast(self.points(30, 40, 1), 85, 10)
        self.assertEqual((r["state"], r["days"], round(r["day"], 3)), ("enough", 16, 1.0))

    def test_no_forecast_is_better_than_a_wrong_one(self):
        self.assertEqual(virtplan.forecast(self.points(5, 40, 1), 85, 10)["state"], "few")
        self.assertEqual(virtplan.forecast([], 85, 10)["state"], "few")
        self.assertEqual(virtplan.forecast(self.points(30, 40, 0.1, 20), 85, 10)["state"], "scattered")
        self.assertEqual(virtplan.forecast(self.points(30, 40, -1), 85, 10)["state"], "calm")
        self.assertEqual(virtplan.forecast(self.points(30, 40, 0.001), 85, 10)["state"], "calm", "in many years")
        self.assertEqual(virtplan.forecast(self.points(30, 90, 0), 85, 10)["days"], 0)

    def test_the_order_of_rows(self):
        rows = [{"name": "b", "cpu": None}, {"name": "A", "cpu": 5}, {"name": "c", "cpu": 9}]
        self.assertEqual([r["name"] for r in virtview.order(rows, "-cpu", ("cpu",))], ["c", "A", "b"])
        self.assertEqual([r["name"] for r in virtview.order(rows, "cpu", ("cpu",))], ["A", "c", "b"])


if __name__ == "__main__":
    unittest.main()
