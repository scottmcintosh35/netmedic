#!/usr/bin/env python3
"""Clusters and backup servers, against simulated ones. Nothing here talks to a real one."""
import json
import os
import shutil
import subprocess
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netmedic import connections, linkhealth, protect, settings, virtual  # noqa: E402
from netmedic.core import UserError  # noqa: E402
from sim_virtual import SECRET, USER, Backup, Cluster  # noqa: E402
from test_connect import Installation  # noqa: E402


class Box:
    """Stands for the encryption where the package cryptography is not installed: turned around, so that a test finds a secret that was not sealed."""

    def __init__(self, data):
        pass

    def seal(self, secret):
        return "sealed:" + json.dumps(secret)[::-1]

    def open(self, token):
        if not token.startswith("sealed:"):
            raise UserError("made with another key")
        return json.loads(token[7:][::-1])


class Virtual(Installation):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(virtual, "Vault", Box)
        p.start()
        self.addCleanup(p.stop)
        self.links.close()
        self.links = connections.installed(self.monitor, self.folder.name)
        self.addCleanup(self.links.close)
        self.v = self.links.virtual
        self.addCleanup(self.v.close)

    def cluster(self, sim=None, **more):
        """(simulated cluster, its connection)"""
        sim = sim or Cluster()
        self.addCleanup(sim.close)
        return sim, self.v.add("pve", dict({"label": sim.name, "on": True, "urls": sim.urls, "user": USER, "secret": SECRET}, **more))

    def backup(self, sim=None, **more):
        sim = sim or Backup()
        self.addCleanup(sim.close)
        return sim, self.v.add("pbs", dict({"label": "Backup", "on": True, "urls": sim.urls, "user": sim.user, "secret": SECRET}, **more))

    def read(self, x, now=None):
        """One round, as in the background. It must not fail."""
        with mock.patch("time.time", return_value=now) if now else mock.patch("time.sleep"):
            x.run()
        self.assertIsNone(x.state()["error"])

    def part(self, kind, name, gone=False):
        return next(p for p in self.v.db.parts(kind, gone=gone) if p["name"] == name)

    def events(self, *kinds):
        return [(e["kind"], e["name"], e["expected"]) for e in self.v.db.all("SELECT * FROM event ORDER BY id") if not kinds or e["kind"] in kinds]


