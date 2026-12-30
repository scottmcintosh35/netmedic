#!/usr/bin/env python3
"""Monitoring without waiting: the results of tests are made up here, with times of our choice."""
import http.server
import json
import os
import re
import shutil
import socketserver
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from netmedic import alerts, baselines, core, kernel, localtime, monitoring, profiles, reports, settings, store, summaries  # noqa: E402

GOOD = {"ok": True, "words": "192.0.2.1 answers", "ms": 20.0, "loss": 0.0, "jitter": 1.0, "ip": "192.0.2.1", "skip": False}
BAD = dict(GOOD, ok=False, words="no answer from 192.0.2.1", ms=None, loss=100.0, jitter=None)
START = 1800000000.0


class Base(unittest.TestCase):
    config = {}

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        # Python 3.8 has no list of time zones. There, NetMedic follows the clock of the server, so that clock is set to the same zone.
        clock = {"TZ": self.config["timezone"]} if self.config.get("timezone") and sys.version_info < (3, 9) else {}
        patch = mock.patch.dict(os.environ, dict(clock, NETMEDIC_DATA=self.dir))
        self.addCleanup(time.tzset)
        patch.start()
        time.tzset()
        self.addCleanup(patch.stop)
        self.set(**dict({"monitor": True, "monitor_parts": ["gateway", "internet"], "timezone": ""}, **self.config))
        self.made = []

    def set(self, **changes):
        settings.save(os.path.join(self.dir, "settings.json"), changes)

    def monitor(self, now=START):
        m = monitoring.Monitor(self.dir)
        self.made.append(m)
        self.addCleanup(self.close, m)
        with mock.patch.object(m, "_test"):
            m.sync(settings.current(), now)
        return m

    def close(self, m):
        if m.held:
            m.held.close()
            m.held = None
        if m.store:
            m.store.close()
            m.store = None

    def feed(self, m, key, results, start=START, step=60):
        """results: a text such as "++-+", one character for each test. Returns the time after the last one. The other parts count as tested at the end."""
        for t in m.targets.values():
            t.begun = max(t.begun, start + len(results) * step)
        for n, x in enumerate(results):
            m.finished(m.targets[key], x if isinstance(x, dict) else GOOD if x == "+" else BAD, start + n * step)
        return start + len(results) * step

    def incidents(self, m):
        return [(i["key"], i["kind"], i["start"] - START, i["end"] and i["end"] - START, i["cut"]) for i in reversed(m.store.incidents(0, 9e9))]


