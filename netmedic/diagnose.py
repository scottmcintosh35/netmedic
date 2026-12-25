"""The two automatic diagnoses: `doctor` (is my network OK?) and `check` (why can't I reach X?)."""
import http.client
import ipaddress
import os
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import dns, kernel, probe
from .cmd_app import http_error, http_fetch, sntp, tls_inspect, tls_problems
from .cmd_link import arp_probe
from .cmd_path import route_problems, trace_verdict
from .cmd_transport import service, socket_problems, tcp_problems
from .core import UserError, is_root, ui

VIRTUAL = {"bridge", "veth", "dummy", "tun", "ipvlan", "macvlan", "vxlan", "gre", "ipip", "sit", "ip6tnl",
           "wireguard", "ifb", "nlmon", "vcan", "vrf", "gretap", "erspan", "ip6gre", "geneve", "netkit"}


class Findings:
    """Collects results in layer order, printing them as they arrive."""

    def __init__(self):
        self.items, self.layer = [], None

    def section(self, layer):
        self.layer = layer
        ui.head(layer)

    def add(self, severity, text, fix=None):
        self.items.append({"severity": severity, "layer": self.layer, "text": text, "fix": fix})
        ui.item(severity, text, fix if severity in ("bad", "warn") else None)

    def worst(self):
        for sev in ("bad", "warn"):
            for i in self.items:
                if i["severity"] == sev:
                    return i
        return None

    def count(self, sev):
        return sum(i["severity"] == sev for i in self.items)


# --- doctor --------------------------------------------------------------------------

def check_links(f, links, important):
    f.section("1. Link")
    wifi = kernel.wireless()
    physical = [l for l in links if not l["loopback"] and l["kind"] not in VIRTUAL and l["hwtype"] == 1]
    if not physical:                    # inside a container the "real" interface is one end of a veth pair
        physical = [l for l in links if l["kind"] in ("veth", "macvlan", "ipvlan") and not l["master"]]
    shown = [l for l in links if l in physical or l["name"] in important]
    if not shown:
        f.add("bad", "this host has no network interface besides loopback", "Check the driver: ip link; dmesg | grep -i eth")
    any_up = any(l["admin_up"] and l["carrier"] for l in shown)
    for l in shown:
        name, s = l["name"], l["stats"]
        if not l["admin_up"]:
            f.add("info" if any_up else "bad", "%s is switched off" % name, "ip link set %s up" % name)
            continue
        if not l["carrier"]:
            f.add("info" if any_up and name not in important else "bad", "%s has no carrier: no cable, dead port or dead peer" % name,
                  "Check the cable and the switch port (shutdown? err-disabled?).")
            continue
        nic = kernel.nic_details(name)
        speed = "%d Mbit/s %s duplex" % (nic["speed"], nic["duplex"] or "?") if nic["speed"] else "up"
        before = len(f.items)
        if nic["duplex"] == "half":
            f.add("bad", "%s runs at half duplex: collisions and very slow transfers" % name, "Set both ends to auto-negotiate.")
        if nic["speed"] and nic["speed"] <= 100 and l["kind"] is None:
            f.add("warn", "%s negotiated only %d Mbit/s" % (name, nic["speed"]), "Often a damaged cable pair or an old switch port.")
        packets = s.get("rx_packets", 0) + s.get("tx_packets", 0)
        errors = s.get("rx_errors", 0) + s.get("tx_errors", 0)
        if errors > 10 and errors > packets * 1e-5:
            crc = s.get("rx_crc_errors", 0)
            f.add("bad" if errors > packets * 1e-3 else "warn", "%s has %d errors in %d packets%s" % (
                name, errors, packets, " (%d CRC)" % crc if crc else ""), "Replace the cable or SFP, then try another switch port.")
        drops = s.get("rx_dropped", 0) + s.get("tx_dropped", 0)
        if drops > 100 and drops > packets * 0.01:
            f.add("warn", "%s dropped %d of %d packets" % (name, drops, packets), "Overload, small ring buffers (ethtool -G), or unwanted protocols.")
        if (l["carrier_changes"] or 0) > 20 and l["kind"] is None:
            f.add("warn", "%s has gone up or down %d times since boot" % (name, l["carrier_changes"]), "Loose cable, bad SFP, or power saving.")
        if l["qdisc"] == "netem":
            f.add("warn", "%s has a netem qdisc: something is deliberately adding delay or loss" % name, "tc qdisc del dev %s root" % name)
        sig = wifi.get(name)
        if sig and sig["signal_dbm"] < -70:
            f.add("bad" if sig["signal_dbm"] < -80 else "warn", "%s Wi-Fi signal is weak: %d dBm" % (name, sig["signal_dbm"]), "Move closer to the access point.")
        if len(f.items) == before:
            f.add("ok", "%s: %s, MTU %d, no significant errors" % (name, speed, l["mtu"]))
    for name, bond in kernel.bonds().items():
        down = [m for m, state in bond["members"].items() if state != "up"]
        if down:
            f.add("warn", "bond %s has lost %s: it still works, but without redundancy" % (name, ", ".join(down)),
                  "Check that cable and switch port before the remaining link fails too.")
    return any_up


