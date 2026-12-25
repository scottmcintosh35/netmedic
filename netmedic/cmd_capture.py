"""Packets: capture live traffic, and find the problems in a capture file."""
import ipaddress
import select
import socket
import struct
import time

from . import packet
from .cmd_link import pick_iface
from .core import UserError, human_bytes, ui

FILTER_HELP = "words joined by 'and': host IP, src IP, dst IP, net CIDR, port N, tcp/udp/icmp/arp/dns/dhcp, not WORD..."


def compile_filter(words):
    """A small tcpdump-like filter. Returns a function(packet) -> bool."""
    tests = []
    words = [w for w in " ".join(words).lower().split() if w != "and"]
    i = 0
    while i < len(words):
        negate = words[i] == "not"
        i += negate
        if i >= len(words):
            raise UserError("filter ends after 'not'")
        w = words[i]
        i += 1
        if w in ("tcp", "udp", "arp", "icmp", "lldp", "cdp", "stp", "ospf", "vrrp", "esp", "gre", "igmp"):
            names = ("ICMP", "ICMPv6") if w == "icmp" else (w.upper(),)
            t = lambda p, names=names: p["proto"] in names
        elif w in ("dns", "dhcp"):
            ports = (53,) if w == "dns" else (67, 68)
            t = lambda p, ports=ports: p.get("sport") in ports or p.get("dport") in ports
        elif w in ("syn", "rst", "fin"):
            t = lambda p, c=w[0].upper(): c in p.get("flags", "")
        elif w in ("host", "src", "dst", "net", "port", "vlan"):
            if i >= len(words):
                raise UserError("'%s' needs a value" % w)
            v = words[i]
            i += 1
            try:
                if w == "port" or w == "vlan":
                    v = int(v)
                elif w == "net":
                    v = ipaddress.ip_network(v, strict=False)
                else:
                    v = str(ipaddress.ip_address(v))
            except ValueError:
                raise UserError("bad value for '%s': %s" % (w, v))
            t = {"host": lambda p, v=v: v in (p["src"], p["dst"]), "src": lambda p, v=v: p["src"] == v,
                 "dst": lambda p, v=v: p["dst"] == v, "port": lambda p, v=v: v in (p.get("sport"), p.get("dport")),
                 "vlan": lambda p, v=v: v in p.get("vlans", ()), "net": lambda p, v=v: _in_net(p, v)}[w]
        else:
            raise UserError("unknown filter word %r. Use %s" % (w, FILTER_HELP))
        tests.append((t, negate))
    return lambda p: all(bool(t(p)) != negate for t, negate in tests)


def _in_net(p, net):
    for a in (p["src"], p["dst"]):
        try:
            if a and ipaddress.ip_address(a) in net:
                return True
        except ValueError:
            pass
    return False


def _summary(p):
    end = lambda ip, port: "%s:%s" % ("[%s]" % ip if ip and ":" in ip else ip, port) if port is not None else str(ip)
    vlan = " vlan %s" % ",".join(map(str, p["vlans"])) if p.get("vlans") else ""
    return "%-6s %s > %s%s %s" % (p["proto"], end(p["src"], p.get("sport")), end(p["dst"], p.get("dport")), vlan, p["info"])