class Settings(Virtual):
    def test_the_secret_lies_encrypted_and_is_never_shown(self):
        sim, x = self.cluster()
        self.read(x)
        with open(x.path) as f:
            self.assertNotIn(SECRET, f.read())
        self.assertNotIn(SECRET, json.dumps([x.view(), linkhealth.view(self.links, time.time())]))
        again = virtual.Virtuals(self.links).classes()["pve"](self.links, x.n)
        self.assertEqual(again.set["secret"], SECRET, "it can be read again")

    def test_several_clusters_of_which_none_takes_the_number_of_another(self):
        _, a = self.cluster(Cluster("one"))
        _, b = self.cluster(Cluster("two"))
        self.assertEqual((a.name, b.name, a.title), ("pve-1", "pve-2", "Proxmox VE: one"))
        self.v.remove(b)
        _, c = self.cluster(Cluster("three"))
        self.assertEqual(c.name, "pve-3", "what was stored under the old number is never mixed up with the new one")
        links = connections.installed(self.monitor, self.folder.name)
        self.addCleanup(links.close)
        self.assertEqual([x.name for x in links.virtual.all()], ["pve-1", "pve-3"], "they are there after a restart")

    def test_addresses(self):
        x = self.v.blank("pve")
        self.assertEqual(x.address("192.0.2.11"), "https://192.0.2.11:8006")
        self.assertEqual(x.address("https://node1.example.net:8006/#v1:0:18:4"), "https://node1.example.net:8006")
        self.assertEqual(self.v.blank("pbs").address("backup.example.net"), "https://backup.example.net:8007")
        self.assertRaises(UserError, x.address, "http://192.0.2.11:8006")
        for bad in ({"user": "root"}, {"user": "a b@pve!c"}, {"on": True}, {"urls": "ftp://x"}):
            self.assertRaises(UserError, x.cleaned, bad)

    def test_the_test_says_what_the_token_may_do(self):
        sim = Cluster()
        self.addCleanup(sim.close)
        sim.guest(100, "web")
        data = {"urls": sim.urls, "user": USER, "secret": SECRET}
        steps = self.v.blank("pve").try_settings(data)
        self.assertEqual({s["ok"] for s in steps}, {True}, steps)
        self.assertIn("3 nodes, 1 virtual machine", steps[-1]["text"])
        sim.rights = {"/": {"Sys.Audit": 1}, "/vms/100": {"VM.Audit": 1, "VM.PowerMgmt": 1}}
        text = " ".join(s["text"] for s in self.v.blank("pve").try_settings(data))
        for part in ("Datastore.Audit is missing", "VM.Audit is only given for a part (/vms/100)", "may do more than read (VM.PowerMgmt)", "VM.GuestAgent.Audit"):
            self.assertIn(part, text)
        sim.rights = {}
        self.assertIn("no rights at all", self.v.blank("pve").try_settings(data)[1]["text"])
        wrong = self.v.blank("pve").try_settings(dict(data, secret="wrong-secret"))
        self.assertEqual(wrong[0]["ok"], False)
        self.assertNotIn("wrong-secret", json.dumps(wrong))
        self.assertEqual(self.v.all(), [], "a test stores nothing")

    def test_nothing_but_reading(self):
        sim, x = self.cluster(Cluster(osds=3))
        sim.guest(100, "web")
        pbs, y = self.backup()
        self.read(x)
        self.read(y)
        self.assertEqual({a[0] for s in (sim, pbs) for e in s.ends for a in e.asked}, {"GET"})


