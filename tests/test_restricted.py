#!/usr/bin/env python3
"""An environment that refuses what NetMedic asks for: Netlink, ping, files. Nothing of that is a fault of the network, and nothing may be reported as one."""
import errno
import json
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim_devices as sim  # noqa: E402
import test_monitor  # noqa: E402
import test_snmp  # noqa: E402
import test_web  # noqa: E402
from netmedic import core, devices, diagnose, journal, kernel, monitoring, probe  # noqa: E402
from netmedic.results import Findings  # noqa: E402

# the same program, on a system that refuses Netlink (as a sandbox does) and with one page that fails for a reason that nobody expected
REFUSED = "import errno, sys; from netmedic import cli, kernel, web\ndef no(proto): raise kernel.Blocked(errno.EPERM)\nkernel._open = no\n"
FAILING = REFUSED + "def broken(*_): raise ZeroDivisionError('secret detail')\nweb.App.about = broken\n"
RUN = "sys.exit(cli.main(sys.argv[1:]))"


def no_netlink():
    return mock.patch.object(kernel, "_open", side_effect=kernel.Blocked(errno.EPERM))


START = test_monitor.START


class Kernel(unittest.TestCase):
    def test_refused_is_told_apart_from_failed(self):
        for code in (errno.EPERM, errno.EACCES, errno.EAFNOSUPPORT, errno.EPROTONOSUPPORT):
            with mock.patch("socket.socket", side_effect=OSError(code, os.strerror(code))):
                with self.assertRaises(kernel.Blocked):
                    kernel.links()
                self.assertIn("does not let NetMedic read", kernel.blocked())
                self.assertEqual(kernel.attempt(kernel.links), [])
        with mock.patch("socket.socket", side_effect=OSError(errno.EMFILE, "Too many open files")), self.assertRaises(OSError) as e:
            kernel.links()
        self.assertNotIsInstance(e.exception, kernel.Blocked)

    def test_command_line(self):
        def run(*args):
            r = subprocess.run([sys.executable, "-c", REFUSED + RUN] + list(args), cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            return r.returncode, r.stdout.decode(), r.stderr.decode()
        code, _, err = run("route")
        self.assertEqual(code, 2)
        self.assertIn("does not let NetMedic read its network settings", err)
        self.assertNotIn("sudo", err)                                             # it would not help
        code, out, _ = run("links", "--json")
        self.assertEqual((code, list(json.loads(out))), (2, ["error"]))
        code, out, _ = run("check", "http://127.0.0.1:1/", "--json")
        self.assertEqual(code, 1)
        self.assertNotIn("no route", out.lower())
        self.assertIn("HOST_BLOCKED", out)
        self.assertIn("refused", out)

    def test_doctor_goes_on(self):
        f = Findings()
        with no_netlink(), mock.patch.object(diagnose, "check_internet", return_value="192.0.2.1") as internet, mock.patch.object(diagnose, "check_ipv6") as v6:
            diagnose.doctor(f, False, ["192.0.2.1"], 443, "example.org", None, None, parts=("internet",), pings=1)
        self.assertTrue(internet.called)
        self.assertFalse(v6.called)
        self.assertEqual([(i["code"], i["severity"]) for i in f.items if i["severity"] not in ("ok", "info")], [("HOST_BLOCKED", "skip")])


class Watching(test_monitor.Base):
    """The monitoring must never make an outage out of what this server is not allowed to do."""
    config = {"monitor_parts": ["gateway", "internet"], "internet_targets": ["127.0.0.1"], "internet_port": 1, "offline": False}

    def try_it(self, m, key, now):
        m._test(m.targets[key])
        t, r, _, _ = m.queue.get_nowait()
        m.finished(t, r, now)

    def test_a_blocked_test_is_no_outage(self):
        m = self.monitor()
        with no_netlink():
            for n in range(6):
                self.try_it(m, "gateway", START + 60 * n)
        self.assertEqual((self.incidents(m), m.store.one("SELECT count(*) AS n FROM slot")["n"]), ([], 0))
        self.assertTrue(m.targets["gateway"].last["unable"])
        self.assertEqual(m.targets["gateway"].state(), "untested")
        status, head, text = m.overall()[:3]
        self.assertEqual((status, head), ("untested", "Nothing can be tested from this server"))
        self.assertIn("This says nothing about the network.", text)

    def test_the_rest_goes_on_and_the_gap_is_named(self):
        m = self.monitor()
        with no_netlink():
            self.try_it(m, "gateway", START)
        self.feed(m, "internet", "++++")
        status, head, text = m.overall()[:3]
        self.assertEqual((status, head), ("healthy", "Everything that can be tested works"))
        self.assertIn("This server cannot test: ", text)

    def test_without_permission_for_ping(self):
        with mock.patch.object(probe, "ping", side_effect=core.CannotTest("no permission for ICMP")):
            self.assertTrue(monitoring.check_internet()["ok"], "a connection that is refused proves the way as well as ping does")
            with mock.patch.object(probe, "tcp_check", return_value={"state": "filtered", "ms": None}):
                self.assertFalse(monitoring.check_internet()["ok"])
        with mock.patch("socket.socket", side_effect=PermissionError(errno.EPERM, "no")), mock.patch.object(probe, "run", return_value=(127, "", "")), self.assertRaises(core.CannotTest):
            probe.ping("127.0.0.1", 1, 0.1, 0.1)

    def test_errors_of_this_server(self):
        for e in (OSError(errno.EMFILE, "Too many open files"), OSError(errno.ENOMEM, "Out of memory"), core.CannotTest("x"), kernel.Blocked(errno.EPERM)):
            r = monitoring.failed_test(e)
            self.assertEqual((r["ok"], r["skip"], r["unable"]), (None, True, True), e)
        for e in (OSError(errno.EHOSTUNREACH, "No route to host"), core.UserError("no such name"), PermissionError(errno.EPERM, "Operation not permitted")):
            self.assertEqual(monitoring.failed_test(e)["ok"], False, e)            # a firewall of this server that forbids the way is a finding

    def test_devices(self):
        m = self.monitor()
        key = devices.save(m.store, {"name": "Printer", "address": "127.0.0.1", "category": "printer"})
        d = m.store.one("SELECT * FROM device WHERE id = ?", key)
        with no_netlink():
            self.assertTrue(devices.look(d)[0])
            with mock.patch.object(probe, "ping", side_effect=core.CannotTest("no permission for ICMP")):
                r = devices.check(d)
        self.assertEqual((r["ok"], r["unable"]), (None, True))


class Snmp(test_snmp.Installation):
    def test_saving_does_not_fail_after_it_was_saved(self):
        """In 1.7.0, the settings were stored and an error was shown, because the own network cards were read afterwards."""
        with no_netlink():
            key = self.device("Core", sim.Switch())
            self.assertEqual(self.ports.setups()[key]["profile"], self.access)
            self.assertEqual(self.links.db.one("SELECT count(*) AS n FROM agent")["n"], 1)
            self.assertIn("does not let NetMedic", self.ports.view()["blind"])
            self.ports.read(key, True)
            p = self.page(key)
            self.assertIsNone(p["error"])
            port = next(x for x in p["ports"] if x["up"])
            self.ports.setup_port(port["id"], {"important": 1})
            self.assertTrue(any(t[4]["nic"] == port["id"] for t in self.ports.targets), self.ports.targets)
            self.ports.configure(key, None)
            self.assertEqual((self.ports.setups(), self.ports.targets), ({}, []))
        self.device("Second", sim.Switch())
        self.assertIsNone(self.ports.view()["blind"] if not kernel.blocked() else None)

    def test_a_failure_afterwards_is_noted_and_repeated(self):
        with mock.patch.object(self.ports, "gather", side_effect=core.UserError("the disk is full")):
            key = self.device("Core", sim.Switch())
        self.assertIn(key, self.ports.setups())
        self.assertTrue(self.ports.again)
        self.assertTrue(any("could not be passed on" in e["text"] for e in journal.entries()))
        self.ports.gather()
        self.assertFalse(self.ports.again)

    def test_nothing_is_saved_when_the_input_is_wrong(self):
        key = self.device("Core", sim.Switch())
        before = dict(self.ports.setups()[key])
        for bad in ({"port": 0}, {"port": 70000}, {"address": "not an address!"}, {"profile": "ffffffff"}, {"every": 1}, {"nonsense": 1}, [], "x"):
            with self.assertRaises(core.UserError, msg=bad):
                self.ports.configure(key, bad)
            self.assertEqual(self.ports.setups()[key], before)
            self.assertEqual({k: v for k, v in json.loads(self.links.db.one("SELECT setup FROM agent WHERE device = ?", key)["setup"]).items()}, before)


class Browser(test_web.Base):
    how = ["-c", FAILING + RUN]

    def test_pages_without_netlink(self):
        status, data, _ = self.call("GET", "/api/overview", cookie=self.cookie)
        d = json.loads(data)
        self.assertEqual((status, d["links"], d["gateway"]), (200, [], None))
        self.assertIn("does not let NetMedic read", d["blocked"])
        self.assertEqual(self.call("GET", "/api/status", cookie=self.cookie)[0], 200)
        rows = json.loads(self.call("GET", "/api/system", cookie=self.cookie)[1])["rows"]
        self.assertEqual([r["status"] for r in rows if r["key"] == "kernel"], ["attention"])
        self.assertEqual(self.call("POST", "/api/jobs", {"command": "trace", "values": {"target": "127.0.0.1"}}, self.cookie)[0], 201)      # a test can be started

    def test_an_unexpected_error_gets_an_answer(self):
        """In 1.7.0, the connection was closed without a word."""
        status, data, _ = self.call("GET", "/api/session", cookie=self.cookie)
        self.assertEqual(status, 500)
        self.assertIn("an internal error", json.loads(data)["error"])
        self.assertNotIn(b"secret detail", data)
        self.assertEqual(self.call("GET", "/healthz")[0], 200)
        text = self.call("GET", "/api/system", cookie=self.cookie)[1].decode()
        self.assertIn("ZeroDivisionError", text)


if __name__ == "__main__":
    unittest.main()
