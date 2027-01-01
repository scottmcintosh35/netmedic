#!/usr/bin/env python3
"""The connection to GLPI, against a simulated one: signing in, reading, matching, filling in, undoing, and who may do what."""
import http.client
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time
import unittest
import zipfile
from unittest import mock
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim_glpi as sim  # noqa: E402
from netmedic import backup, connections, devices, glpi, glpi_api, glpi_import, glpi_oauth, inventory, matching, settings, unify, web  # noqa: E402
from netmedic.core import UserError  # noqa: E402
from test_connect import Installation  # noqa: E402
from test_web import Base  # noqa: E402

HERE = "https://netmedic.example.com"
OAUTH = {"api": "v2", "address": HERE, "client_id": sim.CLIENT, "client_secret": sim.SECRET}


class Assets(Installation):
    def setUp(self):
        super().setUp()
        self.links = connections.installed(self.monitor, self.folder.name)
        self.addCleanup(self.links.stop)
        self.sim = sim.Glpi()
        self.addCleanup(self.sim.close)
        self.g = self.links.services["glpi"]
        self.links.hurry = lambda x: None                  # the tests synchronize themselves

    def on(self, **more):
        self.g.save(dict({"on": True, "url": self.sim.url, "user_token": sim.TOKEN}, **more))

    def connect(self, **more):
        """Connect to GLPI, as an administrator does it with a browser."""
        self.sim.redirects = [HERE + glpi_oauth.CALLBACK]
        go, cookie = self.g.begin(dict(OAUTH, url=self.sim.url, on=False, **more), "session-of-ada", "ada")
        back = urlsplit(self.sim.allow(go))
        self.g.access.finish({k: v[0] for k, v in parse_qs(back.query).items()}, cookie, lambda session: session == "session-of-ada")

    def round(self):
        self.g.run()
        s = self.g.state()
        self.assertIsNone(s["error"])
        return s["info"]

    def fails(self):
        self.g.run()
        return self.g.state()["error"] or ""

    def row(self, key):
        return self.monitor.store.one("SELECT * FROM device WHERE id = ?", key)

    def fact(self, key):
        return {r["field"]: r["value"] for r in self.links.db.all("SELECT * FROM fact WHERE device = ?", key)}

    def found(self, name, ip, mac=None, last=None):
        """A device that a scan has found, and that nobody has named."""
        now = time.time()
        return self.monitor.store.write(("INSERT INTO device (name, text, category, address, mac, ip, state, source, created, first, last, checked) VALUES (?, '', 'other', '', ?, ?, 'new', 'found', ?, ?, ?, ?)", (name, mac, ip, now, now, last or now, now)))

    def refs(self):
        return unify.linked(self.links, "glpi")[0]


class Reading(Assets):
    def test_the_older_api_tells_everything(self):
        n = sim.example(self.sim)
        self.on()
        info = self.round()
        self.assertEqual((info["assets"], info["way"], info["version"], info["reads_only"], info["hidden"]), (6, "v1", "10.0.18", True, []))
        a = self.g.assets()["Computer:%d" % n["pc"]]
        self.assertEqual({k: a[k] for k in ("name", "host", "label", "user", "login", "maker", "model", "serial", "asset", "type", "location", "department", "status", "os", "os_version", "cpu", "memory", "disks", "inventoried")},
                         {"name": "PC-ACCT-10 (Dana Reed)", "host": "PC-ACCT-10", "label": "Dana Reed", "user": "Dana Reed", "login": "dreed", "maker": "Example Computers", "model": "Micro 7010", "serial": "EXC7010A", "asset": "A-0110", "type": "Mini PC", "location": "Main office > Floor 2 > Accounting",
                          "department": "Accounting", "status": "In use", "os": "Windows 11 Pro", "os_version": "23H2", "cpu": "Example CPU i5-12500T", "memory": 16384, "disks": [["C:", 487424]], "inventoried": "2026-12-20 08:15"})
        self.assertEqual([(x["mac"], x["ips"], x["virtual"]) for x in a["nics"]], [("00:00:5e:00:53:10", ["192.0.2.110"], False), ("00:00:5e:00:53:fe", ["198.51.100.7"], True), ("00:00:5e:00:53:11", ["192.0.2.111"], False)])
        self.assertEqual(self.g.assets()["Computer:%d" % n["server"]]["cpu"], "2 x Example Xeon 4314")
        self.assertEqual(self.g.link("Computer:%d" % n["pc"]), self.sim.url + "/front/computer.form.php?id=%d" % n["pc"])
        self.assertEqual(self.sim.sessions, {}, "it signs out again")

    def test_only_questions_are_sent(self):
        """Read-only: the two requests that are not GET sign in and choose the entities of the session."""
        sim.example(self.sim)
        self.on()
        self.round()
        self.assertEqual({(m, p.rsplit("/", 1)[-1]) for m, p, *_ in self.sim.asked if m != "GET"}, {("POST", "changeActiveEntities")})
        self.sim.asked.clear()
        self.connect(user_token=None)
        self.round()
        self.assertEqual({(m, p) for m, p, *_ in self.sim.asked if m != "GET"}, {("POST", "/api.php/token"), ("POST", "/api.php/v2/GraphQL")})
        self.assertTrue(self.sim.questions and all(q.startswith("{ NetworkPort(") for q in self.sim.questions), "a question, and no mutation")

    def test_many_assets_come_in_parts(self):
        for i in range(450):
            self.sim.asset("Computer", "PC-%04d" % i, serial="SN%05d" % i)
        self.on(kinds=["Computer"])
        self.assertEqual(self.round()["assets"], 450)
        self.connect(user_token=None)
        self.assertEqual(self.round()["assets"], 450)

    def test_an_empty_glpi(self):
        self.on()
        self.assertEqual(self.round()["assets"], 0)
        self.connect(user_token=None)
        self.assertEqual(self.round()["assets"], 0)

    def test_templates_and_deleted_assets_are_left_out(self):
        self.sim.asset("Computer", "PC-A1")
        self.sim.asset("Computer", "Template", is_template=1)
        self.sim.asset("Computer", "PC-OLD", is_deleted=1)
        self.on()
        self.assertEqual(self.round()["assets"], 1)
        self.connect(user_token=None)
        self.assertEqual(self.round()["assets"], 1)

    def test_what_the_user_may_not_read_is_only_missing(self):
        n = sim.example(self.sim)
        self.sim.forbidden = {"Printer", "Location", "User", "NetworkPort", "Item_Disk"}
        self.on()
        info = self.round()
        self.assertEqual((info["assets"], sorted(info["hidden"])), (5, ["locations", "network ports", "printers", "storage"]))
        a = self.g.assets()["Computer:%d" % n["pc"]]
        self.assertEqual((a["user"], a["location"], a["nics"], a["disks"]), ("Reed Dana", "Accounting", [], []), "what GLPI writes next to the number has to do")
        self.sim.forbidden = set(sim.NAMES.values())
        self.assertIn("may not read any assets", self.fails())
        self.assertEqual(len(self.g.assets()), 5, "what was known stays")

    def test_entities_and_locations(self):
        self.sim.asset("Computer", "PC-N1", entity="Example Company > North", location="Main office > Floor 1")
        self.sim.asset("Computer", "PC-N2", entity="Example Company > North > Shop", location="Shop")
        self.sim.asset("Computer", "PC-S1", entity="Example Company > South", location="Main office > Floor 2")
        self.on(entities="north")
        info = self.round()
        self.assertEqual((sorted(a["host"] for a in self.g.assets().values()), info["left_out"]), (["PC-N1", "PC-N2"], 1))
        self.on(entities="", locations="Main office")
        self.round()
        self.assertEqual(sorted(a["host"] for a in self.g.assets().values()), ["PC-N1", "PC-S1"])
        self.on(entities="Example Company > South", locations="")
        self.round()
        self.assertEqual([a["host"] for a in self.g.assets().values()], ["PC-S1"])
        self.on(entities="West")
        self.assertIn("none of the 3 assets", self.fails())

    def test_the_new_api(self):
        n = sim.example(self.sim)
        self.connect()
        info = self.round()
        self.assertEqual((info["assets"], info["way"], info["api"], info["reads_only"], info["profile"], info["waiting"], info["hidden"]), (6, "v2", "2.3.0", True, "Read inventory", 0, []))
        a = self.g.assets()["Computer:%d" % n["pc"]]
        self.assertEqual((a["user"], a["location"], a["department"], a["os"], a["os_version"], a["cpu"], a["memory"], a["disks"], a["entity"]), ("Dana Reed", "Main office > Floor 2 > Accounting", "Accounting", "Windows 11 Pro", "23H2", "Example CPU i5-12500T", 16384, [["C:", 487424]], "Example Company"))
        self.assertEqual([x["mac"] for x in a["nics"]], ["00:00:5e:00:53:10", "00:00:5e:00:53:11", "00:00:5e:00:53:fe"])
        self.sim.asked.clear()
        self.round()
        self.assertEqual([p for _, p, *_ in self.sim.asked if "/Component/" in p], [], "the details are asked for once, not each time")
        self.sim.change("Computer", n["pc"], name="PC-ACCT-11")
        self.round()
        self.assertEqual({p.split("/")[5] for _, p, *_ in self.sim.asked if "/Component/" in p}, {str(n["pc"])}, "and again for what was changed")
        self.assertEqual(self.g.assets()["Computer:%d" % n["pc"]]["host"], "PC-ACCT-11")

    def test_dates_of_purchase_and_warranty(self):
        n = sim.example(self.sim)
        self.sim.bought("Computer", n["pc"], "2023-05-10", "2023-05-31", 33, "Example Supplies")
        want = {"bought": "2023-05-10", "warranty": "2026-02-28", "supplier": "Example Supplies"}
        ref, of = "Computer:%d" % n["pc"], lambda: {k: self.g.assets()["Computer:%d" % n["pc"]][k] for k in want}
        self.on()
        self.round()
        self.assertEqual(of(), want, "the older API")
        self.connect()
        self.round()
        self.assertEqual(of(), want, "the new API")
        raw = json.dumps(self.g.assets()[ref])
        self.assertNotIn("1234", raw, "prices are left in GLPI")
        self.assertNotIn("ORDER-77", raw)
        self.sim.asked.clear()
        self.round()
        self.assertEqual([p for _, p, *_ in self.sim.asked if "Infocom" in p], [], "not each time")
        row = next(iter(self.sim.tables["Infocom"].values()))
        row["warranty_duration"] = -1
        a = self.g.assets()[ref]
        self.links.db.write(("UPDATE remote SET data = replace(data, ?, ?) WHERE ref = ?", ('"dated": %d' % a["dated"], '"dated": 1', ref)))
        self.round()
        self.assertEqual(of()["warranty"], "forever", "a week later, without any change of the asset itself")
        self.sim.forbidden.add("Infocom")
        self.links.db.write(("UPDATE remote SET data = replace(data, ?, ?) WHERE ref = ?", ('"dated": %d' % a["dated"], '"dated": 1', ref)))
        self.assertIn("dates of purchase and warranty", self.round()["hidden"])
        self.assertEqual(of()["warranty"], "forever", "what was known before stays")

    def test_the_end_of_a_warranty(self):
        for x, want in (({"warranty_date": "2024-02-29", "warranty_duration": 12}, "2025-02-28"), ({"date_warranty": "2024-12-15", "warranty_duration": "1"}, "2025-01-15"), ({"warranty_date": "2024-01-31", "warranty_duration": 0}, ""), ({"warranty_date": None, "warranty_duration": 24}, ""),
                        ({"warranty_date": "0000-00-00", "warranty_duration": 24}, ""), ({"warranty_date": None, "warranty_duration": -1}, "forever"), ({"warranty_date": "2024-13-40", "warranty_duration": 1}, ""), ({"warranty_date": ["x"], "warranty_duration": {}}, ""), ({"warranty_date": "2024-12-01", "warranty_duration": 12}, "2025-12-01")):
            self.assertEqual(glpi_api.bought(x)["warranty"], want, x)

    def test_an_older_version_of_the_new_api(self):
        sim.example(self.sim)
        self.sim.api = "2.0.0"
        self.connect()
        info = self.round()
        self.assertEqual((info["assets"], info["reads_only"]), (6, None), "it does not say what the profile may do")

    def test_details_that_did_not_fit_into_one_round_come_in_the_next(self):
        sim.example(self.sim)
        self.connect()
        with mock.patch.object(glpi_api, "BUDGET", -1):
            self.assertEqual(self.round()["waiting"], 6)
        self.assertTrue(self.g.due(time.time()))
        self.assertEqual(self.round()["waiting"], 0)

    def test_which_api_is_used(self):
        sim.example(self.sim)
        self.connect(user_token=sim.TOKEN, api="auto")
        self.assertEqual(self.round()["way"], "v1", "it tells the addresses as well")
        self.sim.legacy = False
        self.assertEqual(self.round()["way"], "v2", "GLPI 11 may have the older one turned off")
        self.on(api="v1")
        self.assertIn("the API of GLPI is turned off", self.fails())

    def test_errors_in_plain_words(self):
        self.on()
        self.sim.need_app = True
        self.assertIn("wants an application token", self.fails())
        self.on(app_token="wrong-application-token")
        self.assertIn("does not know this application token", self.fails())
        self.on(app_token=sim.APP)
        self.round()
        self.on(user_token="wrong-user-token-0123456789")
        self.assertIn("does not accept the API token of the user", self.fails())
        self.on(user_token=sim.TOKEN)
        self.sim.by_token = False
        self.assertIn("does not allow signing in to its API with a token", self.fails())
        self.sim.legacy, self.sim.api = False, ""
        self.assertIn("turned off", self.fails())
        self.on(url=self.sim.url + "/wrong", user_token=sim.TOKEN, app_token=sim.APP)
        self.assertIn("no API of GLPI there", self.fails())

    def test_the_address_as_people_copy_it(self):
        for end in ("/apirest.php", "/apirest.php/", "/api.php", "/api.php/v2", "/api.php/v2.3", "/"):
            self.on(url=self.sim.url + end)
            self.assertEqual(self.g.set["url"], self.sim.url)


