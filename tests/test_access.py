#!/usr/bin/env python3
"""Roles, guided tests over HTTP, stored runs, reports and settings of the browser interface."""
import http.client
import json
import os
import re
import tempfile
import threading
import time
import unittest
from unittest import mock

from test_web import PASSWORD, ROOT, Base  # noqa: F401  (also sets the import path)
from netmedic import core, permissions, reports, settings, web, workflows

PEOPLE = {"Sam": "standard", "Toni": "technician", "Ada": "administrator"}


class Access(Base):
    """One server with an account for each role. Tests use only loopback addresses."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for name, role in PEOPLE.items():
            status, data, _ = cls.call("POST", "/api/accounts", {"name": name, "role": role, "password": name + " long password"}, cls.cookie)
            assert status == 200, data
        cls.sam, cls.toni, cls.ada = (cls.sign_in(n, n + " long password") for n in PEOPLE)
        cls.post_ok("/api/settings", {"approved": ["127.0.0.1"], "timeout": 1, "internet_targets": ["127.0.0.1"], "internet_port": 9, "test_name": "localhost"})

    @classmethod
    def post_ok(cls, path, body, cookie=None):
        status, data, _ = cls.call("POST", path, body, cookie or cls.cookie)
        assert status in (200, 201), (path, status, data)
        return json.loads(data)

    def get(self, path, cookie):
        status, data, _ = self.call("GET", path, cookie=cookie)
        self.assertEqual(status, 200, (path, data))
        return json.loads(data)

    def solve(self, cookie, wait=True, **request):
        status, data, _ = self.call("POST", "/api/solve", request, cookie)
        self.assertEqual(status, 201, data)
        job = json.loads(data)
        if wait:
            self.call("GET", "/api/jobs/%s/events" % job["id"], cookie=cookie)
            job = self.get("/api/jobs/" + job["id"], cookie)
        return job

    def until_progress(self, job, cookie):
        """Listen to a running test until it says how far it is. On a busy computer it takes a while until it begins."""
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        c.request("GET", "/api/jobs/%s/events" % job, headers={"Cookie": cookie})
        r = c.getresponse()
        while b'"progress"' not in r.readline():
            self.assertFalse(r.isclosed(), "the test ended early")
        c.close()

    def test_the_main_password_has_a_name(self):
        """It works without a name and with the name "administrator", and its runs belong to that name."""
        for cookie in (self.cookie, self.sign_in("administrator"), self.sign_in("Administrator")):
            me = self.get("/api/session", cookie)
            self.assertEqual((me["name"], me["role"]), ("administrator", "administrator"))
        self.assertEqual(self.call("POST", "/api/login", {"name": "administrator", "password": "sam long password"})[0], 401)
        status, data, _ = self.call("POST", "/api/jobs", {"command": "subnet", "values": {"values": "10.0.0.0/30"}}, self.cookie)
        self.assertEqual((status, json.loads(data)["owner"]), (201, "administrator"))

    def test_every_request_is_checked(self):
        service = {"name": "Checked", "type": "host", "address": "127.0.0.1"}
        table = [("GET", "/api/status", None, "sta"), ("GET", "/api/help", None, "sta"), ("GET", "/api/jobs", None, "sta"), ("GET", "/api/commands", None, "ta"), ("GET", "/api/overview", None, "ta"),
                 ("GET", "/api/favorites", None, "ta"), ("POST", "/api/favorites", {"command": "ping", "values": {}, "on": False}, "ta"), ("POST", "/api/jobs", {"command": "subnet", "values": {"values": "10.0.0.0/30"}}, "ta"),
                 ("GET", "/api/files", None, "ta"), ("GET", "/api/files/none.pcap", None, "ta"), ("DELETE", "/api/files/none.pcap", None, "ta"), ("POST", "/api/files/none.pcap", "", "ta"),
                 ("GET", "/api/settings", None, "a"), ("POST", "/api/settings", {}, "a"), ("GET", "/api/services", None, "a"), ("POST", "/api/services", service, "a"), ("DELETE", "/api/services/0123456789ab", None, "a"),
                 ("GET", "/api/accounts", None, "a"), ("POST", "/api/accounts", {"name": "New", "role": "standard", "password": "long enough 1"}, "a"), ("DELETE", "/api/accounts/Nobody", None, "a")]
        window = {"repeat": "daily", "start": "03:00", "minutes": 30}
        table += [("GET", "/api/monitor?period=1h", None, "sta"), ("GET", "/api/monitor/series?target=internet&period=1h", None, "sta"), ("GET", "/api/monitor/reports", None, "sta"), ("GET", "/api/baselines", None, "sta"), ("GET", "/api/changes", None, "sta"),
                  ("DELETE", "/api/baselines/0123456789ab", None, "ta"), ("DELETE", "/api/monitor", None, "a"), ("GET", "/api/alerts", None, "a"), ("POST", "/api/alerts", {}, "a"), ("POST", "/api/alerts/test", {"channel": "email"}, "a"),
                  ("POST", "/api/alerts/windows", window, "a"), ("DELETE", "/api/alerts/windows/0123456789ab", None, "a"), ("GET", "/api/alerts/x", None, "a")]
        table += [("GET", "/api/" + x, None, "sta") for x in ("incidents", "incidents?q=x&state=open", "notices", "notices/count", "warnings", "calendar", "calendar?month=2026-11", "calendar/2026-11-05", "sites")]
        table += [("POST", "/api/notices/read", {"all": True}, "sta"), ("GET", "/api/incidents/99", None, "sta"), ("POST", "/api/incidents/99", {"ack": True}, "ta"), ("DELETE", "/api/incidents/99/notes/1", None, "ta"), ("POST", "/api/notices/99/ack", {}, "ta"), ("POST", "/api/warnings/99", {"dismissed": True}, "ta")]
        table += [("GET", "/api/devices", None, "ta"), ("GET", "/api/devices/99", None, "ta"), ("GET", "/api/devices/export", None, "ta"), ("POST", "/api/devices", {"name": "x"}, "ta"), ("POST", "/api/devices/import", {"csv": "name"}, "ta"), ("POST", "/api/devices/scan", {}, "a"), ("DELETE", "/api/devices/99", None, "ta"),
                  ("POST", "/api/devices/99/state", {"state": "ignored"}, "ta"), ("POST", "/api/devices/99/log", {"text": "x"}, "ta"), ("DELETE", "/api/devices/99/log/1", None, "ta")]
        table += [("POST", "/api/sites", {"name": "Berlin", "address": "https://main.example.com/"}, "a"), ("POST", "/api/sites/99", {"name": "x"}, "a"), ("DELETE", "/api/sites/99", None, "a"), ("GET", "/api/sites/reporting", None, "a"), ("POST", "/api/sites/reporting", {"code": "x"}, "a"), ("DELETE", "/api/sites/reporting", None, "a")]
        table += [("GET", "/api/backup", None, "a"), ("POST", "/api/backup", {}, "a"), ("POST", "/api/backup/upload", "x", "a"), ("POST", "/api/backup/check", {"name": "x"}, "a"), ("POST", "/api/backup/restore", {"name": "x", "parts": ["settings"]}, "a"), ("GET", "/api/backup/files/netmedic-manual-20260101-000000.zip", None, "a"),
                  ("DELETE", "/api/backup/files/netmedic-manual-20260101-000000.zip", None, "a"), ("GET", "/api/system", None, "ta"), ("DELETE", "/api/system/journal", None, "a"), ("GET", "/api/setup", None, "a"), ("POST", "/api/setup", {"state": "later"}, "a"), ("POST", "/api/setup/test", {}, "a")]
        for method, path, body, who in table:
            self.assertEqual(self.call(method, path, body)[0], 401, (method, path))             # nobody without a session
            for letter, cookie in (("s", self.sam), ("t", self.toni), ("a", self.ada)):
                status = self.call(method, path, body, cookie)[0]
                self.assertEqual(status == 403, letter not in who, (method, path, letter, status))
        self.assertEqual(self.call("DELETE", "/api/history", None, self.toni)[0], 403)

    def test_what_a_session_may_do(self):
        a = self.get("/api/session", self.sam)
        self.assertEqual((a["name"], a["role"], sorted(a["can"])), ("Sam", "standard", ["read", "solve"]))
        self.assertEqual(self.get("/api/session", self.cookie)["role"], "administrator")            # the main password, as before
        self.assertEqual({k: v for k, v in json.loads(self.call("GET", "/api/session")[1]).items() if k != "brand"}, {"accounts": True, "sso": ""})
        for name, password in (("Sam", PASSWORD), ("Sam", "wrong password"), ("Nobody", "Sam long password"), ("", "Sam long password")):
            self.assertEqual(self.call("POST", "/api/login", {"name": name, "password": password})[0], 401)
            self.sign_in()                                                                            # forget the failure again

    def test_a_changed_account_is_signed_out(self):
        save = lambda role, **more: self.post_ok("/api/accounts", dict({"name": "Kim", "role": role}, **more))
        save("administrator", password="first password")
        kim = self.sign_in("kim", "first password")
        self.assertEqual(self.get("/api/session", kim)["role"], "administrator")
        save("standard")
        self.assertEqual(self.call("GET", "/api/status", cookie=kim)[0], 401)
        kim = self.sign_in("Kim", "first password")
        self.assertEqual(self.call("GET", "/api/settings", cookie=kim)[0], 403)
        self.assertEqual(self.call("DELETE", "/api/accounts/Kim", None, self.ada)[0], 200)
        self.assertEqual(self.call("GET", "/api/status", cookie=kim)[0], 401)
        self.assertEqual(self.call("POST", "/api/login", {"name": "Kim", "password": "first password"})[0], 401)
        self.sign_in()
        with open(self.dir + "/accounts.json") as f:
            self.assertNotIn("long password", f.read())
        self.assertEqual(os.stat(self.dir + "/accounts.json").st_mode & 0o77, 0)
        for bad in ({"name": "administrator", "role": "standard", "password": "long enough 1"}, {"name": "a/b", "role": "standard", "password": "long enough 1"}, {"name": "X", "role": "root", "password": "long enough 1"},
                    {"name": "X", "role": "standard", "password": "short"}, {"name": "X", "role": "standard"}, {"name": 5, "role": "standard", "password": "long enough 1"}):
            self.assertEqual(self.call("POST", "/api/accounts", bad, self.ada)[0], 400, bad)

    def test_standard_users_get_plain_results(self):
        s = self.post_ok("/api/services", {"name": "Ledger", "type": "tcp", "address": "127.0.0.1", "port": 1, "instructions": "Ask Ada."})
        shown = next(x for x in self.get("/api/session", self.sam)["services"] if x["name"] == "Ledger")
        self.assertEqual(shown["instructions"], "Ask Ada.")
        self.assertNotIn("address", shown)
        job = self.solve(self.sam, problem="app", service=s["id"], note="It worked yesterday")
        self.assertEqual((job["status"], job["note"]), ("problem", "It worked yesterday"))
        for path in ("", "/events", "/result", "/report", "/report?type=user&format=text&hide=0", "/report?format=copy"):
            data = self.call("GET", "/api/jobs/%s%s" % (job["id"], path), cookie=self.sam)[1].decode()
            self.assertNotRegex(data, r"127\.0\.0\.1|netmedic sockets|--service|exit code", path)
            self.assertIn("Ledger", data + ("Ledger" if path == "" else ""))
        result = self.get("/api/jobs/%s/result" % job["id"], self.sam)["result"]
        self.assertTrue(result["headline"] and result["actions"] and result["limits"])
        self.assertFalse({"text", "fix", "technical", "observed"} & set(result["findings"][0]))
        full = self.get("/api/jobs/%s/result" % job["id"], self.toni)["result"]                     # IT sees the same run in full
        self.assertIn("127.0.0.1", json.dumps(full))
        self.assertEqual(full["root_cause"]["code"], "PORT_CLOSED")
        self.assertEqual(self.call("DELETE", "/api/services/" + s["id"], None, self.ada)[0], 200)
        status, data, _ = self.call("POST", "/api/jobs/%s/again" % job["id"], {}, self.sam)
        self.assertEqual((status, b"no longer exists" in data), (400, True))

    def test_runs_belong_to_somebody(self):
        job = self.solve(self.toni, problem="app", target="127.0.0.1:1")
        for method, path in (("GET", ""), ("GET", "/events"), ("GET", "/result"), ("GET", "/report"), ("POST", "/stop"), ("POST", "/again"), ("DELETE", "")):
            self.assertEqual(self.call(method, "/api/jobs/%s%s" % (job["id"], path), {} if method == "POST" else None, self.sam)[0], 404, path)
        self.assertNotIn(job["id"], [j["id"] for j in self.get("/api/jobs", self.sam)])
        self.assertIn(job["id"], [j["id"] for j in self.get("/api/jobs", self.ada)])
        mine = self.solve(self.sam, problem="app", target="127.0.0.1:1")
        self.assertEqual(self.call("GET", "/api/jobs/%s/report?type=technician" % mine["id"], cookie=self.sam)[0], 403)
        self.assertEqual(self.call("GET", "/api/jobs/%s/report?type=technician" % mine["id"], cookie=self.toni)[0], 200)
        self.assertEqual(self.call("DELETE", "/api/jobs/" + mine["id"], None, self.sam)[0], 200)
        self.assertEqual(self.call("GET", "/api/jobs/" + mine["id"], cookie=self.sam)[0], 404)
        self.assertFalse(os.path.exists("%s/history/%s.json" % (self.dir, mine["id"])))

    def test_only_approved_destinations(self):
        for target in ("http://[::1]/", "10.255.255.1:445"):
            job = self.solve(self.sam, problem="app", target=target)
            self.assertEqual(job["status"], "unable", target)
            self.assertIn("not an approved destination", self.get("/api/jobs/%s/result" % job["id"], self.sam)["result"]["meaning"])
        for bad in ({"problem": "nope"}, {"problem": "report"}, {}, {"problem": "website"}, {"problem": "website", "target": "a b"}, {"problem": "website", "target": "--json"}, {"problem": "website", "target": ["x"]},
                    {"problem": "website", "target": "x", "restricted": False}, {"problem": "internet", "target": "x"}, {"problem": "drops", "minutes": 7}, {"problem": "drops", "minutes": "5"}, {"problem": "drops", "minutes": True},
                    {"problem": "app", "service": "../x"}, {"problem": "internet", "note": "x" * 1001}, {"problem": ["internet"]}):
            self.assertEqual(self.call("POST", "/api/solve", bad, self.sam)[0], 400, bad)

    def test_secrets_are_not_kept(self):
        """Neither the page, nor the disk, nor a favorite or report may contain what was in the address."""
        url = "http://bob:hunter22@127.0.0.1:1/reset?token=s3cr3tvalue&page=2"
        job = self.solve(self.toni, problem="website", target=url)
        status, data, _ = self.call("POST", "/api/jobs", {"command": "http", "values": {"url": url}}, self.toni)
        tool = json.loads(data)["id"]
        self.call("GET", "/api/jobs/%s/events" % tool, cookie=self.toni)
        self.post_ok("/api/favorites", {"command": "http", "values": {"url": url}, "on": True})
        time.sleep(0.3)
        seen = [self.call("GET", p, cookie=self.toni)[1].decode() for i in (job["id"], tool) for p in ["/api/jobs/" + i] + ["/api/jobs/%s/%s" % (i, x) for x in ("events", "result", "report?type=technician&hide=0&output=1&format=html")]]
        for folder, _, names in os.walk(self.dir):
            for n in names:
                with open(os.path.join(folder, n), "rb") as f:
                    seen.append(f.read().decode("latin-1"))
        for text in seen + [self.call("GET", "/api/jobs", cookie=self.toni)[1].decode()]:
            self.assertNotRegex(text, "hunter22|s3cr3tvalue")
        self.assertTrue(any("page=2" in t for t in seen))
        self.assertEqual(self.call("POST", "/api/jobs/%s/again" % job["id"], {}, self.toni)[0], 201)      # known to the server until it restarts
        status, data, _ = self.call("POST", "/api/jobs", {"command": "http", "values": {"url": "http://x.test/?token=[hidden]"}}, self.toni)
        self.assertEqual((status, b"Type it again" in data), (400, True))
        self.call("POST", "/api/favorites", {"command": "http", "values": {"url": url}, "on": False}, self.toni)

    def test_reports(self):
        job = self.solve(self.toni, problem="website", target="http://127.0.0.1:1/", note="<script>alert(1)</script>")
        base = "/api/jobs/%s/report" % job["id"]
        get = lambda q: self.call("GET", base + q, cookie=self.toni)
        self.assertRegex(job["report_id"], r"^NM-\d{8}-[0-9A-F]{6}$")
        user = json.loads(get("?type=user")[1])
        titles = [s["title"] for s in user["sections"]]
        self.assertEqual(titles[:2] + titles[-2:], [None, "Overall result", "Does IT need to help?", "What this test cannot see"])
        self.assertNotIn("PORT_CLOSED", json.dumps(user))
        tech = json.loads(get("?type=technician&output=1&hide=0")[1])
        self.assertIn("PORT_CLOSED", json.dumps(tech))
        self.assertTrue({"Result codes", "Network configuration", "Diagnosis", "Technical output"} <= {s["title"] for s in tech["sections"]})
        self.assertNotIn(__import__("socket").gethostname(), json.dumps(json.loads(get("?type=technician&hide=1")[1])))
        status, page, r = get("?type=technician&format=html&output=1")
        self.assertIn(b"&lt;script&gt;alert(1)", page)
        self.assertNotIn(b"<script>alert", page)
        self.assertEqual(r.getheader("Content-Security-Policy"), reports.CSP)
        self.assertNotRegex(page.decode(), r"""(src|href)=["']https?:|style=|onclick=""")
        self.assertIsNone(r.getheader("Content-Disposition"))
        self.assertIn(job["report_id"] + ".html", get("?format=html&download=1")[2].getheader("Content-Disposition"))
        self.assertIn("PROBLEM", get("?format=text")[1].decode().upper())
        copy = get("?format=copy")[1].decode()
        self.assertTrue(job["report_id"] in copy and "PORT_CLOSED" in copy, copy)
        status, data, _ = self.call("POST", "/api/jobs/%s/note" % job["id"], {"note": "Since Monday"}, self.toni)
        self.assertEqual((status, json.loads(data)["note"]), (200, "Since Monday"))
        self.assertIn("Since Monday", get("?format=text")[1].decode())
        with open("%s/history/%s.json" % (self.dir, job["id"])) as f:
            self.assertEqual(json.load(f)["note"], "Since Monday")
        for bad in ("?type=x", "?format=pdf"):
            self.assertEqual(get(bad)[0], 400)

    def test_home_page_is_honest(self):
        """Cards show only what a recent test has found."""
        self.assertEqual(self.call("DELETE", "/api/history", None, self.ada)[0], 200)
        d = self.get("/api/status", self.sam)
        self.assertEqual([c["label"] for c in d["cards"]], ["Network Connection", "Internet Access", "DNS", "Gateway", "Latency", "Packet Loss", "Connection Stability", "Website Connectivity"])
        self.assertEqual(({c["status"] for c in d["cards"]}, d["overall"], d["last"], d["health"], d["problems"]), ({"untested"}, "untested", None, None, 0))
        job = self.solve(self.toni, problem="internet")
        d = self.get("/api/status", self.toni)
        self.assertNotEqual(d["overall"], "untested")
        self.assertEqual([c["run"] for c in d["cards"] if c["status"] != "untested"][0], job["id"])
        self.assertEqual([c["status"] for c in d["cards"] if c["id"] == "stability"], ["untested"])
        self.assertTrue(all(c["run"] is None for c in self.get("/api/status", self.sam)["cards"]))       # not Sam's run, so no link to it
        self.assertNotIn("127.0.0.1", self.call("GET", "/api/status", cookie=self.sam)[1].decode())

    def test_progress_and_cancelling(self):
        job = self.solve(self.sam, wait=False, problem="drops", minutes=1)
        self.until_progress(job["id"], self.sam)
        self.assertEqual(self.get("/api/jobs/" + job["id"], self.sam)["status"], "running")
        self.assertIn(job["id"], [j["id"] for j in self.get("/api/status", self.sam)["running"]])
        self.assertEqual(self.call("DELETE", "/api/jobs/" + job["id"], None, self.sam)[0], 400)
        self.assertEqual(self.call("POST", "/api/jobs/%s/stop" % job["id"], {}, self.sam)[0], 200)
        data = self.call("GET", "/api/jobs/%s/events" % job["id"], cookie=self.sam)[1]
        events = [json.loads(x) for x in re.findall(rb"^data: (.*)$", data, re.M)]
        self.assertEqual({e["t"] for e in events} - {"sample"}, {"plan", "step", "progress", "result", "done"})
        self.assertEqual((events[-1]["status"], events[-1]["status_text"]), ("stopped", "Stopped"))
        ids = [int(x) for x in re.findall(rb"^id: (\d+)$", data, re.M)]
        again = self.call("GET", "/api/jobs/%s/events" % job["id"], cookie=self.sam, headers={"Last-Event-ID": str(ids[-2])})[1]   # a browser that lost the connection
        self.assertEqual(re.findall(rb"^id: (\d+)$", again, re.M), [b"%d" % ids[-1]])

    def test_too_many_at_once(self):
        jobs = [self.solve(self.ada, wait=False, problem="drops", minutes=1)["id"]]
        for _ in range(3):
            jobs.append(self.solve(self.sam, wait=False, problem="drops", minutes=1)["id"])
        self.assertEqual(self.call("POST", "/api/solve", {"problem": "internet"}, self.sam)[0], 400)
        for j in jobs:
            self.call("POST", "/api/jobs/%s/stop" % j, {}, self.ada)
        for j in jobs:
            self.call("GET", "/api/jobs/%s/events" % j, cookie=self.ada)

    def test_settings(self):
        d = self.get("/api/settings", self.ada)
        self.assertEqual({f["key"] for f in d["fields"]}, set(settings.DEFAULTS))
        self.post_ok("/api/settings", {"latency_warn_ms": 444, "time_format": "24"})
        self.assertEqual(self.get("/api/settings", self.ada)["values"]["latency_warn_ms"], 444)
        self.assertEqual(self.get("/api/session", self.sam)["settings"]["time_format"], "24")
        self.assertEqual(self.call("POST", "/api/settings", {"latency_warn_ms": 5}, self.ada)[0], 400)
        self.post_ok("/api/settings", {"latency_warn_ms": 200, "test_name": "localhost"})
        doctor = next(c for c in self.get("/api/commands", self.toni)["commands"] if c["name"] == "doctor")
        self.assertEqual(next(f["default"] for f in doctor["fields"] if f["dest"] == "name"), "localhost")

    def test_what_standard_users_do_not_see(self):
        """The new pages answer them, but without addresses and without what only concerns the staff."""
        self.post_ok("/api/devices", {"name": "Secret box", "address": "192.0.2.77", "notes": "behind the door"}, self.toni)
        everything = json.dumps([self.get("/api/" + x, self.sam) for x in ("incidents", "notices", "warnings", "calendar", "sites", "session")])
        for secret in ("192.0.2.77", "Secret box", "behind the door"):
            self.assertNotIn(secret, everything)
        self.assertIn("192.0.2.77", self.call("GET", "/api/devices/export", cookie=self.toni)[1].decode())

    def test_backups_over_http(self):
        made = self.post_ok("/api/backup", {})["made"]
        status, data, r = self.call("GET", "/api/backup/files/" + made, cookie=self.cookie)
        self.assertEqual((status, data[:2], r.getheader("Content-Disposition"), r.getheader("X-Content-Type-Options")), (200, b"PK", 'attachment; filename="%s"' % made, "nosniff"))
        self.assertEqual(self.call("GET", "/api/backup/files/..%2f..%2fpassword", cookie=self.cookie)[0], 404)
        status, data, _ = self.call("POST", "/api/backup/upload", data, self.cookie)
        up = json.loads(data)["made"]
        self.assertEqual([p["changes"] for p in self.post_ok("/api/backup/check", {"name": up})["parts"] if p["part"] == "services"], [[]])
        self.assertEqual(self.call("POST", "/api/backup/upload", b"no backup at all", self.cookie)[0], 400)
        done = self.post_ok("/api/backup/restore", {"name": up, "parts": ["services", "settings", "accounts"]})
        safety = done["restored"]["safety"]
        self.assertEqual(self.call("GET", "/api/backup/files/" + safety, cookie=self.cookie)[0], 409)
        self.assertEqual(self.get("/api/session", self.toni)["name"], "Toni")                   # nothing changed for them, so they stay signed in
        for name in (made, up, safety):
            self.assertEqual(self.call("DELETE", "/api/backup/files/" + name, cookie=self.cookie)[0], 200)

    def test_incidents_and_notifications_over_http(self):
        for path in ("/api/incidents?page=x", "/api/incidents?state=odd", "/api/notices?site=x", "/api/calendar?month=2026-13", "/api/calendar/2026-02-31", "/api/devices/0x1"):
            self.assertIn(self.call("GET", path, cookie=self.cookie)[0], (400, 404), path)
        self.assertEqual(self.call("POST", "/api/sites/report", b"{}")[0], 401)                 # without a signature
        self.assertEqual(self.call("GET", "/api/sites/report", cookie=self.cookie)[0], 404)

    def test_help(self):
        d = self.get("/api/help", self.sam)
        words = "IP Address, DNS, DHCP, Gateway, Subnet, Router, Switch, Firewall, Port, Latency, Jitter, Packet Loss, Bandwidth, Throughput, MTU, TCP, UDP, TLS, VPN, VLAN, MAC Address".split(", ")
        self.assertEqual({g["word"] for g in d["glossary"]}, set(words) | {"Availability", "Known good baseline", "Maintenance window", "Webhook", "Certificate", "Incident", "Quiet hours", "Trend", "SNMP", "Trap", "Uplink", "PoE", "UPS",
                         "Virtual machine", "Cluster", "Quorum", "High Availability", "Ceph", "Datastore", "Verification of a backup"})
        self.assertLessEqual({"Incidents", "Notifications", "The calendar", "Early warnings", "Several locations", "Devices", "Connections to other systems", "Ports of a switch", "Tickets"}, {t["title"] for t in d["topics"]})
        self.assertNotIn("tools", d)
        self.assertGreater(len(self.get("/api/help", self.toni)["tools"]), 30)