class Reading(Virtual):
    def test_a_cluster(self):
        sim, x = self.cluster(Cluster(osds=6))
        sim.guest(100, "web", tags="prod;linux", snaps=[("before", 1700000000)])
        sim.guest(101, "files", kind="lxc", node="node2")
        sim.guest(102, "off", status="stopped")
        sim.storage("ceph-vm", "", 400, 2000, "rbd", "images,rootdir", 1)
        sim.ha(100)
        self.read(x)
        c = self.part("cluster", "sample")
        self.assertEqual((c["live"]["quorate"], c["live"]["online"], c["live"]["running"], c["live"]["stopped"], c["data"]["version"]), (True, 3, 2, 1, "9.0.3"))
        n = self.part("node", "node1")
        self.assertEqual((n["live"]["cpu"], n["live"]["memory"], n["live"]["load"], n["data"]["kernel"], n["data"]["version"], n["data"]["newer"]), (12.0, 37.5, [1.1, 1.05, 0.98], "6.14.8-2-pve", "9.0.3", ""))
        g = self.part("guest", "web")
        d = g["data"]
        self.assertEqual((d["ips"], d["nics"][0]["vlan"], d["nics"][0]["bridge"], d["disks"][0]["size"], d["os"], d["osname"], d["ha"], d["tags"]), (["192.0.2.100"], 20, "vmbr0", 32 << 30, "Linux", "Debian GNU/Linux 13 (trixie)", "vm:100", ["linux", "prod"]))
        self.assertEqual([s["name"] for s in d["snapshots"]], ["before"])
        self.assertNotIn("made up", json.dumps(d), "notes may hold passwords")
        self.assertEqual(self.part("guest", "files")["data"]["ips"], ["192.0.2.101"])
        self.assertEqual(len([s for s in self.v.db.parts("storage") if s["name"] == "ceph-vm"]), 1, "a shared storage exists once")
        ceph = self.part("ceph", "Ceph")
        self.assertEqual((ceph["live"]["status"], ceph["live"]["osds"], ceph["live"]["usable"]["copies"]), ("HEALTH_OK", 6, 3))
        self.assertAlmostEqual(ceph["live"]["usable"]["total"], 2000 << 30, delta=1 << 30)
        self.assertEqual(self.events(), [], "the first look at a cluster is no news")

    def test_a_single_server_without_a_cluster(self):
        sim, x = self.cluster(Cluster(nodes=1))
        self.read(x)
        c = self.part("cluster", "node1")
        self.assertEqual((c["data"]["standalone"], c["live"]["quorate"]), (True, None))

    def test_the_next_node_answers_when_one_fails(self):
        sim, x = self.cluster(Cluster(ends=3))
        self.read(x)
        sim.ends[0].close()
        sim.ends[0].close = lambda: None
        self.read(x)
        self.assertEqual(x.address_now(), sim.ends[1].url)
        ends = x.view()["ends"]
        self.assertTrue(ends[0]["error"] and not ends[1]["error"])
        for e in sim.ends[1:]:
            e.down = 503
        x.run()
        self.assertTrue(x.state()["error"])
        self.assertEqual(self.part("cluster", "sample")["live"]["online"], 3, "what was known stays")

    def test_another_address_keeps_the_history_but_another_cluster_does_not(self):
        sim, x = self.cluster(Cluster(ends=2))
        self.read(x)
        first = self.part("node", "node1")["id"]
        x.save({"urls": sim.ends[1].url, "secret": SECRET})
        self.read(x)
        self.assertEqual(self.part("node", "node1")["id"], first)
        other = Cluster("other")
        self.addCleanup(other.close)
        other.nodes, other.stores = {"alpha": other.nodes["node1"]}, {}
        x.save({"urls": other.urls, "secret": SECRET})
        self.read(x)
        self.assertEqual([p["name"] for p in self.v.db.parts("node", gone=True)], ["alpha"])

    def test_rights_that_are_missing_do_not_stop_the_rest(self):
        sim, x = self.cluster(Cluster(osds=3))
        sim.guest(100, "web")
        sim.broken = {"/ha/": (403, "Permission check failed (/, Sys.Audit)"), "/ceph/": (403, "Permission check failed"), "/config": (403, "no")}
        self.read(x)
        self.assertEqual(self.part("guest", "web")["live"]["status"], "running")
        self.assertIn("/cluster/ceph/status", x.state()["info"]["hidden"])

    def test_a_guest_stays_the_same_when_it_moves(self):
        sim, x = self.cluster()
        sim.guest(100, "web")
        self.read(x)
        first = self.part("guest", "web")
        sim.move(100, "node2")
        sim.task("qmigrate", "100", user="admin@pve")
        self.read(x)
        g = self.part("guest", "web")
        self.assertEqual((g["id"], g["data"]["node"], g["data"]["before_node"]), (first["id"], "node2", "node1"))
        self.assertEqual(self.events("moved"), [("moved", "web", 1)])

    def test_a_number_that_is_used_again_is_another_guest(self):
        sim, x = self.cluster()
        sim.guest(100, "old")
        self.read(x)
        first = self.part("guest", "old")["id"]
        sim.guest(100, "new", mac="BC:24:11:AA:AA:AA", uuid="00000000-0000-4000-8000-00000000aaaa")
        self.v.db.write(("UPDATE part SET data = json_set(data, '$.read', 0) WHERE id = ?", (first,)))
        self.read(x)
        g = self.part("guest", "new")
        self.assertNotEqual(g["id"], first)
        self.assertIsNotNone(self.v.db.part(first)["gone"])
        sim.guests[100]["name"] = "renamed"
        self.read(x)
        self.assertEqual(self.part("guest", "renamed")["id"], g["id"], "another name alone is no other guest")

    def test_the_same_number_in_two_clusters(self):
        for name in ("one", "two"):
            sim, x = self.cluster(Cluster(name))
            sim.guest(100, "web-" + name)
            self.read(x)
        self.assertEqual(len({p["id"] for p in self.v.db.parts("guest")}), 2)

    def test_what_is_missing_once_is_not_gone(self):
        sim, x = self.cluster()
        sim.guest(100, "web")
        self.read(x)
        kept = sim.guests.pop(100)
        self.read(x)
        self.part("guest", "web")
        sim.guests[100] = kept
        self.read(x)
        del sim.guests[100]
        for _ in range(3):
            self.read(x)
        self.assertRaises(StopIteration, self.part, "guest", "web")
        self.part("guest", "web", gone=True)

    def test_values_over_time(self):
        sim, x = self.cluster()
        sim.guest(100, "web")
        now = time.time() // 86400 * 86400 + 3600
        self.read(x, now)
        sim.guests[100]["net"] += 120 * 1000
        self.read(x, now + 120)
        g = self.part("guest", "web")
        self.assertEqual(g["live"]["netin"], 1000.0)
        self.assertEqual([(round(m), round(top)) for _, m, top in self.v.db.curve(g["id"], "cpu", now - 3600, now + 3600)], [(5, 5)])
        self.assertEqual(self.v.db.means("cpu", now - 86400, now + 86400)[g["id"]][2], 1)
        self.v.db.clean_up(now + 20 * 86400, 14, 730, 90)
        self.assertEqual(self.v.db.curve(g["id"], "cpu", now - 3600, now + 3600), [])
        self.assertEqual(len(self.v.db.curve(g["id"], "cpu", now - 30 * 86400, now + 86400)), 1, "a day stays longer than its hours")