class History(Base):
    def test_an_outage_begins_at_the_first_failed_test(self):
        m = self.monitor()
        end = self.feed(m, "internet", "+++++" "---" "--" "+-++" "+++++")
        self.assertEqual(self.incidents(m), [("internet", "down", 300, 12 * 60, 0)])       # the single good test in between did not end it
        up = m.view("1h", True, end)["targets"]
        row = next(t for t in up if t["key"] == "internet")
        self.assertEqual((row["outages"], row["down_seconds"], row["longest"], row["watched_seconds"], row["status"]), (1, 420, 420, 18 * 60, "healthy"))
        self.assertAlmostEqual(row["uptime"], 100 * (1 - 420 / 1080.0), 2)

    def test_single_failures_are_no_outage(self):
        m = self.monitor()
        self.feed(m, "internet", "+-++--+" * 6)
        self.assertEqual([i for i in self.incidents(m) if i[1] == "down"], [])

    def test_the_failure_threshold_can_be_chosen(self):
        self.set(monitor_fail_after=1, monitor_recover_after=1)
        m = self.monitor()
        self.feed(m, "internet", "+-+--+")
        self.assertEqual([i[2:4] for i in self.incidents(m)], [(60, 120), (180, 300)])

    def test_a_restart_continues_an_outage(self):
        m = self.monitor()
        end = self.feed(m, "internet", "++----")
        self.close(m)
        m = self.monitor(end + 120)                                                        # an update of the container
        self.feed(m, "internet", "--++", end + 120)
        self.assertEqual([i[2:] for i in self.incidents(m)], [(120, end + 240 - START, 0)])

    def test_after_a_long_absence_nothing_is_made_up(self):
        m = self.monitor()
        end = self.feed(m, "internet", "++----")
        self.close(m)
        later = end + 5 * 3600
        m = self.monitor(later)
        self.assertEqual([i[2:] for i in self.incidents(m)], [(120, 300, 1)])              # ended when it was last seen, marked as cut
        self.feed(m, "internet", "+++", later)
        row = next(t for t in m.view("24h", True, later + 180)["targets"] if t["key"] == "internet")
        self.assertEqual((row["watched_seconds"], row["down_seconds"]), (300 + 120, 180))   # the five hours are neither up nor down
        self.assertEqual(len(row["watched"]), 2)

    def test_turned_off(self):
        self.set(monitor=False)
        m = self.monitor()
        self.assertEqual((m.targets, m.running, m.overall()[0], m.tick()), ({}, False, "untested", 30.0))
        self.assertFalse(m.view("24h", False)["on"])
        self.assertEqual(m.cards(time.time()), {})
        self.assertIsNone(m.pool)                                                          # no threads, no tests

    def test_turning_it_off_ends_an_outage_openly(self):
        m = self.monitor()
        end = self.feed(m, "internet", "+---")
        self.set(monitor=False)
        m.sync(settings.current(), end)
        self.assertEqual([i[2:] for i in self.incidents(m)], [(60, 180, 1)])

    def test_silence_alone_proves_nothing(self):
        m, silent = self.monitor(), dict(BAD, ok=None)
        self.feed(m, "gateway", [silent] * 5)
        self.assertEqual((m.targets["gateway"].state(), m.store.averages(0, 9e9)), ("untested", {}))
        self.feed(m, "gateway", [GOOD] + [silent] * 3, START + 600)                        # it did answer once, so now it counts
        self.assertEqual(m.targets["gateway"].state(), "problem")
        self.feed(m, "internet", [dict(silent, skip=True)] * 4)
        self.assertEqual(m.targets["internet"].state(), "untested")

    def test_slow_is_judged_over_several_tests(self):
        m, slow = self.monitor(), dict(GOOD, ms=900.0)
        self.feed(m, "internet", [GOOD] * 4 + [slow] + [GOOD] * 5)
        self.assertEqual(self.incidents(m), [])                                             # 196 ms on average: one slow answer is no slow line
        self.feed(m, "internet", [slow] * 6 + [GOOD] * 6, START + 6000)
        self.assertEqual([(k, a, b) for _, k, a, b, _ in self.incidents(m)][-1][0], "slow")
        self.assertIsNone(m.targets["internet"].slow)
        lossy = dict(GOOD, loss=10.0)
        self.feed(m, "gateway", [lossy] + [GOOD] * 6)                                       # one lost packet of 50
        self.assertEqual([i for i in self.incidents(m) if i[0] == "gateway"], [])
        self.feed(m, "gateway", [lossy] * 5, START + 6000)
        self.assertRegex(m.targets["gateway"].slow["detail"], r"^\d+% of the test packets were lost$")

    def test_the_edges_of_an_outage_are_no_slowness(self):
        """The line fails and returns in the middle of a test: both tests lose packets, and both belong to the outage."""
        m, half = self.monitor(), dict(GOOD, loss=60.0)
        self.feed(m, "internet", [GOOD] * 5 + [half] + [BAD] * 4 + [half] + [GOOD] * 8)
        self.assertEqual([i[1] for i in self.incidents(m)], ["down"])
        self.feed(m, "gateway", [GOOD] * 3 + [half, GOOD, half] + [GOOD] * 2)
        self.assertEqual([i[1] for i in self.incidents(m) if i[0] == "gateway"], ["slow"])                # twice within a few tests is a poor line

    def test_graphs(self):
        m = self.monitor()
        end = self.feed(m, "internet", [dict(GOOD, ms=float(n % 60)) for n in range(200)] + [BAD] * 5, step=60)
        for period, step, most in (("1h", 0, 61), ("24h", 300, 42), ("7d", 1800, 8), ("30d", 7200, 3), ("90d", 21600, 2)):
            d = m.series("internet", period, end)
            self.assertEqual(d["step"], step)
            self.assertTrue(0 < len(d["points"]) <= most, (period, len(d["points"])))
            self.assertEqual(sum(p["failed"] for p in d["points"]), 5)
            self.assertEqual([p["t"] for p in d["points"]], sorted(p["t"] for p in d["points"]))
        self.assertEqual(sum(p["tests"] for p in m.series("internet", "7d", end)["points"]), 205)
        with self.assertRaises(core.UserError):
            m.series("service:000000000000", "24h", end)

    def test_services_follow_the_list(self):
        self.set(monitor_parts=["services"])
        a = profiles.save(self.dir, {"name": "Ledger", "type": "tcp", "address": "192.0.2.5", "port": 1})
        b = profiles.save(self.dir, {"name": "Mail", "type": "website", "address": "https://mail.example.com/"})
        m = self.monitor()
        self.assertEqual({t.name for t in m.targets.values()}, {"Ledger", "Mail"})
        self.feed(m, "service:" + a["id"], "+---")
        self.set(monitor_skip=[b["id"]])
        profiles.delete(self.dir, a["id"])
        m.sync(settings.current(), START + 300)
        self.assertEqual(m.targets, {})
        self.assertEqual([i[2:] for i in self.incidents(m)], [(60, 180, 1)])
        old = m.view("1h", False, START + 300)["targets"]
        self.assertEqual([(t["name"], t["watched_now"]) for t in old], [("Ledger", False)])  # its past is still shown

    def test_nobody_without_the_right_sees_addresses(self):
        m = self.monitor()
        end = self.feed(m, "internet", "+---")
        self.assertNotIn("192.0.2", json.dumps(m.view("1h", False, end)))
        self.assertIn("192.0.2", json.dumps(m.view("1h", True, end)))

    def test_one_netmedic_for_each_folder(self):
        self.monitor()
        second = self.monitor()
        self.assertFalse(second.running)
        self.assertIn("Another NetMedic", second.problem)

    def test_cards_of_the_home_page(self):
        m, now = self.monitor(), time.time()
        self.feed(m, "gateway", "+" * 12, now - 660)
        self.feed(m, "internet", "+" * 8 + "----", now - 660)
        c = m.cards(now)
        self.assertEqual({k: v[0] for k, v in c.items()}, {"network": "healthy", "gateway": "healthy", "internet": "problem", "loss": "problem", "stability": "problem"})
        self.assertEqual(c["stability"][1], "1 interruption in 11 min")
        self.assertEqual(m.cards(now + 3600), {})                                          # too old to say anything


class Offline(Base):
    config = {"offline": True, "monitor_parts": ["gateway", "internet", "dns", "services"]}

    def test_nothing_outside_is_contacted(self):
        cloud = profiles.save(self.dir, {"name": "Cloud", "type": "tcp", "address": "9.9.9.9", "port": 443})
        files = profiles.save(self.dir, {"name": "Files", "type": "tcp", "address": "127.0.0.1", "port": 1})
        m = self.monitor()
        self.assertEqual(set(m.targets), {"gateway", "service:" + cloud["id"], "service:" + files["id"]})
        with mock.patch.object(monitoring.workflows, "measure_service", return_value=dict(GOOD, ok=False)) as measured:
            r = monitoring.check_service(m.targets["service:" + cloud["id"]].what)
            self.assertEqual((r["ok"], r["skip"], measured.called), (None, True, False))
            self.assertFalse(monitoring.check_service(m.targets["service:" + files["id"]].what)["skip"])
            self.assertTrue(measured.called)
        for n in range(6):
            m.finished(m.targets["service:" + cloud["id"]], r, START + n * 60)
        row = next(t for t in m.view("1h", False, START + 400)["targets"] if t["name"] == "Cloud")
        self.assertEqual((row["status"], row["uptime"], row["outages"], self.incidents(m)), ("untested", None, 0, []))


