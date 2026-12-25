"""Physical and link layer: links, watch, neigh, arp, lldp, dhcp."""
import ipaddress
import os
import select
import socket
import struct
import time

from . import kernel, packet
from .core import UserError, human_bits, human_bytes, ui

ERROR_KEYS = ("rx_errors", "tx_errors", "rx_crc_errors", "rx_frame_errors", "rx_fifo_errors",
              "rx_missed_errors", "tx_carrier_errors", "collisions")


def pick_iface(name=None):
    """The named interface, or the one carrying the default route."""
    names = [l["name"] for l in kernel.links()]
    if name:
        if name not in names:
            raise UserError("no interface %s (have: %s)" % (name, " ".join(names)))
        return name
    for r in sorted(kernel.routes(), key=lambda r: (r["family"], r["metric"])):
        if r["dst"] == "default" and r["iface"]:
            return r["iface"]
    up = [l["name"] for l in kernel.links() if l["admin_up"] and l["carrier"] and not l["loopback"]]
    if len(up) == 1:
        return up[0]
    raise UserError("no default route to choose an interface from; use -i (have: %s)" % " ".join(names))


def ipv4_of(iface):
    for a in kernel.addresses():
        if a["iface"] == iface and a["family"] == 4:
            return a
    return None


def _state(l):
    if not l["admin_up"]:
        return "admin down", "warn"
    if not l["carrier"]:
        return "no carrier", "bad"
    return "up", "ok"


def cmd_links(args):
    addrs = kernel.addresses()
    wifi = kernel.wireless()
    data = []
    for l in kernel.links():
        if args.iface and l["name"] != args.iface:
            continue
        l.update(kernel.nic_details(l["name"]))
        l["addresses"] = ["%s/%d" % (a["address"], a["prefix"]) for a in addrs if a["iface"] == l["name"]]
        l["wifi"] = wifi.get(l["name"])
        data.append(l)
    if not data:
        pick_iface(args.iface)
    if args.iface:
        l = data[0]
        ui.head("Interface " + l["name"])
        ui.pairs([("state", _state(l)[0]), ("type", l["kind"] or ("loopback" if l["loopback"] else "physical/native")),
                  ("mac", l["mac"]), ("vendor", kernel.vendor(l["mac"])), ("mtu", l["mtu"]),
                  ("speed", "%d Mbit/s" % l["speed"] if l["speed"] else None), ("duplex", l["duplex"]),
                  ("autoneg", {True: "on", False: "off"}.get(l["autoneg"])), ("driver", l["driver"]),
                  ("firmware", l["firmware"]), ("qdisc", l["qdisc"]), ("member of", l["master"]),
                  ("on top of", l["parent"]), ("link flaps", l["carrier_changes"]),
                  ("signal", "%d dBm" % l["wifi"]["signal_dbm"] if l["wifi"] else None),
                  ("addresses", ", ".join(l["addresses"]))])
        ui.head("Counters since boot")
        s = l["stats"]
        ui.pairs([(k.replace("_", " "), human_bytes(v) if k.endswith("bytes") else v) for k, v in s.items()
                  if v or k in ("rx_packets", "tx_packets", "rx_errors", "tx_errors")])
    else:
        ui.head("Interfaces")
        rows = []
        for l in data:
            s = l["stats"]
            errs = s.get("rx_errors", 0) + s.get("tx_errors", 0)
            drops = s.get("rx_dropped", 0) + s.get("tx_dropped", 0)
            speed = "%s%s" % (l["speed"], {"half": "/half", "full": "/full"}.get(l["duplex"], "")) if l["speed"] else None
            if l["wifi"]:
                speed = "%d dBm" % l["wifi"]["signal_dbm"]
            rows.append([l["name"], _state(l), l["kind"], speed, l["mtu"], l["mac"],
                         (errs, "bad" if errs else None), (drops, "warn" if drops else None),
                         l["master"] or l["parent"], ", ".join(l["addresses"])])
        ui.table(["NAME", "STATE", "TYPE", "SPEED", "MTU", "MAC", "ERRS", "DROPS", "PARENT", "ADDRESSES"], rows)
    return data, 0


