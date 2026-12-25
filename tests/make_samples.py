#!/usr/bin/env python3
"""Record the sample results that the browser interface shows next to each tool.

Every sample is the real output of the tool in the fault lab, never typed by hand.
    sh build.sh && python3 tests/make_samples.py      writes netmedic/samples.json
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

from test_lab import HERE, TOOL, WEB, Lab, enter, sh

OUT = os.path.join(os.path.dirname(HERE), "netmedic", "samples.json")
KEEP = 14                                              # rows of a table or lines of text; the rest is cut and marked


SAMPLES = {}


class Recorder(Lab):
    @classmethod
    def setUpClass(cls):
        """A server certificate from a private CA, so that `tls` has a chain to show."""
        cls.tmp = tempfile.mkdtemp()
        cls.cert, cls.key, server = cls.tmp + "/ca.pem", cls.tmp + "/key.pem", cls.tmp + "/server.pem"
        sh("cd %s && openssl req -x509 -newkey rsa:2048 -nodes -days 900 -subj '/O=Example/CN=Example Lab CA' -addext keyUsage=critical,keyCertSign,cRLSign -keyout ca.key -out ca.pem && "
           "openssl req -newkey rsa:2048 -nodes -subj /CN=web.lab -keyout key.pem -out web.csr && "
           "printf 'subjectAltName=DNS:web.lab,DNS:www.google.com' > ext && "
           "openssl x509 -req -in web.csr -CA ca.pem -CAkey ca.key -CAcreateserial -days 60 -extfile ext -out server.pem" % cls.tmp)
        cls.server = server

    def service(self, ns, *args):
        return super().service(ns, *[self.server if a == self.cert else a for a in args])

    def setUp(self):
        super().setUp()
        self.tc("r1", "wan", "netem delay 4ms 0.3ms")
        self.tc("r2", "wan", "netem delay 7ms 0.6ms")
        for ns in "client sw r1 r2 inet rogue".split():    # no background chatter in the captures
            sh("ip netns exec %s sh -c 'for f in /proc/sys/net/ipv6/conf/*/router_solicitations; do echo 0 > $f; done'" % ns)
        self.warm()

    def tc(self, ns, dev, what):
        sh("ip netns exec %s tc qdisc replace dev %s root %s" % (ns, dev, what))

    def start(self, *args, ns="client"):
        env = dict(os.environ, HOME=self.tmp, SSL_CERT_FILE=self.cert, NETMEDIC_EVENTS="1", NETMEDIC_SNMP_COMMUNITY="labsecret", TZ="UTC")
        return subprocess.Popen(["ip", "netns", "exec", ns, sys.executable, TOOL] + list(map(str, args)), env=env, cwd=self.tmp,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    def record(self, *args, ns="client", during=None, shown=None):
        p = self.start(*args, ns=ns)
        if during:
            during()
        out = p.communicate(timeout=100)[0].decode().replace(self.tmp + "/.local/state/netmedic/", "").replace(self.tmp + "/", "")
        events, lines = [], 0
        for line in out.splitlines():
            e = json.loads(line)                       # a traceback or stray text fails here
            if e["t"] == "table" and len(e["rows"]) > KEEP:
                e["rows"], e["more"] = e["rows"][:KEEP], len(e["rows"]) - KEEP
            lines = lines + 1 if e["t"] == "line" else 0
            if lines <= KEEP:
                events.append(e)
            elif lines == KEEP + 1:
                events.append({"t": "line", "text": "…", "style": "dim"})
        self.assertTrue(events, args)
        SAMPLES[args[0]] = {"run": shown or " ".join(map(str, args)), "code": p.returncode, "events": events}
        print("%-10s %d events, exit code %d" % (args[0], len(events), p.returncode), flush=True)

    def later(self, seconds, *steps):
        def go():
            time.sleep(seconds)
            for s in steps:
                s()
        return go

    def test_healthy_network(self):
        self.record("links")
        self.record("route", "1.1.1.1")
        self.record("trace", "web.lab", "-n")
        sh("ip -n rogue addr add 192.168.50.66/24 dev eth0 && ip netns exec rogue sysctl -qw net.ipv4.icmp_echo_ignore_all=1")
        self.record("sweep")
        self.record("subnet", "192.168.50.0/24", "--split", 26)
        self.record("port", "web.lab", "22,53,80,161,443", "--all")
        self.record("dns", "web.lab")
        self.record("http", "https://web.lab/")
        self.record("tls", "web.lab")
        self.record("ntp", "pool.ntp.org")
        self.record("snmp", WEB)
        self.record("tcp")
        self.record("cheat", "dns")
        self.record("listen", 8443, "-c", 1, ns="inet", during=self.later(1.5, lambda: self.nm("port", WEB + ":8443")))
        fetch = lambda: (self.nm("dns", "web.lab"), self.nm("http", "http://web.lab/"), self.nm("port", WEB + ":81"), self.nm("dns", "nope.lab"))
        self.record("capture", "-t", 5, "-w", self.tmp + "/fault.pcap", "not", "arp", during=self.later(1.5, fetch), shown="capture -t 5 not arp")
        self.record("pcap", self.tmp + "/fault.pcap", shown="pcap fault.pcap")
        self.record("report", "web.lab:443", "--redact", "-o", self.tmp + "/report.txt", shown="report web.lab:443 --redact")

    def test_traffic(self):
        self.spawn("inet", sys.executable, TOOL, "perf", "-s")
        self.wait_port("inet", 5202)
        self.tc("r1", "wan", "tbf rate 50mbit burst 64k latency 200ms")
        self.tc("r2", "lan", "netem delay 2ms rate 200mbit")
        self.record("perf", WEB, "-t", 3)
        load = self.start("perf", WEB, "-t", 4)
        time.sleep(1.5)
        self.record("sockets", "-e")
        self.record("watch", "-n", 4, "-t", 0.5)
        load.communicate()

    def test_faults(self):
        self.tc("r2", "wan", "netem delay 7ms 2ms loss 12%")
        self.record("ping", "1.1.1.1", "-c", 20, "-t", 0.1, shown="ping 1.1.1.1 -c 20")
        self.tc("r2", "wan", "netem delay 7ms 0.6ms")
        self.tc("r1", "wan", "netem delay 4ms 0.3ms loss 25%")
        self.record("mtr", "1.1.1.1", "-c", 40, "-t", 0.1, "-n", "--timeout", 0.5, shown="mtr 1.1.1.1 -c 40 -n")
        self.tc("r1", "wan", "netem delay 4ms 0.3ms")
        self.nm("ping", "192.168.50.77", "-c", 1)
        self.record("neigh")
        sh("ip netns exec r2 tc qdisc add dev lan ingress && ip netns exec r2 tc filter add dev lan parent ffff: "
           "protocol ip u32 match ip dport 8080 0xffff action drop")
        self.record("check", "web.lab:8080")
        self.record("monitor", "192.168.50.1", "1.1.1.1", "web.lab:443", "-t", 0.5, "--time", 16, shown="monitor 192.168.50.1 1.1.1.1 web.lab:443",
                    during=self.later(3, lambda: sh("ip -n r1 link set wan down"), self.later(6, lambda: sh(
                        "ip -n r1 link set wan up && ip -n r1 route add default via 10.0.12.2"))))
        self.record("snapshot")
        sh("ip -n client link set eth0 mtu 1400 && ip -n client route replace default via 192.168.50.2")
        self.resolv("8.8.8.8")
        self.record("diff")

    def test_more_faults(self):
        sh("ip netns exec inet nft 'add table inet filter; add chain inet filter input { type filter hook input priority 0; policy accept; }; "
           "add rule inet filter input tcp dport 8082 counter drop; add rule inet filter input tcp dport 23 counter reject'")
        self.nm("port", WEB + ":8082", "--timeout", 1)
        self.record("firewall", ns="inet")
        sh("ip -n inet link set eth0 mtu 1400")
        self.record("mtu", "1.1.1.1")
        sh("ip -n inet link set eth0 mtu 1500")
        self.restart_internet("servfail")
        self.record("doctor")
        self.restart_internet("ok")
        self.service("sw", "lldp", "p1", "core-sw")
        self.record("lldp")
        self.service("r1", "dhcp", "eth0", "192.168.50.1", "192.168.50.120", "192.168.50.1")
        sh("ip -n rogue addr add 192.168.50.66/24 dev eth0")
        self.service("rogue", "dhcp", "eth0", "192.168.50.66", "192.168.50.130", "192.168.50.66")
        self.record("dhcp")
        sh("ip -n rogue addr add 192.168.50.1/24 dev eth0")
        self.record("arp", "192.168.50.1")

def whois():
    """The one tool that has to ask the real internet."""
    p = subprocess.run([sys.executable, TOOL, "whois", "example.com"], env=dict(os.environ, NETMEDIC_EVENTS="1"), stdout=subprocess.PIPE)
    if p.returncode:
        return {}
    lines = [json.loads(x) for x in p.stdout.decode().splitlines()]
    return {"whois": {"run": "whois example.com", "code": 0, "events": lines[:KEEP + 8] + [{"t": "line", "text": "…", "style": "dim"}] * (len(lines) > KEEP + 8)}}


def main():
    """Record every part at the same time, each in its own private network, and merge the results."""
    parts = ["Recorder." + n for n in dir(Recorder) if n.startswith("test_")]
    samples = json.load(open(OUT)) if os.path.exists(OUT) else {}
    with tempfile.TemporaryDirectory() as d:
        jobs = [subprocess.Popen([sys.executable, os.path.abspath(__file__), p], env=dict(os.environ, _PART="%s/%s.json" % (d, p))) for p in parts]
        samples.update(whois())
        if any([j.wait() for j in jobs]):
            sys.exit("a part failed; nothing was written")
        for p in parts:
            samples.update(json.load(open("%s/%s.json" % (d, p))))
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        f.write("{\n" + ",\n".join("%s: %s" % (json.dumps(k), json.dumps(samples[k], ensure_ascii=False, separators=(",", ":"))) for k in sorted(samples)) + "\n}\n")
    print("wrote %d samples, %d bytes" % (len(samples), os.path.getsize(OUT)))


if __name__ == "__main__":
    if "_PART" not in os.environ:
        main()
    else:
        enter(__file__, "-Urnmu")                      # its own host name too
        sh("hostname server1")
        ok = unittest.main(exit=False).result.wasSuccessful()
        with open(os.environ["_PART"], "w") as f:
            json.dump(SAMPLES, f)
        sys.exit(not ok)
