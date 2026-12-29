#!/usr/bin/env python3
"""Incidents, notifications, early warnings, devices, locations, backups and the calendar, without a network."""
import hashlib
import http.server
import io
import json
import os
import re
import shutil
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from netmedic import alerts, backup, daybook, devices, early, health, incidents, journal, localtime, monitoring, notices, profiles, reports, settings, sites, store, summaries, system, uptime, web, wizard
from netmedic.core import UserError  # noqa: E402
from test_monitor import BAD, GOOD, START, Base  # noqa: E402


def old_file(folder, start=START):
    """A history file as version 1.4.0 wrote it, with a router that failed and took the internet with it, and a slow period."""
    db = sqlite3.connect(os.path.join(folder, "monitor.db"))
    db.execute("PRAGMA auto_vacuum = INCREMENTAL")
    db.executescript("BEGIN;" + store.TABLES[0] + "PRAGMA user_version = 1; COMMIT;")
    db.executemany("INSERT INTO target (id, key, name, kind, icon, created) VALUES (?, ?, ?, ?, ?, ?)", [(1, "gateway", "Router", "gateway", "gateway", start), (2, "internet", "Internet", "internet", "internet", start)])
    db.executemany("INSERT INTO sample VALUES (?, ?, ?, ?, ?, ?)", [(t, start + n * 60, 1, 20.0, 0.0, 1.0) for t in (1, 2) for n in range(100)])
    db.executemany("INSERT INTO span (target, planned, start, end) VALUES (?, 0, ?, ?)", [(1, start, start + 6000), (2, start, start + 6000)])
    db.executemany("INSERT INTO incident (target, kind, start, end, seen, detail, cause, alerted, recovered) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", [
        (2, "down", start + 590, start + 1210, start + 1200, "no answer from 192.0.2.1", "gateway", None, None), (1, "down", start + 600, start + 1200, start + 1200, "192.0.2.254 does not answer", None, start + 700, start + 1300),
        (2, "slow", start + 3000, start + 3300, start + 3300, "900 ms on average", None, None, None), (2, "down", start + 5000, start + 5100, start + 5100, "no answer from 192.0.2.1", None, None, None)])
    db.execute("INSERT INTO report VALUES ('week-2027-01-11', 'week', 1, 2, 3, '{}')")
    db.commit()
    db.close()


class Upgrade(Base):
    def test_everything_of_an_older_version_is_kept(self):
        old_file(self.dir)
        s = store.Store(self.dir)
        self.addCleanup(s.close)
        self.assertEqual((s.one("PRAGMA user_version")["user_version"], s.note), (store.SCHEMA, None))
        self.assertEqual([s.one("SELECT count(*) AS n FROM " + t)["n"] for t in ("sample", "span", "incident", "target", "report")], [200, 2, 4, 2, 1])
        cases = s.all("SELECT root, start, end FROM cases ORDER BY start")
        self.assertEqual([(c["root"], c["start"] - START, c["end"] - START) for c in cases], [("gateway", 590, 1210), ("internet", 5000, 5100)])        # one cause, one incident
        self.assertEqual([p["name"] for p in s.parts(1)], ["Internet", "Router"])
        self.assertEqual(s.all("SELECT id FROM incident WHERE noticed IS NULL OR cleared IS NULL"), [])                                                 # nothing old appears as news
        copy = sqlite3.connect(os.path.join(self.dir, store.OLD_COPY))
        self.assertEqual((copy.execute("PRAGMA user_version").fetchone()[0], copy.execute("SELECT count(*) FROM sample").fetchone()[0]), (1, 200))
        copy.close()
        self.assertEqual(os.stat(os.path.join(self.dir, store.OLD_COPY)).st_mode & 0o777, 0o600)

    def test_an_upgrade_that_fails_changes_nothing(self):
        old_file(self.dir)
        with mock.patch.object(store.Store, "_old_incidents", side_effect=sqlite3.OperationalError("database or disk is full")), self.assertRaises(store.StoreError):
            store.Store(self.dir)
        db = sqlite3.connect(os.path.join(self.dir, "monitor.db"))
        self.assertEqual((db.execute("PRAGMA user_version").fetchone()[0], db.execute("SELECT count(*) FROM incident").fetchone()[0]), (1, 4))
        self.assertNotIn("cases", [r[0] for r in db.execute("SELECT name FROM sqlite_master")])
        db.close()
        s = store.Store(self.dir)                                                          # with room again, it works
        self.assertEqual(len(s.all("SELECT * FROM cases")), 2)
        s.close()

    def test_a_new_file_and_an_upgraded_one_are_the_same(self):
        old_file(self.dir)
        s = store.Store(self.dir)
        shape = lambda x: {t["name"]: [c["name"] for c in x.all("PRAGMA table_info(%s)" % t["name"])] for t in x.all("SELECT name FROM sqlite_master WHERE type = 'table'")}
        upgraded = shape(s)
        s.close()
        os.rename(os.path.join(self.dir, "monitor.db"), os.path.join(self.dir, "x"))
        s = store.Store(self.dir)
        self.assertEqual(shape(s), upgraded)
        s.close()

    def test_the_monitoring_goes_on_with_it(self):
        old_file(self.dir)
        m = self.monitor(START + 6060)
        self.feed(m, "internet", "++---", START + 6060)
        self.assertEqual(len(m.store.all("SELECT * FROM cases")), 3)
        row = next(t for t in m.view("24h", True, START + 6400)["targets"] if t["key"] == "internet")
        self.assertEqual(row["outages"], 3)


class Incidents(Base):
    config = {"monitor_parts": ["gateway", "internet", "dns"]}

    def cases(self, m):
        return [(c["root"], c["start"] - START, c["end"] and c["end"] - START, len(m.store.parts(c["id"]))) for c in m.store.all("SELECT * FROM cases ORDER BY id")]

    def look(self, m, now):
        """What a round of the monitoring decides, without starting tests."""
        for t in m.targets.values():
            if t.down:
                m.blame(t, t.down, settings.current())

    def test_what_belongs_together_is_one_incident(self):
        m = self.monitor()
        self.feed(m, "dns", "+---")                                                        # what depends on it fails first
        self.feed(m, "internet", "+---", START + 5)
        self.assertEqual(len(self.cases(m)), 2)
        incidents.change(m.store, 1, "Ann", {"note": "I am looking at it"}, START + 200)
        incidents.change(m.store, 1, "Ann", {"acknowledge": True}, START + 200)
        self.feed(m, "gateway", "+---", START + 10)
        self.look(m, START + 240)
        self.assertEqual(self.cases(m), [("gateway", 60, None, 3)])
        d = incidents.load(m.store, m.targets["gateway"].down["cid"], {0: None}, True, START + 240)
        self.assertEqual((d["title"], d["acked_by"], [n["text"] for n in d["note_list"]], [p["name"] for p in d["affected"]]), ("The router does not answer", "Ann", ["I am looking at it"], ["Name lookup (DNS)", "Internet", "Router"]))
        for n, key in enumerate(("gateway", "internet", "dns")):
            self.feed(m, key, "++", START + 300 + 60 * n)
        self.assertEqual(self.cases(m), [("gateway", 60, 420, 3)])                         # it is over when the last part works again

    def test_a_part_that_fails_again_soon_is_the_same_incident(self):
        m = self.monitor()
        self.feed(m, "internet", "+---++" "---++")
        self.assertEqual(self.cases(m), [("internet", 60, 540, 2)])
        self.feed(m, "internet", "+---++", START + 3600)
        self.assertEqual(len(self.cases(m)), 2)

    def test_a_single_failure_is_no_incident(self):
        m = self.monitor()
        self.feed(m, "internet", "+-+--+")
        self.assertEqual(self.cases(m), [])

    def test_acknowledge_note_and_solution(self):
        m = self.monitor()
        self.feed(m, "internet", "+---")
        do = lambda **r: incidents.change(m.store, 1, "Ann", r, START + 500)
        self.assertRaises(UserError, do, resolution="restarted it")                        # it is not over yet
        for bad in ({}, {"acknowledge": False}, {"note": ""}, {"note": 5}, {"note": "x" * 2001}, {"end": 5}, {"note": "a", "acknowledge": True}):
            self.assertRaises(UserError, do, **bad)
        self.assertRaises(UserError, incidents.change, m.store, 99, "Ann", {"note": "x"})
        do(note="called the provider, password=hunter22")
        self.feed(m, "internet", "++", START + 600)
        do(resolution="The provider replaced the modem")
        d = incidents.load(m.store, 1, {0: "Main office"}, True, START + 900)
        self.assertEqual((d["state"], d["resolved_by"], d["acked_by"], d["site_name"]), ("resolved", "Ann", "Ann", "Main office"))
        self.assertNotIn("hunter22", json.dumps(d))
        plain = json.dumps(incidents.load(m.store, 1, {0: None}, False, START + 900))
        for private in ("provider", "Ann", "192.0.2.1", "modem"):
            self.assertNotIn(private, plain)
        text = reports.as_text(incidents.report(d, True))
        for part in ("Incident report", "Main office", "The internet cannot be reached", "The provider replaced the modem", "called the provider", "Resolved", "9 min"):
            self.assertIn(part, text)
        self.assertIn("&lt;b&gt;", reports.as_html(incidents.report(dict(d, resolution="<b>"), True)))

    def test_search(self):
        self.set(monitor_parts=["gateway", "internet", "dns", "services"])
        profiles.save(self.dir, {"name": "Accounting 100%", "type": "tcp", "address": "192.0.2.40", "port": 5432})
        m = self.monitor()
        key = next(k for k in m.targets if k.startswith("service:"))
        self.feed(m, "internet", "+---++")
        self.feed(m, key, "+---++", START + 86400)
        self.feed(m, "internet", "+---", START + 2 * 86400)
        incidents.change(m.store, 1, "Ann", {"note": "the modem was hot"})
        now, names = START + 2 * 86400 + 300, {0: "Main office"}
        find = lambda text="", wanted="", technical=True, **more: [i["id"] for i in incidents.search(m.store, names, technical, text, wanted, now=now, **more)["incidents"]]
        self.assertEqual(find(), [3, 2, 1])
        self.assertEqual((find("accounting"), find("100%"), find("%"), find("modem"), find("modem hot"), find("modem cold")), ([2], [2], [2], [1], [1], []))
        self.assertEqual((find("modem", technical=False), find("192.0.2"), find("192.0.2", technical=False), find("#2"), find("main")), ([], [3, 2, 1], [], [2], [3, 2, 1]))
        self.assertEqual((find(wanted="open"), find(wanted="recovered"), find(days=1), find(part="internet"), find(site=5)), ([3], [2, 1], [3], [3, 1], []))
        self.assertEqual((find("' OR 1=1 --"), find("router"), find("internet")), ([], [], [3, 1]))
        self.assertRaises(UserError, find, wanted="x")

    def test_recurring_incidents_are_counted(self):
        m = self.monitor()
        for day in range(4):
            self.feed(m, "internet", "+---++", START + day * 86400)
        now = START + 4 * 86400
        self.assertEqual([(r["name"], r["n"]) for r in incidents.recurring(m.store, {0: None}, now)], [("Internet", 4)])
        d = incidents.load(m.store, 4, {0: None}, True, now)
        self.assertEqual((d["repeat"], [x["id"] for x in d["earlier"]]), (4, [3, 2, 1]))

    def test_maintenance_is_no_ordinary_incident(self):
        m = self.monitor()
        with mock.patch.object(m.alerts, "maintenance", return_value={"name": "x"}):
            self.feed(m, "internet", "+---++")
        c = incidents.search(m.store, {0: None}, True, now=START + 600)["incidents"][0]
        self.assertEqual((c["planned"], c["repeat"], incidents.search(m.store, {0: None}, True, wanted="new", now=START + 600)["total"]), (True, 0, 0))

    def test_incidents_outlive_the_history(self):
        m = self.monitor()
        self.feed(m, "internet", "+---++")
        m.store.clean_up(START + 100 * 86400, 90, 200, 24)
        self.assertEqual(m.store.all("SELECT * FROM incident"), [])
        d = incidents.load(m.store, 1, {0: None}, True, START + 100 * 86400)
        self.assertEqual([(p["name"], p["end"] - p["start"]) for p in d["affected"]], [("Internet", 180)])
        m.store.clean_up(START + 800 * 86400, 90, 200, 24)
        self.assertEqual(m.store.all("SELECT * FROM cases"), [])


class Merging(Base):
    config = {"alert_after": 0}

    def test_a_cause_that_came_much_later_is_none(self):
        m = self.monitor()
        self.feed(m, "internet", "++---")
        self.feed(m, "gateway", "++---", START + 5000)
        with mock.patch.object(monitoring.kernel, "route_get", return_value={"gateway": None}):
            m.alerts.tick(m, settings.current(), START + 5400)
        self.assertEqual([(i["key"], i["cause"]) for i in m.store.incidents(0, 9e9)], [("gateway", None), ("internet", None)])
        self.assertEqual(m.store.one("SELECT count(*) AS n FROM cases")["n"], 2)

    def test_the_notification_follows_when_incidents_merge(self):
        m = self.monitor()
        self.feed(m, "internet", "++---")
        self.feed(m, "gateway", "++---", START + 60)
        t, g = m.targets["internet"], m.targets["gateway"]
        notices.add(m.store, START, "outage", "problem", "x", link="#/incidents/%d" % t.down["cid"])
        incidents.join(m.store, t.down, g.down)
        self.assertEqual(m.store.one("SELECT link FROM notice WHERE title = 'x'")["link"], "#/incidents/%d" % g.down["cid"])
        self.assertEqual(m.store.one("SELECT count(*) AS n FROM cases")["n"], 1)


