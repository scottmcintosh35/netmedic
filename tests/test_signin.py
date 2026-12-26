#!/usr/bin/env python3
"""Access management over HTTP: own roles, limits, sessions, rules, blocked accounts and the access log."""
import json
import os
import re
import sqlite3
import tempfile
import time
import unittest
from unittest import mock

from test_web import PASSWORD, ROOT, Base  # noqa: F401  (also sets the import path)
from netmedic import access, accesslog, directory, permissions, signin, totp, web
from netmedic.core import UserError


class Helpers(Base):
    """One server; each test makes the accounts that it needs."""

    def ok(self, method, path, body=None, cookie=None, code=200):
        status, data, _ = self.call(method, path, body, cookie or self.cookie)
        self.assertEqual(status, code, (method, path, data))
        return json.loads(data)

    def refused(self, method, path, body=None, cookie=None, code=400):
        status, data, _ = self.call(method, path, body, cookie or self.cookie)
        self.assertEqual(status, code, (method, path, data))
        return json.loads(data)["error"]

    def add(self, name, role="standard", **more):
        self.ok("POST", "/api/accounts", dict({"name": name, "role": role, "password": "a long secret " + name[::-1]}, **more))
        self.addCleanup(self.call, "DELETE", "/api/accounts/" + name, None, self.cookie)

    def enter(self, name):
        return self.sign_in(name, "a long secret " + name[::-1])

    def log(self, **query):
        return self.ok("GET", "/api/access/log?" + "&".join("%s=%s" % x for x in query.items()))["events"]


