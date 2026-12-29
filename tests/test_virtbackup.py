#!/usr/bin/env python3
"""Clusters, backup servers, policies and their history in a backup of NetMedic, and what a restore makes of them."""
import json
import os
import shutil
import sys
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netmedic import backup, protect, web  # noqa: E402
from netmedic.core import UserError  # noqa: E402
from sim_virtual import SECRET, Backup, Cluster  # noqa: E402
from test_virtual import Box  # noqa: E402
from test_virtwatch import Whole  # noqa: E402

PASSWORD = "a password for the backup"


class Kept(Whole):
    def setUp(self):
        super().setUp()
        self.a, self.p = Cluster(), Backup()
        self.addCleanup(self.p.close)
        self.a.guest(100, "shop")
        self.a.guest(101, "mail")
        self.p.store("main")
        self.p.snap("main", "vm", 100, 3600, text="another name")
        self.x = self.cluster(self.a, place="Hall")
        self.y = self.v.add("pbs", {"label": "Backup", "on": True, "urls": self.p.urls, "user": self.p.user, "secret": SECRET})
        self.sims.append(self.y)
        self.go(1)
        self.v.rules.save({"default": "standard", "policies": {}, "rules": [{"by": "name", "value": "test*", "policy": "test"}]})
        guest, group = self.id("guest", "mail"), self.v.db.parts("bgroup")[0]["id"]
        protect.choose_policy(self.v.db, self.v.rules, guest, "critical", "Ada", self.clock)
        protect.choose_pair(self.v.db, self.id("guest", "shop"), group, True, "Ada", self.clock)
        self.v.db.measure({(guest, "cpu"): 12.5}, self.clock)

    def id(self, kind, name, v=None):
        return next(p["id"] for p in (v or self.v).db.parts(kind) if p["name"] == name)

    def other(self, name):
        """Another installation that gets the backup."""
        folder = os.path.join(self.dir, "other")
        os.makedirs(folder, exist_ok=True)
        app = web.App("a long password", folder)
        self.addCleanup(app.links.stop)
        self.addCleanup(app.look.close)
        self.made.append(app.monitor)
        self.addCleanup(self.close, app.monitor)
        os.makedirs(app.backups.folder, exist_ok=True)
        shutil.copy(os.path.join(self.app.backups.folder, name), os.path.join(app.backups.folder, name))
        return app

    def test_the_safety_backup_keeps_the_tokens_sealed(self):
        name = self.app.backups.make("manual", False, False)
        safety = self.app.backups.restore(name, ["connections"], None, "Ada")["safety"]
        for root, _, files in os.walk(self.app.links.data):
            for f in files:
                path = os.path.join(root, f)
                texts = [open(path, "rb").read()]
                if zipfile.is_zipfile(path):
                    with zipfile.ZipFile(path) as z:
                        texts += [z.read(n) for n in z.namelist()]
                self.assertFalse([t for t in texts if SECRET.encode() in t], "the token lies readable in " + f)
        self.x.save({"on": False, "urls": "https://192.0.2.1:8006", "secret": "something else"})
        self.app.backups.restore(safety, ["connections"], None, "Ada")
        self.assertEqual([(x.on, x.set["secret"], x.addresses()) for x in self.v.all()], [(True, SECRET, self.a.urls.split()), (True, SECRET, self.p.urls.split())], "and it undoes everything")
        app = self.other(safety)                          # with another key it is not to be opened: somebody has to enter it again
        with mock.patch.object(Box, "open", side_effect=UserError("made with another key")):
            app.backups.restore(safety, ["connections"], None, "Ada")
        self.assertEqual([(x.on, x.set["secret"]) for x in app.links.virtual.all()], [(False, ""), (False, "")])

    @unittest.skipUnless(backup.Fernet, "cryptography is not installed")
    def test_on_another_server_with_the_password(self):
        name = self.app.backups.make("manual", True, True, PASSWORD)
        app = self.other(name)
        said = json.dumps(app.backups.preview(name, PASSWORD)) if hasattr(app.backups, "preview") else ""
        self.assertNotIn(SECRET, said)
        app.backups.restore(name, ["connections", "history"], PASSWORD, "Ada")
        v = app.links.virtual
        self.assertEqual([(x.name, x.on, x.set["label"], x.set["secret"]) for x in v.all()], [("pve-1", True, "sample", SECRET), ("pbs-1", True, "Backup", SECRET)])
        self.assertNotIn(SECRET, open(os.path.join(app.links.data, "pve-1.json"), encoding="utf-8").read(), "on the disk it is encrypted")
        self.assertEqual(v.rules.set["rules"][0]["value"], "test*")
        d = {r["name"]: r for r in protect.look(v, self.clock)["rows"]}
        self.assertEqual((d["mail"]["policy"], d["shop"]["how"]), ("critical", "manual"))
        self.assertEqual(len(v.db.curve(self.id("guest", "mail", v), "cpu", 0, self.clock + 86400)), 1)
        self.assertEqual(v.add("pve", None).name, "pve-2", "numbers go on")

    def test_without_the_secrets_they_are_off_until_somebody_enters_them(self):
        name = self.app.backups.make("manual", False, False)
        with zipfile.ZipFile(self.app.backups.path(name)) as z:
            self.assertFalse([n for n in z.namelist() if SECRET.encode() in z.read(n)])
            self.assertEqual(json.loads(z.read("manifest.json"))["format"], 6)
        app = self.other(name)
        app.backups.restore(name, ["connections"], None, "Ada")
        self.assertEqual([(x.name, x.on, x.set["urls"]) for x in app.links.virtual.all()], [("pve-1", False, self.x.set["urls"]), ("pbs-1", False, self.y.set["urls"])])

    def test_here_nothing_is_lost(self):
        name = self.app.backups.make("manual", False, False)
        new = self.v.add("pve", {"label": "later", "on": True, "urls": self.a.urls, "user": self.x.set["user"], "secret": SECRET})
        self.x.save({"label": "renamed"})
        self.v.rules.save({"default": "test", "policies": {}, "rules": []})
        protect.choose_policy(self.v.db, self.v.rules, self.id("guest", "mail"), None, "Ada", self.clock)
        self.app.backups.restore(name, ["connections"], None, "Ada")
        now = {x.name: x for x in self.v.all()}
        self.assertEqual((now["pve-1"].set["label"], now["pve-1"].on, now["pve-1"].set["secret"]), ("sample", True, SECRET))
        self.assertEqual((now[new.name].on, now[new.name].set["label"]), (False, "later"), "it is not in the backup: turned off, but not deleted")
        self.assertEqual((self.v.rules.set["default"], {r["name"]: r["policy"] for r in protect.look(self.v, self.clock)["rows"]}["mail"]), ("standard", "critical"))

    def test_a_backup_from_before_changes_nothing_about_them(self):
        content = {"services": {}, "links": [], "agents": [], "ports": []}
        self.app.links.restore(self.app.links.checked(content))
        self.assertEqual([x.on for x in self.v.all()], [True, True])
        self.assertEqual(self.v.rules.set["rules"][0]["value"], "test*")

    def test_odd_values_are_refused(self):
        good = self.app.links.for_backup(False)
        for change in ({"rules": {"default": "nothing"}}, {"numbers": {"pve": -1}}, {"policies": [{"service": "pve-1", "ref": 5, "policy": "x", "who": "", "time": 1}]}, {"pairs": [{}]}, {"more": 1}):
            with self.assertRaises(Exception):
                self.app.links.checked(dict(good, virtual=dict(good["virtual"], **change)))
        with self.assertRaises(Exception):
            self.app.links.checked(dict(good, services={"pve-0": {}}))


if __name__ == "__main__":
    unittest.main()
