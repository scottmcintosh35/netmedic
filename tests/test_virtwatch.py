#!/usr/bin/env python3
"""Clusters in the rest of NetMedic: incidents, messages, warnings, devices and the map. Everything is simulated."""
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netmedic import incidents, outagebook, settings, topology, virtual, virtwatch, web  # noqa: E402
from netmedic.permissions import Names, person  # noqa: E402
from sim_virtual import SECRET, USER, Backup, Cluster  # noqa: E402
from test_monitor import BAD, GOOD, START, Base  # noqa: E402
from test_virtual import Box  # noqa: E402

ADMIN = person("admin", "administrator")


class Whole(Base):
    """A complete NetMedic whose clock only moves when a test says so."""

    def setUp(self):
        super().setUp()
        self.clock = time.time()
        for p in (mock.patch.object(virtual, "Vault", Box), mock.patch("time.time", lambda: self.clock)):
            p.start()
            self.addCleanup(p.stop)
        self.set(monitor=True, monitor_parts=[])
        self.app = web.App("a long password", self.dir)
        self.addCleanup(self.app.links.stop)
        self.addCleanup(self.app.look.close)
        self.m, self.links, self.v = self.app.monitor, self.app.links, self.app.links.virtual
        self.made.append(self.m)
        self.addCleanup(self.close, self.m)
        self.m.side = mock.Mock(submit=lambda f, *a: f(*a))
        self.links.submit = lambda f, *a: f(*a)
        self.m.alerts.email.update(on=True, host="mail.example.com", sender="a@example.com", to=["it@example.com"])
        self.sims = []

    def cluster(self, sim, **more):
        self.addCleanup(sim.close)
        x = self.v.add("pve", dict({"label": sim.name, "on": True, "urls": sim.urls, "user": USER, "secret": SECRET}, **more))
        self.sims.append(x)
        return x

    def device(self, name, address="", mac=None):
        return self.m.store.write(("INSERT INTO device (name, category, address, mac, state, source, created) VALUES (?, 'server', ?, ?, 'known', 'manual', ?)", (name, address, mac, self.clock)))

    def go(self, minutes=1):
        """Read every cluster, and let the monitoring think about it."""
        for _ in range(minutes):
            for x in self.sims:
                x.run()
            self.v.watch.tick(settings.current(), self.clock)          # finds the parts
            self.app.depends.graph = __import__("netmedic.depends", fromlist=["build"]).build(self.app, self.clock)
            self.app.depends.due = 9e18
            with mock.patch.object(self.m, "_test"):
                self.m.sync(settings.current(), self.clock)
            self.v.watch.said = {k: v for k, v in self.v.watch.said.items() if k == "fails"}
            for _ in range(6):
                self.clock += 10
                self.v.watch.tick(settings.current(), self.clock)
                with self.m.lock:
                    self.m.mind.next = 0
                    self.m.mind.tick(settings.current(), self.clock)
                    self.m.alerts.tick(self.m, settings.current(), self.clock)

    def cases(self, cond="1"):
        return self.m.store.all("SELECT * FROM cases WHERE %s ORDER BY id" % cond)

    def mails(self):
        return [r["title"] for r in self.m.store.all("SELECT * FROM message ORDER BY id")]