class SigningIn(Assets):
    """Connect to GLPI: OAuth 2.0 with an authorization code, PKCE and refresh tokens."""

    def start(self, **more):
        self.sim.redirects = [HERE + glpi_oauth.CALLBACK]
        go, cookie = self.g.begin(dict(OAUTH, url=self.sim.url, on=False, **more), "s", "ada")
        return go, cookie

    def finish(self, back, cookie, may=lambda s: True):
        self.g.access.finish({k: v[0] for k, v in parse_qs(urlsplit(back).query).items()}, cookie, may)

    def refused(self, back, cookie, words, may=lambda s: True):
        with self.assertRaises(UserError) as e:
            self.finish(back, cookie, may)
        self.assertIn(words, str(e.exception))
        self.assertEqual((self.g.set["refresh"], self.g.on), ("", False))

    def test_there_and_back(self):
        go, cookie = self.start()
        u, q = urlsplit(go), {k: v[0] for k, v in parse_qs(urlsplit(go).query).items()}
        self.assertEqual((go.split("?")[0], u.username), (self.sim.url + "/api.php/v2/authorize", None))
        self.assertEqual({k: q[k] for k in ("response_type", "client_id", "redirect_uri", "scope", "code_challenge_method")}, {"response_type": "code", "client_id": sim.CLIENT, "redirect_uri": HERE + "/api/connections/glpi/callback", "scope": "api graphql", "code_challenge_method": "S256"})
        self.assertNotIn(sim.SECRET, go)
        self.assertNotIn(next(iter(self.g.access.tries.values()))["verifier"], go)
        self.assertFalse(self.g.on, "not before somebody has allowed it")
        self.finish(self.sim.allow(go), cookie)
        self.assertTrue(self.g.on)
        self.assertTrue(self.g.view()["connected"])
        self.assertEqual(self.g.view()["redirect"], HERE + "/api/connections/glpi/callback")
        self.round()

    def test_no_password_is_asked_for_or_stored(self):
        self.assertEqual([f[1] for f in glpi.FIELDS if "password" in f[1] or f[1] in ("user", "login", "username")], [])
        self.connect()
        self.round()
        with open(os.path.join(self.folder.name, "glpi.json"), encoding="utf-8") as f:
            stored = json.load(f)
        self.assertEqual(set(stored), {"on", "url", "api", "address", "client_id", "client_secret", "refresh"})
        self.assertEqual(os.stat(os.path.join(self.folder.name, "glpi.json")).st_mode & 0o777, 0o600)
        self.assertNotIn(b"password", b"".join(a[4] for a in self.sim.asked))

    def test_an_answer_works_only_once_and_only_in_the_same_browser(self):
        go, cookie = self.start()
        back = self.sim.allow(go)
        self.refused(back, "another-cookie-0123456789", "does not belong to an attempt of this browser")
        self.refused(back, cookie, "does not belong to an attempt")          # the first one has used it up
        go, cookie = self.start()
        back = self.sim.allow(go)
        self.refused(re.sub(r"state=[^&]+", "state=made-up", back), cookie, "does not belong to an attempt")
        self.refused(back, None, "does not belong to an attempt")
        go, cookie = self.start()
        back = self.sim.allow(go)
        self.finish(back, cookie)
        with self.assertRaises(UserError):
            self.finish(back, cookie)

    def test_who_is_no_longer_an_administrator(self):
        go, cookie = self.start()
        self.refused(self.sim.allow(go), cookie, "no longer signed in as an administrator", lambda s: False)

    def test_too_late(self):
        go, cookie = self.start()
        back = self.sim.allow(go)
        with mock.patch.object(glpi_oauth.time, "monotonic", return_value=time.monotonic() + 601):
            self.refused(back, cookie, "longer than 10 minutes")

    def test_refused_in_glpi(self):
        go, cookie = self.start()
        self.refused(self.sim.allow(go, "deny"), cookie, "the access was refused in GLPI")

    def test_the_settings_were_changed_in_between(self):
        go, cookie = self.start()
        back = self.sim.allow(go)
        self.g.save({"client_id": "another-client", "client_secret": "another-secret"})
        self.refused(back, cookie, "changed in the meantime")

    def test_a_code_that_somebody_else_got_is_worth_nothing(self):
        """PKCE: without the verifier, which never leaves the server, GLPI gives nothing for a code."""
        go, cookie = self.start()
        back = self.sim.allow(go)
        state = parse_qs(urlsplit(back).query)["state"][0]
        self.g.access.tries[state]["verifier"] = "x" * 64
        self.refused(back, cookie, "no longer valid")

    def test_a_user_who_could_change_assets_is_refused(self):
        self.sim.rights = {"computer": 31, "networking": 1, "printer": 3, "phone": 1}
        go, cookie = self.start()
        self.refused(self.sim.allow(go), cookie, "could change computers and printers, because of the profile Read inventory")
        go, cookie = self.start(strict=False)
        self.finish(self.sim.allow(go), cookie)
        self.assertEqual(self.round()["reads_only"], False)
        self.g.save({"strict": True})
        self.assertIn("could change computers", self.fails(), "also when somebody gives the profile more rights later")
        self.on(api="v1", client_id="")
        self.assertIn("could change computers", self.fails())

    def test_a_profile_about_which_glpi_says_nothing(self):
        self.sim.tells_rights = False
        self.connect()
        self.assertIsNone(self.round()["reads_only"])
        self.assertIn("does not say what the profile", json.dumps(self.g.try_settings({})))

    def test_the_access_renews_itself(self):
        self.connect()
        self.round()
        first = self.g.set["refresh"]
        self.sim.expire()                                  # GLPI says 400 "Invalid OAuth token" now
        self.round()
        second = self.g.set["refresh"]
        self.assertNotEqual(second, first, "GLPI gives a new one each time")
        with open(os.path.join(self.folder.name, "glpi.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["refresh"], second, "it is stored at once: the old one is worth nothing any more")
        self.g.access.now = ("", 0.0, "")                  # as after a restart
        self.round()

    def test_an_access_that_was_taken_away(self):
        self.connect()
        self.round()
        self.sim.refreshes.clear()
        self.sim.expire()
        self.assertIn("press \"Connect to GLPI\"", self.fails())
        self.assertEqual((self.g.set["refresh"], self.g.damaged, self.g.view()["connected"]), ("", False, False))
        self.g.load()
        self.assertFalse(self.g.damaged, "the settings can still be read after a restart")
        self.assertIn("press \"Connect to GLPI\"", self.fails())
        self.connect()
        self.round()

    def test_a_server_that_is_down_does_not_cost_the_access(self):
        self.connect()
        self.sim.expire()
        self.g.access.now = ("", 0.0, "")
        self.sim.down = 503
        self.assertTrue(self.fails())
        self.assertTrue(self.g.set["refresh"])
        self.sim.down = None
        self.round()

    def test_a_server_that_wants_a_web_form(self):
        self.sim.body_kinds = ("application/x-www-form-urlencoded",)
        self.connect()
        self.round()

    def test_errors_of_the_client(self):
        go, cookie = self.start()
        back = self.sim.allow(go)
        self.g.save({"client_secret": "wrong-secret-0123456789"})
        self.refused(back, cookie, "does not accept the client ID or the client secret")
        self.sim.grants = ["client_credentials"]
        go, cookie = self.start()
        self.refused(self.sim.allow(go), cookie, "allow the grant \"Authorization Code\"")

    def test_what_is_needed_before(self):
        for missing, words in (("client_id", "enter the client ID"), ("client_secret", "enter the client secret"), ("address", "enter the address of NetMedic")):
            with self.subTest(missing), self.assertRaises(UserError) as e:
                self.g.begin(dict(OAUTH, url=self.sim.url, **{missing: ""}), "s", "ada")
            self.assertIn(words, str(e.exception))
        with self.assertRaises(UserError) as e:
            self.g.begin(dict(OAUTH, url="http://glpi.example.com"), "s", "ada")
        self.assertIn("could be read on the way", str(e.exception))
        self.g.begin(dict(OAUTH, url="http://glpi.example.com", plain=True), "s", "ada")
        with self.assertRaises(UserError) as e:
            self.g.save(dict(OAUTH, url=self.sim.url, on=True))
        self.assertIn("press \"Connect to GLPI\"", str(e.exception))
        with self.assertRaises(UserError):
            self.g.save({"address": "https://netmedic.example.com/some/where"})

    def test_secrets_are_never_shown(self):
        self.connect(user_token=sim.TOKEN)
        self.round()
        self.sim.expire()
        shown = json.dumps([self.g.view(), self.g.state(), self.g.try_settings({}), self.links.db.all("SELECT * FROM service")])
        for secret in (sim.SECRET, sim.TOKEN, self.g.set["refresh"], self.g.access.now[0]):
            self.assertTrue(secret)
            self.assertNotIn(secret, shown)

    def test_a_secret_never_goes_to_another_server(self):
        self.connect(user_token=sim.TOKEN)
        self.g.save({"url": "https://other.example.com", "on": False})
        self.assertEqual([self.g.set[k] for k in ("client_secret", "refresh", "user_token")], ["", "", ""])
        self.connect()
        self.g.save({"client_id": "another", "on": False})
        self.assertEqual([self.g.set[k] for k in ("client_secret", "refresh")], ["", ""])

    def test_disconnecting(self):
        self.connect()
        self.g.disconnect("ada")
        self.assertEqual((self.g.on, self.g.set["refresh"], self.g.set["client_id"]), (False, "", sim.CLIENT))

    def test_test_connection(self):
        sim.example(self.sim)
        said = lambda **more: [(s["ok"], s["text"]) for s in self.g.try_settings(dict({"url": self.sim.url}, **more))]
        self.assertEqual([ok for ok, _ in said()], [True, False])
        self.assertIn("NetMedic has no access yet", said()[1][1])
        steps = said(user_token=sim.TOKEN)
        self.assertEqual({ok for ok, _ in steps}, {True, None})
        self.assertEqual(len([1 for ok, _ in steps if ok is None]), 1, "only the remark about trash and templates")
        self.assertIn("Signed in to GLPI 10.0.18 as NetMedic, with the older API", steps[0][1])
        self.assertIn("The profile Read inventory can only read assets", steps[1][1])
        self.assertIn("Computers, laptops and servers: 3", steps[2][1])
        self.sim.forbidden = {"Phone"}
        self.assertIn((False, "Phones: this user may not read them"), said(user_token=sim.TOKEN))
        self.connect()
        steps = said(**OAUTH)
        self.assertIn("with the new API in version 2.3.0", steps[0][1])
        self.assertIn("the new API does not tell them of others", steps[-1][1])
        self.assertEqual(self.links.db.all("SELECT * FROM remote"), [], "a test stores nothing")


class Versions(Assets):
    """Which API a GLPI offers, and what its answers mean. 1.8.0 asked at /api.php/v2/ without the access, and took 401 for "too old"."""
    TWELVE = "2.3.0 3.0.0"

    def paths(self):
        return [p.split("?")[0] for _, p, *_ in self.sim.asked]

    def why(self, **more):
        with self.assertRaises(UserError) as e:
            self.connect(**more)
        self.assertFalse(self.g.on)
        return str(e.exception)

    def tried(self, **more):
        return [(s["ok"], s["text"]) for s in self.g.try_settings(dict({"url": self.sim.url}, **more))]

    def whole(self, api):
        """From the button to a device with its asset."""
        n = sim.example(self.sim)
        device = self.device("PC-ACCT-10", "192.0.2.110")
        self.connect()
        info = self.round()
        self.assertEqual((info["api"], info["assets"], info["reads_only"], info["hidden"], info["waiting"]), (api, 6, True, [], 0))
        a = self.g.assets()["Computer:%d" % n["pc"]]
        self.assertEqual((a["user"], a["os"], a["memory"], a["disks"], a["model"], a["serial"]), ("Dana Reed", "Windows 11 Pro", 16384, [["C:", 487424]], "Micro 7010", "EXC7010A"))
        self.assertEqual(info["linked"], 1)
        self.assertEqual(self.refs(), {a["ref"]: device})
        self.assertEqual({k: self.fact(device).get(k) for k in ("model", "serial")}, {"model": "Micro 7010", "serial": "EXC7010A"})
        self.assertEqual({m for m, p, *_ in self.sim.asked if "/token" not in p and not p.endswith("/GraphQL")}, {"GET"}, "nothing but questions")
        self.assertTrue(all(q.startswith("{ NetworkPort(") for q in self.sim.questions), "a question, and no mutation")

    def test_glpi_11(self):
        self.whole("2.3.0")
        self.assertNotIn("/api.php/v2/", self.paths(), "there is no such address in GLPI")

    def test_glpi_12(self):
        self.sim.api = self.TWELVE
        self.whole("2.3.0")

    def test_only_version_3(self):
        self.sim.api = "3.0.0"
        self.whole("3.0.0")
        self.assertIn("/api.php/v3/session", self.paths())

    def test_versions_only_after_signing_in(self):
        self.sim.api, self.sim.root_open = self.TWELVE, False
        self.whole("2.3.0")
        asked = [(p.split("?")[0], h.get("Authorization") or "") for _, p, _, h, _ in self.sim.asked]
        self.assertEqual([p for p, _ in asked][:3], ["/api.php/token", "/api.php/", "/api.php/v2/session"])
        self.assertTrue(asked[1][1].startswith("Bearer eyJ"), "the access is sent with the question after the version")

    def test_versions_only_at_version_2(self):
        self.sim.welcome = ("v2",)
        for self.sim.root_open in (True, False):
            self.connect()
            self.assertEqual(self.round()["api"], "2.3.0")

    def test_the_connection_test_without_an_access(self):
        self.assertEqual(self.tried()[0], (True, "GLPI answers, with the new API in version 2.3.0"))
        self.sim.root_open = False
        steps = self.tried()
        self.assertEqual([ok for ok, _ in steps], [None, False])
        self.assertIn("without signing in (status 401)", steps[0][1])
        self.assertIn("press \"Connect to GLPI\"", steps[1][1])
        self.assertNotIn("GLPI 11 or newer", json.dumps(steps))
        self.assertEqual([h.get("Authorization") for _, _, _, h, _ in self.sim.asked], [None] * len(self.sim.asked))

    def test_an_access_that_ran_out(self):
        for self.sim.bad_token in (400, 401):
            for self.sim.root_open in (True, False):
                with self.subTest(status=self.sim.bad_token, root_open=self.sim.root_open):
                    self.connect()
                    self.sim.expire()
                    self.sim.asked.clear()
                    self.round()
                    self.assertEqual(self.paths()[:4], ["/api.php/", "/api.php/", "/api.php/token", "/api.php/"], "is GLPI well? then one new access, and the same question again")
                    self.assertEqual(self.paths().count("/api.php/token"), 1)

    def test_a_refresh_token_is_not_risked_while_glpi_is_unwell(self):
        """It works only once: if the answer with the new one gets lost, somebody has to connect again."""
        self.connect()
        self.g.access.now = ("", 0.0, "")                  # as after a restart
        for status in (429, 500, 502, 503):
            self.sim.down = status
            self.sim.asked.clear()
            self.assertIn("status %d" % status, self.fails())
            self.assertEqual(self.paths(), ["/api.php/"])
        self.sim.down = None
        self.round()

    def test_a_proxy_that_wants_the_access_everywhere(self):
        """Its 401 is not from GLPI. NetMedic can renew its access all the same."""
        self.connect()
        whole = self.sim.answer
        self.sim.answer = lambda method, path, query, headers, body: whole(method, path, query, headers, body) if headers.get("Authorization") or path.endswith("/token") else (401, b"<html>Sign in</html>", {"Content-Type": "text/html"})
        self.g.access.now = ("", 0.0, "")
        self.round()

    def test_an_access_that_is_never_accepted(self):
        for self.sim.bad_token in (400, 401):
            self.connect()
            kept = self.g.set["refresh"]
            with mock.patch.object(self.g.access, "token", return_value="made-up-access-0123456789"):
                self.sim.asked.clear()
                said = self.fails()
            self.assertIn("does not accept the access of NetMedic (status 401)", said)
            self.assertNotIn("GLPI 11 or newer", said)
            self.assertNotIn("made-up-access", said)
            self.assertEqual((len(self.sim.asked), self.g.set["refresh"]), (2, kept), "it does not ask for ever, and forgets nothing")

    def test_each_status_has_its_own_reason(self):
        words = {401: "does not accept", 403: "refuses its API to NetMedic (status 403)", 404: "no new API there (status 404); that needs GLPI 11 or newer", 429: "too many requests at the moment (status 429)", 500: "answers with status 500; something is wrong there", 200: "does not answer like GLPI"}
        for status, reason in words.items():
            with self.subTest(status):
                self.sim.root_status = status
                said = self.why()
                self.assertIn(reason, said)
                self.assertEqual("GLPI 11 or newer" in said, status == 404)
                self.assertEqual([o for k, o in words.items() if k != status and o in said], [])
        self.sim.root_status = None
        self.connect()
        self.round()

    def test_turned_off_and_without_the_scope(self):
        self.sim.enabled = False
        self.assertIn("the new API of GLPI is turned off", self.why())
        self.assertIn("the new API of GLPI is turned off", self.tried()[0][1])
        self.sim.enabled, self.sim.scopes = True, False
        self.assertIn("allow the scope \"api\"", self.why())

    def test_versions_that_nobody_knows_yet(self):
        self.sim.api = "4.0.0"
        self.assertIn("offers its API in version 4.0.0, but NetMedic knows only 2 and 3", self.why())
        self.sim.api = "20.1.0"
        self.assertIn("version 20.1.0", self.why(), "20 is not 2")
        self.sim.api = "2.3.0 2.10.0"
        self.connect()
        self.assertEqual(self.round()["api"], "2.10.0")

    def test_only_reading_with_every_version(self):
        for self.sim.api in ("2.3.0", self.TWELVE, "3.0.0"):
            for self.sim.root_open in (True, False):
                self.sim.rights = {"computer": 31, "networking": 1}
                self.assertIn("could change computers", self.why())
                self.assertEqual(self.g.set["refresh"], "")
                self.sim.rights = {"computer": 1, "networking": 1}
                self.connect()
                self.assertTrue(self.round()["reads_only"])
                self.g.disconnect("ada")

    def test_an_existing_client_goes_on(self):
        """After an update nobody has to enter anything again, also if connecting had failed before."""
        self.sim.api = self.TWELVE
        self.sim.redirects = [HERE + glpi_oauth.CALLBACK]
        self.g.begin(dict(OAUTH, url=self.sim.url, on=False), "session-of-ada", "ada")          # 1.8.0 came as far as this
        self.g.load()
        self.assertEqual((self.g.set["client_id"], self.g.set["client_secret"]), (sim.CLIENT, sim.SECRET))
        go, cookie = self.g.begin({}, "session-of-ada", "ada")
        self.g.access.finish({k: v[0] for k, v in parse_qs(urlsplit(self.sim.allow(go)).query).items()}, cookie, lambda session: True)
        self.round()
        self.g.load()
        self.assertEqual(self.round()["api"], "2.3.0")


class Matching(unittest.TestCase):
    """The rules by themselves: which signs are enough, and which are not."""

    def asset(self, n, name, macs=(), serial="", ips=(), kind="Computer", **more):
        return glpi_api.asset(kind, n, name, serial=serial, nics=[glpi_api.nic(m[0] if isinstance(m, tuple) else "Ethernet", m[1] if isinstance(m, tuple) else m, ips if i == 0 else []) for i, m in enumerate(macs)] or [glpi_api.nic("Ethernet", "", ips)] * bool(ips), **more)

    def device(self, n, name, mac=None, ip=None, address="", state="known"):
        return {"id": n, "name": name, "mac": mac, "ip": ip, "address": address, "state": state}

    def match(self, assets, rows, serials=None, joined=None, refused=()):
        return matching.match(matching.Assets({a["ref"]: a for a in assets}), matching.Devices(rows, serials), joined, refused)

    def sure(self, *a, **k):
        found, asked = self.match(*a, **k)
        return {ref: how for ref, (_, how) in found.items()}, asked

    def test_repeated_names_are_parsed_once_and_stay_ambiguous(self):
        from unittest.mock import patch
        assets = [self.asset(i, "sharedhost.office.local") for i in range(1, 31)]
        rows = [self.device(i, "sharedhost") for i in range(1, 31)]
        with patch.object(matching.Assets, "hosts", side_effect=matching.Assets.hosts) as hosts:
            found, asked = self.match(assets, rows)
            self.assertFalse(found)
            self.assertTrue(asked)
            self.assertEqual(hosts.call_count, len(assets))

    def test_a_description_in_parentheses(self):
        for name in ("PC-ACCT-10 (Dana Reed)", "PC-ACCT-10(Dana Reed)", "pc-acct-10 [Dana Reed]", "PC-ACCT-10 (Dana Reed", "PC-ACCT-10.example.com (Dana Reed, Accounting (2nd floor))", "  PC-ACCT-10  "):
            with self.subTest(name):
                a = self.asset(1, name)
                self.assertEqual(self.sure([a], [self.device(5, "PC-ACCT-10")])[0], {"Computer:1": "name"})
                self.assertEqual(a["name"], " ".join(name.split()), "the name as GLPI shows it is kept")
        self.assertEqual(self.sure([self.asset(1, "PC-ACCT-10")], [self.device(5, "PC-ACCT-10 (Dana Reed)")])[0], {"Computer:1": "name"})

    def test_the_hardware_address(self):
        found, asked = self.sure([self.asset(1, "PC-A1", ["00:00:5e:00:53:10", "00:00:5e:00:53:11"])], [self.device(5, "Reception desk", "00:00:5e:00:53:11")])
        self.assertEqual((found, asked), ({"Computer:1": "mac"}, []), "each of its network cards is good for that, also the one for wireless")

    def test_a_made_up_or_virtual_hardware_address_proves_nothing(self):
        for mac, name in (("02:00:5e:00:53:10", "Wi-Fi"), ("00:00:5e:00:53:10", "ExampleVPN Virtual Adapter"), ("00:00:5e:00:53:10", "Fortinet SSL VPN"), ("00:00:5e:00:53:10", "docker0")):
            with self.subTest((mac, name)):
                found, asked = self.sure([self.asset(1, "PC-A1", [(name, mac)])], [self.device(5, "Reception desk", mac)])
                self.assertEqual((found, len(asked)), ({}, 1))
                self.assertIn("made-up one or belongs to a virtual network card", asked[0]["text"])
        self.assertEqual(self.sure([self.asset(1, "PC-A1", [("Wi-Fi", "02:00:5e:00:53:10")])], [self.device(5, "pc-a1", "02:00:5e:00:53:10")])[0], {"Computer:1": "name"}, "with the name it is enough")

    def test_a_hardware_address_that_two_assets_have(self):
        found, asked = self.sure([self.asset(1, "PC-A1", ["00:00:5e:00:53:10"]), self.asset(2, "PC-A2", ["00:00:5e:00:53:10"])], [self.device(5, "Reception desk", "00:00:5e:00:53:10")])
        self.assertEqual((found, {x["ref"] for x in asked}), ({}, {"Computer:1", "Computer:2"}))
        self.assertIn("more than one asset has it", asked[0]["text"])

    def test_the_serial_number(self):
        a = self.asset(1, "Front desk printer", serial="EXP-400 D")
        self.assertEqual(self.sure([a], [self.device(5, "Printer 1")], {5: {"exp400d"}})[0], {"Computer:1": "serial"})
        found, asked = self.sure([a, self.asset(2, "Another", serial="EXP400D")], [self.device(5, "Printer 1")], {5: {"EXP400D"}})
        self.assertEqual((found, len(asked)), ({}, 2))
        for nothing in ("To be filled by O.E.M.", "Default string", "0000000", "System Serial Number", "N/A", "123456789", "None", "xxxxxx"):
            with self.subTest(nothing):
                self.assertEqual(self.sure([self.asset(1, "A", serial=nothing)], [self.device(5, "B")], {5: {nothing}}), ({}, []))

    def test_an_address_alone_is_never_enough(self):
        found, asked = self.sure([self.asset(1, "PC-A1", ips=["192.0.2.10"])], [self.device(5, "Reception desk", None, "192.0.2.10")])
        self.assertEqual((found, len(asked), asked[0]["conflict"]), ({}, 1, False))
        self.assertIn("addresses change", asked[0]["text"])

    def test_a_name_that_is_only_similar_is_never_enough(self):
        a = self.asset(1, "PC-ACCT-10")
        for name in ("PC-ACCT-1", "PC-ACCT-100", "PC-ACCT-10B", "ACCT-10", "PCACCT10"):
            with self.subTest(name):
                self.assertEqual(self.sure([a], [self.device(5, name)]), ({}, []))
        for name in ("PC-ACCT-10 - reception", "PC-ACCT-10 old one"):
            with self.subTest(name):
                found, asked = self.sure([a], [self.device(5, name)])
                self.assertEqual((found, len(asked)), ({}, 1), "worth a question")

    def test_names_that_many_machines_have(self):
        for name in ("Printer", "printer 2", "SERVER1", "PC-01", "localhost", "Laptop", "10", "raspberrypi", "iPhone"):
            with self.subTest(name):
                self.assertEqual(self.sure([self.asset(1, name)], [self.device(5, name)])[0], {})

    def test_the_same_name_twice(self):
        found, asked = self.sure([self.asset(1, "PC-ACCT-10"), self.asset(2, "PC-ACCT-10")], [self.device(5, "PC-ACCT-10")])
        self.assertEqual((found, len(asked)), ({}, 2))
        found, asked = self.sure([self.asset(1, "PC-ACCT-10")], [self.device(5, "PC-ACCT-10"), self.device(6, "pc-acct-10")])
        self.assertEqual((found, len(asked)), ({}, 2))
        found, _ = self.sure([self.asset(1, "PC-ACCT-10", ["00:00:5e:00:53:10"]), self.asset(2, "PC-ACCT-10")], [self.device(5, "PC-ACCT-10", "00:00:5e:00:53:10")])
        self.assertEqual(found, {"Computer:1": "mac"}, "the hardware address decides")

    def test_domains(self):
        self.assertEqual(self.sure([self.asset(1, "mail.example.com")], [self.device(5, "Mail", address="mail.example.com")])[0], {"Computer:1": "name"})
        self.assertEqual(self.sure([self.asset(1, "mail.example.com")], [self.device(5, "mail")])[0], {"Computer:1": "name"}, "one side without a domain is no contradiction")
        found, asked = self.sure([self.asset(1, "mail.example.com")], [self.device(5, "x", address="mail.example.net")])
        self.assertEqual((found, len(asked)), ({}, 1))
        self.assertIn("one is in the domain example.net, the other in example.com", asked[0]["text"])

    def test_windows_cuts_names_off(self):
        found, asked = self.sure([self.asset(1, "ACCOUNTING-DESKTOP-10")], [self.device(5, "ACCOUNTING-DESK")])
        self.assertEqual((found, len(asked)), ({}, 1))
        self.assertIn("15 characters", asked[0]["text"])

    def test_the_same_name_but_another_hardware_address(self):
        found, asked = self.sure([self.asset(1, "PC-ACCT-10", ["00:00:5e:00:53:10"])], [self.device(5, "PC-ACCT-10", "00:00:5e:00:53:99")])
        self.assertEqual((found, asked[0]["conflict"]), ({}, False))
        self.assertIn("GLPI does not know its hardware address 00:00:5e:00:53:99", asked[0]["text"])
        self.assertEqual(self.sure([self.asset(1, "PC-ACCT-10", ["00:00:5e:00:53:10"])], [self.device(5, "PC-ACCT-10", "02:00:5e:00:53:99")])[0], {"Computer:1": "name"}, "a made-up one says nothing, neither for nor against")
        self.assertEqual(self.sure([self.asset(1, "PC-ACCT-10", [("ExampleVPN Virtual Adapter", "00:00:5e:00:53:fe")])], [self.device(5, "PC-ACCT-10", "00:00:5e:00:53:99")])[0], {"Computer:1": "name"}, "nor does one of a VPN program")

    def test_signs_that_contradict_each_other(self):
        a, b = self.asset(1, "PC-ACCT-10", ["00:00:5e:00:53:10"], "SN-AAAA"), self.asset(2, "PC-ACCT-20", ["00:00:5e:00:53:20"], "SN-BBBB")
        found, asked = self.sure([a, b], [self.device(5, "PC-ACCT-20", "00:00:5e:00:53:10")])
        self.assertEqual((found, asked[0]["conflict"]), ({}, True), "the network card of one, the name of the other")
        self.assertIn("belongs to the asset PC-ACCT-20", asked[0]["text"])
        found, asked = self.sure([a, b], [self.device(5, "x1", "00:00:5e:00:53:10")], {5: {"SN-BBBB"}})
        self.assertEqual((found, {x["ref"] for x in asked}, asked[0]["conflict"]), ({}, {"Computer:1", "Computer:2"}, True))
        found, asked = self.sure([a], [self.device(5, "PC-ACCT-10")], {5: {"SN-CCCC"}})
        self.assertEqual((found, asked[0]["conflict"]), ({}, True))
        self.assertIn("the device has the serial number SNCCCC, and GLPI says SN-AAAA", asked[0]["text"])

    def test_a_laptop_with_two_network_cards(self):
        a = self.asset(1, "NB-SALES-04", ["00:00:5e:00:53:20", ("Wi-Fi", "00:00:5e:00:53:21")])
        found, asked = self.match([a], [self.device(6, "Device 192.0.2.7", "00:00:5e:00:53:21", state="new"), self.device(5, "NB-SALES-04", "00:00:5e:00:53:20")])
        self.assertEqual(found, {"Computer:1": (5, "mac")}, "one asset, one device: the one that also has the name")
        self.assertEqual([(x["device"], x["conflict"]) for x in asked], [(6, False)])
        self.assertIn("second network card", asked[0]["text"])
        found, asked = self.match([a], [self.device(6, "Device 192.0.2.7", "00:00:5e:00:53:21")], joined={"Computer:1": 5})
        self.assertEqual((found, len(asked)), ({}, 1), "also when the other one was joined before")

    def test_dhcp(self):
        """The same machine with another address, and another machine with its old one."""
        a, b = self.asset(1, "PC-A1", ["00:00:5e:00:53:10"], ips=["192.0.2.10"]), self.asset(2, "PC-A2", ["00:00:5e:00:53:20"], ips=["192.0.2.20"])
        found, asked = self.match([a, b], [self.device(5, "Device 192.0.2.20", "00:00:5e:00:53:10", "192.0.2.20", state="new"), self.device(6, "Device 192.0.2.10", "00:00:5e:00:53:20", "192.0.2.10", state="new")])
        self.assertEqual((found, asked), ({"Computer:1": (5, "mac"), "Computer:2": (6, "mac")}, []))

    def test_what_belongs_together_stays_so(self):
        a = self.asset(1, "PC-NEW-NAME")
        self.assertEqual(self.match([a], [self.device(5, "PC-OLD-NAME")], joined={"Computer:1": 5}), ({}, []))
        found, asked = self.match([a, self.asset(2, "PC-X", ["00:00:5e:00:53:10"])], [self.device(5, "PC-OLD-NAME", "00:00:5e:00:53:10")], joined={"Computer:1": 5})
        self.assertEqual((found, asked[0]["ref"], asked[0]["conflict"]), ({}, "Computer:2", True), "but a better sign for another one is worth a look")

    def test_what_somebody_refused_stays_refused(self):
        a, d = self.asset(1, "PC-ACCT-10", ["00:00:5e:00:53:10"]), self.device(5, "PC-ACCT-10", "00:00:5e:00:53:10")
        self.assertEqual(self.match([a], [d], refused={(5, "Computer:1")}), ({}, []))
        self.assertEqual(self.match([a], [d], refused={(None, "Computer:1")}), ({}, []))

    def test_thousands_in_a_moment(self):
        assets = [self.asset(i, "PC-%05d" % i, ["00:00:5e:%02x:%02x:%02x" % (i >> 16, i >> 8 & 255, i & 255)], "SN%06d" % i, ["10.%d.%d.%d" % (i >> 16, i >> 8 & 255, i & 255)]) for i in range(1, 5001)]
        rows = [self.device(i, "PC-%05d" % i if i % 2 else "Device number %d" % i, "00:00:5e:%02x:%02x:%02x" % (i >> 16, i >> 8 & 255, i & 255) if i % 3 else None, "10.9.%d.%d" % (i >> 8, i & 255)) for i in range(1, 5001)]
        began = time.monotonic()
        found, _ = self.match(assets, rows)
        self.assertEqual(len(found), sum(1 for i in range(1, 5001) if i % 2 or i % 3))
        self.assertTrue(all(ref == "Computer:%d" % d for ref, (d, _) in found.items()))
        self.assertLess(time.monotonic() - began, 5)


class Filling(Assets):
    """What a confirmed match changes, what it does not touch, and the way back."""

    def ready(self, **more):
        n = sim.example(self.sim)
        self.on(**more)
        return n

    def test_before_and_after(self):
        n = self.ready()
        key = self.device("PC-ACCT-10", "192.0.2.110", category="other")
        self.monitor.store.write(("UPDATE device SET first = 1000, last = 2000, checked = 3000, ip = '192.0.2.110' WHERE id = ?", (key,)))
        devices.add_log(self.monitor.store, key, "ada", {"text": "New keyboard"}, time.time())
        before = self.row(key)
        self.assertEqual(self.round()["linked"], 1)
        d = self.row(key)
        self.assertEqual((d["name"], d["category"], d["location"], d["department"]), ("PC-ACCT-10", "workstation", "Main office > Floor 2 > Accounting", "Accounting"))
        self.assertEqual(self.fact(key), {"user": "Dana Reed", "category": "workstation", "maker": "Example Computers", "model": "Micro 7010", "serial": "EXC7010A", "asset": "A-0110", "os": "Windows 11 Pro 23H2", "cpu": "Example CPU i5-12500T", "memory": "16 GB", "storage": "C: 476 GB",
                                          "location": "Main office > Floor 2 > Accounting", "department": "Accounting", "status": "In use", "entity": "Example Company"})
        self.assertEqual({k: d[k] for k in d if k not in ("category", "location", "department")}, {k: before[k] for k in before if k not in ("category", "location", "department")}, "address, hardware address, when it was seen and everything else stay")
        self.assertEqual(len(self.monitor.store.all("SELECT * FROM device_log WHERE device = ?", key)), 1)
        self.assertEqual(self.refs(), {"Computer:%d" % n["pc"]: key})
        a = inventory.about(self.links, d, True, time.time())
        r = {x["field"]: x for x in a["rows"]}
        self.assertEqual((r["serial"]["ours"], r["serial"]["source"], r["category"]["ours"]), ("EXC7010A", "GLPI", "Workstation"))
        self.assertGreater(r["serial"]["synced"], time.time() - 60)
        self.assertEqual((a["asset"]["name"], a["asset"]["inventoried"]), ("PC-ACCT-10 (Dana Reed)", "2026-12-20 08:15"))

    def test_kinds(self):
        self.ready()
        keys = {n: self.device(n, category="other") for n in ("NB-SALES-04", "srv-files-1", "PRN-F2", "SW-CORE-1", "TEL-101")}
        self.round()
        self.assertEqual({n: self.row(k)["category"] for n, k in keys.items()}, {"NB-SALES-04": "laptop", "srv-files-1": "server", "PRN-F2": "printer", "SW-CORE-1": "switch", "TEL-101": "phone"})
        self.assertEqual(self.fact(keys["srv-files-1"])["storage"], "C: 200 GB, D: 7.5 TB")

    def test_what_somebody_has_entered_stays(self):
        self.ready(auto="all")
        key = self.device("PC-ACCT-10", category="server", location="Basement", department="Accounting")
        self.round()
        d = self.row(key)
        self.assertEqual((d["category"], d["location"], d["department"]), ("server", "Basement", "Accounting"))
        s = inventory.Book(self.links).sort()
        self.assertEqual([(x[0], x[2]) for x in s["conflict"]], [(key, "Both say something else about: Kind, Location")])
        self.round()
        self.assertEqual(self.row(key)["location"], "Basement")

    def test_what_came_from_glpi_follows_glpi(self):
        n = self.ready()
        key = self.device("PC-ACCT-10")
        self.round()
        self.sim.change("Computer", n["pc"], locations_id=self.sim.named("Location", "Main office > Floor 3"), users_id=self.sim.user("sfox"), serial="EXC7010Z")
        self.round()
        self.assertEqual((self.row(key)["location"], self.fact(key)["user"], self.fact(key)["serial"]), ("Main office > Floor 3", "Sam Fox", "EXC7010Z"))
        devices.save(self.monitor.store, dict({f: self.row(key)[f] for f in ("name", "category", "address", "department")}, location="Basement"), key)          # somebody knows better
        self.sim.change("Computer", n["pc"], locations_id=self.sim.named("Location", "Main office > Floor 4"))
        self.round()
        self.assertEqual(self.row(key)["location"], "Basement")

    def test_what_glpi_forgets_stays_here(self):
        n = self.ready()
        key = self.device("PC-ACCT-10")
        self.round()
        before = self.fact(key)
        self.sim.change("Computer", n["pc"], serial="", users_id=0)
        self.round()
        self.assertEqual(self.fact(key), before)
        self.sim.change("Computer", n["pc"], is_deleted=1)
        self.round()
        self.assertEqual((self.fact(key), self.refs()), (before, {}))
        self.assertTrue(self.row(key), "NetMedic never deletes a device because of GLPI")

    def test_an_asset_that_may_not_be_read_for_a_while_keeps_its_device(self):
        self.ready()
        key = self.device("PRN-F2")
        self.round()
        self.sim.forbidden = {"Printer"}
        self.round()
        self.assertEqual(list(self.refs().values()), [key])

    def test_changing_nothing_by_itself(self):
        self.ready(auto="off")
        key = self.device("PC-ACCT-10", category="other")
        info = self.round()
        self.assertEqual((info["linked"], info["filled"], self.fact(key), self.row(key)["category"]), (1, 0, {}, "other"))

    def test_only_the_chosen_fields(self):
        self.ready(fields=["serial", "location"])
        key = self.device("PC-ACCT-10", category="other")
        self.round()
        self.assertEqual((set(self.fact(key)), self.row(key)["category"]), ({"serial", "location"}, "other"))

    def test_without_the_assigned_user_no_name_of_a_person_is_kept(self):
        self.ready()
        key = self.device("PC-ACCT-10")
        self.round()
        self.assertEqual(self.fact(key)["user"], "Dana Reed")
        others = {k: v for k, v in self.fact(key).items() if k != "user"}
        self.on(fields=[f for f in self.g.set["fields"] if f != "user"])
        for _ in range(2):
            self.round()
            self.assertEqual(self.fact(key), others)
            for table in ("fact", "enrich", "ignored", "remote", "link", "change", "service"):
                self.assertNotIn("Reed", json.dumps([dict(r) for r in self.links.db.all("SELECT * FROM " + table)]), table)
        change = [r for b in inventory.history(self.links, True)["batches"] for r in b["rows"] if r["field"] == "user"]
        self.assertEqual([(r["after"], bool(r["undone"])) for r in change], [("", True)])
        self.on(fields=["user"])                            # somebody changes their mind
        self.round()
        self.assertEqual(self.fact(key)["user"], "Dana Reed")

    def test_the_description_is_only_taken_over_if_somebody_wants_it(self):
        self.assertNotIn("text", self.g.set["fields"])
        self.sim.asset("Computer", "PC-A1", comment="Borrowed by Dana Reed until May")
        key = self.device("PC-A1")
        self.on()
        self.round()
        self.assertEqual(self.row(key)["text"], "")
        self.on(fields=["text"])
        self.round()
        self.assertEqual(self.row(key)["text"], "Borrowed by Dana Reed until May")

    def test_a_suggestion_changes_nothing(self):
        self.ready()
        key = self.device("Reception desk", "192.0.2.110", category="other")
        info = self.round()
        self.assertEqual((info["linked"], info["possible"], info["filled"], self.fact(key), self.row(key)["category"]), (0, 1, 0, {}, "other"))

    def test_found_devices(self):
        """A device that was just found belongs to an asset as well. It is put into the list only if somebody wants that."""
        self.ready()
        key = self.found("Device 192.0.2.110", "192.0.2.110", "00:00:5e:00:53:10")
        self.round()
        d = self.row(key)
        self.assertEqual((d["state"], d["name"], d["category"], self.fact(key)["user"]), ("new", "PC-ACCT-10", "workstation", "Dana Reed"))
        self.on(bring="found", preview=False)
        self.round()
        self.assertEqual(self.row(key)["state"], "known")
        self.assertEqual(len(self.monitor.store.all("SELECT * FROM device")), 1, "no second one is made")

    def test_no_device_is_ever_made_twice(self):
        self.ready(bring="found", preview=False)
        self.device("PC-ACCT-10", mac="00:00:5e:00:53:10")
        self.found("Device 192.0.2.111", "192.0.2.111", "00:00:5e:00:53:11")          # its wireless card
        self.found("nb-sales-04", "192.0.2.120", "00:00:5e:00:53:20")
        for _ in range(3):
            self.round()
        self.assertEqual(sorted((d["name"], d["state"]) for d in self.monitor.store.all("SELECT * FROM device")), [("Device 192.0.2.111", "new"), ("PC-ACCT-10", "known"), ("nb-sales-04", "known")])
        self.assertEqual(len(self.refs()), 2)
        self.assertIn("second network card", inventory.Book(self.links).sort()["possible"][0][2])

    def test_long_places_keep_their_end(self):
        self.assertEqual(inventory.short_place("Example Company > Building with a very long name > Floor 3 > Room 312", 60), "Building with a very long name > Floor 3 > Room 312")
        self.assertEqual(len(inventory.short_place("x" * 100, 60)), 60)
        self.assertTrue(inventory.alike("location", "Floor 2", "Main office > floor 2"))
        self.assertFalse(inventory.alike("location", "Floor 2", "Floor 2 > Accounting"))

    def test_two_words_for_the_same(self):
        for field, a, b, same in (("status", "Active", "In use", True), ("status", "Active", "Retired", False), ("status", "Retired", "retired", True), ("os", "Windows 11", "Windows 11 Pro 23H2", True), ("os", "Windows 1", "Windows 11 Pro", False), ("serial", "exp-400 d", "EXP400D", True), ("name", "PC-A1", "pc-a1.example.com", True), ("model", "ES-48", "ES-48-T", False)):
            with self.subTest((field, a, b)):
                self.assertEqual((inventory.alike(field, a, b), inventory.alike(field, b, a)), (same, same))
        for name, free in (("Device 192.0.2.7", True), ("192.0.2.7", True), ("Device 2001:db8::7", True), ("2001:db8::7", True), ("", True), ("Reception", False), ("Device 7", False), ("pc-7", False), ("1.2", False)):
            with self.subTest(name):
                self.assertEqual(inventory.unnamed({"name": name}), free)

    # --- several sources

    def netbox(self, device, **record):
        """An entry of NetBox that belongs to this device, as if it had been read."""
        n = self.links.services["netbox"]
        if not n.on:
            n.set = dict(n.set, on=True, url="https://netbox.example.com", token="t")
        r = dict({"ref": "device:1", "kind": "device", "name": "x", "address": "", "addresses": [], "macs": [], "status": "active", "state": "Active", "site": "", "room": "", "role": "", "maker": "", "model": "", "serial": "", "asset": "", "platform": "", "department": ""}, **record)
        self.links.db.write(("INSERT OR REPLACE INTO remote VALUES ('netbox', 'record', ?, ?, ?, 0)", (r["ref"], r["name"], json.dumps(r))))
        unify.choose(self.links, "netbox", r["ref"], device, time.time())

    def ours(self, key, field):
        b = inventory.Book(self.links)
        return b.ours(b.rows[key], field)[:2]

    def test_which_source_counts(self):
        """NetBox for the network, GLPI for everything else, unless somebody has set it differently."""
        self.ready(auto="off")
        pc, sw = self.device("PC-ACCT-10", category="workstation"), self.device("SW-CORE-1", category="switch")
        self.round()                                       # they belong together; with another serial number in NetBox from the start, NetMedic would ask
        self.netbox(pc, ref="device:1", serial="NB-PC", maker="Someone")
        self.netbox(sw, ref="device:2", serial="NB-SW", model="ES-48-T")
        self.on(auto="missing")
        self.round()
        self.assertEqual((self.ours(pc, "serial"), self.ours(sw, "serial")), (("NB-PC", "netbox"), ("NB-SW", "netbox")), "only missing ones are filled in, and these are not missing")
        rows = {(r["field"]): r["state"] for r in inventory.Book(self.links).compare(self.row(pc), self.g.assets()[next(k for k, d in self.refs().items() if d == pc)])}
        self.assertEqual((rows["serial"], rows["maker"], rows["model"]), ("weaker", "weaker", "same"))
        self.on(auto="all")
        self.round()
        self.assertEqual((self.ours(pc, "serial"), self.ours(sw, "serial"), self.ours(sw, "model")), (("EXC7010A", "glpi"), ("NB-SW", "netbox"), ("ES-48-T", "netbox")))
        self.on(first_serial="netbox", first_model="glpi")
        self.round()
        self.assertEqual((self.ours(pc, "serial"), self.ours(sw, "model")), (("NB-PC", "netbox"), ("ES-48", "glpi")))
        self.links.services["netbox"].set["on"] = False
        self.assertEqual(self.ours(pc, "serial"), ("EXC7010A", "glpi"), "nothing was overwritten: each source keeps what it says")

    def test_what_the_device_says_itself(self):
        n = self.ready()
        key = self.device("SW-CORE-1", category="switch")
        self.links.db.write(("INSERT INTO agent (device, born, setup, state) VALUES (?, ?, '{}', ?)", (key, self.row(key)["created"], json.dumps({"hardware": {"maker": "Example Networks", "model": "ES-48", "serial": "EXS99X"}, "who": {"name": "sw-core-1"}}))))
        self.round()
        self.assertEqual(self.refs(), {})
        x = inventory.Book(self.links).sort()["conflict"][0]
        self.assertEqual((x[0], x[1]), (key, "NetworkEquipment:%d" % n["switch"]))
        self.assertIn("serial number EXS99X, and GLPI says EXS48E", x[2])

    # --- by hand, with a look before

    def wish(self, **more):
        body = dict({"devices": "all", "mode": "missing"}, **more)
        return body, inventory.preview(self.links, body, True, time.time())[0]

    def test_a_look_before_a_change(self):
        self.ready(auto="off")
        a, b = self.device("PC-ACCT-10", category="other"), self.device("PRN-F2", category="printer", location="Basement")
        self.round()
        body, seen = self.wish(fields=["category", "location", "serial"])
        self.assertEqual({r["name"]: {c["label"]: (c["ours"], c["theirs"]) for c in r["changes"]} for r in seen["rows"]}, {"PC-ACCT-10": {"Kind": ("", "Workstation"), "Location": ("", "Main office > Floor 2 > Accounting"), "Serial number": ("", "EXC7010A")}, "PRN-F2": {"Serial number": ("", "EXP400D")}})
        self.assertEqual((seen["devices"], seen["values"], self.fact(a)), (2, 4, {}), "looking changes nothing")
        out = inventory.apply(self.links, "ada", dict(body, stamp=seen["stamp"]), time.time())
        self.assertEqual((out["values"], out["devices"], self.row(a)["category"], self.row(b)["location"]), (4, 2, "workstation", "Basement"))
        with self.assertRaises(UserError) as e:
            inventory.apply(self.links, "ada", dict(body, stamp=seen["stamp"]), time.time())
        self.assertIn("changed since the preview", str(e.exception))
        body, seen = self.wish(devices=[b], mode="force", fields=["location"])
        inventory.apply(self.links, "ada", dict(body, stamp=seen["stamp"]), time.time())
        self.assertEqual(self.row(b)["location"], "Main office > Floor 2", "somebody has decided it")

    def test_a_wish_that_makes_no_sense(self):
        self.ready()
        self.round()
        for body in (None, {}, {"devices": [], "mode": "missing"}, {"devices": "all", "mode": "everything"}, {"devices": [True], "mode": "all"}, {"devices": "all", "mode": "all", "fields": []}, {"devices": "all", "mode": "all", "fields": ["address"]}, {"devices": "all", "mode": "all", "x": 1}):
            with self.subTest(body), self.assertRaises(UserError):
                inventory.preview(self.links, body, True, time.time())

    def test_undoing(self):
        n = self.ready()
        key = self.device("PC-ACCT-10", category="other", location="")
        before = self.row(key)
        self.round()
        h = inventory.history(self.links, True)
        self.assertEqual((h["total"], h["batches"][0]["who"], h["batches"][0]["devices"]), (1, "NetMedic", 1))
        out = inventory.undo(self.links, "ada", {"batch": h["batches"][0]["batch"]}, time.time())
        self.assertEqual((out["values"], out["kept"]), (h["batches"][0]["values"], []))
        self.assertEqual((self.row(key), self.fact(key)), (before, {}))
        self.assertEqual(self.refs(), {"Computer:%d" % n["pc"]: key}, "they still belong together")
        self.round()
        self.assertEqual((self.row(key), self.fact(key)), (before, {}), "the next synchronization does not fill it in again")
        self.sim.change("Computer", n["pc"], serial="EXC7010Z")
        self.round()
        self.assertEqual(self.fact(key), {"serial": "EXC7010Z"}, "but what is new in GLPI")
        h = inventory.history(self.links, True)["batches"]
        self.assertEqual((h[1]["undone"], h[1]["undone_by"], h[0]["values"]), (h[1]["values"], "ada", 1), "all of it stays in the list")
        with self.assertRaises(UserError):
            inventory.undo(self.links, "ada", {"batch": h[1]["batch"]}, time.time())

    def test_undoing_leaves_what_was_changed_since(self):
        self.ready()
        key = self.device("PC-ACCT-10", category="other")
        self.round()
        devices.save(self.monitor.store, dict({f: self.row(key)[f] for f in ("name", "address", "department", "category")}, location="Basement"), key)
        batch = inventory.history(self.links, True)["batches"][0]
        out = inventory.undo(self.links, "ada", {"batch": batch["batch"]}, time.time())
        self.assertEqual((out["kept"], self.row(key)["location"], self.row(key)["category"]), (["PC-ACCT-10: Location"], "Basement", "other"))

    def test_undoing_one_value_and_an_update(self):
        n = self.ready()
        key = self.device("PC-ACCT-10")
        self.round()
        self.sim.change("Computer", n["pc"], locations_id=self.sim.named("Location", "Main office > Floor 9"), serial="EXC7010Z")
        self.round()
        rows = {r["field"]: r for r in inventory.history(self.links, True)["batches"][0]["rows"]}
        self.assertEqual((rows["location"]["before"], rows["location"]["after"]), ("Main office > Floor 2 > Accounting", "Main office > Floor 9"))
        inventory.undo(self.links, "ada", {"ids": [rows["location"]["id"]]}, time.time())
        self.assertEqual((self.row(key)["location"], self.fact(key)["location"], self.fact(key)["serial"]), ("Main office > Floor 2 > Accounting", "Main office > Floor 2 > Accounting", "EXC7010Z"))
        self.round()
        self.assertEqual(self.row(key)["location"], "Main office > Floor 2 > Accounting")

    def test_undoing_brings_a_found_device_back(self):
        self.ready(bring="found", preview=False)
        key = self.found("Device 192.0.2.110", "192.0.2.110", "00:00:5e:00:53:10")
        self.round()
        self.assertEqual((self.row(key)["state"], self.row(key)["name"]), ("known", "PC-ACCT-10"))
        inventory.undo(self.links, "ada", {"batch": inventory.history(self.links, True)["batches"][0]["batch"]}, time.time())
        self.assertEqual((self.row(key)["state"], self.row(key)["name"]), ("new", "Device 192.0.2.110"))
        self.round()
        self.assertEqual((self.row(key)["state"], self.row(key)["name"]), ("new", "Device 192.0.2.110"))

    def test_a_difference_that_is_all_right(self):
        n = self.ready()
        key = self.device("PC-ACCT-10", category="workstation", location="Basement")
        self.round()
        conflicts = lambda: [x[0] for x in inventory.Book(self.links).sort()["conflict"]]
        self.assertEqual(conflicts(), [key])
        inventory.ignore(self.links, "ada", {"device": key, "field": "location", "on": True}, time.time())
        self.assertEqual(conflicts(), [])
        self.sim.change("Computer", n["pc"], locations_id=self.sim.named("Location", "Main office > Floor 9"))
        self.round()
        self.assertEqual(conflicts(), [key], "until one side changes")
        inventory.ignore(self.links, "ada", {"device": key, "field": "location", "on": True}, time.time())
        inventory.ignore(self.links, "ada", {"device": key, "field": "location", "on": False}, time.time())
        self.assertEqual(conflicts(), [key])

    def test_by_hand(self):
        n = self.ready()
        key, ref = self.device("Reception desk", "192.0.2.110", category="other"), "Computer:%d" % n["pc"]
        self.round()
        self.assertEqual(inventory.Book(self.links).sort()["possible"][0][:2], (key, ref))
        inventory.associate(self.links, "ada", {"ref": ref, "device": key}, time.time())
        self.assertEqual((self.refs(), self.fact(key)["serial"], self.row(key)["name"]), ({ref: key}, "EXC7010A", "Reception desk"))
        self.round()
        self.assertEqual(self.refs(), {ref: key})
        inventory.ignore(self.links, "ada", {"device": key, "ref": ref, "on": True}, time.time())
        self.round()
        s = inventory.Book(self.links).sort()
        self.assertEqual((self.refs(), s["possible"]), ({}, []), "it does not guess again")
        self.assertEqual([x[0] for x in s["absent"]], [key])
        inventory.associate(self.links, "ada", {"ref": ref, "device": None}, time.time())
        self.device("PC-ACCT-10")
        self.round()
        self.assertEqual(self.refs(), {})
        with self.assertRaises(UserError):
            inventory.associate(self.links, "ada", {"ref": "Computer:999999", "device": key}, time.time())

    def test_the_lists(self):
        n = self.ready(auto="off", silent=30)
        now = time.time()
        a, b, c = self.device("PC-ACCT-10", category="other"), self.device("Camera at the gate", category="camera"), self.device("PRN-F2")
        self.monitor.store.write(("UPDATE device SET last = ? WHERE id = ?", (now, a)), ("UPDATE device SET last = ? WHERE id = ?", (now - 60 * 86400, c)))
        gone = self.found("old-visitor", "192.0.2.99", last=now - 60 * 86400)
        self.round()
        s = inventory.Book(self.links).sort()
        self.assertEqual({x[0] for x in s["confirmed"]}, {a, c})
        self.assertIn("Kind", next(x[2] for x in s["missing"] if x[0] == a))
        self.assertEqual([x[0] for x in s["absent"]], [b])
        self.assertNotIn(gone, [x[0] for x in s["absent"]])
        self.assertEqual({x[1] for x in s["unseen"]}, {"Printer:%d" % n["printer"], "Computer:%d" % n["laptop"], "Computer:%d" % n["server"], "NetworkEquipment:%d" % n["switch"], "Phone:%d" % n["phone"]})
        self.assertEqual(s["synced"], [])
        self.on(auto="missing")
        self.round()
        self.assertEqual({x[0] for x in inventory.Book(self.links).sort()["synced"]}, {a, c})
        for kind, _ in inventory.KINDS:
            got = inventory.search(self.links, kind, "", 0, True, now)
            self.assertEqual(got["counts"][kind], got["total"])
        self.assertEqual([r["asset"]["host"] for r in inventory.search(self.links, "confirmed", "dana", 0, True, now)["rows"]], ["PC-ACCT-10"])
        self.assertEqual(inventory.search(self.links, "confirmed", "EXP400D", 0, True, now)["total"], 1)

    def test_assets_that_the_choice_leaves_out_are_not_missing_in_glpi(self):
        self.sim.asset("Computer", "PC-S1", location="South")
        self.sim.asset("Computer", "PC-N1", location="North")
        self.device("PC-N1")
        self.on(locations="South")
        self.round()
        self.assertIn("not among those that NetMedic reads", inventory.Book(self.links).sort()["absent"][0][2])

    # --- privacy

    def test_who_may_not_see_persons(self):
        self.ready()
        key = self.device("PC-ACCT-10")
        nb = self.device("Reception desk", "192.0.2.120")
        self.round()
        d, now = self.row(key), time.time()
        ref = next(iter(self.refs()))
        everything = lambda people: json.dumps([inventory.search(self.links, k, "", 0, people, now) for k, _ in inventory.KINDS] + [inventory.pair(self.links, key, ref, people, now), inventory.about(self.links, d, people, now), inventory.about(self.links, self.row(nb), people, now), inventory.history(self.links, people),
                                                 inventory.preview(self.links, {"devices": "all", "mode": "force"}, people, now)[0], inventory.decorate(self.links, [{"id": key}, {"id": nb}], people, now), self.g.things()])
        self.assertIn("Dana Reed", everything(True))
        shown = everything(False)
        for word in ("Dana", "Reed", "dreed", "Sam", "Fox", "sfox"):
            self.assertNotIn(word, shown)
        self.assertIn("PC-ACCT-10", shown)
        self.assertEqual(inventory.search(self.links, "confirmed", "dana", 0, False, now)["total"], 0, "and the search does not give it away")

    # --- when it happens

    def test_when(self):
        now = time.time()
        self.ready(every=0)
        self.assertTrue(self.g.due(now), "once at the beginning")
        self.round()
        self.assertFalse(self.g.due(now + 400 * 86400), "by hand only")
        self.links.db.write(("UPDATE service SET next = NULL", ()))
        self.assertTrue(self.g.due(now))
        for every in (60, 360, 720, 1440):
            self.on(every=every)
            self.round()
            self.assertFalse(self.g.due(now + every * 60 - 60))
            self.assertTrue(self.g.due(now + every * 60 + 60))

    def test_after_a_scan(self):
        self.ready(every=0)
        self.round()
        self.g.also(time.time())
        self.assertFalse(self.g.due(time.time()))
        self.monitor.devices.last_scan = time.time()
        self.g.also(time.time())
        self.assertTrue(self.g.due(time.time()))
        self.round()
        self.g.also(time.time())
        self.assertFalse(self.g.due(time.time()), "once for each scan")
        self.on(after_scan=False)
        self.round()
        self.monitor.devices.last_scan += 1
        self.g.also(time.time())
        self.assertFalse(self.g.due(time.time()))

    def test_two_rounds_change_nothing_twice(self):
        self.ready()
        self.device("PC-ACCT-10")
        first, second = self.round(), self.round()
        self.assertGreater(first["filled"], 5)
        self.assertEqual((second["filled"], inventory.history(self.links, True)["total"]), (0, 1))

    def test_a_device_that_was_deleted(self):
        self.ready()
        key = self.device("PC-ACCT-10")
        self.round()
        devices.delete(self.monitor.store, key)
        self.assertEqual(self.device("Something else", category="other"), key, "SQLite gives the number a second time")
        self.assertEqual(inventory.about(self.links, self.row(key), True, time.time())["rows"], [], "it is not the same device")
        self.links.clean_up({"monitor_days": 30}, time.time())
        self.assertEqual((self.links.db.all("SELECT * FROM fact"), self.refs()), ([], {}))
        self.assertTrue(self.links.db.all("SELECT * FROM enrich"), "what was done stays in the list")

    def test_missing_in_netbox(self):
        self.ready()
        pc, sw = self.device("PC-ACCT-10", category="workstation"), self.device("SW-CORE-1", category="switch")
        self.round()
        n = self.links.services["netbox"]
        n.set = dict(n.set, on=True, url="https://netbox.example.com", token="t")
        n.compare(time.time())
        found = {f["device"]: f["text"] for f in n.search()["findings"]}
        self.assertEqual(set(found), {pc, sw})
        self.assertIn("GLPI knows it as PC-ACCT-10.", found[pc])
        n.set["skip"] = ["workstation", "laptop"]
        n.compare(time.time())
        self.assertEqual([f["device"] for f in n.search()["findings"]], [sw])

    def test_badges(self):
        self.ready()
        a, b = self.device("PC-ACCT-10"), self.device("Reception desk")
        self.round()
        self.netbox(a)
        self.links.db.write(("INSERT INTO agent (device, born, setup) VALUES (?, 1, '{}')", (a,)))
        self.assertEqual(inventory.badges(self.links), {a: ["glpi", "netbox"]})
        self.g.set["on"] = False
        self.assertEqual(inventory.badges(self.links), {a: ["netbox"]})
        self.assertEqual(b in inventory.badges(self.links), False)


class Encrypted(Assets):
    """GLPI with a certificate that was issued inside the company."""

    @unittest.skipUnless(shutil.which("openssl"), "openssl is not installed")
    def test_an_own_certificate_authority(self):
        at = lambda name: os.path.join(self.folder.name, name)
        run = lambda *a: subprocess.run(("openssl",) + a, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        run("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=Example Test CA", "-addext", "keyUsage=critical,keyCertSign,cRLSign", "-keyout", at("ca.key"), "-out", at("ca.pem"))
        run("req", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=glpi.example.com", "-keyout", at("key.pem"), "-out", at("csr.pem"))
        with open(at("ext"), "w") as f:
            f.write("subjectAltName=IP:127.0.0.1\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=serverAuth\n")
        run("x509", "-req", "-in", at("csr.pem"), "-CA", at("ca.pem"), "-CAkey", at("ca.key"), "-CAcreateserial", "-days", "2", "-extfile", at("ext"), "-out", at("cert.pem"))
        texts = {n: pathlib.Path(at(n)).read_text() for n in ("ca.pem", "cert.pem", "key.pem")}
        with open(at("both.pem"), "w") as f:
            f.write(texts["cert.pem"] + texts["key.pem"])
        self.sim = sim.Glpi(cert=at("both.pem"))
        self.addCleanup(self.sim.close)
        sim.example(self.sim)
        self.on()
        self.assertIn("certificate", self.fails(), "an unknown authority is refused")
        self.assertEqual([a for a in self.sim.asked], [], "and nothing was sent")
        self.on(ca=texts["ca.pem"])
        self.assertEqual(self.round()["assets"], 6)
        self.connect(user_token=None)
        self.assertEqual(self.round()["way"], "v2", "for OAuth as well")


class Backups(Installation):
    """GLPI in a backup: what is in there, what is not, and the way back."""

    def setUp(self):
        super().setUp()
        self.app = web.App("a long password", self.folder.name)
        self.addCleanup(self.app.links.stop)
        self.monitor, self.links = self.app.monitor, self.app.links
        self.links.hurry = lambda x: None
        self.sim = sim.Glpi()
        self.addCleanup(self.sim.close)
        self.g = self.links.services["glpi"]
        sim.example(self.sim)
        self.sim.redirects = [HERE + glpi_oauth.CALLBACK]
        self.pc = self.device("PC-ACCT-10", category="other")
        go, cookie = self.g.begin(dict(OAUTH, url=self.sim.url, on=False), "s", "ada")
        self.g.access.finish({k: v[0] for k, v in parse_qs(urlsplit(self.sim.allow(go)).query).items()}, cookie, lambda s: True)
        self.g.run()
        self.assertIsNone(self.g.state()["error"])

    def inside(self, name, password=None):
        with open(self.app.backups.path(name), "rb") as f:
            data = f.read()
        with zipfile.ZipFile(io.BytesIO(backup.unseal(data, password) if password else data)) as z:
            return json.loads(z.read("manifest.json")), {n: z.read(n) for n in z.namelist()}

    def facts(self):
        return {r["field"]: r["value"] for r in self.links.db.all("SELECT * FROM fact WHERE device = ?", self.pc)}

    def test_without_a_password_nobody_is_named(self):
        trail = self.app.trail                             # a name in GLPI that contains a person has changed, and a record without a device is new
        trail.add(time.time(), "name", "Name", "PC (Dana Reed)", "PC (Kim Lane)", "glpi", name="PC-1")
        trail.add(time.time(), "device", "Record in GLPI", None, "added", "glpi", name="Laptop of Kim Lane")
        trail.add(time.time(), "firmware", "Version of the operating system", "22H2", "23H2", "glpi", {"id": 1, "created": 1.0, "name": "PC-1", "location": "", "department": ""}, name="PC-1")
        for history in (False, True):
            m, files = self.inside(self.app.backups.make(history=history))
            everything = b"\n".join(files.values())
            self.assertEqual(m["format"], 4)
            for word in ("Dana Reed", "dreed", "Kim Lane", sim.SECRET, self.g.set["refresh"], self.g.access.now[0]):
                self.assertNotIn(word.encode(), everything, (history, word))
            self.assertIn(b"EXC7010A", files["connections.json"])
            self.assertEqual(b"22H2" in everything, history)

    def test_there_and_back(self):
        b, before, refresh = self.app.backups, self.facts(), self.g.set["refresh"]
        name = b.make()
        part = lambda: next(p for p in b.preview(name)["parts"] if p["part"] == "connections")
        self.assertEqual((part()["changes"], part()["warnings"]), ([], []))
        inventory.undo(self.links, "ada", {"batch": inventory.history(self.links, True)["batches"][0]["batch"]}, time.time())
        self.g.save({"every": 60})
        self.assertEqual(part()["changes"], ["GLPI: changed", "Information about devices from GLPI: %d, now 0" % (len(before) - 1)])
        b.restore(name, ["connections"], None, "Ada")
        self.assertEqual((self.g.set["every"], self.g.set["refresh"], self.g.on), (360, refresh, True), "with the access that is there")
        self.assertEqual(self.facts(), {k: v for k, v in before.items() if k != "user"}, "the name of the person is not in the backup")
        self.links.db.write(("DELETE FROM ignored", ()))
        self.g.run()
        self.assertEqual(self.facts(), before, "the next synchronization knows the rest")

    def test_imported_devices_there_and_back(self):
        seen = glpi_import.preview(self.links, True, {"groups": glpi_import.USUAL, "refs": [], "network": False}, time.time())
        glpi_import.apply(self.links, "ada", {"assets": {r["ref"]: r["mark"] for r in seen["rows"]}}, time.time())
        rows = lambda: self.monitor.store.all("SELECT id, name, category, mac, source, state, created, last FROM device ORDER BY id")          # noqa: E731
        before, joined, name = rows(), unify.linked(self.links, "glpi")[0], self.app.backups.make()
        self.assertEqual(len(before), 6)
        for d in before[1:]:
            devices.delete(self.monitor.store, d["id"])
        self.links.clean_up(settings.current(), time.time())
        self.app.backups.restore(name, ["devices", "connections"], None, "Ada")
        self.assertEqual((rows(), unify.linked(self.links, "glpi")[0]), (before, joined))
        self.g.run()
        self.assertEqual(rows(), before)
        self.links.changed()
        self.assertEqual({devices.show(d, self.monitor, settings.current(), time.time())["status"] for d in self.monitor.store.all("SELECT * FROM device WHERE source = 'glpi'")}, {"awaiting"})

    @unittest.skipUnless(backup.Fernet, "cryptography is not installed")
    def test_with_a_password(self):
        b, secret = self.app.backups, "a password for the file"
        name = b.make(private=True, password=secret)
        self.assertIn(self.g.set["refresh"].encode(), self.inside(name, secret)[1]["connections.json"])
        old = self.g.set["refresh"]
        self.sim.expire()
        self.g.run()                                       # GLPI has replaced the access since then
        new = self.g.set["refresh"]
        self.assertNotEqual(old, new)
        b.restore(name, ["connections"], secret, "Ada")
        self.assertEqual(self.g.set["refresh"], new, "the old one would be worth nothing")
        self.g.forget()
        b.restore(name, ["connections"], secret, "Ada")
        self.g.run()
        self.assertIn("press \"Connect to GLPI\"", self.g.state()["error"], "on a new server somebody has to connect again")
        self.assertEqual(self.facts()["user"], "Dana Reed")

    def test_an_older_netmedic_can_read_a_backup_without_glpi(self):
        self.g.forget()
        self.links.db.write(("DELETE FROM fact", ()), ("DELETE FROM link", ()))
        self.links.services["netbox"].save({"url": "https://netbox.example.com"})
        self.assertEqual(self.inside(self.app.backups.make())[0]["format"], 3)
        self.links.services["netbox"].save({"skip": ["workstation"]})
        self.assertEqual(self.inside(self.app.backups.make())[0]["format"], 4)

    def test_forged_ones_are_refused(self):
        good = self.links.for_backup(True)
        self.assertEqual(self.links.checked(good), good)
        for change in (lambda c: c["services"]["glpi"].update(url="file:///etc/passwd"), lambda c: c["services"]["glpi"].update(strange=1), lambda c: c["services"]["glpi"].update(refresh=["x"]), lambda c: c["facts"][0].update(device="1"), lambda c: c["facts"][0].pop("value"), lambda c: c.update(ignored=[{"device": 1}])):
            bad = json.loads(json.dumps(good))
            change(bad)
            with self.assertRaises((UserError, KeyError, TypeError, ValueError, AttributeError)):
                self.links.checked(bad)


class Accounts(Base):
    """Through the web server, with an account for each role."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for name, role in (("Sam", "standard"), ("Toni", "technician"), ("Ada", "administrator")):
            assert cls.call("POST", "/api/accounts", {"name": name, "role": role, "password": name + " long password"}, cls.cookie)[0] == 200
        cls.sam, cls.toni, cls.ada = (cls.sign_in(n, n + " long password") for n in ("Sam", "Toni", "Ada"))
        cls.sim = sim.Glpi()
        sim.example(cls.sim)
        cls.here = "http://127.0.0.1:%d" % cls.port
        cls.sim.redirects = [cls.here + glpi_oauth.CALLBACK]

    @classmethod
    def tearDownClass(cls):
        cls.sim.close()
        super().tearDownClass()

    def ask(self, method, path, body=None, cookie=None, status=200):
        got, data, _ = self.call(method, path, body, cookie or self.ada)
        self.assertEqual(got, status, (path, data))
        for secret in (sim.SECRET, sim.TOKEN) + tuple(self.sim.tokens) + tuple(self.sim.refreshes):
            self.assertNotIn(secret.encode(), data)
        return json.loads(data) if data[:1] in b"{[" else data

    def settings(self, **more):
        return dict({"on": True, "url": self.sim.url, "address": self.here, "client_id": sim.CLIENT, "client_secret": sim.SECRET}, **more)

    def open(self, address, cookie=""):
        """The browser is sent back here by GLPI. It does not send the cookie of the session then (SameSite=Strict), only the short one."""
        u = urlsplit(address)
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        self.addCleanup(c.close)
        c.request("GET", u.path + "?" + u.query, headers={"Cookie": cookie} if cookie else {})
        r = c.getresponse()
        return r.status, r.read().decode(), r.headers

    def go(self, **more):
        status, data, headers = self.call("POST", "/api/connections/glpi/connect", {"settings": self.settings(**more), "origin": self.here}, self.ada)
        self.assertEqual(status, 200, data)
        return json.loads(data)["go"], headers.getheader("Set-Cookie")


class Pages(Accounts):
    def test_from_the_button_to_the_undo(self):
        for cookie, status in ((self.sam, 403), (self.toni, 403), ("netmedic_session=x", 401)):
            self.ask("POST", "/api/connections/glpi/connect", {"settings": self.settings(), "origin": self.here}, cookie, status)
        d = self.ask("GET", "/api/connections/glpi")
        self.assertEqual((d["callback"], d["connected"], d["on"]), ("/api/connections/glpi/callback", False, False))
        e = self.ask("POST", "/api/connections/glpi/connect", {"settings": self.settings(), "origin": "https://elsewhere.example.com"}, status=400)
        self.assertIn("open NetMedic at http://127.0.0.1", e["error"])
        go, cookie = self.go()
        self.assertRegex(cookie, r"^netmedic_glpi=[\w-]{20,}; HttpOnly; SameSite=Lax; Path=/api/connections/glpi/callback; Max-Age=600$")
        self.assertEqual(self.ask("GET", "/api/connections/glpi")["redirect"], self.here + "/api/connections/glpi/callback")
        back, short = self.sim.allow(go), cookie.split(";")[0]
        status, page, _ = self.open(back)
        self.assertEqual(status, 400, "another browser")
        self.assertIn("does not belong to an attempt", page)
        go, cookie = self.go()
        back, short = self.sim.allow(go), cookie.split(";")[0]
        status, page, headers = self.open(back, short)
        self.assertEqual((status, "NetMedic is connected to GLPI" in page), (200, True), page)
        self.assertIn('href="/#/settings/connections?show=glpi"', page)
        self.assertIn("Max-Age=0", headers["Set-Cookie"])
        self.assertIn("default-src", headers["Content-Security-Policy"])
        self.assertNotIn(parse_qs(urlsplit(back).query)["code"][0], page)
        self.assertEqual(self.open(back, short)[0], 400, "only once")
        self.assertEqual(self.ask("GET", "/api/connections/glpi")["connected"], True)
        # the comparison
        pc = json.loads(self.call("POST", "/api/devices", {"name": "PC-ACCT-10", "category": "other"}, self.ada)[1])["id"]
        self.ask("POST", "/api/glpi/now", {})
        for _ in range(100):
            d = self.ask("GET", "/api/glpi?kind=synced")
            if d["total"]:
                break
            time.sleep(0.1)
        self.assertEqual((d["rows"][0]["device"]["id"], d["rows"][0]["asset"]["user"], d["may"], d["people"]), (pc, "Dana Reed", True, True))
        d = self.ask("GET", "/api/glpi", cookie=self.toni)
        self.assertEqual((d["may"], d["people"], d["counts"]["confirmed"]), (False, True, 1))
        ref = d["rows"][0]["asset"]["ref"]
        self.assertEqual(self.ask("GET", "/api/glpi/pair?device=%d&ref=%s" % (pc, ref), cookie=self.toni)["joined"], True)
        x = next(r for r in self.ask("GET", "/api/devices", cookie=self.toni)["devices"] if r["id"] == pc)
        self.assertEqual((x["badges"], x["facts"]["serial"], x["facts"]["user"]), (["glpi"], "EXC7010A", "Dana Reed"))
        d = self.ask("GET", "/api/about/%d" % pc, cookie=self.toni)
        self.assertEqual((d["badges"], d["asset"]["may"], d["asset"]["asset"]["user"]), (["glpi"], False, "Dana Reed"))
        # who may do what
        batch = self.ask("GET", "/api/glpi/history", cookie=self.toni)["batches"][0]["batch"]
        wish = {"devices": [pc], "mode": "force", "fields": ["serial"]}
        for path, body in (("/api/glpi/preview", wish), ("/api/glpi/apply", dict(wish, stamp="x")), ("/api/glpi/ignore", {"device": pc, "ref": ref, "on": True}), ("/api/glpi/link", {"ref": ref, "device": None}), ("/api/glpi/now", {}), ("/api/glpi/undo", {"batch": batch}), ("/api/about/%d" % pc, {"service": "glpi", "ref": None})):
            self.ask("POST", path, body, self.toni, 403)
            self.ask("POST", path, body, self.sam, 403)
        for path in ("/api/glpi", "/api/glpi/history", "/api/glpi/pair?device=%d&ref=%s" % (pc, ref), "/api/about/%d" % pc, "/api/devices"):
            self.ask("GET", path, cookie=self.sam, status=403)
        self.assertEqual(self.ask("POST", "/api/glpi/preview", wish)["values"], 0)
        for method, path, body, status in (("GET", "/api/glpi?kind=x", None, 400), ("GET", "/api/glpi/x", None, 404), ("GET", "/api/glpi/pair?device=x&ref=1", None, 400), ("POST", "/api/glpi/preview", {}, 400), ("POST", "/api/glpi/apply", dict(wish, stamp="x"), 400), ("DELETE", "/api/glpi", None, 404), ("POST", "/api/connections/glpi/connect", {}, 400), ("GET", "/api/connections/glpi/connect", None, 404)):
            self.ask(method, path, body, status=status)
        self.assertEqual(self.ask("POST", "/api/glpi/undo", {"batch": batch})["kept"], [])
        self.assertEqual(self.ask("GET", "/api/about/%d" % pc)["asset"]["rows"], [], "nothing of it is left")
        self.ask("POST", "/api/about/%d" % pc, {"service": "glpi", "ref": None})
        self.assertIsNone(self.ask("GET", "/api/about/%d" % pc)["asset"]["asset"])
        self.ask("POST", "/api/about/%d" % pc, {"service": "glpi", "ref": ref})
        self.assertEqual(self.ask("GET", "/api/about/%d" % pc)["asset"]["asset"]["host"], "PC-ACCT-10")
        log = {(r["text"], r["name"]) for r in self.ask("GET", "/api/access/log")["events"]}
        self.assertTrue({("Connected to GLPI", "Ada"), ("Information from GLPI undone", "Ada"), ("Joined with an asset of GLPI", "Ada")} <= log, log)
        # away again
        self.assertEqual(self.ask("POST", "/api/connections/glpi/disconnect", {})["connected"], False)
        self.ask("GET", "/api/glpi", status=400)
        self.assertTrue(self.ask("GET", "/api/glpi/history")["batches"], "what was done can still be seen, and undone")

    def test_signed_out_in_the_meantime(self):
        extra = self.sign_in("Ada", "Ada long password")
        status, data, headers = self.call("POST", "/api/connections/glpi/connect", {"settings": self.settings(on=False), "origin": self.here}, extra)
        self.assertEqual(status, 200)
        self.call("POST", "/api/logout", {}, extra)
        status, page, _ = self.open(self.sim.allow(json.loads(data)["go"]), headers.getheader("Set-Cookie").split(";")[0])
        self.assertEqual((status, "no longer signed in as an administrator" in page), (400, True))

    def test_what_glpi_sends_is_not_put_into_the_page(self):
        for query in ("state=%3Cscript%3E&code=x", "error=%3Cscript%3Ealert(1)%3C/script%3E&state=x", "", "code=" + "x" * 5000):
            status, page, _ = self.open(self.here + glpi_oauth.CALLBACK + "?" + query)
            self.assertEqual((status, "<script" in page), (400, False), query[:50])


if __name__ == "__main__":
    unittest.main()
