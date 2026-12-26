"""The two automatic diagnoses: `doctor` (is my network OK?) and `check` (why can't I reach X?)."""
import http.client
import ipaddress
import os
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urljoin, urlsplit

from . import dns, health, kernel, probe, results, settings
from .cmd_app import http_error, http_fetch, sntp, tls_inspect, tls_problems
from .cmd_link import arp_probe, is_there
from .cmd_path import route_problems, trace_verdict
from .cmd_transport import service, socket_problems, tcp_problems
from .core import UserError, is_root, ui
from .privacy import display_target, safe_url, safe_values, url_parts
from .results import Findings

VIRTUAL = {"bridge", "veth", "dummy", "tun", "ipvlan", "macvlan", "vxlan", "gre", "ipip", "sit", "ip6tnl",
           "wireguard", "ifb", "nlmon", "vcan", "vrf", "gretap", "erspan", "ip6gre", "geneve", "netkit"}


# --- doctor --------------------------------------------------------------------------

def check_links(f, links, important):
    f.section("1. Link")
    wifi = kernel.wireless()
    physical = [l for l in links if not l["loopback"] and l["kind"] not in VIRTUAL and l["hwtype"] == 1]
    if not physical:                    # inside a container the "real" interface is one end of a veth pair
        physical = [l for l in links if l["kind"] in ("veth", "macvlan", "ipvlan") and not l["master"]]
    shown = [l for l in links if l in physical or l["name"] in important]
    if not shown:
        f.add("bad", "this host has no network interface besides loopback", "Check the driver: ip link; dmesg | grep -i eth", "LINK_NONE")
    any_up = any(l["admin_up"] and l["carrier"] for l in shown)
    for l in shown:
        name, s = l["name"], l["stats"]
        if not l["admin_up"]:
            f.add("info" if any_up else "bad", "%s is switched off" % name, "ip link set %s up" % name, "LINK_UNUSED" if any_up else "LINK_OFF", observed="off", expected="on")
            continue
        if not l["carrier"]:
            f.add("info" if any_up and name not in important else "bad", "%s has no carrier: no cable, dead port or dead peer" % name,
                  "Check the cable and the switch port (shutdown? err-disabled?).", "LINK_UNUSED" if any_up and name not in important else "LINK_NO_CARRIER",
                  observed="no carrier", expected="carrier")
            continue
        nic = kernel.nic_details(name)
        speed = "%d Mbit/s %s duplex" % (nic["speed"], nic["duplex"] or "?") if nic["speed"] else "up"
        before = len(f.items)
        if nic["duplex"] == "half":
            f.add("bad", "%s runs at half duplex: collisions and very slow transfers" % name, "Set both ends to auto-negotiate.", "LINK_HALF_DUPLEX", observed="half", expected="full")
        if nic["speed"] and nic["speed"] <= 100 and l["kind"] is None:
            f.add("warn", "%s negotiated only %d Mbit/s" % (name, nic["speed"]), "Often a damaged cable pair or an old switch port.", "LINK_SLOW",
                  observed="%d Mbit/s" % nic["speed"], expected="1000 Mbit/s or more")
        packets = s.get("rx_packets", 0) + s.get("tx_packets", 0)
        errors = s.get("rx_errors", 0) + s.get("tx_errors", 0)
        if errors > 10 and errors > packets * 1e-5:
            crc = s.get("rx_crc_errors", 0)
            f.add("bad" if errors > packets * 1e-3 else "warn", "%s has %d errors in %d packets%s" % (
                name, errors, packets, " (%d CRC)" % crc if crc else ""), "Replace the cable or SFP, then try another switch port.", "LINK_ERRORS",
                  observed="%d errors" % errors, expected="0")
        drops = s.get("rx_dropped", 0) + s.get("tx_dropped", 0)
        if drops > 100 and drops > packets * 0.01:
            f.add("warn", "%s dropped %d of %d packets" % (name, drops, packets), "Overload, small ring buffers (ethtool -G), or unwanted protocols.", "LINK_DROPS",
                  observed="%d dropped" % drops)
        if (l["carrier_changes"] or 0) > 20 and l["kind"] is None:
            f.add("warn", "%s has gone up or down %d times since boot" % (name, l["carrier_changes"]), "Loose cable, bad SFP, or power saving.", "LINK_FLAPPING",
                  observed="%d changes" % l["carrier_changes"])
        if l["qdisc"] == "netem":
            f.add("warn", "%s has a netem qdisc: something is deliberately adding delay or loss" % name, "tc qdisc del dev %s root" % name, "LINK_SHAPED")
        sig = wifi.get(name)
        if sig and sig["signal_dbm"] < -70:
            f.add("bad" if sig["signal_dbm"] < -80 else "warn", "%s Wi-Fi signal is weak: %d dBm" % (name, sig["signal_dbm"]), "Move closer to the access point.", "LINK_WIFI_WEAK",
                  observed="%d dBm" % sig["signal_dbm"], expected="-70 dBm or better")
        if len(f.items) == before:
            f.add("ok", "%s: %s, MTU %d, no significant errors" % (name, speed, l["mtu"]), code="LINK_OK")
        if name in important or "link_mbit" not in f.measured:
            f.measure(link_mbit=nic["speed"], link_errors=errors)
    for name, bond in kernel.bonds().items():
        down = [m for m, state in bond["members"].items() if state != "up"]
        if down:
            f.add("warn", "bond %s has lost %s: it still works, but without redundancy" % (name, ", ".join(down)),
                  "Check that cable and switch port before the remaining link fails too.", "LINK_BOND")
    return any_up


