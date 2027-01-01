#!/usr/bin/env python3
"""The reports: every kind in every form and period, the numbers against the database, who may read what, what is left out for others, and the letterhead."""
import base64
import csv
import hashlib
import html
import http.client
import io
import json
import os
import re
import sqlite3
import struct
import subprocess
import sys
import time
import unittest
import zlib

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netmedic import reportdraw, reporting  # noqa: E402
from test_signin import Helpers  # noqa: E402

KINDS = ["executive", "daily", "weekly", "monthly", "incident", "location", "device", "inventory", "certificates", "warranty", "interfaces", "tickets", "outages", "changes", "infrastructure", "phones", "phone-problems", "phone-quality"]
SERIAL, ASSET, ADDRESS, NAME = "SN-SW-0001", "A-0107", "192.0.2.2", "Server room switch"          # of the switch in seed_links.py


def png(wide=60, high=20):
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))          # noqa: E731
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", wide, high, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(b"".join(b"\0" + b"\x10\x6e\x5a" * wide for _ in range(high)))) + chunk(b"IEND", b"")


class ColumnDescriptions(unittest.TestCase):
    def test_quiet_month_and_one_active_day(self):
        rows = [{"label": "Day %d" % day, "value": 0} for day in range(1, 31)]
        chart = {"shape": "columns", "rows": rows}
        self.assertEqual(reportdraw.said(chart), ["No events recorded during this period."])
        rows[6]["value"] = 3
        self.assertEqual(reportdraw.said(chart), ["Day 7: 3"])
        self.assertEqual(reportdraw.said(dict(chart, rows=rows[:12]))[0], "Day 1: 0")

    def test_missing_samples_are_distinct_from_zero(self):
        rows = [{"label": str(h), "value": None} for h in range(24)]
        chart = {"shape": "columns", "rows": rows, "unit": "ms"}
        self.assertEqual(reportdraw.said(chart), ["No data available for this period."])
        rows[0]["value"] = 0
        self.assertEqual(reportdraw.said(chart)[:2], ["0: 0 ms", "1: -"])


