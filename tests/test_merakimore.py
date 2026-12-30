#!/usr/bin/env python3
"""Cisco Meraki in the widgets, reports, backups and the Integration Health Center, and with a large network."""
import json
import os
import shutil
import sys
import time
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netmedic import backup, boardplans, linkhealth, lookroutes, merakiview, reporting, tracing, web, widgets  # noqa: E402
from netmedic.core import UserError  # noqa: E402
from netmedic.permissions import person  # noqa: E402
from sim_meraki import KEY, MX1, PRINTER, SW1  # noqa: E402
from test_merakilink import Office  # noqa: E402
from test_virtpages import Call  # noqa: E402
from test_virtwatch import ADMIN, Box  # noqa: E402

KINDS = [k for k, x in widgets.KINDS.items() if x["section"] == "Cisco Meraki"]
REPORTS = ["meraki-devices", "meraki-ports", "meraki-wan", "meraki-wifi", "meraki-alerts", "meraki-failures"]
PASSWORD = "a long enough password"


class Widgets(Office):
    def ask(self, kind, who=ADMIN, **options):
        w = widgets.clean_widget({"kind": kind, "options": options, "filter": {}}, 1)
        out = widgets.make(widgets.Round(self.app, who, self.clock), w)
        self.assertNotEqual(out["shape"], "failed", kind)
        self.assertNotIn(KEY, json.dumps(out))
        return out

    def test_without_meraki_each_says_so(self):
        self.assertEqual(len(KINDS), 6)
        self.x.save({"on": False})
        for k in KINDS:
            self.assertEqual((self.ask(k)["shape"], self.ask(k)["link"]), ("off", "#/settings/connections?show=meraki"), k)

    def test_all_of_them(self):
        self.go(2)
        got = {k: self.ask(k) for k in KINDS}
        self.assertFalse([k for k, x in got.items() if x["shape"] == "off"])
        self.assertEqual([x["value"] for x in got["mstate"]["figures"]], ["3 of 3", "3 of 3", "2 of 2"])
        self.assertTrue(got["mstate"]["good"] and got["mvpn"]["good"])
        self.assertEqual(got["mwan"]["figures"][0]["value"], "5 of 5")
        self.assertEqual(self.ask("mwifi", what="busy")["unit"], "%")
        self.assertEqual(self.ask("mstate", network="branch north")["figures"][0]["value"], "1 of 1")
        self.assertIn("no network", self.ask("mstate", network="nowhere")["text"])
        self.g.devices[SW1]["status"] = "offline"
        self.go(1)
        self.assertEqual(self.ask("mstate")["rows"][0]["title"], "Core switch")

    def test_the_dashboard(self):
        w = boardplans.widgets_of(boardplans.BY_ID["meraki"], set(KINDS), widgets.clean_widget)
        self.assertEqual({x["kind"] for x in w}, set(KINDS))

    def test_who_may(self):
        self.go(1)
        for k in KINDS:
            self.assertEqual(self.ask(k, dict(ADMIN, can=ADMIN["can"] - {"devices"}))["shape"], "off")


class Reports(Office):
    def make(self, kind, **get):
        r = reporting.make(self.app, ADMIN, kind, lambda f: get.get(f, "0" if f == "hide" else ""), self.clock)
        self.assertNotIn(KEY, json.dumps(r))
        return r, json.dumps(r)

    def test_every_kind(self):
        names = lambda: [k["id"] for k in reporting.catalog(self.app, ADMIN, self.clock)["kinds"] if k["id"].startswith("meraki-")]          # noqa: E731
        self.assertEqual(names(), [])
        self.go(3)
        self.assertEqual(names(), REPORTS)
        for k in REPORTS:
            r, text = self.make(k, period="7d")
            self.assertNotRegex(text, r"\bNone\b|\bnan\b|%s|%d", k)
            self.assertTrue(r["values"] and r["sections"], k)
        self.assertIn("Q2AA-0001-0001", self.make("meraki-devices")[1])
        self.assertIn("WAN1", self.make("meraki-wan", period="7d")[1])
        self.assertRaises(UserError, reporting.make, self.app, person("t", "standard"), "meraki-devices", lambda f: "", self.clock)

    def test_a_failure_is_in_the_report(self):
        self.go(2)
        next(u for u in self.g.devices[MX1]["uplinks"] if u["interface"] == "wan1")["status"] = "failed" if "uplinks" in self.g.devices[MX1] else ""
        self.go(3)
        self.assertRegex(self.make("meraki-wan", period="7d")[1], "failure, .{3,40} was the longest unavailable")


