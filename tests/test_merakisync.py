#!/usr/bin/env python3
"""How the connection to Cisco Meraki is said to be, and what happens when only a part of it works."""
import json
import os
import sys
import unittest
import unittest.mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netmedic import merakiread, merakisync  # noqa: E402
from netmedic.core import UserError  # noqa: E402
from sim_meraki import KEY, iso  # noqa: E402
from test_meraki import Base  # noqa: E402


class Standing(Base):
    def standing(self, later=0):
        return merakisync.standing(self.x, self.now + later)

    def test_every_job_is_described(self):
        self.assertEqual({j[0] for j in merakiread.JOBS} - set(merakisync.ABOUT), set())

    def test_from_the_beginning_to_connected(self):
        self.assertEqual(self.standing()["key"], "off")
        self.connect()
        self.assertEqual((self.standing()["key"], self.standing()["broken"]), ("connecting", False), "not read yet is no failure")
        seen, real = [], merakiread.Reader.job

        def job(r, scope, name, *a):
            out = real(r, scope, name, *a)
            self.x.busy = True
            seen.append(self.standing())
            self.x.busy = False
            return out
        with unittest.mock.patch.object(merakiread.Reader, "job", job):
            self.read()
        self.assertEqual({s["key"] for s in seen}, {"initial"})
        self.assertFalse(any(s["broken"] or s["error"] for s in seen), "data is there while the first synchronization runs, and nothing is wrong")
        shares = [s["progress"]["percent"] for s in seen]
        self.assertEqual(shares, sorted(shares))
        self.assertTrue(all(s["progress"]["first"] and s["progress"]["operation"] for s in seen))
        s = self.standing()
        self.assertEqual((s["key"], s["text"], s["error"], s["progress"], round(s["next"] - self.now)), ("connected", "Connected", "", None, 300))
        self.x.busy = True
        self.assertEqual(self.standing()["key"], "synchronizing")
        self.x.busy = False
        self.assertEqual(self.standing(7200)["key"], "cached", "old values are called old")

    def test_what_is_optional_is_no_failure(self):
        self.g.hidden = ["/licenses/"]
        self.connect()
        self.read()
        s = self.standing()
        self.assertEqual((s["key"], s["broken"], [(m["name"], m["state"]) for m in s["missing"]]), ("warnings", False, [("licences", "denied")]))
        self.assertIn("full rights are not needed", s["missing"][0]["help"])
        self.assertEqual((self.x.state()["error"], self.x.state()["status"]), (None, "attention"))
        self.g.broken = {"/vpn/": 500}
        self.read(300)
        self.assertEqual(self.standing()["key"], "partial")
        self.g.broken = {}
        n = len(self.asked("/vpn/"))
        self.read(300)
        self.assertGreater(len(self.asked("/vpn/")), n)
        self.assertEqual(self.standing()["key"], "warnings", "what only failed once is tried again at the next time")

    def test_one_organization_does_not_stop_the_other(self):
        self.g.broken = {"/organizations/100/devices/availabilities": 500}
        self.connect()
        self.read()
        self.assertEqual((self.standing()["key"], self.part("dev", "Q2CC-0002-0001")["live"]["status"]), ("partial", "online"))

    def test_a_refused_key_and_cached_values(self):
        self.connect()
        self.read()
        worked = self.standing()["worked"]
        self.g.key = "e" * 40
        self.read(300, good=False)
        s = self.standing()
        self.assertEqual((s["key"], s["worked"], len(self.x.db.parts("dev"))), ("refused", worked, 8))
        self.x.busy = True
        self.assertEqual(self.standing()["key"], "refused", "trying again does not make it better")
        self.x.busy = False
        self.g.key, self.g.broken = KEY, {".": 500}
        self.read(300, good=False)
        self.assertEqual((self.standing()["key"], self.standing()["worked"]), ("cached", worked))

    def test_never_reached(self):
        self.g.broken = {".": 500}
        self.connect()
        self.read(good=False)
        self.assertEqual((self.standing()["key"], self.standing()["broken"]), ("disconnected", True))

    def test_one_address_that_refuses_the_key_does_not_condemn_it(self):
        self.g.broken = {"/firmware/upgrades": 401}
        self.connect()
        self.read()
        self.assertEqual([(m["name"], m["state"]) for m in self.standing()["missing"]], [("firmware", "denied")])

    def test_the_limit_in_the_middle(self):
        self.connect()
        self.read()
        real, asked = self.g.answer, []

        def answer(method, path, query, headers, body):
            asked.append(path)
            return (429, {"errors": ["API rate limit exceeded"]}, {"Retry-After": "900"}) if "/organizations/100/" in path and "statuses/bySwitch" in path else real(method, path, query, headers, body)
        with unittest.mock.patch.object(self.g, "answer", answer):
            self.read(300)
        self.assertEqual(sum("/organizations/100/" in p for p in asked), 2, "after that, this organization is left alone")
        self.assertTrue(any("/organizations/200/" in p for p in asked))
        r = self.links.db.one("SELECT * FROM service WHERE name = 'meraki'")
        self.assertEqual((self.standing()["key"], round(r["next"] - r["tried"]), r["error"]), ("partial", 900, None))

    def test_the_log(self):
        self.g.broken, self.g.hidden = {"/vpn/": 500}, ["/licenses/"]
        self.connect()
        self.read()
        self.read(300)
        log = merakisync.log(self.x, self.now)
        self.assertEqual(([r["first"] for r in log], [r["text"] for r in log]), ([False, True], ["Partial"] * 2))
        first = log[1]
        self.assertEqual({(x["title"], x["place"], x["words"]) for x in first["lines"] if x["state"] != "good"}, {(t, p, w) for p in ("Example Company", "Example Branches") for t, w in (("VPN connections", "Failed, tried again"), ("Licenses", "Not permitted"))})
        self.assertGreater(first["done"], 20)
        self.assertNotIn(KEY, json.dumps(log))
        for _ in range(3):
            self.read(300)
        with unittest.mock.patch("netmedic.merakistore.SYNCS", 2):
            self.x.clean_up(self.links.db, {}, self.now, {})
        self.assertEqual(len(merakisync.log(self.x, self.now)), 2)

    def test_abilities(self):
        self.g.hidden, self.g.broken = ["/licenses/"], {"/appliance/vlans": 404}
        self.connect(clients=0)
        self.read()
        found = {o["org"]: {r["name"]: r["state"] for r in o["rows"]} for o in merakisync.abilities(self.x)}
        self.assertEqual({k: found["Example Company"][k] for k in ("devices", "licences", "clients", "vlans", "firmware")}, {"devices": "works", "licences": "denied", "clients": "off", "vlans": "unsupported", "firmware": "works"})
        self.assertEqual({k: found["Example Branches"][k] for k in ("ports", "firmware", "alerts")}, {"ports": "none", "firmware": "empty", "alerts": "empty"})

    def test_ordering_one(self):
        self.assertRaises(UserError, self.x.order, self.now)
        self.connect()
        self.read()
        self.assertRaisesRegex(UserError, "few seconds old", self.x.order, self.now + 5)
        with unittest.mock.patch.object(self.links, "tick") as tick:
            self.x.order(self.now + 60)
            self.x.busy = True
            self.x.order(self.now + 90)
            self.x.busy = False
        self.assertEqual((tick.call_count, self.x.again), (1, False), "none is ordered beside one that runs")
        self.x.budget.hold(500)
        self.assertRaisesRegex(UserError, "asked NetMedic to wait", self.x.order, self.now + 90)