def check_addresses(f, addrs, links):
    f.section("2. Addressing")
    up = {l["name"] for l in links if l["admin_up"] and l["carrier"] and not l["loopback"]}
    v4 = [a for a in addrs if a["family"] == 4 and a["iface"] in up and not a["address"].startswith("169.254.")]
    v6 = [a for a in addrs if a["family"] == 6 and a["scope"] == "global" and a["iface"] in up]
    for a in addrs:
        if a["dadfailed"]:
            f.add("bad", "DUPLICATE IP: another device already uses %s (%s)" % (a["address"], a["iface"]), "Re-address one of the two.")
        if a["address"].startswith("169.254.") and a["iface"] in up and not any(b["iface"] == a["iface"] for b in v4):
            f.add("bad", "%s only has the self-assigned address %s: DHCP failed" % (a["iface"], a["address"]),
                  "Look for a DHCP server: sudo netmedic dhcp -i %s" % a["iface"])
    main = {l["name"] for l in links if l["kind"] not in VIRTUAL}
    for a in [a for a in v4 if a["iface"] in main] or v4:
        f.add("ok", "%s has %s/%d" % (a["iface"], a["address"], a["prefix"]))
    if not v4 and not v6 and not f.count("bad"):
        f.add("bad", "no usable IP address on any interface", "DHCP client not running? Look for a server: sudo netmedic dhcp")
    elif not v4 and v6:
        f.add("info", "IPv6 only: no IPv4 address")
    return v4, v6


def check_gateway(f, route):
    gw, iface = route["gateway"], route["iface"]
    f.section("4. Gateway")
    if not gw:
        f.add("ok", "default route goes straight out of %s (point-to-point, no gateway to test)" % iface)
        return True
    st = probe.ping(gw, 10, 0.1, 1.0)
    n = kernel.neighbour(gw)
    if st.received:
        if st.loss:
            f.add("bad" if st.loss >= 10 else "warn", "gateway %s loses %.0f%% of pings: the fault is on the local network" % (gw, st.loss),
                  "Cable, Wi-Fi, a switching loop or an overloaded router. Confirm: netmedic ping %s -c 100" % gw)
        if st.avg > 50:
            f.add("warn", "gateway %s is slow: %.0f ms on average" % (gw, st.avg), "Wi-Fi interference or an overloaded router; a LAN should be under 5 ms.")
        elif not st.loss:
            f.add("ok", "gateway %s answers in %.1f ms, no loss" % (gw, st.avg))
    elif n and n["mac"] and n["state"] not in ("FAILED", "INCOMPLETE"):
        f.add("info", "gateway %s (%s) is present but ignores ping, which is common" % (gw, n["mac"]))
    else:
        f.add("bad", "gateway %s does not answer ARP: nothing at that address on %s" % (gw, iface),
              "Wrong gateway address or VLAN, or the router is down. See who is there: netmedic sweep")
        return False
    if is_root() and ":" not in gw and n and n["mac"]:
        try:
            macs = {m for m, _ in arp_probe(iface, gw, 2, 0.6)}
        except (UserError, OSError):
            macs = set()
        if len(macs) > 1:
            f.add("bad", "DUPLICATE IP: %d devices claim to be the gateway %s (%s)" % (len(macs), gw, ", ".join(sorted(macs))),
                  "Another device took the router's address, or someone is ARP spoofing.")
    return True