class Deleted(unittest.TestCase):
    def test_at_the_moment_it_ends(self):
        """A check could be deleted between its end and the moment its result was stored. Until 1.7.0 it was then written all the same, and was back after a restart."""
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ):
            app = web.App("long enough password", d)
            self.addCleanup(app.links.stop)
            begun, go = threading.Event(), threading.Event()
            finished = app.finished

            def late(job):
                begun.set()
                go.wait(10)
                finished(job)
            app.finished = late
            who = {"name": "Ada", "role": "admin"}
            with mock.patch.object(web, "allowed", lambda *a: True), mock.patch.object(web.sys, "argv", [web.__file__.replace("web.py", "__main__.py")]):
                job = app._launch(who, command="ip", argv=["ip"], env={}, saved=None, folder=d, values={})
            self.assertTrue(begun.wait(20))
            app.forget(job)
            go.set()
            time.sleep(0.2)
            self.assertEqual((os.listdir(os.path.join(d, "history")), app.jobs), ([], {}))


class Restart(Base):
    """What was there before is still there after an update or a restart."""

    def finish(self, body, path="/api/jobs"):
        job = json.loads(self.call("POST", path, body, self.cookie)[1])["id"]
        self.call("GET", "/api/jobs/%s/events" % job, cookie=self.cookie)
        time.sleep(0.3)
        return job

    def restart(self):
        self.quit()
        type(self).launch()

    def test_runs_survive(self):
        with open(self.dir + "/favorites.json", "w") as f:                       # written by version 1.2
            json.dump([{"command": "ping", "values": {"targets": "192.0.2.1", "count": "50"}, "title": "ping 192.0.2.1 --count=50"}], f)
        done = self.finish({"command": "check", "values": {"target": "127.0.0.1:1"}})
        cut = json.loads(self.call("POST", "/api/jobs", {"command": "ping", "values": {"targets": "127.0.0.1", "count": "0"}}, self.cookie)[1])["id"]
        self.restart()
        self.assertEqual(json.loads(self.call("GET", "/api/favorites", cookie=self.cookie)[1])[0]["title"], "ping 192.0.2.1 --count=50")
        jobs = {j["id"]: j for j in json.loads(self.call("GET", "/api/jobs", cookie=self.cookie)[1])}
        self.assertEqual((jobs[done]["status"], jobs[cut]["status"]), ("problem", "incomplete"))
        self.assertIn(b"PORT_CLOSED", self.call("GET", "/api/jobs/%s/events" % done, cookie=self.cookie)[1])
        self.assertIn(b'"t": "done"', self.call("GET", "/api/jobs/%s/events" % cut, cookie=self.cookie)[1])
        self.assertEqual(self.call("POST", "/api/jobs/%s/again" % done, {}, self.cookie)[0], 201)

    def test_what_is_stored_can_be_limited(self):
        def files():
            return {n[:-5] for n in os.listdir(self.dir + "/history")}
        self.call("POST", "/api/settings", {"store_output": "summary"}, self.cookie)
        a = self.finish({"command": "check", "values": {"target": "127.0.0.1:1"}})
        with open("%s/history/%s.json" % (self.dir, a)) as f:
            d = json.load(f)
        self.assertEqual((d["events"], d["result"]["status"]), (None, "problem"))
        self.call("POST", "/api/settings", {"store_output": "none"}, self.cookie)
        b = self.finish({"command": "check", "values": {"target": "127.0.0.1:1"}})
        self.assertNotIn(b, files())
        self.assertEqual(self.call("GET", "/api/jobs/" + b, cookie=self.cookie)[0], 200)
        old = "%s/history/%s.json" % (self.dir, "ab" * 8)
        with open(old, "w") as f:
            json.dump(dict(d, id="ab" * 8, started=time.time() - 40 * 86400, ended=time.time() - 40 * 86400), f)
        for name, text in (("cd" * 8, "{"), ("ef" * 8, "[]")):
            with open("%s/history/%s.json" % (self.dir, name), "w") as f:
                f.write(text)
        self.call("POST", "/api/settings", {"store_output": "full"}, self.cookie)
        self.restart()
        self.assertFalse(os.path.exists(old))                                     # older than 30 days
        self.assertEqual(self.call("GET", "/api/jobs/" + a, cookie=self.cookie)[0], 200)
        self.assertIn(b"no_output", self.call("GET", "/api/jobs/%s/events" % a, cookie=self.cookie)[1])


