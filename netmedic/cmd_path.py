"""Network layer: route, ping, trace, mtr, mtu, sweep, subnet."""
import errno
import ipaddress
import time
from concurrent.futures import ThreadPoolExecutor

from . import dns, kernel, probe
from .cmd_link import pick_iface
from .core import UserError, ms, ui
from .results import Problem


def loss_style(loss):
    return "ok" if loss == 0 else "warn" if loss < 5 else "bad"


def cmd_route(args):
    if args.target:
        ip = probe.lookup(args.target, args.family)
        try:
            r = kernel.route_get(ip, args.source)
        except kernel.Blocked:
            raise
        except OSError as e:
            ui.item("bad", "no route to %s: %s" % (ip, e.strerror), "Add a route, or check `netmedic route` for a missing default.")
            return {"target": ip, "error": e.strerror}, 1
        r["target"] = ip
        r["neighbour"] = kernel.neighbour(r["gateway"] or ip)
        ui.head("Route to %s" % ip)
        n = r["neighbour"]
        ui.pairs([("next hop", r["gateway"] or "directly connected"), ("interface", r["iface"]), ("source address", r["source"]),
                  ("table", kernel.TABLES.get(r["table"], r["table"])),
                  ("next hop MAC", "%s (%s)" % (n["mac"], n["state"]) if n else "not in the ARP table yet")])
        return r, 0
    rows = kernel.routes(all_tables=args.all)
    ui.head("Routes")
    ui.table(["DESTINATION", "GATEWAY", "INTERFACE", "METRIC", "SOURCE", "PROTO", "TABLE"],
             [[r["dst"] if r["type"] == "unicast" else (r["type"] + " " + r["dst"], "warn"),
               ", ".join("%s%%%s" % (h["gateway"], h["iface"]) for h in r["nexthops"]) or r["gateway"],
               (r["iface"], "bad" if r["linkdown"] else None),
               r["metric"], r["source"], r["proto"], kernel.TABLES.get(r["table"], r["table"])]
              for r in rows if not args.family or r["family"] == args.family])
    rules = [r for r in kernel.rules() if r["table"] not in ("local", "main", "default") or r["fwmark"]]
    if rules:
        ui.head("Policy routing rules (these can override the table above; see route -a)")
        ui.table(["PRIORITY", "FROM", "TO", "IIF", "FWMARK", "ACTION", "TABLE"],
                 [[r["priority"], r["from"], r["to"], r["iif"], r["fwmark"], r["action"], r["table"]] for r in rules])
    for f in route_problems(rows):
        ui.item(*f)
    return {"routes": rows, "rules": rules}, 0


def route_problems(rows):
    """Routing table mistakes that need no traffic to detect: [(severity, text, fix)]."""
    out = []
    addrs = kernel.addresses()
    defaults = [r for r in rows if r["dst"] == "default" and r["family"] == 4 and r["table"] == 254 and r["type"] == "unicast"]
    by_metric = {}
    for r in defaults:
        by_metric.setdefault(r["metric"], []).append(r)
    for metric, rs in by_metric.items():
        if len(rs) > 1:
            out.append(Problem("warn", "%d default routes share metric %d (%s): which one is used is unpredictable"
                        % (len(rs), metric, ", ".join(r["iface"] or "?" for r in rs)), "Give each one its own metric.", "ROUTE_AMBIGUOUS"))
    for r in defaults:
        if r["gateway"] and ":" not in r["gateway"] and not r["onlink"]:
            nets = [ipaddress.ip_interface("%s/%d" % (a["address"], a["prefix"])).network
                    for a in addrs if a["iface"] == r["iface"] and a["family"] == 4]
            direct = [ipaddress.ip_network(x["dst"]) for x in rows
                      if x["family"] == 4 and x["dst"] != "default" and not x["gateway"] and x["iface"] == r["iface"]]
            if not any(ipaddress.ip_address(r["gateway"]) in n for n in nets + direct):
                out.append(Problem("bad", "default gateway %s is outside every subnet on %s" % (r["gateway"], r["iface"]),
                            "The IP address, netmask or gateway setting is wrong.", "ROUTE_GATEWAY_OUTSIDE"))
    seen = {}
    for a in addrs:
        if a["family"] == 4 and a["prefix"] < 31 and a["scope"] == "global":
            net = ipaddress.ip_interface("%s/%d" % (a["address"], a["prefix"])).network
            for other, iface in seen.items():
                if iface != a["iface"] and net.overlaps(other):
                    out.append(Problem("warn", "%s on %s overlaps %s on %s: replies may leave by the wrong interface"
                                % (net, a["iface"], other, iface), "Use separate subnets, or bond/bridge the two interfaces.", "ROUTE_OVERLAP"))
            seen[net] = a["iface"]
    return out


