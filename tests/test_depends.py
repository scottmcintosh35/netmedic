#!/usr/bin/env python3
"""What depends on what: ways through the network, second ways, entries by hand, and no circles."""
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netmedic import depends, web  # noqa: E402
from netmedic.core import UserError  # noqa: E402
from test_map import ADMIN, Map  # noqa: E402


def graph(nodes, links, needs=()):
    """nodes: "name:kind ...", links: "a-b ..."."""
    g = depends.Graph()
    for n in nodes.split():
        name, kind = n.split(":")
        g.node(name, name, kind)
    for x in links.split():
        g.link(*x.split("-"), "verified", [])
    for n in needs:
        g.need(*n)
    return g.finish()


class Ways(unittest.TestCase):
    TREE = "internet:internet fw:firewall core:core a:switch b:switch pc:workstation ap:access_point tel:phone"

    def test_a_tree(self):
        g = graph(self.TREE, "internet-fw fw-core core-a core-b a-pc a-ap ap-tel")
        self.assertEqual(g.lost(("a",)), {"pc", "ap", "tel"})
        self.assertEqual(g.lost(("core",)), {"a", "b", "pc", "ap", "tel"})
        self.assertEqual((g.lost(("pc",)), g.lost(("b",))), (set(), set()))
        self.assertEqual(g.single("tel"), ["ap", "a", "core", "fw"])
        self.assertEqual([p["parent"] for p in g.parents("a")], ["core"])
        self.assertEqual(g.children("a"), {"pc", "ap"})

    def test_a_second_way_counts_by_itself(self):
        g = graph("fw:firewall c1:core c2:core a:switch pc:workstation", "fw-c1 fw-c2 c1-a c2-a a-pc")
        self.assertEqual((g.lost(("c1",)), g.lost(("c2",))), (set(), set()))
        self.assertEqual(g.lost(("c1", "c2")), {"a", "pc"})
        self.assertEqual({(p["parent"], p["need"]) for p in g.parents("a")}, {("c1", "one"), ("c2", "one")})
        self.assertEqual(g.single("pc"), ["a", "fw"])

    def test_a_ring(self):
        g = graph("fw:firewall a:switch b:switch c:switch pc:workstation", "fw-a a-b b-c c-fw b-pc")
        self.assertEqual((g.lost(("a",)), g.lost(("c",)), g.lost(("a", "c"))), (set(), set(), {"b", "pc"}))

    def test_a_server_with_two_network_cards_passes_nothing_on(self):
        g = graph("fw:firewall a:switch b:switch srv:server pc:workstation", "fw-a fw-b a-srv b-srv b-pc")
        self.assertEqual(g.lost(("srv",)), set())
        self.assertEqual(g.lost(("b",)), {"pc"})

    def test_a_single_cut_port(self):
        g = depends.Graph()
        for n, k in (("core", "core"), ("a", "switch"), ("pc", "workstation")):
            g.node(n, n, k)
        g.link("core", "a", "verified", [], nics=(5, 6))
        g.link("a", "pc", "verified", [], nics=(7,))
        g.finish()
        self.assertEqual((g.lost((), (5,)), g.lost((), (5, 6)), g.lost((), (7,))), (set(), {"a", "pc"}, {"pc"}))

    def test_power_and_services(self):
        g = graph("sw:switch u1:ups u2:ups srv:server app:service", "sw-srv sw-u1 sw-u2", [("srv", "u1", "power", "manual", [], "one"), ("srv", "u2", "power", "manual", [], "one"), ("app", "srv", "service", "manual", [])])
        self.assertEqual((g.lost(("u1",)), g.lost(("u1", "u2"))), (set(), {"srv", "app"}))
        self.assertEqual(g.lost(("srv",)), {"app"})
        self.assertTrue(g.circle("srv", "app", "service"))
        self.assertFalse(g.circle("app", "u1", "service"))

    def test_a_ups_that_is_reached_through_its_switch(self):
        g = graph("fw:firewall sw:switch b:switch ups:ups pdu:ups", "fw-sw fw-b sw-ups")
        self.assertFalse(g.circle("sw", "ups", "power"))
        self.assertTrue(g.circle("sw", "ups", "network"))
        g = graph("fw:firewall sw:switch b:switch ups:ups", "fw-sw fw-b sw-ups", [("sw", "ups", "power", "manual", []), ("b", "ups", "power", "manual", [])])
        self.assertTrue(g.circle("ups", "sw", "power"))
        self.assertEqual((g.lost(("ups",)), g.lost(("sw",))), ({"sw", "b"}, {"ups"}))
        self.assertEqual((g.fed("sw", "ups"), g.fed("ups", "sw"), g.fed("ups", "b")), (("ups", "sw"), ("ups", "sw"), None))

    def test_the_weakest_basis(self):
        g = depends.Graph()
        for n in ("a", "b", "c"):
            g.node(n, n, "switch")
        g.link("a", "b", "verified", [])
        g.link("b", "c", "inferred", [])
        g.roots = set()
        g.finish()
        top = next(iter(g.roots))
        far = {"a": "c", "b": "c", "c": "a"}[top]
        self.assertEqual(g.edge_basis(far, top), "inferred")

    def test_five_thousand_devices(self):
        g = depends.Graph()
        g.node("fw", "fw", "firewall")
        for s in range(100):
            g.node("s%d" % s, "s", "switch")
            g.link("fw", "s%d" % s, "verified", [])
            for d in range(50):
                g.node("d%d-%d" % (s, d), "d", "workstation")
                g.link("s%d" % s, "d%d-%d" % (s, d), "verified", [])
        began = time.monotonic()
        g.finish()
        for s in range(20):
            self.assertEqual(len(g.lost(("s%d" % s,))), 50)
        self.assertLess(time.monotonic() - began, 5)


