#!/usr/bin/env python3
"""Tests that need no network: parsers, verdict logic, and fuzzing of everything that reads untrusted bytes."""
import ast
import glob
import io
import os
import random
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from netmedic import cli, cmd_app, cmd_capture, cmd_history, cmd_path, cmd_transport, core, dns, kernel, packet, probe, snmp  # noqa: E402

ETH = "ffffffffffff02000000000108"


def tcp_frame(flags, seq=1, size=0, src="0a000001", dst="0a000002", sport=1000, dport=80, win=500):
    ip = "4500%04x00004000400600 00%s%s".replace(" ", "") % (40 + size, src, dst)
    return bytes.fromhex(ETH + "00" + ip) + struct.pack("!HHIIHHHH", sport, dport, seq, 0, 0x5000 | flags, win, 0, 0) + b"x" * size


class Parsing(unittest.TestCase):
    def test_python_38_syntax(self):
        for path in glob.glob(ROOT + "/netmedic/*.py"):
            ast.parse(open(path, encoding="utf-8").read(), path, feature_version=(3, 8))

    def test_targets(self):
        for text, want in (("a:80", ("a", 80)), ("[::1]:22", ("::1", 22)), ("[::1]", ("::1", None)), ("fe80::1", ("fe80::1", None)), ("h", ("h", None))):
            self.assertEqual(probe.parse_target(text), want)
        for bad in ("a:0", "a:x", "a:70000", ":80", "[::1", "[::1]x"):
            self.assertRaises(core.UserError, probe.parse_target, bad)

    def test_ports(self):
        self.assertEqual(cmd_transport.parse_ports("22,80-82,80"), [22, 80, 81, 82])
        self.assertIn(443, cmd_transport.parse_ports("common"))
        for bad in ("", "0", "5-1", "70000", "a", "1-", "-5"):
            self.assertRaises(core.UserError, cmd_transport.parse_ports, bad)

    def test_rate(self):
        self.assertEqual([cmd_transport.parse_rate(x) for x in ("500k", "20M", "1G", "9")], [5e5, 2e7, 1e9, 9])
        for bad in ("0", "x", "5T", "1..2"):
            self.assertRaises(core.UserError, cmd_transport.parse_rate, bad)

    def test_terminal_escapes_are_neutralised(self):
        self.assertEqual(core.clean("a\x1b[31m\x9bb\n"), "a\\x1b[31m\\x9bb\\x0a")

    def test_filter(self):
        p = packet.decode(tcp_frame(2))
        for text, want in (("tcp", 1), ("udp", 0), ("not udp", 1), ("host 10.0.0.1 and port 80", 1), ("src 10.0.0.2", 0), ("net 10.0.0.0/8", 1),
                           ("syn", 1), ("not port 80", 0), ("port 81", 0), ("", 1)):
            self.assertEqual(cmd_capture.compile_filter([text])(p), bool(want), text)
        for bad in ("bogus", "port", "port x", "host nope", "not", "net 1/99"):
            self.assertRaises(core.UserError, cmd_capture.compile_filter, [bad])

    def test_firewall_rules(self):
        st = {"backends": {"nftables": {"text": "table inet f {\n\tchain input {\n\t\ttype filter hook input priority 0; policy drop;\n"
                                        "\t\ttcp dport 22 accept\n\t\ttcp dport 23 counter packets 7 bytes 1 drop\n\t}\n}"},
                           "iptables": {"text": "*filter\n:INPUT DROP [5:300]\n:OUTPUT ACCEPT [1:1]\n[9:99] -A INPUT -p tcp --dport 25 -j REJECT\n[1:1] -A INPUT -j ACCEPT\n"}}}
        got = [(d["where"], d["packets"]) for d in cmd_transport.dropping_rules(st)]
        self.assertEqual(got, [("inet f input", None), ("inet f input", 7), ("iptables filter INPUT", 5), ("iptables filter INPUT", 9)])

    def test_iptables_inside_nftables_is_listed_once(self):
        nft = ("table ip filter {\n\tchain FORWARD {\n\t\ttype filter hook forward priority filter; policy drop;\n\t}\n\tchain DOCKER {\n"
               "\t\tiifname != \"docker0\" oifname \"docker0\" counter packets 3 bytes 9 drop\n\t}\n}")
        ipt = "*filter\n:FORWARD DROP [4:200]\n:DOCKER - [0:0]\n[3:9] -A DOCKER ! -i docker0 -o docker0 -j DROP\n"
        st = {"backends": {"nftables": {"text": nft}, "iptables": {"text": ipt, "in_nftables": True}}}
        self.assertEqual([(d["where"], d["packets"]) for d in cmd_transport.dropping_rules(st)], [("ip filter DOCKER", 3), ("iptables filter FORWARD", 4)])
        st["backends"]["iptables"]["in_nftables"] = False          # legacy iptables is separate, so nothing may be hidden
        self.assertEqual(len(cmd_transport.dropping_rules(st)), 4)

    def test_bond(self):
        text = "Bonding Mode: IEEE 802.3ad\nMII Status: up\n\nSlave Interface: eth0\nMII Status: up\n\nSlave Interface: eth1\nMII Status: down\n"
        self.assertEqual(kernel.parse_bond(text), {"mode": "IEEE 802.3ad", "members": {"eth0": "up", "eth1": "down"}})

    def test_cdp(self):
        t = lambda k, v: struct.pack("!HH", k, 4 + len(v)) + v
        f = b"\0" * 14 + bytes.fromhex("aaaa0300000c2000") + b"\x02\xb4\0\0" + t(1, b"sw1.example") + t(3, b"Gi0/1") + t(6, b"cisco WS") + t(10, b"\0\x0a") + t(11, b"\1")
        self.assertEqual(packet.parse_cdp(f), {"protocol": "CDP", "system": "sw1.example", "port": "Gi0/1", "platform": "cisco WS", "native_vlan": 10, "duplex": "full"})

    def test_own_discover_is_valid(self):
        p = packet.decode(packet.dhcp_discover(b"\2\0\0\0\0\1", 0x1234))
        self.assertEqual((p["proto"], p["sport"], p["dport"], p["info"]), ("UDP", 68, 67, "DHCP DISCOVER"))
        frame = packet.dhcp_discover(b"\2\0\0\0\0\1", 1)
        self.assertEqual(probe.checksum(frame[14:34]), 0)
        self.assertEqual(probe.checksum(b"\0" * 4 + b"\xff" * 4 + struct.pack("!BBH", 0, 17, len(frame) - 34) + frame[34:]), 0)

    def test_dns_names(self):
        self.assertEqual(dns.encode_name("bücher.de"), b"\x10xn--bcher-kva\x02de\0".replace(b"\x10", b"\x0d"))
        self.assertEqual(dns.encode_name("."), b"\0")
        for bad in ("a..b", "x" * 64 + ".de", ".".join(["a" * 60] * 5)):
            self.assertRaises(core.UserError, dns.encode_name, bad)

    def test_snmp_encoding(self):
        self.assertEqual(snmp.ber_oid("1.3.6.1.4.1.8072").hex(), "06072b06010401bf08")
        self.assertEqual([snmp.ber_int(v).hex() for v in (0, 127, 128, -1)], ["020100", "02017f", "02020080", "0201ff"])
        self.assertEqual(snmp.oid_text(bytes.fromhex("2b06010401bf08")), "1.3.6.1.4.1.8072")

    def test_table_and_json(self):
        ui = core.UI()
        ui.stream = io.StringIO()
        ui.table(["A", "B"], [["x", None], [("yy", "bad"), 3]])
        self.assertEqual(ui.stream.getvalue(), "  A   B\n  x   -\n  yy  3\n")