def cmd_ping(args):
    targets = args.targets
    single = len(targets) == 1
    ips = [probe.lookup(t, args.family) for t in targets]
    if args.count == 0 and not single:
        raise UserError("-c 0 (continuous) works with one target only")

    def show(kind, seq, rtt, extra):
        if kind == "reply":
            ui.raw("  %-5d %s  ttl %s" % (seq, ui.paint("%.2f ms" % rtt, None), extra["ttl"]))
        else:
            ui.raw("  %-5d %s" % (seq, ui.paint(extra or "timed out", "bad")))

    opts = dict(interval=args.interval, timeout=args.timeout, size=args.size, df=args.df, ttl=args.ttl,
                tos=args.dscp << 2, iface=args.iface, source=args.source)
    if single:
        ui.head("Ping %s (%s), %d-byte packets" % (targets[0], ips[0], args.size + (48 if ":" in ips[0] else 28)))
        stats = [probe.ping(ips[0], args.count or None, on_event=show, **opts)]
    else:
        with ThreadPoolExecutor(min(64, len(ips))) as pool:
            stats = list(pool.map(lambda ip: probe.ping(ip, args.count, **opts), ips))
    ui.head("Results")
    ui.table(["TARGET", "IP", "LOSS", "MIN", "AVG", "P95", "MAX", "JITTER", "MOS", "NOTE"],
             [[t, s.ip, ("%.1f%% (%d/%d)" % (s.loss, s.sent - s.received, s.sent), loss_style(s.loss)),
               ms(min(s.rtts) if s.rtts else None), ms(s.avg), ms(s.percentile(95)), ms(max(s.rtts) if s.rtts else None),
               ms(s.jitter), "%.1f" % s.mos, "; ".join(sorted(set(s.errors))[:2])]
              for t, s in zip(targets, stats)])
    data = [dict(s.as_dict(), target=t) for t, s in zip(targets, stats)]
    return data[0] if single else data, 1 if any(s.received == 0 for s in stats) else 0


def asn_of(ip):
    """(AS number, network name) from Team Cymru's DNS service, or None."""
    a = ipaddress.ip_address(ip)
    if not a.is_global or a.version != 4:
        return None
    servers = [s for s, _ in dns.resolvers()][:1]
    try:
        q = ".".join(reversed(ip.split("."))) + ".origin.asn.cymru.com"
        rows = dns.query(servers[0], q, "TXT", 2.0)["answers"]
        asn = rows[0]["data"].strip('"').split("|")[0].split()[0]
        name = dns.query(servers[0], "AS%s.asn.cymru.com" % asn, "TXT", 2.0)["answers"][0]["data"].strip('"').split("|")[-1]
        return "AS%s%s" % (asn, name.rstrip())
    except (dns.DnsError, IndexError):
        return None


def _annotate(addrs, args):
    addrs = [a for a in addrs if a]
    with ThreadPoolExecutor(16) as pool:
        names = {} if args.no_names else dict(zip(addrs, pool.map(probe.reverse, addrs)))
        asns = dict(zip(addrs, pool.map(asn_of, addrs))) if args.asn else {}
    return names, asns