class Notices(Base):
    def tick(self, m, now):
        m.alerts.tick(m, settings.current(), now)

    def titles(self, m, **filters):
        return [(n["kind"], n["title"], n["count"]) for n in reversed(notices.search(m.store, "ann", True, {0: None}, **filters)["notices"])]

    def test_without_any_channel_everything_is_in_the_list(self):
        m = self.monitor()
        now = self.feed(m, "gateway", "+---")
        self.feed(m, "internet", "+---")
        self.tick(m, now)
        self.assertEqual(self.titles(m), [("outage", "The router does not answer", 1)])    # one entry for one cause
        n = notices.search(m.store, "ann", True, {0: None})["notices"][0]
        self.assertIn("Also affected: Internet.", n["body"])
        self.assertEqual((n["link"], n["severity"], n["detail"]), ("#/incidents/%d" % m.targets["gateway"].down["cid"], "problem", "no answer from 192.0.2.1"))
        self.tick(m, now + 60)
        now = self.feed(m, "gateway", "++", now)
        self.feed(m, "internet", "++", now)
        self.tick(m, now + 200)
        self.assertEqual(self.titles(m)[1:], [("recovered", "The router works again", 1)])
        self.tick(m, now + 300)
        self.assertEqual(len(self.titles(m)), 2)

    def test_the_same_again_is_counted(self):
        m = self.monitor()
        now = START
        for n in range(3):
            now = self.feed(m, "internet", "+---", now)
            self.tick(m, now)
            if n == 1:
                notices.mark(m.store, "ann", {"all": 99})
                self.assertEqual(notices.count(m.store, "ann", True), {"unread": 0, "problems": 0})
            now = self.feed(m, "internet", "++", now)
            self.tick(m, now)
        self.assertEqual(self.titles(m), [("outage", "The internet cannot be reached", 3), ("recovered", "The internet connection works again", 3)])
        self.assertEqual(notices.count(m.store, "ann", True), {"unread": 2, "problems": 1})
        now = self.feed(m, "internet", "+---", now + 7200)
        self.tick(m, now)
        self.assertEqual(len(self.titles(m)), 3)                                           # hours later it is a new entry

    def test_nothing_during_maintenance_and_nothing_twice_after_a_restart(self):
        m = self.monitor()
        with mock.patch.object(m.alerts, "maintenance", return_value={"name": "x"}):
            now = self.feed(m, "gateway", "+---++")
            self.tick(m, now)
        m.targets["gateway"].back = 0.0                                                    # that was long ago
        now = self.feed(m, "internet", "+---", now)
        self.tick(m, now)
        self.close(m)
        m = self.monitor(now + 60)
        self.feed(m, "internet", "-", now + 60)
        self.tick(m, now + 60)
        self.assertEqual(self.titles(m), [("outage", "The internet cannot be reached", 1)])

    def test_an_outage_that_is_over_before_its_cause_is_clear(self):
        m = self.monitor()
        now = self.feed(m, "internet", "+---")
        m.targets["gateway"].begun = START                                                 # the router was not tested since
        self.tick(m, now)
        self.assertEqual(self.titles(m), [])
        now = self.feed(m, "internet", "++", now)
        self.tick(m, now)
        self.assertEqual(self.titles(m), [("recovered", "The internet connection works again", 1)])

    def test_read_acknowledged_and_filtered(self):
        m = self.monitor()
        for n in range(5):
            notices.add(m.store, START + n * 3600, ("device", "backup", "system", "warning", "slow")[n], ("problem", "attention", "healthy")[n % 3], "Entry %d" % n, "text", "10.0.0.%d" % n, site=n % 2, device=7 if not n else None, technical=n < 3)
        find = lambda technical=True, **f: [n["title"][-1] for n in notices.search(m.store, "ann", technical, {0: "Here", 1: "Berlin"}, **f)["notices"]]
        self.assertEqual((find(), find(False), find(kind="backup"), find(severity="problem"), find(site=1), find(device=7), find(start=START + 7200, end=START + 3 * 3600)), (list("43210"), ["4", "3"], ["1"], ["3", "0"], ["3", "1"], ["0"], ["2"]))
        plain = json.dumps(notices.search(m.store, "bob", False, {0: None}))
        self.assertNotIn("10.0.0.", plain)
        self.assertEqual((notices.count(m.store, "ann", True), notices.count(m.store, "ann", False)), ({"unread": 5, "problems": 2}, {"unread": 2, "problems": 1}))
        notices.mark(m.store, "ann", {"ids": [1, 2]})
        self.assertEqual((find(unread=True), notices.count(m.store, "bob", True)["unread"]), (["4", "3", "2"], 5))                  # everybody has marks of their own
        notices.mark(m.store, "ann", {"ids": [1], "read": False})
        notices.acknowledge(m.store, "ann", 4, START)
        n = notices.search(m.store, "bob", True, {0: None})["notices"][1]
        self.assertEqual((n["acked_by"], n["read"], find(unread=True)), ("ann", False, ["4", "2", "0"]))
        for bad in ({}, {"ids": []}, {"ids": ["1"]}, {"ids": [True]}, {"all": "x"}, {"ids": [1], "all": 5}, {"ids": [1], "read": "no"}, {"x": 1}):
            self.assertRaises(UserError, notices.mark, m.store, "ann", bad)
        self.assertRaises(UserError, find, kind="x")

    def test_an_outage_is_acknowledged_in_both_places(self):
        m = self.monitor()
        self.tick(m, self.feed(m, "internet", "+---"))
        notices.acknowledge(m.store, "Ann", 1, START + 300)
        self.assertEqual(m.store.one("SELECT acked_by FROM cases")["acked_by"], "Ann")
        self.tick(m, self.feed(m, "gateway", "+---", START + 9000))
        incidents.change(m.store, 2, "Bob", {"acknowledge": True}, START + 9300)
        self.assertEqual(m.store.one("SELECT acked_by FROM notice WHERE id = 2")["acked_by"], "Bob")


class Quiet(Base):
    def at(self, text):
        d, t = text.split(" ")
        return localtime.moment(*([int(x) for x in d.split("-")] + [int(x) for x in t.split(":")]))

    def test_when_it_is_quiet(self):
        self.set(quiet=True, timezone="Europe/Berlin")
        until = lambda text: (lambda q: q and localtime.parts(q).strftime("%Y-%m-%d %H:%M"))(notices.quiet_until(settings.current(), self.at(text)))
        self.assertEqual((until("2026-12-22 21:59"), until("2026-12-22 22:00"), until("2026-12-23 06:59"), until("2026-12-23 07:00")), (None, "2026-12-23 07:00", "2026-12-23 07:00", None))
        self.set(quiet_weekend=True)                                                       # Friday the 25th to Monday the 28th
        self.assertEqual((until("2026-12-25 21:00"), until("2026-12-25 23:00"), until("2026-12-27 12:00")), (None, "2026-12-28 07:00", "2026-12-28 07:00"))
        self.set(quiet_from="12:00", quiet_to="13:30", quiet_weekend=False)
        self.assertEqual((until("2026-12-22 12:30"), until("2026-12-22 13:30")), ("2026-12-22 13:30", None))
        self.set(quiet=False)
        self.assertIsNone(until("2026-12-22 12:30"))
        self.assertRaises(UserError, self.set, quiet_from="25:00")

    def ready(self, **changes):
        self.set(**dict({"quiet": True, "timezone": "Europe/Berlin", "monitor_parts": ["internet"]}, **changes))
        m = self.monitor(self.at("2026-12-22 21:00"))
        m.alerts.webhook = dict(m.alerts.webhook, on=True, url="http://127.0.0.1:9/")
        self.sent = lambda: [(x["kind"], x["title"][10:]) for x in m.store.all("SELECT kind, title FROM message ORDER BY id")]
        self.round = lambda now: [m.alerts.tick(m, settings.current(), now + n) for n in (0, 20)]
        return m

    def test_messages_wait_but_the_list_does_not(self):
        m, night = self.ready(), self.at("2026-12-22 23:00")
        now = self.feed(m, "internet", "+---", night)
        self.round(now)
        self.assertEqual((self.sent(), notices.count(m.store, "ann", True)["unread"]), ([], 1))
        self.round(self.at("2026-12-23 07:00"))                                            # still down in the morning
        self.assertEqual(self.sent(), [("problem", "The internet cannot be reached")])

    def test_what_is_over_by_the_morning_sends_nothing(self):
        m, night = self.ready(), self.at("2026-12-22 23:00")
        self.round(self.feed(m, "internet", "+---++", night))
        self.round(self.at("2026-12-23 07:01"))
        self.assertEqual(self.sent(), [])

    def test_a_recovery_in_the_night_is_told_in_the_morning(self):
        m = self.ready()
        self.round(self.feed(m, "internet", "+---", self.at("2026-12-22 21:30")))
        self.round(self.feed(m, "internet", "++", self.at("2026-12-22 23:00")))
        self.assertEqual([k for k, _ in self.sent()], ["problem"])
        self.round(self.at("2026-12-23 07:00"))
        self.assertEqual([k for k, _ in self.sent()], ["problem", "recovered"])

    def test_outages_may_pass_if_somebody_wants_that(self):
        m, night = self.ready(quiet_urgent=True), self.at("2026-12-22 23:00")
        self.round(self.feed(m, "internet", "+---", night))
        self.assertEqual(self.sent(), [("problem", "The internet cannot be reached")])


class Digest(Base):
    config = {"timezone": "Europe/Berlin", "monitor_parts": ["internet"], "digest_daily": True, "digest_weekly": True, "digest_time": "08:00"}
    at = Quiet.at

    def test_once_a_day_and_once_a_week(self):
        monday = self.at("2026-12-21 07:00")
        m = self.monitor(monday - 86400)
        m.alerts.webhook = dict(m.alerts.webhook, on=True, url="http://127.0.0.1:9/")
        make = lambda now: notices.digest(m, m.alerts, settings.current(), now)
        got = lambda: [(n["title"], n["severity"]) for n in m.store.all("SELECT * FROM notice WHERE kind = 'report' ORDER BY id")]
        make(monday)
        self.assertEqual(got(), [])                                                        # nobody has watched yet
        self.feed(m, "internet", "+" * 20 + "---++", monday - 3600)
        make(monday + 1800)
        make(monday + 3600 + 5)
        self.assertEqual(got(), [("Daily summary: 1 incident in 24 hours", "attention"), ("Weekly summary: 1 incident in 7 days", "attention")])
        make(monday + 7200)
        self.assertEqual((len(got()), len(m.store.all("SELECT * FROM message"))), (2, 2))
        body = m.store.one("SELECT body FROM notice WHERE kind = 'report'")["body"]
        for part in ("The internet cannot be reached: from 2026-12-21 06:20:00", "- Internet: 87.5%, down for 3 min"):
            self.assertIn(part, body)
        self.feed(m, "internet", "++++", monday + 86400)
        make(monday + 86400 + 3700)
        self.assertEqual(got()[2:], [("Daily summary: no interruption in 24 hours", "healthy")])

    def test_off_means_off(self):
        self.set(digest_daily=False, digest_weekly=False)
        m = self.monitor()
        notices.digest(m, m.alerts, settings.current(), self.feed(m, "internet", "+" * 20))
        self.assertEqual(m.store.all("SELECT * FROM notice"), [])