class Happenings(Virtual):
    """Did somebody want it?"""

    def begin(self, **more):
        self.sim, self.x = self.cluster(**more)
        self.sim.guest(100, "web")
        self.sim.guest(101, "db")
        self.read(self.x)

    def test_a_guest_that_was_stopped_on_purpose(self):
        self.begin()
        self.sim.guests[100]["status"] = "stopped"
        self.sim.task("qmshutdown", "100", user="admin@pve")
        self.sim.guests[101]["status"] = "stopped"
        self.read(self.x)
        self.assertEqual(sorted(self.events("stopped")), [("stopped", "db", 0), ("stopped", "web", 1)])
        self.assertEqual((self.part("guest", "web")["live"]["wanted"], self.part("guest", "db")["live"]["wanted"]), (False, True))

    def test_a_node_that_failed_and_its_guest_that_was_recovered(self):
        self.begin()
        self.sim.ha(100)
        self.read(self.x)
        self.sim.fail("node1")
        self.read(self.x)
        self.assertEqual(self.events("node-off"), [("node-off", "node1", 0)])
        self.assertEqual(self.events("stopped"), [], "nobody knows yet what its guests do")
        self.sim.move(100, "node2")
        self.read(self.x)
        self.assertEqual(self.events("recovered"), [("recovered", "web", 0)])
        titles = [n["title"] for n in self.monitor.store.all("SELECT title FROM notice")]
        self.assertEqual(titles, ["A guest was recovered: web"])

    def test_a_node_in_maintenance(self):
        self.begin()
        self.sim.ha(100)
        self.read(self.x)
        self.sim.asked_care.add("node1")
        self.sim.move(100, "node2")
        self.sim.task("qmigrate", "100")
        self.read(self.x)
        self.sim.fail("node1")
        self.read(self.x)
        self.assertEqual(self.events("moved", "node-off"), [("moved", "web", 1), ("node-off", "node1", 1)])
        self.assertEqual(self.monitor.store.all("SELECT title FROM notice"), [], "planned work is no news")

    def test_a_move_that_nobody_ordered(self):
        self.begin()
        self.sim.ha(100)
        self.read(self.x)
        self.sim.move(100, "node3")
        self.sim.task("qmigrate", "100")
        self.sim.task("qmigrate", "101", status="migration aborted", user="admin@pve")
        self.read(self.x)
        self.assertEqual(self.events("moved"), [("moved", "web", 0)])
        self.assertEqual(sorted(n["title"] for n in self.monitor.store.all("SELECT title FROM notice")), ["A guest was moved unexpectedly: web", "A move has failed: Migration (101)"])

    def test_a_shutdown_of_a_node_in_order(self):
        self.begin()
        self.sim.task("stopall", "")
        self.sim.fail("node1")
        self.read(self.x)
        self.assertEqual(self.events("node-off"), [("node-off", "node1", 1)])

    def test_quorum_and_ceph(self):
        self.begin(sim=Cluster(osds=3))
        self.sim.quorate, self.sim.health, self.sim.osd[1]["up"] = 0, "HEALTH_WARN", False
        self.sim.checks = {"OSD_DOWN": {"severity": "HEALTH_WARN", "summary": {"message": "1 osds down", "count": 1}, "muted": False}}
        self.read(self.x)
        self.assertEqual([e[0] for e in self.events()], ["quorum-lost", "osd-down", "ceph"])
        self.sim.broken = {"/ceph/": (500, "got timeout")}
        self.read(self.x)
        self.assertEqual(self.part("ceph", "Ceph")["live"]["status"], "unread", "a Ceph that does not answer does not disappear")