def _mode(args):
    return "tcp" if args.tcp else "udp" if args.udp else "icmp"


def cmd_trace(args):
    ip = probe.lookup(args.target, args.family)
    ui.head("Path to %s (%s)" % (args.target, ip))
    t = probe.trace(ip, _mode(args), args.max_hops, args.queries, args.timeout, args.port,
                    iface=args.iface, source=args.source)
    addrs = list(dict.fromkeys(p["addr"] for h in t["hops"] for p in h["probes"] if p and p["addr"]))
    names, asns = _annotate(addrs, args)
    rows = []
    for h in t["hops"]:
        groups = {}
        for p in h["probes"]:
            groups.setdefault(p["addr"] if p else None, []).append(p)
        if len(groups) > 1:
            groups.pop(None, None)
        for i, (addr, ps) in enumerate(groups.items()):
            ps = [p for p in ps if p]
            notes = sorted({p["note"] for p in ps if p["note"]})
            rows.append(["%d" % h["ttl"] if i == 0 else " ", (addr or "*", None if addr else "dim"), names.get(addr),
                         "  ".join("%.1f" % p["rtt"] for p in ps if p["rtt"] is not None), asns.get(addr) if args.asn else "; ".join(notes),
                         ] + (["; ".join(notes)] if args.asn else []))
            h.setdefault("names", {})[addr or "*"] = names.get(addr)
    ui.table(["HOP", "ADDRESS", "NAME", "MS"] + (["NETWORK"] if args.asn else []) + ["NOTE"], rows)
    if t["mode"] != _mode(args):
        ui.item("info", "used UDP because this user may not send ICMP")
    if t["reached"]:
        ui.item("ok", "reached %s in %d hops" % (ip, t["hops"][-1]["ttl"]))
    else:
        ui.item("bad", trace_verdict(t, ip), "Firewalls often drop trace probes: also try --tcp -p <a port that should be open>.")
    t.update(target=args.target, ip=ip)
    return t, 0 if t["reached"] else 1


def last_answer(t):
    for h in reversed(t["hops"]):
        for p in h["probes"]:
            if p and p["addr"]:
                return h["ttl"], p["addr"], p["note"]
    return None


def trace_verdict(t, ip):
    last = last_answer(t)
    if not last:
        return "no hop answered at all, not even the first router"
    ttl, addr, note = last
    if note:
        return "hop %d (%s) rejected the traffic: %s" % (ttl, addr, note)
    return "the last device to answer was hop %d (%s); the problem is there or just beyond" % (ttl, addr)


