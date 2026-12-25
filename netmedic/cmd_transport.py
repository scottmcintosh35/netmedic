"""Transport layer: port, sockets, tcp, firewall, listen, perf."""
import json
import re
import socket
import struct
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import kernel, probe
from .cmd_path import _family, _from
from .core import UserError, human_bits, human_bytes, is_root, ms, run, ui

COMMON = "21-23,25,53,80,88,110,111,123,135,139,143,161,179,389,443,445,465,514,587,636,993,995,1433,1521,1723," \
         "1883,2049,2375,3000,3128,3260,3306,3389,5000,5060,5201,5432,5672,5900,5985,6379,6443,8000,8080,8443," \
         "8883,9000,9090,9092,9100,9200,10050,10250,11211,27017"
MEANING = {"open": ("ok", "a service is listening"),
           "closed": ("bad", "the host refused it (RST): host and path work, but no service listens on this port"),
           "filtered": ("bad", "no answer: a firewall drops it, or the host is down"),
           "unreachable": ("bad", "an error came back"),
           "open|filtered": ("warn", "silence, which for UDP is normal: open, or dropped by a firewall")}


def parse_ports(text):
    if text == "common":
        text = COMMON
    out = []
    for part in text.split(","):
        m = re.match(r"^(\d{1,5})(?:-(\d{1,5}))?$", part)
        lo, hi = m.groups() if m else (0, 0)
        if not 0 < int(lo) <= int(hi or lo) < 65536:
            raise UserError("bad port list %r; use 22,80,8000-8010 or 'common'" % text)
        out += range(int(lo), int(hi or lo) + 1)
    return list(dict.fromkeys(out))


def service(port, proto="tcp"):
    try:
        return socket.getservbyport(port, proto)
    except OSError:
        return None


def cmd_port(args):
    host, port = probe.parse_target(args.target)
    if args.ports and port:
        raise UserError("give the port once, either as host:port or as a second argument")
    ports = parse_ports(args.ports) if args.ports else [port] if port else parse_ports("common")
    ip = probe.lookup(host, args.family)
    proto = "udp" if args.udp else "tcp"
    ui.head("%s ports on %s (%s)" % (proto.upper(), host, ip))

    def one(p):
        if args.udp:
            return probe.udp_check(ip, p, args.timeout, args.iface, args.source)
        return probe.tcp_check(ip, p, args.timeout, args.iface, args.source, args.banner or len(ports) == 1)
    with ThreadPoolExecutor(min(args.parallel, len(ports))) as pool:
        results = list(pool.map(one, ports))
    for r in results:
        r["service"] = service(r["port"], proto)
    if len(results) == 1:
        r = results[0]
        sev, text = MEANING[r["state"]]
        ui.item(sev, "%s/%d %s%s: %s" % (proto, r["port"], r["state"].upper(),
                                         " in %.1f ms" % r["ms"] if r["ms"] else "", r["detail"] or text))
        if r["banner"]:
            ui.line("      banner: " + r["banner"], "dim")
        return r, 0 if r["state"] == "open" else 1
    shown = [r for r in results if r["state"] == "open" or args.all or len(results) <= 20]
    ui.table(["PORT", "STATE", "SERVICE", "TIME", "BANNER" if args.banner else "DETAIL"],
             [[r["port"], (r["state"], MEANING[r["state"]][0]), r["service"], ms(r["ms"]),
               r["banner"] if args.banner else r["detail"]] for r in shown])
    counts = {}
    for r in results:
        counts[r["state"]] = counts.get(r["state"], 0) + 1
    ui.item("info", ", ".join("%d %s" % (n, s) for s, n in sorted(counts.items())))
    return {"host": host, "ip": ip, "proto": proto, "results": results}, 0 if counts.get("open") else 1