class People(Helpers):
    def test_an_own_role_can_do_what_was_chosen_and_no_more(self):
        d = self.ok("POST", "/api/access/roles", {"name": "Help desk", "text": "First level", "can": ["incidents", "devices"]})
        self.add("Hanna", d["id"])
        hanna = self.enter("Hanna")
        me = self.ok("GET", "/api/session", cookie=hanna)
        self.assertEqual((me["role_text"], sorted(me["can"])), ("Help desk", ["devices", "incidents", "read", "solve", "technical details"]))
        self.ok("GET", "/api/devices", cookie=hanna)
        for method, path in (("GET", "/api/settings"), ("GET", "/api/files"), ("GET", "/api/accounts"), ("GET", "/api/access"), ("GET", "/api/access/log"), ("GET", "/api/access/sessions"), ("GET", "/api/backup")):
            self.refused(method, path, cookie=hanna, code=403)
        self.assertIn("used by Hanna", self.refused("DELETE", "/api/access/roles/" + d["id"]))
        self.ok("POST", "/api/access/roles", {"id": d["id"], "name": "Help desk", "can": ["incidents"]})
        self.refused("GET", "/api/devices", cookie=hanna, code=403)                        # a change of the role applies at once
        for bad in (["accounts"], ["backup"], ["setup"], ["fly"], "tools"):
            self.refused("POST", "/api/access/roles", {"name": "X", "can": bad})
        self.ok("DELETE", "/api/accounts/Hanna")
        self.ok("DELETE", "/api/access/roles/" + d["id"])
        self.refused("POST", "/api/accounts", {"name": "Hanna", "role": d["id"], "password": "a long secret"})

    def test_a_blocked_or_ended_account_is_out_at_once(self):
        self.add("Bela")
        bela = self.enter("Bela")
        self.ok("GET", "/api/session", cookie=bela)
        for more in ({"blocked": True}, {"until": "2020-12-31"}):
            self.ok("POST", "/api/accounts", dict({"name": "Bela", "role": "standard"}, **more))
            self.refused("GET", "/api/status", cookie=bela, code=401)
            status, data, _ = self.call("POST", "/api/login", {"name": "Bela", "password": "a long secret aleB"})
            wrong = self.call("POST", "/api/login", {"name": "Nobody", "password": "x"})
            self.assertEqual((status, data), (401, wrong[1]))                              # the same answer as for an unknown name
            self.sign_in()
        self.ok("POST", "/api/accounts", {"name": "Bela", "role": "standard", "until": "2999-12-31"})
        self.assertEqual(self.ok("GET", "/api/session", cookie=self.enter("Bela"))["name"], "Bela")
        reasons = [e["text"] for e in self.log(action="refused", name="Bela")]
        self.assertTrue({"The account is blocked", "The account has ended"} <= set(reasons), reasons)
        for bad in ({"until": "tomorrow"}, {"until": "2027-02-30"}, {"sites": []}, {"sites": ["x"]}, {"blocked": 1}):
            self.refused("POST", "/api/accounts", dict({"name": "Bela", "role": "standard"}, **bad))

    def test_a_new_password_is_chosen_first(self):
        self.add("Cleo", "technician", change=True)
        cleo = self.enter("Cleo")
        self.assertEqual(self.ok("GET", "/api/session", cookie=cleo)["must"], "password")
        for method, path in (("GET", "/api/status"), ("GET", "/api/files"), ("GET", "/api/incidents"), ("POST", "/api/solve")):
            self.refused(method, path, {} if method == "POST" else None, cookie=cleo, code=403)
        old, other = "a long secret oelC", self.enter("Cleo")
        for bad in ({"old": "wrong", "new": "another long one"}, {"old": old, "new": "short"}, {"old": old, "new": old}, {"old": old}, {"new": "another long one"}):
            self.refused("POST", "/api/me/password", bad, cleo)
        self.ok("POST", "/api/me/password", {"old": old, "new": "another long one"}, cleo)
        self.assertEqual(self.ok("GET", "/api/session", cookie=cleo)["must"], "")
        self.ok("GET", "/api/files", cookie=cleo)
        self.refused("GET", "/api/files", cookie=other, code=401)                          # other sessions with the old password have ended
        self.sign_in("Cleo", "another long one")
        self.refused("POST", "/api/me/password", {"old": PASSWORD, "new": "another long one"})          # the main password is set where the server is started

    def test_sessions_are_listed_and_ended(self):
        self.add("Dora"), self.add("Emil")
        dora, again, emil = self.enter("Dora"), self.enter("Dora"), self.enter("Emil")
        mine = self.ok("GET", "/api/me/sessions", cookie=dora)["sessions"]
        self.assertEqual(([s["name"] for s in mine], sum(s["own"] for s in mine)), (["Dora", "Dora"], 1))
        everything = self.ok("GET", "/api/access/sessions")["sessions"]
        self.assertTrue({"Dora", "Emil", "administrator"} <= {s["name"] for s in everything})
        self.assertNotIn(dora.split("=")[1], json.dumps(everything))                       # nothing that could be used to take over a session
        emils = next(s["id"] for s in everything if s["name"] == "Emil")
        self.refused("DELETE", "/api/me/sessions/" + emils, cookie=dora)                   # nobody ends the session of somebody else
        self.refused("DELETE", "/api/access/sessions/" + emils, cookie=dora, code=403)
        self.ok("DELETE", "/api/me/sessions/" + next(s["id"] for s in mine if not s["own"]), cookie=dora)
        self.refused("GET", "/api/status", cookie=again, code=401)
        self.ok("DELETE", "/api/access/sessions/" + emils)
        self.refused("GET", "/api/status", cookie=emil, code=401)
        self.ok("GET", "/api/status", cookie=dora)

    def test_the_log_knows_every_change_and_no_secret(self):
        self.add("Finn")
        finn = self.enter("Finn")
        self.ok("POST", "/api/settings", {"latency_warn_ms": 222})
        self.ok("POST", "/api/alerts", {"webhook": {"on": False, "url": "https://hooks.example.com/very-secret-path", "secret": "very-secret-key"}})
        self.call("POST", "/api/login", {"name": "my-Secret-password-1", "password": "x"})
        self.sign_in()
        self.ok("POST", "/api/logout", {}, finn)
        events = self.log()
        text = json.dumps(events)
        self.assertNotIn("ecret", re.sub(r"webhook\.secret", "", text))
        got = [(e["action"], e["name"], e["text"], e["detail"]) for e in events]
        for wanted in (("settings", "administrator", "Settings changed", "latency_warn_ms"), ("settings", "administrator", "Email or webhook changed", "webhook.on, webhook.secret, webhook.url"), ("signout", "Finn", "Signed out", ""),
                       ("account", "administrator", "Account saved", "Finn, role standard, new password"), ("refused", "", "Unknown name", "")):
            self.assertIn(wanted, got)
        self.assertEqual(next(e for e in events if e["action"] == "signin")["address"], "127.0.0.1")
        self.assertEqual({e["name"] for e in self.log(q="Finn", action="signin")}, {"Finn"})
        self.refused("POST", "/api/settings", {"latency_warn_ms": -1})
        self.assertEqual(len(self.log(action="settings", q="latency")), len([g for g in got if g[3] == "latency_warn_ms"]))          # what failed changed nothing
        status, data, head = self.call("GET", "/api/access/log?format=csv", cookie=self.cookie)
        self.assertEqual((status, data[:3]), (200, b"\xef\xbb\xbf"))
        self.assertIn("Email or webhook changed", data.decode())
        self.assertIn("export", [e["action"] for e in self.log()])
        for method in ("DELETE", "POST"):
            self.assertEqual(self.call(method, "/api/access/log", {}, self.cookie)[0], 404)          # nobody empties it

    def test_rules(self):
        self.addCleanup(self.ok, "POST", "/api/access/rules", dict(access.RULES))
        d = self.ok("POST", "/api/access/rules", {"password_min": 14, "tries": 3})
        self.assertEqual((d["rules"]["password_min"], d["rules"]["idle_hours"]), (14, 12))
        self.assertIn("at least 14", self.refused("POST", "/api/accounts", {"name": "Gus", "role": "standard", "password": "only-13-chars"}))
        self.add("Gus")
        self.assertEqual([self.call("POST", "/api/login", {"name": "Gus", "password": "x"})[0] for _ in range(4)], [401, 401, 401, 429])
        self.sign_in()                                                                     # others are not held up by it, not even from the same address
        self.assertIn("Too many wrong tries", [e["text"] for e in self.log(action="refused", name="Gus")])

    def test_only_a_trusted_proxy_says_who_the_visitor_is(self):
        def seen():
            status, _, head = self.call("POST", "/api/login", {"password": PASSWORD}, headers={"X-Netmedic": "1", "X-Forwarded-For": "203.0.113.7", "X-Forwarded-Proto": "https"})
            self.assertEqual(status, 200)
            return self.log(action="signin")[0]["address"], "; Secure" in head.getheader("Set-Cookie")
        self.assertEqual(seen(), ("127.0.0.1", False))
        self.addCleanup(self.ok, "POST", "/api/access/rules", dict(access.RULES))
        self.ok("POST", "/api/access/rules", {"proxies": ["127.0.0.0/8"]})
        self.assertEqual(seen(), ("203.0.113.7", True))
        self.refused("POST", "/api/access/rules", {"proxies": ["0.0.0.0/0"]})