def check_internet(f, targets, port):
    f.section("5. Internet")

    def one(ip):
        return ip, probe.ping(ip, 10, 0.1, 1.5), probe.tcp_check(ip, port, 3.0)
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(one, targets))
    alive = [r for r in results if r[1].received or r[2]["state"] in ("open", "closed")]
    if not alive:
        try:
            t = probe.trace(targets[0], queries=2, max_hops=20)
            why = trace_verdict(t, targets[0])
        except UserError as e:
            why = str(e)
        f.add("bad", "nothing on the internet answers (tried %s)" % ", ".join(targets), "Trace: %s.\nIf that is your own router, its uplink or NAT is down; if not, call the provider." % why)
        return None
    pinged = [r for r in alive if r[1].received]
    if not pinged:
        f.add("warn", "TCP works but ping is blocked by a firewall; that is fine for most uses")
    elif all(r[1].loss >= 5 for r in pinged):
        best = min(pinged, key=lambda r: r[1].loss)
        f.add("bad", "%.0f%% packet loss to the internet" % best[1].loss, "Find the hop where it starts: netmedic mtr %s" % best[0])
    else:
        best = min(pinged, key=lambda r: r[1].avg)
        f.add("warn" if best[1].avg > 200 else "ok", "%s answers in %.1f ms%s" % (best[0], best[1].avg, "; that is high latency" if best[1].avg > 200 else ""))
    if not any(r[2]["state"] in ("open", "closed") for r in results):
        f.add("bad", "ping works but TCP port %d is blocked everywhere" % port, "An outbound firewall or a mandatory proxy.")
    clean = [r[0] for r in pinged if not r[1].loss]
    if clean:                            # with loss on the path, an MTU search would see false black holes
        ip = clean[0]
        try:
            r = kernel.route_get(ip)
            mtu = next(l["mtu"] for l in kernel.links() if l["name"] == r["iface"])
            m = probe.path_mtu(ip, min(mtu, 9000), 1.0)
        except (UserError, OSError, StopIteration):
            m = None
        if m and m["blackhole"]:
            f.add("bad", "MTU BLACK HOLE: packets above %d bytes vanish silently, so large transfers hang" % m["mtu"],
                  "Allow ICMP type 3 code 4 on the path, clamp TCP MSS to %d, or: ip link set %s mtu %d" % (m["mtu"] - 40, r["iface"], m["mtu"]))
        elif m and m["mtu"]:
            f.add("ok", "path MTU is %d bytes" % m["mtu"])
    return alive[0][0]


def check_dns(f, name, internet):
    f.section("6. DNS")
    servers = dns.resolvers()
    if not servers:
        f.add("bad", "no nameserver in /etc/resolv.conf", "Set one through your network manager, for example 1.1.1.1.")
        return False

    def ask(server):
        try:
            r = dns.query(server, name, "A", 2.0)
            return r["status"], r["ms"]
        except dns.DnsError as e:
            return str(e), None
    with ThreadPoolExecutor(8) as pool:
        results = list(zip(servers, pool.map(ask, [s for s, _ in servers])))
    good = [r for r in results if r[1][0] == "NOERROR"]
    for (ip, where), (status, took) in results:
        if status == "NOERROR":
            f.add("warn" if took > 300 else "ok", "%s (%s) resolves %s in %.0f ms%s" % (ip, where, name, took, "; that is slow" if took > 300 else ""))
        else:
            f.add("warn" if good else "bad", "%s (%s) fails: %s" % (ip, where, status),
                  "Every lookup waits for this dead server first: remove it or fix it." if good else None)
    took, error = system_lookup(name, 12)
    if error:
        fix = "The network itself works, only name resolution is broken. Test another resolver: netmedic dns %s @1.1.1.1" % name if internet else None
        f.add("bad", "applications cannot resolve %s: %s" % (name, error), fix)
        return False
    if took > 2:
        f.add("warn", "applications wait %.1f s for a name lookup" % took, "Usually a dead first nameserver in /etc/resolv.conf.")
    return True