def cmd_sockets(args):
    owners = kernel.socket_owners()
    socks = kernel.tcp_sockets() + kernel.udp_sockets()
    for s in socks:
        s["process"] = owners.get(s["inode"])
    if args.port:
        socks = [s for s in socks if args.port in (s["lport"], s["rport"])]
    listening = [s for s in socks if s["state"] in ("LISTEN", "UNCONN")]
    active = [s for s in socks if s["state"] not in ("LISTEN", "UNCONN")]
    addr = lambda ip, port: ("[%s]:%d" if ":" in ip else "%s:%d") % (ip, port)
    if not args.established:
        ui.head("Listening")
        ui.table(["PROTO", "ADDRESS", "SERVICE", "EXPOSED TO", "PROCESS"],
                 [[s["proto"], addr(s["local"], s["lport"]), service(s["lport"], s["proto"]),
                   "this host only" if s["local"].startswith("127.") or s["local"] == "::1"
                   else "every network" if s["local"] in ("0.0.0.0", "::") else "this address", s["process"]]
                  for s in sorted(listening, key=lambda s: (s["proto"], s["lport"], s["local"]))])
    if not args.listening:
        ui.head("Connections")
        active.sort(key=lambda s: -(s.get("retrans") or 0))
        ui.table(["PROTO", "STATE", "LOCAL", "REMOTE", "RTT", "RETRANS", "SENDQ", "RECVQ", "PROCESS"],
                 [[s["proto"], s["state"], addr(s["local"], s["lport"]), addr(s["remote"], s["rport"]),
                   ms(s.get("rtt_ms")), (s.get("retrans"), "warn" if s.get("retrans") else None),
                   s["sendq"], s["recvq"], s["process"]] for s in active if s["state"] != "TIME_WAIT"][:args.limit])
        states = {}
        for s in active:
            states[s["state"]] = states.get(s["state"], 0) + 1
        ui.item("info", ", ".join("%d %s" % (n, k) for k, n in sorted(states.items(), key=lambda x: -x[1])) or "no connections")
        for sev, text, fix in socket_problems(active):
            ui.item(sev, text, fix)
    if not is_root() and any(not s["process"] for s in listening):
        ui.item("info", "run as root to see which processes own the remaining sockets")
    return socks, 0


def socket_problems(socks):
    out = []
    by_state = {}
    for s in socks:
        by_state.setdefault(s["state"], []).append(s)
    n = len(by_state.get("CLOSE_WAIT", []))
    if n > 50:
        out.append(("warn", "%d sockets in CLOSE_WAIT: a local program is not closing its connections" % n,
                    "The process holding them has a socket leak; restarting it clears them."))
    n = len(by_state.get("SYN_SENT", []))
    if n > 10:
        out.append(("warn", "%d outgoing connections get no answer (SYN_SENT)" % n,
                    "Their destination is down or firewalled: netmedic sockets -e"))
    n = len(by_state.get("SYN_RECV", [])) + len(by_state.get("NEW_SYN_RECV", []))
    if n > 100:
        out.append(("warn", "%d half-open incoming connections: SYN flood, or replies are not getting out" % n, None))
    lo, hi = (int(x) for x in (kernel.sysctl("net.ipv4.ip_local_port_range") or "32768 60999").split())
    dests = {}
    for s in socks:
        if lo <= s["lport"] <= hi:
            key = (s["remote"], s["rport"])
            dests[key] = dests.get(key, 0) + 1
    if dests:
        (ip, port), n = max(dests.items(), key=lambda x: x[1])
        if n > 0.8 * (hi - lo):
            out.append(("bad", "%d of %d local ports are used up towards %s:%d" % (n, hi - lo, ip, port),
                        "New connections will fail. Reuse connections (keep-alive/pooling) or widen net.ipv4.ip_local_port_range."))
    return out


SYSCTLS = ["net.ipv4.tcp_congestion_control", "net.core.default_qdisc", "net.ipv4.tcp_rmem", "net.ipv4.tcp_wmem",
           "net.core.rmem_max", "net.core.wmem_max", "net.core.somaxconn", "net.ipv4.tcp_max_syn_backlog",
           "net.core.netdev_max_backlog", "net.ipv4.ip_local_port_range", "net.ipv4.tcp_mtu_probing",
           "net.ipv4.tcp_sack", "net.ipv4.tcp_window_scaling", "net.ipv4.tcp_timestamps", "net.ipv4.tcp_ecn",
           "net.ipv4.ip_forward", "net.ipv4.conf.all.rp_filter", "net.ipv6.conf.all.disable_ipv6",
           "net.ipv6.conf.all.forwarding"]


