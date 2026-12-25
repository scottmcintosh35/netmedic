#!/usr/bin/env python3
"""The browser interface: sign-in, request checks, running commands, files."""
import http.client
import json
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from netmedic import core, web  # noqa: E402

PASSWORD = "correct horse battery"


class Arguments(unittest.TestCase):
    """Turning form values into an argument list."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.dir))

    def argv(self, command, **values):
        return web.build_argv(command, values, self.dir)[0]

    def test_build(self):
        self.assertEqual(self.argv("ping", targets="a b", count="3", df=True, family="6"), ["ping", "--count=3", "--df", "-6", "--", "a", "b"])
        self.assertEqual(self.argv("dns", name="example.com @1.1.1.1"), ["dns", "--server=1.1.1.1", "--", "example.com", "A"])
        self.assertEqual(self.argv("diff", new="later"), ["diff", "--", "baseline", "later"])
        self.assertEqual(self.argv("doctor", internet="--json"), ["doctor", "--internet=--json"])

    def test_every_command_parses(self):
        from netmedic.cli import build_parser, normalise
        sample = {"number": "5", "flag": True, "iface": "lo", "text": "1", "secret": "s", "snapshot": "baseline"}
        open(os.path.join(self.dir, "x.pcap"), "w").close()
        for c in web.describe_commands()["commands"]:
            values = {f["dest"]: "x.pcap" if f["kind"] == "file" else f["choices"][-1][0] if f["kind"] == "select" else sample[f["kind"]] for f in c["fields"]}
            if values.get("tcp") and values.get("udp"):
                with self.assertRaises(core.UserError):
                    web.build_argv(c["name"], values, self.dir)
                del values["udp"]
            for v in (values, {f["dest"]: values[f["dest"]] for f in c["fields"] if f["required"]}):
                args = build_parser()[0].parse_args(normalise(web.build_argv(c["name"], v, self.dir)[0]))
                self.assertEqual(args.command, c["name"])

    def test_refused(self):
        for command, values in (("web", {}), ("completion", {}), ("nope", {}), (None, {}), ("ping", {}), ("ping", {"targets": "--json"}), ("ping", {"targets": "a -i x"}),
                                ("ping", {"targets": "a", "netns": "x"}), ("ping", {"targets": "a", "json": True}), ("ping", {"targets": "a", "count": "x"}),
                                ("ping", {"targets": "a\nb"}), ("ping", {"targets": "a", "df": "yes"}), ("ping", {"targets": "a", "family": "5"}), ("ping", []),
                                ("pcap", {"file": "../../etc/passwd"}), ("pcap", {"file": "/etc/passwd"}), ("pcap", {"file": "missing.pcap"}), ("diff", {"old": "/etc/passwd"}),
                                ("snapshot", {"name": "../x"}), ("snapshot", {"file": "/tmp/x"}), ("capture", {"write": "/etc/x"}), ("capture", {"max_mb": "9999"}), ("dns", {"name": "-x"})):
            with self.assertRaises(core.UserError, msg="%s %s" % (command, values)):
                web.build_argv(command, values, self.dir)

    def test_community_is_not_on_the_command_line(self):
        argv, env, _ = web.build_argv("snmp", {"target": "h", "community": "hidden"}, self.dir)
        self.assertNotIn("hidden", " ".join(argv))
        self.assertEqual(env, {"NETMEDIC_SNMP_COMMUNITY": "hidden"})

    def test_files_stay_in_the_folder(self):
        for command, values in (("capture", {"write": True}), ("report", {}), ("monitor", {"targets": "h", "log": True})):
            argv, _, saved = web.build_argv(command, values, self.dir)
            self.assertTrue(any(a.endswith("=" + os.path.join(self.dir, saved)) for a in argv), argv)


class Server(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            cls.port = s.getsockname()[1]
        env = dict(os.environ, NETMEDIC_PASSWORD=PASSWORD, PYTHONPATH=ROOT)
        cls.p = subprocess.Popen([sys.executable, "-m", "netmedic", "web", "-p", str(cls.port), "--data", cls.dir], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", cls.port), 1).close()
                break
            except OSError:
                time.sleep(0.1)
        cls.cookie = cls.sign_in()

    @classmethod
    def tearDownClass(cls):
        cls.p.send_signal(signal.SIGTERM)
        cls.p.communicate(timeout=10)
        __import__("shutil").rmtree(cls.dir)

    @classmethod
    def call(cls, method, path, body=None, cookie=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", cls.port, timeout=30)
        head = {"X-Netmedic": "1"} if headers is None else dict(headers)
        if cookie:
            head["Cookie"] = cookie
        c.request(method, path, json.dumps(body) if isinstance(body, dict) else body, head)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, data, r

    @classmethod
    def sign_in(cls):
        status, _, r = cls.call("POST", "/api/login", {"password": PASSWORD})
        assert status == 200, status
        cookie = r.getheader("Set-Cookie")
        assert "HttpOnly" in cookie and "SameSite=Strict" in cookie
        return cookie.split(";")[0]

    def events(self, command, values, stop_after=None):
        status, data, _ = self.call("POST", "/api/jobs", {"command": command, "values": values}, self.cookie)
        self.assertEqual(status, 201, data)
        job = json.loads(data)["id"]
        if stop_after:
            time.sleep(stop_after)
            self.assertEqual(self.call("POST", "/api/jobs/%s/stop" % job, {}, self.cookie)[0], 200)
        _, data, r = self.call("GET", "/api/jobs/%s/events" % job, cookie=self.cookie)
        self.assertEqual(r.getheader("Content-Type"), "text/event-stream")
        return [json.loads(x) for x in re.findall(rb"^data: (.*)$", data, re.M)]

    def test_nothing_without_signing_in(self):
        for method, path in (("GET", "/api/commands"), ("GET", "/api/overview"), ("GET", "/api/jobs"), ("POST", "/api/jobs"), ("GET", "/api/files"),
                             ("GET", "/api/files/x.pcap"), ("DELETE", "/api/files/x.pcap"), ("POST", "/api/files/x.pcap"), ("GET", "/api/jobs/0123456789abcdef/events")):
            for cookie in (None, "netmedic_session=" + "a" * 43):
                self.assertEqual(self.call(method, path, {} if method == "POST" else None, cookie)[0], 401, path)
        for path in ("/", "/app.js", "/style.css", "/icon.svg", "/healthz"):
            self.assertEqual(self.call("GET", path)[0], 200)

    def test_page_headers(self):
        _, body, r = self.call("GET", "/")
        self.assertIn("script-src 'self'", r.getheader("Content-Security-Policy"))
        self.assertIn("frame-ancestors 'none'", r.getheader("Content-Security-Policy"))
        self.assertNotRegex(body.decode(), r"https?://")
        self.assertNotRegex(body.decode(), r"style=|onclick=")

    def test_other_sites_cannot_post(self):
        self.assertEqual(self.call("POST", "/api/jobs", {"command": "subnet", "values": {"values": "10.0.0.0/24"}}, self.cookie, headers={})[0], 403)
        self.assertEqual(self.call("DELETE", "/api/files/x.pcap", None, self.cookie, headers={})[0], 403)

    def test_bad_requests(self):
        for path in ("/api/files/..%2fpassword", "/api/files/%2e%2e", "/api/files/.hidden", "/api/files/a%00b"):
            self.assertEqual(self.call("GET", path, cookie=self.cookie)[0], 400, path)
        for path in ("/../netmedic/web.py", "/web.py", "/api/jobs/ffffffffffffffff", "/api/nope"):
            self.assertEqual(self.call("GET", path, cookie=self.cookie)[0], 404, path)
        for body in ("", "[]", "{", '{"command": 5}', '{"command": "ping", "values": 7}', '{"command": "ping", "values": {"targets": ["a"], "x": 1}}'):
            self.assertEqual(self.call("POST", "/api/jobs", body, self.cookie)[0], 400, body)
        self.assertEqual(self.call("POST", "/api/jobs", "x" * 70000, self.cookie)[0], 413)

    def test_run(self):
        events = self.events("subnet", {"values": "192.0.2.0/24"})
        self.assertEqual(events[-1]["t"], "done")
        self.assertEqual(events[-1]["code"], 0)
        self.assertIn("192.0.2.255", json.dumps(events))
        events = self.events("check", {"target": "127.0.0.1:1"})
        self.assertEqual(events[-1]["code"], 1)
        self.assertTrue(any(e["t"] == "item" and e["severity"] == "bad" for e in events))
        events = self.events("route", {"target": "$(id); `id`"})
        self.assertNotIn("uid=", json.dumps(events))
        self.assertEqual(events[-1]["code"], 2)

    def test_stop_still_summarises(self):
        events = self.events("ping", {"targets": "127.0.0.1", "count": "0"}, stop_after=2.5)
        self.assertTrue(events[-1]["stopped"])
        self.assertIn("loss", json.dumps(events).lower())

    def test_report_and_snapshot(self):
        done = self.events("report", {"offline": True})[-1]
        status, data, r = self.call("GET", "/api/files/" + done["file"], cookie=self.cookie)
        self.assertEqual(status, 200)
        self.assertIn(b"netmedic", data)
        self.assertIn("attachment", r.getheader("Content-Disposition"))
        self.assertEqual(self.events("snapshot", {"name": "before"})[-1]["code"], 0)
        self.assertIn("before", json.loads(self.call("GET", "/api/files", cookie=self.cookie)[1])["snapshots"])
        self.assertEqual(self.events("diff", {"old": "before"})[-1]["code"], 0)

    def test_upload(self):
        pcap = bytes.fromhex("d4c3b2a1020004000000000000000000ffff000001000000")
        self.assertEqual(self.call("POST", "/api/files/up.pcap", pcap, self.cookie)[0], 201)
        self.assertEqual(self.call("POST", "/api/files/up.html", pcap, self.cookie)[0], 400)
        self.assertEqual(self.call("GET", "/api/files/up.pcap", cookie=self.cookie)[1], pcap)
        self.assertEqual(self.events("pcap", {"file": "up.pcap"})[-1]["t"], "done")
        self.assertEqual(self.call("DELETE", "/api/files/up.pcap", None, self.cookie)[0], 200)
        self.assertEqual(self.call("GET", "/api/files/up.pcap", cookie=self.cookie)[0], 404)

    def test_sign_out(self):
        cookie = self.sign_in()
        self.assertEqual(self.call("GET", "/api/jobs", cookie=cookie)[0], 200)
        self.assertEqual(self.call("POST", "/api/logout", {}, cookie)[0], 200)
        self.assertEqual(self.call("GET", "/api/jobs", cookie=cookie)[0], 401)

    def test_overview(self):
        d = json.loads(self.call("GET", "/api/overview", cookie=self.cookie)[1])
        self.assertIn("lo", [x["name"] for x in d["links"]])


class Password(unittest.TestCase):
    def test_guessing_is_slowed(self):
        with tempfile.TemporaryDirectory() as d:
            app = web.App(PASSWORD, d)
            self.assertEqual([app.login("x", "10.0.0.9") for _ in range(5)], [None] * 5)
            self.assertIsInstance(app.login(PASSWORD, "10.0.0.9"), int)
            self.assertIsInstance(app.login(PASSWORD, "10.0.0.8"), str)

    def test_generated_once(self):
        saved = {k: os.environ.pop(k) for k in ("NETMEDIC_PASSWORD", "NETMEDIC_PASSWORD_FILE") if k in os.environ}
        try:
            with tempfile.TemporaryDirectory() as d:
                first, new = web.get_password(d)
                self.assertTrue(new and len(first) >= 20)
                self.assertEqual(web.get_password(d), (first, False))
                self.assertEqual(os.stat(d + "/password").st_mode & 0o77, 0)
            os.environ["NETMEDIC_PASSWORD"] = "short"
            self.assertRaises(core.UserError, web.get_password, "/nonexistent")
        finally:
            os.environ.pop("NETMEDIC_PASSWORD", None)
            os.environ.update(saved)


if __name__ == "__main__":
    unittest.main()