def check_addresses(f, addrs, links):
    f.section("2. Addressing")
    up = {l["name"] for l in links if l["admin_up"] and l["carrier"] and not l["loopback"]}
    v4 = [a for a in addrs if a["family"] == 4 and a["iface"] in up and not a["address"].startswith("169.254.")]
    v6 = [a for a in addrs if a["family"] == 6 and a["scope"] == "global" and a["iface"] in up]
    for a in addrs:
        if a["dadfailed"]:
            f.add("bad", "DUPLICATE IP: another device already uses %s (%s)" % (a["address"], a["iface"]), "Re-address one of the two.", "ADDR_DUPLICATE")
        if a["address"].startswith("169.254.") and a["iface"] in up and not any(b["iface"] == a["iface"] for b in v4):
            f.add("bad", "%s only has the self-assigned address %s: DHCP failed" % (a["iface"], a["address"]),
                  "Look for a DHCP server: sudo netmedic dhcp -i %s" % a["iface"], "ADDR_DHCP_FAILED", observed=a["address"])
    main = {l["name"] for l in links if l["kind"] not in VIRTUAL}
    for a in [a for a in v4 if a["iface"] in main] or v4:
        f.add("ok", "%s has %s/%d" % (a["iface"], a["address"], a["prefix"]), code="ADDR_OK")
    if not v4 and not v6 and not f.count("bad"):
        f.add("bad", "no usable IP address on any interface", "DHCP client not running? Look for a server: sudo netmedic dhcp", "ADDR_NONE")
    elif not v4 and v6:
        f.add("ok", "IPv6 only: no IPv4 address", code="ADDR_IPV6_ONLY")
    return v4, v6


def check_gateway(f, route, count=10):
    gw, iface = route["gateway"], route["iface"]
    limit = settings.current()["gateway_warn_ms"]
    f.section("4. Gateway")
    if not gw:
        f.add("ok", "default route goes straight out of %s (point-to-point, no gateway to test)" % iface, code="GATEWAY_NOT_NEEDED")
        return True
    st = probe.ping(gw, count, 0.1, 1.0)
    n = kernel.neighbour(gw)
    if st.received:
        f.measure(gateway_ms=st.avg, gateway_loss=st.loss, gateway_jitter_ms=st.jitter)
        if st.loss:
            f.add("bad" if st.loss >= 10 else "warn", "gateway %s loses %.0f%% of pings: the fault is on the local network" % (gw, st.loss),
                  "Cable, Wi-Fi, a switching loop or an overloaded router. Confirm: netmedic ping %s -c 100" % gw, "GATEWAY_LOSS",
                  observed="%.0f%% loss" % st.loss, expected="0% loss")
        if st.avg > limit:
            f.add("warn", "gateway %s is slow: %.0f ms on average" % (gw, st.avg), "Wi-Fi interference or an overloaded router; a LAN should be under 5 ms.", "GATEWAY_SLOW",
                  observed="%.0f ms" % st.avg, expected="under %d ms" % limit)
        elif not st.loss:
            f.add("ok", "gateway %s answers in %.1f ms, no loss" % (gw, st.avg), code="GATEWAY_OK", observed="%.1f ms" % st.avg)
    elif n and n["mac"] and is_there(gw, iface) is not False:
        f.add("info", "gateway %s (%s) is present but ignores ping, which is common" % (gw, n["mac"]), code="GATEWAY_SILENT")
        f.passed("gateway", "The router is there; it ignores ping")
    else:
        f.add("bad", "gateway %s does not answer ARP: nothing at that address on %s" % (gw, iface),
              "Wrong gateway address or VLAN, or the router is down. See who is there: netmedic sweep", "GATEWAY_DOWN",
              observed="no ARP answer", expected="an answer")
        return False
    if is_root() and ":" not in gw and n and n["mac"]:
        try:
            macs = {m for m, _ in arp_probe(iface, gw, 2, 0.6)}
        except (UserError, OSError):
            macs = set()
        if len(macs) > 1:
            f.add("bad", "DUPLICATE IP: %d devices claim to be the gateway %s (%s)" % (len(macs), gw, ", ".join(sorted(macs))),
                  "Another device took the router's address, or someone is ARP spoofing.", "GATEWAY_DUPLICATE", observed="%d devices" % len(macs), expected="1 device")
    return True