def tcp_problems(c, period):
    """Judge a set of protocol counters: [(severity, text, fix)]. period describes where they come from."""
    out = []
    segs, retr = c.get("Tcp.OutSegs", 0), c.get("Tcp.RetransSegs", 0)
    if segs > 1000:
        pct = 100.0 * retr / segs
        if pct >= 1:
            out.append(("bad" if pct >= 5 else "warn", "%.1f%% of TCP segments were retransmitted %s" % (pct, period),
                        "Packets are being lost. Find where with: netmedic mtr <destination>"))
    if c.get("TcpExt.ListenOverflows", 0):
        out.append(("warn", "%d incoming connections dropped %s because an application accepted them too slowly"
                    % (c["TcpExt.ListenOverflows"], period), "Raise its listen backlog and net.core.somaxconn, or fix the slow service."))
    if c.get("TcpExt.TCPMemoryPressures", 0):
        out.append(("warn", "TCP ran short of memory %d times %s" % (c["TcpExt.TCPMemoryPressures"], period), "See net.ipv4.tcp_mem."))
    if c.get("Udp.RcvbufErrors", 0) > 100:
        out.append(("warn", "%d UDP datagrams dropped %s because a program read them too slowly"
                    % (c["Udp.RcvbufErrors"], period), "Raise net.core.rmem_max and the application's receive buffer."))
    if c.get("Udp.InErrors", 0) and c.get("Udp.InCsumErrors", 0) > 100:
        out.append(("warn", "%d UDP checksum errors %s: corrupted packets" % (c["Udp.InCsumErrors"], period), None))
    if c.get("Tcp.InCsumErrors", 0) > 100:
        out.append(("warn", "%d TCP checksum errors %s: bad cable, NIC or memory on the path" % (c["Tcp.InCsumErrors"], period), None))
    if c.get("TcpExt.TCPReqQFullDrop", 0):
        out.append(("warn", "SYN queue overflowed %d times %s" % (c["TcpExt.TCPReqQFullDrop"], period), "Raise net.ipv4.tcp_max_syn_backlog."))
    return out


def cmd_tcp(args):
    before = kernel.proto_counters()
    if args.time:
        ui.line("Measuring for %g s..." % args.time, "dim")
        time.sleep(args.time)
    after = kernel.proto_counters()
    now = {k: v - before.get(k, 0) for k, v in after.items()}
    keys = ["Tcp.ActiveOpens", "Tcp.PassiveOpens", "Tcp.AttemptFails", "Tcp.EstabResets", "Tcp.InSegs", "Tcp.OutSegs",
            "Tcp.RetransSegs", "TcpExt.TCPTimeouts", "TcpExt.TCPLostRetransmit", "TcpExt.TCPSynRetrans",
            "TcpExt.ListenOverflows", "TcpExt.ListenDrops", "TcpExt.TCPZeroWindowDrop", "TcpExt.TCPAbortOnMemory",
            "Tcp.InErrs", "Tcp.InCsumErrors", "Tcp.OutRsts", "Udp.InDatagrams", "Udp.OutDatagrams", "Udp.NoPorts",
            "Udp.InErrors", "Udp.RcvbufErrors", "Udp.SndbufErrors", "Ip.InDiscards", "Ip.OutDiscards", "Ip.OutNoRoutes",
            "Ip.FragFails", "Ip.ReasmFails"]
    keys = [k for k in keys if k in after]
    ui.head("Protocol counters")
    ui.table(["COUNTER", "SINCE BOOT", "LAST %g S" % args.time],
             [[k, after[k], (now[k], "warn" if now[k] and re.search("Retrans|Drop|Overflow|Err|Fail|Timeouts|Discard", k) else None)]
              for k in keys])
    tuning = {k: re.sub(r"\s+", " ", v) for k, v in ((k, kernel.sysctl(k)) for k in SYSCTLS) if v}
    ui.head("Kernel settings")
    ui.pairs(list(tuning.items()))
    ui.head("Findings")
    problems = tcp_problems(after, "since boot") + socket_problems(kernel.tcp_sockets())
    if args.time:
        problems += tcp_problems(now, "in the last %g s" % args.time)
    for p in problems:
        ui.item(*p)
    if not problems:
        ui.item("ok", "TCP and UDP counters look healthy")
    return {"since_boot": {k: after[k] for k in keys}, "interval": {k: now[k] for k in keys}, "sysctl": tuning,
            "problems": [{"severity": s, "text": t, "fix": f} for s, t, f in problems]}, int(any(p[0] == "bad" for p in problems))