class Captures(unittest.TestCase):
    def analyse(self, frames):
        a = cmd_capture.Analysis()
        for ts, f in frames:
            a.add(ts, packet.decode(f))
        return " | ".join(p[1] for p in a.problems())

    def test_faults(self):
        back = dict(src="0a000002", dst="0a000001", sport=80, dport=1000)
        self.assertIn("got no answer", self.analyse([(0, tcp_frame(2)), (1, tcp_frame(2)), (3, tcp_frame(2))]))
        self.assertIn("refused", self.analyse([(0, tcp_frame(2)), (0.1, tcp_frame(0x14, **back))]))
        self.assertIn("retransmissions", self.analyse([(i, tcp_frame(0x18, 1, 100)) for i in range(5)]))
        self.assertIn("zero window", self.analyse([(0, tcp_frame(0x10, win=0))]))
        self.assertEqual(self.analyse([(0, tcp_frame(2)), (0.1, tcp_frame(0x12, **back)), (0.2, tcp_frame(0x18, 2, 50)), (0.3, tcp_frame(0x18, 52, 50))]), "")
        arp = lambda m: bytes.fromhex("ffffffffffff" + m + "0806000108000604" + "0002" + m + "0a000001" + "0" * 12 + "0a000009")
        self.assertIn("DUPLICATE IP", self.analyse([(0, arp("020000000001")), (1, arp("020000000002"))]))

    def test_sequence_wraparound_is_not_loss(self):
        self.assertEqual(self.analyse([(0, tcp_frame(0x18, 0xFFFFFFF0, 32)), (1, tcp_frame(0x18, 16, 32))]), "")

    def test_files(self):
        with tempfile.TemporaryDirectory() as d:
            w = packet.PcapWriter(d + "/a.pcap", 1, 65535)
            w.write(12.5, tcp_frame(2), 54)
            w.close()
            (ts, link, frame, n), = packet.read_pcap(d + "/a.pcap")
            self.assertEqual((ts, link, frame, n), (12.5, 1, tcp_frame(2), 54))
            f = tcp_frame(2) + b"\0\0"
            block = lambda kind, body: struct.pack("<II", kind, len(body) + 12) + body + struct.pack("<I", len(body) + 12)
            ng = block(0x0A0D0D0A, struct.pack("<IHHq", 0x1A2B3C4D, 1, 0, -1)) + block(1, struct.pack("<HHI", 1, 0, 0) + struct.pack("<HHB3xHH", 9, 1, 9, 0, 0))
            ng += block(5, b"\0" * 12) + block(6, struct.pack("<IIIII", 0, 5, 0, 54, 54) + f)
            open(d + "/b.pcapng", "wb").write(ng)
            (ts, link, frame, n), = packet.read_pcap(d + "/b.pcapng")
            self.assertEqual((round(ts, 3), frame), (21.475, tcp_frame(2)))
            open(d + "/bad", "wb").write(b"hello world")
            self.assertRaises(core.UserError, lambda: list(packet.read_pcap(d + "/bad")))