def check_internet(f, targets, port, count=10, mtu_too=True):
    s = settings.current()
    f.section("5. Internet")

    def one(ip):
        return ip, probe.ping(ip, count, 0.1, 1.5), probe.tcp_check(ip, port, 3.0)
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(one, targets))
    alive = [r for r in results if r[1].received or r[2]["state"] in ("open", "closed")]
    if not alive:
        try:
            t = probe.trace(targets[0], queries=2, max_hops=20)
            why = trace_verdict(t, targets[0])
        except UserError as e:
            why = str(e)
        f.add("bad", "nothing on the internet answers (tried %s)" % ", ".join(targets), "Trace: %s.\nIf that is your own router, its uplink or NAT is down; if not, call the provider." % why, "INTERNET_DOWN",
              observed="no answer", expected="an answer")
        return None
    pinged = [r for r in alive if r[1].received]
    if not pinged:
        f.add("warn", "TCP works but ping is blocked by a firewall; that is fine for most uses", code="INTERNET_PING_BLOCKED")
    elif all(r[1].loss >= s["loss_bad_percent"] for r in pinged):
        best = min(pinged, key=lambda r: r[1].loss)
        f.add("bad", "%.0f%% packet loss to the internet" % best[1].loss, "Find the hop where it starts: netmedic mtr %s" % best[0], "INTERNET_LOSS",
              observed="%.0f%% loss" % best[1].loss, expected="0% loss")
        f.measure(internet_ms=best[1].avg, internet_loss=best[1].loss, internet_jitter_ms=best[1].jitter)
    else:
        best = min(pinged, key=lambda r: (r[1].loss, r[1].avg))
        st, slow = best[1], best[1].avg > s["latency_warn_ms"]
        if st.loss:
            f.add("warn", "%.0f%% packet loss to %s" % (st.loss, best[0]), "Confirm with more packets: netmedic mtr %s" % best[0], "INTERNET_LOSS", observed="%.0f%% loss" % st.loss, expected="0% loss")
        f.add("warn" if slow else "ok", "%s answers in %.1f ms%s" % (best[0], st.avg, "; that is high latency" if slow else ""), code="INTERNET_SLOW" if slow else "INTERNET_OK",
              observed="%.0f ms" % st.avg, expected="under %d ms" % s["latency_warn_ms"])
        if st.jitter > s["jitter_warn_ms"]:
            f.add("warn", "the delay to %s varies by %.0f ms" % (best[0], st.jitter), "Usually a full line or Wi-Fi. Find the hop: netmedic mtr %s" % best[0], "INTERNET_JITTER",
                  observed="%.0f ms jitter" % st.jitter, expected="under %d ms" % s["jitter_warn_ms"])
        f.measure(internet_ms=st.avg, internet_loss=st.loss, internet_jitter_ms=st.jitter)
    if not any(r[2]["state"] in ("open", "closed") for r in results):
        f.add("bad", "ping works but TCP port %d is blocked everywhere" % port, "An outbound firewall or a mandatory proxy.", "INTERNET_WEB_BLOCKED")
    clean = [r[0] for r in pinged if not r[1].loss]
    if clean and mtu_too:                # with loss on the path, an MTU search would see false black holes
        ip = clean[0]
        try:
            r = kernel.route_get(ip)
            mtu = next(l["mtu"] for l in kernel.links() if l["name"] == r["iface"])
            m = probe.path_mtu(ip, min(mtu, 9000), 1.0)
        except (UserError, OSError, StopIteration):
            m = None
        if m and m["blackhole"]:
            f.add("bad", "MTU BLACK HOLE: packets above %d bytes vanish silently, so large transfers hang" % m["mtu"],
                  "Allow ICMP type 3 code 4 on the path, clamp TCP MSS to %d, or: ip link set %s mtu %d" % (m["mtu"] - 40, r["iface"], m["mtu"]), "MTU_BLACK_HOLE",
                  observed="%d bytes" % m["mtu"], expected="%d bytes, or an ICMP message" % mtu)
        elif m and m["mtu"]:
            f.add("ok", "path MTU is %d bytes" % m["mtu"], code="MTU_OK")
    return alive[0][0]


def check_dns(f, name, internet):
    s = settings.current()
    f.section("6. DNS")
    servers = dns.resolvers()
    if not servers:
        f.add("bad", "no nameserver in /etc/resolv.conf", "Set one through your network manager, for example 1.1.1.1.", "DNS_NONE_SET")
        return False
    for ip, where in [x for x in servers if not dns.permitted(x[0])]:
        f.add("warn", "%s (%s) was not asked: the DNS policy of netmedic does not allow it" % (ip, where), "Add it to the approved DNS servers in the settings, or remove it from this host.", "DNS_NOT_ALLOWED")
    servers = [x for x in servers if dns.permitted(x[0])]
    with ThreadPoolExecutor(8) as pool:
        answers = list(zip(servers, pool.map(lambda x: dns.ask_address(x[0], name), servers)))
    good = [a for _, a in answers if a[1]]
    for (ip, where), (kind, usable, words, took) in answers:
        if usable:
            slow = took > s["dns_warn_ms"]
            f.add("warn" if slow else "ok", "%s (%s) resolves %s in %.0f ms%s" % (ip, where, name, took, "; that is slow" if slow else ""), code="DNS_SLOW" if slow else "DNS_OK",
                  observed="%.0f ms" % took, expected="under %d ms" % s["dns_warn_ms"])
        elif kind in ("empty", "missing"):
            f.add("warn" if good else "bad", "%s (%s) answers, but has no usable address for %s: %s" % (ip, where, name, words),
                  "A DNS filter, split DNS, or a server without access to the internet. Compare: netmedic dns %s @%s" % (name, ip), "DNS_NO_ADDRESS", observed=words, expected="an address")
        else:
            f.add("warn" if good else "bad", "%s (%s) fails: %s" % (ip, where, words),
                  "Every lookup waits for this dead server first: remove it or fix it." if good else None, "DNS_ONE_DEAD" if good else "DNS_FAILED", observed=words, expected="an address")
    if good:
        f.measure(dns_ms=good[0][3])
    took, error = system_lookup(name, 12)
    if error:
        fix = "The network itself works, only name resolution is broken. Test another resolver: netmedic dns %s @1.1.1.1" % name if internet else None
        f.add("bad", "applications cannot resolve %s: %s" % (name, error), fix, "DNS_FAILED", observed=error, expected="an address")
        return False
    if took > 2:
        f.add("warn", "applications wait %.1f s for a name lookup" % took, "Usually a dead first nameserver in /etc/resolv.conf.", "DNS_SLOW", observed="%.1f s" % took, expected="under 2 s")
    elif not answers:
        f.add("ok", "applications resolve %s in %.0f ms" % (name, took * 1000), code="DNS_OK")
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
        f.problem(p, "TCP_TROUBLE")
    ct = kernel.conntrack()
    if ct and ct[0] > 0.8 * ct[1]:
        f.add("bad" if ct[0] > 0.95 * ct[1] else "warn", "connection tracking table is nearly full: %d of %d" % ct,
              "New connections get dropped. sysctl -w net.netfilter.nf_conntrack_max=%d" % (ct[1] * 4), "TCP_TABLE_FULL",
              observed="%d" % ct[0], expected="under %d" % (ct[1] * 0.8))
    if len(f.items) == n:
        f.add("ok", "no abnormal retransmits, queue overflows or socket leaks", code="TCP_OK")