class Early(Base):
    config = {"monitor_parts": ["gateway", "internet", "dns"], "timezone": "Europe/Berlin"}
    NOW = 1800442800.0                                                                     # 20 January 2027, 12:00 in Berlin

    def days(self, m, key, values, field="ms", now=NOW):
        """One value for each day up to yesterday, as quarter-hour values."""
        t, first = m.targets[key].id, now // 86400 * 86400 - 3600 - len(values) * 86400
        steps = []
        for n, v in enumerate(values):
            ms, loss = (v, 0.0) if field == "ms" else (20.0, v)
            steps += [("INSERT OR REPLACE INTO slot VALUES (?, ?, 15, 0, 15, ?, 1, 99, 15, ?, 0, 0)", (t, first + n * 86400 + q * 900, ms * 15, loss * 15)) for q in range(96)] if v is not None else []
        m.store.write(*steps)

    def found(self, m, **changes):
        return early.trends(m.store, self.NOW, dict(settings.current(), **changes))

    def test_what_a_trend_is(self):
        rise = lambda v, least=8, ratio=1.3: early.rising(list(enumerate(v)), least, ratio)
        slow = [20, 21, 20, 23, 24, 26, 27, 29, 30, 33, 34, 36]
        r = rise(slow)
        self.assertEqual((r["step"], r["days"], round(r["from"]), round(r["to"])), (False, 12, 21, 33))
        self.assertTrue(rise([20] * 6 + [35] * 6)["step"])                                 # another route: it rose once and stayed
        for nothing in ([20] * 12, [20] * 11 + [90], [90] + [20] * 11, slow[::-1], slow[:6], [20, 40] * 6, [20, 21, 22, 23, 24, 25, 26]):
            self.assertIsNone(rise(nothing), nothing)

    def test_an_estimate_only_if_it_is_honest(self):
        rise = lambda v: early.rising(list(enumerate(v)), 8, 1.3)
        slow = rise([20 + 2 * n for n in range(12)])
        self.assertAlmostEqual(early.estimate(slow, 60), (60 - slow["to"]) / 2)
        for r, limit in ((slow, 5000), (slow, 30), (slow, None), (rise([20] * 6 + [35] * 6), 60), (rise([20, 25, 30, 35, 40, 45, 50]), 60), (None, 60)):
            self.assertIsNone(early.estimate(r, limit))

    def test_trends_from_the_history(self):
        m = self.monitor(self.NOW - 20 * 86400)
        self.days(m, "internet", [20 + 6 * n for n in range(13)])
        self.days(m, "gateway", [0.5] * 13)
        self.days(m, "dns", [10, 10, 11, 10, 60, 61, 60, 62, 61, 60])
        w = self.found(m)
        self.assertEqual(sorted(w), ["ms:dns", "ms:internet"])
        i = w["ms:internet"]
        self.assertEqual((i["title"], i["basis"]), ("The delay to the internet is growing", "trend"))
        self.assertIn("29 ms on average at first and is 83 ms now", i["text"])
        self.assertRegex(i["forecast"], r"^If it goes on like this, it reaches the limit of 200 ms in about \d+ (days|weeks)\.$")
        self.assertNotIn("goes on", i["text"])                                             # the estimate is never part of what was observed
        self.assertEqual((w["ms:dns"]["title"], w["ms:dns"]["forecast"]), ("The time for name lookup has gone up", None))

    def test_without_a_chosen_time_zone(self):
        """A new installation follows the clock of the server. Nothing may stop because of that."""
        self.set(timezone="")
        m = self.monitor(self.NOW - 20 * 86400)
        self.days(m, "internet", [20 + 6 * n for n in range(13)])
        m.early._history(settings.current(), self.NOW)
        self.assertEqual([w["key"] for w in m.store.all("SELECT key FROM warning WHERE ended IS NULL")], ["ms:internet"])
        self.assertEqual(localtime.offset(self.NOW), localtime.parts(self.NOW).astimezone().utcoffset().total_seconds())

    def test_loss_and_days_that_were_hardly_watched(self):
        m = self.monitor(self.NOW - 20 * 86400)
        self.days(m, "internet", [0, 0, 0, 0.1, 0.2, 0.4, 0.6, 0.9, 1.2, 1.4], "loss")
        self.assertEqual([x["title"] for x in self.found(m).values()], ["More data is lost on the way to the internet"])
        m.store.write(("DELETE FROM slot WHERE start % 86400 > 30000", ()))
        self.assertEqual(self.found(m), {})

    def test_interruptions_that_come_back(self):
        m = self.monitor(self.NOW - 8 * 86400)
        night = localtime.moment(2027, 1, 15, 2, 30)
        for n in range(2):
            self.feed(m, "internet", "+---++", night + n * 86400)
        self.assertEqual(early.recurring(m.store, self.NOW), {})
        self.feed(m, "internet", "+---++", night + 2 * 86400 + 3000)
        w = early.recurring(m.store, self.NOW)["recurring:internet"]
        self.assertEqual(w["title"], "The internet connection was interrupted 3 times in 7 days")
        self.assertIn("between 02:00 and 05:00", w["text"])
        m.store.write(("UPDATE incident SET cause = 'gateway'", ()))
        self.assertEqual(early.recurring(m.store, self.NOW), {})
        self.assertIsNone(early.hours_of([night, night + 60, night + 120]))                # three times in one night is no habit

    def certificate(self, m, days, name="Website"):
        m.store.write(("INSERT OR REPLACE INTO certificate VALUES ('service:x', ?, ?, 'Test CA', ?, NULL)", (name, self.NOW + days * 86400, self.NOW)))
        return early.certificates(m.store, self.NOW, settings.current()).get("certificate:service:x")

    def test_certificates_at_each_step(self):
        m = self.monitor()
        self.assertIsNone(self.certificate(m, 31))
        steps = [(29.5, 1, "attention", "expires in 29 days"), (14, 2, "attention", "expires in 14 days"), (6.9, 3, "attention", "expires in 6 days"), (2.5, 4, "problem", "expires in 2 days"), (1, 5, "problem", "expires in 1 day"), (0.3, 5, "problem", "expires today"), (-2, 6, "problem", "has expired")]
        for days, level, severity, text in steps:
            w = self.certificate(m, days)
            self.assertEqual((w["level"], w["severity"], w["title"], w["basis"]), (level, severity, "The certificate of Website " + text, "read"))
        self.set(cert_days=["7", "1"])
        self.assertIsNone(self.certificate(m, 10))
        self.assertEqual(self.certificate(m, 5)["level"], 1)
        self.set(cert_days=[])
        self.assertIsNone(self.certificate(m, -5))
        self.assertRaises(UserError, self.set, cert_days=["5"])

    def put(self, m, found, now, **more):
        m.early.put(("certificate:", "x:"), found, settings.current(), now, **more)

    def test_from_the_first_warning_to_the_end(self):
        self.set(alert_warnings=True)
        m = self.monitor()
        m.alerts.webhook = dict(m.alerts.webhook, on=True, url="http://127.0.0.1:9/")
        count = lambda: tuple(m.store.one("SELECT count(*) AS n FROM " + t)["n"] for t in ("warning", "notice", "message"))
        self.put(m, {"certificate:service:x": self.certificate(m, 20)}, START)
        self.put(m, {"certificate:service:x": self.certificate(m, 19)}, START + 86400)
        self.assertEqual(count(), (1, 1, 1))                                               # said once, not every day
        early.dismiss(m.store, 1, "Ann", True, START + 86400)
        self.assertEqual(early.view(m, True, START + 86400)["warnings"][0]["dismissed_by"], "Ann")
        self.put(m, {"certificate:service:x": self.certificate(m, 6)}, START + 5 * 86400)
        self.assertEqual((count(), early.view(m, True, START)["warnings"][0]["dismissed"]), ((1, 2, 2), None))         # the next step is news again
        self.put(m, {}, START + 6 * 86400)
        w = early.view(m, True, START + 6 * 86400)["warnings"][0]
        self.assertEqual((w["ended"], w["title"]), (START + 6 * 86400, "The certificate of Website expires in 6 days"))
        body = m.store.one("SELECT body FROM message")["body"]
        self.assertIn("expires in 20 days", body)

    def test_a_saved_speed_test_is_still_on_after_a_restart(self):
        self.set(speed_on=True, speed_url="http://192.0.2.1/big")
        settings._cache = (None, None, None)
        self.assertTrue(settings.current()["speed_on"])

    def test_patience(self):
        m, w = self.monitor(), {"kind": "trends", "severity": "attention", "basis": "trend", "title": "It grows", "text": "From 1 to 5.", "forecast": "Soon 9."}
        self.put(m, {"x:a": w}, START)
        self.put(m, {}, START + 3600, patience=7200)
        self.assertIsNone(m.store.one("SELECT ended FROM warning")["ended"])
        self.put(m, {}, START + 7200, patience=7200)
        self.assertEqual(m.store.one("SELECT ended FROM warning")["ended"], START + 7200)
        self.assertEqual(m.store.one("SELECT body FROM notice")["body"], "From 1 to 5. Estimate: Soon 9.")

    def test_cables(self):
        m, last, rates = self.monitor(), {}, {"speed": 1000, "errors": 0, "carrier": True}
        nic = lambda name: {"speed": rates["speed"], "duplex": "full"}
        link = lambda: [{"name": n, "kind": k, "loopback": n == "lo", "hwtype": 1, "carrier": rates["carrier"], "stats": {"rx_errors": rates["errors"], "rx_packets": 1000 * rates["now"]}} for n, k in (("lo", None), ("eth0", None), ("veth1", "veth"))]

        def look(hour, **changes):
            rates.update(changes, now=hour)
            with mock.patch.object(early.kernel, "links", link), mock.patch.object(early.kernel, "nic_details", nic):
                return early.links(m.store, START + hour * 3600, last)
        for hour in range(6):
            self.assertEqual(look(hour), {})
        w = look(6, speed=100)
        self.assertEqual((sorted(w), w["link:eth0"]["title"]), (["link:eth0"], "The network connection eth0 has become slower"))
        self.assertIn("100 Mbit/s now. Before, it was 1000 Mbit/s", w["link:eth0"]["text"])
        self.assertEqual(look(7, carrier=False), {})                                        # no cable: that is an outage, not a slow cable
        self.assertEqual(look(8, carrier=True, speed=1000), {})
        for hour in range(9, 11):
            self.assertEqual(look(hour, errors=rates["errors"] + 50), {})
        self.assertIn("in each of the last three hours, 150", look(11, errors=150)["errors:eth0"]["text"])
        self.assertEqual(look(12, errors=0), {})                                            # a restart: the counters began anew
        self.assertEqual({r["iface"] for r in m.store.all("SELECT * FROM port")}, {"eth0"})

    def test_speed(self):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                n = {"/big": 5000000, "/small": 100}.get(self.path, 0)
                self.send_response(200 if n else 302)
                self.send_header("Content-Length", str(n))
                self.end_headers()
                self.wfile.write(b"x" * n)

            def log_message(self, *a):
                pass
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.handle_error = lambda *a: None                                              # the client stops when it has enough
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = "http://127.0.0.1:%d" % server.server_port
        r = early.download(base + "/big", 5, 3000000)
        self.assertTrue(3000000 <= r["bytes"] < 3100000 and r["mbit"] > 10, r)              # not more than allowed
        for bad, words in (("/small", "too small"), ("/moved", "status 302; enter the address that it leads to")):
            with self.assertRaises(UserError) as e:
                early.download(base + bad, 5, 3000000)
            self.assertIn(words, str(e.exception))
        self.assertRaises(UserError, self.set, speed_on=True)
        self.set(speed_on=True, speed_url=base + "/big", speed_mb=2)
        m = self.monitor()
        m.early._speed(settings.current(), START)
        self.assertEqual(len(m.store.all("SELECT * FROM speed WHERE mbit > 0")), 1)
        m.store.write(("DELETE FROM speed", ()), *[("INSERT INTO speed VALUES (?, ?, 5, 1, NULL)", (START + n, v)) for n, v in enumerate([90, 95, 100, 92, 30, 40])])
        self.assertIn("reached 30 and 40 Mbit/s. Usual are 95", early.slower_line(m.store)["text"])
        m.store.write(("INSERT INTO speed VALUES (?, 91, 5, 1, NULL)", (START + 9,)))
        self.assertIsNone(early.slower_line(m.store))

    def test_who_sees_what_and_turning_it_off(self):
        m = self.monitor()
        self.put(m, {"x:l": {"kind": "links", "severity": "attention", "basis": "read", "title": "eth0 is slower", "text": "."}, "certificate:c": self.certificate(m, 5)}, START)
        self.assertEqual((len(early.view(m, True, START)["warnings"]), len(early.view(m, False, START)["warnings"])), (2, 1))
        self.assertNotIn("Test CA", json.dumps(early.view(m, False, START)))
        self.assertEqual(notices.count(m.store, "bob", False)["unread"], 1)
        m.early.tick(settings.current(), START + 5)
        self.assertEqual(sorted(m.early.due), ["baseline", "certificates", "history", "links"])                                                      # no speed test unless somebody wants it
        self.set(early=False)
        m.early.tick(settings.current(), START + 10)
        self.assertEqual(m.store.all("SELECT * FROM warning WHERE ended IS NULL"), [])

    def test_all_jobs_run(self):
        m = self.monitor()
        profiles.save(self.dir, {"name": "Shop", "type": "website", "address": "https://shop.example.com/"})
        with mock.patch.object(early.probe, "lookup", return_value="192.0.2.9"), mock.patch.object(early, "tls_inspect", return_value={"not_after": "Jan 25 12:00:00 2027 GMT", "issuer": "Test CA"}):
            m.early._certificates(settings.current(), self.NOW)
        self.assertEqual([(w["title"], w["severity"]) for w in m.store.all("SELECT * FROM warning")], [("The certificate of Shop expires in 5 days", "attention")])                              # 25 January, 12:00 GMT
        with mock.patch.object(early.probe, "lookup", side_effect=UserError("not found")):
            m.early._certificates(settings.current(), self.NOW + 60)
        c = m.store.one("SELECT * FROM certificate")
        self.assertEqual((c["error"], c["expires"] > self.NOW), ("not found", True))        # the date stays known
        with mock.patch.object(early.time, "time", return_value=self.NOW + 90):             # not the real clock, which passes NOW one day
            for name in ("links", "history", "baseline"):
                m.early._run(name, settings.current())
        self.assertEqual([e for e in journal.entries() if e["source"] == "early warnings"], [])
        profiles.delete(self.dir, next(iter(profiles.load(self.dir))))
        m.early._certificates(settings.current(), self.NOW + 120)
        self.assertEqual((m.store.all("SELECT * FROM certificate"), m.store.all("SELECT * FROM warning WHERE ended IS NULL")), ([], []))