def system_lookup(name, limit):
    """Time the C library's resolver as applications use it. Returns (seconds, error text)."""
    result = []

    def work():
        t0 = time.perf_counter()
        try:
            socket.getaddrinfo(name, 443, socket.AF_UNSPEC, socket.SOCK_STREAM)
            result.append((time.perf_counter() - t0, None))
        except OSError as e:
            result.append((None, e.strerror))
    t = threading.Thread(target=work, daemon=True)      # it cannot be cancelled, only abandoned
    t.start()
    t.join(limit)
    return result[0] if result else (None, "no result after %d s" % limit)


def check_transport(f, before):
    f.section("7. TCP and connection tracking")
    n = len(f.items)
    now = kernel.proto_counters()
    boot = tcp_problems(now, "since boot")
    recent = tcp_problems({k: v - before.get(k, 0) for k, v in now.items()}, "during this test")
    for p in boot + recent + socket_problems(kernel.tcp_sockets()):
        f.add(*p)
    ct = kernel.conntrack()
    if ct and ct[0] > 0.8 * ct[1]:
        f.add("bad" if ct[0] > 0.95 * ct[1] else "warn", "connection tracking table is nearly full: %d of %d" % ct,
              "New connections get dropped. sysctl -w net.netfilter.nf_conntrack_max=%d" % (ct[1] * 4))
    if len(f.items) == n:
        f.add("ok", "no abnormal retransmits, queue overflows or socket leaks")


def check_services(f, args, dns_ok):
    f.section("8. Web and time")
    proxies = {k: v for k, v in os.environ.items() if k.lower() in ("http_proxy", "https_proxy", "all_proxy") and v}
    if proxies:
        f.add("info", "proxy variables are set: " + ", ".join(sorted(proxies)))
    if not dns_ok:
        f.add("skip", "skipped, because names do not resolve")
        return
    try:
        r = http_fetch(args.portal_url, 6.0)
        if r["status"] == 204 or (r["status"] == 200 and not r["bytes"]):
            f.add("ok", "plain HTTP works and no captive portal is in the way")
        else:
            where = next((v for k, v in r["headers"] if k.lower() == "location"), None)
            f.add("bad", "CAPTIVE PORTAL or proxy: web requests are intercepted (got %d%s)" % (r["status"], " to " + where if where else ""),
                  "Open a browser and sign in to the network.")
    except (OSError, UserError, http.client.HTTPException) as e:
        f.add("warn", "HTTP test failed: %s" % http_error(e))
    try:
        r = http_fetch("https://%s/" % args.name, 8.0, method="HEAD")
        f.add("ok", "HTTPS to %s works (%s, %.0f ms)" % (args.name, r["tls"], r["total_ms"]))
    except (OSError, UserError, http.client.HTTPException) as e:
        f.add("bad", "HTTPS to %s fails: %s" % (args.name, http_error(e)), "TLS inspection, a wrong clock, or a firewall: netmedic tls %s" % args.name)
    try:
        off = sntp(probe.lookup(args.ntp))["offset"]
        f.add("ok" if abs(off) < 2 else "warn" if abs(off) < 60 else "bad", "clock is %.2f s %s" % (abs(off), "behind" if off > 0 else "ahead"),
              "A wrong clock breaks TLS and Kerberos: timedatectl set-ntp true")
    except (UserError, OSError):
        f.add("info", "could not check the clock: NTP (UDP 123) got no answer")