def check_portal(f, url):
    """Does the plain web answer for itself, or does somebody sit in between?"""
    try:
        r = http_fetch(url, 6.0)
    except (OSError, UserError, http.client.HTTPException) as e:
        f.add("warn", "HTTP test failed: %s" % http_error(e), None, "PORTAL_UNKNOWN", observed=http_error(e))
        return
    if r["status"] == 204 or (r["status"] == 200 and not r["bytes"]):
        f.add("ok", "plain HTTP works and no captive portal is in the way", code="PORTAL_NONE")
        return
    where = next((v for k, v in r["headers"] if k.lower() == "location"), None)
    f.add("bad", "CAPTIVE PORTAL or proxy: web requests are intercepted (got %d%s)" % (r["status"], " to " + safe_url(where) if where else ""),
          "Open a browser and sign in to the network.", "PORTAL_FOUND", observed="status %d" % r["status"], expected="status 204")


def check_https(f, name):
    """One known website, to prove that secure connections work. What the site answers matters less here than that it does."""
    try:
        r = http_fetch("https://%s/" % name, 8.0, method="HEAD")
    except (OSError, UserError, http.client.HTTPException) as e:
        kind = results.classify_response(error=e)["kind"]
        f.add("bad", "HTTPS to %s fails: %s" % (name, http_error(e)), "TLS inspection, a wrong clock, or a firewall: netmedic tls %s" % name,
              "TLS_UNTRUSTED" if isinstance(e, results.ssl.SSLCertVerificationError) else "WEB_TEST_FAILED", observed=http_error(e), expected="a secure connection",
              confidence="confirmed" if kind == "certificate" else None)
        return
    c = results.classify_response(r["status"])
    f.measure(web_ms=r["total_ms"])
    if c["kind"] == "server":
        f.add("warn", "HTTPS to %s works, but the site itself answers %d (%s)" % (name, r["status"], c["label"]), "The network is fine. Try another test website: netmedic doctor --name NAME", c["code"],
              observed="status %d" % r["status"], expected="status below 500")
    else:
        f.add("ok", "HTTPS to %s works (%s, %.0f ms)" % (name, r["tls"], r["total_ms"]), code="WEB_OK", observed="status %d" % r["status"])


def check_clock(f, server):
    try:
        off = sntp(probe.lookup(server))["offset"]
        far = abs(off) >= 60
        f.add("bad" if far else "warn" if abs(off) >= 2 else "ok", "clock is %.2f s %s" % (abs(off), "behind" if off > 0 else "ahead"),
              ("A wrong clock breaks TLS, Kerberos and one-time codes" if far else "Logs do not line up with other systems, and it may drift further") + ": timedatectl set-ntp true",
              "CLOCK_WRONG" if far else "CLOCK_OFF" if abs(off) >= 2 else "CLOCK_OK", observed="%.2f s" % abs(off), expected="under 2 s")
    except (UserError, OSError):
        f.add("info", "could not check the clock: NTP (UDP 123) got no answer", code="CLOCK_UNKNOWN")


def check_ipv6(f, v6, routes):
    default = [r for r in routes if r["family"] == 6 and r["dst"] == "default"]
    public = [a for a in v6 if ipaddress.ip_address(a["address"]).is_global]
    if not public or not default:
        return
    if probe.tcp_check("2606:4700:4700::1111", 443, 3.0)["state"] == "open":
        f.add("ok", "IPv6 internet works", code="IPV6_OK")
    else:
        f.add("warn", "IPv6 is configured but does not work, which delays every new connection", "Fix the IPv6 uplink, or stop advertising it on this network.", "IPV6_BROKEN")


PARTS = ("internet", "ipv6", "dns", "transport", "web", "clock")
STEPS = [("link", "Checking the network connection", "local"), ("address", "Checking the network address", "local"), ("gateway", "Checking the router", "gateway"),
         ("internet", "Checking internet access", "internet"), ("dns", "Checking website name lookup", "dns"), ("transport", "Checking the connections of this server", "host"),
         ("web", "Checking website connectivity", "destination"), ("clock", "Checking the clock", "host")]


def doctor_steps(offline, parts=PARTS):
    skip = {"internet", "dns", "web", "clock"} if offline else {p for p in PARTS if p not in parts}
    return [s for s in STEPS if s[0] not in skip]