class File(Base):
    def test_only_the_owner_can_read_it(self):
        store.Store(self.dir).close()
        self.assertEqual(os.stat(self.dir + "/monitor.db").st_mode & 0o77, 0)

    def test_a_damaged_file_is_kept_aside(self):
        with open(self.dir + "/monitor.db", "w") as f:
            f.write("this is no database at all" * 100)
        s = store.Store(self.dir)
        self.addCleanup(s.close)
        self.assertIn("damaged", s.note)
        aside = [n for n in os.listdir(self.dir) if ".damaged-" in n]
        with open(os.path.join(self.dir, aside[0])) as f:
            self.assertIn("this is no database", f.read())
        s.target("internet", "Internet", "internet", "", START)

    def test_a_newer_file_is_not_touched(self):
        db = sqlite3.connect(self.dir + "/monitor.db")
        db.execute("PRAGMA user_version = 99")
        db.close()
        with open(self.dir + "/monitor.db", "rb") as f:
            before = f.read()
        m = self.monitor()
        self.assertIn("newer version", m.problem)
        self.assertEqual(m.view("24h", False)["targets"], [])
        with open(self.dir + "/monitor.db", "rb") as f:
            self.assertEqual(f.read(), before)

    def test_without_sqlite_the_rest_works(self):
        with mock.patch.object(store, "sqlite3", None):
            m = self.monitor()
            self.assertIn("without SQLite", m.problem)
            self.assertFalse(m.running)
            self.assertIn("without SQLite", m.view("24h", False)["problem"])

    def test_a_full_disk_does_not_stop_the_tests(self):
        m = self.monitor()
        with mock.patch.object(m.store, "write", side_effect=store.StoreError(store.explain("database or disk is full"))):
            m.queue.put((m.targets["internet"], GOOD, START))
            with self.assertRaisesRegex(store.StoreError, "disk .* is full"):
                m.finished(*m.queue.get())
        self.assertFalse(m.targets["internet"].busy)

    def test_clean_up(self):
        s = store.Store(self.dir)
        self.addCleanup(s.close)
        t, now = s.target("internet", "Internet", "internet", "", START), START + 100 * 86400
        gone = s.target("service:000000000000", "Old", "service", "app", START)
        s.add(gone, START, True)
        s.remove(gone, START + 5)
        for day in range(100):
            for n in range(4):
                s.add(t, START + day * 86400 + n * 60, True, 20.0)
        s.write(("INSERT INTO incident (target, kind, start, end, seen) VALUES (?, 'down', ?, ?, ?)", (t, START, START + 60, START + 60)))
        s.clean_up(now, 30, 200, 24)
        self.assertGreaterEqual(s.one("SELECT min(start) AS t FROM slot")["t"], now - 30 * 86400)
        self.assertGreaterEqual(s.one("SELECT min(time) AS t FROM sample")["t"], now - 2 * 86400)
        self.assertEqual((s.incidents(0, 9e9), len(s.all("SELECT * FROM target"))), ([], 1))
        self.assertGreater(s.one("SELECT count(*) AS n FROM slot")["n"], 25)

    def test_the_size_is_limited(self):
        s = store.Store(self.dir)
        self.addCleanup(s.close)
        t, now = s.target("internet", "Internet", "internet", "", START), START + 60 * 86400
        s.write(*[("INSERT INTO slot VALUES (?, ?, 1, 0, 1, 20.0, 20.0, 20.0, 1, 0.0, 1, 1.0)", (n, int(START) + d * 900)) for n in range(1, 11) for d in range(0, 5760)])
        s.write(("INSERT INTO span (target, planned, start, end) VALUES (?, 0, ?, ?)", (t, START, now)))
        before = s.size()
        s.clean_up(now, 1000, 1, 24)
        self.assertGreater(before, 1 << 20)
        self.assertLessEqual(s.size(), 1 << 20)
        self.assertGreater(s.one("SELECT max(start) AS t FROM slot")["t"], now - 86400)       # the newest part is what stays

    def test_all_or_nothing(self):
        s = store.Store(self.dir)
        self.addCleanup(s.close)
        with self.assertRaises(store.StoreError):
            s.write(("INSERT INTO target (key, name, kind, created) VALUES ('a', 'A', 'dns', 1)", ()), ("INSERT INTO nowhere VALUES (1)", ()))
        self.assertEqual(s.all("SELECT * FROM target"), [])


