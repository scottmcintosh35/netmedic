#!/usr/bin/env python3
"""The reports about outages, changes and the infrastructure against numbers that are known, and reports that are sent regularly."""
import csv
import email
import io
import json
import os
import socketserver
import sqlite3
import subprocess
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netmedic import localtime, mailing, settings  # noqa: E402
from netmedic.alerts import EMAIL, send_email  # noqa: E402
from netmedic.core import UserError  # noqa: E402
from test_outages import Net  # noqa: E402
from test_signin import Helpers  # noqa: E402


class Post(socketserver.StreamRequestHandler):
    """A mail server that takes everything."""
    got = []

    def handle(self):
        say = lambda text: self.wfile.write((text + "\r\n").encode())          # noqa: E731
        say("220 test")
        while True:
            line = self.rfile.readline().decode().strip()
            word = line[:4].upper()
            if word == "DATA":
                say("354 go on")
                lines = []
                while True:
                    x = self.rfile.readline()
                    if x in (b".\r\n", b""):
                        break
                    lines.append(x[1:] if x.startswith(b"..") else x)
                self.got.append(b"".join(lines))
            say("221 bye" if word == "QUIT" else "250 ok")
            if word in ("QUIT", ""):
                return


class Due(unittest.TestCase):
    def test_when_something_is_due(self):
        at = lambda *x: localtime.moment(*x)          # noqa: E731
        now = at(2024, 3, 13, 12, 0)                       # a Wednesday
        self.assertEqual(mailing.due_at("day", "07:00", now), (at(2024, 3, 13, 7, 0), at(2024, 3, 14, 7, 0)))
        self.assertEqual(mailing.due_at("day", "13:00", now), (at(2024, 3, 12, 13, 0), at(2024, 3, 13, 13, 0)))
        self.assertEqual(mailing.due_at("week", "07:00", now), (at(2024, 3, 11, 7, 0), at(2024, 3, 18, 7, 0)))
        self.assertEqual(mailing.due_at("month", "07:00", now), (at(2024, 3, 1, 7, 0), at(2024, 4, 1, 7, 0)))
        self.assertEqual(mailing.due_at("month", "07:00", at(2024, 1, 1, 6, 0)), (at(2023, 12, 1, 7, 0), at(2024, 1, 1, 7, 0)))
        self.assertEqual(mailing.due_at("week", "07:00", at(2024, 3, 11, 6, 0)), (at(2024, 3, 4, 7, 0), at(2024, 3, 11, 7, 0)))

    def test_an_email_carries_the_files(self):
        Post.got.clear()
        server = socketserver.TCPServer(("127.0.0.1", 0), Post)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        send_email(dict(EMAIL, on=True, host="127.0.0.1", port=server.server_address[1], security="none", sender="a@example.org", to=["b@example.org"]), "Title", "Text", None, [["r.csv", "text/csv", "a,b\r\n1,ü"], ["r.json", "application/json", "{}"]])
        m = email.message_from_bytes(Post.got[0])
        files = {p.get_filename(): p for p in m.walk() if p.get_filename()}
        self.assertEqual(sorted(files), ["r.csv", "r.json"])
        self.assertEqual((files["r.csv"].get_content_type(), files["r.csv"].get_payload(decode=True).decode()), ("text/csv", "a,b\r\n1,ü"))