def doctor(f, offline, internet, port, name, portal_url, ntp, parts=PARTS, pings=10, planned=False):
    """Test everything from the cable up, in the order in which one thing depends on the other."""
    if not planned:
        f.plan(doctor_steps(offline, parts))
    f.path, f.site = ["host", "local", "gateway"] + ([] if offline else ["internet", "dns", "destination"]), name
    counters = kernel.proto_counters()
    try:
        links, addrs, routes, blind = kernel.links(), kernel.addresses(), kernel.routes(), None
    except kernel.Blocked as e:                            # what this server is connected to cannot be seen, but the way through it can still be tried
        links, addrs, routes, blind = [], [], [], str(e)
    before = {l["name"]: l["stats"] for l in links}
    defaults = sorted((r for r in routes if r["dst"] == "default" and r["type"] == "unicast"), key=lambda r: (r["family"], r["metric"]))
    important = {r["iface"] for r in defaults}

    def new_errors():
        for l in kernel.links() if not blind else ():
            new = sum(l["stats"].get(k, 0) - before.get(l["name"], {}).get(k, 0) for k in ("rx_errors", "tx_errors"))
            if new > 0:
                f.layer = "1. Link"
                f.add("bad", "%s gained %d errors during this test: the fault is happening now" % (l["name"], new), "Replace the cable or SFP first.", "LINK_ERRORS_NOW", observed="%d errors" % new, expected="0")

    def skip(why):
        f.finish_step()
        f.section("Later checks")
        f.add("skip", "skipped, because " + why, code="STEP_SKIPPED")
    try:
        f.step("link")
        if blind:
            f.section("1. Link")
            f.add("skip", "the cable, the address and the router were not tested: %s" % blind, code="HOST_BLOCKED")
            v6 = None
        elif not check_links(f, links, important):
            return skip("no link is up")
        if not blind:
            f.step("address")
            v4, v6 = check_addresses(f, addrs, links)
            f.step("gateway")
            f.section("3. Routing")
            for p in route_problems(routes):
                f.problem(p, "ROUTE_AMBIGUOUS")
        if blind:
            pass
        elif not defaults:
            f.add("info" if offline else "bad", "no default route: only directly connected networks can be reached",
                  "DHCP did not supply a gateway, or: ip route add default via <router>", "ROUTE_LOCAL_ONLY" if offline else "ROUTE_NONE")
        else:
            r = defaults[0]
            f.add("ok", "default route via %s on %s" % (r["gateway"] or "(direct)", r["iface"]), code="ROUTE_OK")
            if not check_gateway(f, r, pings):
                return skip("the gateway is unreachable")
        if offline:
            if "transport" in parts:
                f.step("transport")
                check_transport(f, counters)
            return None
        if not defaults and not blind:
            return skip("there is no way out of this network")
        found = dns_ok = None
        if "internet" in parts:
            f.step("internet")
            found = check_internet(f, internet, port, pings)
            if found and blind:
                for stage in ("local", "gateway"):
                    f.passed(stage, "Traffic to the internet passed through it")
            if found and "ipv6" in parts and not blind:
                check_ipv6(f, v6, routes)
        if "dns" in parts:
            f.step("dns")
            dns_ok = check_dns(f, name, found)
        if "transport" in parts:
            f.step("transport")
            check_transport(f, counters)
        lossy = f.has("GATEWAY_LOSS") or f.has("INTERNET_LOSS", severity="bad")
        if ("web" in parts or "clock" in parts) and (found or "internet" not in parts):
            f.step("web" if "web" in parts else "clock")
            f.section("8. Web and time")
            if lossy:
                f.add("skip", "skipped, because packet loss would spoil the result", code="WEB_SKIPPED")
                return None
            proxies = {k: v for k, v in os.environ.items() if k.lower() in ("http_proxy", "https_proxy", "all_proxy") and v}
            if proxies:
                f.add("info", "proxy variables are set: " + ", ".join(sorted(proxies)), code="HOST_PROXY")
            if dns_ok is False:
                f.add("skip", "skipped, because names do not resolve", code="WEB_SKIPPED")
                return None
            if "web" in parts:
                check_portal(f, portal_url)
                check_https(f, name)
            if "clock" in parts:
                f.step("clock")
                check_clock(f, ntp)
        return None
    finally:
        f.finish_step()
        new_errors()


def cmd_doctor(args):
    f = Findings("doctor")
    offline = args.offline or settings.current()["offline"]
    doctor(f, offline, args.internet.split(","), args.port, args.name, args.portal_url, args.ntp)
    return conclude(f, "the network", "Complete health check", scored=True, offline=offline, good=("The network works", "Every part that was tested works from this server."))


def conclude(f, subject, title, target=None, scored=False, offline=False, good=None, extra=None):
    """Print the verdict, and return (the complete result, exit code)."""
    f.finish_plan()
    bad, warn, worst = f.count("bad"), f.count("warn"), f.worst()
    ui.head("Verdict (%.0f s)" % (time.time() - f.started))
    if bad:
        ui.item("bad", "START HERE: " + worst["text"], worst["fix"])
        if bad > 1:
            ui.item("info", "%d other failure%s may be a consequence of that one" % (bad - 1, "s" if bad > 2 else ""))
    elif warn:
        ui.item("warn", "%s works, with %d thing%s to look at" % (subject, warn, "s" if warn > 1 else ""))
    elif f.status() == results.INCOMPLETE:
        ui.item("info", "%s could not be tested completely" % subject)
    else:
        ui.item("ok", "the network is healthy" if subject == "the network" else subject + " works")
    points = health.score(f.items, f.measured, offline) if scored and settings.current()["score"] else None
    if points and points["score"] is not None:
        ui.line("  health score: %d of 100" % points["score"])
        for d in points["deductions"]:
            ui.line("    -%.0f  %s: %s" % (d["points"], d["part"], d["why"]), "dim")
    result = results.build(f, title, target or getattr(f, "site", None), points, good)
    if not target:
        result["target"] = None
    result.update(healthy=not bad, root_cause=worst if bad else None)
    result.update(safe_values(extra or {}))
    ui.event("result", data=result)
    return result, 1 if bad else 0


# --- check ---------------------------------------------------------------------------------

def refuse_nothing(host, ips, port, scheme):
    """The guard of an unrestricted run: every destination may be tested."""


def only_approved(host, ips, port, scheme):
    """The guard for standard users: approved destinations and, if the administrator allows it, public websites."""
    if settings.approved(host, ips):
        return
    public = bool(ips) and all(ipaddress.ip_address(ip.split("%")[0]).is_global for ip in ips)
    if settings.current()["website_access"] == "public" and public and scheme in ("http", "https") and port in (80, 443):
        return
    raise UserError("%s is not an approved destination. Ask your administrator to approve it or to save it as a service." % host)


def split_target(text, port=None):
    """(host, port, scheme or None, path or None) of a host, host:port or URL."""
    scheme, place, path = url_parts(text)
    if scheme and scheme not in ("http", "https"):
        scheme = path = None
    elif not scheme and ("/" in place or "?" in place):           # an address without https://, as people type it
        scheme, place, path = url_parts("https://" + text)
    host, port = probe.parse_target(place, port or {"https": 443, "http": 80}.get(scheme))
    return host, port, scheme, path


CHECK_STEPS = [("name", "Finding the address", "dns"), ("route", "Finding the way", "gateway"), ("reach", "Checking whether it answers", "destination"),
               ("port", "Opening a connection", "destination"), ("tls", "Checking the certificate", "destination"), ("http", "Opening the page", "destination")]


def check_steps(port, scheme):
    web = scheme or WEB_PORTS.get(port)
    return [s for s in CHECK_STEPS if not (s[0] == "port" and not port or s[0] == "tls" and web != "https" or s[0] == "http" and not web)]