class Messages(Base):
    """What is sent, and what is held back."""
    config = {"monitor_parts": ["gateway", "internet", "services"]}

    def setUp(self):
        super().setUp()
        self.mail = profiles.save(self.dir, {"name": "Company Email", "type": "website", "address": "https://203.0.113.9/"})["id"]
        self.m = self.monitor()
        self.service = "service:" + self.mail
        away = mock.patch.object(kernel, "route_get", lambda ip: {"gateway": "192.168.50.1"})          # also where this computer itself is in the network of the examples
        away.start()
        self.addCleanup(away.stop)
        self.m.alerts.webhook = dict(alerts.WEBHOOK, on=True, url="http://127.0.0.1:1/hook")
        self.m.targets[self.service].ip = "9.9.9.9"

    def tick(self, now, times=3):
        """The alerts look every few seconds; the group is complete after a moment."""
        for n in range(times):
            self.m.alerts.tick(self.m, settings.current(), now + n * 20)
        for t in self.m.targets.values():
            t.back = 0.0 if not t.back else t.back

    def sent(self):
        return [(x["kind"], x["title"].replace("NetMedic: ", "")) for x in self.m.store.all("SELECT * FROM message ORDER BY id")]

    def bodies(self):
        return [json.loads(x["body"])["body"] for x in self.m.store.all("SELECT body FROM message ORDER BY id")]

    def test_one_cause_one_message(self):
        for key in ("gateway", "internet", self.service):
            end = self.feed(self.m, key, "+++---")
        self.tick(end)
        self.assertEqual(self.sent(), [("problem", "The router does not answer")])
        self.assertIn("Also affected: Internet, Company Email.", self.bodies()[0].replace("Company Email, Internet", "Internet, Company Email"))
        causes = {i["key"]: i["cause"] for i in self.m.store.incidents(0, 9e9)}
        self.assertEqual(causes, {"gateway": None, "internet": "gateway", self.service: "gateway"})
        for key in ("gateway", "internet", self.service):
            end = self.feed(self.m, key, "+++", START + 1200)
        self.tick(end)
        self.assertEqual(self.sent()[1:], [("recovered", "The router works again")])       # only for what was reported

    def test_it_waits_until_the_cause_is_clear(self):
        self.feed(self.m, "gateway", "+++--")                                              # failing, not yet certain
        end = self.feed(self.m, self.service, "+++---")
        self.tick(end)
        self.assertEqual(self.sent(), [])
        self.feed(self.m, "gateway", "++", end)
        self.tick(end + 60)
        self.assertEqual(self.sent(), [("problem", "Company Email does not answer")])

    def test_the_way_there_is_tested_first(self):
        """The internet was fine a minute ago. Before a service is blamed, it is tested again."""
        m, service = self.m, self.m.targets[self.service]
        for key in ("gateway", "internet"):
            m.finished(m.targets[key], GOOD, START)
            m.targets[key].due = 1e12
        for n in range(3):
            m.finished(service, dict(BAD, ip="9.9.9.9"), START + 30 + n * 15)
        self.assertTrue(service.down and all(m.targets[k].due < 1e12 for k in ("gateway", "internet")))        # both at once, not at their usual time
        self.tick(START + 70)
        self.assertEqual(self.sent(), [])
        m.finished(m.targets["gateway"], GOOD, START + 40, START + 31)
        m.finished(m.targets["internet"], BAD, START + 45, START + 29)                       # it began before the service failed, but it failed itself
        self.tick(START + 75)
        self.assertEqual(self.sent(), [])
        for n in range(2):
            m.finished(m.targets["internet"], BAD, START + 80 + n * 15)
        self.tick(START + 100)
        self.assertEqual(self.sent(), [])                                                    # and the router, before the internet is blamed
        m.finished(m.targets["gateway"], GOOD, START + 102, START + 101)
        self.tick(START + 105)
        self.assertEqual(self.sent(), [("problem", "The internet cannot be reached")])

    def test_several_problems_in_one_message(self):
        b = profiles.save(self.dir, {"name": "Intranet", "type": "website", "address": "https://203.0.113.10/"})["id"]
        self.m.sync(settings.current(), START)
        self.feed(self.m, self.service, "+---")
        end = self.feed(self.m, "service:" + b, "+---")
        self.tick(end)
        self.assertEqual(self.sent(), [("problem", "Company Email does not answer, and 1 more")])
        self.assertIn("Intranet does not answer.", self.bodies()[0])

    def test_maintenance(self):
        real = time.time()
        w = self.m.alerts.save_window({"name": "Router update", "repeat": "once", "start": localtime.parts(real).strftime("%Y-%m-%dT%H:%M"), "minutes": 60, "targets": [self.service]})
        end = self.feed(self.m, self.service, "+---", real)
        self.tick(end)
        self.assertEqual(self.sent(), [])
        self.assertTrue(self.m.store.incidents(0, 9e9)[0]["planned"])
        row = next(t for t in self.m.view("1h", False, end)["targets"] if t["key"] == self.service)
        self.assertEqual((row["uptime"], row["outages"], row["down_seconds"]), (None, 0, 0))   # planned time does not count
        self.assertEqual(self.m.view("1h", False, end)["maintenance"][0]["name"], "Router update")
        self.feed(self.m, self.service, "-----", real + 3600)
        self.tick(real + 3600 + 300)
        self.assertEqual([k for k, _ in self.sent()], ["problem"])                         # still down when the window is over
        self.assertEqual(self.m.alerts.maintenance("internet", real + 60), None)
        self.m.alerts.delete_window(w["id"])
        self.assertIsNone(self.m.alerts.maintenance(self.service, real + 60))

    def test_an_unstable_part_does_not_fill_the_inbox(self):
        self.set(alert_max=2)
        now = START
        for _ in range(5):
            now = self.feed(self.m, self.service, "+---", now)
            self.tick(now)
            now = self.feed(self.m, self.service, "+++", now + 60)
            self.tick(now)
        self.assertEqual([k for k, _ in self.sent()], ["problem", "recovered", "problem", "recovered"])
        self.assertIn("holds back further messages", self.bodies()[2])
        self.assertEqual(len(self.incidents(self.m)), 5)                                   # everything is recorded all the same
        now = self.feed(self.m, self.service, "+---", now + 3700)
        self.tick(now)
        self.assertEqual(len(self.sent()), 5)

    def test_a_short_problem_can_be_left_out(self):
        self.set(alert_after=10)
        end = self.feed(self.m, self.service, "+---")
        self.tick(end)
        self.assertEqual(self.sent(), [])
        self.tick(START + 60 + 601)
        self.assertEqual(len(self.sent()), 1)

    def test_reminders_and_choices(self):
        self.set(alert_remind=1, alert_recovery=False)
        end = self.feed(self.m, self.service, "+---")
        self.tick(end)
        self.tick(end + 1800)
        self.assertEqual(len(self.sent()), 1)
        self.tick(end + 3700)
        self.assertEqual([k for k, _ in self.sent()], ["problem", "reminder"])
        end = self.feed(self.m, self.service, "++", end + 3800)
        self.tick(end)
        self.assertEqual(len(self.sent()), 2)
        self.set(alert_down=False)
        end = self.feed(self.m, self.service, "+---", end + 300)
        self.tick(end)
        self.assertEqual(len(self.sent()), 2)

    def test_slow_only_when_wanted(self):
        slow = [dict(GOOD, ms=900.0)] * 6
        end = self.feed(self.m, "internet", slow)
        self.tick(end)
        self.assertEqual(self.sent(), [])
        self.set(alert_slow=True)
        self.tick(end + 60)
        self.assertEqual(self.sent(), [("problem", "The internet connection is poor")])

    def test_what_nobody_saw_is_not_reported_as_recovered(self):
        end = self.feed(self.m, self.service, "+---")
        self.tick(end)
        self.set(monitor=False)
        self.m.sync(settings.current(), end)
        self.set(monitor=True)
        self.m.sync(settings.current(), end + 60)
        self.tick(end + 100)
        self.assertEqual([k for k, _ in self.sent()], ["problem"])

    def test_no_channel_no_messages(self):
        self.m.alerts.webhook["on"] = False
        end = self.feed(self.m, self.service, "+---")
        self.tick(end)
        self.assertEqual(self.sent(), [])


