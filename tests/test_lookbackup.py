#!/usr/bin/env python3
"""Backups of branding, dashboards, wallboards, the network map, the status page and the notes about devices."""
import base64
import json
import os
import sqlite3
import sys
import time
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_look  # noqa: E402
import test_manage  # noqa: E402
from netmedic import backup, bell, boards, branding, dashstore, devices, lookbackup, profile, statuspage, termstore, topology, wallboards, web  # noqa: E402
from netmedic.core import UserError  # noqa: E402
from netmedic.permissions import person  # noqa: E402
from test_monitor import START, Base  # noqa: E402

ALL = [k for k, _ in lookbackup.PARTS]
MARK = "5e" * 32


class Look(Base):
    config = {"timezone": "Europe/Berlin", "monitor": False}
    PASSWORD = test_manage.Backup.PASSWORD
    forge, refused, content, bytes_of = test_manage.Backup.forge, test_manage.Backup.refused, test_manage.Backup.content, test_manage.Backup.bytes_of

    def setUp(self):
        super().setUp()
        self.app = self.start()
        self.db, self.admin, self.ann = self.app.look.db, person("administrator", "administrator"), person("Ann", "technician")

    def start(self):
        app = web.App("a long password", self.dir)
        self.addCleanup(self.close, app.monitor)
        self.addCleanup(app.links.stop)
        self.addCleanup(app.look.close)
        return app

    def fill(self):
        """Something of everything."""
        app, db, now = self.app, self.db, time.time()
        store = app.monitor.store
        devices.save(store, {"name": "Core switch", "category": "switch", "address": "192.0.2.77"}, now=START)
        devices.save(store, {"name": "Printer", "category": "printer", "address": "192.0.2.78"}, now=START)
        store.write(("INSERT INTO device_net (device, born, given, time, url) SELECT id, created, '192.0.2.78', 5, 'https://192.0.2.78:8443/' FROM device WHERE id = 2", ()))
        store.write(("INSERT INTO cases (id, site, root, name, part, start) VALUES (5, 0, 'internet', 'Internet', 'internet', ?)", (now - 600,)))
        branding.save(db, {"organization": "Example Organization", "accent": "#106e5a", "phone": "555 0100"})
        branding.upload(db, "logo", test_look.png())
        self.mine = boards.create(db, self.ann, {"name": "My morning", "plan": "helpdesk"})
        self.mine = self.mine["id"] if isinstance(self.mine, dict) else self.mine
        boards.share(db, self.ann, self.mine, {"on": True})
        self.house = boards.share(db, self.admin, self.mine, {"on": True, "audience": "technical"})
        boards.choose(db, self.ann, {"id": str(self.mine)})
        bell.wish(app, "Ann", {0: "Here"}, {"least": "problem", "sites": [0]})
        self.wall = wallboards.save(app, self.admin, {"name": "Entrance", "data": {"boards": [str(self.house), "helpdesk"], "shows": ["devices"]}})
        self.screen(self.wall, MARK)
        self.box = topology.node(app, self.admin, {"name": "Box of the provider", "kind": "router", "location": "Cellar"}, now)
        topology.connect(app, self.admin, {"a": "node:%d" % self.box, "b": "device:1", "label": "fiber", "speed": 1000.0}, now)
        topology.call_it(app, self.admin, {"node": "device:1", "kind": "core"}, now)
        topology.arrange(db, self.admin, {"group": "", "places": {"device:1": [10, 20.5]}, "shared": True})
        db.write(("INSERT INTO dependency (id, child, parent, way, need, note, who, time) VALUES (3, 'device:2', 'device:1', 'power', 'one', 'By hand', 'ada', ?)", (now,)))
        statuspage.save(db, {"audience": "people", "title": "How it is going"})
        statuspage.offer(app, {"name": "Internet", "icon": "globe", "parts": ["internet"]})
        self.news = statuspage.announce(app, self.admin, {"title": "The internet is slow", "offers": [1], "incident": 5, "start": now - 60}, now)
        statuspage.add_update(db, self.news, {"text": "We are working on it."}, now)
        profile.remark(app, self.ann, 1, {"text": "The fan is loud"}, now)
        db.write(("INSERT INTO gauge VALUES (1, 'cpu', ?, ?, 2, 60, 40)", (int(START), float(START))))

    def screen(self, wall, mark):
        self.db.write(("INSERT INTO display (wall, mark, name, browser, created, seen) VALUES (?, ?, 'TV', 'Firefox', 1, 1)", (wall, mark)))

    def ruin(self):
        """Everything different."""
        app, db = self.app, self.db
        branding.save(db, {"organization": "Another"})
        branding.remove(db, "logo")
        branding.upload(db, "favicon", test_look.png(32, 32))
        boards.save(db, self.ann, self.mine, {"name": "Changed", "data": {"widgets": []}, "version": db.one("SELECT version FROM board WHERE id = ?", self.mine)["version"]})
        boards.create(db, self.admin, {"name": "New one"})
        boards.choose(db, self.ann, {"id": ""})
        wallboards.delete(app, self.wall)
        self.screen(wallboards.save(app, self.admin, {"name": "Workshop", "data": {"boards": ["helpdesk"]}}), "77" * 32)
        topology.remove(app, self.box)
        db.write(("DELETE FROM dependency", ()))
        topology.arrange(db, self.admin, {"group": "", "shared": True})
        statuspage.save(db, {"title": "Other", "audience": "private"})
        statuspage.take_away(db, 1)
        statuspage.withdraw(db, self.news)
        db.write(("DELETE FROM remark", ()))

    def state(self):
        """Everything that a safety backup holds, without what a restore always makes new."""
        return json.loads(json.dumps({p: c for p, c in lookbackup.collect(self.app, True).items()}))

    def parts(self, name, **more):
        return {p["part"]: p for p in self.app.backups.preview(name, **more)["parts"]}

    def test_there_and_back(self):
        self.fill()
        b, before = self.app.backups, self.state()
        name = b.make()
        self.assertNotIn(MARK.encode(), self.content(name), "whoever has the key of a screen sees the wallboard")
        self.assertEqual([p["changes"] + p["warnings"] for p in self.parts(name).values()], [[]] * 12)
        self.ruin()
        changed = self.state()
        p = self.parts(name)
        self.assertEqual(p["branding"]["changes"], ["Added: logo", "Removed: small picture in the browser tab", "The names, texts and colors"])
        self.assertEqual(p["boards"]["changes"], ["Changed: dashboard My morning, wallboard Entrance", "Removed: dashboard New one", "What people chose for themselves"])
        self.assertEqual(p["map"]["changes"], ["Added: Box of the provider", "Connections entered by hand: 1, now 0", "Where things are drawn", "Dependencies entered by hand: 1, now 0"])
        self.assertEqual(p["statuspage"]["changes"], ["Added: service Internet, announcement The internet is slow", "The settings of the page"])
        self.assertEqual(p["devices"]["changes"], ["Notes about devices: 1, now 0"])
        self.assertEqual(self.state(), changed, "looking changes nothing")
        done = b.restore(name, ALL + ["devices"], None, "Ada")
        after = self.state()
        self.assertEqual([s["mark"] for s in after["boards"]["look/boards.json"].pop("screens")], ["77" * 32], "a screen stays connected while its wallboard is there")
        before["boards"]["look/boards.json"].pop("screens")
        self.assertEqual(after, before)
        self.assertGreater(self.db.one("SELECT version FROM board WHERE id = ?", self.mine)["version"], 2, "an open page notices that it is another one")
        self.assertEqual((branding.public(self.db)["organization"], branding.load(self.db, "logo")[1], statuspage.conf(self.db)["title"]), ("Example Organization", test_look.png(), "How it is going"), "nothing old is remembered")
        self.assertEqual(boards.first(self.db, self.ann), str(self.mine))
        boards.share(self.db, self.ann, self.mine, {"on": True})
        self.assertEqual(boards.share(self.db, self.admin, self.mine, {"on": True}), self.house, "the shared copy still belongs to its dashboard")
        b.restore(done["safety"], ALL + ["devices"], None, "Ada")
        again = self.state()
        self.assertEqual(again, changed, "and everything back, with the screens")

    @unittest.skipUnless(termstore.Fernet, "needs the package cryptography")
    def test_the_terminal(self):
        """Connections and logins of the Live Terminal: a login is never readable in the file, and it works elsewhere only from an encrypted backup."""
        app, b, secret = self.app, self.app.backups, "a-secret-of-the-switch"
        plain = b.make()
        devices.save(app.monitor.store, {"name": "Core switch", "category": "switch", "address": "192.168.50.20"}, now=START)
        t = app.terminal.db()
        login = t.save_credential(self.admin, None, "Switches", "password", {"password": secret}, "", False, ["*"], 1000)
        key = t.save_connection(self.admin, None, t.clean({"name": "Core", "folder": "", "port": 22, "user": "ops", "people": ["*"], "idle": 0, "longest": 0}), 1, START, login, 1000)
        names = {"plain": b.make(), "locked": b.make(private=True, password=self.PASSWORD)}
        token = t.credentials()[login]["secret"]
        for word in (secret, token, t.vault.key()):
            self.assertNotIn(word.encode(), self.content(names["plain"]))
        self.assertNotIn(secret.encode(), self.bytes_of(os.path.join(b.folder, names["locked"])))
        self.assertNotIn("terminal", self.parts(plain))
        for name, password, works in (("plain", None, True), ("locked", self.PASSWORD, True)):          # on the same server
            t.drop_connection(key)
            self.assertEqual(self.parts(names[name], password=password)["terminal"]["changes"], ["Added: Core"])
            b.restore(names[name], ["terminal"], password, "Ada")
            self.assertEqual(bool(t.vault.readable(t.credentials()[login]["secret"])), works, name)
            self.assertEqual(t.connection(key)["name"], "Core")
        for name, password, works in (("plain", None, False), ("locked", self.PASSWORD, True)):        # on another server, with a key of its own
            t.replace(t.checked({"credentials": [], "connections": [], "presets": [], "marks": []}))
            os.unlink(os.path.join(self.dir, "terminal.key"))
            t.save_credential(self.admin, None, "Other", "password", {"password": "x"}, "", False, ["*"], 1)
            self.assertEqual(bool(self.parts(names[name], password=password)["terminal"]["warnings"]), not works, name)
            b.restore(names[name], ["terminal"], password, "Ada")
            token = t.credentials()[login]["secret"]
            self.assertEqual(t.vault.open(token) if works else token, {"password": secret} if works else "")

    def test_what_was_never_used_is_not_in_a_backup(self):
        name = self.app.backups.make()
        self.assertEqual(set(self.parts(name)) & set(ALL), set())
        with self.opened(name) as z:
            self.assertEqual(json.loads(z.read("manifest.json").decode())["format"], 2, "version 1.7 can read it")
        devices.save(self.app.monitor.store, {"name": "Printer"}, now=START)
        profile.remark(self.app, self.ann, 1, {"text": "Out of paper"}, START + 1)
        with self.opened(self.app.backups.make()) as z:
            self.assertEqual(json.loads(z.read("manifest.json").decode())["format"], 4)
        branding.save(self.db, {"organization": "Later"})
        self.assertRaises(UserError, self.app.backups.restore, name, ["branding"], None, "Ada")
        self.app.backups.restore(name, ["devices"], None, "Ada")
        self.assertEqual(self.db.one("SELECT count(*) AS n FROM remark")["n"], 1, "a backup from before there were notes does not delete them")

    def opened(self, name):
        return zipfile.ZipFile(self.app.backups.path(name))

    def test_the_file_cannot_be_used(self):
        with mock.patch.object(dashstore, "Dash", side_effect=UserError("written by a newer version")):
            self.app.look.close()
            name = self.app.backups.make(history=True)
        self.assertEqual(set(self.parts(name)) & set(ALL), set())
        self.assertIn("settings", self.parts(name))

    def test_keys_of_screens(self):
        self.fill()
        b = self.app.backups
        plain = b.make()
        wallboards.delete(self.app, self.wall)
        self.assertEqual(self.parts(plain)["boards"]["warnings"], ["The screens of these wallboards have to be connected again, because the backup does not contain their keys: Entrance"])
        b.restore(plain, ["boards"], None, "Ada")
        self.assertEqual(self.db.all("SELECT * FROM display"), [])
        self.screen(wallboards.save(self.app, self.admin, {"name": "Second", "data": {"boards": ["helpdesk"]}}), "77" * 32)
        self.assertEqual(self.parts(plain)["boards"]["warnings"], ["Connected screens that lose their wallboard: 1"])
        if not backup.Fernet:
            self.skipTest("the library for encryption is not installed")
        sealed = b.make(private=True, password=self.PASSWORD)
        self.db.write(("DELETE FROM display", ()))
        self.assertIn("Connected screens: 1, now 0", self.parts(sealed, password=self.PASSWORD)["boards"]["changes"])
        b.restore(sealed, ["boards"], self.PASSWORD, "Ada")
        self.assertEqual([r["mark"] for r in self.db.all("SELECT mark FROM display")], ["77" * 32])

    def test_a_status_page_that_everybody_can_open(self):
        self.fill()
        statuspage.save(self.db, {"audience": "everyone"})
        name = self.app.backups.make()
        self.assertEqual(self.parts(name)["statuspage"]["warnings"], [])
        statuspage.save(self.db, {"audience": "private"})
        self.assertIn("without signing in", self.parts(name)["statuspage"]["warnings"][0])

    def test_the_number_of_an_incident_can_mean_another_one(self):
        self.fill()
        name, store = self.app.backups.make(), self.app.monitor.store
        incident = lambda: self.db.one("SELECT incident FROM announcement")["incident"]
        self.app.backups.restore(name, ["statuspage"], None, "Ada")
        self.assertEqual(incident(), 5)
        store.write(("UPDATE cases SET start = start - 5000 WHERE id = 5", ()))            # as on another server
        self.app.backups.restore(name, ["statuspage"], None, "Ada")
        self.assertIsNone(incident())

    def test_the_history_changes_what_the_numbers_mean(self):
        self.fill()
        b, store = self.app.backups, self.app.monitor.store
        same = b.make(history=True)
        self.db.write(("UPDATE wall SET quiet = '[5]'", ()), ("INSERT INTO snooze VALUES ('ann', 'incident:5', 9e9)", ()), ("DELETE FROM gauge", ()), ("INSERT INTO gauge VALUES (1, 'cpu', 7, 7, 1, 1, 1)", ()))
        with self.opened(same) as z:
            where = os.path.join(self.dir, "look-into.db")
            with open(where, "wb") as f:
                f.write(z.read("history/dash.db"))
            db = sqlite3.connect(where)
            self.assertEqual([db.execute("SELECT count(*) FROM " + t).fetchone()[0] for t in ("gauge", "board", "display", "asset", "person", "remark", "kept")], [1, 0, 0, 0, 0, 0, 0], "only the measurements")
            db.close()
            self.assertNotIn(MARK.encode(), self.bytes_of(where))
        self.assertIn("The recorded processor and memory load of devices is replaced as well", self.parts(same)["history"]["changes"])
        b.restore(same, ["history"], None, "Ada")
        self.assertEqual([self.db.one("SELECT quiet FROM wall")["quiet"], self.db.all("SELECT * FROM snooze"), self.db.one("SELECT incident FROM announcement")["incident"]], ["[]", [], 5], "nothing is hidden by an old number")
        self.assertEqual([(g["start"], g["total"]) for g in self.db.all("SELECT * FROM gauge")], [(int(START), 60)])
        store = self.app.monitor.store
        store.write(("UPDATE cases SET start = start + 100 WHERE id = 5", ()))
        b.restore(same, ["history"], None, "Ada")
        self.assertIsNone(self.db.one("SELECT incident FROM announcement")["incident"])
        self.assertEqual(self.db.one("SELECT count(*) AS n FROM board")["n"], 2, "the dashboards are not history")

    def test_a_restore_that_fails_puts_it_back(self):
        self.fill()
        name = self.app.backups.make()
        self.ruin()
        changed, real, calls = self.state(), self.app.reload, []

        def fails():
            calls.append(1)
            if len(calls) == 1:
                raise OSError("the disk is full")
            real()
        with mock.patch.object(self.app, "reload", fails), self.assertRaises(UserError) as e:
            self.app.backups.restore(name, ALL + ["devices"], None, "Ada")
        self.assertIn("everything was put back", str(e.exception))
        self.assertEqual(self.state(), changed)

    def test_strange_content(self):
        self.fill()
        b, before = self.app.backups, self.state()
        name = b.make()
        with self.opened(name) as z:
            files = {n: json.loads(z.read(n).decode()) for n in z.namelist() if n.startswith("look/")}
        self.assertEqual(sorted(files), ["look/boards.json", "look/branding.json", "look/map.json", "look/remarks.json", "look/status.json"])

        def bent(file, change):
            x = json.loads(json.dumps(files[file]))
            change(x)
            return self.forge(name, files={file: x})
        svg = base64.b64encode(b"<svg xmlns='http://www.w3.org/2000/svg'><script>1</script></svg>").decode()
        for file, change in (("branding", lambda x: x["values"].update(accent="red;}")), ("branding", lambda x: x["values"].update(portal="javascript:alert(1)")), ("branding", lambda x: x["pictures"].update(logo=svg)), ("branding", lambda x: x["pictures"].update(logo="%%")),
                             ("branding", lambda x: x["pictures"].update(other=x["pictures"]["logo"])), ("branding", lambda x: x.pop("values")), ("boards", lambda x: x["boards"][0].update(owner="Ann")), ("boards", lambda x: x["boards"][0].update(shared="x")),
                             ("boards", lambda x: x["boards"][0]["data"].update(refresh=1)), ("boards", lambda x: x["boards"].append(x["boards"][0])), ("boards", lambda x: x["walls"][0]["data"].update(boards=["../x"])), ("boards", lambda x: x["walls"][0]["data"].update(shows=["passwords"])),
                             ("boards", lambda x: x.update(screens=[{"id": 1, "wall": 1, "mark": "x", "name": "", "browser": "", "created": 1, "seen": 1}])), ("boards", lambda x: x["people"].append({"user": "ann", "key": "notices", "value": {"least": "x"}})),
                             ("map", lambda x: x["nodes"][0].update(kind="x")), ("map", lambda x: x["edges"][0].update(a="x:1")), ("map", lambda x: x["edges"][0].update(speed="1")), ("map", lambda x: x["places"][0].update(x=float("1e9"))), ("map", lambda x: x["places"][0].update(layout="x")),
                             ("status", lambda x: x["page"].update(audience="world")), ("status", lambda x: x["offers"][0].update(name="Server 192.168.1.10")), ("status", lambda x: x["offers"][0].update(state="x")), ("status", lambda x: x["news"][0].update(start="now")),
                             ("status", lambda x: x["news"][0]["updates"][0].update(text="see 10.0.0.1")), ("remarks", lambda x: x[0].update(device="1")), ("remarks", lambda x: x[0].update(text="x" * 3000)), ("remarks", lambda x: x.append(1))):
            self.refused(bent("look/%s.json" % file, change), "is not valid")
        self.refused(self.forge(name, files={"look/other.json": {}}), "does not belong there")
        self.refused(self.forge(b.make(history=True), lambda m: m.update(look=dashstore.Dash.schema + 1)), "newer NetMedic")
        found = b.preview(bent("look/boards.json", lambda x: (x["boards"][0]["data"]["widgets"].append({"id": "w99", "kind": "from-the-future", "w": 1}), x["people"].append({"user": "ann", "key": "from-the-future", "value": 1}))))
        self.assertEqual(found["notes"], ["Widgets that this version does not know are left out: from-the-future."])
        self.assertEqual(self.state(), before)


if __name__ == "__main__":
    unittest.main()