class Certificates(Virtual):
    """Certificates as Proxmox makes them for itself: once without the extension that strict programs ask for, and a backup server without any authority."""

    def made(self, name, *more):
        run = lambda *a: subprocess.run(("openssl",) + a, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)          # noqa: E731
        at = lambda n: os.path.join(self.links.data, name + "-test." + n)          # noqa: E731
        text = lambda n: open(at(n), encoding="ascii").read()          # noqa: E731
        return run, at, text

    @unittest.skipUnless(shutil.which("openssl"), "openssl is not installed")
    def test_a_cluster_with_its_own_authority(self):
        for name, more in (("old", ()), ("new", ("-addext", "keyUsage=critical,keyCertSign,cRLSign"))):
            run, at, text = self.made(name)
            run("req", "-batch", "-days", "2", "-new", "-x509", "-nodes", "-newkey", "rsa:2048", *more, "-keyout", at("ca.key"), "-out", at("ca.pem"), "-subj", "/CN=Proxmox Virtual Environment/OU=0123/O=PVE Cluster Manager CA/")
            run("req", "-batch", "-new", "-nodes", "-newkey", "rsa:2048", "-keyout", at("key"), "-out", at("csr"), "-subj", "/OU=PVE Cluster Node/O=Proxmox Virtual Environment/CN=node1")
            with open(at("ext"), "w", encoding="ascii") as f:
                f.write("basicConstraints=CA:FALSE\nextendedKeyUsage=serverAuth\nsubjectAltName=IP:127.0.0.1,IP:::1,DNS:localhost,DNS:node1\n")
            run("x509", "-req", "-in", at("csr"), "-days", "2", "-CA", at("ca.pem"), "-CAkey", at("ca.key"), "-CAcreateserial", "-extfile", at("ext"), "-out", at("pem"))
            with open(at("both"), "w", encoding="ascii") as f:
                f.write(text("pem") + text("key"))
            sim = Cluster(cert=at("both"))
            self.addCleanup(sim.close)
            x = self.v.add("pve", {"label": name, "on": True, "urls": sim.urls, "user": USER, "secret": SECRET})
            x.run()
            self.assertIn("certificate", x.state()["error"], name)
            self.assertEqual(self.v.db.parts("node", x.name), [], "nothing was read, and the token was not sent")
            x.save({"ca": text("ca.pem")})
            x.run()
            self.assertEqual((x.state()["error"] or "", len(self.v.db.parts("node", x.name))), ("", 3), name)

    @unittest.skipUnless(shutil.which("openssl"), "openssl is not installed")
    def test_a_backup_server_without_an_authority(self):
        run, at, text = self.made("pbs")
        with open(at("cnf"), "w", encoding="ascii") as f:
            f.write("[req]\ndistinguished_name=d\nx509_extensions=e\nprompt=no\n[d]\nO=Proxmox Backup Server\nCN=backup\n[e]\nbasicConstraints=CA:FALSE\nextendedKeyUsage=serverAuth\nsubjectAltName=IP:127.0.0.1,IP:::1,DNS:localhost,DNS:backup\n")
        run("req", "-batch", "-new", "-x509", "-days", "2", "-nodes", "-newkey", "rsa:2048", "-config", at("cnf"), "-keyout", at("key"), "-out", at("pem"))
        with open(at("both"), "w", encoding="ascii") as f:
            f.write(text("pem") + text("key"))
        sim, x = self.backup(Backup(cert=at("both")))
        x.run()
        self.assertIn("certificate", x.state()["error"])
        x.save({"ca": text("pem")})
        x.run()
        self.assertFalse(x.state()["error"])


