#!/usr/bin/env python3
"""Fault lab: break a simulated network in known ways and require the right diagnosis.

    client -- switch -- r1 -- r2 -- internet (1.1.1.1, 8.8.8.8, web, DNS, NTP, SNMP)
                 |
               rogue

It runs in private user, mount and network namespaces: no root is needed and the real
network of this machine is never touched.   python3 tests/test_lab.py [-v] [Test.test_name]
"""
import atexit
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.environ.get("NETMEDIC") or os.path.join(os.path.dirname(HERE), "dist", "netmedic")
SERVICES = os.path.join(HERE, "lab_services.py")
WEB = "203.0.113.80"


def sh(cmd, check=True):
    p = subprocess.run(cmd, shell=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if check and p.returncode:
        raise RuntimeError("%s\n%s" % (cmd, p.stdout.decode()))
    return p.stdout.decode()


sys.path.insert(0, os.path.dirname(HERE))


class Lab(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.cert, cls.key = cls.tmp + "/cert.pem", cls.tmp + "/key.pem"
        sh("openssl req -x509 -newkey rsa:2048 -nodes -days 90 -subj /CN=www.google.com -addext "
           "'subjectAltName=DNS:www.google.com,DNS:web.lab' -keyout %s -out %s" % (cls.key, cls.cert))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def setUp(self):
        self.procs = []
        for ns in "client sw r1 r2 inet rogue".split():
            sh("ip netns add %s && ip -n %s link set lo up" % (ns, ns))
            sh("ip netns exec %s sysctl -qw net.ipv6.conf.all.accept_dad=0 net.ipv6.conf.default.accept_dad=0 "
               "net.ipv4.icmp_ratelimit=0 net.ipv6.icmp.ratelimit=0" % ns, check=False)

        def wire(a, an, b, bn):
            sh("ip link add %s netns %s type veth peer name %s netns %s && ip -n %s link set %s up && ip -n %s link set %s up"
               % (an, a, bn, b, a, an, b, bn))
        sh("ip -n sw link add br0 type bridge && ip -n sw link set br0 up")
        for ns, port in (("client", "p1"), ("r1", "p2"), ("rogue", "p3")):
            wire(ns, "eth0", "sw", port)
            sh("ip -n sw link set %s master br0" % port)
        wire("r1", "wan", "r2", "lan")
        wire("r2", "wan", "inet", "eth0")
        for ns, dev, addrs in (("client", "eth0", "192.168.50.10/24 2600:50::10/64"), ("r1", "eth0", "192.168.50.1/24 2600:50::1/64"),
                               ("r1", "wan", "10.0.12.1/30 2600:12::1/64"), ("r2", "lan", "10.0.12.2/30 2600:12::2/64"),
                               ("r2", "wan", "10.0.23.1/30 2600:23::1/64"), ("inet", "eth0", "10.0.23.2/30 2600:23::2/64"),
                               ("inet", "lo", "1.1.1.1/32 8.8.8.8/32 %s/32 2606:4700:4700::1111/128" % WEB)):
            for a in addrs.split():
                sh("ip -n %s addr add %s dev %s%s" % (ns, a, dev, " nodad" if ":" in a else ""))
        for ns in ("r1", "r2"):
            sh("ip netns exec %s sysctl -qw net.ipv4.ip_forward=1 net.ipv6.conf.all.forwarding=1" % ns)
        for ns, gw4, gw6 in (("client", "192.168.50.1", "2600:50::1"), ("r1", "10.0.12.2", "2600:12::2"),
                             ("inet", "10.0.23.1", "2600:23::1")):
            sh("ip -n %s route add default via %s && ip -n %s -6 route add default via %s" % (ns, gw4, ns, gw6))
        sh("ip -n r2 route add 192.168.50.0/24 via 10.0.12.1 && ip -n r2 route add default via 10.0.23.2")
        sh("ip -n r2 -6 route add 2600:50::/64 via 2600:12::1 && ip -n r2 -6 route add default via 2600:23::2")
        self.resolv("1.1.1.1", "8.8.8.8")
        self.web = self.service("inet", "internet", self.cert, self.key, "ok")

    def tearDown(self):
        for p in self.procs:
            if p.poll() is None:
                p.kill()
            p.wait()
            p.stdout.close()
        for ns in "client sw r1 r2 inet rogue".split():
            sh("ip netns del " + ns)

    # helpers

    def warm(self):
        """Fill every ARP table first, so injected loss hits the traffic under test and not ARP."""
        self.nm("ping", "1.1.1.1", "8.8.8.8", "-c", 2, "-t", 0.1)

    def wait_port(self, ns, port):
        for _ in range(100):
            if sh("ip netns exec %s ss -lntuH sport = :%d" % (ns, port)):
                return
            time.sleep(0.1)
        self.fail("nothing listens on port %d" % port)

    def resolv(self, *servers):
        with open("/etc/resolv.conf", "w") as f:
            f.write("".join("nameserver %s\n" % s for s in servers))

    def service(self, ns, *args):
        p = self.spawn(ns, sys.executable, SERVICES, *args)
        self.assertEqual(p.stdout.readline().strip(), b"ready")
        return p

    def spawn(self, ns, *cmd):
        p = subprocess.Popen(["ip", "netns", "exec", ns] + list(cmd), stdout=subprocess.PIPE,
                             env=dict(os.environ, SSL_CERT_FILE=self.cert))
        self.procs.append(p)
        return p

    def restart_internet(self, mode):
        self.web.kill()
        self.web.wait()
        self.web = self.service("inet", "internet", self.cert, self.key, mode)

    def nm(self, *args, ns="client", trust=True, text=False, env=None):
        env = dict(os.environ, HOME=self.tmp, **(env or {}))
        env.pop("XDG_STATE_HOME", None)
        if trust:
            env["SSL_CERT_FILE"] = self.cert
        cmd = ["ip", "netns", "exec", ns, sys.executable, TOOL] + list(map(str, args)) + ([] if text else ["--json"])
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120, env=env)
        out, err = p.stdout.decode(), p.stderr.decode()
        self.assertNotIn("Traceback", err, "%s crashed:\n%s" % (args, err))
        if text:
            return out + err, p.returncode
        try:
            return json.loads(out), p.returncode
        except ValueError:
            self.fail("%s printed no JSON: %r %r" % (args, out, err))

    def doctor(self, expect=None, *args):
        """Run doctor; `expect` must appear in the root cause, or with None the network must be healthy."""
        data, code = self.nm("doctor", *args)
        texts = "\n".join("%s %s" % (i["severity"], i["text"]) for i in data["findings"])
        if expect is None:
            self.assertTrue(data["healthy"], texts)
            self.assertEqual(code, 0)
        else:
            self.assertFalse(data["healthy"], texts)
            self.assertIn(expect, data["root_cause"]["text"], texts)
            self.assertEqual(code, 1)
        return texts


class Doctor(Lab):
    def test_healthy(self):
        texts = self.doctor()
        self.assertNotIn("warn", texts)
        self.assertNotIn("bad", texts)
        for want in ("gateway 192.168.50.1 answers", "path MTU is 1500", "IPv6 internet works", "HTTPS to www.google.com works", "clock is 0.00"):
            self.assertIn(want, texts)

    def test_cable_unplugged(self):
        sh("ip -n sw link set p1 down")
        self.doctor("no carrier")

    def test_interface_off(self):
        sh("ip -n client link set eth0 down")
        self.doctor("switched off")

    def test_no_address(self):
        sh("ip -n client addr flush dev eth0")
        self.doctor("no usable IP address")

    def test_dhcp_failed(self):
        sh("ip -n client addr flush dev eth0 && ip -n client addr add 169.254.7.7/16 dev eth0")
        self.doctor("DHCP failed")

    def test_no_default_route(self):
        sh("ip -n client route del default && ip -n client -6 route del default")
        self.doctor("no default route")

    def test_offline_network_without_default_route(self):
        sh("ip -n client route del default && ip -n client -6 route del default")
        self.doctor(None, "--offline")

    def test_wrong_gateway(self):
        sh("ip -n client route replace default via 192.168.50.99")
        self.doctor("does not answer ARP")

    def test_gateway_outside_subnet(self):
        sh("ip -n client route add 192.168.60.1/32 dev eth0 && ip -n client route replace default via 192.168.60.1 "
           "&& ip -n client route del 192.168.60.1/32")
        self.doctor("outside every subnet")

    def test_local_loss(self):
        self.warm()
        sh("ip netns exec r1 tc qdisc add dev eth0 root netem loss 50%")
        self.doctor("the fault is on the local network")

    def test_wan_loss(self):
        self.warm()
        sh("ip netns exec r2 tc qdisc add dev wan root netem loss 50%")
        self.doctor("packet loss to the internet")

    def test_router_switched_off(self):
        """The address table still knows the router for up to a minute. That must not pass for a router that only ignores ping."""
        self.warm()
        sh("ip -n sw link set p2 down")
        self.doctor("gateway 192.168.50.1 does not answer ARP")

    def test_router_that_ignores_ping(self):
        sh("ip netns exec r1 sysctl -qw net.ipv4.icmp_echo_ignore_all=1")
        self.assertIn("is present but ignores ping", self.doctor())

    def test_provider_down(self):
        sh("ip -n r1 route del default")
        texts = self.doctor("nothing on the internet answers")
        self.assertIn("ok gateway", texts)

    def test_mtu_black_hole(self):
        # A veth silently drops frames above its MTU plus 4 bytes (room for a VLAN tag).
        sh("ip -n inet link set eth0 mtu 1400")
        self.doctor("MTU BLACK HOLE: packets above 1404")

    def test_reported_mtu_is_healthy(self):
        sh("ip -n inet link set eth0 mtu 1400 && ip -n r2 link set wan mtu 1400")
        self.assertIn("path MTU is 1400", self.doctor())

    def test_dns_dead(self):
        self.restart_internet("nodns")
        self.doctor("fails: port 53 refused")

    def test_dns_servfail(self):
        self.restart_internet("servfail")
        self.doctor("fails: SERVFAIL")

    def test_dns_without_addresses(self):
        """NOERROR alone is not a working name lookup."""
        self.restart_internet("noaddress")
        self.doctor("has no usable address")

    def test_first_dns_server_dead(self):
        self.resolv("192.168.50.77", "1.1.1.1")
        texts = self.doctor()
        self.assertIn("warn 192.168.50.77", texts)

    def test_no_nameserver(self):
        self.resolv()
        self.doctor("no nameserver")

    def test_captive_portal(self):
        self.restart_internet("portal")
        self.doctor("CAPTIVE PORTAL")

    def test_untrusted_https(self):
        data, _ = self.nm("doctor", trust=False)
        self.assertIn("certificate not trusted", data["root_cause"]["text"])

    def test_duplicate_gateway(self):
        sh("ip -n rogue addr add 192.168.50.1/24 dev eth0")
        self.doctor("claim to be the gateway")

    def test_broken_ipv6(self):
        sh("ip -n r1 -6 route del default")
        self.assertIn("warn IPv6 is configured but does not work", self.doctor())

    def test_netem_is_reported(self):
        sh("ip netns exec client tc qdisc add dev eth0 root netem delay 1ms")
        self.assertIn("netem", self.doctor())

    def test_structure(self):
        """Every finding is complete, and nothing that was not tested looks as if it was."""
        d, _ = self.nm("doctor")
        self.assertEqual((d["status"], d["confidence"], d["health"]["score"], d["health"]["untested"]), ("healthy", "confirmed", 100, []))
        self.assertEqual({s["status"] for s in d["stages"]}, {"healthy"})
        for f in d["findings"]:
            self.assertTrue(all(k in f for k in ("code", "category", "severity", "status", "confidence", "observed", "expected", "explanation", "technical", "action", "contact_it", "time", "layer", "text", "fix")), f)
            self.assertNotEqual(f["code"], "HOST_NOTE", f)
        sh("ip -n r1 route del default")
        d, _ = self.nm("doctor")
        stages = {s["id"]: s["status"] for s in d["stages"]}
        self.assertEqual((stages["gateway"], stages["internet"], stages["dns"]), ("healthy", "problem", "problem"))
        self.assertLessEqual(d["health"]["score"], 20)
        d, _ = self.nm("doctor", "--offline")
        self.assertEqual(d["status"], "healthy")
        self.assertNotIn("internet", [s["id"] for s in d["stages"]])
        self.assertEqual(d["health"]["score"], 100)

    def test_text_output(self):
        out, code = self.nm("doctor", text=True)
        self.assertEqual(code, 0, out)
        self.assertIn("the network is healthy", out)


class Solve(Lab):
    """The guided tests, with the same faults."""

    def solve(self, *args, env=None):
        return self.nm("solve", *args, env=env)

    def setup_data(self, services=(), **settings):
        from netmedic import profiles
        for s in services:
            profiles.save(self.tmp, s)
        with open(self.tmp + "/settings.json", "w") as f:
            json.dump(settings, f)
        self.addCleanup(lambda: [os.unlink(os.path.join(self.tmp, n)) for n in ("settings.json", "services.json") if os.path.exists(os.path.join(self.tmp, n))])
        return {"NETMEDIC_DATA": self.tmp}

    def events(self, *args, stop_after=None, env=None):
        full = dict(os.environ, HOME=self.tmp, SSL_CERT_FILE=self.cert, NETMEDIC_EVENTS="1", **(env or {}))
        p = subprocess.Popen(["ip", "netns", "exec", "client", sys.executable, TOOL, "solve"] + list(map(str, args)), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=full)
        if stop_after:
            time.sleep(stop_after)
            p.send_signal(signal.SIGINT)
        out = p.communicate(timeout=60)[0].decode()
        try:
            return [json.loads(x) for x in out.splitlines()], p.returncode
        except ValueError:
            self.fail(out)

    def test_internet(self):
        d, code = self.solve("internet")
        self.assertEqual((d["status"], code, d["headline"]), ("healthy", 0, "The internet connection works"), d["root_cause"])
        self.assertTrue(d["limits"] and d["health"]["score"] == 100)
        env = self.setup_data(offline=True)
        d, _ = self.solve("internet", env=env)
        self.assertEqual((d["status"], [s["id"] for s in d["stages"]]), ("healthy", ["host", "local", "gateway"]))
        sh("ip -n r1 route del default")
        d, code = self.solve("internet")
        self.assertEqual((d["status"], code, d["root_cause"]["code"], d["contact_it"]), ("problem", 1, "INTERNET_DOWN", True))
        self.assertTrue(d["actions"] and d["meaning"] and d["when"])

    def test_slow(self):
        self.warm()
        sh("ip netns exec r2 tc qdisc add dev wan root netem delay 300ms")
        d, code = self.solve("slow")
        self.assertEqual((d["status"], code), ("attention", 0), d["root_cause"])
        self.assertTrue(any(f["code"] == "INTERNET_SLOW" for f in d["findings"]))
        self.assertTrue(all(x["why"] for x in d["health"]["deductions"]) and d["health"]["score"] < 90)
        self.assertGreater(len(d["watched"]["series"]), 10)

    def test_a_silent_router_is_no_interruption(self):
        """Many routers ignore ping. That must not look like a dropped connection."""
        sh("ip netns exec r1 sysctl -qw net.ipv4.icmp_echo_ignore_all=1")
        d, code = self.solve("drops", "--minutes=0.1")
        self.assertEqual((d["status"], code, [t["name"] for t in d["watched"]["targets"]]), ("healthy", 0, ["Internet", "Name lookup"]), d["root_cause"])
        self.assertEqual({s["id"]: s["status"] for s in d["stages"]}["gateway"], "healthy")
        d, code = self.nm("monitor", "--time=4")
        self.assertEqual(code, 0, d)

    def test_website(self):
        d, code = self.solve("website", "https://web.lab/404")
        self.assertEqual((d["root_cause"]["code"], code), ("WEB_NOT_FOUND", 1))
        self.assertEqual(self.solve("website", "web.lab")[0]["status"], "healthy")
        for bad in ("web lab", "http://", "1.2.3"):
            d, code = self.solve("website", bad)
            self.assertEqual(code, 2, bad)
        self.assertEqual(self.solve("website")[1], 2)

    def test_standard_users_are_limited(self):
        env = dict(self.setup_data(), NETMEDIC_RESTRICTED="1")
        for args in (("website", "https://web.lab/"), ("app", "192.168.50.1:80"), ("printer", "192.168.50.1"), ("share", "192.168.50.1"), ("website", "http://127.0.0.1/"), ("vpn", "192.168.50.1"), ("calls", "192.168.50.1"), ("drops", "192.168.50.1")):
            self.assertEqual(self.solve(*args, env=env)[1], 2, args)
        events, code = self.events("website", "https://web.lab/", env=env)
        result = [e["data"] for e in events if e["t"] == "result"]
        self.assertEqual((code, result[0]["status"], len(result)), (2, "unable", 1))
        self.assertIn("not an approved destination", result[0]["meaning"])
        env = dict(self.setup_data(approved=["*.lab"]), NETMEDIC_RESTRICTED="1")
        self.assertEqual(self.solve("website", "https://web.lab/", env=env)[0]["status"], "healthy")
        d, _ = self.solve("website", "http://web.lab/loop", env=env)
        self.assertEqual(d["root_cause"]["code"], "WEB_REDIRECT_LOOP")

    def test_printer_and_share(self):
        d, code = self.solve("printer", "192.168.50.66")
        self.assertEqual((d["root_cause"]["code"], code), ("TARGET_ABSENT", 1))
        sh("ip -n rogue addr add 192.168.50.66/24 dev eth0")
        d, code = self.solve("printer", "192.168.50.66")
        self.assertEqual((d["root_cause"]["code"], d["headline"], code), ("SERVICE_PRINTER_OFF", "The printer is on, but does not accept print jobs", 1))
        self.assertEqual(self.solve("share", "\\\\192.168.50.66\\docs")[0]["root_cause"]["code"], "SERVICE_SHARE_OFF")
        listen = "import socket,sys; s=[socket.create_server((\"\", p)) for p in (631, 445)]; print(\"ready\", flush=True); [x.listen() for x in s]; __import__(\"time\").sleep(60)"
        self.assertEqual(self.spawn("rogue", sys.executable, "-c", listen).stdout.readline().strip(), b"ready")
        d, code = self.solve("printer", "192.168.50.66")
        self.assertEqual((d["status"], code), ("healthy", 0), d["root_cause"])
        self.assertTrue(any("paper" in x for x in d["limits"]))
        d, code = self.solve("share", "\\\\192.168.50.66\\docs")
        self.assertEqual((d["status"], d["target"]), ("healthy", "192.168.50.66"))
        self.assertTrue(any("permission" in x for x in d["limits"]))

    def test_drops(self):
        self.warm()
        cut = threading.Timer(4, lambda: sh("ip -n r1 route del default"))
        back = threading.Timer(12, lambda: sh("ip -n r1 route add default via 10.0.12.2"))
        cut.start(), back.start()
        events, code = self.events("drops", "--minutes", 0.4)
        cut.join(), back.join()
        d = next(e["data"] for e in events if e["t"] == "result")
        self.assertEqual((d["status"], d["root_cause"]["code"], code), ("problem", "STABLE_OUTAGE", 1))
        self.assertTrue(any(f["code"] == "STABLE_WHERE_BEYOND" for f in d["findings"]))
        gaps = {i["name"]: i["seconds"] for i in d["watched"]["interruptions"]}
        self.assertNotIn("Router", gaps)
        self.assertTrue(4 <= gaps["Internet"] <= 13, gaps)
        self.assertEqual({s["id"]: s["status"] for s in d["stages"]}["gateway"], "healthy")
        steps = [e for e in events if e["t"] == "progress"]
        self.assertTrue(len(steps) > 8 and all(a["done"] <= b["done"] <= b["total"] == 24 for a, b in zip(steps, steps[1:])))
        self.assertTrue(any(e["t"] == "sample" and e["ms"]["Internet"] is None for e in events))

    def test_calls(self):
        self.warm()
        d, code = self.solve("calls")
        self.assertEqual((d["status"], code), ("healthy", 0), d["root_cause"])
        self.assertGreater(d["call"]["mos"], 4)
        sh("ip netns exec r2 tc qdisc add dev wan root netem loss 20% delay 100ms 30ms")
        d, code = self.solve("calls")
        self.assertEqual((d["root_cause"]["code"], code), ("VOICE_POOR", 1))

    def test_services(self):
        """Saved services, on their own and in the health check; and a VPN with a system behind it."""
        web = {"name": "Intranet", "type": "website", "address": "https://web.lab/", "contains": "nothing like this", "checks": ["tls", "http"]}
        env = self.setup_data([web, {"name": "VPN", "type": "vpn", "address": "web.lab", "port": 443, "resources": ["203.0.113.80:80", "203.0.113.80:81"]},
                               {"name": "Sign-in", "type": "website", "address": "https://web.lab/401", "expected": "401"}, {"name": "Old tool", "type": "tcp", "address": "web.lab", "port": 81}], health_checks=["services"])
        d, code = self.solve("app", "--service", "intranet", env=env)
        self.assertEqual((d["root_cause"]["code"], code, d["target"]), ("WEB_UNEXPECTED", 1, "Intranet"))
        self.assertEqual(self.solve("website", "--service", "Sign-in", env=env)[0]["status"], "healthy")
        d, code = self.solve("vpn", "--service", "VPN", env=env)
        self.assertEqual((d["root_cause"]["code"], code), ("SERVICE_BEHIND_DOWN", 1))
        self.assertEqual(sum(f["code"] == "SERVICE_BEHIND_OK" for f in d["findings"]), 1)
        d, code = self.solve("health", env=env)
        self.assertEqual([f["text"].split(":")[0] for f in d["findings"] if f["code"] == "SERVICE_SAVED_DOWN"], ["Old tool"])
        self.assertEqual(self.solve("printer", "--service", "VPN", env=env)[1], 2)
        self.assertEqual(self.solve("app", "--service", "nope", env=env)[1], 2)
        self.assertEqual(self.solve("app", "--service", "Intranet", env=dict(env, NETMEDIC_RESTRICTED="1"))[0]["target"], "Intranet")

    def test_stopping_keeps_what_is_known(self):
        self.warm()
        events, _ = self.events("drops", "--minutes", 1, stop_after=6)
        d = next(e["data"] for e in events if e["t"] == "result")
        self.assertEqual(d["status"], "stopped")
        self.assertTrue(d["watched"]["targets"] and d["watched"]["targets"][0]["tests"] >= 3)
        events, _ = self.events("health", stop_after=1.5)
        d = next(e["data"] for e in events if e["t"] == "result")
        self.assertEqual((d["status"], d["headline"]), ("stopped", "The test was stopped"))
        self.assertTrue({"waiting", "running"}.isdisjoint(s["state"] for s in d["steps"]))

    def test_steps_are_announced(self):
        events, code = self.events("health")
        steps = next(e["steps"] for e in events if e["t"] == "plan")
        seen = [(e["id"], e["state"]) for e in events if e["t"] == "step"]
        self.assertEqual(seen, [(s["id"], state) for s in steps for state in ("running", "done")])
        self.assertEqual(code, 0)


class Watch(Lab):
    """The monitoring, with the same faults: what it notices, what it blames, and how many messages that makes."""
    SHOP = "9.9.9.9"                                                                   # a public address, but inside the lab: WEB is one for documentation, which never counts as the internet

    def setUp(self):
        super().setUp()
        sh("ip -n inet addr add %s/32 dev lo" % self.SHOP)
        self.data = tempfile.mkdtemp(dir=self.tmp)

    def watch(self, parts=4):
        from netmedic import profiles
        profiles.save(self.data, {"name": "Shop", "type": "tcp", "address": self.SHOP, "port": 443})
        self.now = {}
        p = self.spawn("client", sys.executable, os.path.join(HERE, "lab_watch.py"), self.data)

        def read():
            for line in p.stdout:
                self.now = json.loads(line)
        threading.Thread(target=read, daemon=True).start()
        self.until(lambda d: set(d["parts"].values()) == {"healthy"} and len(d["parts"]) == parts)

    def until(self, what, seconds=25):
        end = time.time() + seconds
        while time.time() < end:
            d = self.now
            if d and what(d):
                return d
            time.sleep(0.2)
        self.fail("not within %d s: %s" % (seconds, json.dumps(self.now, indent=1)))

    def ask(self, what):
        out = subprocess.run(["ip", "netns", "exec", "client", sys.executable, os.path.join(HERE, "lab_watch.py"), self.data, what], stdout=subprocess.PIPE, env=dict(os.environ, SSL_CERT_FILE=self.cert), timeout=60).stdout
        return json.loads(out)

    def test_the_router_fails_and_returns(self):
        self.watch()
        sh("ip -n sw link set p2 down")
        d = self.until(lambda d: set(d["parts"].values()) == {"problem"} and d["messages"])
        self.assertEqual(d["headline"], "The router does not answer")
        time.sleep(4)                                                                  # is it really only one message?
        d = self.now
        self.assertEqual([m[:2] for m in d["messages"]], [["problem", "NetMedic: The router does not answer"]])
        self.assertEqual({i[0]: i[2] for i in d["incidents"]}, {"Router": None, "Internet": "Router", "Name lookup (DNS)": "Router", "Shop": "Router"})
        self.assertEqual((d["cases"], d["notices"]), ([["Router", 4, False]], ["The router does not answer"]))     # four parts, one incident, one notification
        sh("ip -n sw link set p2 up")
        d = self.until(lambda d: set(d["parts"].values()) == {"healthy"} and len(d["messages"]) > 1)
        self.assertEqual([m[:2] for m in d["messages"]][1:], [["recovered", "NetMedic: The router works again"]])
        self.assertTrue(all(i[3] for i in d["incidents"]), d["incidents"])
        self.assertEqual((d["cases"], d["notices"]), ([["Router", 4, True]], ["The router does not answer", "The router works again"]))

    def test_an_important_device_fails(self):
        from netmedic import devices, store
        sh("ip -n rogue addr add 192.168.50.66/24 dev eth0 && ip netns exec rogue sysctl -qw net.ipv4.icmp_echo_ignore_all=1")          # it ignores ping, as some printers do
        db = store.Store(self.data)
        devices.save(db, {"name": "Label printer", "category": "printer", "address": "192.168.50.66", "important": True})
        db.close()
        self.watch(5)
        sh("ip -n sw link set p3 down")
        d = self.until(lambda d: d["parts"]["Label printer"] == "problem" and d["messages"])
        self.assertEqual((d["parts"]["Internet"], d["messages"][0][1], d["cases"]), ("healthy", "NetMedic: Label printer does not answer", [["Label printer", 1, False]]))

    def test_a_scan_notices_an_unknown_device(self):
        found = lambda d: {x["ip"]: x for x in d["device"]}
        d = self.ask("scan")
        router = found(d)["192.168.50.1"]
        self.assertEqual((set(found(d)), router["state"], len(router["mac"]), [n["title"] for n in d["notice"]]), ({"192.168.50.1"}, "new", 17, ["1 device was found"]))
        sh("ip -n rogue addr add 192.168.50.66/24 dev eth0")
        d = self.ask("scan")
        stranger = found(d)["192.168.50.66"]
        self.assertEqual((len(d["device"]), d["notice"][-1]["title"], d["notice"][-1]["severity"]), (2, "An unknown device is in the network", "attention"))
        sh("ip -n rogue addr del 192.168.50.66/24 dev eth0 && ip -n rogue addr add 192.168.50.67/24 dev eth0")                         # the same device with another address is no new one
        d = self.ask("scan")
        self.assertEqual((len(d["device"]), found(d)["192.168.50.67"]["id"], len(d["notice"])), (2, stranger["id"], 2))

    def test_the_date_of_a_certificate(self):
        from netmedic import profiles
        profiles.save(self.data, {"name": "Intranet", "type": "website", "address": "https://web.lab/", "checks": ["tls"]})
        d = self.ask("warnings")
        self.assertEqual((d["certificate"][0]["name"], round((d["certificate"][0]["expires"] - time.time()) / 86400), d["certificate"][0]["error"]), ("Intranet", 90, None))
        self.assertEqual([(w["title"], w["severity"], w["basis"]) for w in d["warning"]], [("The certificate of Intranet expires in 89 days", "attention", "read")])

    def test_the_provider_fails(self):
        self.watch()
        sh("ip -n r1 route del default")
        d = self.until(lambda d: d["parts"]["Internet"] == d["parts"]["Shop"] == "problem" and d["messages"])
        self.assertEqual((d["parts"]["Router"], d["headline"], d["messages"][0][1]), ("healthy", "The internet cannot be reached", "NetMedic: The internet cannot be reached"))
        self.assertEqual({i[2] for i in d["incidents"] if i[0] != "Internet"}, {"Internet"})

    def test_only_one_service_fails(self):
        self.watch()
        sh("ip -n r2 route add blackhole %s/32" % self.SHOP)
        d = self.until(lambda d: d["messages"], 40)
        self.assertEqual((d["parts"]["Internet"], d["parts"]["Shop"], d["messages"][0][1]), ("healthy", "problem", "NetMedic: Shop does not answer"))
        self.assertEqual([i[2] for i in d["incidents"]], [None])

    def test_slow_line_and_silent_router(self):
        sh("ip netns exec r1 sysctl -qw net.ipv4.icmp_echo_ignore_all=1")             # many routers ignore ping; that is no outage
        self.watch()
        self.assertIsNone(self.now["ms"]["Router"])
        sh("ip netns exec r2 tc qdisc add dev wan root netem delay 300ms")
        d = self.until(lambda d: d["parts"]["Internet"] == "attention" and any(i[1] == "slow" and i[0] == "Internet" for i in d["incidents"]))
        self.assertEqual((d["parts"]["Router"], d["headline"], d["messages"]), ("healthy", "The internet connection is poor", []))     # no message about slowness unless wanted
        sh("ip netns exec r2 tc qdisc del dev wan root")
        self.until(lambda d: d["parts"]["Internet"] == "healthy" and all(i[3] for i in d["incidents"] if i[0] == "Internet"))

    def test_what_changed(self):
        self.assertEqual(self.ask("save"), {"saved": True, "problems": []})
        d = self.ask("changes")
        self.assertEqual((d["status"], d["headline"], d["working"]), ("healthy", "Nothing has changed", True), d["changes"])
        sh("ip -n r1 route del default")                                               # a fault elsewhere: nothing here is different
        d = self.ask("changes")
        self.assertEqual([c["title"] for c in d["changes"] if c["severity"] == "problem"], ["The internet cannot be reached", "Names are not found"], d["changes"])
        sh("ip -n r1 route add default via 10.0.12.2")
        self.resolv("192.168.50.77")                                                   # a fault here: another DNS server
        sh("ip -n client addr del 192.168.50.10/24 dev eth0 && ip -n client addr add 192.168.50.66/24 dev eth0 && ip -n client route add default via 192.168.50.1")
        d = self.ask("changes")
        titles = [c["title"] for c in d["changes"]]
        self.assertEqual((d["working"], titles[0]), (False, "Names are not found"), titles)
        self.assertIn("Names are looked up by other servers", titles)
        self.assertIn("The network address of eth0 changed", titles)
        self.assertNotIn("The way to the internet is gone", titles)


class Check(Lab):
    def check(self, *args, **kw):
        data, code = self.nm("check", *args, **kw)
        return (data["root_cause"] or {}).get("text", ""), "\n".join(i["text"] for i in data["findings"]), code

    def test_https_works(self):
        cause, texts, code = self.check("https://web.lab/")
        self.assertEqual(code, 0, texts)
        self.assertIn("server answers 200", texts)
        self.assertIn("certificate valid", texts)

    def test_the_requested_page_is_tested(self):
        d, code = self.nm("check", "https://web.lab/login?user=7&token=abcdef")
        self.assertEqual((d["status"], code), ("healthy", 0), d["headline"])
        self.assertNotIn("abcdef", json.dumps(d))
        d, code = self.nm("check", "https://web.lab/login?user=8")
        self.assertEqual((d["status"], d["root_cause"]["code"], code), ("problem", "WEB_NOT_FOUND", 1))
        d, code = self.nm("check", "https://web.lab/old")
        self.assertEqual((d["status"], [f["code"] for f in d["findings"]][-2:]), ("healthy", ["WEB_REDIRECT", "WEB_OK"]))
        self.assertNotIn("abcdef", json.dumps(d))

    def test_answers_are_told_apart(self):
        for status, want, code_, exit_ in ((401, "healthy", "WEB_SIGN_IN", 0), (403, "attention", "WEB_DENIED", 0), (429, "attention", "WEB_RATE_LIMIT", 0),
                                           (404, "problem", "WEB_NOT_FOUND", 1), (500, "problem", "WEB_SERVER_ERROR", 1), (503, "problem", "WEB_UNAVAILABLE", 1)):
            d, code = self.nm("check", "http://web.lab/%d" % status)
            self.assertEqual((d["status"], d["findings"][-1]["code"], code), (want, code_, exit_), status)
            self.assertEqual({s["id"]: s["status"] for s in d["stages"]}["gateway"], "healthy", status)       # the network itself is not to blame
        d, code = self.nm("check", "http://web.lab/loop")
        self.assertEqual((d["root_cause"]["code"], code), ("WEB_REDIRECT_LOOP", 1))
        # The page forwards to a dead address. Silence and a refusal by a router are different answers.
        for how, want in (("blackhole", "WEB_TIMEOUT"), ("unreachable", "WEB_NO_CONNECTION")):
            sh("ip -n r2 route replace %s 203.0.113.99" % how)
            d, code = self.nm("check", "http://web.lab/away")
            self.assertEqual((d["root_cause"]["code"], code), (want, 1), d["root_cause"])

    def test_only_some_addresses_work(self):
        sh("ip -n r2 route add blackhole 203.0.113.99 && ip -n inet addr add 203.0.113.81/32 dev lo")
        d, code = self.nm("check", "both.lab:80", "--all-addresses")
        self.assertTrue(any(f["code"] == "TARGET_ALL_OK" for f in d["findings"]))
        self.assertEqual(code, 0)
        d, _ = self.nm("check", "multi.lab:80", "-a")
        self.assertTrue(any(f["code"] == "TARGET_PARTIAL" and f["observed"] == "1 of 2 work" for f in d["findings"]), d["findings"])
        self.assertNotEqual(d["status"], "healthy")

    def test_internal_names_stay_internal(self):
        """A name that does not resolve must not be sent to a public server by itself."""
        self.service("r1", "internet", self.cert, self.key, "private")
        self.resolv("192.168.50.1")
        self.nm("check", "payroll.lab")
        d, _ = self.nm("http", "http://%s/asked" % WEB)
        self.assertNotIn("payroll", json.dumps(d))
        with open(self.tmp + "/settings.json", "w") as f:
            json.dump({"dns_policy": "public"}, f)
        d, _ = self.nm("check", "payroll.lab", env={"NETMEDIC_SETTINGS": self.tmp + "/settings.json"})
        self.assertIn("payroll", json.dumps(self.nm("http", "http://%s/asked" % WEB)[0]))
        with open(self.tmp + "/settings.json", "w") as f:
            json.dump({"dns_policy": "internal"}, f)
        out, code = self.nm("dns", "web.lab", "@8.8.8.8", env={"NETMEDIC_SETTINGS": self.tmp + "/settings.json"})
        self.assertEqual(code, 2)
        self.assertIn("policy", out["error"])

    def test_closed_port(self):
        cause, _, code = self.check("web.lab:81")
        self.assertIn("refused", cause)
        self.assertEqual(code, 1)

    def test_filtered_port(self):
        sh("ip netns exec r2 tc qdisc add dev lan ingress && ip netns exec r2 tc filter add dev lan parent ffff: "
           "protocol ip u32 match ip dport 8081 0xffff action drop")
        self.assertIn("a firewall blocks this port", self.check("web.lab", 8081)[0])
        d, _ = self.nm("check", "web.lab:8081")
        self.assertEqual((d["confidence"], d["root_cause"]["code"]), ("likely", "PORT_BLOCKED"))

    def test_host_down(self):
        sh("ip -n r2 route add blackhole 203.0.113.99")
        cause, texts, _ = self.check("stale.lab:443")
        self.assertIn("no answer at all", cause)
        self.assertIn("hop 1 (192.168.50.1)", texts)

    def test_rejected_by_router(self):
        sh("ip -n r2 route add prohibit 203.0.113.99")
        cause, _, _ = self.check("stale.lab:443")
        self.assertIn("prohibited", cause)
        self.assertIn("10.0.12.2", cause)

    def test_unknown_name(self):
        self.assertIn("cannot resolve", self.check("nope.lab:443")[0])

    def test_no_route(self):
        sh("ip -n client route del default")
        self.assertIn("no route", self.check("1.1.1.1:443")[0])

    def test_neighbour_down(self):
        self.assertIn("does not answer ARP", self.check("192.168.50.200")[0])

    def test_ipv6(self):
        cause, texts, code = self.check("[2606:4700:4700::1111]", 443)
        self.assertIn("TCP connection opens", texts)


class Path(Lab):
    def test_trace_every_mode(self):
        for mode in ([], ["--udp"], ["--tcp"], ["--tcp", "-p", "81"]):
            t, code = self.nm("trace", "1.1.1.1", *mode)
            self.assertEqual([h["probes"][0]["addr"] for h in t["hops"]], ["192.168.50.1", "10.0.12.2", "1.1.1.1"], mode)
            self.assertEqual(code, 0)

    def test_trace_times_are_right(self):
        sh("ip netns exec r2 tc qdisc add dev lan root netem delay 40ms")
        self.warm()
        for mode in ([], ["--udp"], ["--tcp"]):
            t, _ = self.nm("trace", "1.1.1.1", *mode)
            best = [min(p["rtt"] for p in h["probes"] if p) for h in t["hops"]]
            self.assertTrue(best[0] < 8 and 39 < best[1] < 55 and 39 < best[2] < 55, (mode, best))

    def test_netns_option(self):
        d, _ = self.nm("links", "--netns", "r1")
        self.assertIn("wan", [l["name"] for l in d])

    def test_trace_ipv6(self):
        for mode in ([], ["--udp"], ["--tcp"]):
            t, code = self.nm("trace", "2606:4700:4700::1111", *mode)
            self.assertEqual([h["probes"][0]["addr"] for h in t["hops"]], ["2600:50::1", "2600:12::2", "2606:4700:4700::1111"], mode)

    def test_mtr_locates_loss(self):
        self.warm()
        sh("ip netns exec r1 tc qdisc add dev wan root netem loss 40%")
        d, _ = self.nm("mtr", "1.1.1.1", "-c", 100, "-t", 0.05, "--timeout", 0.3, "-n")          # the loss is by chance: with 40 probes, one time in some dozens a hop loses less than half of the other
        self.assertIn("starts at hop 2", d["verdict"], d)

    def test_mtr_ignores_rate_limited_router(self):
        sh("ip netns exec r1 sysctl -qw net.ipv4.icmp_ratelimit=150 net.ipv4.icmp_ratemask=6168")
        d, code = self.nm("mtr", "1.1.1.1", "-c", 20, "-t", 0.05, "--timeout", 0.3, "-n")
        self.assertIn("no loss to the destination", d["verdict"], d)
        self.assertIn("not a fault", d["verdict"], d)
        self.assertEqual(code, 0)

    def test_ping(self):
        sh("ip netns exec inet tc qdisc add dev eth0 root netem delay 30ms")
        d, code = self.nm("ping", "1.1.1.1", "-c", 5, "-t", 0.1)
        self.assertEqual((d["received"], code), (5, 0))
        self.assertTrue(29 < d["avg_ms"] < 45, d)
        many, _ = self.nm("ping", "1.1.1.1", "192.168.50.1", "2606:4700:4700::1111", "-c", 3, "-t", 0.1)
        self.assertEqual([m["received"] for m in many], [3, 3, 3])
        d, code = self.nm("ping", "192.168.50.200", "-c", 2, "--timeout", 4)
        self.assertEqual(code, 1)
        self.assertIn("no ARP/ND answer", " ".join(d["errors"]))

    def test_mtu(self):
        d, code = self.nm("mtu", "1.1.1.1")
        self.assertEqual((d["mtu"], code), (1500, 0))
        sh("ip -n inet link set eth0 mtu 1300 && ip -n r2 link set wan mtu 1300")
        d, _ = self.nm("mtu", "1.1.1.1")
        self.assertEqual((d["mtu"], d["icmp_from"], d["blackhole"]), (1300, "10.0.12.2", False))
        d, _ = self.nm("mtu", "2606:4700:4700::1111")
        self.assertEqual((d["mtu"], d["icmp_from"]), (1300, "2600:12::2"))
        sh("ip -n r2 link set wan mtu 1500")
        d, code = self.nm("mtu", "1.1.1.1")
        self.assertEqual((d["mtu"], d["blackhole"], code), (1304, True, 1))

    def test_sweep(self):
        sh("ip -n rogue addr add 192.168.50.66/24 dev eth0 && ip netns exec rogue sysctl -qw net.ipv4.icmp_echo_ignore_all=1")
        d, code = self.nm("sweep", "-n")
        seen = {h["ip"]: h["via"] for h in d["hosts"]}
        self.assertEqual(set(seen), {"192.168.50.1", "192.168.50.10", "192.168.50.66"})
        self.assertIn("ARP only", seen["192.168.50.66"])

    def test_route(self):
        r, _ = self.nm("route", "8.8.8.8")
        self.assertEqual((r["gateway"], r["iface"], r["source"]), ("192.168.50.1", "eth0", "192.168.50.10"))
        sh("ip -n client route add default via 192.168.50.2 metric 0 table 77 && ip -n client rule add from 192.168.50.10 table 77")
        r, _ = self.nm("route", "8.8.8.8", "-S", "192.168.50.10")
        self.assertEqual((r["gateway"], r["table"]), ("192.168.50.2", 77))
        r, _ = self.nm("route")
        self.assertEqual([x["table"] for x in r["rules"]], ["77"])


class Link(Lab):
    def test_arp_and_duplicates(self):
        d, code = self.nm("arp", "192.168.50.1")
        self.assertEqual((len(d["answers"]), d["duplicate"], code), (1, False, 0))
        sh("ip -n rogue addr add 192.168.50.1/24 dev eth0")
        d, code = self.nm("arp", "192.168.50.1")
        self.assertEqual((len(d["answers"]), d["duplicate"], code), (2, True, 1))
        sh("ip -n rogue addr add 192.168.50.10/24 dev eth0")
        d, code = self.nm("arp", "192.168.50.10")
        self.assertEqual((d["own_address"], d["duplicate"], code), (True, True, 1))
        d, code = self.nm("arp", "8.8.8.8")
        self.assertIn("behind router", d["error"])

    def test_dhcp_and_rogue_server(self):
        d, code = self.nm("dhcp", "-i", "eth0", "--timeout", 1.5)
        self.assertEqual((d, code), ([], 1))
        self.service("r1", "dhcp", "eth0", "192.168.50.1", "192.168.50.120", "192.168.50.1")
        d, code = self.nm("dhcp", "-i", "eth0", "--timeout", 2)
        self.assertEqual(code, 0)
        self.assertEqual((d[0]["server"], d[0]["offered"], d[0]["dns"], d[0]["lease_seconds"]),
                         ("192.168.50.1", "192.168.50.120", ["1.1.1.1", "8.8.8.8"], 3600))
        sh("ip -n rogue addr add 192.168.50.66/24 dev eth0")
        self.service("rogue", "dhcp", "eth0", "192.168.50.66", "192.168.50.130", "192.168.50.66")
        d, code = self.nm("dhcp", "-i", "eth0", "--timeout", 2)
        self.assertEqual((len(d), code), (2, 1))

    def test_lldp(self):
        self.service("sw", "lldp", "p1")
        out, code = self.nm("lldp", "-t", 5, text=True)
        self.assertEqual(code, 0, out)
        for want in ("core-sw", "Gi1/0/24", "Office uplink", "10.0.0.2", "42"):
            self.assertIn(want, out)
        self.assertNotIn("\x1b", out, "escape sequences from the network must not reach the terminal")

    def test_links_watch_neigh(self):
        d, _ = self.nm("links")
        self.assertEqual({l["name"]: l["mtu"] for l in d}, {"lo": 65536, "eth0": 1500})
        d, _ = self.nm("watch", "-n", 2, "-t", 0.3)
        self.assertEqual(len(d), 2)
        self.nm("ping", "192.168.50.1", "-c", 1)
        d, _ = self.nm("neigh")
        self.assertIn("192.168.50.1", [n["ip"] for n in d])


class Transport(Lab):
    def test_ports(self):
        d, _ = self.nm("port", WEB, "80,81,443")
        self.assertEqual([r["state"] for r in d["results"]], ["open", "closed", "open"])
        d, code = self.nm("port", "1.1.1.1:53", "--udp")
        self.assertEqual((d["state"], code), ("open", 0))
        d, code = self.nm("port", "1.1.1.1:54", "--udp")
        self.assertEqual((d["state"], code), ("closed", 1))
        d, _ = self.nm("port", "192.168.50.200:80", "--timeout", 5)
        self.assertEqual(d["state"], "unreachable")

    def test_listen(self):
        for flag in ([], ["--udp"]):
            p = self.spawn("inet", sys.executable, TOOL, "listen", "7777", "-c", "1", "--json", *flag)
            self.wait_port("inet", 7777)
            d, _ = self.nm("port", WEB + ":7777", *flag)
            self.assertEqual(d["state"], "open")
            self.assertEqual(json.loads(p.stdout.read())[0]["from"], "192.168.50.10")

    @unittest.skipUnless(shutil.which("nft"), "nft is not installed")
    def test_nftables_counters(self):
        sh("ip netns exec inet nft 'add table inet t; add chain inet t in { type filter hook input priority 0; policy accept; }; "
           "add rule inet t in tcp dport 8082 counter drop'")
        self.assertIn("a firewall blocks this port", self.nm("check", WEB + ":8082")[0]["root_cause"]["text"])
        d, _ = self.nm("firewall", ns="inet")
        self.assertTrue(any(x["where"] == "inet t in" and x["packets"] for x in d["drops"]), d)

    @unittest.skipUnless(shutil.which("iptables-save"), "iptables is not installed")
    def test_iptables_counters(self):
        sh("ip netns exec inet iptables -A INPUT -p tcp --dport 8083 -j DROP")
        self.assertEqual(self.nm("port", WEB + ":8083", "--timeout", 1)[0]["state"], "filtered")
        d, _ = self.nm("firewall", ns="inet")
        self.assertTrue(any("8083" in x["rule"] and x["packets"] for x in d["drops"]), d)

    def test_perf(self):
        self.spawn("inet", sys.executable, TOOL, "perf", "-s")
        self.wait_port("inet", 5202)
        sh("ip netns exec r1 tc qdisc add dev wan root tbf rate 50mbit burst 64k latency 300ms")
        d, code = self.nm("perf", WEB, "-t", 3)
        self.assertEqual(code, 0)
        self.assertTrue(35e6 < d["upload"]["bits_per_second"] < 55e6, d["upload"])
        self.assertGreater(d["download"]["bits_per_second"], 200e6)
        self.assertGreater(d["upload"]["bufferbloat_ms"], 30)
        d, code = self.nm("perf", WEB, "-u", "5M", "-t", 2)
        self.assertTrue(4.5e6 < d["udp"]["bits_per_second"] < 5.5e6, d)
        sh("ip netns exec r1 tc qdisc replace dev wan root netem loss 20%")
        d, code = self.nm("perf", WEB, "-u", "5M", "-t", 2)
        self.assertTrue(14 < d["udp"]["loss_percent"] < 26, d)

    def test_sockets_and_tcp(self):
        d, _ = self.nm("sockets", ns="inet")
        ports = {s["lport"] for s in d if s["state"] == "LISTEN"}
        self.assertTrue({80, 443, 53} <= ports)
        self.assertTrue(any("python" in (s["process"] or "") for s in d))
        self.nm("tcp", "-t", 0.3)
        self.nm("firewall")


class Application(Lab):
    def test_dns(self):
        d, code = self.nm("dns", "web.lab")
        self.assertEqual((d["answers"][0]["data"], code), (WEB, 0))
        d, _ = self.nm("dns", "web.lab", "@8.8.8.8", "--tcp")
        self.assertEqual((d["server"], d["transport"], d["answers"][0]["data"]), ("8.8.8.8", "tcp", WEB))
        d, code = self.nm("dns", "nope.lab")
        self.assertEqual((d["status"], code), ("NXDOMAIN", 1))
        d, _ = self.nm("dns", "web.lab", "--compare")
        self.assertEqual([r["status"] for r in d], ["NOERROR", "NOERROR", "FAILED"])

    def test_http(self):
        d, code = self.nm("http", "https://web.lab/")
        self.assertEqual((d[0]["status"], code), (200, 0))
        self.assertEqual(self.nm("http", "http://web.lab/500")[1], 1)
        d, code = self.nm("http", "http://web.lab/loop")
        self.assertEqual((len(d), code), (10, 1))
        out, _ = self.nm("http", "http://web.lab/evil", "-H", text=True)
        self.assertNotIn("\x1b", out)

    def test_tls(self):
        d, code = self.nm("tls", "web.lab")
        self.assertEqual((d["trusted"], d["days_left"], code), (True, 89, 0), d)
        self.assertTrue(d["versions"]["TLS 1.3"])
        d, code = self.nm("tls", "web.lab", trust=False)
        self.assertEqual((d["trusted"], code), (False, 1))
        d, code = self.nm("tls", "web.lab", "--sni", "other.lab")
        self.assertIn("mismatch", d["verify_error"])
        d, code = self.nm("tls", "web.lab:80")
        self.assertEqual(code, 1)

    def test_ntp_and_snmp(self):
        d, code = self.nm("ntp", WEB)
        self.assertLess(abs(d[0]["offset"]), 0.05)
        d, code = self.nm("snmp", WEB, "-c", "labsecret")
        self.assertEqual(d["system"]["1.3.6.1.2.1.1.5.0"], "sw-lab-1")
        self.assertEqual((d["interfaces"]["7"]["in_errors"], d["interfaces"]["7"]["alias"], d["interfaces"]["7"]["oper"]), (4242, "uplink", 2))
        d, code = self.nm("snmp", WEB, "1.3.6.1.2.1.1", "-c", "labsecret")
        self.assertEqual(len(d), 5)
        d, code = self.nm("snmp", WEB, "-c", "wrong", "--timeout", 0.3)
        self.assertIn("wrong community", d["error"])


class Packets(Lab):
    def test_capture_and_analyse(self):
        path = self.tmp + "/c.pcap"
        p = self.spawn("client", sys.executable, TOOL, "capture", "-i", "eth0", "-t", "9", "-w", path, "-q", "--json")
        time.sleep(1)
        self.nm("http", "http://web.lab/")
        self.nm("port", WEB + ":81")
        self.nm("dns", "nope.lab")
        live = json.loads(p.stdout.read())
        self.assertGreater(live["matched"], 10)
        d, code = self.nm("pcap", path)
        self.assertEqual(d["packets"], live["matched"])
        texts = " ".join(x["text"] for x in d["problems"])
        self.assertIn("port 81 were refused", texts)
        self.assertIn("NXDOMAIN", texts)
        d, _ = self.nm("pcap", path, "tcp", "and", "port", "81")
        self.assertEqual(d["packets"], 2)

    def test_retransmissions_are_found(self):
        self.spawn("inet", sys.executable, TOOL, "perf", "-s")
        self.wait_port("inet", 5202)
        sh("ip netns exec r1 tc qdisc add dev wan root netem loss 10% rate 5mbit")
        p = self.spawn("client", sys.executable, TOOL, "capture", "-i", "eth0", "-t", "7", "-q", "tcp", "--json")
        time.sleep(0.5)
        ran, _ = self.nm("perf", WEB, "-t", 2)
        seen = json.loads(p.stdout.read())
        texts = " ".join(x["text"] for x in seen["analysis"]["problems"])
        self.assertIn("retransmissions", texts, (ran, seen))


class History(Lab):
    def test_monitor_catches_outage(self):
        p = self.spawn("client", sys.executable, TOOL, "monitor", "192.168.50.1", "1.1.1.1:443", "dns:web.lab", "web.lab:443", "-t", "0.3", "--time", "14",
                       "--json", "-l", self.tmp + "/m.csv")
        time.sleep(2)
        sh("ip -n r1 link set wan down")
        time.sleep(6)
        sh("ip -n r1 link set wan up && ip -n r1 route add default via 10.0.12.2")
        d = json.loads(p.stdout.read())
        self.assertEqual([len(t["outages"]) for t in d["targets"]], [0, 1, 1, 1], d)              # dead DNS must not hide the outage of a name
        self.assertTrue(5 < d["targets"][1]["outages"][0]["seconds"] < 11, d)
        self.assertIn("lies beyond it", d["note"])
        self.assertGreater(len(open(self.tmp + "/m.csv").readlines()), 10)

    def test_snapshot_and_diff(self):
        self.nm("ping", "192.168.50.1", "-c", 1)
        self.nm("snapshot")
        d, code = self.nm("diff")
        self.assertEqual((d, code), ([], 0))
        sh("ip -n client link set eth0 mtu 1400 && ip -n client route replace default via 192.168.50.2")
        self.resolv("8.8.8.8")
        d, code = self.nm("diff")
        self.assertEqual(code, 1)
        text = json.dumps(d)
        for want in ("eth0 mtu", "192.168.50.2", "nameserver"):
            self.assertIn(want, text)
        d, code = self.nm("diff", "missing")
        self.assertEqual(code, 2)

    def test_report(self):
        path = self.tmp + "/r.txt"
        d, code = self.nm("report", "web.lab:443", "-o", path, "--redact")
        self.assertEqual(code, 0)
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        text = open(path).read()
        self.assertIn("the network is healthy", text)
        self.assertIn("MAC-1", text)
        self.assertNotRegex(text, r"(?<!0)\b(?:[0-9a-f]{2}:){5}[0-9a-f]{2}\b(?<!00:00)")
        self.assertNotIn("2600:50::10", text)


def enter(path, flags="-Urnm"):
    """Start `path` again in private namespaces; there, set up /run and resolv.conf that nothing outside can see."""
    if os.environ.get("_LAB") != "1":
        os.environ["_LAB"] = "1"
        os.execvp("unshare", ["unshare", flags, sys.executable, os.path.abspath(path)] + sys.argv[1:])
    fd, resolv = tempfile.mkstemp()
    os.close(fd)
    atexit.register(os.unlink, resolv)
    real = os.path.realpath("/etc/resolv.conf")
    if real.startswith("/run/"):
        sh("mount -t tmpfs tmpfs /run && mkdir -p %s && touch %s" % (os.path.dirname(real), real))
    else:
        sh("mount -t tmpfs tmpfs /run")
    sh("mkdir -p /run/netns && mount --bind %s /etc/resolv.conf && ip link set lo up" % resolv)
    signal.signal(signal.SIGTERM, lambda *a: sys.exit(1))


if __name__ == "__main__":
    enter(__file__)
    unittest.main(verbosity=2)