class Devices(Base):
    config = {"monitor_parts": ["gateway", "internet", "devices"], "timezone": "Europe/Berlin"}
    MONDAY = 1800255600.0                                                                  # 18 January 2027, 08:00 in Berlin

    def add(self, m, **data):
        key = devices.save(m.store, dict({"name": "Printer", "address": "192.0.2.50"}, **data), now=START)
        m.sync(settings.current(), START)
        return key

    def answer(self, there, **more):
        return dict({"ok": there, "words": "x", "ms": 2.0 if there else None, "loss": 0.0 if there else 100.0, "jitter": 0.1 if there else None, "ip": "192.0.2.50", "skip": False, "rest": False, "early": False}, **more)

    def test_what_is_accepted(self):
        good = devices.clean({"name": " Printer ", "mac": "00-1A-2B-3C-4D-5E", "address": "Printer.example.com", "notes": "password=hunter2\nthird floor", "schedule": {"days": [4, 0, 0], "from": "8:00", "to": "18:30"}})
        self.assertEqual((good["name"], good["mac"], good["address"], good["category"], good["tell"]), ("Printer", "00:1a:2b:3c:4d:5e", "printer.example.com", "other", 1))
        self.assertEqual(good["schedule"], {"days": [0, 4], "from": "08:00", "to": "18:30", "strict": False})
        self.assertNotIn("hunter2", good["notes"])
        for bad in ({}, {"name": ""}, {"name": "x" * 61}, {"name": "a\nb"}, {"name": "x", "id": 3}, {"name": "x", "category": "spaceship"}, {"name": "x", "mac": "00:1a"}, {"name": "x", "mac": "ff:ff:ff:ff:ff:ff"}, {"name": "x", "address": "a b"}, {"name": "x", "important": "yes"},
                    {"name": "x", "important": True}, {"name": "x", "schedule": {"days": [], "from": "08:00", "to": "09:00"}}, {"name": "x", "schedule": {"days": [1], "from": "08:00", "to": "08:00"}}, {"name": "x", "schedule": {"days": [7], "from": "08:00", "to": "09:00"}},
                    {"name": "x", "schedule": {"days": [1], "from": "25:00", "to": "09:00"}}, {"name": "x", "schedule": {"days": [True], "from": "08:00", "to": "09:00"}}, "x", None):
            self.assertRaises(UserError, devices.clean, bad)

    def test_an_important_device_is_watched(self):
        m = self.monitor()
        key = self.add(m, important=True)
        self.assertIn("device:%d" % key, m.targets)
        end = self.feed(m, "device:%d" % key, [self.answer(x == "+") for x in "++----++"])
        case = m.store.one("SELECT * FROM cases")
        self.assertEqual((case["root"], case["name"], case["part"], case["end"] - START), ("device:%d" % key, "Printer", "device", 360))
        d = m.store.one("SELECT * FROM device")
        self.assertEqual((d["first"], d["last"], d["ip"]), (START, end - 60, "192.0.2.50"))
        self.assertEqual(devices.load(m, key, settings.current(), end)["incidents"][0]["id"], case["id"])
        devices.save(m.store, {"name": "Printer", "address": "192.0.2.50"}, key)           # not important any more
        m.sync(settings.current(), end)
        self.assertNotIn("device:%d" % key, m.targets)

    def test_off_as_expected_is_no_outage(self):
        plan = {"days": [0, 1, 2, 3, 4], "from": "08:00", "to": "18:00"}
        self.assertEqual([devices.expected(plan, self.MONDAY + h * 3600) for h in (-1, 0, 9.9, 10, 24 * 5)], [False, True, True, False, False])
        night = {"days": [0], "from": "22:00", "to": "06:00"}
        self.assertEqual([devices.expected(night, self.MONDAY + h * 3600) for h in (-3, 13, 14, 21, 22, 38)], [False, False, True, True, False, False])      # Monday 22:00 to Tuesday 06:00
        m = self.monitor()
        key = self.add(m, important=True, schedule=plan)
        self.feed(m, "device:%d" % key, [self.answer(False)] * 4 + [self.answer(False, skip=True, rest=True)] * 3)
        i = m.store.one("SELECT * FROM incident")
        self.assertEqual((i["cut"], i["end"] - START, m.targets["device:%d" % key].state()), (1, 240, "untested"))
        d = m.store.one("SELECT * FROM device")
        with mock.patch.object(devices, "look", return_value=(False, "gone", None, None)):
            with mock.patch.object(devices.time, "time", return_value=self.MONDAY + 20 * 3600):
                self.assertEqual([devices.check(d)[k] for k in ("skip", "rest")], [True, True])
            with mock.patch.object(devices.time, "time", return_value=self.MONDAY + 2 * 3600):
                self.assertEqual([devices.check(d)[k] for k in ("ok", "skip", "rest")], [False, False, False])
        self.assertEqual(devices.show(d, m, settings.current(), self.MONDAY + 20 * 3600)["status"], "resting")

    def test_on_although_it_should_be_off(self):
        m = self.monitor()
        key = self.add(m, important=True, schedule={"days": [0], "from": "08:00", "to": "18:00", "strict": True})
        self.feed(m, "device:%d" % key, [self.answer(True, early=True)] * 5)
        rows = m.store.all("SELECT * FROM notice")
        self.assertEqual([(n["title"], n["device"], n["link"]) for n in rows], [("Printer is on although it should be off", key, "#/devices/%d" % key)])                      # once a day

    def test_messages_only_if_wanted(self):
        m = self.monitor()
        keys = [self.add(m, name=n, address="192.0.2.%d" % a, important=True, tell=t) for n, a, t in (("Quiet", 51, False), ("Loud", 52, True))]
        for key in keys:
            self.feed(m, "device:%d" % key, [self.answer(False)] * 4)
        m.alerts.webhook = dict(m.alerts.webhook, on=True, url="http://127.0.0.1:9/")
        with mock.patch.object(m, "cause", return_value=(None, False)):
            for n in range(3):                                                             # they are collected for a moment
                m.alerts.tick(m, settings.current(), START + 600 + n * 20)
        self.assertEqual([re.search(r"Quiet|Loud", x["title"]).group() for x in m.store.all("SELECT title FROM message")], ["Loud"])
        self.assertEqual(sorted(x["title"].split()[0] for x in m.store.all("SELECT title FROM notice")), ["Loud", "Quiet"])

    def test_what_a_scan_finds(self):
        m, s = self.monitor(), settings.current()
        own = self.add(m, name="Server", address="192.0.2.10")
        found = [("192.0.2.10", "00:1a:2b:00:00:10", "server.lan"), ("192.0.2.77", "00:1a:2b:00:00:77", "camera.lan"), ("192.0.2.9", None, None)]
        m.devices.enter(found, s, START)
        rows = {d["name"]: d for d in m.store.all("SELECT * FROM device")}
        self.assertEqual((sorted(rows), rows["camera"]["state"], rows["Server"]["state"], rows["Server"]["last"]), (["Device 192.0.2.9", "Server", "camera"], "new", "known", START))
        self.assertEqual(m.store.one("SELECT title FROM notice")["title"], "2 devices were found")
        m.devices.enter([("192.0.2.80", "00:1a:2b:00:00:77", None)], s, START + 60)        # the same device with another address
        self.assertEqual((m.store.one("SELECT ip FROM device WHERE name = 'camera'")["ip"], m.store.one("SELECT count(*) AS n FROM device")["n"]), ("192.0.2.80", 3))
        m.devices.enter([("192.0.2.99", "00:1a:2b:00:00:99", None)], s, START + 7200)
        self.assertEqual(m.store.one("SELECT title, severity, technical FROM notice ORDER BY id DESC LIMIT 1"), {"title": "An unknown device is in the network", "severity": "attention", "technical": 1})
        key = m.store.one("SELECT id FROM device WHERE ip = '192.0.2.99'")["id"]
        devices.set_state(m.store, key, "ignored")
        self.assertRaises(UserError, devices.set_state, m.store, own, "ignored")
        m.devices.enter([("192.0.2.99", "00:1a:2b:00:00:99", None)], s, START + 9000)      # nobody hears about it again
        self.assertEqual(m.store.one("SELECT count(*) AS n FROM notice")["n"], 2)

    def test_only_named_private_networks_are_scanned(self):
        for bad in ("8.8.8.0/24", "10.0.0.0/8", "127.0.0.0/24", "fd00::/64", "0.0.0.0/0", "nonsense"):
            self.assertRaises(UserError, self.set, device_networks=[bad])
        self.set(device_networks=["192.168.1.5/24", "10.1.0.0/20"])
        self.assertEqual(settings.current()["device_networks"], ["192.168.1.0/24", "10.1.0.0/20"])
        m = self.monitor()
        m.devices.tick(settings.current(), START)
        self.assertEqual(sorted(m.devices.due), ["look"])                                  # a scan by itself only if somebody chose it
        self.set(device_scan=6)
        with mock.patch.object(m.devices, "start") as start:
            for minutes in (0, 5, 60, 364, 366):
                m.devices.tick(settings.current(), START + 100 + minutes * 60)
        self.assertEqual([c[0][0] for c in start.call_args_list].count("scan"), 2)                    # after 5 minutes, and 6 hours later
        with mock.patch.object(devices.cmd_path, "sweep", return_value={"10.1.0.7": {}}) as sweep, mock.patch.object(devices.kernel, "neighbours", return_value=[]), mock.patch.object(devices.kernel, "addresses", return_value=[{"address": "192.0.2.2"}]), mock.patch.object(devices.dns, "resolvers", return_value=[("192.0.2.53", "x")]), \
                mock.patch.object(devices.dns, "permitted", return_value=False), mock.patch.object(devices.probe, "reverse") as reverse:
            m.devices._scan(settings.current(), START)
        self.assertEqual((len(sweep.call_args_list[0][0][0]), len(sweep.call_args_list), reverse.called), (254, 2, False))          # and no names from a DNS server that is not allowed
        self.assertEqual(m.store.one("SELECT ip FROM device")["ip"], "10.1.0.7")

    def test_looking_for_devices_that_nobody_watches(self):
        m = self.monitor()
        a, b = self.add(m), self.add(m, name="UPS", address="192.0.2.51")
        with mock.patch.object(devices.kernel, "neighbours", return_value=[]), mock.patch.object(devices, "look", lambda d, *x: (d["name"] == "UPS", "", None, d["address"])):
            m.devices._look(settings.current(), START + 900)
        rows = {d["id"]: devices.show(d, m, settings.current(), START + 960) for d in m.store.all("SELECT * FROM device")}
        self.assertEqual((rows[a]["status"], rows[a]["last"], rows[b]["status"], rows[b]["last"]), ("never", None, "online", START + 900), "what was never seen is not called offline")
        rows = {d["id"]: devices.show(d, m, settings.current(), START + 90000) for d in m.store.all("SELECT * FROM device")}
        self.assertEqual(rows[b]["status"], "unknown")                                     # an old answer is not passed off as a new one

    def test_another_device_took_the_address(self):
        d = {"mac": "00:1a:2b:00:00:01", "address": "192.0.2.50", "ip": None}
        other = {"ip": "192.0.2.50", "mac": "00:1a:2b:00:00:02", "state": "REACHABLE", "iface": "eth0"}
        good = mock.Mock(received=3, avg=1.0, loss=0.0, jitter=0.1)
        with mock.patch.object(devices.probe, "ping", return_value=good) as ping, mock.patch.object(devices.kernel, "route_get", return_value={"gateway": None, "iface": "eth0"}), mock.patch.object(devices.kernel, "neighbour", return_value=other):
            there, words, _, _ = devices.look(d, [])
            self.assertEqual((there, "another device" in words), (False, True))
            there, _, _, ip = devices.look(d, [dict(other, ip="192.0.2.61", mac=d["mac"])])
        self.assertEqual(ping.call_args[0][0], "192.0.2.61")                               # it is followed to its new address
        with mock.patch.object(devices.probe, "ping", return_value=mock.Mock(received=0)), mock.patch.object(devices.kernel, "route_get", return_value={"gateway": "192.0.2.1", "iface": "eth0"}):
            self.assertIsNone(devices.look(d, [])[0])                                      # behind a router, silence proves nothing

    def test_csv_there_and_back(self):
        m = self.monitor()
        self.add(m, name="=cmd()", text="Büro, 2nd floor", category="ups", mac="00:1a:2b:00:00:01", location="Berlin", important=True, tell=False, schedule={"days": [0, 6], "from": "08:00", "to": "18:00"}, notes="one\ntwo")
        text = devices.export(m.store)
        self.assertIn("'=cmd()", text)                                                     # a spreadsheet would run it
        same = devices.import_csv(m.store, text, True, START)
        self.assertEqual((same["added"], same["changed"], same["same"], same["errors"]), (0, 0, 1, []))
        before = m.store.all("SELECT name, text, category, address, mac, location, important, tell, schedule, notes FROM device")
        devices.delete(m.store, 1)
        self.assertEqual(devices.import_csv(m.store, text, True, START)["added"], 1)
        self.assertEqual(m.store.all("SELECT name, text, category, address, mac, location, important, tell, schedule, notes FROM device"), before)

    def test_csv_from_other_programs(self):
        m = self.monitor()
        text = "Name;Role;IP Address;Site;Tenant;Comments\nsw-01;Switches;10.0.0.2/24;Berlin;IT;rack 3\n\nap-01;Access Point;10.0.0.3/24;Bonn;;\n"
        out = devices.import_csv(m.store, text, False, START)
        self.assertEqual((out["added"], out["done"], m.store.all("SELECT * FROM device")), (2, False, []))        # only a look
        devices.import_csv(m.store, text, True, START)
        self.assertEqual([(d["name"], d["category"], d["address"], d["location"], d["department"], d["notes"]) for d in m.store.all("SELECT * FROM device")], [("sw-01", "switch", "10.0.0.2", "Berlin", "IT", "rack 3"), ("ap-01", "access_point", "10.0.0.3", "Bonn", "", "")])

    def test_csv_with_mistakes_changes_nothing(self):
        m = self.monitor()
        out = devices.import_csv(m.store, "name,mac,category,expected days,expected from,expected to\nA,00:1a:2b:00:00:01,server,,,\nB,zz,,,,\nC,,rocket,,,\nD,,,someday,08:00,09:00\nE,00-1a-2b-00-00-01,,,,\n,,ups,,,\n", True, START)
        self.assertEqual(([e["line"] for e in out["errors"]], out["done"]), ([3, 4, 5, 6, 7], False))
        self.assertIn("same device as in line 2", out["errors"][3]["error"])
        self.assertEqual(m.store.all("SELECT * FROM device"), [])
        for bad in ("", "address\n1.2.3.4\n", None, 5):
            self.assertRaises(UserError, devices.import_csv, m.store, bad, True, START)

    def test_maintenance_history(self):
        m = self.monitor()
        key = self.add(m)
        devices.add_log(m.store, key, "Ann", {"text": "New toner. password: abc", "time": START - 86400}, START)
        devices.add_log(m.store, key, "Bob", {"text": "Cleaned"}, START)
        log = devices.load(m, key, settings.current(), START)["log"]
        self.assertEqual([(e["author"], e["time"] - START) for e in log], [("Bob", 0), ("Ann", -86400)])
        self.assertNotIn("abc", log[1]["text"])
        for bad in ({"text": ""}, {"text": "x", "time": START + 9e5}, {"text": 5}, {"text": "x", "author": "Eve"}):
            self.assertRaises(UserError, devices.add_log, m.store, key, "Ann", bad, START)
        devices.delete(m.store, key)
        self.assertEqual(m.store.all("SELECT * FROM device_log"), [])


class Calendar(Base):
    config = {"timezone": "Europe/Berlin"}
    DAY = 1800226800.0                                                                     # 18 January 2027, 00:00 in Berlin

    def watch(self, m, start, hours, gaps=()):
        """Somebody watched the router and the internet for so many hours."""
        for key in ("gateway", "internet"):
            m.store.write(("INSERT INTO span (target, planned, start, end) VALUES (?, 0, ?, ?)", (m.targets[key].id, start, start + hours * 3600)))

    def test_every_page_counts_the_same(self):
        """The calendar, the monthly report, the monitoring page, the summary and the page Locations, for the same outages."""
        m, net, gw = self.monitor(self.DAY), None, None
        net, gw = m.targets["internet"].id, m.targets["gateway"].id
        first = daybook.bounds("2027-01-01")[0]
        def incident(t, start, end, planned=0):
            return ("INSERT INTO incident (target, kind, start, end, seen, planned) VALUES (?, 'down', ?, ?, 0, ?)", (t, start, end, planned))
        def span(t, start, end, planned=0):
            return ("INSERT INTO span (target, planned, start, end) VALUES (?, ?, ?, ?)", (t, planned, start, end))
        steps, day = [], lambda n, hour=0.0: first + n * 86400 + hour * 3600
        for t in (net, gw):
            steps += [span(t, day(0), day(5)), span(t, day(5, 12), day(8, 6)), span(t, day(8, 6), day(8, 8), 1), span(t, day(8, 8), day(12))]            # nobody watched on the 6th before noon; maintenance on the 9th
        steps += [incident(net, day(1, 23.5), day(2, 0.5)),                                 # over midnight
                  incident(net, day(3, 10), day(3, 11)), incident(gw, day(3, 10.5), day(3, 11.5)),              # two at the same time
                  incident(net, day(4, 23), day(5, 13)),                                    # NetMedic was off for 12 hours of it
                  incident(net, day(8, 7), day(8, 9), 1)]                                   # it began in maintenance and went on for an hour
        m.store.write(*steps)
        now = day(12)
        daybook.make_due(m.store, now)
        cal = daybook.month(m.store, m.names(), 0, "2027-01", now)
        report = {t["name"]: t for t in summaries.collect(m.store, "month", *summaries.bounds("month", now), now=now)["targets"]}
        page = {t["name"]: t for t in m.view("30d", True, now)["targets"]}
        self.assertEqual((report["Internet"]["down_seconds"], report["Router"]["down_seconds"]), (5 * 3600, 3600))        # 1 h + 1 h + 1 h before and 1 h after the gap + 1 h after the maintenance
        self.assertEqual({k: (t["uptime"], t["watched_seconds"], t["down_seconds"]) for k, t in page.items()}, {k: (t["uptime"], t["watched_seconds"], t["down_seconds"]) for k, t in report.items()})
        parts = [p for n in range(12) for p in daybook.one_day(m.store, m.names(), 0, "2027-01-%02d" % (n + 1), True, now)["parts"]]
        for name in ("Router", "Internet"):
            self.assertEqual((sum(p["down"] for p in parts if p["name"] == name), sum(p["watched"] for p in parts if p["name"] == name)), (report[name]["down_seconds"], report[name]["watched_seconds"]))
        self.assertEqual(cal["down"], int(5.5 * 3600))                                      # what two parts missed at the same time counts once
        own = self.sites_row(m, now)
        self.assertEqual((own["month"], own["month_down"]), (cal["uptime"], cal["down"]))
        self.assertAlmostEqual(cal["share"], (12 * 24 - 12 - 2) / (12 * 24.0), 3)
        self.assertEqual({x["date"][-2:]: x["status"] for x in cal["days"][:12]}, {"01": "healthy", "02": "problem", "03": "problem", "04": "problem", "05": "problem", "06": "problem", "07": "healthy", "08": "healthy", "09": "problem", "10": "healthy", "11": "healthy", "12": "healthy"})
        self.assertEqual(daybook.one_day(m.store, m.names(), 0, "2027-01-09", True, now)["outages"], 0)

    def sites_row(self, m, now):
        return sites.view(m, settings.current(), True, True, now)["sites"][0]

    def test_today_counts(self):
        """In 1.7.0, the page Locations left today out until midnight."""
        m = self.monitor(self.DAY)
        self.watch(m, self.DAY, 6)
        m.store.write(("INSERT INTO incident (target, kind, start, end, seen) VALUES (?, 'down', ?, ?, 0)", (m.targets["internet"].id, self.DAY + 3600, self.DAY + 7200)))
        now = self.DAY + 6 * 3600
        own = self.sites_row(m, now)
        self.assertEqual((own["month_down"], own["month"]), (3600, 83.333))
        self.assertEqual(own["month"], daybook.month(m.store, m.names(), 0, "", now)["uptime"])

    def test_time_that_nobody_watched_is_not_down(self):
        """In 1.7.0, an outage went on in the calendar while NetMedic was switched off."""
        m = self.monitor(self.DAY)
        self.watch(m, self.DAY, 10)
        self.watch(m, self.DAY + 20 * 3600, 4)
        m.store.write(("INSERT INTO incident (target, kind, start, end, seen) VALUES (?, 'down', ?, ?, 0)", (m.targets["internet"].id, self.DAY + 9 * 3600, self.DAY + 21 * 3600)))
        status, data = daybook.measure(m.store, self.DAY, self.DAY + 86400, self.DAY + 2 * 86400)
        self.assertEqual((status, data["down"], data["watched"], data["possible"], data["outages"]), ("problem", 2 * 3600, 14 * 3600, 86400, 1))
        self.assertEqual(data["uptime"], [p["uptime"] for p in data["parts"] if p["name"] == "Internet"][0])

    def test_an_incident_over_midnight_is_one(self):
        m = self.monitor(self.DAY)
        self.watch(m, self.DAY, 72)
        m.store.write(("INSERT INTO incident (target, kind, start, end, seen, cid) VALUES (?, 'down', ?, ?, 0, 7)", (m.targets["internet"].id, self.DAY + 23 * 3600, self.DAY + 49 * 3600)))
        now = self.DAY + 3 * 86400 + 3600
        daybook.make_due(m.store, now)
        d = daybook.month(m.store, m.names(), 0, "2027-01", now)
        self.assertEqual(([x["outages"] for x in d["days"][17:20]], d["incidents"], d["down"]), ([1, 1, 1], 1, 26 * 3600))

    def test_another_time_zone(self):
        """A day begins at another moment then. What can be counted again is counted again; nothing is counted twice."""
        m = self.monitor(self.DAY)
        self.watch(m, self.DAY, 96)
        m.store.write(("INSERT INTO incident (target, kind, start, end, seen) VALUES (?, 'down', ?, ?, 0)", (m.targets["internet"].id, self.DAY + 86400 + 3600, self.DAY + 86400 + 7200)))       # 01:00 on the 19th in Berlin
        now = self.DAY + 5 * 86400
        daybook.make_due(m.store, now)
        red = lambda: [r["date"] for r in m.store.all("SELECT date FROM day WHERE status = 'problem'")]
        self.assertEqual(red(), ["2027-01-19"])
        if sys.version_info >= (3, 9):
            self.set(timezone="America/New_York")
            daybook.make_due(m.store, now)
            self.assertEqual(red(), ["2027-01-18"])                                        # 19:00 on the day before
            d = daybook.month(m.store, m.names(), 0, "2027-01", now)
            self.assertEqual((d["down"], d["incidents"]), (3600, 1))
        m.store.write(("DELETE FROM span", ()), ("DELETE FROM incident", ()))              # what was measured from results that are gone stays
        self.set(timezone="Europe/Berlin")
        before = m.store.all("SELECT * FROM day")
        daybook.make_due(m.store, now)
        self.assertEqual(m.store.all("SELECT * FROM day"), before)

    def test_days_from_the_version_before(self):
        """Days that 1.7.0 stored are counted again while their results exist, and stay as they are afterwards."""
        m = self.monitor(self.DAY)
        self.watch(m, self.DAY + 86400, 24)
        old = json.dumps({"watched": 86400, "down": 40000, "uptime": 53.7, "outages": 1, "slow": 0, "warnings": 0, "parts": []})
        m.store.write(*[("INSERT INTO day VALUES (0, ?, 'problem', ?)", (d, old)) for d in ("2027-01-10", "2027-01-19")])
        daybook.make_due(m.store, self.DAY + 3 * 86400)
        self.assertEqual({r["date"]: (r["status"], json.loads(r["data"])["down"]) for r in m.store.all("SELECT * FROM day WHERE date IN ('2027-01-10', '2027-01-19')")}, {"2027-01-10": ("problem", 40000), "2027-01-19": ("healthy", 0)})

    def test_days_of_23_and_25_hours(self):
        m = self.monitor(self.DAY)
        for date, hours in (("2027-03-28", 23), ("2027-10-31", 25)):
            start, end = daybook.bounds(date)
            self.assertEqual(end - start, hours * 3600)
            self.watch(m, start, hours)
            m.store.write(("INSERT INTO incident (target, kind, start, end, seen) VALUES (?, 'down', ?, ?, 0)", (m.targets["internet"].id, end - 3600, end + 60)))
            status, data = daybook.measure(m.store, start, end, end + 86400)
            self.assertEqual((status, data["watched"], data["possible"], data["down"], data["uptime"]), ("problem", hours * 3600, hours * 3600, 3600, uptime.percent(hours * 3600, 3600)))

    def test_the_four_colors(self):
        m = self.monitor(self.DAY)
        for n, hours in enumerate((24, 24, 24, 11, 24)):
            self.watch(m, self.DAY + n * 86400, hours)
        self.feed(m, "internet", "++---+++", self.DAY + 86400 + 7200)
        m.store.write(("INSERT INTO incident (target, kind, start, end, seen) VALUES (?, 'slow', ?, ?, ?)", (m.targets["internet"].id, self.DAY + 2 * 86400 + 100, self.DAY + 2 * 86400 + 900, 0)),
                      ("INSERT INTO incident (target, kind, start, end, seen, planned) VALUES (?, 'down', ?, ?, ?, 1)", (m.targets["internet"].id, self.DAY + 4 * 86400 + 100, self.DAY + 4 * 86400 + 900, 0)),
                      ("UPDATE span SET start = ? WHERE target = ? AND start = ?", (self.DAY + 4 * 86400 + 900, m.targets["internet"].id, self.DAY + 4 * 86400)),
                      ("INSERT INTO span (target, planned, start, end) VALUES (?, 1, ?, ?)", (m.targets["internet"].id, self.DAY + 4 * 86400, self.DAY + 4 * 86400 + 900)))
        now = self.DAY + 5 * 86400 + 3600
        daybook.make_due(m.store, now)
        d = daybook.month(m.store, m.names(), 0, "2027-01", now)
        self.assertEqual([x["status"] for x in d["days"][17:22]], ["healthy", "problem", "attention", "untested", "healthy"])                          # maintenance is no outage
        self.assertEqual((d["days"][0]["status"], d["days"][30]["future"], d["weekday"], len(d["days"])), ("untested", True, 4, 31))
        self.assertEqual((d["down"], d["count"], d["incidents"]), (180, {"healthy": 2, "attention": 1, "problem": 1, "untested": 19}, 1))
        self.assertAlmostEqual(d["uptime"], 100 * (1 - 180 / d["watched"]), 2)
        self.assertEqual((d["earlier"], d["later"]), (None, None))
        one = daybook.one_day(m.store, m.names(), 0, "2027-01-19", True, now)
        self.assertEqual((one["label"], one["incidents"][0]["title"], [(p["name"], p["down"]) for p in one["parts"]]), ("Confirmed outage", "The internet cannot be reached", [("Router", 0), ("Internet", 180)]))
        self.assertEqual(one["series"]["downs"], [[self.DAY + 86400 + 7320, self.DAY + 86400 + 7500]])

    def test_an_outage_over_midnight_counts_for_both_days(self):
        m = self.monitor(self.DAY)
        self.feed(m, "gateway", "+" * 10 + "-" * 20 + "+" * 10, self.DAY + 86400 - 20 * 60)
        now = self.DAY + 86400 + 3600
        rows = daybook.days(m.store, 0, "2027-01-18", "2027-01-19", now)
        self.assertEqual({k: (s, d["down"]) for k, (s, d) in rows.items()}, {"2027-01-18": ("problem", 600), "2027-01-19": ("problem", 600)})

    def test_a_finished_day_stays(self):
        m = self.monitor(self.DAY)
        self.watch(m, self.DAY, 24)
        daybook.make_due(m.store, self.DAY + 86400 + 60)
        self.assertEqual(m.store.all("SELECT * FROM day"), [])                             # it has just ended; wait for the last test
        daybook.make_due(m.store, self.DAY + 86400 + 700)
        m.store.write(("DELETE FROM span", ()))
        daybook.make_due(m.store, self.DAY + 3 * 86400)
        self.assertEqual([(r["date"], r["status"]) for r in m.store.all("SELECT * FROM day")], [("2027-01-18", "healthy")])
        self.assertEqual(daybook.month(m.store, m.names(), 0, "2027-01", self.DAY + 40 * 86400)["later"], "2027-02")

    def test_a_day_of_23_hours_and_bad_dates(self):
        start, end = daybook.bounds("2027-03-28")
        self.assertEqual(end - start, 23 * 3600)
        m = self.monitor()
        for bad in ("2027-02-30", "2027-1-1", "x", "", "0000-01-01"):
            self.assertRaises(UserError, daybook.one_day, m.store, m.names(), 0, bad, True, START)
        for bad in ("2027-13", "1999-01", "nonsense", "2090-01"):
            self.assertRaises(UserError, daybook.month, m.store, m.names(), 0, bad, START)
        self.assertRaises(UserError, daybook.month, m.store, m.names(), 7, "", START)

    def test_today_is_judged_while_it_lasts(self):
        m = self.monitor(self.DAY)
        self.watch(m, self.DAY, 6)
        d = daybook.month(m.store, m.names(), 0, "", self.DAY + 7 * 3600)
        self.assertEqual([(x["date"], x["status"]) for x in d["days"] if x["today"]], [("2027-01-18", "healthy")])
        self.assertEqual(daybook.days(m.store, 0, "2027-01-18", "2027-01-18", self.DAY + 20 * 3600)["2027-01-18"][0], "untested")