def cmd_mtr(args):
    """Repeated traceroute with per-hop loss, and the one interpretation everybody gets wrong."""
    ip = probe.lookup(args.target, args.family)
    ui.head("Path quality to %s (%s), %s rounds" % (args.target, ip, args.count or "continuous"))
    hops = {}
    limit = args.max_hops
    n = 0
    reached = 0
    try:
        while not args.count or n < args.count:
            t0 = time.monotonic()
            t = probe.trace(ip, _mode(args), limit, 1, args.timeout, args.port, window=limit,
                            iface=args.iface, source=args.source)
            n += 1
            if t["reached"]:
                reached += 1
                limit = t["hops"][-1]["ttl"]
                for ttl in [x for x in hops if x > limit]:
                    del hops[ttl]
            for h in t["hops"]:
                e = hops.setdefault(h["ttl"], {"ttl": h["ttl"], "addrs": {}, "rtts": [], "sent": 0})
                e["sent"] += 1
                p = h["probes"][0]
                if p and p["addr"]:
                    e["addrs"][p["addr"]] = e["addrs"].get(p["addr"], 0) + 1
                    e["rtts"].append(p["rtt"])
            if not args.json and ui.color:
                ui.raw("\r  round %d" % n, end="")
            time.sleep(max(0, args.interval - (time.monotonic() - t0)))
    except KeyboardInterrupt:
        pass
    if ui.color:
        ui.raw("\r", end="")
    addrs = [a for h in hops.values() for a in h["addrs"]]
    names, asns = _annotate(addrs, args)
    rows, data = [], []
    for ttl in sorted(hops):
        h = hops[ttl]
        r = sorted(h["rtts"])
        loss = 100.0 * (h["sent"] - len(r)) / h["sent"]
        addr = max(h["addrs"], key=h["addrs"].get) if h["addrs"] else None
        jit = [abs(a - b) for a, b in zip(h["rtts"], h["rtts"][1:])]
        d = {"ttl": ttl, "addr": addr, "other_addrs": [a for a in h["addrs"] if a != addr], "name": names.get(addr),
             "asn": asns.get(addr), "loss_percent": round(loss, 1), "sent": h["sent"], "min_ms": r[0] if r else None,
             "avg_ms": sum(r) / len(r) if r else None, "max_ms": r[-1] if r else None,
             "jitter_ms": sum(jit) / len(jit) if jit else None}
        data.append(d)
        rows.append([ttl, addr or "*", names.get(addr)] + ([asns.get(addr)] if args.asn else [])
                    + [("%.0f%%" % loss, loss_style(loss) if addr else "dim"), h["sent"]]
                    + [ms(d[k]) for k in ("min_ms", "avg_ms", "max_ms", "jitter_ms")])
    ui.table(["HOP", "ADDRESS", "NAME"] + (["NETWORK"] if args.asn else [])
             + ["LOSS", "SENT", "BEST", "AVG", "WORST", "JITTER"], rows)
    verdict, sev = mtr_verdict(data, reached, n)
    ui.item(sev, verdict)
    return {"target": args.target, "ip": ip, "rounds": n, "reached": reached, "hops": data, "verdict": verdict}, int(sev == "bad")


def mtr_verdict(hops, reached, rounds):
    """Loss only matters if it continues to the last hop: routers deprioritise answering probes."""
    if not rounds:
        return "no rounds completed", "warn"
    if not reached:
        answered = [h for h in hops if h["addr"]]
        return ("destination never answered; last device seen was hop %d (%s)" % (answered[-1]["ttl"], answered[-1]["addr"])
                if answered else "nothing on the path answered"), "bad"
    end = hops[-1]["loss_percent"]
    if end < 1:
        noisy = [h for h in hops[:-1] if h["addr"] and h["loss_percent"] >= 5]
        return ("no loss to the destination" + (
            "; the loss shown at hop %s is only that router limiting its replies, not a fault"
            % ", ".join(str(h["ttl"]) for h in noisy) if noisy else "")), "ok"
    start = hops[-1]
    for h in reversed(hops[:-1]):
        if h["addr"] is None:
            continue
        if h["loss_percent"] < end / 2:
            break
        start = h
    return "%.0f%% loss reaches the destination, and it starts at hop %d (%s)" % (end, start["ttl"], start["addr"]), \
        "bad" if end >= 5 else "warn"