def check_ipv6(f, v6, routes):
    default = [r for r in routes if r["family"] == 6 and r["dst"] == "default"]
    public = [a for a in v6 if ipaddress.ip_address(a["address"]).is_global]
    if not public or not default:
        return
    if probe.tcp_check("2606:4700:4700::1111", 443, 3.0)["state"] == "open":
        f.add("ok", "IPv6 internet works")
    else:
        f.add("warn", "IPv6 is configured but does not work, which delays every new connection", "Fix the IPv6 uplink, or stop advertising it on this network.")


def cmd_doctor(args):
    start = time.monotonic()
    f = Findings()
    counters = kernel.proto_counters()
    links, addrs, routes = kernel.links(), kernel.addresses(), kernel.routes()
    before = {l["name"]: l["stats"] for l in links}
    defaults = sorted((r for r in routes if r["dst"] == "default" and r["type"] == "unicast"), key=lambda r: (r["family"], r["metric"]))
    important = {r["iface"] for r in defaults}

    def finish():
        for l in kernel.links():
            new = sum(l["stats"].get(k, 0) - before.get(l["name"], {}).get(k, 0) for k in ("rx_errors", "tx_errors"))
            if new > 0:
                f.layer = "1. Link"
                f.add("bad", "%s gained %d errors during this test: the fault is happening now" % (l["name"], new), "Replace the cable or SFP first.")
        return summary(f, start)

    if not check_links(f, links, important):
        f.section("Later checks")
        f.add("skip", "skipped, because no link is up")
        return finish()
    v4, v6 = check_addresses(f, addrs, links)
    f.section("3. Routing")
    for p in route_problems(routes):
        f.add(*p)
    if not defaults:
        f.add("info" if args.offline else "bad", "no default route: only directly connected networks can be reached",
              "DHCP did not supply a gateway, or: ip route add default via <router>")
    else:
        r = defaults[0]
        f.add("ok", "default route via %s on %s" % (r["gateway"] or "(direct)", r["iface"]))
        gw_ok = check_gateway(f, r)
        if not gw_ok:
            f.section("Later checks")
            f.add("skip", "skipped, because the gateway is unreachable")
            return finish()
    if args.offline:
        check_transport(f, counters)
        return finish()
    if not defaults:
        f.section("Later checks")
        f.add("skip", "skipped, because there is no way out of this network")
        return finish()
    internet = check_internet(f, args.internet.split(","), args.port)
    if internet:
        check_ipv6(f, v6, routes)
    dns_ok = check_dns(f, args.name, internet)
    check_transport(f, counters)
    lossy = any(i["severity"] == "bad" and "loss" in i["text"] or "loses" in i["text"] for i in f.items)
    if internet and lossy:
        f.section("8. Web and time")
        f.add("skip", "skipped, because packet loss would spoil the result")
    elif internet:
        check_services(f, args, dns_ok)
    return finish()


def summary(f, start, subject="the network"):
    bad, warn, worst = f.count("bad"), f.count("warn"), f.worst()
    ui.head("Verdict (%.0f s)" % (time.monotonic() - start))
    if bad:
        ui.item("bad", "START HERE: " + worst["text"], worst["fix"])
        if bad > 1:
            ui.item("info", "%d other failure%s may be a consequence of that one" % (bad - 1, "s" if bad > 2 else ""))
    elif warn:
        ui.item("warn", "%s works, with %d thing%s to look at" % (subject, warn, "s" if warn > 1 else ""))
    else:
        ui.item("ok", "the network is healthy" if subject == "the network" else subject + " works")
    return {"healthy": not bad, "failures": bad, "warnings": warn, "root_cause": worst if bad else None,
            "findings": f.items}, 1 if bad else 0


# --- check ---------------------------------------------------------------------------------