def cmd_watch(args):
    """Live traffic and error rates per interface."""
    if args.iface:
        pick_iface(args.iface)
    history, prev, t_prev = [], None, None
    n = 0
    try:
        while args.count is None or n < args.count:
            now = time.monotonic()
            cur = {l["name"]: l["stats"] for l in kernel.links()
                   if (l["name"] == args.iface if args.iface else l["admin_up"] and not l["loopback"])}
            if prev:
                dt = now - t_prev
                rows, sample = [], {}
                for name, s in cur.items():
                    if name not in prev:
                        continue
                    d = {k: (v - prev[name].get(k, 0)) / dt for k, v in s.items()}
                    errs = sum(d.get(k, 0) for k in ("rx_errors", "tx_errors")) * dt
                    drops = sum(d.get(k, 0) for k in ("rx_dropped", "tx_dropped")) * dt
                    sample[name] = {"rx_bps": d["rx_bytes"] * 8, "tx_bps": d["tx_bytes"] * 8,
                                    "rx_pps": d["rx_packets"], "tx_pps": d["tx_packets"],
                                    "errors": round(errs), "drops": round(drops)}
                    rows.append([name, human_bits(d["rx_bytes"] * 8), human_bits(d["tx_bytes"] * 8),
                                 "%d" % d["rx_packets"], "%d" % d["tx_packets"],
                                 ("%d" % round(errs), "bad" if errs else None),
                                 ("%d" % round(drops), "warn" if drops else None)])
                ui.head(time.strftime("%H:%M:%S"))
                ui.table(["NAME", "RX", "TX", "RX PKT/S", "TX PKT/S", "NEW ERRS", "NEW DROPS"], rows)
                history.append(sample)
                n += 1
                if n == args.count:
                    break
            prev, t_prev = cur, now
            time.sleep(args.interval)
    except KeyboardInterrupt:
        pass
    return history, 0


def cmd_neigh(args):
    rows = [n for n in kernel.neighbours() if not args.iface or n["iface"] == args.iface]
    rows.sort(key=lambda n: (n["iface"], ipaddress.ip_address(n["ip"]).version, ipaddress.ip_address(n["ip"])))
    ui.head("Neighbours (ARP and IPv6 ND)")
    style = {"FAILED": "bad", "INCOMPLETE": "bad", "REACHABLE": "ok", "PERMANENT": "info"}
    ui.table(["IP", "MAC", "INTERFACE", "STATE", "VENDOR"],
             [[n["ip"], n["mac"], n["iface"], (n["state"], style.get(n["state"])), kernel.vendor(n["mac"])] for n in rows])
    owners = {}
    for n in rows:
        if n["mac"] and ":" not in n["ip"]:
            owners.setdefault((n["iface"], n["mac"]), []).append(n["ip"])
    for (iface, m), ips in owners.items():
        if len(ips) > 3:
            ui.item("warn", "%s answers for %d addresses on %s: a router with proxy ARP, or ARP spoofing" % (m, len(ips), iface))
    failed = [n["ip"] for n in rows if n["state"] in ("FAILED", "INCOMPLETE")]
    if failed:
        ui.item("info", "FAILED or INCOMPLETE means nobody answered for that address: host down, wrong VLAN or wrong subnet")
    return rows, 0


def arp_probe(iface, ip, count=3, timeout=1.0, source=None):
    """ARP for ip. Returns a list of (mac, rtt_ms); more than one distinct MAC means a duplicate IP."""
    me = packet.hw_address(iface)
    if source is None:
        a = ipv4_of(iface)
        source = a["address"] if a and a["address"] != ip else "0.0.0.0"
    out = []
    with packet.packet_socket(iface, 0x0806) as s:
        for _ in range(count):
            t0 = time.perf_counter()
            s.send(packet.arp_request(me, source, ip))
            end = t0 + timeout
            while True:
                left = end - time.perf_counter()
                if left <= 0 or not select.select([s], [], [], left)[0]:
                    break
                p = packet.decode(s.recv(2048))
                if p.get("arp_op") == 2 and p["src"] == ip and p["arp_mac"] != packet.mac(me):
                    out.append((p["arp_mac"], (time.perf_counter() - t0) * 1000))
                    end = min(end, time.perf_counter() + 0.25)     # stay a little for a second answer
    return out


