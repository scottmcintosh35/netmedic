#!/usr/bin/env python3
"""Incidents, notifications, early warnings, devices, locations, backups and the calendar, without a network."""
import json
import os
import re
import shutil
import sqlite3
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from netmedic import incidents, journal, monitoring, profiles, reports, settings, store  # noqa: E402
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