class Limited(Base):
    """Somebody who may see only some of the locations."""

    def test_other_locations_do_not_exist_for_them(self):
        now, db = time.time(), sqlite3.connect(os.path.join(self.dir, "monitor.db"), timeout=10)
        self.addCleanup(db.close)

        def write(*steps):
            with db:
                for sql, values in steps:
                    db.execute(sql, values)
        for n, name in ((1, "Berlin"), (2, "Paris")):
            write(("INSERT INTO site (id, name, key, created) VALUES (?, ?, 'aa', ?)", (n, name, now)))
        for cid, site, root, part in ((1, 0, "internet", "internet"), (2, 1, "internet", "internet"), (3, 2, "internet", "internet"), (4, 0, "site:1", "site"), (5, 0, "site:2", "site")):
            write(("INSERT INTO cases (id, site, root, name, part, start, end) VALUES (?, ?, ?, ?, ?, ?, ?)", (cid, site, root, {1: "Berlin", 2: "Paris"}.get(site or int(root[-1] if part == "site" else 0), "Internet"), part, now - 600, now - 300)),
                          ("INSERT INTO notice (id, time, last, kind, severity, title, body, site) VALUES (?, ?, ?, 'outage', 'problem', ?, '', ?)", (cid, now, now, "Notice %d" % cid, site if part != "site" else int(root[-1]))))
        for name, sites in (("Berta", [1]), ("Both", [0, 1])):
            self.assertEqual(self.call("POST", "/api/accounts", {"name": name, "role": "administrator", "password": "a very long secret", "sites": sites}, self.cookie)[0], 200)
        berta, both = self.sign_in("Berta", "a very long secret"), self.sign_in("Both", "a very long secret")
        get = lambda path, cookie: json.loads(self.call("GET", path, cookie=cookie)[1])
        ids = lambda path, key, cookie: sorted(x["id"] for x in get(path, cookie)[key])
        self.assertEqual([ids("/api/incidents", "incidents", c) for c in (self.cookie, berta, both)], [[1, 2, 3, 4, 5], [2, 4], [1, 2, 4]])
        self.assertEqual([ids("/api/notices", "notices", c) for c in (self.cookie, berta, both)], [[1, 2, 3, 4, 5], [2, 4], [1, 2, 4]])
        self.assertEqual([get("/api/notices/count", c)["unread"] for c in (self.cookie, berta, both)], [5, 2, 3])
        self.assertEqual([ids("/api/sites", "sites", c) for c in (self.cookie, berta, both)], [[0, 1, 2], [1], [0, 1]])
        for path in ("/api/incidents", "/api/incidents/2", "/api/notices", "/api/sites", "/api/session"):
            text = self.call("GET", path, cookie=berta)
            self.assertEqual((text[0], b"Paris" in text[1]), (200, False), path)            # not even as "also down in Paris"
        for method, path, body in (("GET", "/api/incidents/3", None), ("POST", "/api/incidents/3", {"acknowledge": True}), ("POST", "/api/notices/3/ack", {}), ("GET", "/api/calendar?site=2", None), ("GET", "/api/calendar", None)):
            self.assertEqual(self.call(method, path, body, berta)[0], 400, path)
        self.assertEqual(self.call("GET", "/api/calendar?site=1", cookie=berta)[0], 200)
        for path in ("status", "jobs", "commands", "files", "monitor?period=1h", "monitor/reports", "changes", "baselines", "warnings", "devices", "system", "overview", "favorites", "services"):
            self.assertEqual(self.call("GET", "/api/" + path, cookie=berta)[0], 403, path)
        self.assertEqual(self.call("POST", "/api/solve", {"id": "internet"}, berta)[0], 403)
        for cookie in (berta, both):                                                       # an administrator of some locations cannot lift the limit
            for path in ("accounts", "access", "backup", "settings", "alerts"):
                self.assertEqual(self.call("GET", "/api/" + path, cookie=cookie)[0], 403, path)
        self.call("POST", "/api/notices/read", {"all": 5}, berta)
        self.assertEqual(db.execute("SELECT count(*) FROM notice_read WHERE user = 'Berta'").fetchone()[0], 2)


