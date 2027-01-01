#!/usr/bin/env python3
"""The measurements of the phones: half hours, limits, one warning for many phones, and silence that means nothing. Nothing is really sent."""
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netmedic import devices, settings, voip, voipwatch  # noqa: E402
from netmedic.core import UserError  # noqa: E402
from sim_meraki import PHONE  # noqa: E402
from test_merakilink import Office  # noqa: E402

NET = {"name": "Phones", "subnet": "198.51.100.0/24", "vlan": 20}


def good(ms=4.0, lost=0):
    return lambda ip: (True, "answers", types.SimpleNamespace(received=3 - lost, sent=3, avg=ms, loss=100 * lost / 3, jitter=1.0, rtts=[ms] * (3 - lost)), ip)


def gone(ip):
    return False, "does not answer", None, ip


def silent(ip):
    return None, "does not answer ping", None, ip


class Watching(Office):
    def setUp(self):
        super().setUp()
        voip.save_net(self.m.store, NET, "", "ada", 1)
        self.w, self.now, self.does = voipwatch.Watch(self.app), 1_800_000_000, {}
        p = mock.patch.object(devices, "look", lambda d, n=None, pings=3: self.does.get(d["id"], good())(d["address"]))
        p.start()
        self.addCleanup(p.stop)

    def phone(self, n, **more):
        return devices.save(self.m.store, dict({"name": "Phone %d" % n, "category": "phone", "address": "198.51.100.%d" % n}, **more))

    def rounds(self, n=1):
        for _ in range(n):
            self.now += 300
            self.w.measure(voip.nets(self.m.store), self.now)
        return self.w.warnings(voip.nets(self.m.store), self.now)

    def test_what_is_measured(self):
        a = self.phone(1)
        self.phone(2, address="192.0.2.9")                 # in no voice network, so nobody asks it
        self.assertEqual(self.rounds(4), {})
        self.does[a] = good(40.0, 1)
        self.rounds(2)
        q = voipwatch.quality(self.m.store, a, "24h", self.now)
        self.assertEqual((q["sum"]["tests"], q["sum"]["answered"], q["sum"]["ms_max"]), (6, 6, 40.0))
        self.assertAlmostEqual(q["sum"]["ms"], 16.0)
        self.assertAlmostEqual(q["sum"]["loss"], 100 * 2 / 18)
        self.assertEqual(self.m.store.one("SELECT count(DISTINCT device) AS n FROM phone_slot")["n"], 1)
        self.assertEqual(voipwatch.networks(self.m.store, self.now)[NET["subnet"]]["phones"], 1)
        for bad in ((a, "1y"), (999, "24h")):
            with self.assertRaises(UserError):
                voipwatch.quality(self.m.store, *bad, self.now)

    def test_a_phone_that_never_answers_pings_is_not_missed(self):
        a = self.phone(1)
        self.does[a] = silent
        self.assertEqual(self.rounds(8), {})
        s = voipwatch.quality(self.m.store, a, "24h", self.now)["sum"]
        self.assertEqual((s["tests"], s["answered"], s["ms"], s["loss"]), (8, 0, None, None), "no loss is claimed from silence")

    def test_a_phone_that_answered_before_is_missed(self):
        a = self.phone(1)
        self.rounds(5)
        self.does[a] = gone
        self.assertEqual(self.rounds(2), {})
        w = self.rounds(1)
        self.assertEqual([(k, v["title"], v["severity"]) for k, v in w.items()], [("phones:gone:%d" % a, "Phone 1 does not answer any more", "attention")])
        self.does[a] = good()
        self.assertEqual(self.rounds(1), {})

    def test_many_phones_are_one_warning(self):
        some = [self.phone(n) for n in range(1, 8)]
        self.rounds(5)
        self.does = dict.fromkeys(some, gone)
        w = self.rounds(3)
        self.assertEqual(list(w), ["phones:gone:198.51.100.0/24"])
        one = w["phones:gone:198.51.100.0/24"]
        self.assertEqual((one["title"], one["severity"]), ("7 phones do not answer any more: Phones", "problem"))
        self.assertIn("and 2 more", one["text"])
        self.assertIn("nobody knows where", one["text"])

    def test_the_switch_that_they_share(self):
        some = [self.phone(31, mac=PHONE), self.phone(2), self.phone(3)]
        self.rounds(5)
        self.does = dict.fromkeys(some, gone)
        with mock.patch.object(voip, "phones", lambda app, now, people: [{"id": k, "seat": {"switch": "Floor 1", "switch_status": "problem"}} for k in some]):
            self.assertIn("the switch Floor 1, which is offline", self.rounds(3)["phones:gone:198.51.100.0/24"]["text"])

    def test_slow_and_lossy(self):
        a = self.phone(1)
        self.does[a] = good(150.0, 1)
        self.assertEqual(self.rounds(3), {}, "three tests are too few")
        w = self.rounds(1)
        self.assertEqual({k: v["severity"] for k, v in w.items()}, {"phones:slow:%d" % a: "attention", "phones:loss:%d" % a: "problem"})

    def test_a_watched_phone_has_an_incident_of_its_own(self):
        a = self.phone(1, important=True)
        self.rounds(5)
        self.does[a] = gone
        self.assertEqual(self.rounds(3), {})

    def test_when_it_looks(self):
        self.phone(1)
        runs, s = [], dict(settings.current(), monitor=True)
        self.m.side = types.SimpleNamespace(submit=lambda f, *a: runs.append(a), stop=lambda *a: None, shutdown=lambda *a, **k: None)
        self.w.tick(s, 1000)
        self.w.tick(s, 1030)
        self.assertEqual(len(runs), 1)
        self.w.tick(s, 9000)
        self.assertEqual(len(runs), 1, "never two rounds at the same time")
        self.w.busy = False
        self.w.tick(s, 1031)
        self.assertEqual(len(runs), 1)
        self.w.tick(dict(s, monitor=False), 9000)
        self.assertEqual((len(runs), self.w.due), (1, {}))

    def test_a_round_that_fails_does_not_stop_the_next_one(self):
        self.w.busy = True
        with mock.patch.object(self.w, "measure", side_effect=ValueError("x")):
            self.w._run([], [], settings.current())
        self.assertFalse(self.w.busy)


if __name__ == "__main__":
    unittest.main()