class Sent(Helpers):
    @classmethod
    def launch(cls):
        root = os.path.dirname(os.path.abspath(__file__))
        subprocess.run([sys.executable, os.path.join(root, "seed_history.py"), cls.dir, "60"], check=True, stdout=subprocess.DEVNULL)
        cls.now = time.time()
        a, b = cls.now - 5 * 86400, cls.now - 3 * 86400
        db = sqlite3.connect(os.path.join(cls.dir, "monitor.db"))
        with db:
            from netmedic.store import MORE
            for sql in MORE.split(";\n"):
                if sql.strip():
                    db.execute(sql)
            for t in ("cases", "outage", "trail"):
                db.execute("DELETE FROM " + t)
            case = "INSERT INTO cases (id, site, root, name, part, start, end, planned, cut, acked, acked_by) VALUES (?, 0, ?, ?, 'device', ?, ?, ?, 0, ?, ?)"
            outage = "INSERT INTO outage (cid, detected, updated, suspect, root_name, root_kind, confirmed, confidence, severity, total, places, departments) VALUES (?, ?, ?, ?, ?, 'switch', ?, 90, ?, ?, ?, ?)"
            for n, start, lasts, cause, sure, planned in ((1, a, 3600, "device:77", 1, 0), (2, a + 1800, 3600, "device:77", 1, 0), (3, b, 600, "device:77", 1, 0), (4, b + 7200, 1200, "device:88", 0, 0), (5, b, 9999, "device:77", 1, 1)):
                db.execute(case, (n, "device:%d" % n, "PC %d" % n, start, start + lasts, planned, start + 300 if n < 3 else None, "Ada" if n < 3 else None))
                db.execute(outage, (n, start + 120, start, cause, "Switch A" if cause.endswith("77") else "Switch B", sure, "high", 4, "Hall|Office" if n < 3 else "Hall", "Sales"))
            for n in range(6):
                db.execute("INSERT INTO trail (time, kind, basis, source, device, name, part, before, after, who, location) VALUES (?, 'vlan', ?, 'snmp', 77, 'Switch A', 'VLAN of port 3', ?, ?, ?, 'Hall')", (b + n, "administrative" if n == 5 else "observed", str(n), str(n + 1), "Ada" if n == 5 else ""))
        db.close()
        super().launch()

    def text(self, key, **query):
        status, data, _ = self.call("GET", "/api/reports/%s?%s" % (key, "&".join("%s=%s" % x for x in query.items())), None, self.cookie)
        self.assertEqual(status, 200, data)
        return data if isinstance(data, str) else data.decode()

    def section(self, r, title):
        return next(s for s in r["sections"] if s.get("title") == title)

    def test_the_outage_report_counts_right(self):
        r = json.loads(self.text("outages", period="30d", hide=0))
        figures = {x["label"]: x["text"] for x in self.section(r, "At a glance")["rows"]}
        self.assertEqual(figures["Outages"], "4", "planned ones do not count")
        self.assertEqual((figures["Until noticed"], figures["Until acknowledged"]), ("2 min", "5 min"))
        places = {x[0]: x[1:] for x in self.section(r, "Downtime by location")["rows"]}
        self.assertEqual((places["Hall"][0], places["Office"][0]), (4, 2))
        self.assertIn("1 h 30", places["Office"][1], "two that overlap count once")
        parts = {x[0]: x[1] for x in self.section(r, "The least reliable parts")["rows"]}
        self.assertEqual(parts, {"Switch A": 3, "PC 4": 1}, "a cause that is only suspected is not blamed")
        self.assertIn("only suspected", json.dumps(self.section(r, "What this report is based on")))
        rows = list(csv.reader(io.StringIO(self.text("outages", period="30d", format="csv", hide=0).lstrip("\ufeff"))))
        one = dict(zip(rows[0], next(x for x in rows if x[0] == "1")))
        self.assertEqual(one["What"].rpartition(": ")[2], "Switch A does not answer")
        self.assertEqual((one["Cause"], one["Confirmed"], one["Seconds"], one["Seconds until noticed"], one["Seconds until acknowledged"]), ("Switch A", "yes", "3600", "120", "300"))

    def test_the_report_about_changes(self):
        r = json.loads(self.text("changes", period="30d", hide=0))
        figures = {x["label"]: x["text"] for x in self.section(r, "At a glance")["rows"]}
        seen, done = [int(figures[k]) for k in ("Observed", "Done in NetMedic")]
        self.assertEqual((seen >= 5, done >= 1, seen + done), (True, True, int(figures["Changes"])))
        mine = [x for x in self.section(r, "The changes")["rows"] if x[1] == "Switch A"]
        self.assertEqual([x[6] for x in mine], ["Ada", "-", "-", "-", "-", "-"], "only who is known is named")
        self.assertNotIn("Ada", self.text("changes", period="30d", hide=1, format="csv"))

    def test_the_summary_of_the_infrastructure(self):
        r = json.loads(self.text("infrastructure", period="30d", hide=0))
        self.assertTrue(self.section(r, "From month to month")["rows"])
        self.assertEqual({x["label"]: x["text"] for x in self.section(r, "At a glance")["rows"]}["Outages"], "4")

    def test_a_report_is_sent_when_it_is_due(self):
        self.assertIn("turned off", self.refused("POST", "/api/mailings/%d/send" % self.ok("POST", "/api/mailings", {"kind": "outages", "every": "month", "at": "07:00", "forms": ["html", "csv"], "to": "x@example.org", "site": None, "on": True})["rows"][0]["id"], {}))
        d = self.ok("GET", "/api/mailings")
        x = d["rows"][0]
        self.assertEqual((x["label"], x["to"], x["sent"], x["error"]), ("Outage report", ["x@example.org"], None, ""))
        self.assertGreater(x["next"], time.time())
        for bad in ({"kind": "nothing"}, {"every": "year"}, {"at": "7"}, {"forms": []}, {"forms": ["exe"]}, {"to": "no address"}, {"site": 999}, {"more": 1}, {"kind": "daily", "every": "month"}, {"on": 1}):
            self.refused("POST", "/api/mailings", dict({"kind": "outages", "every": "month", "at": "07:00", "forms": ["html"], "to": "", "site": None, "on": True}, **bad))
        self.add("Tina", "technician")
        self.refused("GET", "/api/mailings", cookie=self.enter("Tina"), code=403)
        self.ok("DELETE", "/api/mailings/%d" % x["id"])
        self.assertEqual(self.ok("GET", "/api/mailings")["rows"], [])


class Round(Net):
    """The same without a server: with a clock of its own."""

    def test_once_and_not_after_a_long_break(self):
        store, sent, m = self.app.monitor.store, [], mailing.Mailing(self.app)
        m.send = lambda x, now: sent.append((x["kind"], now))
        t = localtime.moment(2024, 3, 13, 6, 0)
        m.save({"kind": "outages", "every": "week", "at": "07:00", "forms": ["html"], "to": [], "site": None, "on": True}, t)
        m.round(t + 60)
        self.assertEqual(sent, [], "what was due before somebody entered it is not sent")
        due = localtime.moment(2024, 3, 18, 7, 0)
        m.round(due - 60)
        self.assertEqual(sent, [])
        for n in range(3):
            m.round(due + 60 * n)
        self.assertEqual(sent, [("outages", due)])
        m = mailing.Mailing(self.app)                      # after a restart, everything is known from the file
        m.send = lambda x, now: sent.append((x["kind"], now))
        m.round(due + 3600)
        self.assertEqual(len(sent), 1)
        m.round(due + 14 * 86400 + 3 * 86400)
        self.assertEqual((len(sent), m.rows()[0]["error"]), (1, "NetMedic was not running when it was due"))

        def broken(x, now):
            raise UserError("no luck") if x["kind"] == "outages" else ValueError("secret detail")
        m.send = broken
        m.round(localtime.moment(2024, 4, 8, 7, 1))
        self.assertEqual(m.rows()[0]["error"], "no luck")
        self.assertEqual(store.one("SELECT count(*) AS n FROM mailing")["n"], 1)
        self.assertTrue(settings.current())


if __name__ == "__main__":
    unittest.main()