class Mailbox(socketserver.StreamRequestHandler):
    """Just enough of a mail server to receive a message."""

    def handle(self):
        say = lambda t: self.wfile.write(t.encode() + b"\r\n")
        say("220 test")
        while True:
            line = self.rfile.readline().decode().strip()
            word = line.upper().split(" ")[0]
            if word == "EHLO":
                say("250-test\r\n250 AUTH PLAIN")
            elif word == "AUTH":
                say("535 user mailer password S3cret-Mail-Pass is wrong")
            elif word == "DATA":
                say("354 go")
                data = b""
                while not data.endswith(b"\r\n.\r\n"):
                    data += self.rfile.readline()
                self.server.got.append(data.decode())
                say("250 ok")
            elif word == "RCPT" and "refused" in line:
                say("550 no")
            elif word in ("QUIT", ""):
                return say("221 bye") if word else None
            else:
                say("250 ok")


class Hook(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.got.append((self.path, dict(self.headers), body))
        self.send_response(self.server.answers.pop(0) if self.server.answers else 200)
        self.send_header("Location", "http://127.0.0.1:%d/elsewhere" % self.server.server_port)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *_):
        pass


class Delivery(Base):
    def serve(self, kind, handler):
        s = kind(("127.0.0.1", 0), handler)
        s.daemon_threads, s.got, s.answers = True, [], []
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        return s

    def setUp(self):
        super().setUp()
        self.a = alerts.Alerts(self.dir)
        self.a.store = store.Store(self.dir)
        self.addCleanup(self.a.store.close)

    def email(self, port, **more):
        return dict({"on": True, "host": "localhost", "port": port, "security": "none", "sender": "netmedic@example.com", "to": ["it@example.com", "ops@example.com"]}, **more)

    def test_email(self):
        box = self.serve(socketserver.ThreadingTCPServer, Mailbox)
        self.a.save({"email": self.email(box.server_address[1])})
        self.a.queue("problem", "NetMedic: The internet cannot be reached\r\nBcc: other@example.com", "Umlaut: ä\n.\nend", START)
        self.assertEqual(self.a.deliver(START), 1)
        text = box.got[0]
        self.assertIn("To: it@example.com, ops@example.com", text)
        self.assertNotRegex(text, r"(?m)^Bcc:")                                             # a title cannot add header lines
        self.assertIn("Auto-Submitted: auto-generated", text)
        self.assertEqual(self.a.describe(START)["messages"][0]["error"], None)
        self.assertEqual(self.a.deliver(START + 9999), 0)                                  # only once
        self.a.test("email")
        self.assertIn("This is a test", box.got[1])

    def test_a_password_never_leaves(self):
        """Not to the page, not into an error, not into the history; only into its own file, readable for its owner."""
        box, secret = self.serve(socketserver.ThreadingTCPServer, Mailbox), "S3cret-Mail-Pass"
        with self.assertRaisesRegex(core.UserError, "encryption"):
            self.a.save({"email": self.email(25, user="mailer", password=secret)})
        self.a.save({"email": self.email(587, host="mail.example.com", security="starttls", user="mailer", password=secret), "webhook": {"on": True, "url": "https://hooks.example.com/T0/abcDEF123", "secret": "hook-secret-1"}})
        shown = json.dumps(self.a.describe(START))
        for private in (secret, "abcDEF123", "hook-secret-1"):
            self.assertNotIn(private, shown)
        self.assertIn('"password_set": true', shown)
        self.assertEqual(os.stat(self.dir + "/alerts.json").st_mode & 0o77, 0)
        self.assertEqual(alerts.Alerts(self.dir).email["password"], secret)
        self.a.save({"email": self.email(587, host="mail.example.com", security="starttls", user="mailer")})      # left empty: kept
        self.assertEqual(self.a.email["password"], secret)
        with self.assertRaisesRegex(core.UserError, "password again"):                     # or it could be sent to somebody else's server
            self.a.save({"email": self.email(587, host="evil.example.com", security="starttls", user="mailer")})
        self.a.email = dict(self.a.email, host="localhost", port=box.server_address[1], security="none")
        self.a.queue("problem", "x", "y", START, channels=["email"])
        self.a.deliver(START)
        with open(self.dir + "/monitor.db", "rb") as f:
            self.assertNotIn(secret.encode(), f.read())
        self.assertIn("did not accept", self.a.describe(START)["messages"][0]["error"])
        self.a.webhook["url"] = "http://localhost:1/T0/abcDEF123"
        self.assertNotIn("abcDEF123", self.a.send("webhook", "problem", "x", json.dumps({"body": "y", "facts": []})))

    def test_webhook_formats(self):
        import hashlib
        import hmac
        hook = self.serve(http.server.ThreadingHTTPServer, Hook)
        url, facts = "http://127.0.0.1:%d/a/b?c=d" % hook.server_port, [{"event": "problem", "target": "Internet"}]
        for form, find in (("json", lambda d: (d["title"], d["text"], d["events"]) == ("T", "B\nC", facts)), ("text", lambda d: "*T*\nB" in d["text"]), ("discord", lambda d: d["allowed_mentions"] == {"parse": []} and "**T**" in d["content"]),
                           ("teams", lambda d: [x["text"] for x in d["attachments"][0]["content"]["body"]] == ["T", "B", "C"]), ("plain", None)):
            self.a.save({"webhook": {"on": True, "url": url, "format": form, "secret": "key"}})
            self.a.queue("problem", "T", "B\nC", START, facts)
            self.assertEqual(self.a.deliver(START), 1)
            path, head, body = hook.got[-1]
            self.assertEqual(path, "/a/b?c=d")
            self.assertEqual(head["X-Netmedic-Signature"], "sha256=" + hmac.new(b"key", body, hashlib.sha256).hexdigest())
            self.assertTrue(body == b"B\nC" if not find else find(json.loads(body)), (form, body))

    def test_try_again_until_it_arrives(self):
        hook = self.serve(http.server.ThreadingHTTPServer, Hook)
        hook.answers = [500, 302]
        self.a.save({"webhook": {"on": True, "url": "http://127.0.0.1:%d/" % hook.server_port}})
        self.a.queue("problem", "T", "Since 12:00.", START)
        self.assertEqual(self.a.deliver(START), 0)
        self.assertEqual(self.a.deliver(START + 30), 0)                                    # not yet
        self.assertEqual((len(hook.got), self.a.describe(START)["messages"][0]["error"]), (1, "the receiver answered with status 500"))
        self.a = alerts.Alerts(self.dir)                                                   # a restart in between
        self.a.store = store.Store(self.dir)
        self.addCleanup(self.a.store.close)
        self.assertEqual(self.a.deliver(START + 61), 0)
        self.assertEqual([p for p, _, _ in hook.got], ["/", "/"])                          # a redirect is not followed
        self.assertEqual(self.a.deliver(START + 700), 1)
        self.assertIn("This message is late", json.loads(hook.got[-1][2])["text"])
        hook.answers = [500] * 99
        self.a.queue("problem", "T", "B", START)
        now = START
        while self.a.store.one("SELECT next FROM message ORDER BY id DESC LIMIT 1")["next"] is not None:
            now += 3600
            self.a.deliver(now)
        self.assertLess(now - START, 30 * 3600)                                            # given up after a day

    def test_refused_settings(self):
        for bad in ({"email": {"on": True}}, {"email": self.email(0)}, {"email": self.email(25, to=["a@b", "x y@z"])}, {"email": self.email(25, to="a@example.com\nBcc: b")}, {"email": self.email(25, sender="a\nb@example.com")},
                    {"email": self.email(25, security="ssl")}, {"email": self.email(25, host="a b")}, {"webhook": {"on": True}}, {"webhook": {"url": "file:///etc/passwd"}}, {"webhook": {"url": "http://user:pw@example.com/"}},
                    {"webhook": {"format": "x"}}, {"webhook": {"what": 1}}, {"link": "javascript:alert(1)"}, {"windows": []}, []):
            with self.assertRaises(core.UserError, msg=str(bad)):
                self.a.save(bad)
        with self.assertRaises(core.UserError) as e:
            self.a.save({"webhook": {"on": True, "url": "https://tok en@hooks/secret"}})
        self.assertNotIn("secret", str(e.exception))
        for w in ({}, {"repeat": "daily", "start": "25:00", "minutes": 60}, {"repeat": "weekly", "start": "22:00", "minutes": 60}, {"repeat": "once", "start": "2026-13-01T00:00", "minutes": 60}, {"repeat": "once", "start": "2001-01-01T00:00", "minutes": 60},
                  {"repeat": "daily", "start": "22:00", "minutes": 2000}, {"repeat": "daily", "start": "22:00", "minutes": 60, "targets": ["x"]}):
            with self.assertRaises(core.UserError, msg=str(w)):
                self.a.save_window(w)

    def test_a_damaged_file_turns_nothing_on(self):
        with open(self.dir + "/alerts.json", "w") as f:
            f.write('{"webhook": {"on": true, "url": 5}, "windows": [{"id": 1}], "email": "x"}')
        a = alerts.Alerts(self.dir)
        self.assertEqual((a.channels(), a.damaged), ([], True))


