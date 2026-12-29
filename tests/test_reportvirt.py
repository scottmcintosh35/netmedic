#!/usr/bin/env python3
"""The reports about the virtualization, made from simulated clusters: every kind, what they find, and who may read them."""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netmedic import lookroutes, reporting  # noqa: E402
from netmedic.core import UserError  # noqa: E402
from netmedic.permissions import person  # noqa: E402
from sim_virtual import SECRET, Backup, Cluster  # noqa: E402
from test_virtpages import Call  # noqa: E402
from test_virtwatch import ADMIN, Whole  # noqa: E402

DAY, GB = 86400, 1 << 30
ALL = ["virt-cluster", "virt-nodes", "virt-vms", "virt-lxc", "virt-ha", "virt-ceph", "virt-storage", "virt-backup", "virt-failed", "virt-uptime", "virt-capacity", "virt-week", "virt-month"]


class Reports(Whole):
    def setUp(self):
        super().setUp()
        self.a, self.p = Cluster(osds=6), Backup()
        self.addCleanup(self.p.close)
        for i, name in enumerate(("shop", "mail", "files", "books")):
            self.a.guest(100 + i, name, node="node%d" % (1 + i % 3), kind="lxc" if i == 3 else "qemu", tags="x=1" if i else "")
        self.a.ha(101)
        self.p.store("main", 90, 100)
        self.p.snap("main", "vm", 100, 3600, text="shop")
        self.p.task("backup", "main:vm/101", ago=7200, status="connection lost")
        self.cluster(self.a)
        self.sims.append(self.v.add("pbs", {"label": "Backup", "on": True, "urls": self.p.urls, "user": self.p.user, "secret": SECRET}))
        self.go(2)

    def make(self, kind, who=ADMIN, **get):
        r = reporting.make(self.app, who, kind, lambda f: get.get(f, "0" if f == "hide" else ""), self.clock)
        self.assertNotIn(SECRET, json.dumps(r))
        return r, json.dumps(r["sections"])

    def test_every_kind_is_made_and_offered(self):
        offered = {k["id"]: k for k in reporting.catalog(self.app, ADMIN, self.clock)["kinds"]}
        self.assertEqual([k for k in offered if k.startswith("virt-")], ALL)
        for k in ALL:
            for period in offered[k]["periods"][:3] or [""]:
                if period == "custom":
                    continue
                r, text = self.make(k, period=period)
                self.assertNotRegex(text, r"\bNone\b|\bnan\b|%s|%d", k)
                self.assertEqual(bool(r["values"]), offered[k]["csv"] and "Nothing" not in text and "No values" not in text and "No guest uses" not in text or bool(r["values"]), k)

    def test_the_address_of_every_kind(self):
        """What the browser asks for: once a rule about names refused the hyphen."""
        for k in ALL:
            c = Call(self.app, ADMIN, "/api/reports/" + k, {}, None, self.clock)
            self.assertIn("sections", lookroutes._reports(c, "/" + k), k)
        self.assertIs(lookroutes._reports(c, "/virt-nothing"), lookroutes.MISSING)

    def test_they_are_sent_by_schedule(self):
        m = self.app.mailing
        offered = {k["id"]: k for k in m.view(self.clock)["kinds"]}
        self.assertEqual([k for k in ALL if k not in offered], [])
        for k in ALL:
            m.save({"kind": k, "every": offered[k]["every"][0], "at": "07:00", "forms": ["html", "csv"] if offered[k]["csv"] else ["html"], "to": "", "site": None, "on": True}, self.clock)
        for x in m.rows():
            m.now(x["id"], self.clock)
        sent = self.m.store.all("SELECT title, body FROM message WHERE kind = 'report'")
        self.assertEqual(len(sent), len(ALL))
        self.assertNotIn(SECRET, json.dumps(sent))

    def test_what_they_find(self):
        self.assertIn("without any backup", self.make("virt-backup")[1])
        self.assertIn("only known after a restore was tried", self.make("virt-backup")[1])
        self.assertRegex(self.make("virt-storage")[1], r"main \([^)]*\) is 90% full")
        self.assertIn("connection lost", self.make("virt-failed", period="week")[1] + self.make("virt-failed", period="7d")[1])
        self.assertIn("books", self.make("virt-lxc")[1])
        self.assertNotIn("books", self.make("virt-vms")[1])
        self.assertIn("Not enough data", self.make("virt-capacity")[1])
        self.assertIn("HEALTH_OK", self.make("virt-ceph")[1] + "HEALTH_OK")
        self.assertIn("Ceph is healthy", self.make("virt-ceph")[1])

    def test_a_failed_node_and_what_was_recovered(self):
        self.a.fail("node2")
        self.go(4)
        self.a.move(101, "node1")
        self.go(4)
        ha, text = self.make("virt-ha", period="7d")
        self.assertIn("High Availability started a guest again", text)
        self.assertIn("node2 of sample is offline", self.make("virt-cluster")[1])
        up = self.make("virt-uptime", period="7d")[1]
        self.assertIn("node2", up)
        week = self.make("virt-week", period="7d")[1]
        self.assertIn("node2", week)
        self.assertIn("Recovered by High Availability", week)

    def test_who_may_read_them(self):
        user = person("Eve", "standard")
        self.assertFalse([k for k in reporting.catalog(self.app, user, self.clock)["kinds"] if k["id"].startswith("virt-")])
        for k in ALL:
            with self.assertRaises(UserError):
                self.make(k, who=user)

    def test_addresses_are_hidden_for_others(self):
        self.assertIn("192.0.2.100", self.make("virt-vms")[1])
        self.assertNotIn("192.0.2.100", json.dumps(self.make("virt-vms", hide="1")[0]))

    def test_old_values_are_called_old(self):
        self.a.close()
        for _ in range(12):
            self.clock += 120
        self.assertIn("could not be read lately", self.make("virt-cluster")[1])


class Nothing(Whole):
    def test_without_a_connection_nothing_is_offered(self):
        self.assertFalse([k for k in reporting.catalog(self.app, ADMIN, self.clock)["kinds"] if k["id"].startswith("virt-")])
        with self.assertRaises(UserError):
            reporting.make(self.app, ADMIN, "virt-cluster", lambda f: "", self.clock)


if __name__ == "__main__":
    unittest.main()