WEB_PORTS = {443: "https", 8443: "https", 80: "http", 8080: "http"}


def check_target(f, host, port=None, scheme=None, path=None, family=0, all_addresses=False, guard=refuse_nothing, timeout=3.0, expected="", contains="", tests=None, slow_ms=3000):
    """Follow one connection from name to application and say where it breaks. Returns the address used, or None."""
    want = lambda name: tests is None or name in tests
    f.step("name")
    f.section("1. Name")
    f.path = ["host", "local", "gateway", "internet", "dns", "destination"]
    try:
        ips = probe.lookup(host, family, want_all=True)
    except UserError as e:
        servers = dns.second_opinions(host)
        ask = lambda x: dns.ask_address(x[0], host, tries=1) if not family else dns.evaluate(_try_query(x[0], host, family), "AAAA" if family == 6 else "A")
        with ThreadPoolExecutor(8) as pool:
            verdicts = list(zip(servers, pool.map(ask, servers)))
        unknown = bool(verdicts) and all(v[0] in ("missing", "empty") for _, v in verdicts)
        f.add("bad", str(e), "DNS works, but this name has no address: check the spelling, or whether it only exists in your internal DNS." if unknown else
              "Look at the resolvers: netmedic doctor, or netmedic dns %s --compare" % host, "DNS_NAME_UNKNOWN" if unknown else "DNS_NAME_FAILED", observed="no address", expected="an address")
        for (ip, label), v in verdicts:
            f.add("info", "%s (%s) says: %s" % (ip, label, v[2]), code="DNS_ANSWER")
        return None
    guard(host, ips, port, scheme)
    named = ips != [host.strip("[]")]
    if named:
        f.add("ok", "%s is %s" % (host, ", ".join(ips[:4])), code="DNS_NAME_OK", observed=", ".join(ips[:8]))
        hosts = [l.split("#")[0].split() for l in (kernel.read_file("/etc/hosts", "") or "").splitlines()]
        if any(host in h[1:] for h in hosts if h) and host != "localhost":
            f.add("warn", "%s comes from /etc/hosts, not from DNS" % host, "If that entry is outdated, this host alone goes to the wrong place.", "DNS_HOSTS_FILE")
    else:
        f.add("ok", "%s is an address, so no DNS is involved" % host, code="DNS_NAME_IS_ADDRESS")
        f.path.remove("dns")
    ip = ips[0]

    f.step("route")
    f.section("2. Route")
    route, blind = None, False
    for candidate in ips:
        try:
            route = kernel.route_get(candidate)
            ip = candidate
            break
        except kernel.Blocked as e:
            route = {"iface": None, "gateway": None, "source": None}
            blind = True
            f.add("info", "the route was not looked up: %s" % e, code="HOST_BLOCKED")
            break
        except OSError as e:
            last = candidate == ips[-1]
            f.add("bad" if last else "info", "no route to %s: %s" % (candidate, e.strerror), "See: netmedic route", "TARGET_NO_ROUTE" if last else "TARGET_ADDRESS")
    if not route:
        return None
    if len(ips) > 1:
        f.add("info", "testing %s" % ip, code="TARGET_ADDRESS")
    local = any(a["address"] == ip for a in kernel.attempt(kernel.addresses)) or blind and ipaddress.ip_address(ip.split("%")[0]).is_loopback
    if not blind:
        f.add("ok", "leaves by %s from %s, next hop %s" % (route["iface"], route["source"], route["gateway"] or "this host itself" if local else route["gateway"] or "direct"), code="TARGET_ROUTE")
    outside = ipaddress.ip_address(ip.split("%")[0]).is_global
    if local:
        f.path = [x for x in f.path if x in ("host", "dns", "destination")]
    elif not route["gateway"] and not blind:
        f.path = [x for x in f.path if x not in ("gateway", "internet")]
    elif not outside:
        f.path.remove("internet")

    def answered():
        why = "Traffic to the destination passed through it"
        for stage in ("local", "gateway", "internet"):
            f.passed(stage, why)

    f.step("reach")
    f.section("3. Reachability")
    hop = route["gateway"] or ip
    st = probe.ping(ip, 5, 0.2, 1.5) if want("ping") or not port else probe.PingStats(ip)
    n = None if local else kernel.attempt(kernel.neighbour, hop)
    dead_hop = bool(n) and n["state"] in ("FAILED", "INCOMPLETE")
    if st.received:
        answered()
        f.measure(target_ms=st.avg, target_loss=st.loss, target_jitter_ms=st.jitter)
        if st.loss:
            f.add("warn", "ping loses %.0f%%" % st.loss, "Find the hop: netmedic mtr %s" % ip, "TARGET_LOSS", observed="%.0f%% loss" % st.loss, expected="0% loss")
        else:
            f.add("ok", "ping answers in %.1f ms" % st.avg, code="TARGET_OK", observed="%.1f ms" % st.avg)
    elif dead_hop:
        f.add("bad", "%s does not answer ARP on %s" % ("the gateway " + hop if route["gateway"] else hop, route["iface"]),
              "It is down, on another VLAN, or the address is wrong.", "GATEWAY_DOWN" if route["gateway"] else "TARGET_ABSENT", observed="no ARP answer", expected="an answer")
        return None
    elif st.sent:
        detail = "; ".join(sorted(set(st.errors))[:2])
        f.add("info" if port and not detail else "warn", "no ping reply%s" % (": " + detail if detail else "; many hosts ignore ping, so this alone proves nothing"),
              code="TARGET_REJECTED" if detail else "TARGET_NO_PING", observed=detail or "no reply")

    r = None
    if port:
        f.step("port")
        f.section("4. Port %d%s" % (port, " (%s)" % service(port) if service(port) else ""))
        r = probe.tcp_check(ip, port, timeout)
        if len(ips) > 1 and (all_addresses or r["state"] != "open"):
            compare_addresses(f, [x for x in ips if x != ip], port, r, timeout)
        if r["state"] in ("open", "closed"):
            answered()
        if r["state"] == "open":
            f.measure(connect_ms=r["ms"])
            f.add("ok", "TCP connection opens in %.1f ms" % r["ms"], code="PORT_OPEN", observed="open")
        elif r["state"] == "closed":
            f.add("bad", "connection refused: the host is up but nothing listens on port %d" % port,
                  "On the server: is the service running, and bound to this address? sudo netmedic sockets -l", "PORT_CLOSED", observed="refused", expected="open")
        elif r["state"] == "unreachable":
            f.add("bad", "the network rejected it: %s" % r["detail"], "A router or firewall at that address refuses this traffic.", "PORT_REJECTED", observed=r["detail"], expected="open")
        else:
            if st.received or [p for p in (22, 80, 443)[guard is not refuse_nothing:] if p != port and probe.tcp_check(ip, p, 1.0)["state"] in ("open", "closed")]:
                f.add("bad", "port %d is silently dropped while the host itself is up: a firewall blocks this port" % port,
                      "Check the host firewall (sudo netmedic firewall) and any firewall or security group in between.\n"
                      "Prove it with a test listener on the server: netmedic listen %d" % port, "PORT_BLOCKED", observed="no answer", expected="open")
            else:
                f.add("bad", "no answer at all from %s: the host is down or the path is cut" % ip, None, "TARGET_DOWN", observed="no answer", expected="open")
    elif all_addresses and len(ips) > 1:
        compare_addresses(f, [x for x in ips if x != ip], None, {"state": "open" if st.received else "filtered"}, timeout)
    failed = (r and r["state"] == "filtered") or (not port and not st.received)
    if failed and not local and (route["gateway"] or blind):
        f.section("5. Where it stops")
        try:
            t = probe.trace(ip, "tcp" if port else "icmp", 25, 2, 1.0, port)
            if t["reached"]:
                f.add("info", "a trace does reach %s in %d hops" % (ip, t["hops"][-1]["ttl"]), code="TARGET_TRACE")
            else:
                f.add("bad" if not port else "info", trace_verdict(t, ip), "Ask whoever runs that device.", "TARGET_DOWN" if not port else "TARGET_TRACE")
        except UserError as e:
            f.add("info", str(e), code="TARGET_TRACE")
    if not f.count("bad") and st.received and not local and (r is None or r["state"] == "open"):
        try:
            mtu = next(l["mtu"] for l in kernel.links() if l["name"] == route["iface"])
            m = probe.path_mtu(ip, min(mtu, 9000), 0.8)
            if m["blackhole"]:
                f.add("bad", "MTU BLACK HOLE above %d bytes: connections open, then hang on large data" % m["mtu"], "Details and fixes: netmedic mtu %s" % ip, "MTU_BLACK_HOLE")
            elif m["mtu"]:
                f.add("ok", "path MTU is %d bytes" % m["mtu"], code="MTU_OK")
        except (UserError, OSError, StopIteration):
            pass

    web = scheme or WEB_PORTS.get(port)
    if r and r["state"] == "open" and web and not f.count("bad"):
        if web == "https" and want("tls"):
            f.step("tls")
            f.section("5. TLS")
            try:
                t = tls_inspect(ip, port, host, max(5.0, timeout))
                problems = tls_problems(t)
                for p in problems:
                    f.problem(p, "TLS_UNTRUSTED")
                if not problems:
                    f.add("ok", "%s, certificate valid for %d more days" % (t["version"], t["days_left"]), code="TLS_OK", observed="%d days left" % t["days_left"])
            except OSError as e:
                f.add("bad", "TLS failed: %s" % http_error(e), None, "TLS_HANDSHAKE", observed=http_error(e))
        if want("http"):
            f.step("http")
            f.section("6. HTTP" if web == "https" else "5. HTTP")
            check_page(f, web, host, port, path, ip, family, guard, max(8.0, timeout), expected, contains, slow_ms)
    return ip