class Verdicts(unittest.TestCase):
    def hop(self, ttl, loss, addr="x"):
        return {"ttl": ttl, "addr": addr, "loss_percent": loss}

    def test_mtr(self):
        v = lambda *h: cmd_path.mtr_verdict([self.hop(i + 1, *x) for i, x in enumerate(h)], 1, 10)
        self.assertEqual(v((0,), (80,), (0,))[1], "ok")
        self.assertIn("hop 2", v((0,), (80,), (0,))[0])
        self.assertIn("starts at hop 2", v((0,), (20,), (100, None), (20,))[0])
        self.assertIn("starts at hop 3", v((0,), (0,), (20,))[0])

    def test_voice_score(self):
        s = probe.PingStats("x")
        s.sent, s.rtts = 10, [10.0] * 10
        self.assertGreater(s.mos, 4.3)
        s.sent = 20
        self.assertLess(s.mos, 2)
        s.rtts = []
        self.assertEqual((s.mos, s.loss), (1.0, 100.0))

    def test_tcp_counters(self):
        self.assertEqual(cmd_transport.tcp_problems({"Tcp.OutSegs": 5000, "Tcp.RetransSegs": 10}, "x"), [])
        self.assertEqual(cmd_transport.tcp_problems({"Tcp.OutSegs": 5000, "Tcp.RetransSegs": 500}, "x")[0][0], "bad")

    def test_redaction(self):
        r = cmd_history.Redactor()
        out = r("mac 02:11:22:33:44:55 ip 93.184.216.34 again 93.184.216.34, lan 192.168.1.5/24 v6 2a00:1450:4001::200e fe80::1 time 10:11:12 community: s3cret v1.2.3")
        self.assertEqual(out, "mac MAC-1 ip PUBLIC-IP-1 again PUBLIC-IP-1, lan 192.168.1.5/24 v6 PUBLIC-IP-2 fe80::1 time 10:11:12 community: [removed] v1.2.3")

    def test_diff(self):
        a = {"version": 1, "root": True, "interface": {"eth0": {"mtu": 1500}}, "route": {"default": "a"}, "address": {"x": "present"}}
        b = {"version": 1, "root": True, "interface": {"eth0": {"mtu": 1400}}, "route": {}, "address": {"x": "present", "y": "present"}}
        self.assertEqual([(c["item"], c["change"]) for c in cmd_history.compare(a, b)], [("eth0 mtu", "changed"), ("default", "removed"), ("y", "added")])


class Fuzz(unittest.TestCase):
    """Whatever arrives from the network, a parser may reject it but must never crash or hang."""

    def test_parsers(self):
        rng = random.Random(7)
        lldp = bytes.fromhex("0180c200000e02000000aa0188cc0207040200000000aa010404054769310602007800 00".replace(" ", ""))
        _, q = dns.build("www.example.com", 1)
        seeds = [tcp_frame(2, 1, 40), packet.dhcp_discover(b"\2" * 6, 1), lldp, b"\0" * 12 + b"\x86\xdd\x60" + b"\0" * 60, b"\0" * 12 + b"\x01\x00" + bytes.fromhex("aaaa0300000c2000") + b"\1" * 40]
        for _ in range(20000):
            f = bytearray(rng.choice(seeds))
            for _ in range(rng.randrange(6)):
                f[rng.randrange(len(f))] = rng.randrange(256)
            f = bytes(f[:rng.randrange(len(f) + 1)])
            for link in (1, 101, 113):
                cmd_capture._summary(packet.decode(f, link))
            for parse in (packet.parse_lldp, packet.parse_cdp):
                try:
                    parse(f)
                except struct.error:
                    self.assertLess(len(f), 14)
            packet.parse_dhcp(f[42:])
            m = bytearray(q + bytes.fromhex("c00c000100010000003c00045db8d822"))
            m[7] = 1
            for _ in range(rng.randrange(5)):
                m[rng.randrange(len(m))] = rng.randrange(256)
            try:
                dns.parse(bytes(m[:rng.randrange(len(m) + 1)]))
            except dns.DnsError:
                pass