class FromTheMap(Map):
    def setUp(self):
        super().setUp()
        self.fill()
        self.pc = self.add("Office PC", "02:00:00:00:00:01", category="workstation")
        self.port("Gi1/0/2", macs=["02:00:00:00:00:01"])
        self.g = self.app.depends.renew(self.now)

    def test_a_device_behind_a_switch(self):
        self.assertIn(self.d(self.pc), self.g.lost((self.d(self.core),)))
        self.assertEqual(self.g.links[self.d(self.pc)][self.d(self.core)]["nics"], [self.nics["Gi1/0/2"]])

    def test_a_device_that_is_off_is_still_known_there(self):
        self.port("Gi1/0/2", macs=[])
        g = self.app.depends.renew(self.now + 600)
        about = g.links[self.d(self.pc)][self.d(self.core)]
        self.assertEqual(about["old"], self.now)
        self.assertIn(self.d(self.pc), g.lost((self.d(self.core),)))
        self.app.look.db.write(("UPDATE trace SET born = 1", ()))                      # a new device with the number of an old one
        self.assertNotIn(self.d(self.pc), self.app.depends.renew(self.now + 700).links)

    def enter(self, child, parent, **more):
        self.app.look.shelf.clear()                        # as the web server does with every change
        return depends.save(self.app, ADMIN, dict({"child": child, "parent": parent}, **more), self.now)

    def test_by_hand(self):
        ups = self.add("UPS", category="ups")
        n = self.enter(self.d(self.core), self.d(ups), way="power", note="Rack 1")
        g = self.app.depends.now()
        self.assertEqual(g.lost((self.d(ups),)) & {self.d(self.core), self.d(self.pc)}, {self.d(self.core), self.d(self.pc)})
        d = depends.look(self.app, self.d(self.core))
        self.assertEqual([(p["about"]["name"], p["way"], p["basis"], p["id"]) for p in d["parents"] if p["way"] == "power"], [("UPS", "power", "manual", n)])
        self.assertRaises(UserError, self.enter, self.d(ups), self.d(self.core), way="power")
        self.assertRaises(UserError, self.enter, self.d(ups), self.d(self.core), way="service")
        self.assertRaises(UserError, self.enter, self.d(ups), self.d(ups))
        self.assertRaises(UserError, self.enter, self.d(ups), "device:99999")
        depends.remove(self.app, n, self.now)
        self.assertNotIn(self.d(self.core), self.app.depends.now().lost((self.d(ups),)))
        self.assertRaises(UserError, depends.remove, self.app, n, self.now)

    def test_a_wrong_one_is_turned_off(self):
        n = self.enter(self.d(self.pc), self.d(self.core), off=True)
        self.assertNotIn(self.d(self.pc), self.app.depends.now().lost((self.d(self.core),)))
        self.assertEqual([x["about"]["name"] for x in depends.look(self.app, self.d(self.pc))["off"]], ["Core switch"])
        self.assertIn(n, [r["id"] for r in depends.listing(self.app, by_hand=True)["rows"]])

    def test_a_second_way_by_hand(self):
        two = self.add("Second switch", category="switch")
        self.enter(self.d(two), "here")
        self.enter(self.d(self.core), "here")
        self.assertIn(self.d(self.pc), self.app.depends.now().lost((self.d(self.core),)))
        self.enter(self.d(self.pc), self.d(two), need="one")
        g = self.app.depends.now()
        self.assertNotIn(self.d(self.pc), g.lost((self.d(self.core),)))
        self.assertIn(self.d(self.pc), g.lost((self.d(self.core), self.d(two))))

    def test_a_ups_that_is_reached_through_its_switch(self):
        self.enter(self.d(self.core), "here")
        self.enter(self.d(self.core), self.d(self.pc), way="power")
        self.assertRaises(UserError, self.enter, self.d(self.pc), self.d(self.core), way="power")

    def test_the_map_makes_no_file_of_the_connections(self):
        app = web.App("a long password", tempfile.mkdtemp(dir=self.app.data))
        self.addCleanup(app.look.close)
        self.addCleanup(app.links.stop)
        app.depends.now()
        self.assertFalse(app.links.used())

    def test_a_circle_in_the_network(self):
        self.enter(self.d(self.core), "here")
        self.assertRaises(UserError, self.enter, self.d(self.core), self.d(self.pc))

    def test_the_file_can_be_opened_again(self):
        self.enter(self.d(self.pc), self.d(self.core), way="service")
        self.assertEqual(self.app.look.db.one("PRAGMA user_version")["user_version"], 1)
        self.assertEqual(depends.listing(self.app, "office")["rows"][0]["child"]["name"], "Office PC")


if __name__ == "__main__":
    unittest.main()