class Health(Office):
    def test_what_is_shown(self):
        self.device("Hall printer", mac=PRINTER)
        self.go(1)
        c = next(r for r in linkhealth.view(self.links, self.clock) if r["id"] == "meraki")["cloud"]
        self.assertEqual((c["orgs"], c["nets"], c["devices"], c["ports"], c["clients"], c["known"], c["joined"]), (2, 2, 8, 72, 4, 1, 0))
        self.assertGreater(c["usage"]["day"], 10)
        self.assertFalse([j for j in c["jobs"] if j["failed"] or j["old"]])
        self.assertIn("Clients", [j["title"] for j in c["jobs"]])
        c = next(r for r in linkhealth.view(self.links, self.clock + 9e5) if r["id"] == "meraki")["cloud"]
        self.assertTrue(all(j["old"] for j in c["jobs"]), "after days without a reading everything is out of date")
        self.assertNotIn(KEY, json.dumps(c))


class Kept(Office):
    def other(self, name):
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

    def test_without_a_password_no_key_and_no_names(self):
        self.go(2)
        user = next(c["user"] for c in self.x.db.all("SELECT user FROM client WHERE user != ''"))
        name = self.app.backups.make("manual", True, False)
        with zipfile.ZipFile(self.app.backups.path(name)) as z:
            self.assertEqual(json.loads(z.read("manifest.json"))["format"], 7)
            self.assertIn("history/meraki.db", z.namelist())
            for n in z.namelist():
                self.assertNotIn(KEY.encode(), z.read(n), n)
            self.assertNotIn(user.encode(), z.read("history/meraki.db"))
        self.assertTrue(self.x.db.one("SELECT 1 AS x FROM client WHERE user != ''"), "here they stay")
        app = self.other(name)
        app.backups.restore(name, ["connections", "history"], None, "Ada")
        x = app.links.services["meraki"]
        self.assertEqual((x.on, x.set["key"], len(x.parts("dev"))), (False, "", 8))
        x.close()

    @unittest.skipUnless(backup.Fernet, "cryptography is not installed")
    def test_with_a_password(self):
        self.go(2)
        name = self.app.backups.make("manual", True, True, PASSWORD)
        app = self.other(name)
        app.backups.restore(name, ["connections", "history"], PASSWORD, "Ada")
        x = app.links.services["meraki"]
        self.assertEqual((x.on, x.set["key"], len(x.parts("port"))), (True, KEY, 72))
        self.assertTrue(x.db.one("SELECT 1 AS x FROM client WHERE user != ''"))
        x.close()

    def test_the_safety_backup_keeps_the_key_sealed(self):
        name = self.app.backups.make("manual", False, False)
        safety = self.app.backups.restore(name, ["connections"], None, "Ada")["safety"]
        for root, _, files in os.walk(self.app.links.data):
            for f in files:
                path = os.path.join(root, f)
                with open(path, "rb") as opened:
                    texts = [opened.read()]
                if zipfile.is_zipfile(path):
                    with zipfile.ZipFile(path) as z:
                        texts += [z.read(n) for n in z.namelist()]
                self.assertFalse([t for t in texts if KEY.encode() in t], "the key lies readable in " + f)
        self.x.save({"on": False, "key": "f" * 40})
        self.app.backups.restore(safety, ["connections"], None, "Ada")
        self.assertEqual((self.x.on, self.x.set["key"]), (True, KEY), "and it undoes everything")
        app = self.other(safety)                           # sealed with the key of another server
        with mock.patch.object(Box, "open", side_effect=UserError("made with another key")):
            app.backups.restore(safety, ["connections"], None, "Ada")
        x = app.links.services["meraki"]
        self.assertEqual((x.on, x.set["key"]), (False, ""))

    def test_a_backup_from_before_leaves_it_alone(self):
        self.app.links.restore(self.app.links.checked({"services": {}, "links": [], "agents": [], "ports": []}))
        self.assertEqual((self.x.on, self.x.set["key"]), (True, KEY))