def cmd_capture(args):
    iface = pick_iface(args.iface)
    keep = compile_filter(args.filter)
    out = {"iface": iface, "matched": 0, "kernel_drops": 0}
    analysis = Analysis()
    writer = None
    with packet.packet_socket(iface) as s:
        s.setsockopt(1, 8, 1 << 24)                    # SO_RCVBUF; the kernel caps it
        raw_ip = s.getsockname()[3] not in (1, 772)    # tunnels carry bare IP, with no Ethernet header
        link = packet.LINKTYPE_RAW if raw_ip else packet.LINKTYPE_ETHERNET
        loopback = s.getsockname()[3] == 772
        if not args.no_promisc and not raw_ip:
            s.setsockopt(packet.SOL_PACKET, 1, struct.pack("=IHH8s", socket.if_nametoindex(iface), 1, 0, b""))
        if args.write:
            try:
                writer = packet.PcapWriter(args.write, link, 65535)
            except OSError as e:
                raise UserError("cannot write %s: %s" % (args.write, e.strerror))
        ui.head("Capturing on %s%s; Ctrl-C to stop" % (iface, ", filter: " + " ".join(args.filter) if args.filter else ""))
        end = time.monotonic() + args.time if args.time else None
        try:
            written = 0
            while (not args.count or out["matched"] < args.count) and (not end or time.monotonic() < end):
                if not select.select([s], [], [], 0.5 if not end else max(0, min(0.5, end - time.monotonic())))[0]:
                    continue
                frame, addr = s.recvfrom(65535)
                if loopback and addr[2] == 4:          # loopback shows each packet twice
                    continue
                ts = time.time()
                p = packet.decode(frame, link)
                if not keep(p):
                    continue
                out["matched"] += 1
                analysis.add(ts, p)
                if writer:
                    writer.write(ts, frame, len(frame))
                    written += len(frame) + 16
                    if args.max_mb and written > args.max_mb * 1e6:
                        ui.item("info", "stopped: the file reached %d MB" % args.max_mb)
                        break
                if not args.quiet:
                    ui.line("%s.%03d %s" % (time.strftime("%H:%M:%S", time.localtime(ts)), int(ts % 1 * 1000), _summary(p)))
        except KeyboardInterrupt:
            pass
        finally:
            if writer:
                writer.close()
        out["kernel_drops"] = struct.unpack("=II", s.getsockopt(packet.SOL_PACKET, 6, 8))[1]
    if out["kernel_drops"]:
        ui.item("warn", "%d packets were missed because this host could not keep up; for busy links use tcpdump" % out["kernel_drops"])
    if args.write:
        out["file"] = args.write
        ui.item("ok", "%d packets saved to %s (opens in Wireshark)" % (out["matched"], args.write))
    out["analysis"] = analysis.report(brief=not args.quiet)
    return out, 0