def cmd_mtu(args):
    ip = probe.lookup(args.target, args.family)
    try:
        r = kernel.route_get(ip)
        link = [l for l in kernel.links() if l["name"] == r["iface"]][0]
    except kernel.Blocked:
        raise
    except (OSError, IndexError) as e:
        raise UserError("no route to %s: %s" % (ip, e))
    high = min(args.max or link["mtu"], 65500)
    ui.head("Path MTU to %s (%s), starting from %d on %s" % (args.target, ip, high, link["name"]))
    out = probe.path_mtu(ip, high, args.timeout, on_step=lambda size, r: ui.line(
        "  %5d bytes: %s" % (size, "ok" if r is True else "lost" if r is False else
                             "too big" + (", router says %d" % r if r > 0 else "")), "dim"))
    out.update(target=args.target, ip=ip, interface=link["name"], interface_mtu=link["mtu"])
    v6 = ":" in ip
    if not out["reachable"]:
        ui.item("warn", "no ping replies from %s, so its path MTU cannot be measured this way" % ip)
        return out, 1
    mss = out["mtu"] - (60 if v6 else 40)
    out["tcp_mss"] = mss
    if out["blackhole"]:
        ui.item("bad", "MTU BLACK HOLE: packets above %d bytes vanish without any error message" % out["mtu"],
                "Small requests work and large transfers hang. Allow ICMP%s through the firewalls on the path, or\n"
                "clamp TCP MSS on the router to %d, or lower this interface: ip link set %s mtu %d"
                % ("v6 type 2" if v6 else " type 3 code 4", mss, link["name"], out["mtu"]))
        return out, 1
    ui.item("ok", "path MTU is %d bytes (TCP MSS %d)" % (out["mtu"], mss) + (
        "; limited by %s, which reports it correctly" % out["icmp_from"] if out["icmp_from"] else ""))
    return out, 0


def sweep(hosts, timeout, pause=0):
    """{address: {"ip", "ms", "via"}} of those that answer ping or, in the own network, only ARP. pause: seconds after each address."""
    found = {}
    try:
        echo = probe.Echo(hosts[0], connect=False)
        echo.sock.setblocking(True)
    except probe.NoIcmp:
        raise UserError("sweep needs ICMP rights; re-run with sudo")
    sent = {}
    with echo:
        def collect(wait):
            for e in echo.events(wait):
                if e["origin"] == "reply" and e["from"] in sent:
                    found.setdefault(e["from"], {"ip": e["from"], "ms": (e["time"] - sent[e["from"]]) * 1000, "via": "ping"})
        for attempt in range(2):
            todo = [h for h in hosts if h not in found]
            for i, h in enumerate(todo):
                for _ in range(20):
                    try:
                        sent[h] = echo.send(1, 24, to=h)
                        break
                    except BlockingIOError:
                        collect(0.01)
                    except OSError as e:
                        if e.errno == errno.ENOBUFS:
                            time.sleep(0.01)
                        elif e.errno in (errno.EACCES, errno.EPERM, errno.EHOSTUNREACH, errno.ECONNREFUSED):
                            break
                        elif e.errno == errno.ENETUNREACH:
                            raise UserError("no route to %s" % h)
                        else:
                            break
                collect(pause or (0.002 if i % 4 == 0 else 0))
            end = time.perf_counter() + timeout
            while time.perf_counter() < end:
                collect(end - time.perf_counter())
    neigh = {n["ip"]: n for n in kernel.attempt(kernel.neighbours) if n["mac"] and n["state"] not in ("FAILED", "INCOMPLETE")}
    wanted = set(hosts)
    for ip, n in neigh.items():
        if ip in wanted:
            found.setdefault(ip, {"ip": ip, "ms": None, "via": "ARP only (blocks ping)"})
    return found