class Sites(Base):
    """Two installations: this one, and one in Berlin that reports to it."""
    config = {"site_name": "Main office", "timezone": "Europe/Berlin"}

    def setUp(self):
        super().setUp()
        self.m = self.monitor()
        self.far_dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.far_dir)
        self.far = monitoring.Monitor(self.far_dir)
        self.addCleanup(self.close, self.far)
        self.far.sync(settings.current(), START)
        self.id = self.m.sites.add({"name": "Berlin", "text": "Third floor", "department": "Sales"}, START)
        self.m.sites.since = START
        self.m.sync(settings.current(), START)
        self.code = sites.read_code(self.m.sites.code(self.id, "https://netmedic.example.com/", "ab" * 32))

    def report(self, now, full=False, change=None, key=None, stamp=None):
        """Berlin reports; the answer as Berlin would read it, or None if it was refused."""
        d = sites.describe(self.far, settings.current(), now, full)
        if change:
            change(d)
        body, stamp, key = json.dumps(d).encode(), stamp or str(int(now * 1000)), key or self.code["key"]
        got = self.m.sites.receive(str(self.id), stamp, sites.sign(key, "report", self.id, stamp, body), body, settings.current(), now)
        if got:
            self.assertTrue(sites.genuine(self.code["key"], "answer", self.id, stamp, *got))
        return got and json.loads(got[0].decode())

    def view(self, now, technical=True):
        return sites.view(self.m, settings.current(), technical, True, now)

    def berlin(self, now):
        return next(r for r in self.view(now)["sites"] if r["name"] == "Berlin")

    def tick(self, now):
        """What the monitoring loop does for locations and notifications."""
        with self.m.lock:
            self.m.sites.tick(settings.current(), now)
            self.m.alerts.tick(self.m, settings.current(), now)

    def test_the_connection_code(self):
        self.assertEqual((self.code["address"], self.code["id"], self.code["fingerprint"]), ("https://netmedic.example.com", self.id, "ab" * 32))
        code = self.m.sites.code(self.id, "https://netmedic.example.com", "")
        self.assertEqual(sites.read_code("  " + code[:30] + "\n" + code[30:])["key"], self.code["key"])
        for bad in ("", None, 5, code[:-3], code[:50] + ("A" if code[50] != "A" else "B") + code[51:], "NM1-", "NM2-" + code[4:], "x" * 5000):
            self.assertRaises(UserError, sites.read_code, bad)
        self.assertRaises(UserError, self.m.sites.code, self.id, "ftp://x", "")
        self.assertRaises(UserError, self.m.sites.code, self.id, "https://user:pass@x/", "")

    def test_only_genuine_and_new_reports_count(self):
        now = self.feed(self.far, "internet", "+++")
        self.assertTrue(self.report(now)["ok"])
        self.assertIsNone(self.report(now + 60, key="00" * 32))
        body = json.dumps(sites.describe(self.far, settings.current(), now)).encode()
        stamp = str(int((now + 60) * 1000))
        signature = sites.sign(self.code["key"], "report", self.id, stamp, body)
        receive = lambda site, t, b, sig=signature: self.m.sites.receive(site, t, sig, b, settings.current(), now + 60)
        for bad in ((str(self.id), stamp, body + b" "), (str(self.id), stamp + "1", body), ("99", stamp, body), ("x", stamp, body), ("", "", b""), (str(self.id), stamp, body, ""), (str(self.id), stamp, body, "sha256=\xe9")):
            self.assertIsNone(receive(*bad), bad[:2])
        self.assertTrue(json.loads(receive(str(self.id), stamp, body)[0].decode())["ok"])
        self.assertIn("arrived before", json.loads(receive(str(self.id), stamp, body)[0].decode())["error"])          # somebody sends it a second time
        late = self.report(now + 5000, stamp=str(int((now + 100) * 1000)))
        self.assertIn("clocks of the two servers differ by 1 h", late["error"])
        old = self.code["key"]
        self.m.sites.code(self.id, "https://x", "", True)                                  # a new key: the old code is worthless
        self.assertIsNone(self.report(now + 200, key=old))

    def test_online_degraded_offline_unknown(self):
        self.assertEqual((self.berlin(START)["status"], self.berlin(START)["words"]), ("unknown", "It has never reported"))
        for key in ("gateway", "internet"):
            now = self.feed(self.far, key, "+++++")
        self.report(now)
        b = self.berlin(now + 30)
        self.assertEqual((b["status"], b["score"]["score"], b["stale"], b["seen"]), ("online", 100, False, now))
        self.assertEqual([(p["name"], p["status"], p["day"], p["ms"]) for p in b["parts"]], [("Router", "healthy", 100.0, 20.0), ("Internet", "healthy", 100.0, 20.0)])
        now = self.feed(self.far, "internet", "----", now)
        self.report(now)
        b = self.berlin(now)
        self.assertEqual((b["status"], b["words"], b["score"]["score"], [o["title"] for o in b["open"]]), ("degraded", "The internet cannot be reached", 20, ["The internet cannot be reached"]))
        b = self.berlin(now + 200)                                                         # NetMedic 1.7.0 still called this "Online" or "Degraded"
        self.assertEqual((b["status"], b["words"], b["stale"], b["score"]["score"]), ("delayed", "No report for 3 min", True, None))
        self.tick(now + 400)
        b = self.berlin(now + 400)
        self.assertEqual((b["status"], b["score"]["score"], b["stale"], b["parts"][1]["name"]), ("offline", None, True, "Internet"))
        self.assertEqual(self.m.overall()[0], "untested")                                  # that Berlin is silent says nothing about this network

    def states(self, start, minutes):
        return [self.berlin(start + 60 * n)["status"] for n in minutes]

    def test_every_state_and_every_way_between_them(self):
        for key in ("gateway", "internet"):
            now = self.feed(self.far, key, "+++++")
        self.assertEqual(self.berlin(now)["status"], "unknown")                            # it has never reported
        self.report(now)
        self.assertEqual(self.states(now, (0, 2, 3, 3.1, 5, 5.1, 600)), ["online", "online", "online", "delayed", "delayed", "offline", "offline"])
        late = self.berlin(now + 200)
        self.assertEqual((late["seen"], late["current"], late["status_text"]), (now, False, "Delayed reporting"))
        now += 240                                                                         # delayed, and back
        self.assertEqual(self.berlin(now)["status"], "delayed")
        self.report(now)
        self.assertEqual(self.berlin(now)["status"], "online")
        now += 1200                                                                        # offline, and back
        self.assertEqual(self.berlin(now)["status"], "offline")
        self.report(now)
        self.assertEqual(self.berlin(now)["status"], "online")
        now = self.feed(self.far, "internet", "----", now)                                 # degraded, and back
        self.report(now)
        self.assertEqual((self.berlin(now)["status"], self.berlin(now + 200)["status"], self.berlin(now + 400)["status"]), ("degraded", "delayed", "offline"))
        now = self.feed(self.far, "internet", "+++", now)
        self.report(now)
        self.assertEqual(self.berlin(now)["status"], "online")
        self.report(now + 60, change=lambda d: d.update(watching=False))                   # somebody turned the monitoring off there, and on again
        b = self.berlin(now + 60)
        self.assertEqual((b["status"], b["status_text"], b["score"]["score"], b["open"]), ("disabled", "Monitoring disabled", None, []))
        self.assertEqual(self.states(now + 60, (4, 6)), ["delayed", "offline"])
        self.report(now + 120, change=lambda d: d.update(status="untested", headline="The first results will be here in a moment"))
        self.assertEqual(self.berlin(now + 120)["status"], "unknown")
        self.report(now + 180)
        self.assertEqual(self.berlin(now + 180)["status"], "online")

    def test_maintenance_of_a_location(self):
        now = self.feed(self.far, "gateway", "+++++")
        self.report(now)
        begin = now + 60
        self.m.alerts.windows = [{"id": "a" * 12, "name": "Move", "repeat": "once", "start": localtime.parts(begin).strftime("%Y-%m-%dT%H:%M"), "days": [], "minutes": 60, "targets": ["site:%d" % self.id]}]
        begin = localtime.moment(*[int(x) for x in re.findall(r"\d+", self.m.alerts.windows[0]["start"])])
        self.assertEqual(self.berlin(begin - 1)["status"], "online")
        b = self.berlin(begin + 5)
        self.assertEqual((b["status"], b["status_text"], b["current"]), ("maintenance", "Maintenance", True))
        self.assertIn("Planned maintenance until ", b["words"])
        b = self.berlin(begin + 1800)                                                      # it is switched off meanwhile: still maintenance, but the words say what is known
        self.assertEqual((b["status"], b["current"], b["score"]["score"]), ("maintenance", False, None))
        self.assertIn("No report for ", b["words"])
        self.tick(begin + 1800)
        self.tick(begin + 1900)
        self.assertEqual([(c["planned"], c["name"]) for c in self.m.store.all("SELECT * FROM cases")], [(1, "Berlin")])
        self.assertEqual(self.m.store.all("SELECT * FROM notice WHERE severity = 'problem'"), [])
        self.assertEqual(self.berlin(begin + 3600)["status"], "offline")                   # the window is over
        self.assertEqual(self.view(begin + 5)["sites"][0]["status"], "unknown")            # only Berlin; here, there are no results
        self.report(begin + 3700, change=lambda d: d.update(maintenance=begin + 7200))     # maintenance that was planned in Berlin itself
        self.assertEqual((self.berlin(begin + 3700)["status"], self.berlin(begin + 7300)["status"]), ("maintenance", "offline"))
        self.m.alerts.windows = [dict(self.m.alerts.windows[0], targets=[], minutes=600)]  # for everything: this location, too
        self.assertEqual([r["status"] for r in self.view(begin + 3700)["sites"]], ["maintenance", "maintenance"])

    def test_the_limits_can_be_set(self):
        now = self.feed(self.far, "gateway", "+++++")
        self.report(now)
        self.set(site_late_after=10, site_offline_after=30)
        self.assertEqual(self.states(now, (10, 11, 30, 31)), ["online", "delayed", "delayed", "offline"])
        self.set(site_late_after=5, site_offline_after=5)                                  # without a time in between
        self.assertEqual(self.states(now, (5, 5.1)), ["online", "offline"])
        self.assertRaises(UserError, self.set, site_late_after=20, site_offline_after=10)
        self.assertRaises(UserError, self.set, site_late_after=1)
        self.assertEqual(settings.validate({"site_offline_after": 3})["site_late_after"], 3)          # what somebody chose in 1.7.0 stays possible

    def test_after_a_start_of_the_main_one(self):
        """In 1.7.0, the page said "Offline" although nobody could have reported."""
        now = self.feed(self.far, "gateway", "+++++")
        self.report(now)
        self.m.sites.since = now + 8000
        b = self.berlin(now + 8060)
        self.assertEqual((b["status"], b["current"]), ("delayed", False))
        self.assertIn("This NetMedic was started 1 min ago", b["words"])
        self.assertEqual(self.berlin(now + 8000 + 301)["status"], "offline")
        self.report(now + 8100)
        self.assertEqual(self.berlin(now + 8100)["status"], "online")

    def test_old_values_are_marked_everywhere(self):
        now = self.feed(self.far, "internet", "+++---")
        self.report(now)
        case = self.m.store.one("SELECT id FROM cases WHERE site = ?", self.id)["id"]
        self.assertNotIn("asof", incidents.load(self.m.store, case, self.m.names(), True, now + 60))
        self.assertEqual(incidents.load(self.m.store, case, self.m.names(), True, now + 3600)["asof"], now)
        self.assertEqual([x["title"] for x in self.view(now + 60)["spread"]], ["The internet cannot be reached"])
        self.assertEqual([x["title"] for x in self.view(now + 3600)["spread"]], ["Berlin does not report"])          # not that its internet is still down
        r = sites.state_of(self.m, self.id, settings.current(), now + 200)
        self.assertEqual((r["name"], r["status"], r["seen"]), ("Berlin", "delayed", now))
        self.assertIsNone(sites.state_of(self.m, 0, settings.current(), now))
        text = notices.digest_text(self.m, now - 86400, now + 600, 1)[2]
        self.assertIn("- Berlin: Offline", text)

    def test_the_days_of_a_silent_location(self):
        """In 1.7.0, a location that stopped at 6 o'clock in the morning had a green day."""
        noon = daybook.bounds("2027-01-20")[0] + 12 * 3600
        t = self.far.targets["gateway"].id
        for day, hours in (("2027-01-19", 24), ("2027-01-20", 12)):
            self.far.store.write(("INSERT INTO span (target, planned, start, end) VALUES (?, 0, ?, ?)", (t, daybook.bounds(day)[0], daybook.bounds(day)[0] + hours * 3600)))
        self.report(noon, True)
        day = lambda now, date="2027-01-20": daybook.days(self.m.store, self.id, "2027-01-01", "2027-01-31", now)[date]
        self.assertEqual((day(noon)[0], day(noon + 11 * 3600)[0], day(noon + 40 * 3600)[0]), ("healthy", "healthy", "healthy"))          # 12 of 24 hours are just enough
        self.far.store.write(("UPDATE span SET end = ? WHERE start = ?", (noon - 5 * 3600, daybook.bounds("2027-01-20")[0])))
        self.report(noon + 60)                                                             # a short report also carries today
        self.assertEqual((day(noon + 60)[0], day(noon + 7 * 3600)[0], day(noon + 40 * 3600)[0]), ("healthy", "untested", "untested"))
        self.assertEqual(day(noon + 40 * 3600, "2027-01-19")[0], "healthy")
        b = self.berlin(noon + 60)
        self.assertEqual((b["month"], round(b["month_share"], 2)), (100.0, round(31 * 3600 / (noon + 60 - daybook.bounds("2026-12-22")[0]), 2)))

    def test_a_location_with_the_version_before(self):
        """1.7.0 sends no day between its full reports, no share and no maintenance."""
        def older(d):
            d.pop("days")
            d.pop("maintenance")
            for p in d["parts"]:
                p.pop("share")
        now = self.feed(self.far, "gateway", "+++++")
        self.assertTrue(self.report(now, change=older)["ok"])
        b = self.berlin(now)
        self.assertEqual((b["status"], b["parts"][0]["share"], b["month"]), ("online", None, None))
        self.assertTrue(self.report(now + 60, True, change=lambda d: [x.pop(k) for x in d["days"] for k in ("possible", "begun", "start", "zone", "rule")])["ok"])
        self.assertEqual(self.berlin(now + 60)["month"], 100.0)

    def test_a_silent_location_is_an_outage(self):
        for key in ("gateway", "internet"):
            self.feed(self.m, key, "+" * 40)
        now = self.feed(self.far, "gateway", "+++")
        self.report(now)
        self.tick(now + 200)
        self.assertEqual(self.m.store.all("SELECT * FROM cases"), [])
        self.tick(now + 310)
        self.tick(now + 380)
        c = self.m.store.one("SELECT * FROM cases")
        self.assertEqual((c["root"], c["name"], c["start"], c["end"]), ("site:%d" % self.id, "Berlin", now, None))
        n = self.m.store.one("SELECT title, site, severity FROM notice")
        self.assertEqual(n, {"title": "Berlin does not report any more", "site": self.id, "severity": "problem"})
        self.feed(self.far, "internet", "+---+++", now)                                    # that is why
        self.report(now + 700)
        self.tick(now + 705)
        rows = self.m.store.all("SELECT title, body FROM notice ORDER BY id")
        self.assertEqual([r["title"] for r in rows], ["Berlin does not report any more", "Berlin: the internet connection was down for 3 min", "Berlin works again"])
        self.assertIn("may be why", rows[1]["body"])
        d = incidents.load(self.m.store, c["id"], self.m.names(), True, now + 710)
        self.assertEqual(([r["name"] for r in d["reported"]], d["end"]), (["Internet"], now + 700))

    def test_a_start_of_the_main_one_is_no_outage(self):
        now = self.feed(self.far, "gateway", "+++")
        self.report(now)
        self.m.sites.since = now + 8000                                                    # it was switched off for hours
        self.tick(now + 8060)
        self.assertEqual(self.m.store.all("SELECT * FROM cases"), [])
        self.tick(now + 8400)
        self.assertEqual(self.m.store.one("SELECT count(*) AS n FROM cases")["n"], 1)

    def test_incidents_and_days_of_the_location(self):
        self.m.alerts.webhook = dict(self.m.alerts.webhook, on=True, url="http://127.0.0.1:9/")
        now = self.feed(self.far, "gateway", "+++---+++")
        self.report(now, True)                                                             # before the first report: no news
        self.assertEqual((self.m.store.one("SELECT count(*) AS n FROM cases WHERE site = ?", self.id)["n"], self.m.store.all("SELECT * FROM notice")), (1, []))
        now = self.feed(self.far, "gateway", "---", now + 3600)
        self.report(now)
        self.report(now + 60)
        now = self.feed(self.far, "gateway", "+++", now + 120)
        self.report(now)
        self.assertEqual([n["title"] for n in self.m.store.all("SELECT title FROM notice ORDER BY id")], ["Berlin: The router does not answer", "Berlin: The router works again"])
        self.assertEqual([(x["kind"], x["title"]) for x in self.m.store.all("SELECT * FROM message ORDER BY id")], [("problem", "NetMedic: Berlin: The router does not answer"), ("recovered", "NetMedic: Berlin: The router works again")])
        found = incidents.search(self.m.store, self.m.names(), True, "berlin router")
        self.assertEqual([(i["site_name"], i["state"]) for i in found["incidents"]], [("Berlin", "recovered")] * 2)
        self.report(now + 60, True)
        d = daybook.month(self.m.store, self.m.names(), self.id, "", now)
        self.assertEqual([x["status"] for x in d["days"] if x["today"]], ["problem"])
        incidents.change(self.m.store, found["incidents"][0]["id"], "Ann", {"note": "Called them"})
        self.report(now + 120)                                                             # the next report does not touch what was written here
        self.assertEqual(incidents.load(self.m.store, found["incidents"][0]["id"], self.m.names(), True)["note_list"][0]["text"], "Called them")

    def test_an_incident_that_became_part_of_another(self):
        now = self.feed(self.far, "internet", "++---")
        self.report(now)
        self.far.store.write(("DELETE FROM cases", ()))
        self.report(now + 60)
        self.assertEqual(self.m.store.all("SELECT * FROM cases WHERE site = ?", self.id), [])
        self.assertEqual(self.m.store.one("SELECT link FROM notice")["link"], "#/incidents")

    def test_one_location_or_several(self):
        for key in ("gateway", "internet"):
            self.feed(self.m, key, "+++++")
        now = self.feed(self.far, "internet", "++---")
        self.report(now)
        s = self.view(now)["spread"]
        self.assertEqual([(x["title"], x["sites"], x["several"]) for x in s], [("The internet cannot be reached", ["Berlin"], False)])
        self.assertIn("Only Berlin is affected", s[0]["text"])
        now = self.feed(self.m, "internet", "+++---", now)
        self.report(now)
        s = self.view(now)["spread"][0]
        self.assertEqual((sorted(s["sites"]), s["several"]), (["Berlin", "Main office"], True))
        self.assertIn("affects 2 of 2 locations", s["text"])
        case = self.m.store.one("SELECT id FROM cases WHERE site = 0")["id"]
        self.assertEqual([x["site_name"] for x in incidents.load(self.m.store, case, self.m.names(), False, now)["elsewhere"]], ["Berlin"])

    def test_what_a_report_does_not_contain(self):
        self.set(monitor_parts=["gateway", "services"])
        p = profiles.save(self.far_dir, {"name": "Payroll", "type": "website", "address": "https://payroll.internal.example/"})
        self.far.sync(settings.current(), START)
        now = self.feed(self.far, "service:" + p["id"], [dict(BAD, words="10.9.8.7 refused the connection")] * 4)
        text = json.dumps(sites.describe(self.far, settings.current(), now, True))
        self.assertIn("Payroll", text)
        for private in ("10.9.8.7", "payroll.internal", "192.0.2.1", "refused"):
            self.assertNotIn(private, text)

    def test_a_malicious_report_changes_nothing(self):
        now = self.feed(self.far, "internet", "++---")
        self.assertTrue(self.report(now)["ok"])
        before = self.m.store.all("SELECT * FROM cases")
        one = dict(sites.describe(self.far, settings.current(), now)["incidents"][0])
        spoil = [lambda d: d.update(format=2), lambda d: d.update(status="great"), lambda d: d.update(headline="x" * 500), lambda d: d.update(parts=[{"key": "x"}]), lambda d: d["parts"][0].update(day=101), lambda d: d["parts"][0].update(ms=float("nan")), lambda d: d["parts"][0].update(part="site"),
                 lambda d: d.update(incidents=[dict(one, start=now + 99999)]), lambda d: d.update(incidents=[dict(one, id="1; DROP TABLE site")]), lambda d: d.update(incidents=[one, one]), lambda d: d.update(incidents=[one] * 300), lambda d: d.update(incidents=[dict(one, end=one["start"] - 5)]),
                 lambda d: d.update(incidents=[dict(one, id=1.5)]), lambda d: d.update(days=[{"date": "2027-01-15' --", "status": "healthy"}]), lambda d: d.update(incidents="x"), lambda d: d.update(time=True)]
        for n, change in enumerate(spoil):
            self.assertFalse(self.report(now + n + 1, change=change)["ok"], n)
        self.assertEqual(self.m.store.all("SELECT * FROM cases"), before)
        self.assertTrue(self.report(now + 100, change=lambda d: d.update(headline="<b>\x00x", extra={"a": 1}))["ok"])
        self.assertNotIn("extra", self.m.store.one("SELECT report FROM site")["report"])

    def test_without_own_monitoring(self):
        self.set(monitor=False)
        self.m.sync(settings.current(), START)
        self.assertEqual((self.m.running, self.m.on, sorted(self.m.targets)), (True, False, ["site:%d" % self.id]))
        self.feed(self.far, "gateway", "+++")
        self.report(START + 200)
        self.tick(START + 600)
        self.assertEqual(self.m.store.one("SELECT name FROM cases")["name"], "Berlin")
        rows = self.view(START + 600)["sites"]
        self.assertEqual([(r["name"], r["status"]) for r in rows], [("Main office", "disabled"), ("Berlin", "offline")])
        self.assertIsNone(summaries.collect(self.m.store, "week", START - 86400, START + 86400, START + 700))
        self.assertIn("Berlin", notices.digest_text(self.m, START, START + 700, 1)[2])

    def test_maintenance_and_who_sees_what(self):
        now = self.feed(self.far, "gateway", "+++")
        self.report(now)
        with mock.patch.object(self.m.alerts, "maintenance", return_value={"name": "Move"}):
            self.tick(now + 400)
        self.assertEqual((self.m.store.one("SELECT planned FROM cases")["planned"], self.m.store.all("SELECT * FROM notice")), (1, []))
        r = self.view(now, False)["sites"][1]
        self.assertNotIn("version", r)

    def test_removing_a_location(self):
        now = self.feed(self.far, "internet", "++---")
        self.report(now, True)
        self.tick(now + 400)
        self.m.sites.remove(self.id)
        self.m.sync(settings.current(), now + 401)
        for t in ("site", "day", "notice"):
            self.assertEqual(self.m.store.all("SELECT * FROM " + t), [], t)
        self.assertEqual([(c["name"], c["end"] is None) for c in self.m.store.all("SELECT * FROM cases")], [("Berlin", False)])
        self.assertEqual((self.m.names(), self.report(now + 500)), ({0: "Main office"}, None))

    def test_names(self):
        for bad in ({}, {"name": " "}, {"name": "berlin"}, {"name": "x" * 61}, {"name": "a\nb"}, {"name": "x", "key": "1"}, {"name": 5}):
            self.assertRaises(UserError, self.m.sites.add, bad, START)
        self.m.sites.change(self.id, {"name": "Berlin 2"})
        self.assertEqual(self.m.names()[self.id], "Berlin 2")

    def live(self, tls):
        """A real server for the main NetMedic, with a certificate that it made itself."""
        app, context = web.App("a long password", self.dir), None
        self.addCleanup(self.close, app.monitor)
        self.close(self.m)
        app.monitor.sync(settings.current(), time.time())
        if tls:
            cert = os.path.join(self.far_dir, "cert.pem")
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=netmedic.test", "-keyout", cert, "-out", cert + ".crt"], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(cert + ".crt", cert)
            with open(cert + ".crt") as f:
                app.fingerprint = hashlib.sha256(ssl.PEM_cert_to_DER_cert(f.read())).hexdigest()
        handler = type("H", (web.Handler,), {"app": app})
        server = web.Server(("127.0.0.1", 0), handler, context)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return app, "http%s://127.0.0.1:%d" % ("s" if tls else "", server.server_port)

    @unittest.skipUnless(shutil.which("openssl"), "openssl is not installed")
    def test_over_a_real_connection_with_tls(self):
        app, address = self.live(True)
        now, s, far = time.time(), settings.current(), self.far.sites
        code = app.monitor.sites.code(self.id, address, app.fingerprint)
        far.connect({"code": code}, s, now)                                                # its certificate is not from a known authority; the code vouches for it
        self.assertEqual((far.state()["on"], far.state()["error"], "key" in far.state()), (True, None, False))
        self.assertEqual(os.stat(far.path).st_mode & 0o777, 0o600)
        self.assertIsNotNone(app.monitor.store.one("SELECT seen FROM site")["seen"])
        self.assertEqual(sites.Sites(self.far).reporting, far.reporting)                   # after a restart
        for change, words in (({"fingerprint": "cd" * 32}, "not the one in the connection code"), ({"fingerprint": ""}, "is not trusted"), ({"key": "00" * 32}, "does not accept")):
            with self.assertRaises(UserError) as e:
                far.send(sites.describe(self.far, s, now), s, time.time(), dict(far.reporting, **change))
            self.assertIn(words, str(e.exception))
        app.monitor.sites.code(self.id, address, "", True)
        far._report(s)
        self.assertIn("Make a new one there", far.error)
        far.disconnect()
        self.assertEqual((far.reporting["on"], os.path.exists(far.path)), (False, False))

    def test_plain_http_only_on_purpose(self):
        app, address = self.live(False)
        code, s = app.monitor.sites.code(self.id, address, ""), settings.current()
        with self.assertRaises(UserError) as e:
            self.far.sites.connect({"code": code}, s, time.time())
        self.assertIn("could read them", str(e.exception))
        self.far.sites.connect({"code": code, "plain": True}, s, time.time())
        self.assertIsNotNone(app.monitor.store.one("SELECT seen FROM site")["seen"])
        with self.assertRaises(UserError) as e:
            app.monitor.sites.connect({"code": code, "plain": True}, s, time.time())
        self.assertIn("was made here", str(e.exception))
        with mock.patch.object(sites.probe, "lookup", return_value="8.8.8.8"), self.assertRaises(UserError):
            self.far.sites.send({}, dict(s, offline=True), time.time())
        fake = http.server.HTTPServer(("127.0.0.1", 0), http.server.BaseHTTPRequestHandler)
        self.addCleanup(fake.server_close)
        threading.Thread(target=fake.handle_request, daemon=True).start()
        with self.assertRaises(UserError) as e:                                            # somebody else answers at the address
            self.far.sites.send({}, s, time.time(), dict(self.far.sites.reporting, address="http://127.0.0.1:%d" % fake.server_port))
        self.assertIn("no NetMedic with the right key", str(e.exception))