def _try_query(server, name, family):
    try:
        return dns.query(server, name, "AAAA" if family == 6 else "A", 2.0)
    except dns.DnsError as e:
        return e


def compare_addresses(f, ips, port, first, timeout):
    """Try the other addresses of a name: does only a part of the service work?"""
    def one(ip):
        try:
            kernel.route_get(ip)
        except kernel.Blocked:
            pass
        except OSError:
            return None                              # this host has no way there, for example no IPv6: says nothing about the server
        if port:
            return probe.tcp_check(ip, port, timeout)["state"] == "open"
        return bool(probe.ping(ip, 3, 0.2, 1.5).received)
    with ThreadPoolExecutor(8) as pool:
        tested = list(zip(ips[:16], pool.map(one, ips[:16])))
    good, bad, unknown = [i for i, ok in tested if ok], [i for i, ok in tested if ok is False], [i for i, ok in tested if ok is None]
    if unknown:
        f.add("info", "not tested, because this host has no route there: %s" % ", ".join(unknown), code="TARGET_ADDRESS")
    if first["state"] == "open" and bad:
        f.add("warn", "PARTIAL FAILURE: %d of %d addresses do not answer: %s" % (len(bad), len(good) + len(bad) + 1, ", ".join(bad)),
              "Some visitors reach a dead server. Remove these addresses from DNS or repair the servers.", "TARGET_PARTIAL", observed="%d of %d work" % (len(good) + 1, len(good) + len(bad) + 1), expected="all")
    elif first["state"] != "open" and good:
        f.add("bad", "PARTIAL FAILURE: other addresses of this name do answer: %s" % ", ".join(good),
              "Only some of the servers behind this name are broken. Remove the dead address from DNS or repair it.", "TARGET_PARTIAL", observed="%d of %d work" % (len(good), len(good) + len(bad) + 1), expected="all")
    elif first["state"] == "open" and good:
        f.add("ok", "all %d tested addresses accept connections" % (len(good) + 1), code="TARGET_ALL_OK")