# --- firewall ------------------------------------------------------------------------------

def firewall_state():
    """What is filtering here. Rules are only readable by root."""
    out = {"readable": is_root(), "backends": {}, "conntrack": kernel.conntrack()}
    for name, cmd in (("nftables", ["nft", "list", "ruleset"]), ("iptables", ["iptables-save", "-c"]),
                      ("ip6tables", ["ip6tables-save", "-c"])):
        code, text, _ = run(cmd)
        if code == 0:
            rules = [l for l in text.splitlines() if l.startswith(("-A", "[")) or name == "nftables" and
                     re.search(r"\b(accept|drop|reject|jump|goto|masquerade|[ds]nat|log|return)\b", l) and "policy" not in l]
            out["backends"][name] = {"rules": len(rules), "text": text}
            if name != "nftables" and "nftables" in out["backends"]:
                # Modern iptables keeps its rules inside nftables, so they were already listed there.
                out["backends"][name]["in_nftables"] = "nf_tables" in run([name, "-V"])[1]
    for name, cmd in (("ufw", ["ufw", "status", "verbose"]), ("firewalld", ["firewall-cmd", "--list-all"])):
        code, text, _ = run(cmd)
        if code == 0:
            out["backends"][name] = {"rules": None, "text": text}
    return out


def dropping_rules(state):
    """Rules and default policies that block traffic, with their hit counters when available."""
    out = []
    shared = {n for n in ("iptables", "ip6tables") if state["backends"].get(n, {}).get("in_nftables")}
    nft = state["backends"].get("nftables")
    if nft:
        table = chain = ""
        for l in nft["text"].splitlines():
            t = l.strip()
            if t.startswith("table "):
                table = t[6:].rstrip(" {")
            elif t.startswith("chain "):
                chain = t[6:].rstrip(" {")
            m = re.search(r"policy (drop|reject)", t)
            hits = re.search(r"packets (\d+)", t)
            if m and {"ip": "iptables", "ip6": "ip6tables"}.get(table.split()[0]) in shared and chain.isupper():
                continue          # taken from iptables-save below, which also knows the hit count
            if m:
                out.append({"where": "%s %s" % (table, chain), "rule": "default policy " + m.group(1), "packets": None})
            elif re.search(r"\b(drop|reject)\b", t) and not t.startswith(("table", "chain", "#")):
                out.append({"where": "%s %s" % (table, chain), "rule": t, "packets": int(hits.group(1)) if hits else None})
    for name in ("iptables", "ip6tables"):
        table = ""
        for l in state["backends"].get(name, {}).get("text", "").splitlines():
            if l.startswith("*"):
                table = l[1:]
            m = re.match(r":(\S+) DROP \[(\d+):", l)
            if m:
                out.append({"where": "%s %s %s" % (name, table, m.group(1)), "rule": "default policy DROP", "packets": int(m.group(2))})
            m = re.match(r"\[(\d+):\d+\] (-A (\S+) .*-j (?:DROP|REJECT).*)", l)
            if m and name not in shared:
                out.append({"where": "%s %s %s" % (name, table, m.group(3)), "rule": m.group(2), "packets": int(m.group(1))})
    return out


