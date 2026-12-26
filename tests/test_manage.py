#!/usr/bin/env python3
"""Incidents, notifications, early warnings, devices, locations, backups and the calendar, without a network."""
import http.server
import json
import os
import re
import shutil
import sqlite3
import sys
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from netmedic import early, incidents, journal, localtime, monitoring, notices, profiles, reports, settings, store, summaries  # noqa: E402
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
        for name in ("links", "history", "baseline"):
            m.early._run(name, settings.current())
        self.assertEqual([e for e in journal.entries() if e["source"] == "early warnings"], [])
        profiles.delete(self.dir, next(iter(profiles.load(self.dir))))
        m.early._certificates(settings.current(), self.NOW + 120)
        self.assertEqual((m.store.all("SELECT * FROM certificate"), m.store.all("SELECT * FROM warning WHERE ended IS NULL")), ([], []))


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
