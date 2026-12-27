#!/usr/bin/env python3
"""The notification center: one line for one matter, the first cause and what followed from it, filters, putting off, and what each person follows."""
import json
import os
import sqlite3
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_signin import Helpers  # noqa: E402

NOTICE = "INSERT INTO notice (id, time, last, count, kind, severity, title, body, detail, site, device, link, tag, technical) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"


class Bell(Helpers):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.now = now = time.time()
        db = sqlite3.connect(os.path.join(cls.dir, "monitor.db"), timeout=10)
        with db:
            db.execute("INSERT INTO site (id, name, key, created, department) VALUES (1, 'Berlin', 'aa', ?, 'Sales')", (now,))
            for key, name, kind, room, office in ((1, "Core switch", "switch", "Cellar", "IT"), (2, "Copier", "printer", "Hall", "Front desk")):
                db.execute("INSERT INTO device (id, name, category, address, mac, location, department, state, source, created) VALUES (?, ?, ?, '', ?, ?, ?, 'known', 'hand', ?)", (key, name, kind, "00:00:5e:00:53:0%d" % key, room, office, now))
            for key, root, name in ((901, "gateway", "Router"), (902, "device:2", "Copier"), (903, "service:x", "Intranet")):
                db.execute("INSERT OR IGNORE INTO target (id, key, name, kind, created) VALUES (?, ?, ?, ?, ?)", (key, root, name, root.partition(":")[0], now))
            target = {r[0]: r[1] for r in db.execute("SELECT key, id FROM target")}
            cases = ((11, 0, "gateway", "Router", "gateway", now - 1000, None, 0, None), (12, 0, "service:x", "Intranet", "service", now - 9000, now - 8000, 0, None), (13, 1, "internet", "Internet", "internet", now - 500, None, 0, json.dumps([{"name": "Internet", "kind": "down", "start": now - 500, "end": None, "part": "internet"}, {"name": "Mail", "kind": "down", "start": now - 400, "end": None, "part": "service"}])),
                     (14, 0, "service:x", "Intranet", "service", now - 90000, now - 86000, 1, None))
            for c in cases:
                db.execute("INSERT INTO cases (id, site, root, name, part, start, end, planned, parts) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", c)
            for root, cid, start, end in (("gateway", 11, now - 1000, None), ("device:2", 11, now - 990, None), ("service:x", 12, now - 9000, now - 8000)):
                db.execute("INSERT INTO incident (target, kind, start, end, seen, cid) VALUES (?, 'down', ?, ?, ?, ?)", (target[root], start, end, now, cid))
            db.execute("INSERT INTO warning (key, kind, severity, basis, title, text, first, last) VALUES ('certificate:service:x', 'certificates', 'attention', 'read', 'The certificate of Intranet ends soon', 'In 9 days', ?, ?)", (now - 5000, now))
            entries = ((1, now - 9000, now - 9000, 1, "outage", "problem", "Intranet does not answer", "It cannot be used.", "no answer", 0, None, "#/incidents/12", "down:service:x", 0),
                       (2, now - 7900, now - 7900, 1, "recovered", "healthy", "Intranet works again", "It was down for 17 min.", None, 0, None, "#/incidents/12", "end:down:service:x", 0),
                       (3, now - 900, now - 900, 2, "outage", "problem", "Copier does not answer", "It is switched off or out of reach.", "192.0.2.78", 0, 2, "#/incidents/11", "down:device:2", 0),
                       (4, now - 880, now - 880, 1, "outage", "problem", "The router does not answer", "Nothing outside can be reached.", "192.0.2.1", 0, None, "#/incidents/11", "down:gateway", 0),
                       (5, now - 400, now - 400, 1, "outage", "problem", "Berlin: The internet cannot be reached", "Websites do not work.", None, 1, None, "#/incidents/13", "site:1:internet:down", 0),
                       (6, now - 4000, now - 4000, 1, "warning", "attention", "The certificate of Intranet ends soon", "In 9 days", None, 0, None, "#/warnings", "warning:certificate:service:x:0", 0),
                       (7, now - 300, now - 300, 1, "warning", "attention", "The certificate of Intranet ends very soon", "In 3 days", None, 0, None, "#/warnings", "warning:certificate:service:x:12", 0),
                       (8, now - 200, now - 200, 1, "device", "problem", "Core switch: a fan has failed", "", "1.3.6", 0, 1, "#/traps?id=1", "trap:a", 1), (9, now - 190, now - 190, 1, "device", "attention", "Core switch: it is warm", "", "1.3.7", 0, 1, "#/traps?id=2", "trap:b", 1),
                       (10, now - 100, now - 100, 1, "backup", "problem", "The scheduled backup failed", "", None, 0, None, "#/settings/backup", None, 1))
            for e in entries:
                db.execute(NOTICE, e)
        db.close()

    def tearDown(self):
        self.ok("POST", "/api/notices/wishes", {"group": True, "off": [], "least": "healthy", "sites": []})
        for m in self.list(snoozed=1):
            self.ok("POST", "/api/notices/snooze", {"matter": m["matter"], "hours": 0})
        self.ok("POST", "/api/notices/read", {"ids": list(range(1, 11)), "read": False})

    def get(self, cookie=None, **query):
        return self.ok("GET", "/api/notices/matters?" + "&".join("%s=%s" % x for x in query.items()), cookie=cookie)

    def list(self, cookie=None, **query):
        return self.get(cookie, **query)["matters"]

    def find(self, start, **query):
        return next(m for m in self.list(**query) if m["matter"].startswith(start))

    def names(self, **query):
        return [m["matter"].rpartition(":")[0] if m["matter"].startswith("device") else m["matter"] for m in self.list(**query)]

    def test_one_line_for_one_matter(self):
        d = self.get()
        self.assertEqual(self.names(), ["notice:10", "device:1", "warning:certificate:service:x", "incident:13", "incident:11", "incident:12"])
        self.assertEqual((d["total"], d["unread"], d["problems"]), (6, 6, 5), "the bell counts matters, not entries")
        m = self.find("incident:11")
        self.assertEqual((m["title"], m["severity"], m["open"], m["count"], m["incident"]["link"]), ("The router does not answer", "problem", True, 3, "#/incidents/11"))
        self.assertEqual([(e["id"], e["role"]) for e in m["entries"]], [(4, "cause"), (3, "symptom")], "the original incident and what followed from it, although the copier was noticed first")
        self.assertEqual([(s["name"], s["over"]) for s in m["symptoms"]], [("Copier", False)])
        self.assertEqual((m["device"]["link"], m["text"]), ("#/devices/2", "Nothing outside can be reached."))
        m = self.find("incident:12")
        self.assertEqual((m["title"], m["severity"], m["open"], [e["role"] for e in m["entries"]]), ("Intranet does not answer", "problem", False, ["end", "cause"]), "it is over, and says so")
        m = self.find("incident:13")
        self.assertEqual((m["title"], [s["name"] for s in m["symptoms"]]), ("Berlin: The internet cannot be reached", ["Mail"]))
        self.assertEqual((self.find("warning")["count"], self.find("warning")["title"]), (2, "The certificate of Intranet ends very soon"))

    def test_the_filters(self):
        for query, want in (({"severity": "attention"}, ["warning:certificate:service:x"]), ({"severity": "problem"}, ["notice:10", "device:1", "incident:13", "incident:11", "incident:12"]), ({"severity": "healthy"}, []), ({"kind": "backup"}, ["notice:10"]), ({"kind": "recovered"}, ["incident:12"]), ({"open": 1}, ["warning:certificate:service:x", "incident:13", "incident:11"]),
                            ({"place": "site:1"}, ["incident:13"]), ({"place": "room:Hall"}, ["incident:11"]), ({"place": "room:cellar"}, ["device:1"]), ({"department": "Sales"}, ["incident:13"]), ({"department": "Front%20desk"}, ["incident:11"]), ({"department": "Nobody"}, []),
                            ({"device": 1}, ["device:1"]), ({"to": int(self.now - 8500)}, ["incident:12"]), ({"from": int(self.now - 150)}, ["notice:10"])):
            self.assertEqual(self.names(**query), want, query)
        c = self.get()["choices"]
        self.assertEqual((c["departments"], [p[1] for p in c["places"]][-3:]), (["Front desk", "IT", "Sales"], ["Berlin", "Cellar", "Hall"]))
        for bad in ("kind=x", "severity=x", "place=x", "place=site:x", "device=x", "page=-1"):
            self.refused("GET", "/api/notices/matters?" + bad)

    def test_read_and_new_again(self):
        self.ok("POST", "/api/notices/read", {"matters": ["incident:11"]})
        self.assertNotIn("incident:11", self.names(unread=1))
        self.assertTrue(self.find("incident:11")["read"])
        self.assertEqual(self.ok("POST", "/api/notices/read", {"matters": ["incident:11"], "read": False})["unread"], 6)
        self.assertEqual(self.ok("POST", "/api/notices/read", {"all": 10})["unread"], 0)
        for bad in ({"matters": []}, {"matters": ["incident:99"]}, {"matters": ["x"]}, {"matters": "incident:11"}, {"matters": ["incident:11"], "read": 1}):
            self.refused("POST", "/api/notices/read", bad)

    def test_putting_off(self):
        self.assertEqual({k: v for k, v in self.ok("POST", "/api/notices/snooze", {"matter": "incident:11", "hours": 4}).items()}, {"unread": 5, "problems": 4, "snoozed": 1})
        self.assertNotIn("incident:11", self.names())
        m = self.list(snoozed=1)
        self.assertEqual([x["matter"] for x in m], ["incident:11"])
        self.assertAlmostEqual(m[0]["until"], time.time() + 4 * 3600, delta=30)
        self.add("Sam")
        self.assertIn("incident:11", [x["matter"] for x in self.list(self.enter("Sam"))], "only for the person who did it")
        self.ok("POST", "/api/notices/read", {"all": 10})
        db = sqlite3.connect(os.path.join(self.dir, "dash.db"), timeout=10)
        with db:
            db.execute("UPDATE snooze SET until = ?", (time.time() - 1,))
        db.close()
        self.assertIn("incident:11", self.names(), "when the time is over it comes back")
        self.ok("POST", "/api/notices/snooze", {"matter": "incident:11", "hours": 1})
        self.assertEqual(self.ok("POST", "/api/notices/snooze", {"matter": "incident:11", "hours": 0})["unread"], 1, "and is new again, although it had been read")
        for bad in ({"matter": "incident:11", "hours": 2}, {"matter": "incident:11", "hours": True}, {"matter": "incident:77", "hours": 1}, {"matter": "incident:11"}, {"matter": 5, "hours": 1}):
            self.refused("POST", "/api/notices/snooze", bad)

    def test_what_somebody_follows(self):
        d = self.ok("POST", "/api/notices/wishes", {"off": ["backup", "device"], "least": "problem"})
        self.assertEqual((d["unread"], d["problems"]), (3, 3))
        self.assertEqual(self.names(), ["incident:13", "incident:11", "incident:12"])
        self.assertEqual((len(self.names(all=1)), self.names(kind="backup")), (6, ["notice:10"]), "nothing is lost: it can still be shown")
        self.ok("POST", "/api/notices/wishes", {"off": [], "least": "healthy", "sites": [1]})
        self.assertEqual(self.names(), ["incident:13"])
        d = self.ok("POST", "/api/notices/wishes", {"sites": [], "group": False})
        self.assertEqual((d["unread"], len(self.list()), self.get()["total"]), (10, 10, 10), "every entry on its own")
        self.assertEqual([m["title"] for m in self.list()][:3], ["The scheduled backup failed", "Core switch: it is warm", "Core switch: a fan has failed"])
        for bad in ({"off": ["x"]}, {"least": "x"}, {"group": 1}, {"sites": [99]}, {"sites": [True]}, {"x": 1}, "[1]"):
            self.refused("POST", "/api/notices/wishes", bad)

    def test_who_sees_what(self):
        self.add("Sam")
        sam = self.enter("Sam")
        d = self.get(sam)
        self.assertEqual([m["matter"] for m in d["matters"]], ["warning:certificate:service:x", "incident:13", "incident:11", "incident:12"], "nothing technical")
        text = json.dumps(d)
        for secret in ("192.0.2", "no answer", "acked_by", "Core switch", "Cellar", "Front desk"):
            self.assertNotIn(secret, text)
        self.refused("POST", "/api/notices/ack", {"matter": "incident:11"}, sam, 403)
        self.refused("POST", "/api/notices/read", {"matters": ["notice:10"]}, sam)
        self.add("Bea", sites=[1])
        bea = self.enter("Bea")
        self.assertEqual([m["matter"] for m in self.list(bea)], ["incident:13"], "only the own location")
        self.refused("POST", "/api/notices/snooze", {"matter": "incident:11", "hours": 1}, bea)
        self.assertEqual(self.ok("GET", "/api/notices/count", cookie=bea), {"unread": 1, "problems": 1, "snoozed": 0})

    def test_somebody_takes_care_of_it(self):
        self.add("Tina", "technician")
        tina = self.enter("Tina")
        self.ok("POST", "/api/notices/ack", {"matter": "incident:11"}, tina)
        m = self.find("incident:11")
        self.assertEqual(m["acked_by"], "Tina")
        self.assertEqual(self.ok("GET", "/api/incidents/11")["acked_by"], "Tina", "the incident as well")
        self.assertTrue(next(m for m in self.list(tina) if m["matter"] == "incident:11")["read"])
        self.assertFalse(m["read"], "only for the person who did it")

    def test_planned_maintenance_is_no_news(self):
        d = self.get()
        self.assertNotIn("incident:14", [m["matter"] for m in d["matters"]])
        self.assertEqual((d["held"]["total"], d["held"]["rows"][0]["title"], d["held"]["rows"][0]["link"]), (1, "Intranet does not answer", "#/incidents/14"))


if __name__ == "__main__":
    unittest.main()