class Score(unittest.TestCase):
    def part(self, kind, status="healthy", day=100.0, name="X"):
        return {"part": kind, "name": name, "status": status, "day": day}

    def test_the_score_of_a_location(self):
        score = lambda *p: health.watched_score(p, 0)
        self.assertEqual(score()["score"], None)
        self.assertEqual((score(self.part("gateway"), self.part("internet"))["score"], score(self.part("gateway", "untested", None))["score"]), (100, None))
        r = score(self.part("gateway"), self.part("internet", "problem", 90.0))
        self.assertEqual((r["score"], r["grade"], r["deductions"][-1]["part"]), (20, "poor", "Limit"))
        self.assertEqual(score(self.part("gateway"), self.part("internet"), self.part("service", "problem"), self.part("service"))["score"], 49)
        r = score(self.part("gateway"), self.part("internet"), self.part("device", "problem", name="Printer"))
        self.assertEqual((r["score"], r["deductions"][0]["why"]), (77, "Printer does not answer"))                    # a printer is no reason for a limit
        r = score(self.part("gateway"), self.part("internet", "healthy", 99.0))
        self.assertEqual((r["score"], r["deductions"][0]["why"], r["untested"]), (88, "X was available for 99.00% of the last 24 hours", ["Name lookup", "Websites and services", "Important devices"]))


