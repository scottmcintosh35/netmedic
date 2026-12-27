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
from netmedic import core, kernel, web  # noqa: E402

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


class Guide(unittest.TestCase):
    """The explanations and examples have to stay true to the commands."""

    def test_every_command_and_option_is_explained(self):
        from netmedic import guide
        from netmedic.cli import build_parser
        parser, commands = build_parser()
        self.assertEqual(set(guide.GUIDE), set(commands))
        for name, c in commands.items():
            for a in c["parser"]._actions:
                self.assertTrue(a.help or a.dest == "family", "%s: %s has no help" % (name, a.dest))
            text = c["parser"].format_help()
            self.assertIn("examples:", text)
            self.assertNotRegex(text, r"[{]gateway|[{]iface|[?][.]")
        for key in guide.OPTIONS:
            command, _, dest = key.rpartition(".")
            self.assertTrue(any(a.dest == dest for n in ([command] if command else commands) for a in commands[n]["parser"]._actions), "%s explains nothing" % key)

    def test_every_example_runs_from_the_form(self):
        """An example gives the same command in the browser as on the command line."""
        import shlex
        from netmedic import guide
        from netmedic.cli import build_parser
        parse = lambda argv: guide.parse(build_parser()[0], argv, build_parser()[1])
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "x.pcap"), "w").close()
            for c in web.describe_commands()["commands"]:
                self.assertTrue(c["examples"] and c["about"] and c["sample"], c["name"])
                for x in c["examples"]:
                    values = {k: v.format(**guide.TYPICAL) if isinstance(v, str) else v for k, v in x["values"].items()}
                    if c["name"] == "pcap":
                        values["file"] = "x.pcap"
                    argv, env, _ = web.build_argv(c["name"], values, d)
                    got = vars(parse(argv))
                    if env:
                        got["community"] = env["NETMEDIC_SNMP_COMMUNITY"]
                    want = vars(parse(shlex.split(x["run"].format(**guide.TYPICAL))))
                    for k in want:
                        if k not in ("file", "old", "new", "write", "log", "output", "max_mb", "func"):
                            self.assertEqual(got[k], want[k], (x["run"], k))

    def test_filters_in_examples(self):
        from netmedic import guide
        from netmedic.cli import build_parser
        from netmedic.cmd_capture import compile_filter
        for name in ("capture", "pcap"):
            for run, _ in guide.GUIDE[name]["examples"]:
                compile_filter(guide.parse(build_parser()[0], run.split(), build_parser()[1]).filter)

    def test_words_after_options(self):
        """Every supported Python has to accept these; argparse itself differs between versions."""
        from netmedic import guide
        from netmedic.cli import build_parser
        parse = lambda text: vars(guide.parse(build_parser()[0], text.split(), build_parser()[1]))
        for text, want in (("pcap f --print dns", {"filter": ["dns"], "print": True}), ("pcap f host 1.2.3.4 --top 3 and tcp", {"filter": "host 1.2.3.4 and tcp".split()}),
                           ("ping a -c 5 b", {"targets": ["a", "b"], "count": 5}), ("check h -4 443", {"target": "h", "port": 443}),
                           ("dns x -s 1.1.1.1 MX", {"name": "x", "type": "MX"}), ("diff -j a b", {"old": "a", "new": "b"}), ("monitor -t 5 a b", {"targets": ["a", "b"]})):
            got = parse(text)
            self.assertEqual({k: got[k] for k in want}, want, text)
        for text in ("links eth0 eth1", "check h -4 x", "pcap f --nope", "listen 5 6", "pcap f --print -x"):
            with self.assertRaises(SystemExit, msg=text), open(os.devnull, "w") as null, __import__("contextlib").redirect_stderr(null):
                parse(text)


needs_netlink = unittest.skipIf(kernel.blocked(), "this environment does not let programs read the network settings: %s" % kernel.blocked())


