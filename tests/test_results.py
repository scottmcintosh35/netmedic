#!/usr/bin/env python3
"""Decisions that need no network: statuses, HTTP answers, DNS answers, explanations, score, settings, privacy."""
import http.client
import json
import os
import re
import socket
import ssl
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from netmedic import cmd_app, cmd_history, core, diagnose, dns, explanations, health, privacy, probe, profiles, results, settings, workflows  # noqa: E402

core.ui.quiet = True


def findings(*items):
    f = results.Findings("doctor")
    for severity, code in items:
        f.add(severity, "text of " + code, "fix", code)
    return f


class Settings(unittest.TestCase):
    """Base class: every test gets its own settings file."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.dir))
        self.path = os.path.join(self.dir, "settings.json")
        p = mock.patch.dict(os.environ, {"NETMEDIC_SETTINGS": self.path})
        p.start()
        self.addCleanup(p.stop)

    def use(self, **values):
        settings.save(self.path, values)


class Http(unittest.TestCase):
    def test_every_answer_has_one_meaning(self):
        c = results.classify_response
        got = {s: c(s)["kind"] for s in (200, 204, 301, 401, 407, 403, 404, 410, 429, 400, 500, 501, 502, 503, 504, 999)}
        self.assertEqual(got, {200: "success", 204: "success", 301: "redirect", 401: "sign-in", 407: "sign-in", 403: "denied", 404: "missing", 410: "missing", 429: "limited", 400: "client",
                               500: "server", 501: "server", 502: "server", 503: "server", 504: "server", 999: "server"})
        self.assertEqual([c(s)["available"] for s in (200, 301, 401, 403, 404, 429, 500)], [True, True, True, False, False, False, False])
        self.assertTrue(all(c(s)["network"] for s in (200, 403, 404, 500)))
        self.assertEqual((c(404)["severity"], c(404, asked_for_page=True)["severity"]), ("warn", "bad"))

    def test_failures(self):
        c = lambda e: results.classify_response(error=e)
        cert = ssl.SSLCertVerificationError("x")
        self.assertEqual([c(e)["kind"] for e in (cert, ssl.SSLError("x"), ConnectionRefusedError(), socket.timeout(), OSError("x"), http.client.BadStatusLine("x"))],
                         ["certificate", "certificate", "connection", "connection", "connection", "protocol"])
        self.assertFalse(c(ConnectionRefusedError())["network"])
        for e in (cert, ssl.SSLError("x"), ConnectionRefusedError(), socket.timeout(), OSError("x"), http.client.BadStatusLine("x")):
            self.assertIn(c(e)["code"], explanations.codes())

    def test_expected_status(self):
        for text, status, want in (("200", 200, True), ("200-299, 401", 401, True), ("200-299 401", 302, False), ("", 200, False)):
            self.assertEqual(results.accepts(text, status), want)

    def test_monitor_and_check_agree(self):
        for status in (200, 302, 401, 403, 404, 429, 500):
            with mock.patch.object(cmd_history, "http_fetch", return_value={"status": status, "total_ms": 1.0}), mock.patch.object(cmd_history, "lookup_soon"):
                ok, _, detail = cmd_history.parse_check("https://x.test/")()
            self.assertEqual(ok, results.classify_response(status)["available"])
            self.assertIn(str(status), detail)


class Addresses(unittest.TestCase):
    def test_path_and_query_are_kept(self):
        for text, want in (("https://example.com/login?next=/a&x=1", ("example.com", 443, "https", "/login?next=/a&x=1")), ("http://h:8080/", ("h", 8080, "http", "/")),
                           ("https://example.com?x=1", ("example.com", 443, "https", "/?x=1")), ("https://u:p@example.com/a", ("example.com", 443, "https", "/a")),
                           ("example.com/login", ("example.com", 443, "https", "/login")), ("https://[2001:db8::1]:8443/x", ("2001:db8::1", 8443, "https", "/x")),
                           ("h:22", ("h", 22, None, None)), ("h", ("h", None, None, None)), ("::1", ("::1", None, None, None))):
            self.assertEqual(diagnose.split_target(text), want)

    def test_the_request_goes_to_the_page(self):
        seen = []

        def fetch(url, *a, **k):
            seen.append(url)
            return {"status": 200, "reason": "OK", "headers": [], "first_byte_ms": 1.0, "total_ms": 2.0, "body": b""}
        with mock.patch.object(diagnose, "http_fetch", fetch):
            diagnose.check_page(results.Findings(), "https", "example.com", 443, "/login?next=1&token=s3cret", "192.0.2.1", 0, diagnose.refuse_nothing, 5, "", "", 3000)
        self.assertEqual(seen, ["https://example.com/login?next=1&token=s3cret"])

    def test_standard_users_cannot_reach_inside_through_a_redirect(self):
        answers = iter([{"status": 302, "reason": "Found", "headers": [("Location", "http://10.0.0.5/admin")], "first_byte_ms": 1.0, "total_ms": 2.0, "body": b""}])
        f = results.Findings()
        with mock.patch.object(diagnose, "http_fetch", lambda *a, **k: next(answers)):
            diagnose.check_page(f, "https", "example.com", 443, "/", "192.0.2.1", 0, diagnose.only_approved, 5, "", "", 3000)
        self.assertEqual([i["code"] for i in f.items], ["WEB_REDIRECT", "WEB_REDIRECT_UNTESTED"])

    def test_partial_failure(self):
        states = {"192.0.2.2": "filtered", "192.0.2.3": "open"}

        def compare(first, ips):
            f = results.Findings()
            with mock.patch.object(probe, "tcp_check", lambda ip, port, t: {"state": states[ip]}), mock.patch.object(diagnose.kernel, "route_get", lambda ip: {} if ip != "2001:db8::1" else (_ for _ in ()).throw(OSError())):
                diagnose.compare_addresses(f, ips, 443, {"state": first}, 1)
            return [(i["severity"], i["code"]) for i in f.items]
        self.assertEqual(compare("open", ["192.0.2.2", "192.0.2.3"]), [("warn", "TARGET_PARTIAL")])
        self.assertEqual(compare("filtered", ["192.0.2.3"]), [("bad", "TARGET_PARTIAL")])
        self.assertEqual(compare("open", ["192.0.2.3"]), [("ok", "TARGET_ALL_OK")])
        self.assertEqual(compare("filtered", ["192.0.2.2"]), [])
        self.assertEqual(compare("open", ["2001:db8::1"]), [("info", "TARGET_ADDRESS")])          # no IPv6 here is not the server's fault


class Dns(Settings):
    def reply(self, status="NOERROR", *types):
        return {"status": status, "answers": [{"type": t, "data": "x"} for t in types]}

    def test_an_answer_without_addresses_is_no_success(self):
        e = dns.evaluate
        self.assertEqual(e(self.reply("NOERROR", "A"))[:2], ("usable", True))
        self.assertEqual(e(self.reply("NOERROR", "CNAME"))[:2], ("empty", False))
        self.assertEqual(e(self.reply("NOERROR"))[:2], ("empty", False))
        self.assertEqual(e(self.reply("NXDOMAIN"))[:2], ("missing", False))
        self.assertEqual(e(self.reply("SERVFAIL"))[:2], ("failed", False))
        self.assertEqual(e(dns.DnsError("timed out")), ("failed", False, "timed out"))
        self.assertTrue(e(self.reply("NOERROR", "MX"), "MX")[1])

    def test_monitor_uses_the_same_rule(self):
        for types, want in ((("A",), True), (("CNAME",), False), ((), False)):
            with mock.patch.object(dns, "query", return_value=dict(self.reply("NOERROR", *types), ms=1.0)):
                self.assertEqual(cmd_history.parse_check("dns:x.test@192.0.2.1")()[0], want)

    def test_policies(self):
        with mock.patch.object(dns, "resolvers", return_value=[("203.0.113.53", "resolv.conf")]):
            self.assertTrue(dns.permitted("1.1.1.1"))
            for how, allowed in (("internal", {"203.0.113.53", "10.0.0.2"}), ("approved", {"9.9.9.9"}), ("public", {"1.1.1.1", "9.9.9.9", "10.0.0.2", "203.0.113.53"}), ("offline", {"10.0.0.2"})):
                self.use(dns_policy=how, dns_approved=["9.9.9.9"])
                self.assertEqual({ip for ip in ("1.1.1.1", "9.9.9.9", "10.0.0.2", "203.0.113.53") if dns.permitted(ip)} - ({"1.1.1.1"} if how == "x" else set()),
                                 allowed if how != "offline" else allowed | {"203.0.113.53"} if probe.ipaddress.ip_address("203.0.113.53").is_private else allowed, how)
            self.use(dns_policy="offline")
            self.assertRaises(core.UserError, dns.query, "1.1.1.1", "x.test")
            self.use(dns_policy="public", offline=True)
            self.assertFalse(dns.permitted("1.1.1.1"))

    def test_internal_names_are_never_sent_outside(self):
        with mock.patch.object(dns, "resolvers", return_value=[("10.0.0.2", "resolv.conf")]), mock.patch.object(dns, "search_domains", return_value=["office.example"]):
            asked = lambda name: [ip for ip, _ in dns.second_opinions(name)]
            self.assertEqual(asked("www.example.com"), ["10.0.0.2"])                       # by default nobody outside is asked
            self.use(dns_policy="public", internal_domains=["corp.example.com"], dns_internal=["10.0.0.9"])
            self.assertEqual(asked("www.example.com"), ["10.0.0.2", "1.1.1.1"])
            for name in ("payroll", "nas.local", "x.corp.example.com", "corp.example.com", "pc.office.example", "a.home.arpa"):
                self.assertEqual(asked(name), ["10.0.0.2", "10.0.0.9"], name)


class Status(unittest.TestCase):
    def test_overall(self):
        self.assertEqual([findings(*x).status() for x in ([("ok", "LINK_OK")], [("ok", "LINK_OK"), ("warn", "DNS_SLOW")], [("warn", "DNS_SLOW"), ("bad", "DNS_FAILED")],
                                                          [("ok", "LINK_OK"), ("skip", "WEB_SKIPPED")], [], [("info", "HOST_NOTE")])],
                         ["healthy", "attention", "problem", "incomplete", "incomplete", "incomplete"])
        f = findings(("ok", "LINK_OK"))
        f.stopped = True
        self.assertEqual(f.status(), "stopped")
        for items in ([], [("ok", "LINK_OK")], [("ok", "LINK_OK"), ("bad", "DNS_FAILED")], [("skip", "WEB_SKIPPED")]):
            f = findings(*items)
            f.stopped = True
            r = results.build(f, "Test")
            self.assertEqual((r["status"], r["headline"]), ("stopped", "The test was stopped"))
            self.assertTrue(r["meaning"] and r["actions"] and r["when"])

    def test_runs_without_a_structured_result(self):
        s = results.status_of_run
        self.assertEqual([s(0, False, {"ok"}), s(0, False, {"ok", "warn"}), s(1, False, set()), s(2, False, set()), s(-9, False, set()), s(0, True, {"ok"}), s(-9, True, set(), True)],
                         ["healthy", "attention", "problem", "unable", "incomplete", "stopped", "incomplete"])

    def test_exit_codes_are_as_before(self):
        for items, code in (([("ok", "LINK_OK")], 0), ([("warn", "DNS_SLOW")], 0), ([("bad", "DNS_FAILED")], 1), ([("skip", "WEB_SKIPPED")], 0)):
            data, got = diagnose.conclude(findings(*items), "the network", "Test")
            self.assertEqual((got, data["healthy"]), (code, not code))
            self.assertTrue({"healthy", "failures", "warnings", "root_cause", "findings"} <= set(data))        # what 1.2 had

    def test_a_guess_is_not_a_fact(self):
        f = findings(("bad", "PORT_BLOCKED"))
        r = results.build(f, "Test")
        self.assertEqual(r["confidence"], "likely")
        self.assertEqual(results.build(findings(("bad", "LINK_NO_CARRIER")), "Test")["confidence"], "confirmed")
        self.assertEqual(results.build(findings(("ok", "LINK_OK"), ("skip", "STEP_SKIPPED")), "Test")["confidence"], "unknown")
        self.assertTrue(all(x["confidence"] in results.CONFIDENCE for x in explanations.codes().values()))

    def test_stages_do_not_guess(self):
        f = findings(("ok", "LINK_OK"), ("ok", "ADDR_OK"), ("bad", "GATEWAY_DOWN"))
        got = {s["id"]: s["status"] for s in results.stages(f)}
        self.assertEqual(got, {"host": "healthy", "local": "healthy", "gateway": "problem", "internet": "untested", "dns": "untested"})
        self.assertEqual([s["on_path"] for s in results.stages(f) if s["id"] == "dns"], [False])

    def test_every_code_in_the_source_is_explained(self):
        prefixes = "|".join(results.CATEGORY)
        used = set()
        for name in os.listdir(ROOT + "/netmedic"):
            if name.endswith(".py") and name not in ("explanations.py",):
                with open(os.path.join(ROOT, "netmedic", name), encoding="utf-8") as f:
                    used |= set(re.findall(r'"((?:%s)_[A-Z0-9_]+[A-Z0-9])"' % prefixes, f.read()))
        self.assertGreater(len(used), 80)
        self.assertEqual(used - set(explanations.codes()), set())
        self.assertEqual(set(explanations.codes()) - used, set())
        for code, x in explanations.codes().items():
            self.assertIn(code.split("_")[0], results.CATEGORY)
            self.assertNotRegex(x["title"] + x["meaning"] + " ".join(x["do"]), r"[Yy]our computer|\bARP\b|\bTCP\b|sysctl|netmedic [a-z]", code)


class Score(unittest.TestCase):
    LIMITS = settings.DEFAULTS
    GOOD = [("ok", "LINK_OK"), ("ok", "ADDR_OK"), ("ok", "ROUTE_OK"), ("ok", "GATEWAY_OK"), ("ok", "INTERNET_OK"), ("ok", "DNS_OK"), ("ok", "WEB_OK")]
    FAST = {"internet_ms": 20.0, "gateway_ms": 1.0, "internet_loss": 0.0, "gateway_loss": 0.0, "dns_ms": 10.0}

    def score(self, items, offline=False, **measured):
        return health.score(findings(*items).items, dict(self.FAST, **measured), offline, self.LIMITS)

    def test_healthy(self):
        self.assertEqual(self.score(self.GOOD), {"score": 100, "grade": "good", "deductions": [], "untested": [], "tested_weight": 100, "applicable_weight": 100})
        self.assertEqual(sum(w for _, _, w in health.PARTS), 100)

    def test_every_lost_point_is_explained(self):
        for items, measured in ((self.GOOD + [("warn", "LINK_SLOW")], {}), (self.GOOD, {"internet_ms": 140.0}), (self.GOOD, {"internet_loss": 2.0, "dns_ms": 250.0}),
                                (self.GOOD + [("bad", "DNS_FAILED")], {}), (self.GOOD + [("bad", "INTERNET_DOWN")], {"internet_ms": None})):
            r = self.score(items, **measured)
            self.assertLess(r["score"], 100)
            self.assertAlmostEqual(100 - sum(d["points"] for d in r["deductions"]), r["score"], delta=0.8)
            self.assertTrue(all(d["why"] and d["part"] for d in r["deductions"]))
        self.assertEqual(self.score(self.GOOD, internet_ms=140.0)["score"], 95)                 # half way between 80 and 200

    def test_a_failure_cannot_hide(self):
        self.assertLessEqual(self.score(self.GOOD + [("bad", "LINK_HALF_DUPLEX")])["score"], 49)
        r = self.score(self.GOOD[:4] + [("bad", "INTERNET_DOWN")], internet_ms=None, internet_loss=None, dns_ms=None)
        self.assertLessEqual(r["score"], 20)
        self.assertEqual(r["deductions"][-1]["part"], "Limit")

    def test_untested_is_not_failed(self):
        r = self.score([x for x in self.GOOD if x[1] != "WEB_OK"])
        self.assertEqual((r["score"], r["untested"]), (100, ["Websites and services"]))
        r = health.score(findings(("ok", "LINK_OK"), ("ok", "GATEWAY_OK"), ("ok", "ROUTE_OK")).items, {"gateway_ms": 1.0, "gateway_loss": 0.0}, True, self.LIMITS)
        self.assertEqual((r["score"], r["untested"]), (100, []))                                 # an isolated network can be healthy

    def test_no_score_without_evidence(self):
        self.assertIsNone(self.score([])["score"])
        self.assertIsNone(health.score(findings(("ok", "LINK_OK")).items, {}, False, self.LIMITS)["score"])
        self.assertIsNone(health.score(findings(("ok", "DNS_OK"), ("ok", "WEB_OK"), ("ok", "INTERNET_OK")).items, {}, False, self.LIMITS)["score"])

    def test_thresholds_are_configurable(self):
        r = health.score(findings(*self.GOOD).items, dict(self.FAST, internet_ms=140.0), False, dict(self.LIMITS, latency_good_ms=150, latency_warn_ms=300))
        self.assertEqual(r["score"], 100)


class Configuration(Settings):
    def test_saved_and_read_again(self):
        self.assertEqual(settings.current(), settings.DEFAULTS)
        self.use(mode="advanced", internet_targets="10.0.0.1, 10.0.0.2", duration="300", latency_warn_ms=400)
        self.assertEqual({k: settings.current()[k] for k in ("mode", "internet_targets", "duration", "latency_warn_ms")},
                         {"mode": "advanced", "internet_targets": ["10.0.0.1", "10.0.0.2"], "duration": 300, "latency_warn_ms": 400})
        self.assertEqual(os.stat(self.path).st_mode & 0o77, 0)
        self.use(mode="simple")
        self.assertEqual(settings.current()["duration"], 300)
        with open(self.path) as f:
            self.assertNotIn("mode", json.load(f))                                               # only what differs is stored

    def test_refused(self):
        for bad in ({"nope": 1}, {"mode": "x"}, {"offline": "yes"}, {"timeout": 0}, {"timeout": 1.5}, {"timeout": True}, {"internet_targets": []}, {"internet_targets": ["x"]}, {"test_name": "a b"},
                    {"test_name": "x/../y"}, {"portal_url": "file:///etc/passwd"}, {"portal_url": "http://u:p@x/"}, {"dns_policy": "approved"}, {"approved": ["10.0.0.0/99"]}, {"approved": ["*"]},
                    {"latency_good_ms": 300}, {"timezone": "../../etc/passwd"}, {"health_checks": ["x"]}, {"test_name": "1.2.3"}, []):
            with self.assertRaises(core.UserError, msg=bad):
                settings.validate(bad)

    def test_a_damaged_file_does_not_stop_anything(self):
        for text in ("", "{", "7", "[1]", '{"mode": 5, "gone": 1, "offline": true}'):
            with open(self.path, "w") as f:
                f.write(text)
            os.utime(self.path, (len(text), len(text)))
            self.assertEqual(settings.current()["mode"], "simple")
        self.assertTrue(settings.current()["offline"])

    def test_approved_destinations(self):
        rules = settings.validate({"approved": "intranet.example.com *.lab.example 10.0.5.0/24 192.0.2.7"})["approved"]
        ok = lambda host, *ips: settings.approved(host, ips, rules)
        self.assertTrue(ok("Intranet.example.com", "10.9.9.9") and ok("a.lab.example") and ok("10.0.5.9") and ok("192.0.2.7") and ok("printer", "10.0.5.3"))
        self.assertFalse(ok("example.com") or ok("lab.example") or ok("xlab.example") or ok("10.0.6.1") or ok("printer", "10.0.5.3", "10.0.6.3") or ok("printer"))

    def test_guard(self):
        self.use(approved=["10.0.5.0/24"])
        diagnose.only_approved("site", ["8.8.8.8"], 443, "https")
        diagnose.only_approved("10.0.5.1", ["10.0.5.1"], 9100, None)
        for args in (("site", ["10.0.0.1"], 443, "https"), ("site", ["8.8.8.8", "10.0.0.1"], 443, "https"), ("site", ["8.8.8.8"], 22, None), ("site", ["8.8.8.8"], 8080, "http"), ("site", ["127.0.0.1"], 80, "http"),
                     ("site", ["169.254.169.254"], 80, "http"), ("site", [], 80, "http")):
            self.assertRaises(core.UserError, diagnose.only_approved, *args)
        self.use(website_access="approved")
        self.assertRaises(core.UserError, diagnose.only_approved, "site", ["8.8.8.8"], 443, "https")


class Privacy(unittest.TestCase):
    def test_addresses(self):
        for text, want in (("https://bob:pw@example.com/a?page=2", "https://[hidden]@example.com/a?page=2"), ("https://x.test/a?token=abc&page=2&api_key=9", "https://x.test/a?token=[hidden]&page=2&api_key=[hidden]"),
                           ("https://x.test/#access_token=abc", "https://x.test/#access_token=[hidden]"), ("https://x.test/?q=" + "a1B2" * 8, "https://x.test/?q=[hidden]"),
                           ("https://x.test/reset/" + "a1B2" * 9, "https://x.test/reset/[hidden]"), ("https://x.test/login?next=/home", "https://x.test/login?next=/home"),
                           ("https://x.test/very-long-but-perfectly-normal-article-title-here", "https://x.test/very-long-but-perfectly-normal-article-title-here")):
            self.assertEqual(privacy.safe_url(text), want)
        self.assertEqual(privacy.display_target("dns:a.test@10.0.0.1 h:22 x.test/?password=1"), "dns:a.test@10.0.0.1 h:22 x.test/?password=[hidden]")
        self.assertEqual(privacy.safe_text("GET https://x.test/?sig=1, Authorization: Bearer abcdefghijkl"), "GET https://x.test/?sig=[hidden] Authorization: Bearer [hidden]")
        self.assertEqual(privacy.safe_text("netmedic check bob:pw12@h:1 and dns:a.test@1.1.1.1, mail me@x.test at 10:30"), "netmedic check [hidden]@h:1 and dns:a.test@1.1.1.1, mail me@x.test at 10:30")
        self.assertEqual(privacy.safe_values({"rows": [["Set-Cookie", "sid=1"], ["Server", "x"]], "Cookie": "y"}), {"rows": [["Set-Cookie", "[hidden]"], ["Server", "x"]], "Cookie": "[hidden]"})

    def test_redactor(self):
        r = privacy.Redactor(["fileserver.example.com"], internal=True)
        out = r("open \\\\fileserver.example.com from 192.168.1.5 AA-BB-CC-11-22-33 8.8.4.4 1.1.1.1 127.0.0.1 https://u:p@x.test/ api_key=zzz")
        self.assertEqual(out, "open \\\\HOST-1 from PRIVATE-IP-1 MAC-1 PUBLIC-IP-1 1.1.1.1 127.0.0.1 https://[hidden]@x.test/ api_key=[removed]")
        self.assertEqual(r.tree({"a": ["192.168.1.5", 3, None]}), {"a": ["PRIVATE-IP-1", 3, None]})
        self.assertEqual(privacy.Redactor()("192.168.1.5"), "192.168.1.5")


class Services(Settings):
    """Saved services: what an administrator may store, and what others get to see."""
    WEB = {"name": "Wiki", "type": "website", "address": "wiki.example.com/start?x=1"}

    def test_stored_and_changed(self):
        s = profiles.save(self.dir, self.WEB)
        self.assertEqual((s["address"], s["checks"], s["icon"], s["category"]), ("https://wiki.example.com/start?x=1", ["ping", "tls", "http"], "app", "Other"))
        self.assertEqual(profiles.load(self.dir), {s["id"]: s})
        profiles.save(self.dir, dict(self.WEB, id=s["id"], name="Handbook"))
        self.assertEqual([x["name"] for x in profiles.load(self.dir).values()], ["Handbook"])
        self.assertRaises(core.UserError, profiles.save, self.dir, dict(self.WEB, name="HANDBOOK"))
        self.assertEqual(os.stat(profiles.path(self.dir)).st_mode & 0o77, 0)
        with mock.patch.dict(os.environ, {"NETMEDIC_DATA": self.dir}):
            self.assertEqual(profiles.find("handbook")["id"], s["id"])
        self.assertNotIn("example.com", json.dumps(profiles.public(profiles.load(self.dir)[s["id"]])))
        profiles.delete(self.dir, s["id"])
        self.assertEqual(profiles.load(self.dir), {})

    def test_refused(self):
        ok = {"name": "A", "type": "tcp", "address": "h.example.com", "port": 22}
        profiles.validate(ok)
        for change in ({"name": ""}, {"name": "x" * 61}, {"name": "a\nb"}, {"type": "x"}, {"address": ""}, {"address": "a b"}, {"address": "-oProxy=1"}, {"address": "http://x/"}, {"port": 0}, {"port": 70000}, {"port": "x"},
                       {"port": None}, {"timeout": 100}, {"icon": "nope"}, {"checks": ["rm"]}, {"extra": 1}, {"type": "website", "address": "ftp://x/"}, {"type": "website", "address": "https://u:p@x.test/"},
                       {"type": "website", "address": "https://x.test/", "expected": "all"}, {"type": "website", "address": "https://x.test/", "expected": "300-200"}, {"type": "website", "address": "https://x.test/", "checks": []},
                       {"type": "vpn", "protocol": "icmp"}, {"type": "vpn", "resources": ["a:b"]}, {"type": "vpn", "resources": ["h"] * 11}):
            with self.assertRaises(core.UserError, msg=change):
                profiles.validate(dict(ok, **change))
        self.assertRaises(core.UserError, profiles.validate, [])
        self.assertRaises(core.UserError, profiles.save, self.dir, dict(ok, id="0123456789ab"))

    def test_every_template_is_valid(self):
        d = profiles.describe()
        for t in d["templates"]:
            profiles.validate(dict(t, port=t["port"] or (1234 if t["type"] == "tcp" else None)))
        self.assertGreaterEqual({t["name"] for t in d["templates"]}, {"Company Email", "Accounting Software", "Network Printer", "Shared Drive", "File Server", "Phone System", "VPN", "Proxmox", "Proxmox Backup Server",
                                                                    "Zabbix", "Internal Website"})

    def test_damaged_file(self):
        for text in ("", "{", "7", "[1]", '[{"id": "x"}]', '[{"id": "0123456789ab", "name": "A", "type": "tcp"}]'):
            with open(profiles.path(self.dir), "w") as f:
                f.write(text)
            self.assertEqual(profiles.load(self.dir), {})

    def test_workflows_fit_the_services(self):
        self.assertEqual({w["id"] for w in workflows.WORKFLOWS}, set(workflows.RUN))
        self.assertEqual({w["id"] for w in workflows.WORKFLOWS}, set(workflows.LIMITS))
        self.assertEqual({t for w in workflows.WORKFLOWS for t in w["types"]}, set(profiles.TYPES))


class Report(unittest.TestCase):
    def test_warnings_are_at_the_top(self):
        data, _ = diagnose.conclude(findings(("ok", "LINK_OK"), ("warn", "DNS_SLOW")), "the network", "Test")
        text = cmd_history.verdict_lines("doctor", data)
        self.assertIn("ATTENTION NEEDED, 0 problem(s), 1 warning(s)", text)
        self.assertIn("DNS_SLOW", text)

    def test_certificates(self):
        t = {"days_left": -3, "verify_error": "certificate has expired", "verify_code": 10, "names": []}
        self.assertEqual([p.code for p in cmd_app.tls_problems(t)], ["TLS_EXPIRED"])
        self.assertEqual([p.code for p in cmd_app.tls_problems(dict(t, verify_error="Zertifikat", verify_code=18))], ["TLS_EXPIRED", "TLS_UNTRUSTED"])
        self.assertEqual([p.code for p in cmd_app.tls_problems({"days_left": 5, "verify_error": None})], ["TLS_EXPIRES_SOON"])


class Clock(unittest.TestCase):
    def test_a_few_seconds_are_not_a_failure(self):
        """A small difference is worth a note, not the claim that websites and sign-ins fail."""
        for off, want in ((0.4, ("ok", "CLOCK_OK")), (2.85, ("warn", "CLOCK_OFF")), (-59, ("warn", "CLOCK_OFF")), (-61, ("bad", "CLOCK_WRONG")), (400, ("bad", "CLOCK_WRONG"))):
            f = results.Findings("health")
            with mock.patch.object(diagnose, "sntp", return_value={"offset": off}), mock.patch.object(diagnose.probe, "lookup", return_value="192.0.2.1"), mock.patch.object(diagnose.ui, "item"):
                diagnose.check_clock(f, "time.example.com")
            self.assertEqual((f.items[-1]["severity"], f.items[-1]["code"]), want, off)


if __name__ == "__main__":
    unittest.main()