def cmd_firewall(args):
    st = firewall_state()
    ui.head("Firewall")
    if not st["readable"]:
        ui.item("warn", "firewall rules are only visible to root; re-run with sudo")
    if not st["backends"] and st["readable"]:
        ui.item("info", "no nft, iptables, ufw or firewalld program found, so rules (if any) cannot be listed")
    for name, b in st["backends"].items():
        ui.item("info", "%s: %s" % (name, "%d rules%s" % (b["rules"], ", stored in nftables" if b.get("in_nftables") else "") if b["rules"] is not None else b["text"].strip().splitlines()[0]))
    drops = dropping_rules(st)
    st["drops"] = drops
    if drops:
        # Never-hit rules cannot be the reason for a problem. A rule without a counter might be.
        idle = [d for d in drops if d["packets"] == 0 and not args.all]
        shown = sorted((d for d in drops if d not in idle), key=lambda d: -(d["packets"] or 0))
        if shown:
            ui.head("What blocks traffic (most hits first; - means the rule has no counter)")
            ui.table(["PACKETS", "WHERE", "RULE"], [[(d["packets"], "warn" if d["packets"] else None), d["where"], d["rule"]] for d in shown])
        else:
            ui.item("ok", "nothing has been blocked since the counters were last reset")
        if idle:
            ui.item("info", "%d blocking rules and policies have never matched a packet; list them with -a" % len(idle))
    elif st["backends"]:
        ui.item("ok", "no rule or policy drops traffic")
    if st["conntrack"]:
        n, limit = st["conntrack"]
        ui.item("bad" if n > 0.9 * limit else "warn" if n > 0.7 * limit else "ok",
                "connection tracking: %d of %d entries" % (n, limit),
                "When it is full, new connections are dropped: raise net.netfilter.nf_conntrack_max" if n > 0.7 * limit else None)
    if args.rules:
        for name, b in st["backends"].items():
            ui.head(name)
            for l in b["text"].splitlines():
                ui.line("  " + l.replace("\t", "    "))
    return st, 0


# --- listen --------------------------------------------------------------------------------

def _bind_any(port, kind, address=None):
    """Listen on IPv4 and IPv6 together when the host has both."""
    if address:
        fam = probe.family_of(address)
    else:
        fam, address = (socket.AF_INET6, "::") if socket.has_ipv6 else (socket.AF_INET, "0.0.0.0")
    for fam, address in ((fam, address), (socket.AF_INET, "0.0.0.0")):
        try:
            s = socket.socket(fam, kind)
        except OSError:
            continue
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if fam == socket.AF_INET6 and address == "::":
                s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
            s.bind((address, port))
            return s
        except OSError as e:
            s.close()
            if e.errno == 98:
                raise UserError("port %d is already in use: netmedic sockets -p %d" % (port, port))
            if e.errno == 13:
                raise UserError("ports below 1024 need root")
            err = e
    raise UserError("cannot listen on port %d: %s" % (port, err.strerror))


def cmd_listen(args):
    """A throwaway service, to prove whether packets get through a firewall to this host."""
    kind = socket.SOCK_DGRAM if args.udp else socket.SOCK_STREAM
    proto = "udp" if args.udp else "tcp"
    log = []
    with _bind_any(args.port, kind, args.address) as s:
        v6 = s.family == socket.AF_INET6
        pktinfo = 50 if v6 else 8              # IPV6_PKTINFO, IP_PKTINFO
        if args.udp:
            s.setsockopt(socket.IPPROTO_IPV6 if v6 else socket.IPPROTO_IP, 49 if v6 else 8, 1)
        else:
            s.listen(16)
        ui.head("Listening on %s/%d. From the other side run:  netmedic port <this host>:%d%s"
                % (proto, args.port, args.port, " --udp" if args.udp else ""))
        s.settimeout(args.time or None)
        end = time.monotonic() + args.time if args.time else None
        try:
            while not args.count or len(log) < args.count:
                if end:
                    s.settimeout(max(0.01, end - time.monotonic()))
                if args.udp:
                    # Answer from the address the client used, which matters on hosts with several.
                    _, info, _, addr = s.recvmsg(65535, 256)
                    reply = [(level, kind, c if v6 else c[:8] + b"\0" * 4) for level, kind, c in info if kind == pktinfo]
                    s.sendmsg([b"netmedic ok\n"], reply, 0, addr)
                else:
                    c, addr = s.accept()
                    with c:
                        c.settimeout(1)
                        try:
                            c.sendall(b"netmedic ok\n")
                        except OSError:
                            pass
                src = addr[0][7:] if addr[0].startswith("::ffff:") else addr[0]
                log.append({"time": time.strftime("%H:%M:%S"), "from": src, "port": addr[1]})
                ui.item("ok", "%s  %s from %s port %d" % (log[-1]["time"], proto, src, addr[1]))
        except (socket.timeout, KeyboardInterrupt):
            pass
    if not log:
        ui.item("bad", "nothing arrived: something between the client and this host drops %s/%d" % (proto, args.port))
    return log, 0 if log else 1