class Times(Base):
    def test_windows(self):
        self.set(timezone="America/Chicago")
        if not localtime.zone():
            self.skipTest("this Python has no time zone data")
        at = lambda *x: localtime.moment(*x)
        night = alerts.clean_window({"repeat": "daily", "start": "23:00", "minutes": 120})
        self.assertEqual(alerts.occurrences(night, at(2026, 7, 2, 0, 30)), (at(2026, 7, 1, 23), at(2026, 7, 2, 1)))
        self.assertEqual(alerts.occurrences(night, at(2026, 7, 2, 1)), (at(2026, 7, 2, 23), at(2026, 7, 3, 1)))
        weekly = alerts.clean_window({"repeat": "weekly", "days": [6], "start": "02:00", "minutes": 60})
        self.assertEqual(alerts.occurrences(weekly, at(2026, 12, 25, 12))[0], at(2026, 12, 27, 2))     # the next Sunday
        self.assertEqual(alerts.occurrences(weekly, at(2026, 12, 27, 2, 59))[0], at(2026, 12, 27, 2))
        summer, winter = (localtime.parts(alerts.occurrences(night, at(2026, m, 5, 12))[0]) for m in (7, 12))
        self.assertEqual((summer.hour, winter.hour, summer.utcoffset() == winter.utcoffset()), (23, 23, False))

    def test_weeks_and_months(self):
        a, b = summaries.bounds("week", localtime.moment(2027, 1, 1, 12))
        self.assertEqual((localtime.parts(a).strftime("%a %F"), localtime.parts(b).strftime("%a %F")), ("Mon 2026-12-28", "Mon 2027-01-04"))
        a, b = summaries.bounds("month", localtime.moment(2027, 1, 15), 1)
        self.assertEqual((localtime.parts(a).strftime("%F"), localtime.parts(b).strftime("%F")), ("2026-12-01", "2027-01-01"))
        a, b = summaries.bounds("month", localtime.moment(2027, 1, 15), 13)
        self.assertEqual(localtime.parts(a).strftime("%F"), "2025-12-01")