class Analysis:
    """Streaming statistics and fault detection over decoded packets."""

    def __init__(self):
        self.n = self.bytes = 0
        self.first = self.last = None
        self.protos, self.talkers, self.flows, self.arp = {}, {}, {}, {}
        self.dns_open, self.dns_fail, self.dns_slow, self.dns_ok = {}, {}, [], 0
        self.icmp, self.dhcp, self.frags = {}, {}, 0

    def add(self, ts, p):
        self.n += 1
        self.bytes += p["len"]
        self.first = ts if self.first is None else min(self.first, ts)
        self.last = ts if self.last is None else max(self.last, ts)
        q = self.protos.setdefault(p["proto"], [0, 0])
        q[0] += 1
        q[1] += p["len"]
        if p["src"] and p["dst"]:
            key = tuple(sorted((p["src"], p["dst"])))
            t = self.talkers.setdefault(key, [0, 0])
            t[0] += 1
            t[1] += p["len"]
        self.frags += bool(p.get("fragment"))
        if p["proto"] == "TCP" and "flags" in p:
            self._tcp(ts, p)
        elif p["proto"] == "ARP" and p.get("arp_op") == 2:
            self.arp.setdefault(p["src"], set()).add(p["arp_mac"])
        elif p["proto"] in ("ICMP", "ICMPv6"):
            if (p["proto"], p.get("icmp_type")) in (("ICMP", 3), ("ICMP", 5), ("ICMP", 11), ("ICMPv6", 1), ("ICMPv6", 2), ("ICMPv6", 3)):
                k = (p["info"], p["src"])
                self.icmp[k] = self.icmp.get(k, 0) + 1
        if p.get("dns"):
            self._dns(ts, p)
        if p["info"].startswith("DHCP "):
            self.dhcp[p["info"][5:]] = self.dhcp.get(p["info"][5:], 0) + 1

    def _tcp(self, ts, p):
        a, b = (p["src"], p["sport"]), (p["dst"], p["dport"])
        flow = self.flows.setdefault(frozenset((a, b)), {
            "client": a, "server": b, "syn": None, "synack": None, "rtt": None, "syns": 0, "rst": 0, "retrans": 0,
            "zero_window": 0, "segments": 0, "next": {}, "bytes": 0, "data": False})
        f = p["flags"]
        if "S" in f and "A" not in f:
            flow["client"], flow["server"] = a, b
            flow["syns"] += 1
            flow["syn"] = ts if flow["syn"] is None else flow["syn"]
        elif "S" in f:
            if flow["syn"] is not None and flow["synack"] is None:
                flow["rtt"] = (ts - flow["syn"]) * 1000
            flow["synack"] = ts
        if "R" in f:
            flow["rst"] += 1
            flow["rst_from"] = a
        elif p["window"] == 0 and "S" not in f:
            flow["zero_window"] += 1
        size = p["payload"]
        if size:
            flow["segments"] += 1
            flow["bytes"] += size
            flow["data"] = True
            end = p["seq"] + size & 0xFFFFFFFF
            expected = flow["next"].get(a)
            if expected is not None and (expected - end & 0xFFFFFFFF) < 1 << 31 and size > 1:
                flow["retrans"] += 1               # every byte of this segment was seen before
            else:
                flow["next"][a] = end

    def _dns(self, ts, p):
        d = p["dns"]
        if not d["response"]:
            self.dns_open.setdefault((p["src"], p["sport"], d["id"], d["question"]), (ts, p["dst"]))
            return
        sent = self.dns_open.pop((p["dst"], p["dport"], d["id"], d["question"]), None)
        if d["status"] != "NOERROR":
            k = (d["status"], d["question"], p["src"])
            self.dns_fail[k] = self.dns_fail.get(k, 0) + 1
        else:
            self.dns_ok += 1
        if sent and ts - sent[0] > 0.5:
            self.dns_slow.append((d["question"], (ts - sent[0]) * 1000))

    def problems(self):
        out = []
        end = lambda e: "%s port %d" % e
        flows = list(self.flows.values())
        silent, refused = {}, {}
        for f in flows:
            if f["syn"] is None or f["synack"] is not None or f["data"]:
                continue
            if f["rst"] or self.last - f["syn"] >= 1:        # otherwise the capture ended too soon to tell
                (refused if f["rst"] else silent).setdefault(f["server"], []).append(f)
        for server, fs in silent.items():
            out.append(("bad", "%d connection attempts to %s got no answer (%d SYNs)" % (len(fs), end(server), sum(f["syns"] for f in fs)),
                        "Dropped by a firewall, host down, or the reply takes another path."))
        for server, fs in refused.items():
            out.append(("bad", "%d connection attempts to %s were refused (RST)" % (len(fs), end(server)), "Nothing listens there, or a firewall rejects it."))
        segs, retr = sum(f["segments"] for f in flows), sum(f["retrans"] for f in flows)
        lossy = [f for f in flows if f["retrans"] >= 3 and f["retrans"] >= 0.01 * f["segments"]]
        if lossy:          # judged per connection: one big healthy transfer must not hide a bad one
            worst = max(lossy, key=lambda f: f["retrans"] / f["segments"])
            rate = 100.0 * worst["retrans"] / worst["segments"]
            out.append(("bad" if rate > 3 else "warn", "packet loss: %d connections have retransmissions, worst %s to %s with %d of %d segments (%.1f%%)" % (
                len(lossy), end(worst["client"]), end(worst["server"]), worst["retrans"], worst["segments"], rate),
                "Find where it is lost: netmedic mtr %s" % worst["server"][0]))
        elif retr:
            out.append(("info", "%d of %d TCP data segments were retransmissions" % (retr, segs), None))
        zero = [f for f in flows if f["zero_window"]]
        if zero:
            out.append(("warn", "%d connections hit a zero window: the receiving program reads too slowly, not a network fault" % len(zero), None))
        reset = [f for f in flows if f["rst"] and f["data"]]
        if reset:
            out.append(("warn", "%d established connections were reset, for example by %s" % (len(reset), end(reset[0]["rst_from"])),
                        "An application crash, an idle timeout on a firewall, or an intrusion prevention system."))
        rtts = [f["rtt"] for f in flows if f["rtt"] is not None]
        if rtts and max(rtts) > 300:
            out.append(("warn", "slow TCP handshakes, up to %.0f ms" % max(rtts), None))
        for ip, macs in self.arp.items():
            if len(macs) > 1:
                out.append(("bad", "DUPLICATE IP or ARP spoofing: %s claimed by %s" % (ip, ", ".join(sorted(macs))), None))
        for (status, name, server), n in sorted(self.dns_fail.items(), key=lambda x: -x[1])[:5]:
            out.append(("warn", "DNS %s for %s from %s (%d times)" % (status, name, server, n), None))
        lost = {}
        for (_, _, _, name), (ts, server) in self.dns_open.items():
            if self.last - ts > 2:
                lost.setdefault(server, []).append(name)
        for server, names in lost.items():
            out.append(("bad", "%d DNS queries to %s were never answered, for example %s" % (len(names), server, names[0]), None))
        if self.dns_slow:
            out.append(("warn", "%d slow DNS answers, up to %.0f ms" % (len(self.dns_slow), max(m for _, m in self.dns_slow)), None))
        for (info, src), n in sorted(self.icmp.items(), key=lambda x: -x[1])[:6]:
            sev = "warn" if "fragmentation" in info or "too big" in info or "prohibited" in info or "TTL" in info else "info"
            out.append((sev, "ICMP %s from %s (%d times)" % (info, src, n), None))
        if self.dhcp.get("DISCOVER") and not self.dhcp.get("OFFER"):
            out.append(("bad", "DHCP requests with no offer: no server reachable on this VLAN", None))
        if self.dhcp.get("NAK"):
            out.append(("warn", "DHCP server rejected %d requests (NAK)" % self.dhcp["NAK"], None))
        order = {"bad": 0, "warn": 1, "info": 2}
        return sorted(out, key=lambda x: order[x[0]])

    def report(self, brief=False, top=10):
        took = (self.last - self.first) if self.n else 0
        problems = self.problems() if self.n else []
        ui.head("Summary")
        ui.line("  %d packets, %s in %.1f s" % (self.n, human_bytes(self.bytes), took))
        talkers = sorted(self.talkers.items(), key=lambda x: -x[1][1])[:top]
        if not brief:
            ui.table(["PROTOCOL", "PACKETS", "BYTES"], [[k, v[0], human_bytes(v[1])] for k, v in
                                                        sorted(self.protos.items(), key=lambda x: -x[1][1])])
            ui.head("Top conversations")
            ui.table(["BETWEEN", "AND", "PACKETS", "BYTES"], [[k[0], k[-1], v[0], human_bytes(v[1])] for k, v in talkers])
        ui.head("Problems found")
        for p in problems:
            ui.item(*p)
        if not problems:
            ui.item("ok", "none")
        return {"packets": self.n, "bytes": self.bytes, "seconds": took, "protocols": self.protos,
                "talkers": [{"a": k[0], "b": k[-1], "packets": v[0], "bytes": v[1]} for k, v in talkers],
                "tcp_connections": len(self.flows),
                "problems": [{"severity": s, "text": t, "fix": f} for s, t, f in problems]}