class Licences(Base):
    def licence(self, model):
        self.g.orgs["100"]["licensing"] = {"model": model}
        self.connect(orgs=["100"])
        self.read()
        return self.part("org", "100")["data"].get("licence")

    def test_co_termination(self):
        got = self.licence("co-term")
        self.assertEqual((got["model"], got["status"], got["end"] > self.now), ("co-term", "OK", True))

    def test_per_device(self):
        self.g.seats = [{"id": "1", "state": "active", "licenseKey": "SECRET-LICENCE", "expirationDate": iso(self.now + 86400 * n)} for n in (400, 90, 700)] + [{"id": "2", "state": "expired", "expirationDate": iso(self.now - 86400)}]
        got = self.licence("per-device")
        self.assertEqual((got["model"], round((got["end"] - self.now) / 86400), got["states"]["active"]), ("per-device", 90, 20))
        self.assertNotIn("SECRET-LICENCE", json.dumps(got))

    def test_subscriptions(self):
        self.g.plans = [{"name": "Campus", "status": "active", "startDate": iso(self.now - 86400), "endDate": iso(self.now + 86400 * 50)}, {"name": "Old", "status": "expired", "endDate": iso(self.now - 86400 * 50)}]
        got = self.licence("subscription")
        self.assertEqual((got["status"], round((got["end"] - self.now) / 86400), len(got["subscriptions"])), ("OK", 50, 2))
        self.assertEqual(self.asked("/licenses/overview"), [], "the address of another model is not asked")
        text = " ".join(s["text"] for s in self.x.try_settings({"url": self.g.url, "key": KEY}))
        self.assertNotIn("licenses could not be read", text)

    def test_an_unknown_model_is_found_out(self):
        self.g.orgs["100"]["licensing"] = {}
        real = self.g.do_licences
        self.g.do_licences = lambda q, org: (400, {"errors": ["not supported"]})
        self.connect(orgs=["100"])
        self.read()
        self.g.do_licences = real
        self.assertEqual(self.part("org", "100")["data"]["licence"]["model"], "subscription")


if __name__ == "__main__":
    unittest.main(verbosity=2)
