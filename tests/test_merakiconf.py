#!/usr/bin/env python3
"""The history of the configuration in Cisco Meraki: what is kept, what is different, who may see it, and that no secret gets through. Everything is simulated."""
import json
import os
import sqlite3
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netmedic import backup, meraki, merakiconf, merakiroutes, permissions, trail  # noqa: E402
from netmedic.core import UserError  # noqa: E402
from sim_meraki import SW2, iso  # noqa: E402
from test_merakilink import Office  # noqa: E402
from test_virtpages import Call, Forbidden  # noqa: E402
from test_virtwatch import ADMIN  # noqa: E402

DAY = 86400
FW = ("N_1", "appliance/firewall/l3FirewallRules")
SECRETS = ("Example-Wifi-1", "Example-Wifi-2", "Example-Radius", "Example-Tunnel")


class Words(unittest.TestCase):
    salt = merakiconf.Salt("k")

    def diff(self, a, b):
        return merakiconf.compare(merakiconf.cleaned(a, self.salt), merakiconf.cleaned(b, self.salt))

    def test_rules_are_single_lines(self):
        a = {"rules": [{"comment": "A", "policy": "deny", "destPort": "22"}, {"comment": "B", "policy": "allow", "destPort": "Any"}]}
        b = {"rules": [{"comment": "A", "policy": "allow", "destPort": "22"}, {"comment": "B", "policy": "allow", "destPort": "Any"}]}
        d = [x for x in self.diff(a, b) if x[0] != " "]
        self.assertEqual(d, [["-", "  - comment: A; policy: deny; dest port: 22"], ["+", "  - comment: A; policy: allow; dest port: 22"]])
        self.assertEqual(self.diff(a, a), [])

    def test_no_secret_whatever_it_is_called_and_wherever_it_lies(self):
        for name in ("psk", "secret", "password", "passphrase", "sharedSecret", "communityString", "apiToken", "key", "md5AuthenticationKey", "presharedKey", "credentials"):
            for v in ("hide-me", ["hide-me"], {"value": "hide-me"}, [{"value": "hide-me"}], 48151623):
                got = merakiconf.cleaned({"x": [{name: v}]}, self.salt)
                text = "\n".join(t for t, _ in merakiconf.lines(got))
                self.assertNotRegex(json.dumps(got) + text, "hide-me|48151623", (name, v))
                self.assertNotRegex(text, "[0-9a-f]{32}", "the fingerprint is not shown either")

    def test_a_changed_secret_is_said_and_not_shown(self):
        d = self.diff([{"name": "Staff", "psk": "one-1"}], [{"name": "Staff", "psk": "two-2"}])
        self.assertIn("the password or key was changed", d[-1][1])
        self.assertNotRegex(str(d), "one-1|two-2")
        self.assertEqual(self.diff([{"psk": "one-1"}], [{"psk": "one-1"}]), [])

    def test_strange_answers(self):
        deep = x = {}
        for _ in range(200):
            x["a"] = {}
            x = x["a"]
        for v in (None, [], {}, "text", 5, [[1, 2], [{"a": []}]], {"a": None, "b": {}, "c": [[]]}, deep):
            merakiconf.lines(merakiconf.cleaned(v, self.salt))
            self.diff(v, {"other": 1})