class Reports(Helpers):
    @classmethod
    def launch(cls):
        root = os.path.dirname(os.path.abspath(__file__))
        subprocess.run([sys.executable, os.path.join(root, "seed_history.py"), cls.dir, "60"], check=True, stdout=subprocess.DEVNULL)
        cls.sim = subprocess.Popen([sys.executable, os.path.join(root, "seed_links.py"), cls.dir, "300"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        for line in cls.sim.stdout:
            if line.startswith("NETMEDIC_"):
                name, _, value = line.strip().partition("=")
                os.environ[name] = value
            if line.startswith("ready"):
                break
        db = sqlite3.connect(os.path.join(cls.dir, "monitor.db"))
        with db:
            db.execute("UPDATE device SET name = '=1+2|calc' WHERE name = 'Front office PC 1'")
        db.close()
        super().launch()
        cls.switch = cls.db("SELECT id FROM device WHERE name = ?", NAME)[0][0]

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls.sim.kill()
        cls.sim.communicate()

    @classmethod
    def db(cls, sql, *values):
        db = sqlite3.connect(os.path.join(cls.dir, "monitor.db"), timeout=10)
        try:
            return db.execute(sql, values).fetchall()
        finally:
            db.close()

    def report(self, key, cookie=None, **query):
        return self.ok("GET", "/api/reports/%s?%s" % (key, "&".join("%s=%s" % x for x in query.items())), cookie=cookie)

    def text(self, key, cookie=None, **query):
        status, data, head = self.call("GET", "/api/reports/%s?%s" % (key, "&".join("%s=%s" % x for x in query.items())), None, cookie or self.cookie)
        self.assertEqual(status, 200, data)
        return data.decode(), head.headers

    def section(self, report, title):
        return next((s for s in report["sections"] if s.get("title") == title), None)

    def figure(self, report, label):
        return next((f["text"] for s in report["sections"] if s["type"] == "figures" for f in s["rows"] if f["label"] == label), None)

    def kinds(self, cookie=None):
        return {k["id"]: k for k in self.ok("GET", "/api/reports", cookie=cookie)["kinds"]}

    def test_every_kind_in_every_period_and_form(self):
        self.assertEqual([k for k in reporting.kinds() if not k.startswith(("virt-", "meraki-"))], KINDS)          # those have a test file of their own
        mine = self.kinds()
        self.assertEqual(sorted(mine), sorted(KINDS))
        for key, k in mine.items():
            for period in k["periods"] or [""]:
                more = {"period": period} if period else {}
                if period == "day":
                    more["date"] = time.strftime("%Y-%m-%d", time.localtime(time.time() - 5 * 86400))
                if period == "custom":
                    more.update({"from": time.strftime("%Y-%m-%d", time.localtime(time.time() - 20 * 86400)), "to": time.strftime("%Y-%m-%d", time.localtime(time.time() - 10 * 86400))})
                with self.subTest(key=key, period=period):
                    r = self.report(key, appendix=1, **more)
                    titles = [s.get("title") for s in r["sections"]]
                    for want in ("Summary", "Important findings", "What this report is based on"):
                        self.assertIn(want, titles)
                    self.assertEqual((r["sections"][0]["type"], r["sections"][0]["rows"][0][0]), ("pairs", "Period" if period else "As of"))
                    self.assertTrue(self.section(r, "Summary")["text"].endswith("."), self.section(r, "Summary"))
                    self.assertGreater(r["created"], time.time() - 60)
                    for form, start in (("text", "NetMedic"), ("html", "<!doctype html>"), ("json", "{")) + ((("csv", "\ufeff"),) if r["table"] else ()):
                        data, head = self.text(key, appendix=1, format=form, download=1, **more)
                        self.assertTrue(data.lower().startswith(start.lower()), (form, data[:40]))
                        self.assertIn("attachment", head["Content-Disposition"])
                        self.assertNotIn("None", re.sub(r"<style>.*?</style>", "", data, flags=re.S) if form != "json" else "")

    def test_serial_numbers_of_the_warranty_report_are_private(self):
        for hide in (0, 1):
            data = self.text("warranty", format="csv", download=1, hide=hide)[0]
            self.assertIn("PC-FRONT-1", data)
            self.assertEqual("EXC7010A" in data, not hide)
            self.assertEqual("Serial number" in data, not hide)

    def test_the_bars_of_a_chart_have_one_scale(self):
        for key in self.kinds():
            for s in self.report(key, appendix=1)["sections"]:
                if s["type"] == "chart" and s["data"]["shape"] == "bars":
                    self.assertGreaterEqual(s["data"].get("max", 0), max(x["value"] or 0 for x in s["data"]["rows"]), "%s: %s" % (key, s["title"]))
        r = self.report("inventory")
        self.assertEqual(sum(int(self.figure(r, x) or 0) for x in ("Online", "Offline", "Off as expected", "Not known", "Never seen")), int(self.figure(r, "Devices")), "every device has one state")

    def test_the_numbers_are_those_of_the_history(self):
        now = time.time()
        first = time.mktime(time.strptime(time.strftime("%Y-%m-%d", time.localtime(now - 29 * 86400)), "%Y-%m-%d"))
        r = self.report("incident", period="30d")
        want = self.db("SELECT COUNT(*) FROM cases WHERE planned = 0 AND start < ? AND ifnull(end, 9e15) > ?", now, first)[0][0]
        self.assertGreater(want, 3)
        self.assertEqual(self.figure(r, "Incidents"), str(want))
        rows = list(csv.reader(io.StringIO(self.text("incident", period="30d", format="csv")[0].lstrip("\ufeff"))))
        self.assertEqual(len(rows) - 1, want, "the table for spreadsheets has all of them")
        self.assertEqual({int(x[0]) for x in rows[1:]}, {x[0] for x in self.db("SELECT id FROM cases WHERE planned = 0 AND start < ? AND ifnull(end, 9e15) > ?", now, first)})
        self.assertEqual(self.figure(self.report("inventory"), "Devices"), str(self.db("SELECT COUNT(*) FROM device WHERE state = 'known'")[0][0]))
        one = self.db("SELECT id, start, end FROM cases WHERE planned = 0 AND end IS NOT NULL AND end - start > 1800 ORDER BY id DESC LIMIT 1")[0]
        r = self.report("incident", incident=one[0])
        self.assertIn("#%d" % one[0], [x[1] for x in r["sections"][0]["rows"]])
        self.assertTrue(self.figure(r, "Duration"))

    def test_a_part_that_was_not_watched_is_named(self):
        r = self.report("executive", period="custom", **{"from": time.strftime("%Y-%m-%d", time.localtime(time.time() - 200 * 86400)), "to": time.strftime("%Y-%m-%d", time.localtime(time.time() - 190 * 86400))})
        self.assertEqual(r["status"], "untested", "nothing recorded is not the same as healthy")
        based = " ".join(self.section(r, "What this report is based on")["rows"])
        self.assertIn("did not watch", based)
        self.assertNotIn("100%", json.dumps(r))

    def test_periods_that_make_no_sense_are_refused(self):
        day = lambda n: time.strftime("%Y-%m-%d", time.localtime(time.time() + n * 86400))          # noqa: E731
        for query in ("period=never", "period=day&date=2026-02-30", "period=day&date=%s" % day(3), "period=custom&from=%s&to=%s" % (day(-1), day(-5)), "period=custom&from=%s&to=%s" % (day(2), day(5)), "period=custom&from=%s&to=%s" % (day(-800), day(-1)),
                      "period=custom", "site=9999", "site=x"):
            self.refused("GET", "/api/reports/executive?" + query)
        for query in ("device=99999", "device=x"):
            self.assertIn(self.call("GET", "/api/reports/device?" + query, None, self.cookie)[0], (400, 404))
        self.assertIn(self.call("GET", "/api/reports/incident?incident=999999", None, self.cookie)[0], (400, 404))
        for path in ("/api/reports/nothing", "/api/reports/executive/more"):
            self.assertEqual(self.call("GET", path, None, self.cookie)[0], 404)
        self.assertEqual(self.call("GET", "/api/reports", None, "netmedic=wrong")[0], 401)

    def test_what_leaves_the_house_has_no_private_details(self):
        for form in ("json", "text", "html", "csv"):
            hidden, shown = [self.text("device", device=self.switch, appendix=1, hide=h, format=form, download=1)[0] for h in (1, 0)]
            with self.subTest(form=form):
                for secret in (SERIAL, ASSET, ADDRESS):
                    self.assertNotIn(secret, hidden)
                if form != "csv":
                    self.assertIn(SERIAL, shown)
        self.assertNotIn(SERIAL, self.text("inventory", hide=1, format="csv")[0])
        self.assertIn(SERIAL, self.text("inventory", hide=0, format="csv")[0])
        self.assertTrue(self.ok("GET", "/api/reports")["hide"], "leaving them out is what happens when nobody chooses")
        self.assertNotIn(SERIAL, self.text("inventory", format="csv")[0])

    def test_who_may_read_which(self):
        self.add("Rita")
        rita = self.enter("Rita")
        mine = self.kinds(rita)
        self.assertNotIn("inventory", mine)
        self.assertNotIn("device", mine)
        self.assertIn("executive", mine)
        for key in ("inventory", "device"):
            self.refused("GET", "/api/reports/" + key, cookie=rita, code=403)
        text = self.text("incident", rita, period="30d", appendix=1, hide=0, format="text")[0]          # whoever has no right to technical details does not get them by asking for them
        self.assertNotIn("TECHNICAL APPENDIX", text)
        self.assertNotRegex(text, r"\b192\.0\.2\.\d+")

    def test_a_person_of_one_location_reads_only_about_that_one(self):
        site, name = self.db("SELECT id, name FROM site ORDER BY id LIMIT 1")[0]
        others = [x[0] for x in self.db("SELECT name FROM site WHERE id != ?", site)] + ["Front Office Printer", "Company Email"]
        self.add("Lea", "technician", sites=[site])
        lea = self.enter("Lea")
        d = self.ok("GET", "/api/reports", cookie=lea)
        self.assertEqual([x["name"] for x in d["sites"]], [name])
        for k in d["kinds"]:
            text = self.text(k["id"], lea, appendix=1, hide=0, format="text")[0]
            with self.subTest(kind=k["id"]):
                for other in others:
                    self.assertNotIn(other, text)
        self.assertNotIn("inventory", [k["id"] for k in d["kinds"]])
        foreign = self.db("SELECT id FROM cases WHERE site = 0 AND planned = 0 AND part != 'site' LIMIT 1")[0][0]
        self.assertIn(self.call("GET", "/api/reports/incident?incident=%d" % foreign, None, lea)[0], (400, 403, 404))
        self.refused("GET", "/api/reports/location?site=0", cookie=lea)
        listed = self.ok("GET", "/api/reports?for=incident", cookie=lea)["incidents"]
        self.assertEqual({x["id"] for x in listed} - {x[0] for x in self.db("SELECT id FROM cases WHERE site = ? OR root = ?", site, "site:%d" % site)}, set())

    def test_a_spreadsheet_gets_no_formulas(self):
        rows = list(csv.reader(io.StringIO(self.text("inventory", format="csv")[0].lstrip("\ufeff"))))
        names = [x[rows[0].index("Name")] for x in rows[1:]]
        self.assertIn("'=1+2|calc", names)
        for row in rows:
            for cell in row:
                self.assertNotRegex(cell, r"^[=+@\t\r]")
        self.assertEqual(self.call("GET", "/api/reports/device?format=csv&device=%d" % self.switch, None, self.cookie)[0], 200)

    def test_the_letterhead_and_the_policy_of_the_page(self):
        plain, head = self.text("executive", format="html")
        self.assertNotIn("Example Organization", plain)
        self.ok("POST", "/api/brand", {"organization": "Example <Organization>", "accent": "#106e5a", "report_header": "Information Technology", "report_footer": "For internal use"})
        self.addCleanup(self.ok, "DELETE", "/api/brand")
        status, data, _ = self.call("POST", "/api/brand/logo", png(), self.cookie)
        if status != 200:                                                           # the helper sends only JSON: the picture goes with a request of its own
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
            c.request("POST", "/api/brand/logo", png(), {"X-Netmedic": "1", "Cookie": self.cookie, "Content-Type": "image/png"})
            self.assertEqual(c.getresponse().status, 200)
        page, head = self.text("executive", format="html")
        for want in ("Example &lt;Organization&gt;", "Information Technology", "For internal use", "data:image/png;base64,", "#106e5a", "Made by NetMedic"):
            self.assertIn(want, page)
        self.assertNotIn("<Organization>", page)
        rule = head["Content-Security-Policy"]
        for block in re.findall(r"<style>(.*?)</style>", page, re.S):                 # every style and script of the page is allowed by its fingerprint, and nothing else
            self.assertIn("'sha256-%s'" % base64.b64encode(hashlib.sha256(block.encode()).digest()).decode(), rule)
        self.assertNotIn("unsafe", rule)
        self.assertNotRegex(page, r"(src|href)=\"https?:")
        self.assertIn("For internal use", self.call("GET", "/api/reports/daily?format=html", None, self.cookie)[1].decode())

    def test_long_tables_are_short_only_in_the_preview(self):
        rows = [["%d" % n] for n in range(250)]
        r = reporting.preview({"sections": [{"type": "table", "title": "x", "headers": ["a"], "rows": rows}, {"type": "text", "text": "y"}], "values": {"headers": ["a"], "rows": rows}})
        self.assertEqual((len(r["sections"][0]["rows"]), r["values"], r["table"]), (100, None, True))
        self.assertIn("first 100 of 250", r["sections"][0]["note"])


class Drawings(unittest.TestCase):
    def test_the_charts_say_the_same_in_words(self):
        lines = {"shape": "lines", "unit": "ms", "start": 0, "end": 7200, "series": [{"name": "Router", "points": [[0, 1.0], [3600, None], [7200, 3.0]]}, {"name": "A <b>", "points": [[0, 5], [7200, 5]]}]}
        svg = reportdraw.draw(lines, html.escape)
        self.assertIn("Router: on average 2 ms, lowest 1 ms, highest 3 ms", svg)
        self.assertIn("A &lt;b&gt;", svg)
        self.assertNotIn("<b>", svg)
        self.assertNotIn("style=", svg, "the policy of the page forbids styles inside a tag")
        self.assertIn("stroke-dasharray", svg, "the second line differs by more than its color")
        columns = {"shape": "columns", "unit": "", "rows": [{"date": "2026-12-01", "value": 0}, {"date": "2026-12-02", "value": 3}, {"date": "2026-12-03", "value": None}]}
        self.assertEqual(reportdraw.said(columns), ["Dec 1: 0", "Dec 2: 3", "Dec 3: -"])
        bars = {"shape": "bars", "unit": "%", "max": 100, "rows": [{"name": "X", "value": 99.996, "text": "one"}]}
        self.assertEqual(reportdraw.said(bars), ["X: 99.996% (one)"], "nearly 100% is not 100%")

    def test_small_and_large_values_keep_their_meaning(self):
        self.assertEqual([reportdraw.amount(v, "%") for v in (0, 0.02, 0.4, 39.6, 99.999, 100)], ["0%", "<0.1%", "0.4%", "39.6%", "99.999%", "100%"])


if __name__ == "__main__":
    unittest.main()