def cmd_sweep(args):
    """Find live hosts: ping every address, then add those that only answered ARP."""
    if args.network:
        try:
            net = ipaddress.ip_network(args.network, strict=False)
        except ValueError as e:
            raise UserError(str(e))
    else:
        iface = pick_iface()
        a = [a for a in kernel.addresses() if a["iface"] == iface and a["family"] == 4]
        if not a:
            raise UserError("no IPv4 address on %s; name a network such as 192.168.1.0/24" % iface)
        net = ipaddress.ip_interface("%s/%d" % (a[0]["address"], a[0]["prefix"])).network
    if net.version != 4:
        raise UserError("IPv6 subnets are too large to sweep; use `netmedic neigh` for IPv6 neighbours")
    if net.num_addresses > 65536:
        raise UserError("%s has %d addresses; the limit is a /16" % (net, net.num_addresses))
    hosts = [str(h) for h in net.hosts()]
    ui.head("Sweeping %s (%d addresses)" % (net, len(hosts)))
    found = sweep(hosts, args.timeout)
    neigh = {n["ip"]: n for n in kernel.attempt(kernel.neighbours) if n["mac"]}
    own = {a["address"] for a in kernel.attempt(kernel.addresses)}
    rows = sorted(found.values(), key=lambda h: ipaddress.ip_address(h["ip"]))
    if not args.no_names:
        with ThreadPoolExecutor(32) as pool:
            for h, name in zip(rows, pool.map(lambda h: probe.reverse(h["ip"]), rows)):
                h["name"] = name
    for h in rows:
        h["mac"] = neigh.get(h["ip"], {}).get("mac")
        h["vendor"] = kernel.vendor(h["mac"])
        if h["ip"] in own:
            h["via"] = "this host"
    ui.table(["IP", "NAME", "RTT", "MAC", "VENDOR", "SEEN BY"],
             [[h["ip"], h.get("name"), ms(h["ms"]), h["mac"], h["vendor"], h["via"]] for h in rows])
    ui.item("ok" if rows else "warn", "%d of %d addresses in use" % (len(rows), len(hosts)))
    return {"network": str(net), "hosts": rows}, 0 if rows else 1


def cmd_subnet(args):
    try:
        if len(args.values) > 1:
            nets = [ipaddress.ip_network(v, strict=False) for v in args.values]
            if len({n.version for n in nets}) > 1:
                raise UserError("do not mix IPv4 and IPv6")
            merged = [str(n) for n in ipaddress.collapse_addresses(nets)]
            ui.head("Smallest set of prefixes covering these networks")
            for m in merged:
                ui.line("  " + m)
            overlaps = [(str(a), str(b)) for i, a in enumerate(nets) for b in nets[i + 1:] if a.overlaps(b)]
            for a, b in overlaps:
                ui.item("warn", "%s overlaps %s" % (a, b))
            return {"summary": merged, "overlaps": overlaps}, 0
        itf = ipaddress.ip_interface(args.values[0])
    except ValueError as e:
        raise UserError(str(e))
    net = itf.network
    v4 = net.version == 4
    small = net.prefixlen >= net.max_prefixlen - 1
    data = {"address": str(itf.ip), "network": str(net), "prefix": net.prefixlen, "netmask": str(net.netmask),
            "first_host": str(net[0] if small or not v4 else net[1]),
            "last_host": str(net[-1] if small or not v4 else net[-2]), "total": net.num_addresses,
            "usable": net.num_addresses if small or not v4 else net.num_addresses - 2}
    if v4:
        data["wildcard"] = str(net.hostmask)
        data["broadcast"] = None if small else str(net.broadcast_address)
    data["kind"] = next((label for flag, label in (
        ("is_loopback", "loopback"), ("is_link_local", "link-local"), ("is_multicast", "multicast"),
        ("is_private", "private or reserved"), ("is_global", "public")) if getattr(itf.ip, flag)),
        "shared address space (CGNAT)")
    ui.head("Subnet")
    ui.pairs([(k.replace("_", " "), v) for k, v in data.items()])
    if args.contains:
        try:
            inside = ipaddress.ip_address(args.contains) in net
        except ValueError as e:
            raise UserError(str(e))
        data["contains"] = inside
        ui.item("ok" if inside else "bad", "%s is %s %s" % (args.contains, "inside" if inside else "NOT inside", net))
        return data, 0 if inside else 1
    if args.split:
        if not net.prefixlen < args.split <= net.max_prefixlen:
            raise UserError("--split must be between /%d and /%d" % (net.prefixlen + 1, net.max_prefixlen))
        if args.split - net.prefixlen > 12:
            raise UserError("that would list %d subnets" % 2 ** (args.split - net.prefixlen))
        data["subnets"] = [str(n) for n in net.subnets(new_prefix=args.split)]
        ui.head("Split into /%d" % args.split)
        for n in data["subnets"]:
            ui.line("  " + n)
    return data, 0


