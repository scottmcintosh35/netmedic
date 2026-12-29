#!/usr/bin/env python3
"""The connections to other systems, against simulated servers. Nothing here talks to a real one."""
import http.server
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netmedic import connections, devices, linkhealth, monitoring, settings  # noqa: E402
from netmedic.core import UserError  # noqa: E402

TOKEN = "test-token-that-nobody-uses"


class Server:
    """A small web server for tests. answer(method, path, headers, body) returns (status, headers, bytes or something for JSON), or None to hang up."""

    def __init__(self, answer):
        outer, self.asked = self, []

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def _do(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                outer.asked.append((self.command, self.path, dict(self.headers), body))
                got = answer(self.command, self.path, self.headers, body)
                if got is None:
                    self.close_connection = True
                    return self.connection.shutdown(socket.SHUT_RDWR)
                status, headers, data = got
                data = data if isinstance(data, bytes) else b"" if data is None else json.dumps(data).encode()
                self.send_response(status)
                for k, v in dict({"Content-Length": str(len(data)), "Content-Type": "application/json"}, **headers).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)
            do_GET = do_POST = do_PATCH = do_PUT = do_DELETE = _do

            def log_message(self, *a):
                pass
        self.http = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.http.daemon_threads = True
        self.url = "http://127.0.0.1:%d" % self.http.server_address[1]
        threading.Thread(target=self.http.serve_forever, args=(0.05,), daemon=True).start()

    def close(self):
        self.http.shutdown()
        self.http.server_close()