def check_page(f, web, host, port, path, ip, family, guard, timeout, expected, contains, slow_ms):
    """Request the page that was asked for, follow its redirects, and tell the network from the application."""
    shown = "[%s]" % host if ":" in host else host
    url = first = "%s://%s%s%s" % (web, shown, "" if port == {"https": 443, "http": 80}[web] else ":%d" % port, path or "/")
    asked = bool(path and path.split("?")[0].strip("/"))
    seen = set()
    for _ in range(8):
        same = urlsplit(url)[:2] == urlsplit(first)[:2]
        try:
            if same:
                h = http_fetch(url, timeout, verify=False, ip=ip)
            else:
                u = urlsplit(url)
                there = u.port or (443 if u.scheme == "https" else 80)
                addresses = probe.lookup(u.hostname or "", family, want_all=True)
                try:
                    guard(u.hostname, addresses, there, u.scheme)
                except UserError:
                    f.add("info", "it forwards to %s, which may not be tested from here" % safe_url(url), code="WEB_REDIRECT_UNTESTED")
                    return
                h = http_fetch(url, timeout, ip=addresses[0])
        except UserError as e:
            f.add("bad", "it forwards to %s, but: %s" % (safe_url(url), e), None, "WEB_NO_CONNECTION")
            return
        except (OSError, http.client.HTTPException) as e:
            c = results.classify_response(error=e)
            f.add("bad", "no valid HTTP reply%s: %s" % ("" if same else " from " + safe_url(url), http_error(e)),
                  "The port is open, but what listens there is not a working web server." if same else None, c["code"], observed=http_error(e), expected="an HTTP answer")
            return
        seen.add(url)
        where = next((v for k, v in h["headers"] if k.lower() == "location"), None)
        if not (300 <= h["status"] < 400 and where) or results.accepts(expected, h["status"]):
            break
        url = urljoin(url, where)
        f.add("ok", "server answers %d %s and forwards to %s" % (h["status"], h["reason"], safe_url(url)), code="WEB_REDIRECT", observed="status %d" % h["status"])
        if url in seen:
            f.add("bad", "redirect loop: it forwards back to %s" % safe_url(url), "Often a wrong HTTPS or proxy setting of the web application.", "WEB_REDIRECT_LOOP")
            return
    else:
        f.add("bad", "redirect loop: gave up after 8 redirects", "Often a wrong HTTPS or proxy setting of the web application.", "WEB_REDIRECT_LOOP")
        return
    c = results.classify_response(h["status"], asked_for_page=asked)
    code, severity, label = c["code"], c["severity"], c["label"]
    if expected:
        good = results.accepts(expected, h["status"])
        code, severity = ("WEB_EXPECTED", "ok") if good else (code if severity != "ok" else "WEB_UNEXPECTED", "bad")
    f.measure(page_status=h["status"], first_byte_ms=h["first_byte_ms"], page_ms=h["total_ms"])
    f.add(severity, "server answers %d %s, first byte after %.0f ms%s" % (h["status"], h["reason"], h["first_byte_ms"], "" if c["kind"] == "success" else " (%s)" % label),
          {"server": "The network is fine; the application on the server is failing.", "denied": "The network is fine; the server refuses this request.",
           "missing": "The network is fine; the server has no such page.", "limited": "The network is fine; the server limits requests from here."}.get(c["kind"]),
          code, observed="status %d" % h["status"], expected="status " + (expected or "200-399"))
    if contains and severity == "ok":
        found = contains.lower().encode() in h["body"].lower()
        f.add("ok" if found else "bad", "the page %s the expected text" % ("contains" if found else "does not contain"), None, "WEB_EXPECTED" if found else "WEB_UNEXPECTED",
              observed="text %sfound" % ("" if found else "not "), expected="text %r" % contains[:60])
    if severity == "ok" and h["first_byte_ms"] > slow_ms:
        f.add("warn", "the server takes %.1f s before it answers" % (h["first_byte_ms"] / 1000), "The network is fine; the application is slow. Details: netmedic http %s" % safe_url(url), "WEB_SLOW",
              observed="%.0f ms" % h["first_byte_ms"], expected="under %d ms" % slow_ms)


def cmd_check(args):
    f = Findings("check")
    host, port, scheme, path = split_target(args.target, args.port)
    f.target = display_target(args.target)
    f.plan(check_steps(port, scheme))
    ip = check_target(f, host, port, scheme, path, args.family, args.all_addresses)
    data, code = conclude(f, f.target, "Connection test", f.target, good=("%s works" % f.target, "The connection from this server was tested step by step, and every step works."))
    data.update(target=f.target, ip=ip, port=port)
    return data, code


def register(add):
    p = add("doctor", "Diagnose", "test everything from cable to HTTPS and name the root cause", cmd_doctor)
    s = settings.current()
    p.add_argument("--offline", action="store_true", help="local network only: contact nothing on the internet")
    p.add_argument("--internet", default=",".join(s["internet_targets"]), help="addresses that prove internet access")
    p.add_argument("--port", type=int, default=s["internet_port"], help="TCP port to try on them")
    p.add_argument("--name", default=s["test_name"], help="name to resolve and open over HTTPS")
    p.add_argument("--portal-url", default=s["portal_url"], help="URL that must answer 204")
    p.add_argument("--ntp", default=s["ntp"])
    p = add("check", "Diagnose", "why can't I reach this host, port or URL?", cmd_check)
    p.add_argument("target", help="host, host:port or URL")
    p.add_argument("port", nargs="?", type=int)
    p.add_argument("-a", "--all-addresses", action="store_true", help="test every address of the name, and tell whether only some of them work")
    p.add_argument("-4", dest="family", action="store_const", const=4, default=0)
    p.add_argument("-6", dest="family", action="store_const", const=6)