class SecondStep(Helpers):
    """Signing in with an authenticator app."""

    def connect(self, cookie, **password):
        """Do what the page does, and return the secret and the recovery codes."""
        d = self.ok("POST", "/api/me/second/begin", password, cookie)
        self.assertIn("secret=" + d["secret"], d["address"])
        self.refused("POST", "/api/me/second/confirm", {"code": "000000" if totp.code(d["secret"], int(time.time() // 30)) != "000000" else "000001"}, cookie)
        return d["secret"], self.ok("POST", "/api/me/second/confirm", {"code": totp.code(d["secret"], int(time.time() // 30))}, cookie)["codes"]

    def first(self, name):
        status, data, head = self.call("POST", "/api/login", {"name": name, "password": "a long secret " + name[::-1]})
        self.assertEqual(status, 200)
        self.assertIsNone(head.getheader("Set-Cookie"))                                         # the password alone opens nothing
        return json.loads(data)["ticket"]

    def second(self, ticket, code):
        status, data, head = self.call("POST", "/api/login/second", {"ticket": ticket, "code": code})
        self.assertEqual(status == 200, bool(head.getheader("Set-Cookie")))
        cookie = (head.getheader("Set-Cookie") or "").split(";")[0]
        return status, cookie, json.loads(data)

    def test_from_connecting_the_app_to_losing_the_phone(self):
        self.add("Gita")
        gita, other, password = self.enter("Gita"), self.enter("Gita"), {"password": "a long secret atiG"}
        self.assertEqual(self.ok("GET", "/api/me/second", cookie=gita), {"on": False, "codes": 0, "needed": False})
        self.refused("POST", "/api/me/second/begin", {"password": "wrong"}, gita)
        self.refused("POST", "/api/me/second/begin", {}, gita)
        secret, codes = self.connect(gita, **password)
        self.assertEqual((len(codes), self.ok("GET", "/api/me/second", cookie=gita)["codes"]), (10, 10))
        self.refused("GET", "/api/status", cookie=other, code=401)                         # sessions that began with the password alone have ended
        used, step = totp.code(secret, int(time.time() // 30)), int(time.time() // 30)
        ticket = self.first("Gita")
        self.refused("GET", "/api/status", cookie="netmedic_session=" + ticket, code=401)
        self.assertEqual(self.second(ticket, used)[0] if used != totp.code(secret, step + 1) else 401, 401)          # each number works only once
        status, cookie, _ = self.second(ticket, totp.code(secret, step + 1))
        self.assertEqual((status, self.ok("GET", "/api/session", cookie=cookie)["name"]), (200, "Gita"))
        self.assertEqual(self.second(ticket, codes[0])[0], 401)                            # and so does the first step
        ticket = self.first("Gita")
        self.assertEqual(self.second(ticket, " %s " % codes[0].upper().replace("-", " "))[0], 200)
        self.assertEqual(self.second(self.first("Gita"), codes[0])[0], 401)
        self.assertEqual([e["detail"] for e in self.log(q="recovery", name="Gita")], ["9 left"])
        self.refused("POST", "/api/me/second/codes", {}, gita)
        new = self.ok("POST", "/api/me/second/codes", password, gita)["codes"]
        self.assertEqual(self.second(self.first("Gita"), codes[1])[0], 401)
        self.assertEqual(self.second(self.first("Gita"), new[1])[0], 200)
        listed = self.call("GET", "/api/accounts", None, self.cookie)[1].decode()
        self.assertTrue(next(a for a in json.loads(listed)["accounts"] if a["name"] == "Gita")["second"])
        for text in (listed, json.dumps(self.log()), json.dumps(self.ok("GET", "/api/me/second", cookie=gita))):
            self.assertFalse([x for x in [secret] + codes + new if x in text])
        self.refused("POST", "/api/me/second/off", {"password": "wrong"}, gita)
        self.ok("POST", "/api/accounts", {"name": "Gita", "role": "standard", "second": False})          # the phone is gone: an administrator helps
        self.enter("Gita")

    def test_when_the_rules_demand_it(self):
        self.add("Hugo", "administrator"), self.add("Ines")
        hugo, ines = self.enter("Hugo"), self.enter("Ines")
        self.ok("POST", "/api/access/rules", {"second": "administrators"})
        self.addCleanup(self.ok, "POST", "/api/access/rules", {"second": "nobody"})
        self.assertEqual(self.ok("GET", "/api/session", cookie=hugo)["must"], "second")
        self.assertEqual(self.ok("GET", "/api/session", cookie=ines)["must"], "")
        for method, path in (("GET", "/api/status"), ("GET", "/api/accounts"), ("POST", "/api/accounts"), ("GET", "/api/backup")):
            self.refused(method, path, {} if method == "POST" else None, hugo, 403)
        self.connect(hugo)                                                                 # the password was just entered
        self.ok("GET", "/api/accounts", cookie=hugo)
        self.assertIn("rules", self.refused("POST", "/api/me/second/off", {"password": "a long secret oguH"}, hugo))
        self.ok("GET", "/api/status")                                                      # the main password needs no second step: it is the way in when all else fails
        self.refused("POST", "/api/me/second/begin", {})
        self.ok("POST", "/api/access/rules", {"second": "everybody"})
        self.refused("GET", "/api/status", cookie=ines, code=403)

    def test_guessing(self):
        self.add("Jana")
        secret, codes = self.connect(self.enter("Jana"), password="a long secret anaJ")
        ticket, wrong = self.first("Jana"), next(c for c in ("111111", "222222") if c not in [totp.code(secret, int(time.time() // 30) + n) for n in range(-2, 4)])
        self.assertEqual([self.second(ticket, x)[0] for x in (wrong, "", None, "abc", "x" * 100)], [401] * 5)
        self.assertTrue(self.second(ticket, codes[0])[2]["again"])                         # this ticket has been used up
        self.assertEqual(self.second(self.first("Jana"), codes[0])[0], 429)                # a new one does not give new tries
        for bad in ("", "x", None, 5):
            self.assertEqual(self.second(bad, wrong)[0], 401)


class Directories(unittest.TestCase):
    """How NetMedic uses a directory. The directory itself is replaced here; tests/directory.sh asks real ones."""
    CONFIG = {"on": True, "servers": ["dc1.example.test"], "user": "reader@example.test", "password": "of the reader", "base": "DC=example,DC=test", "groups": [{"dn": "CN=Help,DC=example,DC=test", "role": "technician"}]}

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, self.dir)
        self.app = Pieces.app(self, self.dir)
        self.now, self.people, self.asked = time.time(), {"sam": ("secret of sam", "technician", None)}, []
        test = self

        class Fake(directory.Directory):
            def check(self, name, password, now=None):
                test.asked.append((name, password))
                known = test.people.get(name)
                if isinstance(known, Exception):
                    raise known
                if not known or password != known[0]:
                    e = directory.Refused("Wrong password" if known else "Unknown name")
                    e.name = name + "@example.test" if known else ""
                    raise e
                return {"name": name + "@example.test", "how": "directory", "label": name.title(), "dn": "CN=" + name, "role": known[1], "sites": known[2], "group": "g", "checked": now}

            def reader(self):
                if isinstance(test.people.get("sam"), directory.ldap.Unreachable):
                    raise test.people["sam"]
                return __import__("contextlib").nullcontext()

            def again(self, d, dn, name, now=None):
                if name not in test.people:
                    raise directory.Refused("The account is disabled")
                return dict(self.check(name, test.people[name][0], now))
        p = mock.patch.object(signin.directory, "Directory", Fake)
        p.start()
        self.addCleanup(p.stop)

    def enter(self, name="sam", password="secret of sam"):
        return self.app.login(password, "192.0.2.1", name)

    def later(self, minutes):
        """Some minutes pass, and NetMedic looks again."""
        self.now += minutes * 60
        for p in [mock.patch.object(signin.time, "time", return_value=self.now)]:
            p.start()
            self.addCleanup(p.stop)
        self.app.signin.look_again(None, self.now)
        for _ in range(200):
            if not self.app.signin.busy:
                return
            time.sleep(0.01)
        self.fail("it is still busy")

    def test_off_until_it_is_turned_on(self):
        self.assertIsNone(self.enter())
        self.assertEqual(self.asked, [])
        self.assertFalse(self.app.names_needed())
        self.app.access.save_directory(self.CONFIG)
        self.assertTrue(self.app.names_needed())
        who = self.app.who(self.enter())
        self.assertEqual((who["name"], who["role"], who["how"], who["label"], who["sites"]), ("sam@example.test", "technician", "directory", "Sam", None))
        for name, password in (("sam", "wrong"), ("sam", ""), ("eve", "x")):
            self.assertIsNone(self.enter(name, password))
        self.assertEqual([(e["name"], e["text"], e["count"]) for e in self.app.log.search(action="refused")["events"]][:2], [("", "Unknown name", 2), ("sam@example.test", "Wrong password", 2)])
        self.app.access.save_directory({"on": False})
        self.assertIsNone(self.app.who(self.app.login(PASSWORD, "192.0.2.1") and self.enter() or ""))

    def test_own_accounts_and_the_main_password_do_not_need_it(self):
        self.app.access.save_directory(self.CONFIG)
        self.app.accounts.save("Sam", "standard", "own secret of Sam")
        self.people["sam"] = directory.ldap.Unreachable("dc1.example.test: it did not answer in time")
        with mock.patch("sys.stderr"):
            self.assertEqual(self.app.who(self.app.login(PASSWORD, "192.0.2.1"))["role"], "administrator")
            self.assertEqual(self.app.who(self.enter("Sam", "own secret of Sam"))["how"], "own")
            self.assertIsNone(self.enter("sam", "secret of sam"))
            self.assertEqual(self.asked, [])                                               # the password of an own account is never sent away
            self.people["tess"] = self.people["sam"]
            self.assertIsNone(self.enter("tess", "x"))
        self.assertIn("did not answer in time", self.app.log.search(action="refused")["events"][0]["text"])

    def test_who_leaves_is_signed_out(self):
        self.app.access.save_directory(self.CONFIG)
        a, b = self.enter(), self.enter()
        self.later(5)
        self.assertEqual(len(self.asked), 2)                                               # not yet
        self.people["sam"] = ("secret of sam", "standard", [0, 3])
        self.later(11)
        self.assertEqual((self.app.who(a)["role"], self.app.who(b)["sites"]), ("standard", [0, 3]))
        del self.people["sam"]
        self.later(16)
        self.assertEqual((self.app.who(a), self.app.who(b)), (None, None))
        e = self.app.log.search(action="ended")["events"][0]
        self.assertEqual((e["name"], e["detail"]), ("sam@example.test", "The account is disabled"))

    def test_when_the_directory_is_silent(self):
        self.app.access.save_directory(dict(self.CONFIG, recheck=10, grace=60))
        a = self.enter()
        self.people["sam"] = directory.ldap.Unreachable("dc1.example.test: it did not answer in time")
        with mock.patch("sys.stderr"):
            self.later(11)
            self.assertTrue(self.app.who(a))
            self.later(50)
            self.assertTrue(self.app.who(a))
            self.later(15)
        self.assertIsNone(self.app.who(a))

    def test_blocked_here(self):
        self.app.access.save_directory(self.CONFIG)
        a = self.enter()
        self.app.access.block("Sam@example.test", True)
        self.assertIsNone(self.app.who(a))
        self.assertIsNone(self.enter())
        self.app.access.block("sam@example.test", False)
        self.assertTrue(self.app.who(self.enter()))

    def test_settings(self):
        save, view = self.app.access.save_directory, self.app.access.view_directory
        for bad in ({"groups": []}, {"servers": []}, {"base": ""}, {"password": ""}, {"user": ""}, {"servers": ["a b"]}, {"servers": ["dc1:99999"]}, {"ca": "x"}, {"groups": [{"dn": "Help", "role": "technician"}]}, {"groups": [{"dn": "CN=a,DC=b", "role": "root"}]},
                    {"groups": [{"dn": "CN=a,DC=b", "role": "standard"}, {"dn": "cn=A, dc=b", "role": "technician"}]}, {"groups": [{"dn": "CN=a,DC=b", "role": "standard", "sites": []}]}, {"recheck": 1}, {"security": "none"}, {"kind": "x"}, {"verify": False}):
            self.assertRaises(UserError, save, dict(self.CONFIG, **bad))
        save(self.CONFIG)
        self.assertNotIn("of the reader", json.dumps(view()))
        self.assertTrue(view()["password_set"])
        self.assertEqual(oct(os.stat(self.app.access.path).st_mode & 0o777), "0o600")
        save({"recheck": 30})
        self.assertEqual(self.app.access.directory["password"], "of the reader")
        for moved in ({"servers": ["evil.example.test"]}, {"user": "other@example.test"}):
            self.assertRaisesRegex(UserError, "enter the password", save, moved)          # the stored password is not sent to another server
        self.assertEqual(access.Access(self.dir).directory, self.app.access.directory)
        role = self.app.access.save_role({"name": "Help desk", "can": ["incidents"]})
        save({"groups": [{"dn": "CN=Help,DC=example,DC=test", "role": role}]})
        self.assertRaisesRegex(UserError, "used by the group CN=Help", self.app.access.delete_role, role, self.app.access.users_of(role))


class Pieces(unittest.TestCase):
    def test_the_numbers_of_the_app(self):
        rfc = __import__("base64").b32encode(b"12345678901234567890").decode()             # RFC 6238, appendix B
        for when, number in ((59, "287082"), (1111111109, "081804"), (1111111111, "050471"), (1234567890, "005924"), (2000000000, "279037"), (20000000000, "353130")):
            self.assertEqual(totp.code(rfc, when // 30), number)
            for near in (-30, 0, 30):
                self.assertEqual(totp.fitting_step(rfc, number[:3] + " " + number[3:], when + near), when // 30)
            for far in (-60, 61, 3600):
                self.assertIsNone(totp.fitting_step(rfc, number, when + far))
            self.assertIsNone(totp.fitting_step(rfc, number, when, when // 30))
        self.assertEqual(len(totp.new_secret()), 32)
        self.assertNotEqual(totp.new_secret(), totp.new_secret())
        self.assertEqual(totp.address("ABC", "Ann B", "NetMedic: x&y"), "otpauth://totp/NetMedic%20%20x%26y%3AAnn%20B?secret=ABC&issuer=NetMedic%20%20x%26y&algorithm=SHA1&digits=6&period=30")

    def test_an_account_with_a_damaged_second_step_stays_closed(self):
        with tempfile.TemporaryDirectory() as folder:
            a = permissions.Accounts(folder)
            a.save("Ann", "standard", "ann long password")
            a.set_second("Ann", totp.new_secret(), 5)
            self.assertIn("second", permissions.Accounts(folder).all["ann"])
            for bad in (None, {}, {"secret": "x", "last": 0, "codes": []}, {"secret": totp.new_secret(), "last": "0", "codes": []}, {"secret": totp.new_secret(), "last": 0, "codes": ["x"]}):
                with open(a.path, "w") as f:
                    json.dump([dict(a.all["ann"], second=bad)], f)
                self.assertEqual(permissions.Accounts(folder).all, {}, bad)

    def test_a_ticket_ends(self):
        with tempfile.TemporaryDirectory() as folder:
            app = self.app(folder)
            app.accounts.save("Ann", "standard", "ann long password")
            codes = app.accounts.set_second("Ann", totp.new_secret(), 5)
            began, enter = time.time(), lambda: app.login("ann long password", "192.0.2.1", "Ann")["ticket"]
            for change, answer in ((lambda: None, str), (lambda: app.accounts.save("Ann", "standard", None, {"blocked": True}), type(None))):
                ticket = enter()
                change()
                self.assertIsInstance(app.signin.second(ticket, codes.pop(), "192.0.2.1"), answer)
            app.accounts.save("Ann", "standard", None, {})
            ticket = enter()
            with mock.patch.object(signin.time, "time", return_value=began + signin.TICKET + 60):
                self.assertIs(app.signin.second(ticket, codes.pop(), "192.0.2.1"), False)
            ticket = enter()
            app.accounts.delete("Ann")
            self.assertIsNone(app.signin.second(ticket, codes.pop(), "192.0.2.1"))
            with mock.patch.object(permissions, "write_json", side_effect=UserError("the disk is full")), mock.patch("sys.stderr"):          # nobody is kept out, and the number still works only once
                app.accounts.all = {"ann": dict(permissions.Accounts(folder).all.get("ann", {}), name="Ann", second={"secret": "A" * 32, "last": 0, "codes": []})}
                number = totp.code("A" * 32, int(began // 30))
                self.assertEqual([app.accounts.check_second("Ann", number, began) for _ in range(2)], ["app", ""])

    def app(self, folder):
        old = {k: os.environ.get(k) for k in ("NETMEDIC_DATA", "XDG_STATE_HOME")}
        self.addCleanup(lambda: [os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v) for k, v in old.items()])
        a = web.App(PASSWORD, folder)
        self.addCleanup(a.log.close)
        return a

    def test_a_session_ends(self):
        with tempfile.TemporaryDirectory() as d:
            a, now = self.app(d), 1800000000.0
            with mock.patch.object(signin.time, "time", side_effect=lambda: now):
                token = a.login(PASSWORD, "192.0.2.1")
                now += 11.9 * 3600
                self.assertTrue(a.who(token))
                now += 11.9 * 3600
                self.assertTrue(a.who(token, touch=False))                                 # used in between
                now += 0.2 * 3600
                self.assertIsNone(a.who(token))
                a.access.save_rules({"idle_hours": 2, "max_hours": 3})
                token = a.login(PASSWORD, "192.0.2.1")
                for _ in range(2):
                    now += 1.4 * 3600
                    self.assertTrue(a.who(token))
                now += 0.3 * 3600
                self.assertIsNone(a.who(token))                                            # used all the time, but too long
            a.log.close()

    def test_who_is_held_up_by_wrong_tries(self):
        with tempfile.TemporaryDirectory() as d:
            a = self.app(d)
            a.accounts.save("Ida", "standard", "a long password")
            tries = lambda n, address, name: [a.login("wrong", address, name) for _ in range(n)]
            self.assertEqual(tries(5, "192.0.2.1", "Ida"), [None] * 5)
            self.assertIsInstance(a.login("a long password", "192.0.2.1", "Ida"), int)
            self.assertIsInstance(a.login("a long password", "192.0.2.2", "ida"), str)       # not from her own computer
            self.assertIsInstance(a.login(PASSWORD, "192.0.2.1"), str)
            for n in range(12):
                tries(1, "198.51.100.%d" % n, "Ida")
            self.assertIsInstance(a.login("a long password", "192.0.2.3", "Ida"), int)       # many addresses at once try this name
            for n in range(40):
                tries(1, "203.0.113.%d" % n, "")
            self.assertIsInstance(a.login(PASSWORD, "192.0.2.4"), str)                       # the main password cannot be shut out from elsewhere
            a.log.close()

    def test_damaged_files_never_keep_out_the_main_password(self):
        for name, text in (("access.json", "{"), ("access.json", "[]"), ("access.json", '{"roles": [{"id": "root"}]}'), ("access.json", '{"rules": {"tries": 0}}'), ("access.db", "no database at all, but long enough to be read as one" * 40)):
            with tempfile.TemporaryDirectory() as d, mock.patch("sys.stderr"):
                with open(os.path.join(d, name), "w") as f:
                    f.write(text)
                a = self.app(d)
                self.assertEqual(a.access.damaged, name == "access.json")
                self.assertEqual(a.who(a.login(PASSWORD, "192.0.2.1"))["role"], "administrator")
                self.assertEqual(a.log.search()["total"], 1)
                a.log.close()

    def test_the_log_puts_repeated_refusals_together_and_forgets_old_ones(self):
        with tempfile.TemporaryDirectory() as d:
            log, t = accesslog.AccessLog(d), 1800000000.0
            for n in range(5):
                log.add("refused", "Unknown name", address="192.0.2.1", now=t + n)
            log.add("signin", "Signed in", "=cmd()", "own", "192.0.2.1", now=t + 86400 * 20)
            r = log.search()
            self.assertEqual([(e["action"], e["count"]) for e in r["events"]], [("signin", 1), ("refused", 5)])
            self.assertIn("'=cmd()", log.table(lambda x: str(x)))                           # no formula for a spreadsheet
            self.assertEqual(log.search(text="100%")["total"], 0)
            log.clean(30, t + 86400 * 31)
            self.assertEqual(log.search()["total"], 1)
            self.assertEqual(oct(os.stat(log.path).st_mode & 0o777), "0o600")
            log.close()
            log.add("signin", "x")                                                         # must not raise
            self.assertRaises(UserError, log.search)

    def test_every_change_has_its_own_words(self):
        for method, path in (("POST", "/api/settings"), ("DELETE", "/api/services/ab"), ("POST", "/api/backup/restore"), ("DELETE", "/api/access/roles/own-1"), ("POST", "/api/access/block"), ("POST", "/api/sites/3")):
            self.assertNotIn(accesslog.change_of(method, path, {})[1], ("Changed something", "Deleted something"))
        self.assertEqual(accesslog.change_of("POST", "/api/later/version", {"name": "x"}), ("data", "Changed something", "/api/later/version, x"))
        self.assertIsNone(accesslog.change_of("POST", "/api/jobs/0123456789abcdef/stop", {}))

    def test_old_accounts_stay_as_they_were(self):
        with tempfile.TemporaryDirectory() as d:
            permissions.Accounts(d).save("Jo", "technician", "a long password")
            with open(os.path.join(d, "accounts.json")) as f:
                self.assertEqual(sorted(json.load(f)[0]), ["hash", "name", "role", "rounds", "salt"])          # nothing that 1.5.0 would not know
            self.assertFalse(os.path.exists(os.path.join(d, "access.json")))


if __name__ == "__main__":
    unittest.main()