class Pieces(unittest.TestCase):
    def test_roles_include_each_other(self):
        for what, role in permissions.NEEDS.items():
            got = [r for r in ("standard", "technician", "administrator") if permissions.allowed(r, what)]
            self.assertEqual(got, ["standard", "technician", "administrator"][permissions.RANK[role]:])
            self.assertFalse(permissions.allowed("nobody", what))

    def test_a_test_that_takes_too_long_is_incomplete(self):
        ended = []
        with tempfile.TemporaryDirectory() as d, mock.patch("sys.argv", [os.path.join(ROOT, "netmedic", "__main__.py")]):
            job = web.Job.new("ping", ["ping", "127.0.0.1", "-c", "0"], {}, None, d, {}, "x", on_end=ended.append)
            job.follow()
            time.sleep(2)
            job.stop(timed_out=True)
            for _ in range(200):                           # it is asked politely for 12 seconds, and on a busy computer the first request can get lost
                if ended:
                    break
                time.sleep(0.1)
        self.assertEqual((job.status, job.timed_out, job.stopped, job.events[-1]["status_text"]), ("incomplete", True, False, "Incomplete"))

    def test_old_results_do_not_describe_a_new_network(self):
        """The home page forgets a result when the router or DNS server has changed, or when it is too old."""
        old = {k: os.environ.get(k) for k in ("NETMEDIC_DATA", "XDG_STATE_HOME")}
        self.addCleanup(lambda: [os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v) for k, v in old.items()])
        net = {"gateway": "192.0.2.1", "gateway_iface": "eth0", "dns": ["192.0.2.53"], "links": []}
        stage = {"id": "gateway", "status": "healthy", "summary": "The router answers", "findings": [], "on_path": True, "label": "", "what": "", "name": None}
        host = dict(stage, id="host", status="attention", summary="The clock of this server is wrong")
        with tempfile.TemporaryDirectory() as d:
            app = web.App("long enough password", d)
            who = {"name": "administrator", "role": "administrator"}
            app.jobs["ab" * 8] = job = app._restore({"id": "ab" * 8, "title": "x", "started": time.time() - 9, "ended": time.time() - 5, "status": "attention", "network": dict(net),
                                                     "result": {"status": "attention", "kind": "health", "stages": [host, stage], "measurements": {"internet_ms": 999}, "findings": [], "headline": "x"}})
            gateway = lambda s: next(c["status"] for c in s["cards"] if c["id"] == "gateway")
            with mock.patch.object(app, "network", return_value=net):
                s = app.status(who)
                self.assertEqual((gateway(s), s["overall"], s["server"]["value"]), ("healthy", "attention", "The clock of this server is wrong"))
                self.assertEqual(next(c["status"] for c in s["cards"] if c["id"] == "latency"), "attention")
                job.ended -= 3601
                self.assertEqual(gateway(app.status(who)), "untested")
                job.ended += 3601
            for change in ({"gateway": "192.0.2.254"}, {"dns": []}):
                with mock.patch.object(app, "network", return_value=dict(net, **change)):
                    s = app.status(who)
                    self.assertEqual((gateway(s), s["overall"], s["server"]), ("untested", "untested", None))

    def test_damaged_accounts_let_nobody_in(self):
        for text in ("", "{", "7", '[{"name": "x"}]', '[{"name": "x", "role": "administrator", "hash": "", "salt": "", "rounds": 1}]'):
            with tempfile.TemporaryDirectory() as d:
                with open(d + "/accounts.json", "w") as f:
                    f.write(text)
                a = permissions.Accounts(d)
                self.assertEqual(a.list(), [])
                self.assertIsNone(a.check("x", ""))

    def test_report_times(self):
        base = dict(settings.DEFAULTS, timezone="America/Chicago")
        if __import__("sys").version_info >= (3, 9):
            self.assertEqual(reports.when(1767225600, dict(base, time_format="24")), "2025-12-31 18:00:00 CST")
            self.assertEqual(reports.when(1767225600, dict(base, time_format="12")), "12/31/2025 06:00:00 PM CST")
        self.assertRegex(reports.when(1767225600, dict(base, timezone="No/Where")), r"^20\d\d-")

    def test_every_workflow_can_be_described(self):
        for w in workflows.WORKFLOWS:
            self.assertTrue(w["title"] and w["short"] and w["icon"])
        self.assertRaises(core.UserError, settings.validate, {"x": 1})


if __name__ == "__main__":
    unittest.main()