class Backups(Virtual):
    def test_a_backup_server(self):
        sim, x = self.backup()
        sim.store("main", 60, 100)
        sim.snap("main", "vm", 100, 3600, ok=True, text="web")
        sim.snap("main", "vm", 100, 90000, ok=True)
        sim.snap("main", "vm", 101, 3600, size=None)
        sim.snap("main", "vm", 100, 7200, ns="other", ok=False)
        sim.task("backup", "main:vm/100", ago=3700)
        sim.task("backup", "main:vm/101", ago=3700, status="connection error")
        sim.jobs["verify"].append({"id": "v-1", "store": "main", "schedule": "daily", "last-run-state": "OK", "last-run-endtime": int(time.time() - 100), "next-run": int(time.time() + 1000)})
        self.read(x)
        c = self.part("cluster", "Backup")
        self.assertEqual((c["data"]["version"], c["live"]["cpu"]), ("4.0.11", 8.0))
        d = self.part("ds", "main")["live"]
        self.assertEqual((d["used"], d["dedup"], d["groups"], d["backups"], d["status"]), (60.0, 12.0, 3, 3, "available"))
        groups = {p["ref"]: p for p in self.v.db.parts("bgroup")}
        self.assertEqual(sorted(groups), ["main|other|vm/100", "main||vm/100", "main||vm/101"])
        a = groups["main||vm/100"]
        self.assertEqual((a["live"]["count"], a["live"]["ok"], a["data"]["said"], a["live"]["bad"]), (2, True, "web", 0))
        self.assertAlmostEqual(a["live"]["checked_at"], time.time() - 3600, delta=5)
        self.assertEqual((groups["main||vm/101"]["live"]["last"], len(groups["main||vm/101"]["live"]["open"])), (None, 1), "a backup that has not ended is none")
        self.assertFalse(groups["main|other|vm/100"]["live"]["ok"])
        self.assertEqual(self.v.db.parts("job")[0]["live"]["state"], "OK")
        self.assertEqual(len(self.v.db.all("SELECT * FROM task")), 2)

    def test_a_task_that_runs_for_long_is_seen_to_its_end(self):
        sim, x = self.backup()
        sim.store("main")
        t = sim.task("backup", "main:vm/100", ago=5 * 3600, status=None)
        self.read(x)
        self.assertIsNone(self.v.db.one("SELECT end FROM task")["end"])
        t.update(endtime=int(time.time()), status="OK")
        self.read(x)
        self.assertEqual([dict(r)["status"] for r in self.v.db.all("SELECT status FROM task")], ["OK"])

    def test_the_test_of_the_settings(self):
        sim = Backup()
        self.addCleanup(sim.close)
        sim.store("main")
        steps = self.v.blank("pbs").try_settings({"urls": sim.urls, "user": sim.user, "secret": SECRET, "only": "main\nwrong"})
        self.assertEqual([s["ok"] for s in steps], [True, True, True, None], steps)