class Outages(Whole):
    def setUp(self):
        super().setUp()
        self.sim = Cluster(osds=3)
        for i in range(100, 105):
            self.sim.guest(i, "vm-%d" % i, node="node1")
        self.sim.guest(200, "other", node="node2")
        self.sim.ha(100)
        self.x = self.cluster(self.sim)
        self.go(2)

    def test_everything_is_well(self):
        self.assertEqual((self.cases(), self.mails()), ([], []))
        self.assertEqual({t.kind for t in self.m.targets.values()}, {"vcluster", "vnode", "vceph"})

    def test_a_node_fails(self):
        self.sim.fail("node1")
        self.go(4)
        c, = self.cases()
        self.assertEqual((c["part"], c["name"]), ("vnode", "node1"))
        self.assertEqual(self.mails(), ["NetMedic: The node node1 has failed"], "one message for one cause")
        down = {r["name"] for r in self.m.store.all("SELECT t.name FROM incident i JOIN target t ON t.id = i.target WHERE i.end IS NULL AND i.kind = 'down'")}
        self.assertEqual(down, {"node1"} | {"vm-%d" % i for i in range(100, 105)})
        self.sim.move(100, "node2")                        # High Availability starts it elsewhere
        self.go(2)
        down = {r["name"] for r in self.m.store.all("SELECT t.name FROM incident i JOIN target t ON t.id = i.target WHERE i.end IS NULL AND i.kind = 'down'")}
        self.assertNotIn("vm-100", down, "it was recovered, the others were not")
        x = self.outage(c["id"])
        fate = {g["name"]: g["fate"] for g in x["guests"]}
        self.assertEqual((fate["vm-100"], fate["vm-101"], x["count"]["down"], x["nodes"][0]["name"]), ("recovered", "down", 4, "node1"))
        self.assertNotIn("other", fate, "it is on another node")
        self.assertIn("No Proxmox Backup Server", x["backup"][0]["text"])
        self.assertIn("Ceph", " ".join(s["text"] for s in x["storage"]))
        self.sim.nodes["node1"]["online"] = 1
        self.go(14)
        self.assertEqual(self.cases("end IS NULL"), [])
        self.assertEqual(len([m for m in self.mails() if "node1" in m]), 2, self.mails())
        fate = {g["name"]: g["fate"] for g in self.outage(c["id"])["guests"]}
        self.assertEqual((fate["vm-100"], fate["vm-101"]), ("recovered", "back"), "it can still be read afterwards")

    def outage(self, cid, who=None):
        d = incidents.load(self.m.store, cid, Names.of(self.m.names(), who or ADMIN), True)
        return outagebook.detail(self.app, who or ADMIN, d, self.clock)["outage"].get("virtual")

    def test_a_node_in_maintenance_sends_nothing(self):
        self.sim.asked_care.add("node1")
        self.go(1)
        self.sim.fail("node1")
        self.go(4)
        self.assertEqual(self.mails(), [])
        self.assertTrue(all(c["planned"] for c in self.cases()), self.cases())

    def test_a_guest_that_was_stopped_on_purpose_is_no_incident(self):
        self.sim.guests[101]["status"] = "stopped"
        self.sim.task("qmshutdown", "101", user="admin@pve", ago=self.sim_ago())
        self.sim.guests[102]["status"] = "stopped"
        self.go(3)
        self.assertEqual([c["name"] for c in self.cases()], ["vm-102"])
        self.assertEqual(self.mails(), ["NetMedic: vm-102 has stopped"])
        self.sim.guests[102]["status"] = "running"
        self.go(14)
        self.assertEqual(self.cases("end IS NULL"), [])

    def sim_ago(self):
        return 5

    def test_quorum_and_a_warning_of_ceph(self):
        self.sim.quorate = 0
        self.sim.health, self.sim.checks = "HEALTH_WARN", {"OSD_DOWN": {"severity": "HEALTH_WARN", "summary": {"message": "1 osds down"}}}
        self.go(3)
        self.assertIn(("vcluster", "sample"), [(c["part"], c["name"]) for c in self.cases()])
        slow, = self.m.store.all("SELECT i.detail, t.name FROM incident i JOIN target t ON t.id = i.target WHERE i.kind = 'slow'")
        self.assertEqual(slow, {"detail": "A disk of Ceph is not running", "name": "Ceph of sample"})

    def test_a_cluster_that_does_not_answer(self):
        self.sim.ends[0].down = 503
        self.go(5)
        self.assertEqual([c["part"] for c in self.cases()], ["vcluster"])
        self.sim.ends[0].down = None
        self.links.db.write(("UPDATE service SET next = NULL", ()))
        self.go(3)
        self.assertEqual(self.cases("end IS NULL"), [])

    def test_a_token_that_expired_is_no_outage(self):
        with mock.patch.object(Cluster, "head", "PVEAPIToken=other"):
            self.go(5)
        self.assertEqual(self.cases(), [])
        self.assertIn("does not accept the API token", self.x.state()["error"])

    def test_a_cluster_that_opens_no_incidents(self):
        self.x.save({"incidents": False})
        self.sim.fail("node1")
        self.go(4)
        self.assertEqual((self.cases("end IS NULL"), self.mails()), ([], []))