class Installation(unittest.TestCase):
    """A data folder with a monitor that does not run by itself."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        os.environ["NETMEDIC_DATA"] = self.folder.name
        self.addCleanup(os.environ.pop, "NETMEDIC_DATA", None)
        self.monitor = monitoring.Monitor(self.folder.name)
        self.links = connections.Connections(self.monitor, self.folder.name)
        self.addCleanup(self.links.close)

    def server(self, answer):
        s = Server(answer)
        self.addCleanup(s.close)
        return s

    def device(self, name, address="", **more):
        return devices.save(self.monitor.store, dict({"name": name, "address": address, "category": "server"}, **more))


class Example(connections.Service):
    """A connection to a system that only exists here."""
    name, title = "example", "Example"
    fields = [("a", "on", "flag", False, "On", "", None), ("a", "url", "address", "", "Address", "", None), ("a", "token", "secret", "", "Token", "", None), ("a", "ca", "pem", "", "Certificate", "", None), ("a", "every", "number", 5, "Every", "", (1, 60))]
    said, rounds = None, 0

    def round(self, now):
        self.rounds += 1
        if self.said:
            raise self.said
        return {"things": 3}


class Settings(Installation):
    def setUp(self):
        super().setUp()
        self.x = Example(self.links)

    def test_a_token_is_stored_but_never_shown(self):
        self.x.save({"on": True, "url": "https://one.example.net/", "token": TOKEN})
        self.assertNotIn(TOKEN, json.dumps(self.x.view()))
        self.assertTrue(next(f for f in self.x.view()["fields"] if f["key"] == "token")["set"])
        self.assertEqual(os.stat(self.x.path).st_mode & 0o777, 0o600)
        self.assertEqual(Example(self.links).set, self.x.set, "it is read again")
        self.x.save({"every": 10, "token": ""})
        self.assertEqual((self.x.set["token"], self.x.set["every"]), (TOKEN, 10), "an empty field keeps it")
        self.x.save({"token": None})
        self.assertEqual(self.x.set["token"], "", "and it can be deleted")

    def test_a_token_never_goes_to_another_address(self):
        self.x.save({"on": True, "url": "https://one.example.net", "token": TOKEN})
        self.links.db.link("example", "7", 1, 1.0, "name", 1.0)
        self.x.save({"url": "https://two.example.net"})
        self.assertEqual((self.x.set["token"], self.links.db.all("SELECT * FROM link")), ("", []))
        self.x.save({"url": "https://three.example.net", "token": TOKEN})
        self.assertEqual(self.x.set["token"], TOKEN)

    def test_wrong_settings(self):
        for bad in ({"url": "ftp://x"}, {"url": "https://x/?a=b"}, {"url": 5}, {"token": "two\nlines"}, {"token": 5}, {"every": 0}, {"every": True}, {"on": 1}, {"ca": "no certificate"}, {"other": 1}, []):
            self.assertRaises(UserError, self.x.save, bad)
        self.assertFalse(os.path.exists(self.x.path))

    def test_a_damaged_file(self):
        with open(self.x.path, "w") as f:
            f.write("{")
        x = Example(self.links)
        self.assertEqual((x.on, x.state()["status"]), (False, "problem"))
        x.save({"on": True})
        self.assertTrue(x.on)

    def test_nothing_is_made_until_it_is_used(self):
        self.links.services["example"] = self.x
        self.assertIsNone(self.links.tick(settings.current(), time.time()))
        self.assertEqual((self.links.used(), self.x.state()["status"]), (False, "untested"))
        self.assertFalse(os.path.exists(os.path.join(self.folder.name, connections.FILE)))

    def test_forgetting(self):
        self.x.save({"on": True, "url": "https://one.example.net", "token": TOKEN})
        self.x.run()
        self.x.forget()
        self.assertEqual((self.x.on, os.path.exists(self.x.path), self.x.state()["worked"]), (False, False, None))


class Schedule(Installation):
    def setUp(self):
        super().setUp()
        self.x = self.links.services["example"] = Example(self.links)
        self.x.save({"on": True, "url": "https://one.example.net", "token": TOKEN})

    def test_it_works_at_intervals(self):
        now = time.time()
        self.assertTrue(self.x.due(now))
        self.x.run()
        self.assertEqual((self.x.due(now + 200), self.x.due(now + 301), self.x.state()["status"], self.x.state()["info"]), (False, True, "healthy", {"things": 3}))
        self.assertTrue(self.x.due(now - 200000), "the clock was set back")

    def test_it_waits_longer_after_each_failure(self):
        self.x.run()
        self.x.said = UserError("the token %s is wrong" % TOKEN)
        waits = []
        for _ in range(8):
            self.x.run()
            r = self.links.db.one("SELECT * FROM service")
            waits.append(round(r["next"] - r["tried"]))
        self.assertEqual(waits, [60, 120, 300, 600, 1800, 3600, 3600, 3600])
        self.assertNotIn(TOKEN, r["error"])
        self.assertEqual((self.x.state()["status"], bool(self.x.state()["worked"])), ("attention", True), "it worked just now")
        self.x.said = connections.Refused("too many", 429, wait=7000)
        self.x.run()
        r = self.links.db.one("SELECT * FROM service")
        self.assertEqual(round(r["next"] - r["tried"]), 7000, "as long as the other side wants")
        self.x.said = None
        self.x.save({"every": 6})
        self.assertTrue(self.x.due(time.time()), "new settings are tried at once")

    def test_an_internal_error_is_caught(self):
        self.x.said = KeyError("x")
        self.x.busy = True
        self.x.run()
        self.assertEqual((self.x.busy, self.x.state()["error"]), (False, "internal error: KeyError"))

    def test_the_loop_starts_it(self):
        self.assertEqual(self.links.tick(settings.current(), time.time()), 5.0)
        for _ in range(100):
            if self.x.rounds and not self.x.busy:
                break
            time.sleep(0.01)
        self.links.tick(settings.current(), time.time())
        self.assertEqual(self.x.rounds, 1)

    def test_a_link_ends_with_its_device(self):
        a, b, born = self.device("One"), self.device("Two"), self.links.born()
        for n, d in (("1", a), ("2", b)):
            self.links.db.link("example", n, d, self.links.born()[d], "name", 1.0)
        self.assertEqual(self.links.db.device_links("example", self.links.born()), {"1": a, "2": b})
        self.links.db.link("example", "3", a, self.links.born()[a], "by hand", 2.0)
        self.assertEqual(self.links.db.device_links("example", self.links.born()), {"3": a, "2": b}, "one device, one record")
        devices.delete(self.monitor.store, b)
        self.assertEqual(self.links.db.device_links("example", self.links.born()), {"3": a})
        self.links.clean_up(settings.current(), time.time())
        self.assertEqual(self.links.db.one("SELECT count(*) AS n FROM link")["n"], 1)
        self.assertTrue(born)


class Health(Installation):
    """The Integration Health Center: what is said about each connection."""

    def setUp(self):
        super().setUp()
        self.x = self.links.services["example"] = Example(self.links)
        self.x.save({"on": True, "url": "http://127.0.0.1:1", "token": TOKEN})

    def row(self):
        return next(r for r in linkhealth.view(self.links, time.time()) if r["id"] == "example")

    def put(self, *records):
        self.links.db.write(("DELETE FROM remote WHERE service = 'example'", ()), *[("INSERT INTO remote VALUES ('example', 'host', ?, ?, ?, 1)", (ref, name, data)) for ref, name, data in records])

    def test_what_a_round_has_brought(self):
        r = self.row()
        self.assertEqual((r["rounds"], r["access"], r["failures"], r["certificate"]["text"]), ([], "Not tested yet", 0, "Not encrypted"))
        self.x.round = lambda now: self.put(("1", "a", "{}"), ("2", "b", "{}"))
        self.x.run()
        self.assertEqual([self.row()[k] for k in ("got", "changed", "access", "cause", "stale")], [2, 2, "Accepted", "", False])
        self.x.round = lambda now: self.put(("1", "a", "{}"), ("3", "c", "{}"))
        self.x.run()
        self.assertEqual([self.row()[k] for k in ("got", "changed")], [2, 2], "one is gone, one is new")
        self.x.run()
        self.assertEqual((self.row()["changed"], len(self.row()["rounds"])), (0, 3))

    def test_what_went_wrong_and_what_helps(self):
        self.x.run()

        def fail(e):
            def go(now):
                raise e
            self.x.round = go
            self.x.run()
            return self.row()
        for e, access, cause in ((connections.Refused("no", 401), "Not accepted", "The access is not accepted"), (connections.Refused("no", 403), "Not enough rights", "The access may not do enough"), (connections.Refused("slow down", 429, 30), "Not known now", "The other system asks to wait"),
                                 (UserError("one.example.net: it did not answer in time"), "Not known now", "It answers too slowly"), (UserError("one.example.net: its name cannot be found"), "Not known now", "It cannot be reached"),
                                 (UserError("one.example.net: its certificate has expired"), "Not known now", "The certificate is not accepted"), (connections.Refused("oh", 502), "Not known now", "The other system has an error of its own"), (KeyError("x"), "Not known now", "The last synchronization did not work")):
            with self.subTest(e=repr(e)):
                r = fail(e)
                self.assertEqual((r["access"], r["cause"]), (access, cause))
                self.assertTrue(r["advice"])
        self.assertEqual(self.row()["failures"], 8)
        self.assertNotIn(TOKEN, json.dumps(fail(UserError("the token %s is wrong" % TOKEN))))
        self.links.db.write(("UPDATE service SET worked = 1", ()))
        self.assertTrue(self.row()["stale"], "old data is marked")

    def test_only_the_last_rounds_are_kept(self):
        for _ in range(linkhealth.KEEP + 5):
            self.x.run()
        self.assertEqual(self.links.db.one("SELECT count(*) AS n FROM sync_round")["n"], linkhealth.KEEP)

    def test_the_certificate(self):
        self.x.set["url"] = "https://one.example.net"
        for got, status in (({"end": time.time() + 90 * 86400, "issuer": "CA", "error": ""}, "healthy"), ({"end": time.time() + 86400, "issuer": "CA", "error": ""}, "attention"), ({"end": None, "issuer": "", "error": "its certificate has expired", "bad": True}, "problem")):
            self.links.db.write(("DELETE FROM certificate", ()))
            with mock.patch.object(linkhealth, "certificate", return_value=got) as ask:
                self.x.run()
                self.x.run()
                self.assertEqual(self.row()["certificate"]["status"], status)
                self.assertEqual(ask.call_count, 2 if got["error"] else 1, "a good one is not looked at every time")
        self.links.db.write(("DELETE FROM certificate", ()))
        with mock.patch.object(linkhealth, "certificate", side_effect=ValueError("broken")):
            self.x.run()
        self.assertEqual((self.row()["access"], self.row()["certificate"]["status"]), ("Accepted", "untested"), "the synchronization does not depend on it")

    def test_an_address_that_nobody_answers_at(self):
        got = linkhealth.certificate("https://127.0.0.1:1", "")
        self.assertEqual((got["end"], got["bad"]), (None, False))


class Talking(Installation):
    def test_requests(self):
        def answer(method, path, headers, body):
            if path == "/moved":
                return 302, {"Location": "http://elsewhere.example.net/"}, None
            if path == "/gone":
                return None
            return 200, {}, {"method": method, "body": body.decode(), "kind": headers["Content-Type"]}
        s = self.server(answer)
        self.assertEqual(connections.request(s.url + "/a?b=c")[2], {"method": "GET", "body": "", "kind": None})
        self.assertEqual(connections.request(s.url + "/a", form={"x": "a&b"})[2], {"method": "POST", "body": "x=a%26b", "kind": "application/x-www-form-urlencoded"})
        self.assertEqual(connections.request(s.url + "/a", method="PATCH", data={"x": 1})[2]["body"], '{"x": 1}')
        self.assertEqual(s.asked[0][1], "/a?b=c")
        with self.assertRaises(connections.Refused) as e:
            connections.request(s.url + "/moved")
        self.assertIn("elsewhere.example.net", str(e.exception))
        self.assertEqual(len([a for a in s.asked if a[1] == "/moved"]), 1, "the token does not follow a redirect")
        with self.assertRaises(connections.Unsure):
            connections.request(s.url + "/gone", data={})
        with self.assertRaises(UserError) as e:
            connections.request(s.url + "/gone")
        self.assertNotIsInstance(e.exception, connections.Unsure)

    def test_no_token_without_encryption(self):
        with self.assertRaises(UserError) as e:
            connections.request("http://zabbix.example.net/api")
        self.assertIn("http://", str(e.exception))

    def test_not_reachable(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        with self.assertRaises(UserError) as e:
            connections.request("http://127.0.0.1:%d" % port, data={})
        self.assertNotIsInstance(e.exception, connections.Unsure, "nothing was sent")

    def test_patience(self):
        self.assertEqual([connections.patience({"Retry-After": v}) for v in ("30", "9999999", "soon", None)], [30, 86400, None, None])

    def test_error_texts(self):
        self.assertEqual(connections.without(UserError("bad token %s\n here" % TOKEN), TOKEN), "bad token (removed) here" if connections.HIDDEN == "(removed)" else "bad token %s here" % connections.HIDDEN)


if __name__ == "__main__":
    unittest.main()
