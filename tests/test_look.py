#!/usr/bin/env python3
"""What version 1.8 shows and how: branding, search, dashboards with their widgets, and wallboards. Against a running server."""
import json
import os
import re
import sqlite3
import struct
import sys
import time
import unittest
import zlib
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netmedic import boardplans, boards, branding, dashstore, wallboards, widgets  # noqa: E402
from netmedic.core import UserError  # noqa: E402
from netmedic.permissions import person  # noqa: E402
from test_signin import Helpers  # noqa: E402

ADDRESS, PERSON = "192.0.2.77", "Dora Example"


def read(name):
    with open(os.path.join(os.path.dirname(branding.__file__), "webui", name), encoding="utf-8") as f:
        return f.read()


def png(wide=16, high=16):
    part = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)
    return b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", wide, high, 8, 0, 0, 0, 0)) + part(b"IDAT", zlib.compress(b"\0" * (wide + 1) * high)) + part(b"IEND", b"")


class Look(Helpers):
    """One server with two other locations, incidents and devices."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        now, db = time.time(), sqlite3.connect(os.path.join(cls.dir, "monitor.db"), timeout=10)
        with db:
            for n, name, department in ((1, "Berlin", "Sales"), (2, "Paris", "Support")):
                db.execute("INSERT INTO site (id, name, key, created, department) VALUES (?, ?, 'aa', ?, ?)", (n, name, now, department))
            for cid, site, end in ((1, 0, None), (2, 1, None), (3, 2, now - 60), (4, 2, None)):
                db.execute("INSERT INTO cases (id, site, root, name, part, start, end) VALUES (?, ?, 'internet', 'Internet', 'internet', ?, ?)", (cid, site, now - 600 - cid, end))
            for n, (name, category, address, place) in enumerate((("Core switch", "switch", ADDRESS, "Cellar"), ("Copier", "printer", "192.0.2.78", "Hall")), 1):
                db.execute("INSERT INTO device (id, name, category, address, mac, location, department, state, source, created) VALUES (?, ?, ?, ?, ?, ?, 'IT', 'known', 'hand', ?)", (n, name, category, address, "00:00:5e:00:53:0%d" % n, place, now))
        db.close()

    def board(self, cookie=None, **body):
        return self.ok("POST", "/api/boards", body, cookie)

    def forget(self, d, cookie=None):
        self.addCleanup(self.call, "DELETE", "/api/boards/%d" % d["id"], None, cookie or self.cookie)
        return d

    def ask(self, kind, cookie=None, common=None, have=None, **more):
        body = {"widgets": [dict({"id": "w1", "kind": kind}, **more)], "filter": common or {}}
        return self.ok("POST", "/api/widgets", dict(body, **({"have": have} if have else {})), cookie)["widgets"]["w1"]


class Branding(Look):
    def tearDown(self):
        self.call("DELETE", "/api/brand", None, self.cookie)

    def test_it_is_empty_until_somebody_fills_it_in(self):
        b = self.ok("GET", "/api/session")["brand"]
        self.assertEqual((b["name"], b["organization"], b["own"], b["colors"], b["contact"]), ("NetMedic", "", False, None, {"phone": "", "email": "", "portal": "", "hours": ""}))

    def test_names_and_color(self):
        self.ok("POST", "/api/brand", {"organization": "Example Office", "app_name": "Office Net", "accent": "#FFD400", "email": "it@example.com", "portal": "https://help.example.com"})
        status, data, _ = self.call("GET", "/api/session")                                # also before signing in
        b = json.loads(data)["brand"]
        self.assertEqual((status, b["name"], b["organization"], b["contact"]["email"]), (200, "Office Net", "Example Office", "it@example.com"))
        sheet = self.call("GET", "/brand.css")
        self.assertEqual((sheet[0], sheet[2].getheader("Content-Type")), (200, "text/css; charset=utf-8"))
        self.assertRegex(sheet[1].decode(), r"--accent:#[0-9a-f]{6}")
        for theme, grounds in branding.SURFACES.items():                                   # a bright yellow becomes dark enough to be read
            c = b["colors"][theme]
            self.assertTrue(all(branding.contrast(c["accent"], g) >= 4.5 for g in grounds + (c["soft"],)), theme)
            self.assertGreaterEqual(branding.contrast(c["accent"], c["text"]), 4.5)
        self.ok("DELETE", "/api/brand")
        self.assertEqual(self.call("GET", "/brand.css")[1], b"")

    def test_every_color_can_be_read(self):
        for n in range(0, 1 << 24, 299993):
            for theme, c in branding.shades("#%06x" % n).items():
                self.assertGreaterEqual(min([branding.contrast(c["accent"], g) for g in branding.SURFACES[theme]] + [branding.contrast(c["accent"], c["text"])]), 4.5, "#%06x %s" % (n, theme))

    def test_the_surfaces_are_those_of_the_style_sheet(self):
        css = read("style.css")
        light, dark = (re.search(r'^[^\n]*\[data-theme="%s"\] \{(.*?)^\}' % x, css, re.S | re.M).group(1) for x in ("light", "dark"))
        for theme, text in (("light", light), ("dark", dark)):
            self.assertEqual(branding.SURFACES[theme], tuple(re.search(r"--%s:\s*(#\w+)" % k, text).group(1) for k in ("surface", "page")), theme)

    def test_pictures_are_checked_by_what_is_in_them(self):
        head = {"X-Netmedic": "1", "Content-Type": "application/octet-stream"}
        send = lambda name, data: self.call("POST", "/api/brand/" + name, data, self.cookie, head)
        self.assertEqual(send("logo", png())[0], 200)
        url = self.ok("GET", "/api/session")["brand"]["logo"]["light"]
        status, data, r = self.call("GET", url)
        self.assertEqual((status, data, r.getheader("Content-Type"), r.getheader("X-Content-Type-Options")), (200, png(), "image/png", "nosniff"))
        for bad, why in ((b"<svg xmlns='http://www.w3.org/2000/svg'><script>1</script></svg>", b"SVG"), (b"", b"empty"), (png()[:60], b"damaged"), (png(5000, 5000), b"pixels"), (b"\x89PNG\r\n\x1a\n" + b"\0" * 100, b"damaged"), (b"GIF89a", b"damaged"), (b"MZ" + b"\0" * 100, b"only PNG")):
            status, data, _ = send("logo", bad)
            self.assertEqual((status, why in data), (400, True), (bad[:20], data))
        self.assertIn(send("logo", png() + b"\0" * branding.MAX_PICTURE)[0], (400, 413))
        self.assertEqual(self.call("GET", url)[0], 200, "the good one is still there")
        self.assertIn(self.call("GET", "/brand/../dash.db")[0], (401, 404))
        self.assertIn(self.call("GET", "/brand/dash.db")[0], (401, 404))

    def test_what_is_refused(self):
        for bad in ({"accent": "red"}, {"accent": "#12345"}, {"email": "nobody"}, {"portal": "javascript:alert(1)"}, {"portal": "ftp://example.com"}, {"organization": "x" * 81}, {"app_name": "a\nb"}, {"other": 1}, {"wall_logo": "yes"}):
            self.refused("POST", "/api/brand", bad)
        self.add("Tina", "technician")
        tina = self.enter("Tina")
        for method, path in (("GET", "/api/brand"), ("POST", "/api/brand"), ("DELETE", "/api/brand"), ("POST", "/api/brand/logo"), ("DELETE", "/api/brand/logo")):
            self.refused(method, path, {} if method == "POST" else None, tina, 403)

    def test_the_program_always_says_what_it_is(self):
        self.ok("POST", "/api/brand", {"app_name": "Office Net"})
        source = read("help.js")
        self.assertIn('["Name", "NetMedic"]', source)
        self.assertNotRegex(json.dumps(branding.DEFAULTS), r"[A-Z]")                      # nothing of an organization in what is delivered


class Search(Look):
    def groups(self, text, cookie=None):
        return {g["id"]: [r["title"] for r in g["rows"]] for g in self.ok("GET", "/api/search?q=" + text, cookie=cookie)["groups"]}

    def test_it_finds_things_of_every_kind(self):
        self.assertEqual(self.groups("core%20sw")["devices"], ["Core switch"])
        self.assertEqual(self.groups("192.0.2.77")["devices"], ["Core switch"])
        self.assertEqual(self.groups("00-00-5e-00-53-02")["devices"], ["Copier"])
        self.assertEqual(self.groups("berlin")["places"], ["Berlin"])
        self.assertIn("Cellar", self.groups("cellar")["places"])
        self.assertIn("ping", self.groups("ping")["tools"])
        self.assertIn("help", self.groups("gateway"))
        self.assertEqual(self.groups("%25"), {}, "a sign of the database is only a sign")
        self.assertEqual((self.groups("x"), self.groups("")), ({}, {}))

    def test_nothing_that_an_account_does_not_show(self):
        self.add("Sven")
        self.add("Bert", "technician", sites=[1])
        sven, bert = self.enter("Sven"), self.enter("Bert")
        for q in ("core", "192.0.2.77", "ping", "cellar"):
            self.assertFalse(set(self.groups(q, sven)) & {"devices", "tools", "tickets"}, q)
        self.assertNotIn(ADDRESS, json.dumps(self.ok("GET", "/api/search?q=internet", cookie=sven)))
        self.assertEqual((self.groups("paris", bert).get("places"), self.groups("berlin", bert)["places"], self.groups("core", bert).get("devices")), (None, ["Berlin"], None))
        self.assertEqual({r["link"] for g in self.ok("GET", "/api/search?q=internet", cookie=bert)["groups"] if g["id"] == "incidents" for r in g["rows"]}, {"#/incidents/2"})


class Boards(Look):
    def test_from_a_template_to_a_changed_one(self):
        d = self.forget(self.board(plan="network", name="Night"))
        self.assertEqual((d["name"], d["mine"], d["locked"], d["version"], len(d["data"]["widgets"]) > 5), ("Night", True, False, 1, True))
        w = d["data"]["widgets"]
        new = [dict(w[1], w=12, h=6), dict(w[0], title="Everything"), {"id": "w99", "kind": "note", "options": {"text": "Call Kim"}}]
        s = self.ok("POST", "/api/boards/%d" % d["id"], {"name": "Night 2", "data": dict(d["data"], widgets=new, refresh=30), "version": 1})
        self.assertEqual([(x["id"], x["w"], x["title"]) for x in s["data"]["widgets"]], [(w[1]["id"], 12, ""), (w[0]["id"], w[0]["w"], "Everything"), ("w99", s["data"]["widgets"][2]["w"], "")])
        self.assertEqual(self.ok("GET", "/api/boards/%d" % d["id"])["data"], s["data"], "it is the same after loading again")
        self.assertIn("changed somewhere else", self.refused("POST", "/api/boards/%d" % d["id"], {"name": "X", "version": 1}, code=409))
        self.assertEqual(self.ok("POST", "/api/boards/%d/reset" % d["id"], {})["data"], d["data"])

    def test_a_template_cannot_be_changed(self):
        self.assertTrue(self.ok("GET", "/api/boards/simple")["plan"])
        for path in ("/api/boards/simple", "/api/boards/simple/reset", "/api/boards/simple/lock"):
            self.refused("POST", path, {"on": True} if "lock" in path else {})
        self.refused("DELETE", "/api/boards/simple")

    def test_locked(self):
        d = self.forget(self.board(name="Fixed"))
        self.assertTrue(self.ok("POST", "/api/boards/%d/lock" % d["id"], {"on": True})["locked"])
        self.assertIn("locked", self.refused("POST", "/api/boards/%d" % d["id"], {"name": "X"}))
        self.assertIn("locked", self.refused("DELETE", "/api/boards/%d" % d["id"]))
        self.ok("POST", "/api/boards/%d/lock" % d["id"], {"on": False})

    def test_the_default(self):
        d = self.board(name="First")
        self.assertEqual(self.ok("POST", "/api/boards/default", {"id": str(d["id"])})["default"], str(d["id"]))
        self.assertEqual(self.ok("GET", "/api/session")["board"], str(d["id"]))
        self.ok("DELETE", "/api/boards/%d" % d["id"])
        self.assertEqual(self.ok("GET", "/api/session")["board"], "", "a deleted dashboard does not leave an empty start page")
        self.assertEqual(self.ok("POST", "/api/boards/default", {"id": "simple"})["default"], "simple")
        self.ok("POST", "/api/boards/default", {"id": ""})

    def test_dashboards_are_personal(self):
        self.add("Paula", "technician")
        paula = self.enter("Paula")
        d = self.forget(self.board(name="Secret plan"))
        self.assertNotIn("Secret plan", json.dumps(self.ok("GET", "/api/boards", cookie=paula)))
        for method, path in (("GET", ""), ("POST", ""), ("DELETE", ""), ("GET", "/export"), ("POST", "/share"), ("POST", "/reset")):
            self.refused(method, "/api/boards/%d%s" % (d["id"], path), {} if method == "POST" else None, paula)
        self.refused("POST", "/api/boards", {"copy": d["id"]}, paula)

    def test_sharing_needs_approval(self):
        self.add("Paul", "technician")
        self.add("Sina")
        paul, sina = self.enter("Paul"), self.enter("Sina")
        d = self.board(paul, name="Line one", plan="helpdesk")
        shared = lambda cookie: [b["name"] for b in self.ok("GET", "/api/boards", cookie=cookie)["shared"]]
        a = self.ok("POST", "/api/boards/%d/share" % d["id"], {"on": True}, paul)
        self.assertEqual((a["shared"], shared(sina)), ([], []), "asking is not sharing")
        asked = self.ok("GET", "/api/boards")["asked"]
        self.assertEqual([(b["name"], b["owner"]) for b in asked], [("Line one", "paul")])
        self.ok("POST", "/api/boards/%d/share" % d["id"], {"on": True, "audience": "everybody"})
        self.assertEqual((shared(paul), shared(sina)), (["Line one"], ["Line one"]))
        copy = self.ok("GET", "/api/boards")["shared"][0]
        self.addCleanup(self.call, "DELETE", "/api/boards/%d" % copy["id"], None, self.cookie)
        self.ok("POST", "/api/boards/%d" % d["id"], {"name": "Line one, changed"}, paul)
        self.assertEqual(shared(sina), ["Line one"], "others see what was approved")
        self.refused("POST", "/api/boards/%d" % copy["id"], {"name": "X"}, paul)
        seen = self.ok("GET", "/api/boards/%d" % copy["id"], cookie=sina)
        kinds = {k["id"] for k in widgets.seen_by(person("Sina", "standard"))}
        self.assertTrue({w["kind"] for w in seen["data"]["widgets"]} <= kinds and seen["hidden"] > 0, seen["hidden"])
        self.ok("POST", "/api/boards/%d/share" % copy["id"], {"on": True, "audience": "technical"})
        self.assertEqual((shared(paul), shared(sina)), (["Line one"], []))
        self.refused("GET", "/api/boards/%d" % copy["id"], cookie=sina)
        self.ok("DELETE", "/api/accounts/Paul")
        self.assertEqual(shared(self.cookie), ["Line one"], "what is shared stays when its author leaves")

    def test_a_file_brings_it_to_another_installation(self):
        d = self.forget(self.board(plan="sites", name="Places"))
        file = self.ok("GET", "/api/boards/%d/export" % d["id"])
        self.assertNotRegex(json.dumps(file), r"192\.0\.2|Berlin|Copier")
        file["data"]["widgets"].append({"id": "w500", "kind": "from-the-future"})
        got = self.forget(self.ok("POST", "/api/boards/import", {"file": file}))
        self.assertEqual((got["name"], got["lost"], got["data"]), ("Places 2", ["from-the-future"], d["data"]))
        for bad in ({}, {"netmedic": "dashboard"}, dict(file, format=2), dict(file, data={"widgets": [{"kind": "note", "options": {"text": "x" * 5000}}]}), "x"):
            self.refused("POST", "/api/boards/import", {"file": bad})

    def test_what_is_refused(self):
        d = self.forget(self.board(name="Bad"))
        for w in ({"kind": "nothing"}, {"kind": "note", "w": 5}, {"kind": "note", "h": 99}, {"kind": "note", "h": True}, {"kind": "note", "options": {"x": 1}}, {"kind": "note", "script": "x"}, {"kind": "incidents", "filter": {"department": "a\0"}},
                  {"kind": "outages", "filter": {"range": "9y"}}, {"kind": "incidents", "filter": {"site": "1"}}, {"kind": "incidents", "title": "x" * 61}, "x", None):
            self.refused("POST", "/api/boards/%d" % d["id"], {"data": {"widgets": [w]}})
        self.refused("POST", "/api/boards/%d" % d["id"], {"data": {"widgets": [{"kind": "note"}] * (widgets.MOST + 1)}})
        for path in ("/api/boards/999999", "/api/boards/nothere"):
            self.refused("GET", path)

    def test_the_templates(self):
        self.assertEqual([p["name"] for p in boardplans.PLANS], ["Simple", "Help Desk", "Network Administrator", "Multi-Site", "Management", "Server Room", "Virtualization", "Cisco Meraki"])
        for p in boardplans.PLANS:
            self.assertFalse({w["kind"] for w in p["widgets"]} - set(widgets.KINDS), p["name"])
            self.assertGreater(len(boards.plan(person("a", "administrator"), p["id"])["data"]["widgets"]), 3)


class Widgets(Look):
    def test_every_kind_answers(self):
        """Without connections, devices that report or a history: each says what is missing, none invents a value, none fails."""
        for role in ("administrator", "technician", "standard"):
            self.add("W" + role, role)
            cookie = self.enter("W" + role)
            kinds = [k["id"] for k in self.ok("GET", "/api/boards", cookie=cookie)["catalog"]["kinds"]]
            for at in range(0, len(kinds), widgets.MOST):
                rows = [{"id": "w%d" % n, "kind": k} for n, k in enumerate(kinds[at:at + widgets.MOST])]
                for w, a in zip(rows, self.ok("POST", "/api/widgets", {"widgets": rows}, cookie)["widgets"].values()):
                    self.assertNotEqual(a["data"]["shape"], "failed", w["kind"])
                    if a["data"]["shape"] == "off":
                        self.assertRegex(a["data"]["text"], r"^[A-Z].*[.?]$", w["kind"])

    def test_all_kinds_of_the_specification_exist(self):
        names = {k["label"].lower() for k in widgets.KINDS.values()}
        for want in ("Overall Network Health", "Network Health Score", "Internet Connectivity", "Network Availability", "Active Incidents", "Recent Outages", "Current Warnings", "Location Status", "Multi-Site Comparison", "Device Availability", "Device Inventory Summary", "Network Traffic", "Bandwidth Utilization", "Latency", "Packet Loss", "Jitter", "DNS Performance", "Certificate Expiration", "Zabbix Problems", "NetBox Discrepancies", "Zoho Desk Open Tickets", "SNMP Switch Health", "Switch Port Utilization", "UPS Battery Status", "Device Temperatures", "Recent SNMP Traps", "Configuration Changes", "Network Health Calendar", "Scheduled Maintenance", "Application Health", "Recent Diagnostic Results", "System Resource Usage", "Last Successful Backup"):
            self.assertIn(want.lower(), names)

    def test_only_what_an_account_shows(self):
        self.add("Stan")
        self.add("Bea", "administrator", sites=[1])
        stan, bea = self.enter("Stan"), self.enter("Bea")
        for kind in ("devices", "zabbix", "ports", "inventory", "system", "traffic"):
            self.assertEqual({k: v for k, v in self.ask(kind, stan)["data"].items() if v}, {"shape": "off", "text": "Your account does not show this."}, kind)
        text = json.dumps([self.ask(k, bea) for k in ("incidents", "sites", "affected", "outages", "compare")])
        self.assertIn("Berlin", text)
        self.assertNotIn("Paris", text)
        self.assertEqual(self.ask("incidents", bea, filter={"site": 2})["data"]["shape"], "off")
        self.assertNotIn(ADDRESS, json.dumps([self.ask(k["id"], stan) for k in widgets.KINDS.values()]))

    def test_outages_and_changes(self):
        self.add("Stan")
        self.add("Bea", "administrator", sites=[1])
        stan, bea = self.enter("Stan"), self.enter("Bea")
        for kind in ("causes", "reaction", "trail"):
            self.assertEqual(self.ask(kind, stan)["data"]["shape"], "off", kind)
            self.assertNotEqual(self.ask(kind)["data"]["shape"], "failed", kind)
        self.assertEqual(self.ask("trail", bea)["data"]["shape"], "off", "the changes are those of this installation")
        d = self.ask("causes")["data"]
        self.assertEqual((d["count"], len(d["rows"])), (3, 3))
        self.assertEqual([r["link"] for r in self.ask("causes", bea)["data"]["rows"]], ["#/incidents/2"])
        self.assertEqual([r["link"] for r in self.ask("causes", filter={"site": 1})["data"]["rows"]], ["#/incidents/2"])

    def test_filters(self):
        rows = lambda **f: sorted(r.get("link") for r in self.ask("incidents", filter=f)["data"]["rows"])
        self.assertEqual((len(rows()), rows(site=1), rows(department="Support")), (3, ["#/incidents/2"], ["#/incidents/4"]))
        shared = self.ask("incidents", common={"site": 1})["data"]["rows"]
        own = self.ask("incidents", common={"site": 1}, filter={"site": 2})["data"]["rows"]
        self.assertEqual(([r["link"] for r in shared], [r["link"] for r in own]), (["#/incidents/2"], ["#/incidents/4"]), "the filter of the widget comes first")

    def test_what_the_page_has_is_not_sent_again(self):
        first = self.ask("sites")
        self.assertNotIn("data", self.ask("sites", have={"w1": first["mark"]}))
        self.assertIn("data", self.ask("sites", have={"w1": "0" * 16}))

    def test_a_graph_is_not_sent_again_because_the_clock_goes_on(self):
        minute, wanted = 1_800_000_000, [{"id": "w1", "kind": "latency"}]
        graph = lambda r, f, o: {"shape": "lines", "series": [{"name": "Internet", "points": [[minute - 600, 12.5]]}], "start": r.now - 3600, "end": r.now}
        with mock.patch.dict(widgets.KINDS, latency=dict(widgets.KINDS["latency"], make=graph)):
            ask = lambda now, have=None: widgets.answer(SimpleNamespace(who={"kinds": ["latency"]}, names={0}, now=now), wanted, None, have)["w1"]
            first = ask(minute + 5.3)
            self.assertNotIn("data", ask(minute + 58.9, {"w1": first["mark"]}))
            later = ask(minute + 61.2, {"w1": first["mark"]})["data"]
        self.assertEqual((first["data"]["start"], first["data"]["end"]), (minute - 3600, minute + 60), "it begins and ends with a whole minute, and nothing is cut off")
        self.assertEqual((later["start"], later["end"]), (minute - 3540, minute + 120))

    def test_one_broken_widget_does_not_stop_the_others(self):
        k, r = widgets.KINDS["note"], type("R", (), {"who": person("a", "administrator"), "names": {}})()
        old, k["make"] = k["make"], lambda *a: 1 / 0
        self.addCleanup(k.__setitem__, "make", old)
        self.assertEqual(widgets.make(r, {"id": "w1", "kind": "note"})["shape"], "failed")


class Walls(Look):
    def wall(self, **data):
        name = "Wall %f" % time.time()
        d = self.ok("POST", "/api/walls", {"name": name, "data": dict({"boards": ["network", "sites"]}, **data)})
        key = next(w["id"] for w in d["walls"] if w["name"] == name)
        self.addCleanup(self.call, "DELETE", "/api/walls/%d" % key, None, self.cookie)
        return key

    def connect(self, key):
        """As a television does it: ask for a code, wait until somebody has typed it in."""
        status, data, r = self.call("POST", "/api/wall/code", {})
        self.assertEqual(status, 200, data)
        full = r.getheader("Set-Cookie")
        for part in ("HttpOnly", "SameSite=Strict", "Path=/api/wall"):
            self.assertIn(part, full)
        cookie = full.split(";")[0]
        self.assertEqual(self.call("GET", "/api/wall/state", cookie=cookie)[0], 401, "not before somebody allows it")
        code = json.loads(data)["code"]
        self.assertNotIn(cookie.split("=")[1], data.decode())
        d = self.ok("POST", "/api/walls/%d/screens" % key, {"code": code.lower().replace("-", " "), "name": "Hall"})
        self.assertEqual([s["name"] for w in d["walls"] if w["id"] == key for s in w["screens"]][-1], "Hall")
        self.refused("POST", "/api/walls/%d/screens" % key, {"code": code})                # only once
        return cookie

    def test_a_screen_opens_its_wallboard_and_nothing_else(self):
        screen = self.connect(self.wall())
        s = self.ok("GET", "/api/wall/state", cookie=screen)
        self.assertEqual([b["name"] for b in s["boards"]], ["Network Administrator", "Multi-Site"])
        for method, path in (("GET", "/api/session"), ("GET", "/api/status"), ("GET", "/api/boards"), ("GET", "/api/walls"), ("GET", "/api/incidents"), ("GET", "/api/devices"), ("POST", "/api/widgets"), ("GET", "/api/search?q=core"), ("POST", "/api/jobs"), ("GET", "/api/settings")):
            status, data, _ = self.call(method, path, {} if method == "POST" else None, screen)
            self.assertTrue(status == 401 or path == "/api/session" and "name" not in json.loads(data), path)
        for path in ("/api/wall/", "/api/wall/walls", "/api/wall/state/x"):
            self.assertEqual(self.call("GET", path, cookie=screen)[0], 404)
        self.assertEqual(self.call("GET", "/api/wall/state", cookie=self.cookie)[0], 401, "somebody signed in is not a screen")

    def test_no_key_is_kept_or_shown(self):
        key = self.wall()
        token = self.connect(key).split("=")[1]
        self.assertNotIn(token, json.dumps(self.ok("GET", "/api/walls")))
        db = sqlite3.connect(os.path.join(self.dir, "dash.db"))
        self.addCleanup(db.close)
        self.assertNotIn(token, str(db.execute("SELECT * FROM display").fetchall()))
        self.assertIn(wallboards.mark_of(token), str(db.execute("SELECT * FROM display").fetchall()))
        for name in ("wall.js", "walls.js"):
            source = read(name)
            self.assertNotRegex(source, r"token|location\.(search|hash) *=|\?key=")

    def test_removing_the_screen_ends_it(self):
        key = self.wall()
        a, b = self.connect(key), self.connect(key)
        first = next(w for w in self.ok("GET", "/api/walls")["walls"] if w["id"] == key)["screens"][0]
        self.ok("DELETE", "/api/walls/%d/screens/%d" % (key, first["id"]))
        self.assertEqual([self.call("GET", "/api/wall/state", cookie=c)[0] for c in (a, b)], [401, 200])
        self.ok("DELETE", "/api/walls/%d" % key)
        self.assertEqual(self.call("GET", "/api/wall/state", cookie=b)[0], 401)

    def test_sensitive_things_only_when_allowed(self):
        def shown(**data):
            screen = self.connect(self.wall(boards=["network", "helpdesk", "servers"], **data))
            s, out, kinds = self.ok("GET", "/api/wall/state", cookie=screen), [], set()
            for b in s["boards"]:
                kinds |= {w["kind"] for w in b["widgets"]}
                out.append(self.ok("POST", "/api/wall/widgets", {"board": b["key"]}, screen))
            return kinds, json.dumps(out)
        kinds, text = shown()
        needs = {widgets.KINDS[k]["need"] for k in kinds}
        self.assertEqual(needs, {"read"})
        self.assertNotIn("Core switch", text)
        self.assertNotIn(ADDRESS, text)
        kinds, text = shown(shows=["devices"])
        self.assertTrue({widgets.KINDS[k]["need"] for k in kinds} <= {"read", "devices", "system", "technical details"} and len(kinds) > 5, kinds)
        self.assertNotIn(ADDRESS, text)
        self.assertFalse(kinds & wallboards.NOT_HERE)

    def test_only_its_locations(self):
        screen = self.connect(self.wall(boards=["sites"], sites=[1], banner="all"))
        s = self.ok("GET", "/api/wall/state", cookie=screen)
        d = self.ok("POST", "/api/wall/widgets", {"board": "sites"}, screen)
        self.assertNotIn("Paris", json.dumps([s, d]))
        self.assertEqual([a["id"] for a in d["alarms"]], [2])

    def test_the_banner_until_somebody_acknowledges_it(self):
        screen = self.connect(self.wall(boards=["sites"], banner="all"))
        ask = lambda c: [a["id"] for a in self.ok("POST", "/api/wall/widgets", {"board": "sites"}, c)["alarms"]]
        ids = ask(screen)
        self.assertEqual(sorted(ids), [1, 2, 4])
        self.ok("POST", "/api/wall/quiet", {"incidents": [ids[0], 12345]}, screen)
        self.assertEqual(ask(screen), ids[1:])
        self.assertIsNone(self.ok("GET", "/api/incidents/%d" % ids[0])["acked"], "the incident itself is not touched")
        self.assertIn("acknowledged at a wallboard", json.dumps(self.log()))
        self.assertEqual(ask(self.connect(self.wall(boards=["sites"], banner="off"))), [])
        fixed = self.connect(self.wall(boards=["sites"], quiet=False))
        self.refused("POST", "/api/wall/quiet", {"incidents": [1]}, fixed, 403)
        for bad in ({}, {"incidents": "all"}, {"incidents": [True]}):
            self.refused("POST", "/api/wall/quiet", bad, screen)

    def test_it_says_when_the_values_are_old(self):
        screen = self.connect(self.wall(boards=["sites"]))
        old = self.ok("GET", "/api/settings")["values"]["monitor"]
        self.addCleanup(self.call, "POST", "/api/settings", {"monitor": old}, self.cookie)
        for on in (False, True):
            self.ok("POST", "/api/settings", {"monitor": on})
            stale = self.ok("POST", "/api/wall/widgets", {"board": "sites"}, screen)["stale"]
            self.assertEqual("turned off" in stale, not on)

    def test_a_change_reaches_the_screen(self):
        key = self.wall()
        screen = self.connect(key)
        mark = self.ok("GET", "/api/wall/state", cookie=screen)["mark"]
        self.assertEqual(self.ok("POST", "/api/wall/widgets", {"board": "sites"}, screen)["mark"], mark)
        self.ok("POST", "/api/walls/%d" % key, {"name": "Changed", "data": {"boards": ["sites"], "size": "huge"}})
        self.assertNotEqual(self.ok("POST", "/api/wall/widgets", {"board": "sites"}, screen)["mark"], mark)
        self.assertEqual(self.ok("POST", "/api/wall/widgets", {"board": "network"}, screen)["widgets"], {}, "a dashboard that it does not have")

    def test_who_may_set_them_up(self):
        self.add("Timo", "technician")
        self.add("Limi", "administrator", sites=[0, 1])
        for name in ("Timo", "Limi"):
            cookie = self.enter(name)
            for method, path in (("GET", "/api/walls"), ("POST", "/api/walls"), ("POST", "/api/walls/1/screens"), ("POST", "/api/walls/1/here"), ("DELETE", "/api/walls/1")):
                self.refused(method, path, {} if method == "POST" else None, cookie, 403)
        for bad in ({"boards": []}, {"boards": ["nothere"]}, {"boards": ["999"]}, {"boards": ["sites"], "seconds": 1}, {"boards": ["sites"], "sites": [77]}, {"boards": ["sites"], "sites": []}, {"boards": ["sites"], "shows": ["passwords"]}, {"boards": ["sites"], "volume": 101}):
            self.refused("POST", "/api/walls", {"name": "Bad", "data": bad})

    def test_many_waiting_screens(self):
        codes = dashstore.Codes()
        made = [codes.make("m%d" % n, "192.0.2.1", "")[0] for n in range(20)]
        self.assertEqual(len(codes.rows), 6, "one address cannot fill the list")
        self.assertRaises(UserError, codes.take, made[0])
        self.assertEqual(codes.take(made[-1])[0], "m19")
        for n in range(300):
            try:
                codes.make("x", "10.0.%d.1" % n, "")
            except UserError:
                break
        self.assertLessEqual(len(codes.rows), 200)
        for row in list(codes.rows):
            codes.rows[row] = codes.rows[row][:1] + (time.time() - 1,) + codes.rows[row][2:]
        self.assertRaises(UserError, codes.take, list(codes.rows)[0])


if __name__ == "__main__":
    unittest.main()