class Reports(Base):
    def fill(self, weeks=3):
        """History up to now: the internet is down for an hour on Wednesday of last week, and slower than before."""
        m, now = self.monitor(), time.time()
        s, (start, end) = m.store, summaries.bounds("week", now, 1)
        t, first = m.targets["internet"].id, start - (weeks - 1) * 7 * 86400
        steps = [("INSERT INTO span (target, planned, start, end) VALUES (?, 0, ?, ?)", (t, first, now))]
        for n in range(int((now - first) // 900)):
            at = int(first // 900 * 900) + n * 900
            ms = 80.0 if at >= start else 20.0
            steps.append(("INSERT INTO slot VALUES (?, ?, 15, 0, 15, ?, ?, ?, 15, 0, 15, 15)", (t, at, ms * 15, ms, ms)))
        wednesday = localtime.moment(*localtime.parts(start + 2 * 86400 + 3600).timetuple()[:3], 14)
        steps.append(("INSERT INTO incident (target, kind, start, end, seen, detail) VALUES (?, 'down', ?, ?, ?, 'no answer from 192.0.2.1')", (t, wednesday, wednesday + 3600, wednesday + 3600)))
        s.write(*steps)
        return m, now, start, end

    def test_weekly_report(self):
        m, now, start, end = self.fill()
        self.set(alert_weekly=True)
        m.alerts.save({"email": {"on": True, "host": "localhost", "port": 25, "security": "none", "sender": "a@example.com", "to": ["b@example.com"]}})
        for _ in range(3):
            summaries.make_due(m.store, m.alerts, now)                                     # asked every hour, made once
        keys = [r["id"] for r in m.store.all("SELECT id FROM report")]
        self.assertEqual(len([k for k in keys if k.startswith("week")]), 1)
        sent = m.store.all("SELECT * FROM message")
        self.assertEqual(len(sent), 1 if now - end < 3 * 86400 else 0)
        d = summaries.load(m.store, summaries.name_of("week", start), now)
        t = d["targets"][0]
        self.assertEqual((t["name"], t["outages"], t["down_seconds"], t["longest"], len(t["days"])), ("Internet", 1, 3600, 3600, 7))
        self.assertAlmostEqual(t["uptime"], 100 * (1 - 1 / 168.0), 1)
        self.assertEqual([c[0] == 100 for c in t["days"]], [True, True, False, True, True, True, True])
        r = summaries.render(d)
        text, page = reports.as_text(r), reports.as_html(r)
        for part in ("Weekly network health report", "The internet connection was missing the longest: 1 h in 1 interruption.", "less than in the week before", "80 ms after 20 ms", "Internet: interruptions on Wed"):
            self.assertIn(part, text)
        self.assertNotIn("192.0.2.1", text + page)
        self.assertEqual(page.count("<rect"), 7)
        self.assertNotRegex(page, r"\sstyle=|https?://(?!www\.w3\.org)")
        m.store.clean_up(now, 7, 200, 24)                                                  # the report outlives the history
        self.assertEqual(summaries.load(m.store, summaries.name_of("week", start), now)["targets"], d["targets"])

    def test_the_current_period_and_the_list(self):
        m, now, start, end = self.fill()
        summaries.make_due(m.store, m.alerts, now)
        self.assertEqual([x["id"] for x in summaries.listing(m.store, now)][:2], ["week-now", "month-now"])
        self.assertIn("not over yet", reports.as_text(summaries.render(summaries.load(m.store, "month-now", now), False)))
        for bad in ("week-2001-01-01", "year-now", "x", "../x"):
            with self.assertRaises(core.UserError):
                summaries.load(m.store, bad, now)

    def test_nothing_recorded_nothing_reported(self):
        m = self.monitor()
        summaries.make_due(m.store, m.alerts, time.time())
        self.assertEqual((m.store.all("SELECT * FROM report"), summaries.listing(m.store, time.time())), ([], []))

    def test_never_perfect_when_something_was_missing(self):
        self.assertEqual([summaries.percent(x) for x in (100, 99.999, 99.95, 99.0, 50.123, None)], ["100%", "99.999%", "99.95%", "99%", "50.12%", "not watched"])
        self.assertEqual(monitoring.availability([(0, 90 * 86400)], [(5, 6)])[0], 99.999)

    def test_command(self):
        import io
        from netmedic import cli
        self.fill()
        for argv, code, find in ((["history", "--period", "30d"], 0, "Internet"), (["history", "--report", "week", "--back", "1"], 0, "Day by day".upper())):
            text, got, _ = cli.run_command(argv + ["--data", self.dir])
            self.assertEqual(got, code, text)
            self.assertIn(find, text)
        with mock.patch.object(sys, "stderr", io.StringIO()) as err:
            self.assertEqual(cli.main(["history", "--data", self.dir + "/none"]), 2)
        self.assertIn("no monitoring history", err.getvalue())


def snap(**more):
    base = {"version": 1, "taken": "2026-12-01 10:00:00", "host": "h", "root": True, "interface": {"eth0": {"up": True, "carrier": True, "mtu": 1500, "mac": "02:00:00:00:00:01", "speed": 1000, "duplex": "full", "member of": None}},
            "address": {"eth0 192.168.1.5/24": "present"}, "route": {"default metric 0 table main": "unicast via 192.168.1.1 dev eth0", "192.168.1.0/24 metric 0 table main": "unicast via None dev eth0"}, "rule": {},
            "gateway MAC": {"192.168.1.1": "02:00:00:00:00:fe"}, "nameserver": {"192.168.1.1": "resolv.conf"}, "search domain": {}, "listening": {"tcp 0.0.0.0 port 80": "nginx"}, "sysctl": {}, "hosts file": {}, "firewall": {"nftables": "aa"}}
    return dict(base, **more)


class Changes(Base):
    def test_in_plain_words(self):
        from netmedic.cmd_history import compare
        eth = snap()["interface"]["eth0"]
        table = [({"interface": {"eth0": dict(eth, carrier=False, speed=None)}}, "problem", "eth0 has no connection any more"), ({"interface": {"eth0": dict(eth, speed=100)}}, "attention", "eth0 has become slower: 100 instead of 1000 Mbit/s"),
                 ({"interface": {}}, "problem", "The network connection eth0 is gone"), ({"interface": {"eth0": dict(eth, duplex="half")}}, "attention", "eth0 can no longer send and receive"), ({"address": {"eth0 192.168.1.9/24": "present"}}, "attention", "The network address of eth0 changed"),
                 ({"address": {}}, "problem", "eth0 lost a network address"), ({"route": {"192.168.1.0/24 metric 0 table main": "unicast via None dev eth0"}}, "problem", "The way to the internet is gone"),
                 ({"route": dict(snap()["route"], **{"default metric 0 table main": "unicast via 192.168.1.2 dev eth0"})}, "attention", "Traffic leaves through another router"), ({"gateway MAC": {"192.168.1.1": "02:00:00:00:00:99"}}, "attention", "Another device answers as the router"),
                 ({"nameserver": {"8.8.8.8": "resolv.conf"}}, "attention", "Names are looked up by other servers"), ({"listening": {}}, "attention", "A program on this server no longer accepts connections"),
                 ({"listening": dict(snap()["listening"], **{"tcp 0.0.0.0 port 81": "x", "tcp 0.0.0.0 port 82": "y"})}, "info", "2 programs on this server accept connections"), ({"firewall": {"nftables": "bb"}}, "attention", "The firewall rules are different"),
                 ({"hosts file": {"10.0.0.1 intranet": "present"}}, "attention", "The local list of names was changed"), ({"interface": dict(snap()["interface"], veth1a2b=eth)}, "info", "Networks of containers")]
        for new, severity, title in table:
            got = baselines.explain(compare(snap(), snap(**new)))
            self.assertEqual((len(got), got[0]["severity"]), (1, severity), (title, got))
            self.assertTrue(got[0]["title"].startswith(title), got[0]["title"])
            self.assertTrue(got[0]["text"])
            self.assertNotRegex(got[0]["title"] + got[0]["text"], r"\d+\.\d+\.\d+\.\d+|02:00")     # addresses only in the detail
        self.assertEqual(baselines.explain(compare(snap(), snap())), [])

    def test_ipv6_privacy_addresses_are_normal(self):
        from netmedic.cmd_history import compare
        a, b = ({"eth0 2001:db8:1::%s/64" % x: "present"} for x in ("aaaa", "bbbb"))
        self.assertEqual([c["severity"] for c in baselines.explain(compare(snap(address=a), snap(address=b)))], ["info"])
        c = {"eth0 2001:db8:2::cccc/64": "present"}
        self.assertEqual([c["severity"] for c in baselines.explain(compare(snap(address=a), snap(address=c)))], ["attention"])

    def test_against_the_last_healthy_one(self):
        fine = {"parts": {"gateway": dict(GOOD, ms=1.0), "internet": dict(GOOD), "dns": dict(GOOD, loss=None)}, "services": {"0123456789ab": dict(GOOD, name="Ledger")}}
        b, state = baselines.Baselines(self.dir), {"measured": fine, "config": snap()}
        patches = [mock.patch.object(baselines, "measure", lambda _: state["measured"]), mock.patch.object(baselines.cmd_history, "take_snapshot", lambda: state["config"])]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        with self.assertRaisesRegex(core.UserError, "no known good baseline"):
            b.changes()
        good, _ = b.save("  Before the move ", "Ada")
        same = b.changes()
        self.assertEqual((same["status"], same["headline"], same["changes"], same["baseline"]["name"]), ("healthy", "Nothing has changed", [], "Before the move"))
        broken = {"parts": dict(fine["parts"], internet=dict(BAD), gateway=dict(GOOD, ms=80.0)), "services": {"0123456789ab": dict(BAD, name="Ledger")}}
        state.update(measured=broken, config=snap(nameserver={"9.9.9.9": "resolv.conf"}))
        self.assertEqual(b.save("Bad", "Ada"), (None, ["The internet cannot be reached", "Ledger does not answer"]))
        time.sleep(0.01)
        bad, _ = b.save("Bad", "Ada", anyway=True)
        self.assertEqual((b.latest()["id"], bad["healthy"]), (good["id"], False))             # a broken network is never "known good"
        d = b.changes()
        self.assertEqual([c["title"] for c in d["changes"]], ["The internet cannot be reached", "Ledger no longer answers", "Names are looked up by other servers", "The router answers more slowly"])
        self.assertEqual((d["status"], d["headline"], d["working"]), ("problem", "4 important changes", False))
        self.assertEqual(b.changes(bad["id"])["changes"], [])                              # compared with the broken state itself
        self.assertIn("outside this server", b.changes(bad["id"])["text"])
        self.assertEqual(os.stat("%s/baselines/%s.json" % (self.dir, good["id"])).st_mode & 0o77, 0)
        with open("%s/baselines/%s.json" % (self.dir, bad["id"]), "w") as f:
            f.write("{")
        self.assertEqual([x["id"] for x in b.list()], [good["id"]])
        b.delete(good["id"])
        for key in (good["id"], "../../x", "zz"):
            with self.assertRaises(core.UserError):
                b.delete(key)


class Settings(Base):
    def test_a_version_without_monitoring_can_read_the_settings(self):
        """Going back to 1.3.0: it leaves out what it does not know and keeps the rest."""
        self.set(monitor=True, monitor_skip=["0123456789ab"], latency_warn_ms=300)
        with open(self.dir + "/settings.json") as f:
            stored = json.load(f)
        self.assertEqual((stored["monitor"], stored["latency_warn_ms"]), (True, 300))
        for bad in (["x"], "0123456789ab", [5]):
            with self.assertRaises(core.UserError):
                settings.validate({"monitor_skip": bad})

    def test_it_is_off_until_somebody_turns_it_on(self):
        self.assertIs(settings.DEFAULTS["monitor"], False)
        self.assertEqual((alerts.EMAIL["on"], alerts.WEBHOOK["on"]), (False, False))


if __name__ == "__main__":
    unittest.main()