def is_there(ip, iface):
    """Is a device that does not answer ping there at all? True, False, or None if that cannot be told.

    The address table alone is no proof: an entry may stay for 45 seconds and longer after the device was switched off."""
    began = time.time()
    if ":" not in ip:
        try:
            return bool(arp_probe(iface, ip, 2, 0.6))
        except (UserError, OSError):
            pass                                           # not allowed: wait for the kernel, which asks again by itself
    while True:
        n = kernel.neighbour(ip)
        if not n or not n["mac"] or n["state"] in ("FAILED", "INCOMPLETE"):
            return False
        if n["state"] == "REACHABLE":
            return True if n["confirmed"] is not None and n["confirmed"] <= time.time() - began + 2 else None
        if n["state"] == "PERMANENT" or time.time() - began > 8:
            return None
        time.sleep(0.5)


def cmd_arp(args):
    try:
        ip = str(ipaddress.IPv4Address(args.ip))
    except ValueError:
        raise UserError("arp needs an IPv4 address, not %r" % args.ip)
    own = [a["iface"] for a in kernel.addresses() if a["address"] == ip]
    iface = args.iface or (own[0] if own else None)
    if not iface:
        try:
            r = kernel.route_get(ip)
        except OSError as e:
            raise UserError("no route to %s (%s); choose an interface with -i" % (ip, e.strerror))
        iface = r["iface"]
        if r["gateway"]:
            raise UserError("%s is behind router %s, so ARP cannot reach it; ARP only works inside the local subnet"
                            % (ip, r["gateway"]))
    pick_iface(iface)
    if kernel.sysctl("net.ipv4.conf.%s.arp_ignore" % iface) is None or iface == "lo":
        raise UserError("%s does not use ARP" % iface)
    ours = bool(own)
    answers = arp_probe(iface, ip, args.count, args.timeout)
    macs = {}
    for m, rtt in answers:
        macs.setdefault(m, []).append(rtt)
    ui.head("ARP %s on %s" % (ip, iface))
    for m, rtts in macs.items():
        ui.item("ok" if len(macs) == 1 and not ours else "bad", "%s  %d replies, %.2f ms  %s"
                % (m, len(rtts), min(rtts), kernel.vendor(m) or ""))
    code = 0
    if ours:
        if macs:
            code = 1
            ui.item("bad", "DUPLICATE IP: this host owns %s, but another device also answers for it" % ip,
                    "Find that MAC on your switch (`show mac address-table`) and re-address one of the two.")
        else:
            ui.item("ok", "no other device claims %s (it is this host's own address)" % ip)
    elif len(macs) > 1:
        code = 1
        ui.item("bad", "DUPLICATE IP: %d devices answer for %s" % (len(macs), ip),
                "Traffic flips between them. Find both MACs on your switch. (VRRP/HSRP pairs can look like this briefly.)")
    elif not macs:
        code = 1
        ui.item("bad", "no answer: %s is down, on another VLAN, or not in this subnet" % ip)
    return {"ip": ip, "iface": iface, "own_address": ours, "duplicate": bool(len(macs) > 1 or (ours and macs)),
            "answers": macs}, code


def cmd_lldp(args):
    if args.iface:
        ifaces = [pick_iface(args.iface)]
    else:
        ifaces = [l["name"] for l in kernel.links()
                  if l["hwtype"] == 1 and l["admin_up"] and l["carrier"] and l["kind"] not in ("bridge", "vlan", "tun", "dummy")]
    if not ifaces:
        raise UserError("no active Ethernet interface to listen on")
    socks = {}
    found = {}
    try:
        for name in ifaces:
            s = packet.packet_socket(name)
            socks[s] = name
            for group in (b"\x01\x80\xc2\x00\x00\x0e", b"\x01\x00\x0c\xcc\xcc\xcc"):
                s.setsockopt(packet.SOL_PACKET, 1, struct.pack("=IHH8s", socket.if_nametoindex(name), 0, 6, group))
        ui.head("Listening for LLDP and CDP on %s, up to %d s" % (", ".join(ifaces), args.time))
        ui.line("  Switches announce themselves every 30 to 60 s; Ctrl-C to stop early.", "dim")
        end = time.monotonic() + args.time
        while time.monotonic() < end and not (found and len({k[0] for k in found}) == len(ifaces)):
            for s in select.select(list(socks), [], [], max(0, end - time.monotonic()))[0]:
                f, addr = s.recvfrom(65535)
                if addr[2] == 4:                 # our own outgoing frame
                    continue
                p = packet.decode(f)
                if p["proto"] not in ("LLDP", "CDP"):
                    continue
                d = packet.parse_lldp(f) if p["proto"] == "LLDP" else packet.parse_cdp(f)
                d["iface"], d["from_mac"] = socks[s], p.get("smac")
                key = (socks[s], d["protocol"], p.get("smac"))
                if key not in found:
                    found[key] = d
                    ui.head("%s is connected to %s" % (socks[s], d.get("system") or d.get("chassis") or p.get("smac")))
                    ui.pairs([(k.replace("_", " "), v) for k, v in d.items() if k not in ("iface", "system")])
    except KeyboardInterrupt:
        pass
    finally:
        for s in socks:
            s.close()
    if not found:
        ui.item("warn", "nothing heard: LLDP/CDP is disabled on the switch port, or a virtual switch filters it")
    return list(found.values()), 0 if found else 1