class Backup(Base):
    config = {"timezone": "Europe/Berlin", "monitor": False}
    PASSWORD = "a password for the file"

    def setUp(self):
        super().setUp()
        self.app = self.start()

    def start(self):
        app = web.App("a long password", self.dir)
        self.addCleanup(self.close, app.monitor)
        self.addCleanup(app.look.close)
        return app

    def fill(self):
        """Something of everything that people enter."""
        app, store = self.app, self.app.monitor.store
        self.set(site_name="Main office", monitor_interval=300)
        profiles.save(self.dir, {"name": "Shop", "type": "website", "address": "https://shop.example.com/"})
        devices.save(store, {"name": "Printer", "address": "192.0.2.50", "mac": "00:1a:2b:00:00:01", "schedule": {"days": [0], "from": "08:00", "to": "18:00"}}, now=START)
        devices.add_log(store, 1, "Ann", {"text": "New toner"}, START)
        app.monitor.sites.add({"name": "Berlin"}, START)
        app.accounts.save("Ann", "technician", "ann long password")
        app.accounts.set_second("Ann", "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567", 5)
        app.star("ping", {}, True)
        app.monitor.alerts._save(email=dict(alerts.EMAIL, on=True, host="mail.example.com", user="u", password="mail-secret", sender="a@example.com", to=["b@example.com"]), webhook=dict(alerts.WEBHOOK, on=True, url="https://hooks.example.com/token-secret", secret="hook-secret"),
                                 windows=[dict(alerts.clean_window({"name": "Update", "repeat": "daily", "start": "03:00", "minutes": 30}), id="ab")])
        os.makedirs(app.baselines.folder, exist_ok=True)
        settings.write_json(os.path.join(app.baselines.folder, "0123456789ab.json"), {"id": "0123456789ab", "name": "Good", "created": START, "author": "Ann", "healthy": True, "problems": [], "config": {}, "measured": {"parts": {}, "services": {}}})
        settings.write_json(os.path.join(app.history.folder, "0" * 16 + ".json"), {"id": "0" * 16, "title": "ping", "command": "ping", "started": START, "ended": START + 1, "code": 0, "owner": "Ann"})

    def state(self):
        s = self.app.backups.collect(True, True)
        s["history"] = sorted(s["history"])
        return json.loads(json.dumps(s))

    def bytes_of(self, path):
        with open(path, "rb") as f:
            return f.read()

    def content(self, name, password=None):
        """Everything in a backup as one text."""
        data = self.bytes_of(self.app.backups.path(name))
        with zipfile.ZipFile(io.BytesIO(backup.unseal(data, password) if password else data)) as z:
            return b"\n".join(z.read(n) for n in z.namelist())

    def test_there_and_back(self):
        self.fill()
        before, b = self.state(), self.app.backups
        name = b.make()
        text, key = self.content(name), before["sites"]["sites.json"][0]["key"]
        for secret in (b"mail-secret", b"token-secret", b"hook-secret", key.encode(), before["accounts"]["accounts.json"][0]["hash"].encode(), b"ABCDEFGHIJKLMNOP", b"a long password"):
            self.assertNotIn(secret, text)
        self.assertIn(b"New toner", text)
        self.assertEqual(os.stat(b.path(name)).st_mode & 0o777, 0o600)
        self.assertEqual([r["changes"] for r in b.preview(name)["parts"]], [[]] * 8)                             # nothing has changed yet
        store = self.app.monitor.store
        self.set(site_name="Elsewhere")
        profiles.delete(self.dir, next(iter(profiles.load(self.dir))))
        devices.save(store, {"name": "Scanner", "address": "192.0.2.50"}, 1)
        devices.save(store, {"name": "UPS"})
        self.app.monitor.sites.change(1, {"name": "Bonn"})
        self.app.accounts.save("Ann", "standard")
        self.app.accounts.save("Eve", "administrator", "eve long password")
        self.app.star("ping", {}, False)
        self.app.monitor.alerts._save(windows=[], webhook=dict(alerts.WEBHOOK))
        self.app.baselines.delete("0123456789ab")
        changed = self.state()
        p = {r["part"]: r for r in b.preview(name)["parts"]}
        self.assertEqual(p["settings"]["changes"], ["Name of this installation: Main office, now Elsewhere"])
        self.assertEqual((p["services"]["changes"], p["devices"]["changes"], p["sites"]["changes"]), (["Added: Shop"], ["Changed: Printer", "Removed: UPS"], ["Changed: Berlin"]))
        self.assertEqual((p["accounts"]["changes"], p["baselines"]["changes"]), (["Changed: Ann", "Removed: Eve"], ["Added: Good"]))
        self.assertEqual((p["alerts"]["changes"], len(p["alerts"]["warnings"])), (["Added: maintenance window Update"], 1))              # and that the webhook stays off
        self.assertEqual(self.state(), changed)                                            # looking changes nothing
        used = [k for k, _ in backup.PARTS if k in p and k != "history"]
        done = b.restore(name, used, None, "Ada")
        after = self.state()
        self.assertEqual({k: v for k, v in after.items() if k not in ("alerts", "history")}, {k: v for k, v in before.items() if k not in ("alerts", "history")})
        self.assertEqual((after["alerts"]["alerts.json"]["email"], after["alerts"]["alerts.json"]["webhook"]["on"]), (before["alerts"]["alerts.json"]["email"], False))                      # the webhook address is not known any more
        self.assertEqual([n["title"] for n in store.all("SELECT * FROM notice")], ["A backup was restored"])
        b.restore(done["safety"], used, None, "Ada")                  # and everything back, passwords included
        self.assertEqual(self.state(), changed)
        self.assertEqual(self.start().monitor.alerts.email["password"], "mail-secret")

    def test_roles_and_ways_to_sign_in(self):
        app, b = self.app, self.app.backups
        role = app.access.save_role({"name": "Help desk", "can": ["incidents"]})
        directory = {"on": True, "servers": ["dc1.example.test"], "user": "reader@example.test", "password": "directory-secret", "base": "DC=example,DC=test", "groups": [{"dn": "CN=Help,DC=example,DC=test", "role": role, "sites": [0]}]}
        app.access.save_directory(directory)
        app.access.save_rules({"idle_hours": 8})
        app.access.block("eve@example.test", True)
        app.accounts.save("Ann", role, "ann long password", {"sites": [0], "until": "2099-01-31", "blocked": True}, app.access.known)
        before, name = self.state()["accounts"], b.make()
        self.assertNotIn(b"directory-secret", self.content(name))
        self.assertEqual(next(r for r in b.preview(name)["parts"] if r["part"] == "accounts"), {"part": "accounts", "label": "Accounts, roles and ways to sign in", "changes": [], "warnings": []})
        app.accounts.save("Ann", "standard", None, {})
        app.access.save_directory({"groups": [{"dn": "CN=Help,DC=example,DC=test", "role": "administrator"}]})
        app.access.delete_role(role, [])
        app.access.save_rules({"idle_hours": 100})
        app.access.block("eve@example.test", False)
        p = next(r for r in b.preview(name)["parts"] if r["part"] == "accounts")
        self.assertEqual((p["changes"], p["warnings"]), (["Changed: Ann", "Added: role Help desk", "Rules for signing in", "Blocked names", "Signing in with a directory"], []))
        b.restore(name, ["accounts"], None, "Ada")
        self.assertEqual(self.state()["accounts"], before)                                 # the password is still known here
        self.assertEqual(self.start().access.directory["password"], "directory-secret")
        app.access.save_directory({"servers": ["dc2.example.test"], "password": "another-secret"})
        p = next(r for r in b.preview(name)["parts"] if r["part"] == "accounts")
        self.assertIn("Signing in with a directory will be turned off", p["warnings"][0])  # another server: its password is not sent to the one in the backup
        b.restore(name, ["accounts"], None, "Ada")
        self.assertEqual([app.access.directory[k] for k in ("on", "servers", "password")], [False, ["dc1.example.test"], ""])
        for bad in ({"roles": [{"id": "own-00000000", "name": "x", "can": ["accounts"]}]}, {"rules": {"tries": 1000}}, {"directory": {"verify": False}}, [], {"blocked": "x"}):
            self.refused(self.forge(name, files={"access.json": bad}), "is not valid")

    def test_accounts_of_a_backup_from_before_there_were_limits(self):
        self.app.accounts.save("Ann", "standard", "ann long password")
        name = self.app.backups.make()
        older = self.forge(name, lambda m: m.update(format=1), files={"accounts.json": [{"name": "Ann", "role": "technician"}]}, drop=("access.json",))
        self.app.access.save_rules({"idle_hours": 8})
        self.app.accounts.save("Ann", "standard", None, {"blocked": True, "sites": [0]})
        self.assertEqual(next(r for r in self.app.backups.preview(older)["parts"] if r["part"] == "accounts")["changes"], ["Changed: Ann"])
        self.app.backups.restore(older, ["accounts"], None, "Ada")
        self.assertEqual(self.app.accounts.list(), [{"name": "Ann", "role": "technician", "second": False, "blocked": True, "sites": [0]}])          # nobody gets in again by it
        self.assertEqual(self.app.access.rules["idle_hours"], 8)

    def test_only_some_parts(self):
        self.fill()
        name = self.app.backups.make()
        self.set(site_name="Elsewhere")
        devices.delete(self.app.monitor.store, 1)
        self.app.backups.restore(name, ["devices"], None, "Ada")
        self.assertEqual((settings.current()["site_name"], self.app.monitor.store.one("SELECT name FROM device")["name"]), ("Elsewhere", "Printer"))
        for bad in ([], ["history"], ["nonsense"], "devices", None):
            self.assertRaises(UserError, self.app.backups.restore, name, bad, None, "Ada")
        self.assertRaises(UserError, self.app.backups.restore, "../x.zip", ["devices"], None, "Ada")

    def test_the_history(self):
        self.set(monitor=True)
        m = self.app.monitor
        with mock.patch.object(m, "_test"):
            m.sync(settings.current(), START)
        self.feed(m, "gateway", "++---+++")
        m.sites.add({"name": "Berlin"}, START)
        m.alerts.webhook = dict(alerts.WEBHOOK, on=True, url="http://127.0.0.1:9/")
        m.alerts.queue("problem", "Old message", "x", START)
        key, name = m.store.one("SELECT key FROM site")["key"], self.app.backups.make(history=True)
        with zipfile.ZipFile(self.app.backups.path(name)) as z:
            self.assertNotIn(key.encode(), z.read("history/monitor.db"))
        self.feed(m, "gateway", "---+++", START + 9000)
        devices.save(m.store, {"name": "New one"})
        p = next(r for r in self.app.backups.preview(name)["parts"] if r["part"] == "history")
        self.assertIn("from 15 Jan 2027 to 15 Jan 2027", p["changes"][0])
        self.app.backups.restore(name, ["history"], None, "Ada")
        self.assertEqual([m.store.one("SELECT count(*) AS n FROM " + t)["n"] for t in ("sample", "cases", "device", "site")], [8, 1, 1, 1])                                                # the devices are a part of their own
        self.assertEqual((m.store.one("SELECT key FROM site")["key"], m.store.one("SELECT next FROM message")["next"]), (key, None))              # no old message is sent again
        with mock.patch.object(m, "_test"):
            m.sync(settings.current(), START + 20000)
        self.feed(m, "gateway", "+++", START + 20000)
        self.assertEqual(m.store.one("SELECT count(*) AS n FROM sample")["n"], 11)
        self.app.backups.restore(next(x["name"] for x in self.app.backups.list() if x["kind"] == "safety"), ["history"], None, "Ada")
        self.assertEqual(m.store.one("SELECT count(*) AS n FROM cases")["n"], 2)

    def forge(self, name, change=None, files=None, drop=()):
        """A copy of a backup with something different in it, and a list of contents that fits."""
        where = os.path.join(self.app.backups.folder, "netmedic-upload-20270101-0000%02d.zip" % len(os.listdir(self.app.backups.folder)))
        with zipfile.ZipFile(self.app.backups.path(name)) as z:
            all_files = {n: z.read(n) for n in z.namelist() if n not in drop}
        m = json.loads(all_files.pop("manifest.json").decode())
        for n, data in (files or {}).items():
            all_files[n] = data if isinstance(data, bytes) else json.dumps(data).encode()
        m["files"] = {n: {"size": len(d), "sha256": hashlib.sha256(d).hexdigest()} for n, d in all_files.items()}
        if change:
            change(m)
        with zipfile.ZipFile(where, "w") as z:
            for n, d in dict(all_files, **{"manifest.json": json.dumps(m).encode()}).items():
                z.writestr(n, d)
        return os.path.basename(where)

    def refused(self, name, words, **more):
        with self.assertRaises(UserError) as e:
            self.app.backups.preview(name, **more)
        self.assertIn(words, str(e.exception))

    def test_damaged_and_strange_files(self):
        self.fill()
        b, before = self.app.backups, self.state()
        name = b.make()
        self.assertEqual(len(b.preview(self.forge(name))["parts"]), 8)
        data = self.bytes_of(b.path(name))
        where = os.path.join(b.folder, "netmedic-upload-20260101-000000.zip")
        for bad in (data[:len(data) // 2], b"", b"PK\x03\x04 nothing", data[:200] + bytes([data[200] ^ 1]) + data[201:]):
            with open(where, "wb") as f:
                f.write(bad)
            self.assertRaises(UserError, b.preview, os.path.basename(where))
        self.refused(self.forge(name, lambda m: m["files"]["settings.json"].update(sha256="0" * 64)), "settings.json is not as it was")
        self.refused(self.forge(name, lambda m: m.update(format=7, version="9.0")), "NetMedic 9.0, which is newer")
        self.refused(self.forge(name, lambda m: m["files"].pop("settings.json")), "not complete")
        self.refused(self.forge(name, lambda m: m.update(program="x")), "not a backup of NetMedic")
        for strange in ("../../etc/passwd", "/etc/passwd", "password", "baselines/../x.json", "history/runs/x.json", "SETTINGS.json"):
            self.refused(self.forge(name, files={strange: {}}), "does not belong there")
        for n, value in (("settings.json", {"monitor_interval": -5}), ("settings.json", []), ("services.json", [{"id": "x"}]), ("services.json", [{"id": "0123456789ab", "name": "x", "type": "website", "address": "file:///etc/passwd"}]), ("accounts.json", [{"name": "administrator", "role": "administrator"}]),
                         ("accounts.json", [{"name": "x", "role": "root"}]), ("accounts.json", [{"name": "x", "role": "standard", "hash": "0", "salt": "0", "rounds": 1}]), ("devices.json", {"devices": [{"id": 1}], "log": []}), ("sites.json", [{"id": 1, "name": "", "text": "", "department": "", "created": 1}]), ("alerts.json", {"email": 5}),
                         ("alerts.json", {"webhook": {"on": True, "url": "file:///x"}}), ("baselines/0123456789ab.json", {"id": "other"}), ("favorites.json", {"a": 1})):
            self.refused(self.forge(name, files={n: value}), "is not valid")
        strange = b.preview(self.forge(name, files={"settings.json": {"from_the_future": 1}}))
        self.assertIn("from_the_future", strange["notes"][0])
        with mock.patch.object(backup, "MAX_JSON", 50):
            self.refused(name, "too large")
        self.assertEqual(self.state(), before)
        self.assertEqual([n for n in os.listdir(b.folder) if not backup.NAME.match(n)], [])                     # no temporary files are left

    def test_the_history_of_other_versions(self):
        b = self.app.backups
        name, folder = b.make(history=True), tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        old_file(folder)
        data = self.bytes_of(os.path.join(folder, "monitor.db"))
        older = self.forge(name, lambda m: m.update(schema=1), {"history/monitor.db": data})
        self.assertIn("15 Jan 2027", next(r for r in b.preview(older)["parts"] if r["part"] == "history")["changes"][0])
        b.restore(older, ["history"], None, "Ada")
        self.assertEqual(self.app.monitor.store.one("SELECT count(*) AS n FROM cases")["n"], 2)
        self.refused(self.forge(name, lambda m: m.update(schema=99)), "newer NetMedic")
        self.refused(self.forge(name, files={"history/monitor.db": b"no database"}), "damaged")

    def test_a_restore_that_fails_is_undone(self):
        self.fill()
        name = self.app.backups.make()
        self.set(site_name="Elsewhere")
        devices.save(self.app.monitor.store, {"name": "UPS"})
        before, real, calls = self.state(), profiles._store, []

        def once(*a):
            calls.append(1)
            if len(calls) == 1:
                raise UserError("the disk is full")
            return real(*a)
        with mock.patch.object(backup.profiles, "_store", once), self.assertRaises(UserError) as e:
            self.app.backups.restore(name, ["settings", "devices", "services"], None, "Ada")
        self.assertIn("put back as it was: the disk is full", str(e.exception))
        self.assertEqual(self.state(), before)

    @unittest.skipUnless(backup.Fernet, "the package cryptography is not installed")
    def test_encrypted_with_passwords(self):
        self.fill()
        b, before = self.app.backups, self.state()
        for bad in (dict(private=True), dict(password="short"), dict(private=True, password="x" * 11)):
            self.assertRaises(UserError, b.make, **bad)
        name = b.make(private=True, password=self.PASSWORD)
        raw = self.bytes_of(b.path(name))
        self.assertTrue(name.endswith(".nmb") and raw.startswith(backup.MAGIC) and b"Printer" not in raw and b"settings.json" not in raw)
        self.assertIn(b"mail-secret", self.content(name, self.PASSWORD))
        self.refused(name, "Enter its password")
        self.refused(name, "password is wrong", password="another password")
        with open(b.path(name), "ab") as f:
            f.write(b"x")
        self.refused(name, "password is wrong", password=self.PASSWORD)
        name = b.make(private=True, password=self.PASSWORD)
        self.app.accounts.delete("Ann")
        self.app.monitor.alerts._save(email=dict(alerts.EMAIL))
        self.app.monitor.sites.remove(1)
        b.restore(name, ["accounts", "alerts", "sites"], self.PASSWORD, "Ada")
        self.assertEqual({k: v for k, v in self.state().items() if k != "history"}, {k: v for k, v in before.items() if k != "history"})

    @unittest.skipUnless(backup.Fernet, "cryptography is not installed")
    def test_every_change_of_an_encrypted_file_is_refused(self):
        """Whatever its length: the encrypted text ends with no, one or two signs that fill it up."""
        ends = set()
        for size in (10, 26, 42):
            data = b"c" * size
            sealed = backup.seal(data, self.PASSWORD)
            half = len(sealed) // 2
            ends.add(len(sealed) - len(sealed.rstrip(b"=")))
            self.assertEqual(backup.unseal(sealed, self.PASSWORD), data)
            for changed in (sealed + b"x", sealed + b"=", sealed + b"\n", sealed + b"AAAA", sealed[:-4], sealed[:half] + (b"A" if sealed[half:half + 1] != b"A" else b"B") + sealed[half + 1:]):
                with self.assertRaisesRegex(UserError, "password is wrong, or the file was changed"):
                    backup.unseal(changed, self.PASSWORD)
        self.assertEqual(ends, {0, 1, 2})

    def test_without_the_library(self):
        with mock.patch.object(backup, "Fernet", None):
            with self.assertRaises(UserError) as e:
                self.app.backups.make(private=True, password=self.PASSWORD)
            self.assertIn("python3-cryptography", str(e.exception))
            self.assertFalse(self.app.backups.view()["encryption"])
            self.assertTrue(self.app.backups.make())

    def test_by_schedule(self):
        b, day = self.app.backups, localtime.moment(2027, 1, 20, 12)
        self.assertIsNone(b.due(settings.current(), day))
        self.set(backup_every=1, backup_time="02:30", backup_keep=9)
        s = settings.current()
        self.assertEqual(b.due(s, day), localtime.moment(2027, 1, 20, 2, 30))              # there is none yet: now
        for n in range(4):
            name = b.make("auto")
            os.utime(b.path(name), (day - 9000 + n, day - 9000 + n))
        self.set(backup_keep=2)
        b.make("manual")
        self.assertEqual(sorted(x["kind"] for x in b.list()), ["auto", "auto", "manual"])        # what somebody made by hand stays
        self.assertEqual(b.due(s, day), localtime.moment(2027, 1, 21, 2, 30))
        self.set(backup_every=7)
        self.assertEqual(b.due(settings.current(), day), localtime.moment(2027, 1, 25, 2, 30))
        self.assertEqual(b.due(settings.current(), day + 6 * 86400), localtime.moment(2027, 1, 25, 2, 30))
        with mock.patch.object(b, "make", side_effect=UserError("the disk is full")):
            b._scheduled(s)
        n = self.app.monitor.store.one("SELECT title, body, severity FROM notice")
        self.assertEqual((n["title"], n["severity"], b.error), ("The scheduled backup failed", "problem", "the disk is full"))
        self.assertIn("tries again in an hour", n["body"])
        self.assertGreater(b.next_try, time.time() + 3000)

    def test_what_was_left_behind(self):
        b = self.app.backups
        b.make()
        os.mkdir(os.path.join(b.folder, "check-abcdefgh"))
        for n in ("netmedic-manual-20270101-000000.zip.part", "netmedic-manual-20270101-000000.zip.db.part", "somebody.txt"):
            open(os.path.join(b.folder, n), "w").close()
        backup.Backups(self.app)
        self.assertEqual(len(os.listdir(b.folder)), 2)                                     # the backup, and the file that is not ours


class System(Base):
    def setUp(self):
        super().setUp()
        self.addCleanup(journal.use, None)
        journal._memory.clear()
        self.app = web.App("a long password", self.dir)
        self.addCleanup(self.close, self.app.monitor)

    def rows(self, now=START):
        return {r["key"]: r for r in system.view(self.app, now)["rows"]}

    def test_a_new_installation_is_not_ill(self):
        self.set(monitor=False)
        r = self.rows()
        self.assertEqual({k: r[k]["status"] for k in ("monitoring", "backup", "database", "journal")}, {"monitoring": "untested", "backup": "untested", "database": "healthy", "journal": "healthy"})
        self.assertNotIn("sites", r)
        self.assertNotIn("messages", r)
        d = system.view(self.app, START)
        self.assertGreater(d["disk"]["free"], 0)
        self.assertEqual(d["stored"]["backups"], 0)

    def test_what_can_be_wrong(self):
        m = self.app.monitor
        with mock.patch.object(m, "_test"):
            m.sync(settings.current(), START)
        self.assertEqual(self.rows()["monitoring"]["value"], "Starting")
        end = self.feed(m, "gateway", "++-")
        m.beat, m.tested = end, None                                                       # as after a restart: the history knows it
        r = self.rows(end + 60)
        self.assertEqual((r["monitoring"]["status"], r["monitoring"]["text"], r["check"]["value"]), ("healthy", "It watches 2 parts.", "2 min ago"))
        self.assertIn("good result: 3 min ago", r["check"]["text"])
        self.assertEqual(self.rows(end + 300)["monitoring"]["status"], "problem")           # it hangs
        with mock.patch.object(system, "STARTED", START - 9000):
            self.assertEqual(self.rows(end + 2000)["check"]["status"], "attention")
        m.sites.add({"name": "Berlin"}, START)
        self.assertEqual((self.rows()["sites"]["status"], self.rows()["sites"]["value"]), ("attention", "0 of 1"))
        with mock.patch.object(system.shutil, "disk_usage", return_value=mock.Mock(free=50 << 20, total=8 << 30)):
            r = self.rows()["storage"]
            self.assertEqual((r["status"], r["value"]), ("problem", "50 MB"))
        with mock.patch.object(m.store, "size", return_value=199 << 20):
            self.assertIn("oldest history is deleted", self.rows()["database"]["text"])
        with mock.patch("sys.stderr"):
            journal.note("backup", "the disk is full", now=START)
        self.assertEqual((self.rows()["journal"]["status"], self.rows()["journal"]["value"], self.rows(START + 90000)["journal"]["status"]), ("problem", "1", "healthy"))
        self.set(backup_every=1)
        self.app.backups.error = "the disk is full"
        self.assertEqual((self.rows()["backup"]["status"], self.rows()["backup"]["value"]), ("problem", "Never"))
        self.app.backups.error = None
        made = os.stat(os.path.join(self.app.backups.folder, self.app.backups.make())).st_mtime
        self.assertEqual((self.rows(made + 1)["backup"]["value"], self.rows(made + 5 * 86400)["backup"]["status"]), ("just now", "attention"))
        m.problem = "The history file is damaged"
        self.assertEqual((system.view(self.app, START)["status"], self.rows()["monitoring"]["text"]), ("problem", "The history file is damaged"))


class Setup(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        patch = mock.patch.dict(os.environ, {"NETMEDIC_DATA": self.dir})
        patch.start()
        self.addCleanup(patch.stop)

    def start(self):
        app = web.App("a long password", self.dir)
        self.addCleanup(journal.use, None)
        self.addCleanup(lambda: app.monitor.store and app.monitor.store.close())
        return app

    def test_only_a_fresh_installation_asks(self):
        app = self.start()
        self.assertEqual(app.wizard.state, "open")
        settings.save(os.path.join(self.dir, "settings.json"), {"site_name": "Office"})
        self.assertEqual(self.start().wizard.state, "open")                                # not finished before the restart
        app.wizard.set("later")
        self.assertEqual(self.start().wizard.state, "later")
        self.assertRaises(UserError, app.wizard.set, "nonsense")
        self.assertEqual(app.about({"name": "Sam", "role": "standard"})["setup"], None)
        self.assertEqual(app.about({"name": "Ada", "role": "administrator"})["setup"], "later")
        os.unlink(app.wizard.path)
        self.assertEqual(self.start().wizard.state, "done")                                # an update of an installation that is in use

    def test_the_test_of_the_configuration(self):
        app = self.start()
        settings.save(os.path.join(self.dir, "settings.json"), {"internet_targets": ["127.0.0.1"]})
        profiles.save(self.dir, {"name": "Shop", "type": "website", "address": "https://shop.example.com/"})
        good, bad = monitoring._result(True, "it answers", 5.0), monitoring._result(False, "no answer")
        with mock.patch.object(wizard.monitoring, "check_gateway", return_value=good), mock.patch.object(wizard.monitoring, "check_internet", side_effect=OSError("odd")), \
             mock.patch.object(wizard.monitoring, "check_dns", return_value=good), mock.patch.object(wizard.monitoring, "check_service", return_value=bad):
            r = wizard.test(app)
            got = {x["name"]: x["status"] for x in r["rows"]}
            self.assertEqual((r["status"], got["Router"], got["Internet"], got["Shop"], got["Messages"], got["Monitoring"]), ("problem", "healthy", "untested", "problem", "untested", "untested"))
            settings.save(os.path.join(self.dir, "settings.json"), {"offline": True})
            self.assertNotIn("Internet", {x["name"] for x in wizard.test(app)["rows"]})


class Journal(Base):
    def test_errors_are_kept_and_counted(self):
        self.addCleanup(journal.use, None)
        with mock.patch("sys.stderr"):
            m = self.monitor()
            for n in range(3):
                journal.note("test", "it failed, token=abcdef123456", now=START + n)
            try:
                raise ValueError("odd")
            except ValueError:
                journal.trouble("monitoring")
        got = journal.entries()
        self.assertEqual([(e["source"], e["count"], e["level"]) for e in got if e["source"] == "test"], [("test", 3, "error")])
        self.assertNotIn("abcdef123456", json.dumps(got))
        self.assertTrue(any(re.match(r"ValueError: odd \(test_manage.py line \d+\)", e["text"]) for e in got))
        with mock.patch.object(m.store, "write", side_effect=store.StoreError("full")), mock.patch("sys.stderr"):
            journal.note("history", "the disk is full")                                    # it never raises


if __name__ == "__main__":
    unittest.main()