def cmd_check(args):
    """Follow one connection from name to application and say where it breaks."""
    start = time.monotonic()
    f = Findings()
    target, scheme = args.target, None
    if "://" in target:
        scheme, target = target.split("://", 1)
        target = target.split("/")[0].rsplit("@", 1)[-1]
    host, port = probe.parse_target(target, args.port or {"https": 443, "http": 80}.get(scheme))

    f.section("1. Name")
    try:
        ips = probe.lookup(host, args.family, want_all=True)
    except UserError as e:
        f.add("bad", str(e))
        servers = dns.resolvers()
        verdicts = {}
        for ip, label in servers[:3] + [(ip, n) for n, ip in dns.PUBLIC[:1]]:
            try:
                r = dns.query(ip, host, "AAAA" if args.family == 6 else "A", 2.0)
                verdicts[ip] = r["status"] if r["answers"] or r["status"] != "NOERROR" else "no address record"
            except dns.DnsError as e2:
                verdicts[ip] = str(e2)
            f.add("info", "%s (%s) says: %s" % (ip, label, verdicts[ip]))
        if servers and set(verdicts.values()) <= {"NXDOMAIN", "no address record"}:
            f.items[0]["fix"] = "DNS works, but this name has no address: check the spelling, or whether it only exists in your internal DNS."
        else:
            f.items[0]["fix"] = "Look at the resolvers: netmedic doctor, or netmedic dns %s --compare" % host
        return summary(f, start)
    if ips != [host.strip("[]")]:
        f.add("ok", "%s is %s" % (host, ", ".join(ips[:4])))
        hosts = [l.split("#")[0].split() for l in (kernel.read_file("/etc/hosts", "") or "").splitlines()]
        if any(host in h[1:] for h in hosts if h) and host != "localhost":
            f.add("warn", "%s comes from /etc/hosts, not from DNS" % host, "If that entry is outdated, this host alone goes to the wrong place.")
    else:
        f.add("ok", "%s is an address, so no DNS is involved" % host)
    ip = ips[0]

    f.section("2. Route")
    route = None
    for candidate in ips:
        try:
            route = kernel.route_get(candidate)
            ip = candidate
            break
        except OSError as e:
            f.add("bad" if candidate == ips[-1] else "info", "no route to %s: %s" % (candidate, e.strerror), "See: netmedic route")
    if not route:
        return summary(f, start)
    if len(ips) > 1:
        f.add("info", "testing %s" % ip)
    local = any(a["address"] == ip for a in kernel.addresses())
    f.add("ok", "leaves by %s from %s, next hop %s" % (route["iface"], route["source"], route["gateway"] or "this host itself" if local else route["gateway"] or "direct"))

    f.section("3. Reachability")
    st = probe.ping(ip, 5, 0.2, 1.5)
    hop = route["gateway"] or ip
    n = None if local else kernel.neighbour(hop)
    dead_hop = bool(n) and n["state"] in ("FAILED", "INCOMPLETE")
    if st.received:
        if st.loss:
            f.add("warn", "ping loses %.0f%%" % st.loss, "Find the hop: netmedic mtr %s" % ip)
        else:
            f.add("ok", "ping answers in %.1f ms" % st.avg)
    elif dead_hop:
        f.add("bad", "%s does not answer ARP on %s" % ("the gateway " + hop if route["gateway"] else hop, route["iface"]),
              "It is down, on another VLAN, or the address is wrong.")
        return summary(f, start)
    else:
        detail = "; ".join(sorted(set(st.errors))[:2])
        f.add("info" if port and not detail else "warn", "no ping reply%s" % (": " + detail if detail else "; many hosts ignore ping, so this alone proves nothing"))

    r = None
    if port:
        f.section("4. Port %d%s" % (port, " (%s)" % service(port) if service(port) else ""))
        r = probe.tcp_check(ip, port, 3.0)
        if r["state"] == "open":
            f.add("ok", "TCP connection opens in %.1f ms" % r["ms"])
        elif r["state"] == "closed":
            f.add("bad", "connection refused: the host is up but nothing listens on port %d" % port,
                  "On the server: is the service running, and bound to this address? sudo netmedic sockets -l")
        elif r["state"] == "unreachable":
            f.add("bad", "the network rejected it: %s" % r["detail"], "A router or firewall at that address refuses this traffic.")
        else:
            others = [p for p in (22, 80, 443) if p != port and probe.tcp_check(ip, p, 1.0)["state"] in ("open", "closed")]
            if st.received or others:
                f.add("bad", "port %d is silently dropped while the host itself is up: a firewall blocks this port" % port,
                      "Check the host firewall (sudo netmedic firewall) and any firewall or security group in between.\n"
                      "Prove it with a test listener on the server: netmedic listen %d" % port)
            else:
                f.add("bad", "no answer at all from %s: the host is down or the path is cut" % ip)
    failed = (r and r["state"] == "filtered") or (not port and not st.received)
    if failed and not local and route["gateway"]:
        f.section("5. Where it stops")
        for mode in (["tcp"] if port else ["icmp"]):
            try:
                t = probe.trace(ip, mode, 25, 2, 1.0, port)
            except UserError as e:
                f.add("info", str(e))
                break
            if t["reached"]:
                f.add("info", "a trace does reach %s in %d hops" % (ip, t["hops"][-1]["ttl"]))
            else:
                f.add("bad" if not port else "info", trace_verdict(t, ip), "Ask whoever runs that device.")
    if not f.count("bad") and st.received and not local and (r is None or r["state"] == "open"):
        try:
            mtu = next(l["mtu"] for l in kernel.links() if l["name"] == route["iface"])
            m = probe.path_mtu(ip, min(mtu, 9000), 0.8)
            if m["blackhole"]:
                f.add("bad", "MTU BLACK HOLE above %d bytes: connections open, then hang on large data" % m["mtu"], "Details and fixes: netmedic mtu %s" % ip)
            elif m["mtu"]:
                f.add("ok", "path MTU is %d bytes" % m["mtu"])
        except (UserError, OSError, StopIteration):
            pass

    if r and r["state"] == "open" and not f.count("bad"):
        web = scheme or {443: "https", 8443: "https", 80: "http", 8080: "http"}.get(port)
        if web == "https":
            f.section("5. TLS")
            try:
                t = tls_inspect(ip, port, host, 5.0)
                problems = tls_problems(t)
                for p in problems:
                    f.add(*p)
                if not problems:
                    f.add("ok", "%s, certificate valid for %d more days" % (t["version"], t["days_left"]))
            except OSError as e:
                f.add("bad", "TLS failed: %s" % http_error(e))
        if web:
            f.section("6. HTTP" if web == "https" else "5. HTTP")
            shown = "[%s]" % host if ":" in host else host
            try:
                h = http_fetch("%s://%s:%d/" % (web, shown, port), 8.0, verify=False, ip=ip)
                f.add("bad" if h["status"] >= 500 else "ok", "server answers %d %s, first byte after %.0f ms" % (h["status"], h["reason"], h["first_byte_ms"]),
                      "The network is fine; the application on the server is failing.")
            except (OSError, http.client.HTTPException) as e:
                f.add("bad", "no valid HTTP reply: %s" % http_error(e), "The port is open, but what listens there is not a working web server.")
    data, code = summary(f, start, args.target)
    data.update(target=args.target, ip=ip, port=port)
    return data, code


def register(add):
    p = add("doctor", "Diagnose", "test everything from cable to HTTPS and name the root cause", cmd_doctor)
    p.add_argument("--offline", action="store_true", help="local network only: contact nothing on the internet")
    p.add_argument("--internet", default="1.1.1.1,8.8.8.8", help="addresses that prove internet access")
    p.add_argument("--port", type=int, default=443, help="TCP port to try on them")
    p.add_argument("--name", default="www.google.com", help="name to resolve and open over HTTPS")
    p.add_argument("--portal-url", default="http://connectivitycheck.gstatic.com/generate_204", help="URL that must answer 204")
    p.add_argument("--ntp", default="pool.ntp.org")
    p = add("check", "Diagnose", "why can't I reach this host, port or URL?", cmd_check)
    p.add_argument("target", help="host, host:port or URL")
    p.add_argument("port", nargs="?", type=int)
    p.add_argument("-4", dest="family", action="store_const", const=4, default=0)
    p.add_argument("-6", dest="family", action="store_const", const=6)