class Joined(Whole):
    def test_devices_are_found_and_never_made_twice(self):
        sim = Cluster()
        sim.guest(100, "web", mac="BC:24:11:00:00:64")
        sim.guest(101, "twin")
        sim.guest(102, "nobody", agent=False, ip="")
        a, b = self.device("web server", mac="bc:24:11:00:00:64"), self.device("hypervisor one", "192.0.2.11")
        self.device("twin", "192.0.2.77"), self.device("twin.example.net")
        self.cluster(sim)
        self.go(2)
        got = {self.v.db.part(k)["name"]: d for k, d in virtwatch.devices(self.v).items()}
        self.assertEqual(got, {"web": a, "node1": b}, "two devices with one name are not guessed")
        self.assertEqual(self.m.store.one("SELECT count(*) AS n FROM device")["n"], 4)
        sim.move(100, "node3")
        self.go(1)
        self.assertEqual({self.v.db.part(k)["name"]: d for k, d in virtwatch.devices(self.v).items()}, got)

    def test_the_map_follows_a_guest(self):
        sim = Cluster(osds=3)
        sim.guest(100, "web")
        sim.guest(101, "files", kind="lxc", node="node2")
        sim.storage("ceph-vm", "", 400, 2000, "rbd", "images", 1)
        d = self.device("hypervisor one", "192.0.2.11")
        self.cluster(sim)
        self.go(1)

        def host():
            m = topology.build(self.app, ADMIN, self.clock)
            names = {n["id"]: n for n in m["nodes"]}
            web_ = next(n for n in m["nodes"] if n["name"] == "web")
            return names, [names[e["a"] if e["b"] == web_["id"] else e["b"]]["name"] for e in m["edges"] if e["way"] == "host" and web_["id"] in (e["a"], e["b"])], [e["label"] for e in m["edges"] if e["way"] == "host" and web_["id"] in (e["a"], e["b"])]
        names, on, label = host()
        self.assertEqual((on, label, names["device:%d" % d]["kind"]), (["hypervisor one"], ["vmbr0, VLAN 20"], "hypervisor"))
        g = self.app.depends.graph
        part = lambda kind, name: "v:%d" % next(p["id"] for p in self.v.db.parts(kind) if p["name"] == name)          # noqa: E731
        self.assertEqual(g.lost(("device:%d" % d,)), {part("guest", "web")})
        self.assertEqual(g.lost((part("ceph", "Ceph"),)), {part("storage", "ceph-vm"), part("guest", "web"), part("guest", "files")})
        sim.move(100, "node3")
        self.go(1)
        self.assertEqual(host()[1], ["node3"])


class Warnings(Whole):
    def open(self):
        return {r["title"]: r["severity"] for r in self.m.store.all("SELECT * FROM warning WHERE ended IS NULL")}

    def test_what_is_worth_a_warning(self):
        sim = Cluster(osds=3)
        sim.guest(100, "web")
        sim.guest(101, "db")
        sim.ha(100)
        sim.ha(101, state="migrate")
        self.cluster(sim)
        self.go(1)
        self.assertEqual(self.open(), {})
        sim.services[100]["state"], sim.osd[1]["used"], sim.nodes["node2"]["smart"] = "error", 90.0, "FAILED"
        sim.storage("tank", "node1", 97, 100, "zfspool")
        sim.nodes["node3"]["cpu"] = 0.98
        for _ in range(3):
            self.clock += 3000
            self.go(1)
        got = self.open()
        self.assertEqual(got, {"High Availability has given up on web": "problem", "db is stuck in the state \"migrate\"": "attention", "node2: a disk reports a fault": "problem", "node3: the processor is very busy": "attention",
                               "Storage tank is almost full": "problem", "Ceph disk osd.1 is filling up": "problem"})
        sim.services[100]["state"] = "started"
        self.clock += 1200
        self.go(6)
        self.clock += 1200
        self.go(6)
        self.assertNotIn("High Availability has given up on web", self.open())

    def test_a_guest_without_a_backup(self):
        sim, pbs = Cluster(), Backup()
        self.addCleanup(pbs.close)
        sim.guest(100, "web")
        pbs.store("main")
        self.cluster(sim)
        self.sims.append(self.v.add("pbs", {"label": "Backup", "on": True, "urls": pbs.urls, "user": pbs.user, "secret": SECRET}))
        self.go(6)
        self.assertEqual(self.open(), {"web: there is no backup": "attention"})
        self.assertIn("vbackup", {t.kind for t in self.m.targets.values()})
        pbs.ends[0].down = 503
        self.go(5)
        self.assertEqual([c["part"] for c in self.cases()], ["vbackup"])


if __name__ == "__main__":
    unittest.main()