class Base(unittest.TestCase):
    """A running server, and ways to talk to it."""
    how = ["-m", "netmedic"]

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        cls.launch()

    @classmethod
    def launch(cls):
        env = dict(os.environ, NETMEDIC_PASSWORD=PASSWORD, PYTHONPATH=ROOT)
        for _ in range(5):                                 # another test can take the free port just before NetMedic does
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                cls.port = s.getsockname()[1]
            cls.p = subprocess.Popen(["sh", "-c", 'trap "" INT; exec "$@"', "sh", sys.executable] + cls.how + ["web", "-p", str(cls.port), "--data", cls.dir], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            for _ in range(100):
                try:
                    socket.create_connection(("127.0.0.1", cls.port), 1).close()
                    time.sleep(0.05)
                    break
                except OSError:
                    if cls.p.poll() is not None:
                        break
                    time.sleep(0.1)
            try:
                if cls.p.poll() is None and cls.call("GET", "/healthz")[0] == 200:
                    break
            except OSError:
                pass
            cls.p.kill()
            cls.p.communicate()
        cls.cookie = cls.sign_in()

    @classmethod
    def quit(cls):
        cls.p.send_signal(signal.SIGTERM)
        cls.p.communicate(timeout=10)

    @classmethod
    def tearDownClass(cls):
        cls.quit()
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
    def sign_in(cls, name="", password=PASSWORD):
        status, _, r = cls.call("POST", "/api/login", dict({"password": password}, **({"name": name} if name else {})))
        assert status == 200, status
        cookie = r.getheader("Set-Cookie")
        assert "HttpOnly" in cookie and "SameSite=Strict" in cookie
        return cookie.split(";")[0]

    def events(self, command, values, stop_after=None):
        status, data, _ = self.call("POST", "/api/jobs", {"command": command, "values": values}, self.cookie)
        self.assertEqual(status, 201, data)
        job = json.loads(data)["id"]
        before = b""
        if stop_after is not None:                         # after this text was shown: a busy computer may need seconds to start a command
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
            c.request("GET", "/api/jobs/%s/events" % job, headers={"Cookie": self.cookie})
            stream = c.getresponse()
            while stop_after not in before:
                line = stream.readline()
                self.assertTrue(line, before)
                before += line
            c.close()
            self.assertEqual(self.call("POST", "/api/jobs/%s/stop" % job, {}, self.cookie)[0], 200)
        _, data, r = self.call("GET", "/api/jobs/%s/events" % job, cookie=self.cookie)
        self.assertEqual(r.getheader("Content-Type"), "text/event-stream")
        return [json.loads(x) for x in re.findall(rb"^data: (.*)$", data, re.M)]


class Leaving(Base):
    """A server that is told to end while it takes a request. Python can make another error of an exception that a signal raises there ("release unlocked lock"), and the server goes on after an error in a request."""
    how = ["-c", """if 1:
        import os, runpy, signal, socketserver, sys
        take = socketserver.ThreadingMixIn.process_request
        def process_request(self, request, address):
            take(self, request, address)
            if os.path.exists(os.path.join(sys.argv[sys.argv.index("--data") + 1], "now")):
                try:
                    os.kill(os.getpid(), signal.SIGTERM)
                    sum(range(1000))
                except KeyboardInterrupt:
                    raise RuntimeError("release unlocked lock")
        socketserver.ThreadingMixIn.process_request = process_request
        sys.argv[0] = "netmedic"
        runpy.run_module("netmedic", run_name="__main__")"""]

    def test_the_signal_is_not_lost(self):
        with open(os.path.join(self.dir, "now"), "w"):
            pass
        with socket.create_connection(("127.0.0.1", self.port), 5):
            self.assertEqual(self.p.wait(timeout=5), 0)


class Server(Base):
    def test_nothing_without_signing_in(self):
        for method, path in (("GET", "/api/status"), ("GET", "/api/help"), ("POST", "/api/solve"), ("GET", "/api/settings"), ("POST", "/api/settings"), ("GET", "/api/services"), ("POST", "/api/services"),
                             ("GET", "/api/accounts"), ("POST", "/api/accounts"), ("DELETE", "/api/accounts/x"), ("DELETE", "/api/history"), ("GET", "/api/jobs/0123456789abcdef/report"),
                             ("GET", "/api/jobs/0123456789abcdef/result"), ("POST", "/api/jobs/0123456789abcdef/again"), ("DELETE", "/api/jobs/0123456789abcdef"), ("GET", "/api/commands"), ("GET", "/api/favorites"), ("POST", "/api/favorites"), ("GET", "/api/overview"), ("GET", "/api/jobs"), ("POST", "/api/jobs"), ("GET", "/api/files"),
                             ("GET", "/api/files/x.pcap"), ("DELETE", "/api/files/x.pcap"), ("POST", "/api/files/x.pcap"), ("GET", "/api/jobs/0123456789abcdef/events")):
            for cookie in (None, "netmedic_session=" + "a" * 43):
                self.assertEqual(self.call(method, path, {} if method == "POST" else None, cookie)[0], 401, path)
        for path in list(web.ASSETS) + ["/healthz"]:
            self.assertEqual(self.call("GET", path)[0], 200, path)
        about = json.loads(self.call("GET", "/api/session")[1])
        self.assertEqual(set(about.pop("brand")), {"name", "organization", "welcome", "contact", "own", "logo", "favicon", "colors", "wall"})
        self.assertEqual(about, {"accounts": False, "sso": ""})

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
        events = self.events("ping", {"targets": "127.0.0.1", "count": "0"}, stop_after=b"ttl")
        self.assertTrue(events[-1]["stopped"])
        self.assertIn("loss", json.dumps(events).lower())

    def test_stop_in_the_first_moment(self):
        """The command is still starting. Until 1.7.1, the stop was lost if NetMedic had been started with SIGINT ignored: the command ran for 12 more seconds until it was killed."""
        for _ in range(3):
            began = time.monotonic()
            events = self.events("ping", {"targets": "127.0.0.1", "count": "0"}, stop_after=b"")
            self.assertTrue(events[-1]["stopped"])
            self.assertNotEqual(events[-1]["code"], -9, events)
            self.assertLess(time.monotonic() - began, 11)

    @needs_netlink
    def test_report_and_snapshot(self):
        done = self.events("report", {"offline": True})[-1]
        status, data, r = self.call("GET", "/api/files/" + done["file"], cookie=self.cookie)
        self.assertEqual(status, 200)
        self.assertIn(b"netmedic", data)
        self.assertIn("attachment", r.getheader("Content-Disposition"))
        self.assertEqual(self.events("snapshot", {"name": "before"})[-1]["code"], 0)
        self.assertIn("before", json.loads(self.call("GET", "/api/files", cookie=self.cookie)[1])["snapshots"])
        said = self.events("diff", {"old": "before"})
        found = [e["text"] for e in said if e["t"] == "item" and e["text"] != "nothing changed"]                   # another program on this computer may open or close a port meanwhile
        self.assertEqual(([t for t in found if not t.startswith("listening ")], said[-1]["code"]), ([], int(bool(found))))

    def test_upload(self):
        pcap = bytes.fromhex("d4c3b2a1020004000000000000000000ffff000001000000")
        self.assertEqual(self.call("POST", "/api/files/up.pcap", pcap, self.cookie)[0], 201)
        self.assertEqual(self.call("POST", "/api/files/up.html", pcap, self.cookie)[0], 400)
        self.assertEqual(self.call("GET", "/api/files/up.pcap", cookie=self.cookie)[1], pcap)
        self.assertEqual(self.events("pcap", {"file": "up.pcap"})[-1]["t"], "done")
        self.assertEqual(self.call("DELETE", "/api/files/up.pcap", None, self.cookie)[0], 200)
        self.assertEqual(self.call("GET", "/api/files/up.pcap", cookie=self.cookie)[0], 404)

    def test_favorites(self):
        def star(on=True, command="ping", **values):
            status, data, _ = self.call("POST", "/api/favorites", {"command": command, "values": values, "on": on}, self.cookie)
            return status, json.loads(data)
        self.assertEqual(star()[0], 200)
        self.assertEqual(star(targets="192.0.2.1", count="50", df=False)[0], 200)
        self.assertEqual(star(targets="192.0.2.1", count="50")[0], 200)              # twice is still once
        _, all_ = star(command="snmp", target="192.0.2.2", community="hidden")
        self.assertEqual([f["title"] for f in all_], ["ping", "ping 192.0.2.1 --count=50", "snmp 192.0.2.2"])
        with open(os.path.join(self.dir, "favorites.json")) as f:
            self.assertNotIn("hidden", f.read())
        self.assertEqual(len(web.App(PASSWORD, self.dir).favorites), 3)                # they survive a restart
        self.assertEqual(star(command="capture", write=True, time="5")[1][-1]["title"], "capture --time=5 --write")
        for bad in (dict(command="web"), dict(command="nope"), dict(command=["x"]), dict(targets="--json"), dict(targets="a", x="1"), dict(on="yes")):
            self.assertEqual(star(**bad)[0], 400, bad)
        self.assertEqual([f["title"] for f in star(False)[1]][0], "ping 192.0.2.1 --count=50")
        self.assertEqual(json.loads(self.call("GET", "/api/favorites", cookie=self.cookie)[1]), star(False)[1])

    def test_damaged_favorites_do_not_stop_the_start(self):
        for text in ("", "{", "7", "[1]", '[{"command": "ping"}]', '[{"command": "gone", "values": {}, "title": "gone"}]'):
            with tempfile.TemporaryDirectory() as d:
                with open(d + "/favorites.json", "w") as f:
                    f.write(text)
                self.assertEqual(web.App(PASSWORD, d).favorites, [])

    def test_sign_out(self):
        cookie = self.sign_in()
        self.assertEqual(self.call("GET", "/api/jobs", cookie=cookie)[0], 200)
        self.assertEqual(self.call("POST", "/api/logout", {}, cookie)[0], 200)
        self.assertEqual(self.call("GET", "/api/jobs", cookie=cookie)[0], 401)

    @needs_netlink
    def test_overview(self):
        d = json.loads(self.call("GET", "/api/overview", cookie=self.cookie)[1])
        self.assertIn("lo", [x["name"] for x in d["links"]])


class Watching(Base):
    """Monitoring from the outside: a real server, a real service that fails and comes back, and somebody who gets the messages."""

    def get(self, path):
        status, data, _ = self.call("GET", path, cookie=self.cookie)
        self.assertEqual(status, 200, (path, data))
        return json.loads(data)

    def post(self, path, body):
        status, data, _ = self.call("POST", path, body, self.cookie)
        self.assertIn(status, (200, 201), (path, data))
        return json.loads(data)

    def wait(self, what, seconds=40):
        end = time.time() + seconds
        while time.time() < end:
            got = what()
            if got:
                return got
            time.sleep(0.3)
        self.fail("waited %d s; the page shows %s" % (seconds, {k: v for k, v in self.get("/api/monitor?period=1h").items() if k != "periods"}))

    def test_an_outage_across_a_restart(self):
        import http.server
        import threading
        got = []

        class Hook(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                got.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(204)
                self.end_headers()

            def log_message(self, *_):
                pass
        hook = http.server.HTTPServer(("127.0.0.1", 0), Hook)
        threading.Thread(target=hook.serve_forever, daemon=True).start()
        self.addCleanup(hook.server_close)
        self.addCleanup(hook.shutdown)
        ledger = socket.socket()
        ledger.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        ledger.bind(("127.0.0.1", 0))                                              # reserved, but nobody listens yet: the service is down
        self.addCleanup(ledger.close)
        self.assertFalse(self.get("/api/monitor?period=24h")["on"])                # off until somebody turns it on
        self.assertEqual(self.get("/api/status")["monitor"], {"on": False, "problem": None})
        key = "service:" + self.post("/api/services", {"name": "Ledger", "type": "tcp", "address": "127.0.0.1", "port": ledger.getsockname()[1]})["id"]
        self.post("/api/alerts", {"webhook": {"on": True, "url": "http://127.0.0.1:%d/hook" % hook.server_port}})
        self.post("/api/settings", {"offline": False, "monitor": True, "monitor_interval": 30, "monitor_fail_after": 1, "monitor_recover_after": 1, "internet_targets": ["127.0.0.1"], "monitor_parts": ["internet", "services"], "alert_slow": False})
        row = lambda: next((t for t in self.get("/api/monitor?period=1h")["targets"] if t["key"] == key and t["status"] == "problem"), None)
        self.wait(row, 10)
        home = self.wait(lambda: (lambda d: d if any(c["id"] == "internet" and c["status"] == "healthy" for c in d["cards"]) else None)(self.get("/api/status")), 10)
        self.assertEqual((home["monitor"]["headline"], home["overall"]), ("Ledger does not answer", "problem"))
        self.wait(lambda: got)                                                     # one message, about 15 seconds later
        self.assertEqual((got[0]["title"], got[0]["events"][0]["event"]), ("NetMedic: Ledger does not answer", "problem"))
        began = self.get("/api/monitor?period=1h")["incidents"][0]["start"]
        self.quit()                                                                # an update of the container
        ledger.listen(5)
        type(self).launch()
        ended = self.wait(lambda: [i for i in self.get("/api/monitor?period=1h")["incidents"] if i["end"]], 20)
        self.assertEqual((len(ended), ended[0]["start"], ended[0]["cut"], ended[0]["told"]), (1, began, False, True))
        self.wait(lambda: len(got) > 1)
        self.assertEqual([g["events"][0]["event"] for g in got], ["problem", "recovered"])
        self.assertIn("Ledger works again.", got[1]["text"])
        shown = next(t for t in self.get("/api/monitor?period=24h")["targets"] if t["key"] == key)
        self.assertEqual((shown["status"], shown["outages"]), ("healthy", 1))
        self.assertLess(shown["uptime"], 100)
        points = self.get("/api/monitor/series?period=1h&target=" + key)["points"]
        self.assertTrue(points[0]["failed"] and not points[-1]["failed"], points)
        r = subprocess.run([sys.executable, "-m", "netmedic", "history", "--period", "1h", "--data", self.dir, "--json"], cwd=ROOT, stdout=subprocess.PIPE)
        self.assertEqual([t["outages"] for t in json.loads(r.stdout)["targets"] if t["name"] == "Ledger"], [1])
        text = self.call("GET", "/api/monitor/reports/week-now?format=text&download=1", cookie=self.cookie)
        self.assertIn(b"Ledger", text[1])
        self.assertIn("NM-WEEK-", text[2].getheader("Content-Disposition"))
        self.assertIn("default-src 'none'", self.call("GET", "/api/monitor/reports/month-now?format=html", cookie=self.cookie)[2].getheader("Content-Security-Policy"))
        self.assertEqual(self.call("DELETE", "/api/monitor", None, self.cookie)[0], 200)
        self.assertEqual(self.get("/api/monitor?period=90d")["incidents"], [])
        for bad in ("/api/monitor?period=2h", "/api/monitor/series?target=x&period=1h", "/api/monitor/reports/week-2001-01-01", "/api/monitor/reports/week-now?format=exe"):
            self.assertEqual(self.call("GET", bad, cookie=self.cookie)[0], 400, bad)

    @needs_netlink
    def test_a_baseline_from_saving_to_comparing(self):
        self.post("/api/settings", {"offline": True})                              # only the local network is measured
        status, data, _ = self.call("POST", "/api/baselines", {"name": "Test"}, self.cookie)
        if status == 409:
            self.assertTrue(json.loads(data)["problems"])
            b = self.post("/api/baselines", {"name": "Test", "anyway": True})
            self.assertFalse(b["healthy"])
            self.assertEqual(self.call("GET", "/api/changes", cookie=self.cookie)[0], 400)    # it is not used by itself
        else:
            b = json.loads(data)
        d = self.get("/api/changes?baseline=" + b["id"])
        self.assertEqual((d["baseline"]["name"], [c for c in d["changes"] if c["severity"] != "info"]), ("Test", []))
        self.assertEqual(self.call("DELETE", "/api/baselines/" + b["id"], None, self.cookie)[0], 200)
        self.assertEqual(self.get("/api/baselines"), [])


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