class Large(Office):
    def test_a_large_network(self):
        """100 switches with 48 ports, 100 access points, 5,000 clients. What people wait for has to be quick."""
        g, put = self.g, []
        sw, ap = g.devices[SW1], next(d for d in g.devices.values() if d["productType"] == "wireless")
        self.go(1)
        db, now = self.x.db, self.clock
        have = {k: {p["ref"]: p for p in db.parts(k)} for k in ("dev", "port")}
        model, port = have["dev"][SW1], next(p for p in have["port"].values() if p["data"]["serial"] == SW1 and p["live"].get("status") == "connected")
        air = next(p for p in have["dev"].values() if p["data"]["type"] == "wireless")
        rows, ports = {p["ref"]: (p["name"], p["data"], p["live"]) for p in have["dev"].values()}, {r: (p["name"], p["data"], p["live"]) for r, p in have["port"].items()}
        for i in range(100):
            s = "Q2ZZ-%04d-0001" % i
            rows[s] = ("Switch %03d" % i, dict(model["data"], serial=s, mac="02:00:00:01:00:%02x" % i), model["live"])
            rows["Q2ZY-%04d-0001" % i] = ("AP %03d" % i, dict(air["data"], mac="02:00:00:02:00:%02x" % i), air["live"])
            for n in range(1, 49):
                ports["%s/%d" % (s, n)] = ("Port %d" % n, dict(port["data"], serial=s, port=str(n)), dict(port["live"], near=None))
            put += [("INSERT INTO wire (net, a, aport, b, bport, bname, how, seen) VALUES ('N_1', ?, '48', ?, ?, '', 'LLDP', ?)", (s, SW1, str(i % 16 + 1), now)), ("INSERT INTO wire (net, a, aport, b, bport, bname, how, seen) VALUES ('N_1', ?, ?, ?, '48', '', 'LLDP', ?)", (SW1, str(i % 16 + 1), s, now))]
        db.keep("meraki", "dev", rows, now)
        db.keep("meraki", "port", ports, now)
        one = dict(db.one("SELECT * FROM client WHERE mac = ?", PRINTER))
        for i in range(5000):
            c = dict(one, mac="02:00:00:%02x:%02x:03" % (i // 256, i % 256), ref="k%d" % i, name="PC-%04d" % i, ip="198.51.100.%d" % (i % 250), serial="Q2ZZ-%04d-0001" % (i % 100), port=str(i // 100 % 47 + 1), online=1)
            put.append(("INSERT INTO client (%s) VALUES (%s)" % (", ".join(c), ", ".join("?" * len(c))), tuple(c.values())))
        db.write(*put)
        self.assertTrue(sw and ap)
        took = {}

        def timed(what, make):
            start = time.monotonic()
            out = make()
            took[what] = time.monotonic() - start
            return out
        v = lambda: merakiview.View(self.app, self.clock, True)          # noqa: E731
        self.assertEqual(timed("overview", lambda: v().overview({}))["sums"]["ports"], 72 + 4800)
        self.assertEqual(timed("clients", lambda: v().client_page({"q": "pc-00"}, "name", 0))["total"], 100)
        self.assertTrue(timed("switch", lambda: v().one(next(p["id"] for p in db.parts("dev") if p["ref"] == "Q2ZZ-0007-0001"))))
        found = timed("search", lambda: lookroutes.finder.search(Call(self.app, ADMIN, "", {}, None, self.clock), "02 00 00 01 00 03"))
        self.assertTrue(found["groups"])
        mac = "02:00:00:03:03:03"
        with mock.patch.object(self.app.look.shelf, "get", lambda key, keep, make: make()):
            way = timed("trace", lambda: tracing.trace(self.app, ADMIN, ("N_1", mac), self.clock))
        self.assertTrue(way["complete"], [h["name"] for h in way["hops"]])
        for k in KINDS:
            timed("widget " + k, lambda: widgets.make(widgets.Round(self.app, ADMIN, self.clock), widgets.clean_widget({"kind": k, "options": {}, "filter": {}}, 1)))          # noqa: B023
        print("large:", ", ".join("%s %.2f s" % x for x in took.items()), file=sys.stderr)
        self.assertLess(max(took.values()), 5, took)


if __name__ == "__main__":
    unittest.main()