# --- perf ----------------------------------------------------------------------------------

PERF_PORT = 5202
MAGIC = b"NMPERF1 "


def _read_line(s, limit=512):
    data = b""
    while not data.endswith(b"\n"):
        c = s.recv(1)
        if not c or len(data) > limit:
            raise UserError("the other side is not a netmedic perf server")
        data += c
    return data


def _pump_out(s, seconds, counter, chunk=b"\0" * 262144):
    end = time.monotonic() + seconds
    s.settimeout(5)
    while time.monotonic() < end:
        try:
            counter[0] += s.send(chunk)
        except socket.timeout:
            break
    try:
        s.shutdown(socket.SHUT_WR)
    except OSError:
        pass


def _pump_in(s, limit):
    buf = bytearray(1 << 18)
    total, start, last = 0, None, None
    s.settimeout(5)
    end = time.monotonic() + limit
    while time.monotonic() < end:
        try:
            n = s.recv_into(buf)
        except (socket.timeout, OSError):
            break
        if not n:
            break
        last = time.monotonic()
        start = start or last
        total += n
    return total, (last - start) if total and last > start else 0.0


def _serve_one(c, udp_port):
    c.settimeout(5)
    line = _read_line(c)
    if not line.startswith(MAGIC):
        return None
    try:
        job = json.loads(line[len(MAGIC):].decode())
        seconds = min(60.0, max(0.1, float(job["seconds"])))
        mode = job["mode"]
    except (ValueError, KeyError, TypeError):
        return None
    if mode == "up":
        total, took = _pump_in(c, seconds + 10)
        c.sendall(json.dumps({"bytes": total, "seconds": took}).encode() + b"\n")
    elif mode == "down":
        total = [0]
        _pump_out(c, seconds, total)
    elif mode == "udp":
        with socket.socket(c.family, socket.SOCK_DGRAM) as u:
            u.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            u.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 22)
            u.bind((c.getsockname()[0], udp_port))
            c.sendall(b"READY\n")
            seen, total, jitter, last_transit, late, highest = 0, 0, 0.0, None, 0, -1
            end = time.monotonic() + seconds + 3
            while time.monotonic() < end:
                u.settimeout(max(0.05, min(2.0, end - time.monotonic())))
                try:
                    data = u.recv(65535)
                except socket.timeout:
                    break
                if len(data) < 16:
                    continue
                seq, sent = struct.unpack_from("!qd", data)
                if seq < 0:
                    break
                transit = time.time() - sent
                if last_transit is not None:
                    jitter += (abs(transit - last_transit) - jitter) / 16
                last_transit = transit
                late += seq < highest
                highest = max(highest, seq)
                seen += 1
                total += len(data)
            c.sendall(json.dumps({"received": seen, "bytes": total, "jitter_ms": jitter * 1000,
                                  "out_of_order": late}).encode() + b"\n")
    return job


def perf_server(args):
    served = []
    with _bind_any(args.port, socket.SOCK_STREAM, args.address) as s:
        s.listen(4)
        ui.head("Throughput server on port %d. On the other host run:  netmedic perf <this host>" % args.port)
        ui.line("  Anyone who can reach this port can use it, so stop it (Ctrl-C) when you are done.", "dim")
        s.settimeout(args.idle or None)
        try:
            while not args.once or len(served) < args.once:
                c, addr = s.accept()
                with c:
                    try:
                        job = _serve_one(c, args.port)
                    except (OSError, UserError):
                        job = None
                if job:
                    served.append({"from": addr[0], "mode": job["mode"]})
                    ui.item("ok", "%s  %s test from %s" % (time.strftime("%H:%M:%S"), job["mode"], addr[0]))
        except (socket.timeout, KeyboardInterrupt):
            pass
    return served, 0