class CommandLine(unittest.TestCase):
    def run_tool(self, *args):
        p = subprocess.run([sys.executable, "-m", "netmedic"] + list(args), cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)
        return p.returncode, p.stdout.decode(), p.stderr.decode()

    def test_help_of_every_command(self):
        _, commands = cli.build_parser()
        for name, c in commands.items():
            self.assertIn(name, c["parser"].format_help())
        code, out, _ = self.run_tool()
        self.assertEqual(code, 0)
        for name in commands:
            self.assertIn(name, out)

    def test_errors_are_one_line(self):
        for args in (["subnet", "nonsense"], ["arp", "x"], ["port", "localhost", "99999"], ["ping", "no.such.host.invalid"], ["pcap", "/nonexistent"], ["pcap", "/etc/passwd"],
                     ["links", "nope0"], ["cheat", "nope"], ["snmp", "127.0.0.1", "bad"], ["diff", "nope"], ["route", "::zz"], ["sweep", "10.0.0.0/8"]):
            code, out, err = self.run_tool(*args)
            self.assertEqual((code, err.count("\n")), (2, 1), (args, err))
            self.assertNotIn("Traceback", err)

    def test_subnet(self):
        code, out, _ = self.run_tool("subnet", "192.168.1.77/26", "--contains", "192.168.1.130", "--json")
        self.assertEqual(code, 1)
        for want in ('"192.168.1.64/26"', '"192.168.1.126"', '"usable": 62', '"0.0.0.63"'):
            self.assertIn(want, out)
        self.assertIn("10.0.0.0/23", self.run_tool("subnet", "10.0.0.0/24", "10.0.1.0/24")[1])
        self.assertIn('"usable": 2', self.run_tool("subnet", "10.0.0.0/31", "--json")[1])

    def test_completion_is_valid_bash(self):
        code, out, _ = self.run_tool("completion")
        p = subprocess.run(["bash", "-c", out + "\nCOMP_WORDS=(netmedic do); COMP_CWORD=1; _netmedic; echo ${COMPREPLY[@]}; "
                            "COMP_WORDS=(netmedic ping --cou); COMP_CWORD=2; _netmedic; echo ${COMPREPLY[@]}"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(p.stdout.decode().split(), ["doctor", "--count"])

    def test_menu(self):
        import pty
        pid, fd = pty.fork()
        if pid == 0:
            os.chdir(ROOT)
            os.execv(sys.executable, [sys.executable, "-m", "netmedic"])
        os.write(fd, b"99\nsubnet 10.0.0.0/30\nbogus\n'\nq\n")
        out = b""
        try:
            while True:
                out += os.read(fd, 65536)
        except OSError:
            pass
        self.assertEqual(os.waitpid(pid, 0)[1], 0, out.decode())
        self.assertIn(b"What is the problem?".lower(), out.lower())
        self.assertIn(b"10.0.0.3", out)

    def test_closed_pipe(self):
        p = subprocess.run("%s -m netmedic cheat | head -1" % sys.executable, shell=True, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(p.stderr, b"")

    @unittest.skipIf(kernel.blocked(), "this environment does not let programs read the network settings: %s" % kernel.blocked())
    def test_kernel_reads(self):
        self.assertTrue(any(l["loopback"] for l in kernel.links()))
        self.assertEqual(kernel.route_get("127.0.0.1")["iface"], "lo")


class Modules(unittest.TestCase):
    def test_no_name_is_used_for_two_things(self):
        """A constant that replaces an imported name, or a second function of the same name, changes other code without an error."""
        for path in glob.glob(os.path.join(ROOT, "netmedic", "*.py")):
            seen = {}
            with open(path, encoding="utf-8") as f:
                for node in ast.parse(f.read()).body:
                    names = [(a.asname or a.name).split(".")[0] for a in node.names] if isinstance(node, (ast.Import, ast.ImportFrom)) else [node.name] if isinstance(node, (ast.FunctionDef, ast.ClassDef)) \
                        else [n.id for t in node.targets for n in ast.walk(t) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)] if isinstance(node, ast.Assign) else []
                    for name in names:
                        kind = "import" if isinstance(node, (ast.Import, ast.ImportFrom)) else type(node).__name__
                        self.assertTrue(name not in seen or seen[name] == kind == "import", "%s defines %s twice, line %d" % (os.path.basename(path), name, node.lineno))
                        seen[name] = kind


if __name__ == "__main__":
    unittest.main()