def _family(p):
    g = p.add_mutually_exclusive_group()
    g.add_argument("-4", dest="family", action="store_const", const=4, default=0, help="IPv4 only")
    g.add_argument("-6", dest="family", action="store_const", const=6, help="IPv6 only")


def _from(p):
    p.add_argument("-i", "--iface", help="send from this interface")
    p.add_argument("-S", "--source", help="send from this source address")


def _trace_options(p):
    g = p.add_mutually_exclusive_group()
    g.add_argument("--tcp", action="store_true", help="TCP SYN probes: follow the path of a real service")
    g.add_argument("--udp", action="store_true", help="UDP probes")
    p.add_argument("-p", "--port", type=int, help="port for --tcp (default 443) or --udp")
    p.add_argument("-m", "--max-hops", type=int, default=30)
    p.add_argument("--timeout", type=float, default=1.0)
    p.add_argument("-n", "--no-names", action="store_true", help="skip reverse DNS")
    p.add_argument("--asn", action="store_true", help="show which network owns each hop (asks Team Cymru over DNS)")
    _family(p)
    _from(p)


def register(add):
    p = add("route", "Path", "routing table, policy rules, or the route to one target", cmd_route)
    p.add_argument("target", nargs="?")
    p.add_argument("-a", "--all", action="store_true", help="every routing table, not only main")
    p.add_argument("-S", "--source", help="look up the route as if sent from this address")
    _family(p)
    p = add("ping", "Path", "ping one or many targets: loss, jitter, p95, voice quality", cmd_ping)
    p.add_argument("targets", nargs="+")
    p.add_argument("-c", "--count", type=int, default=10, help="packets (default 10, 0 = until Ctrl-C)")
    p.add_argument("-t", "--interval", type=float, default=0.5)
    p.add_argument("--timeout", type=float, default=1.0)
    p.add_argument("-s", "--size", type=int, default=56, help="payload bytes")
    p.add_argument("--df", action="store_true", help="forbid fragmentation")
    p.add_argument("--ttl", type=int)
    p.add_argument("--dscp", type=int, default=0, help="QoS marking, 0-63 (46 = voice)")
    _family(p)
    _from(p)
    p = add("trace", "Path", "traceroute by ICMP, UDP or TCP", cmd_trace)
    p.add_argument("target")
    p.add_argument("-q", "--queries", type=int, default=3)
    _trace_options(p)
    p = add("mtr", "Path", "repeated traceroute: where does the loss really start?", cmd_mtr)
    p.add_argument("target")
    p.add_argument("-c", "--count", type=int, default=20, help="rounds (default 20, 0 = until Ctrl-C)")
    p.add_argument("-t", "--interval", type=float, default=0.5)
    _trace_options(p)
    p = add("mtu", "Path", "path MTU, and MTU black hole detection", cmd_mtu)
    p.add_argument("target")
    p.add_argument("--max", type=int, help="largest size to try (default: the interface MTU)")
    p.add_argument("--timeout", type=float, default=0.7)
    _family(p)
    p = add("sweep", "Path", "find the live hosts in a subnet", cmd_sweep)
    p.add_argument("network", nargs="?", help="for example 192.168.1.0/24 (default: this host's subnet)")
    p.add_argument("--timeout", type=float, default=1.0)
    p.add_argument("-n", "--no-names", action="store_true", help="skip reverse DNS")
    p = add("subnet", "Path", "subnet calculator: ranges, split, summarise, contains", cmd_subnet)
    p.add_argument("values", nargs="+", help="one address/prefix, or several to summarise")
    p.add_argument("--split", type=int, metavar="PREFIX")
    p.add_argument("--contains", metavar="IP")