class Protection(Virtual):
    def begin(self, targets=True):
        """Two clusters with the same numbers, and one backup server with a namespace for each."""
        self.pbs, self.y = self.backup()
        self.pbs.store("main")
        self.sims = {}
        for name in ("one", "two"):
            sim, x = self.cluster(Cluster(name))
            for i in range(100, 104):
                sim.guest(i, "%s-%d" % (name, i))
            if targets:
                sim.targets = [{"storage": "pbs", "type": "pbs", "server": "127.0.0.1", "datastore": "main", "namespace": name}]
            self.sims[name] = (sim, x)
        self.again()

    def again(self):
        for _, x in self.sims.values():
            self.read(x)
        self.v.db.write(("UPDATE part SET live = json_remove(live, '$.listed') WHERE service LIKE 'pbs-%' AND kind = 'cluster'", ()))
        self.read(self.y)
        self.found = protect.look(self.v, time.time())
        self.by = {r["name"]: r for r in self.found["rows"]}

    def test_every_status(self):
        self.begin()
        hour, day = 3600, 86400
        snap = lambda i, ago, **k: self.pbs.snap("main", "vm", i, ago, ns="one", **k)          # noqa: E731
        snap(100, 5 * hour, ok=True)
        snap(101, 3 * day)
        snap(102, 5 * hour, ok=False)
        for d in range(0, 40, 5):
            self.pbs.snap("main", "vm", 100, d * day + hour, ns="two")
        self.pbs.snap("main", "vm", 101, 5 * hour, ns="two", ok=True)["owner"] = "two@pbs!backup"
        self.pbs.task("backup", "main:vm/100", ago=60, status="interrupted")
        self.pbs.task("backup", "main:vm/101", ago=hour, status="connection error: broken pipe", user="two@pbs!backup")
        self.sims["two"][0].guests[102]["tags"] = "nobackup"
        self.v.rules.save({"default": "standard", "rules": [{"by": "tag", "value": "NoBackup", "policy": "excluded"}]})
        self.again()
        got = {n: r["status"] for n, r in self.by.items()}
        self.assertEqual(got, {"one-100": "protected", "one-101": "overdue", "one-102": "bad", "one-103": "never", "two-100": "unverified", "two-101": "failed", "two-102": "excluded", "two-103": "never"})
        self.assertIn("broken pipe", self.by["two-101"]["text"], "its owner says whose it was")
        self.assertIn("does not say which", self.by["one-100"]["text"], "the same owner writes for both, so nobody is blamed")
        self.assertEqual((self.by["one-100"]["how"], self.found["unsure"], self.found["orphans"]), ("storage", [], []))
        self.assertEqual(self.found["share"], round(100 * 2 / 7, 1))

    def test_the_same_number_is_never_guessed(self):
        self.begin(targets=False)
        self.pbs.snap("main", "vm", 100, 3600)
        self.pbs.snap("main", "vm", 101, 3600, text="two-101")
        self.again()
        self.assertEqual((self.by["one-100"]["status"], self.by["two-100"]["status"]), ("unknown", "unknown"))
        self.assertEqual((self.by["two-101"]["status"], self.by["two-101"]["how"], self.by["one-101"]["status"]), ("protected", "name", "never"))
        (group, ids), = self.found["unsure"]
        self.assertEqual(sorted(ids), sorted([self.by["one-100"]["id"], self.by["two-100"]["id"]]))
        protect.choose_pair(self.v.db, self.by["one-100"]["id"], group["id"], True, "admin", time.time())
        self.again()
        self.assertEqual((self.by["one-100"]["status"], self.by["one-100"]["how"], self.by["two-100"]["status"]), ("protected", "manual", "never"))

    def test_backups_of_a_guest_that_had_the_number_before(self):
        self.begin()
        self.pbs.snap("main", "vm", 100, 5 * 3600, ns="one")
        self.sims["one"][0].guests[100]["made"] = time.time() - 3600
        self.pbs.snap("main", "vm", 999, 5 * 3600, ns="one")
        for p in self.v.db.parts("guest"):
            self.v.db.write(("UPDATE part SET data = json_set(data, '$.read', 0) WHERE id = ?", (p["id"],)))
        self.again()
        self.assertEqual(self.by["one-100"]["status"], "never", "the new guest has no backup yet")
        self.assertEqual([b["data"]["id"] for b in self.found["orphans"]], ["999"])

    def test_without_a_backup_server_nothing_is_claimed(self):
        sim, x = self.cluster()
        sim.guest(100, "web")
        self.read(x)
        self.assertEqual([r["status"] for r in protect.look(self.v, time.time())["rows"]], ["unknown"])

    def test_policies(self):
        self.begin()
        r = self.v.rules
        r.save({"default": "own-1", "policies": {"own-1": {"name": "Twice a day", "hours": 13, "verify": 0}}})
        self.pbs.snap("main", "vm", 100, 14 * 3600, ns="one")
        self.again()
        self.assertEqual((self.by["one-100"]["status"], self.by["one-100"]["policy_name"]), ("overdue", "Twice a day"))
        protect.choose_policy(self.v.db, r, self.by["one-100"]["id"], "test", "admin", time.time())
        self.again()
        self.assertEqual((self.by["one-100"]["status"], self.by["one-100"]["policy_why"]), ("protected", "Chosen for this guest"))
        for bad in ({"default": "x"}, {"policies": {"own-1": {"name": "", "hours": 1, "verify": 0}}}, {"policies": {"critical": {"name": "a", "hours": 0, "verify": 0}}}, {"rules": [{"by": "color", "value": "x", "policy": "test"}]}, {"other": 1}, []):
            self.assertRaises(UserError, r.save, bad)

    def test_what_is_unusual(self):
        self.begin()
        for d, size in enumerate((30, 5, 5, 5, 5)):
            self.pbs.snap("main", "vm", 100, d * 86400 + 3600, ns="one", size=size << 30)
        for d in range(1, 7):
            self.pbs.task("backup", "main:vm/101", ago=d * 86400, lasted=4000 if d == 1 else 600)
        self.pbs.task("backup", "main:vm/102", ago=20 * 3600, status=None)
        self.v.db.write(("UPDATE part SET live = json_remove(live, '$.tasks_since') WHERE service LIKE 'pbs-%' AND kind = 'cluster'", ()))
        self.again()
        self.assertEqual(sorted(x["kind"] for x in protect.odd(self.v.db, self.v.db.parts("bgroup"), time.time())), ["size", "slow", "stuck"])


class Background(Virtual):
    def test_one_that_fails_does_not_stop_the_others(self):
        bad, x = self.cluster(Cluster("bad"))
        good, y = self.cluster(Cluster("good"))
        bad.ends[0].spoil = (200, {}, b"<html>not Proxmox</html>")
        self.links.tick(settings.current(), time.time())
        end = time.time() + 20
        while time.time() < end and not (x.state()["error"] and y.state()["worked"] and not x.busy and not y.busy):    # the round is written down after "worked"
            time.sleep(0.05)
        self.links.pool.stop()
        self.assertTrue(x.state()["error"])
        self.assertIsNone(y.state()["error"])
        rows = {r["id"]: r for r in linkhealth.view(self.links, time.time())}
        self.assertEqual((rows["pve-1"]["access"], rows["pve-2"]["access"]), ("Not known now", "Accepted"))
        self.assertGreater(rows["pve-2"]["got"], 3)


if __name__ == "__main__":
    unittest.main()
