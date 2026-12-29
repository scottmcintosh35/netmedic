#!/usr/bin/env python3
"""Widgets about clusters, guests and backups: what they show, to whom, and what they say when there is nothing."""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netmedic import wallboards, widgets  # noqa: E402
from netmedic.permissions import person  # noqa: E402
from sim_virtual import SECRET, Backup, Cluster  # noqa: E402
from test_virtwatch import ADMIN, Whole  # noqa: E402

KINDS = [k for k, x in widgets.KINDS.items() if x["section"] == "Virtualization"]


class Shown(Whole):
    def ask(self, kind, who=ADMIN, f=None, **options):
        w = widgets.clean_widget({"kind": kind, "options": options, "filter": f or {}}, 1)
        out = widgets.make(widgets.Round(self.app, who, self.clock), w)
        self.assertNotEqual(out["shape"], "failed", kind)
        json.dumps(out)
        return out


class Nothing(Shown):
    def test_without_a_cluster_each_says_so(self):
        for k in KINDS:
            out = self.ask(k)
            self.assertEqual((out["shape"], out["link"]), ("off", "#/settings/connections"), k)
        self.assertGreaterEqual(len(KINDS), 10)


class Something(Shown):
    def setUp(self):
        super().setUp()
        self.a, self.b, self.p = Cluster(name="one", osds=3), Cluster(name="two"), Backup()
        self.addCleanup(self.p.close)
        for i in range(100, 104):
            self.a.guest(i, "vm-%d" % i, node="node1")
        self.b.guest(100, "elsewhere", node="node1")
        self.a.ha(100)
        self.p.store("main")
        self.p.snap("main", "vm", 100, 3600, text="vm-100")
        self.x, self.y = self.cluster(self.a), self.cluster(self.b)
        self.sims.append(self.v.add("pbs", {"label": "Backup", "on": True, "urls": self.p.urls, "user": self.p.user, "secret": SECRET}))
        self.go(2)

    def test_all_of_them(self):
        shapes = {k: self.ask(k) for k in KINDS}
        self.assertEqual([k for k, x in shapes.items() if x["shape"] == "off"], [])
        self.assertEqual([t["name"] for t in shapes["virtual"]["tiles"]], ["one", "two"])
        self.assertEqual(len(shapes["vload"]["series"]), 2)
        self.assertEqual(shapes["vguests"]["rows"], [])
        self.assertIn("not enough history", shapes["vcapacity"]["empty"])
        self.assertTrue(shapes["vstorage"]["rows"] and shapes["vceph"]["rows"] and shapes["vha"]["rows"])
        self.assertNotIn(SECRET, json.dumps(shapes))

    def test_one_cluster(self):
        self.assertEqual([t["name"] for t in self.ask("virtual", cluster="TWO")["tiles"]], ["two"])
        self.assertEqual(self.ask("vceph", cluster="two")["text"], "No cluster uses Ceph.")
        self.assertIn("no cluster with the name", self.ask("vnodes", cluster="three")["text"])
        self.assertEqual({x["text"] for x in self.ask("vnodes", cluster="one")["rows"]}, {"one"})
        self.assertLess(self.ask("vbackups", cluster="two")["total"], self.ask("vbackups")["total"])

    def test_a_failed_node(self):
        self.a.fail("node1")
        self.go(4)
        n = self.ask("vnodes")
        self.assertEqual((n["rows"][0]["name"], n["rows"][0]["status"], n["figures"][1]["value"]), ("node1", "problem", 1))
        self.assertEqual(self.ask("virtual")["tiles"][0]["name"], "one")
        self.assertGreater(self.ask("vguests")["total"], 0)
        self.assertGreater(self.ask("incidents", what="critical")["total"], 0)

    def test_what_does_not_answer_is_named_and_keeps_its_age(self):
        self.a.close()
        self.go(3)
        out = self.ask("virtual")
        self.assertIn("cannot be read", out["trouble"])
        self.assertLess(out["asof"], self.clock - 60)

    def test_who_may_see_them(self):
        self.assertEqual({k for k in KINDS if widgets.may_see(person("Sina", "standard"), widgets.KINDS[k])}, set())
        self.assertEqual(self.ask("virtual", person("Sina", "standard"))["shape"], "off")
        self.assertEqual(self.ask("virtual", person("Sina", "technician", sites=[]))["shape"], "off", "only other locations")
        wall = lambda shows: wallboards.viewer(1, {"shows": shows, "sites": None})          # noqa: E731
        self.assertEqual(self.ask("virtual", wall([]))["shape"], "off")
        self.assertEqual(self.ask("virtual", wall(["devices", "details"]))["shape"], "tiles")


if __name__ == "__main__":
    unittest.main()