class History(Office):
    def setUp(self):
        super().setUp()
        self.x.save({"configs": True})
        self.conf = self.x.conf

    def later(self, days=1.0):
        self.clock += days * DAY
        self.go()

    def view(self, **o):
        return self.conf.view(self.clock, **o)

    def log(self, old, new, page="Firewall", label="Rules", **more):
        self.g.changes.append(dict({"org": "100", "ts": iso(self.clock + 60), "adminName": "Sam Example", "adminEmail": "sam@example.com", "adminId": "1", "networkId": "N_1", "networkName": "Main office", "ssidName": None, "page": page, "label": label, "oldValue": old, "newValue": new}, **more))

    def test_off_until_somebody_turns_it_on(self):
        self.x.save({"configs": False})
        self.go()
        self.assertEqual(self.g.conf_asked, [])
        self.assertFalse(self.x.db.all("SELECT * FROM conf"))
        self.assertFalse(self.view()["copies"])
        self.assertIs(next(f for f in meraki.FIELDS if f[1] == "configs")[3], False)

    def test_once_a_day_and_kept_only_when_different(self):
        self.go()
        n, asked = self.x.db.one("SELECT count(*) AS n FROM conf")["n"], len(self.g.conf_asked)
        self.assertGreater(n, 4)
        self.assertEqual(self.view()["changes"], [], "the first copy is no change")
        self.go(3)
        self.assertEqual(len(self.g.conf_asked), asked, "not asked again on the same day")
        self.later()
        self.assertGreater(len(self.g.conf_asked), asked)
        self.assertEqual(self.x.db.one("SELECT count(*) AS n FROM conf")["n"], n)
        again = [a for a in self.g.conf_asked[asked:] if a == ("N_1", "switch/mtu")]
        self.assertEqual(again, [], "what does not exist here is asked for once a week")

    def test_a_change_is_found_and_shown(self):
        self.g.broken["configurationChanges"] = 403
        self.go()
        self.g.conf[FW] = {"rules": [dict(self.g.conf[FW]["rules"][0], policy="allow"), self.g.conf[FW]["rules"][1]]}
        self.g.devices[SW2]["ports"]["12"]["vlan"] = 30
        self.later()
        found = self.view()["changes"]
        self.assertEqual({(c["title"], c["name"], c["basis"]) for c in found}, {("Firewall rules, outgoing", "Main office", "copy"), ("Switch ports", "Floor 1", "copy")})
        one = self.conf.one(next(c["id"] for c in found if c["name"] == "Main office"))
        self.assertEqual([x[0] for x in one["changes"] if x[0] in "+-"], ["-", "+"])
        self.assertEqual(len(one["versions"]), 2)
        self.assertIsNone(self.conf.one(one["against"])["against"])
        self.assertIs(self.view()["logged"], False)
        rows = self.m.store.all("SELECT name, part, before, after, who, basis FROM trail WHERE kind = 'config'")
        self.assertIn({"name": "Main office", "part": "Firewall rules, outgoing", "before": None, "after": "changed", "who": "", "basis": "observed"}, [dict(r) for r in rows])
        self.assertRaises(UserError, self.conf.one, 99999)
        other = self.x.db.one("SELECT id FROM conf WHERE part = 'ssids'")["id"]
        self.assertRaises(UserError, self.conf.one, one["id"], other)

    def test_the_change_log_says_who(self):
        self.log('{"a": 1}', '{"a": 2}')
        self.go()
        self.assertEqual(self.m.store.all("SELECT * FROM trail WHERE kind = 'config'"), [], "what was there at the beginning is no news")
        self.log('{"policy": "deny"}', '{"policy": "allow"}')
        self.log("Old-Pass-1", "New-Pass-2", page="Wireless", label="Pre-shared key", ssidName="Staff")
        self.clock += 3600
        self.go(2)
        found = self.view()["changes"]
        self.assertEqual(len(found), 3, "each entry once, also when it is read twice")
        self.assertEqual({c["who"] for c in found}, {"Sam Example"})
        self.assertIn(("policy: deny", "policy: allow"), [(c["old"], c["new"]) for c in found])
        self.assertNotRegex(json.dumps(found), "Old-Pass|New-Pass")
        self.assertEqual(len(self.m.store.all("SELECT * FROM trail WHERE kind = 'config'")), 2)

    def test_no_secret_is_kept_or_shown(self):
        self.go()
        self.g.conf[("N_1", "wireless/ssids")] = json.loads(json.dumps(self.g.conf[("N_1", "wireless/ssids")]).replace("Example-Wifi-1", "Example-Wifi-2"))
        self.later()
        ids = [r["id"] for r in self.x.db.all("SELECT id FROM conf")]
        told = json.dumps([self.conf.one(k) for k in ids] + [self.view(), [self.conf.opened(k) for k in ids]])
        raw = "".join(str(tuple(r)) for t in ("conf", "conf_log", "conf_key") for r in self.x.db.all("SELECT * FROM " + t))
        for s in SECRETS:
            self.assertNotIn(s, told)
            self.assertNotIn(s, raw + raw[::-1])
        last = self.x.db.one("SELECT max(id) AS id FROM conf WHERE part = 'ssids'")["id"]
        self.assertIn("the password or key was changed", str(self.conf.one(last)["changes"]))
        self.assertNotIn("Guests stay outside", raw, "copies are encrypted")

    def test_what_is_refused_is_named_and_the_rest_goes_on(self):
        self.g.hidden.append("siteToSiteVpn")
        self.g.broken["contentFiltering"] = 500
        self.go()
        net = next(p for p in self.view()["places"] if p["ref"] == "N_1")
        bad = {u["title"]: u["status"] for u in net["unread"]}
        self.assertEqual((bad["VPN between locations"], bad["Content filter"], bad["MTU"]), (403, 500, 400))
        self.assertIn("Wireless networks", [p["title"] for p in net["parts"]])
        self.assertNotIn("VPN between locations", [p["title"] for p in net["parts"]])
        asked = len([a for a in self.g.conf_asked if a[1] == "wireless/ssids"])
        del self.g.broken["contentFiltering"]
        self.g.conf[("N_1", "appliance/contentFiltering")] = {"blockedUrlPatterns": ["example.com"]}
        self.clock += 3700
        self.go()
        self.assertIn("Content filter", [p["title"] for p in next(p for p in self.view()["places"] if p["ref"] == "N_1")["parts"]], "tried again after an hour")
        self.assertEqual(len([a for a in self.g.conf_asked if a[1] == "wireless/ssids"]), asked)

    def test_a_round_asks_only_for_a_part(self):
        from unittest import mock
        with mock.patch.object(merakiconf, "ROUND", 7):
            self.go()
            first = len(self.g.conf_asked)
            self.assertLessEqual(first, 14, "two organizations")
            self.go(12)
        self.assertGreater(len(self.g.conf_asked), 40)
        self.assertEqual(len(self.g.conf_asked), len(set(self.g.conf_asked)), "nothing twice")

    def test_only_for_those_who_may(self):
        self.go()
        tech = {"name": "t", "role": "technician"}
        self.assertFalse(permissions.allowed(tech, "configurations"))
        self.assertTrue(permissions.allowed(ADMIN, "configurations"))
        self.assertIn("devices", permissions.complete(["configurations"]))
        self.assertIn("configurations", permissions.EVERYWHERE)

    def test_the_server_refuses_everybody_else(self):
        self.go()
        ask = lambda who, path="/config", body=None: merakiroutes._meraki(Call(self.app, who, path, {}, body, self.clock), path)          # noqa: E731
        k = ask(ADMIN)["places"][0]["parts"][0]["id"]
        self.assertTrue(ask(ADMIN, "/config/%d" % k)["text"])
        for who in (permissions.person("Tina", "technician"), permissions.person("Paul", "standard")):
            self.assertRaises(Forbidden, ask, who)
            self.assertRaises(Forbidden, ask, who, "/config/%d" % k)
            self.assertRaises(Forbidden, ask, who, "/config/now", {})
        self.assertEqual(ask(ADMIN, "/config/now", {}), {"ok": True})
        self.assertRaises(UserError, ask, ADMIN, "/config/now", {"place": "N_1"})

    def test_an_incident_shows_what_was_changed_before_it(self):
        self.go()
        self.log('{"policy": "deny"}', '{"policy": "allow"}')
        self.clock += 3600
        self.go(2)
        found = trail.around(self.app, {"start": self.clock + 600, "end": None, "root": "device:1"}, None, 7200, self.clock + 900)["rows"]
        mine = [r for r in found if r["part"] == "Firewall / Rules"]
        self.assertEqual([(r["name"], r["relation"]) for r in mine], [("Main office", "Configuration of the network")])
        self.assertNotIn("allow", str(mine), "what it was is not told here")

    def test_read_again(self):
        self.go()
        asked = len(self.g.conf_asked)
        self.conf.again(self.clock)
        self.go()
        self.assertGreater(len(self.g.conf_asked), asked)
        self.assertRaises(UserError, self.conf.again, self.clock)
        self.x.save({"configs": False})
        self.assertRaises(UserError, self.conf.again, self.clock + DAY)

    def test_old_copies_go_and_the_last_ones_stay(self):
        self.go()
        for n in range(3):
            self.g.conf[FW] = {"rules": [{"comment": "Rule %d" % n}]}
            self.later(100)
        self.x.save({"conf_days": 30})
        self.conf.clean_up(self.clock)
        left = self.x.db.all("SELECT place, part, count(*) AS n FROM conf GROUP BY place, part")
        self.assertTrue(left and all(r["n"] == 1 for r in left))
        self.assertIn("Rule 2", self.conf.one(self.x.db.one("SELECT id FROM conf WHERE part = 'fw3' AND place = 'N_1'")["id"])["text"])

    def test_another_key(self):
        self.go()
        self.x.db.write(("UPDATE conf SET data = 'other'", ()), ("UPDATE conf_key SET data = 'other'", ()), ("UPDATE conf_log SET data = 'other'", ()))
        k = self.x.db.one("SELECT id FROM conf WHERE part = 'fw3'")["id"]
        self.assertIsNone(self.conf.one(k)["text"])
        self.later()
        self.assertEqual([c for c in self.view()["changes"] if c["basis"] == "copy"], [], "what cannot be compared is no change")
        self.assertIsNotNone(self.conf.one(self.x.db.one("SELECT max(id) AS id FROM conf WHERE part = 'fw3'")["id"])["text"])

    def test_a_backup_without_private_details(self):
        self.go()
        where = os.path.join(self.links.data, "copy.db")
        self.x.db.copy(where)
        backup._forget_users(where)
        db = sqlite3.connect(where)
        self.addCleanup(db.close)
        self.assertEqual([db.execute("SELECT count(*) FROM " + t).fetchone()[0] for t in ("conf", "conf_log", "conf_key")], [0, 0, 0])

    def test_forgotten_with_the_connection(self):
        self.go()
        self.x.forget()
        self.assertFalse(self.x.used() and self.x.db.all("SELECT * FROM conf"))


if __name__ == "__main__":
    unittest.main()