def cmd_pcap(args):
    keep = compile_filter(args.filter)
    a = Analysis()
    for ts, link, frame, original in packet.read_pcap(args.file):
        if link not in (1, 101, 113, 12, 14):
            raise UserError("unsupported link type %d in this capture" % link)
        p = packet.decode(frame, packet.LINKTYPE_RAW if link in (12, 14) else link)
        p["len"] = original
        if not keep(p):
            continue
        a.add(ts, p)
        if args.print:
            ui.line("%.6f %s" % (ts - a.first, _summary(p)))
    if not a.n:
        raise UserError("no matching packets in %s" % args.file)
    data = a.report(top=args.top)
    return data, int(any(p["severity"] == "bad" for p in data["problems"]))


def register(add):
    p = add("capture", "Packets", "capture and explain live traffic; writes Wireshark files (root)", cmd_capture)
    p.add_argument("filter", nargs="*", help=FILTER_HELP)
    p.add_argument("-i", "--iface")
    p.add_argument("-c", "--count", type=int)
    p.add_argument("-t", "--time", type=float, help="stop after this many seconds")
    p.add_argument("-w", "--write", metavar="FILE", help="save as pcap")
    p.add_argument("--max-mb", type=int, help="stop when the saved file reaches this size")
    p.add_argument("-q", "--quiet", action="store_true", help="statistics only")
    p.add_argument("--no-promisc", action="store_true", help="only traffic addressed to this host")
    p = add("pcap", "Packets", "find the faults in a capture file: loss, resets, blocked connections, DNS errors", cmd_pcap)
    p.add_argument("file")
    p.add_argument("filter", nargs="*", help=FILTER_HELP)
    p.add_argument("-p", "--print", action="store_true", help="list every packet too")
    p.add_argument("--top", type=int, default=10)