def _perf_connect(ip, port, job):
    try:
        s = socket.create_connection((ip, port), 5)
    except OSError as e:
        raise UserError("cannot reach the perf server %s port %d (%s). Start it there with: netmedic perf -s" % (ip, port, e.strerror or e))
    s.settimeout(job["seconds"] + 15)
    s.sendall(MAGIC + json.dumps(job).encode() + b"\n")
    return s


def _retransmits(s):
    info = s.getsockopt(socket.IPPROTO_TCP, 11, 256)
    return struct.unpack_from("=I", info, 100)[0] if len(info) >= 104 else None


def _tcp_run(ip, args, mode):
    with _perf_connect(ip, args.port, {"mode": mode, "seconds": args.time}) as s:
        if mode == "up":
            sent = [0]
            _pump_out(s, args.time, sent)
            s.settimeout(15)
            retr = _retransmits(s)
            r = json.loads(_read_line(s).decode())
            total, took = r["bytes"], r["seconds"]
        else:
            total, took = _pump_in(s, args.time + 10)
            retr = None
    return {"bytes": total, "seconds": took, "bits_per_second": total * 8 / took if took else 0, "retransmits": retr}


def _udp_run(ip, args):
    size = 1200
    rate = parse_rate(args.udp)
    with _perf_connect(ip, args.port, {"mode": "udp", "seconds": args.time}) as c:
        if _read_line(c) != b"READY\n":
            raise UserError("the server did not start the UDP test")
        with socket.socket(probe.family_of(ip), socket.SOCK_DGRAM) as u:
            u.connect((ip, args.port))
            gap = size * 8 / rate
            start = time.perf_counter()
            seq = 0
            pad = b"\0" * (size - 16)
            while True:
                now = time.perf_counter() - start
                if now >= args.time:
                    break
                while seq * gap <= now:
                    try:
                        u.send(struct.pack("!qd", seq, time.time()) + pad)
                    except OSError:
                        pass
                    seq += 1
                time.sleep(min(0.001, gap))
            took = time.perf_counter() - start
            time.sleep(0.3)
            for _ in range(3):
                try:
                    u.send(struct.pack("!qd", -1, 0))
                except OSError:
                    pass
        c.settimeout(10)
        r = json.loads(_read_line(c).decode())
    r.update(sent=seq, sent_bps=seq * size * 8 / took, bits_per_second=r["bytes"] * 8 / took,
             loss_percent=100.0 * max(0, seq - r["received"]) / seq if seq else 0)
    return r


def parse_rate(text):
    m = re.match(r"^(\d+(?:\.\d+)?)([kKmMgG]?)$", text)
    if not m or not float(m.group(1)):
        raise UserError("bad rate %r; use for example 500k, 20M or 1G" % text)
    return float(m.group(1)) * {"": 1, "k": 1e3, "m": 1e6, "g": 1e9}[m.group(2).lower()]