def dhcp_probe(iface, timeout=5.0):
    """Broadcast a DHCPDISCOVER and collect every offer. No lease is taken."""
    me = packet.hw_address(iface)
    xid = struct.unpack("!I", os.urandom(4))[0]
    offers = {}
    with packet.packet_socket(iface, 0x0003) as s:
        start = time.monotonic()
        sends = [start, start + timeout / 2]
        while time.monotonic() < start + timeout:
            if sends and time.monotonic() >= sends[0]:
                sends.pop(0)
                t0 = time.perf_counter()
                s.send(packet.dhcp_discover(me, xid))
            nxt = min([start + timeout] + sends)
            if not select.select([s], [], [], max(0, nxt - time.monotonic()))[0]:
                continue
            p = packet.decode(s.recv(65535))
            if p.get("sport") != 67 or p.get("dport") != 68:
                continue
            d = packet.parse_dhcp(p["data"])
            if d and d["xid"] == xid and d["type"] == "OFFER":
                d.update(server_mac=p["smac"], ms=(time.perf_counter() - t0) * 1000)
                offers.setdefault((d.get("server") or p["src"], p["smac"]), d)
    return list(offers.values())


def cmd_dhcp(args):
    iface = pick_iface(args.iface)
    ui.head("Asking for DHCP offers on %s for %d s (no lease is taken)" % (iface, args.timeout))
    offers = dhcp_probe(iface, args.timeout)
    for o in offers:
        ui.item("ok", "server %s offers %s" % (o.get("server"), o["offered"]))
        ui.pairs([(k.replace("_", " "), ", ".join(v) if isinstance(v, list) else v) for k, v in o.items()
                  if k in ("netmask", "routers", "dns", "domain", "ntp", "mtu", "lease_seconds", "server_mac")]
                 + [("relay", o["relay"] if o["relay"] != "0.0.0.0" else None), ("time", "%.0f ms" % o["ms"])], indent=6)
    code = 0
    if not offers:
        code = 1
        ui.item("bad", "no DHCP server answered on %s" % iface,
                "Server down or out of addresses, wrong VLAN, missing relay (ip helper-address), or DHCP snooping.")
    elif len(offers) > 1:
        code = 1
        ui.item("warn", "%d DHCP servers answered: fine for a planned failover pair, otherwise one is a rogue" % len(offers))
    return offers, code


def register(add):
    p = add("links", "Link", "interfaces: state, speed, duplex, errors, addresses", cmd_links)
    p.add_argument("iface", nargs="?", help="show one interface in detail")
    p = add("watch", "Link", "live traffic, error and drop rates per interface", cmd_watch)
    p.add_argument("iface", nargs="?")
    p.add_argument("-n", "--count", type=int, help="stop after this many samples (default: until Ctrl-C)")
    p.add_argument("-t", "--interval", type=float, default=1.0)
    p = add("neigh", "Link", "ARP and IPv6 neighbour table, with failures explained", cmd_neigh)
    p.add_argument("-i", "--iface")
    p = add("arp", "Link", "ARP an address; detects duplicate IPs (root)", cmd_arp)
    p.add_argument("ip")
    p.add_argument("-i", "--iface")
    p.add_argument("-c", "--count", type=int, default=3)
    p.add_argument("--timeout", type=float, default=1.0)
    p = add("lldp", "Link", "which switch and port am I plugged into? LLDP and CDP (root)", cmd_lldp)
    p.add_argument("-i", "--iface")
    p.add_argument("-t", "--time", type=int, default=65, help="seconds to listen (default 65)")
    p = add("dhcp", "Link", "find DHCP servers, including rogue ones (root)", cmd_dhcp)
    p.add_argument("-i", "--iface")
    p.add_argument("--timeout", type=float, default=5.0)