def cmd_perf(args):
    if args.server:
        return perf_server(args)
    if not args.target:
        raise UserError("name the server to test against, or use -s to be the server")
    if not 0.1 <= args.time <= 60:
        raise UserError("-t must be between 0.1 and 60 seconds")
    ip = probe.lookup(args.target, args.family)
    data = {"target": args.target, "ip": ip}
    ui.head("Throughput to %s (%s)" % (args.target, ip))
    if args.udp:
        r = data["udp"] = _udp_run(ip, args)
        ui.item("ok" if r["loss_percent"] < 0.5 else "bad", "UDP: sent %s, received %s, %.2f%% lost, jitter %.3f ms, %d out of order"
                % (human_bits(r["sent_bps"]), human_bits(r["bits_per_second"]), r["loss_percent"], r["jitter_ms"], r["out_of_order"]))
        return data, 0 if r["loss_percent"] < 5 else 1
    idle = probe.ping(ip, 10, 0.1, 1.0)
    data["idle_ping"] = idle.as_dict()
    for mode, label in (("up", "upload"), ("down", "download")):
        loaded = {}
        t = threading.Thread(target=lambda: loaded.update(
            s=probe.ping(ip, max(3, int(args.time / 0.2) - 1), 0.2, 2.0)), daemon=True)
        t.start()
        r = _tcp_run(ip, args, mode)
        t.join(args.time + 5)
        st = loaded.get("s")
        r["loaded_ping"] = st.as_dict() if st else None
        data[label] = r
        ui.item("ok" if r["bytes"] else "bad", "%-8s %s  (%s in %.1f s%s)" % (
            label, human_bits(r["bits_per_second"]), human_bytes(r["bytes"]), r["seconds"],
            ", %d retransmits" % r["retransmits"] if r["retransmits"] is not None else ""))
        if st and st.avg and idle.avg:
            extra = st.avg - idle.avg
            r["bufferbloat_ms"] = extra
            ui.item("ok" if extra < 30 else "warn" if extra < 100 else "bad",
                    "         latency %.1f ms idle, %.1f ms under load" % (idle.avg, st.avg),
                    "Bufferbloat: calls and games will stutter while transfers run. Enable SQM/fq_codel on the bottleneck router."
                    if extra >= 30 else None)
    return data, 0


def register(add):
    p = add("port", "Transport", "is a port open, closed or filtered? one port, a range, or the common ones", cmd_port)
    p.add_argument("target", help="host, host:port or [ipv6]:port")
    p.add_argument("ports", nargs="?", help="22,80,8000-8010 or common")
    p.add_argument("-u", "--udp", action="store_true")
    p.add_argument("-b", "--banner", action="store_true", help="read what the service says")
    p.add_argument("-a", "--all", action="store_true", help="list closed and filtered ports too")
    p.add_argument("--timeout", type=float, default=2.0)
    p.add_argument("--parallel", type=int, default=100)
    _family(p)
    _from(p)
    p = add("sockets", "Transport", "listening services and connections, with RTT, retransmits and process", cmd_sockets)
    p.add_argument("-l", "--listening", action="store_true", help="listening sockets only")
    p.add_argument("-e", "--established", action="store_true", help="connections only")
    p.add_argument("-p", "--port", type=int)
    p.add_argument("--limit", type=int, default=50)
    p = add("tcp", "Transport", "kernel TCP/UDP health: retransmits, overflows, tuning", cmd_tcp)
    p.add_argument("-t", "--time", type=float, default=3.0, help="seconds to measure (default 3)")
    p = add("firewall", "Transport", "what does the local firewall block? with hit counters (root)", cmd_firewall)
    p.add_argument("-r", "--rules", action="store_true", help="print the full rule set")
    p.add_argument("-a", "--all", action="store_true", help="also list blocking rules that never matched")
    p = add("listen", "Transport", "open a test port here, to prove what gets through a firewall", cmd_listen)
    p.add_argument("port", type=int)
    p.add_argument("-u", "--udp", action="store_true")
    p.add_argument("-c", "--count", type=int, help="stop after this many clients")
    p.add_argument("-t", "--time", type=float, help="stop after this many seconds")
    p.add_argument("--address", help="listen on one address only")
    p = add("perf", "Transport", "throughput, loss, jitter and bufferbloat between two hosts", cmd_perf)
    p.add_argument("target", nargs="?")
    p.add_argument("-s", "--server", action="store_true", help="be the server")
    p.add_argument("-p", "--port", type=int, default=PERF_PORT)
    p.add_argument("-t", "--time", type=float, default=5.0, help="seconds per direction (default 5)")
    p.add_argument("-u", "--udp", metavar="RATE", help="UDP at this rate, for example 20M")
    p.add_argument("--once", type=int, metavar="N", help="server: exit after N tests")
    p.add_argument("--idle", type=float, metavar="SECONDS", help="server: exit when unused this long")
    p.add_argument("--address", help="server: listen on one address only")
    _family(p)
