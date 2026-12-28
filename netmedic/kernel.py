"""Read network state straight from the kernel: rtnetlink, sock_diag, ethtool ioctls, /proc.

Netlink is used instead of parsing `ip` output so that this works on hosts with no
iproute2, with BusyBox `ip`, and inside network namespaces (where /sys can be stale).
"""
import array
import errno
import fcntl
import ipaddress
import os
import re
import socket
import struct

from .core import read_file, read_int

RTM_GETLINK, RTM_GETADDR, RTM_GETROUTE, RTM_GETNEIGH, RTM_GETRULE = 18, 22, 26, 30, 34
NLM_REQUEST, NLM_DUMP, NLM_MULTI = 1, 0x300, 2
NLMSG_ERROR, NLMSG_DONE = 2, 3

ARPHRD_ETHER = 1
OPERSTATE = ["unknown", "notpresent", "down", "lowerlayerdown", "testing", "dormant", "up"]
NEIGH_STATE = {0x01: "INCOMPLETE", 0x02: "REACHABLE", 0x04: "STALE", 0x08: "DELAY", 0x10: "PROBE",
               0x20: "FAILED", 0x40: "NOARP", 0x80: "PERMANENT"}
ROUTE_TYPE = {1: "unicast", 2: "local", 3: "broadcast", 5: "multicast", 6: "blackhole",
              7: "unreachable", 8: "prohibit", 9: "throw"}
ROUTE_PROTO = {0: "unspec", 1: "redirect", 2: "kernel", 3: "boot", 4: "static", 9: "ra", 16: "dhcp",
               11: "zebra", 12: "bird", 186: "bgp", 187: "isis", 188: "ospf", 189: "rip", 192: "eigrp"}
TABLES = {253: "default", 254: "main", 255: "local"}
STAT_NAMES = ("rx_packets tx_packets rx_bytes tx_bytes rx_errors tx_errors rx_dropped tx_dropped "
              "multicast collisions rx_length_errors rx_over_errors rx_crc_errors rx_frame_errors "
              "rx_fifo_errors rx_missed_errors tx_aborted_errors tx_carrier_errors tx_fifo_errors "
              "tx_heartbeat_errors tx_window_errors").split()
TCP_STATES = {1: "ESTABLISHED", 2: "SYN_SENT", 3: "SYN_RECV", 4: "FIN_WAIT1", 5: "FIN_WAIT2",
              6: "TIME_WAIT", 7: "CLOSE", 8: "CLOSE_WAIT", 9: "LAST_ACK", 10: "LISTEN",
              11: "CLOSING", 12: "NEW_SYN_RECV"}


# --- netlink plumbing -------------------------------------------------------

class Blocked(OSError):
    """The system does not let this program read its network settings. That says nothing about the network itself."""

    def __init__(self, code=errno.EPERM):
        super().__init__(code, "this system does not let NetMedic read its network settings (Netlink is blocked, for example by a sandbox or a service manager)")

    def __str__(self):
        return self.strerror


REFUSED = (errno.EPERM, errno.EACCES, errno.EAFNOSUPPORT, errno.EPROTONOSUPPORT, errno.ESOCKTNOSUPPORT)


def attempt(read, *args):
    """What `read` returns, or an empty list where the system does not allow it: for what only adds something to a result."""
    try:
        return read(*args)
    except Blocked:
        return []


def blocked():
    """Why the network settings cannot be read, or None if they can."""
    try:
        links()
    except Blocked as e:
        return str(e)
    except OSError:
        pass
    return None


def _open(proto):
    s = None
    try:
        s = socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, proto)
        s.settimeout(3)
        s.bind((0, 0))
        return s
    except OSError as e:
        if s:
            s.close()
        if e.errno in REFUSED:
            raise Blocked(e.errno)
        raise


def _netlink(proto, msgtype, payload, dump=True):
    """Send one netlink request and return the payload of every reply message."""
    out = []
    with _open(proto) as s:
        flags = NLM_REQUEST | (NLM_DUMP if dump else 0)
        s.send(struct.pack("=IHHII", 16 + len(payload), msgtype, flags, 1, 0) + payload)
        while True:
            data = s.recv(1 << 20)
            off = 0
            while off + 16 <= len(data):
                length, kind, mflags = struct.unpack_from("=IHH", data, off)
                if length < 16:
                    return out
                body = data[off + 16:off + length]
                if kind == NLMSG_DONE:
                    return out
                if kind == NLMSG_ERROR:
                    err = -struct.unpack_from("=i", body)[0]
                    if err:
                        raise OSError(err, os.strerror(err))
                    return out
                out.append(body)
                if not mflags & NLM_MULTI:
                    return out
                off += (length + 3) & ~3


def _attrs(buf, off):
    out = {}
    while off + 4 <= len(buf):
        length, kind = struct.unpack_from("=HH", buf, off)
        if length < 4:
            break
        out[kind & 0x3FFF] = buf[off + 4:off + length]
        off += (length + 3) & ~3
    return out


def _u32(b):
    return struct.unpack("=I", b[:4])[0]


def _ip(b):
    return str(ipaddress.ip_address(bytes(b)))


def _text(b):
    return b.split(b"\0")[0].decode("utf-8", "replace")


def _mac(b):
    return ":".join("%02x" % x for x in b)


# --- links, addresses, routes, neighbours -----------------------------------

def links():
    """All interfaces, in index order."""
    out = []
    for m in _netlink(0, RTM_GETLINK, struct.pack("=BxHiII", 0, 0, 0, 0, 0)):
        _, hwtype, index, flags, _ = struct.unpack_from("=BxHiII", m)
        a = _attrs(m, 16)
        info = _attrs(a[18], 0) if 18 in a else {}
        link = {
            "index": index, "name": _text(a.get(3, b"?")), "hwtype": hwtype,
            "admin_up": bool(flags & 1), "loopback": bool(flags & 8),
            "carrier": bool(a[33][0]) if 33 in a else bool(flags & 0x10000),
            "state": OPERSTATE[a[16][0]] if 16 in a and a[16][0] < 7 else "unknown",
            "mtu": _u32(a[4]) if 4 in a else None,
            "mac": _mac(a[1]) if len(a.get(1, b"")) == 6 else None,
            "qdisc": _text(a[6]) if 6 in a else None,
            "kind": _text(info[1]) if 1 in info else None,
            "master": _u32(a[10]) if 10 in a else None,
            "parent": _u32(a[5]) if 5 in a and 37 not in a else None,
            "carrier_changes": _u32(a[35]) if 35 in a else None,
        }
        stats = {}
        if 23 in a:
            stats = dict(zip(STAT_NAMES, struct.unpack_from("=21Q", a[23])))
        elif 7 in a:
            stats = dict(zip(STAT_NAMES, struct.unpack_from("=21I", a[7])))
        link["stats"] = stats
        out.append(link)
    names = {l["index"]: l["name"] for l in out}
    for l in out:
        l["master"] = names.get(l["master"])
        l["parent"] = names.get(l["parent"])
    return sorted(out, key=lambda l: l["index"])


def link_names():
    return {l["index"]: l["name"] for l in links()}


def addresses():
    names = link_names()
    out = []
    for m in _netlink(0, RTM_GETADDR, struct.pack("=BBBBI", 0, 0, 0, 0, 0)):
        family, plen, flags, scope, index = struct.unpack_from("=BBBBI", m)
        if family not in (socket.AF_INET, socket.AF_INET6):
            continue
        a = _attrs(m, 8)
        raw = a.get(2) or a.get(1)   # LOCAL is our side of a point-to-point link
        if not raw:
            continue
        if 8 in a:
            flags = _u32(a[8])
        out.append({"iface": names.get(index, str(index)), "family": 4 if family == socket.AF_INET else 6,
                    "address": _ip(raw), "prefix": plen,
                    "scope": {0: "global", 200: "site", 253: "link", 254: "host"}.get(scope, str(scope)),
                    "tentative": bool(flags & 0x40), "dadfailed": bool(flags & 0x08),
                    "deprecated": bool(flags & 0x20)})
    return out


def _route(m, names):
    family, dlen, _, _, table, proto, _, kind, flags = struct.unpack_from("=BBBBBBBBI", m)
    a = _attrs(m, 12)
    version = 4 if family == socket.AF_INET else 6
    dst = _ip(a[1]) if 1 in a else ("0.0.0.0" if version == 4 else "::")
    hops = []
    if 9 in a:
        buf, off = a[9], 0
        while off + 8 <= len(buf):
            length, hflags, weight, oif = struct.unpack_from("=HBBi", buf, off)
            if length < 8:
                break
            sub = _attrs(buf[off:off + length], 8)
            hops.append({"gateway": _ip(sub[5]) if 5 in sub else None, "iface": names.get(oif, str(oif)),
                         "onlink": bool(hflags & 4), "weight": weight + 1})
            off += (length + 3) & ~3
    gateway = _ip(a[5]) if 5 in a else None
    if not gateway and 18 in a:       # RTA_VIA: IPv4 route through an IPv6 next hop
        gateway = _ip(a[18][2:])
    oif = _u32(a[4]) if 4 in a else None
    if hops:
        gateway, iface, onlink = hops[0]["gateway"], hops[0]["iface"], hops[0]["onlink"]
    else:
        iface, onlink = names.get(oif, str(oif)) if oif else None, bool(flags & 4)
    metrics = _attrs(a[8], 0) if 8 in a else {}
    return {"family": version, "dst": "default" if dlen == 0 else "%s/%d" % (dst, dlen),
            "gateway": gateway, "iface": iface, "onlink": onlink, "nexthops": hops,
            "metric": _u32(a[6]) if 6 in a else 0, "source": _ip(a[7]) if 7 in a else None,
            "table": _u32(a[15]) if 15 in a else table, "proto": ROUTE_PROTO.get(proto, str(proto)),
            "type": ROUTE_TYPE.get(kind, str(kind)), "linkdown": bool(flags & 0x11),
            "mtu": _u32(metrics[2]) if 2 in metrics else None}


def routes(all_tables=False, strict=False):
    """strict: OSError if the routes of IPv4 cannot be read, instead of an empty list."""
    names = link_names()
    out = []
    for fam in (socket.AF_INET, socket.AF_INET6):
        try:
            msgs = _netlink(0, RTM_GETROUTE, struct.pack("=BBBBBBBBI", fam, 0, 0, 0, 0, 0, 0, 0, 0))
        except OSError:
            if strict and fam == socket.AF_INET:
                raise
            continue                   # IPv6 disabled
        for m in msgs:
            if struct.unpack_from("=I", m, 8)[0] & 0x200:
                continue               # cached clone
            r = _route(m, names)
            if r["table"] == 255 or (not all_tables and r["table"] != 254):
                continue
            if r["family"] == 6 and (r["iface"] == "lo" or r["dst"].startswith("ff00:")):
                continue
            out.append(r)
    return out


def route_get(ip, source=None, iface=None):
    """The route the kernel would really use for ip. Raises OSError if there is none."""
    addr = ipaddress.ip_address(ip.split("%")[0])
    fam = socket.AF_INET if addr.version == 4 else socket.AF_INET6

    def attr(kind, data):
        return struct.pack("=HH", 4 + len(data), kind) + data + b"\0" * (-len(data) % 4)
    bits = addr.max_prefixlen
    src = ipaddress.ip_address(source).packed if source else None
    payload = struct.pack("=BBBBBBBBI", fam, bits, bits if src else 0, 0, 0, 0, 0, 0, 0x1000) + attr(1, addr.packed)
    if src:
        payload += attr(2, src)
    if iface:
        payload += attr(4, struct.pack("=I", socket.if_nametoindex(iface)))
    msgs = _netlink(0, RTM_GETROUTE, payload, dump=False)
    r = _route(msgs[0], link_names())
    if r["type"] in ("blackhole", "unreachable", "prohibit"):
        raise OSError(101, "route type is %s" % r["type"])
    return r


def rules():
    out = []
    for fam in (socket.AF_INET, socket.AF_INET6):
        try:
            msgs = _netlink(0, RTM_GETRULE, struct.pack("=BBBBBBBBI", fam, 0, 0, 0, 0, 0, 0, 0, 0))
        except OSError:
            continue
        for m in msgs:
            _, dlen, slen, _, table, _, _, action, _ = struct.unpack_from("=BBBBBBBBI", m)
            a = _attrs(m, 12)
            t = _u32(a[15]) if 15 in a else table
            out.append({"family": 4 if fam == socket.AF_INET else 6,
                        "priority": _u32(a[6]) if 6 in a else 0,
                        "from": "%s/%d" % (_ip(a[2]), slen) if 2 in a else "all",
                        "to": "%s/%d" % (_ip(a[1]), dlen) if 1 in a else "all",
                        "iif": _text(a[3]) if 3 in a else None, "oif": _text(a[17]) if 17 in a else None,
                        "fwmark": hex(_u32(a[10])) if 10 in a else None,
                        "table": TABLES.get(t, str(t)),
                        "action": {1: "lookup", 6: "blackhole", 7: "unreachable", 8: "prohibit"}.get(action, str(action))})
    return out


def neighbours():
    names = link_names()
    out = []
    for m in _netlink(0, RTM_GETNEIGH, struct.pack("=BBHiHBB", 0, 0, 0, 0, 0, 0, 0)):
        family, _, _, index, state, flags, _ = struct.unpack_from("=BBHiHBB", m)
        if family not in (socket.AF_INET, socket.AF_INET6):
            continue
        a = _attrs(m, 12)
        if 1 not in a:
            continue
        label = NEIGH_STATE.get(state, "NONE")
        ip = _ip(a[1])
        if label == "NOARP" or ipaddress.ip_address(ip).is_multicast:
            continue
        out.append({"ip": ip, "mac": _mac(a[2]) if len(a.get(2, b"")) == 6 else None,
                    "iface": names.get(index, str(index)), "state": label, "router": bool(flags & 0x80),
                    "confirmed": struct.unpack_from("=I", a[3])[0] / float(os.sysconf("SC_CLK_TCK")) if len(a.get(3, b"")) >= 4 else None})     # seconds since it was last heard
    return out


def neighbour(ip):
    for n in neighbours():
        if n["ip"] == ip:
            return n
    return None


# --- NIC details --------------------------------------------------------------

def _ethtool(name, buf):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        data = array.array("B", buf)
        req = struct.pack("16sP", name.encode()[:15], data.buffer_info()[0]) + b"\0" * 16
        fcntl.ioctl(s.fileno(), 0x8946, req)
        return data.tobytes()


def nic_details(name):
    """Speed, duplex, autoneg and driver. Values are None when the driver does not say."""
    out = {"speed": None, "duplex": None, "autoneg": None, "driver": None, "firmware": None}
    try:
        d = _ethtool(name, struct.pack("=I", 0x1) + b"\0" * 60)
        speed = struct.unpack_from("=H", d, 12)[0] | struct.unpack_from("=H", d, 28)[0] << 16
        out["speed"] = speed if 0 < speed < 0x7FFFFFFF and speed != 0xFFFF else None
        out["duplex"] = {0: "half", 1: "full"}.get(d[14])
        out["autoneg"] = bool(d[18])
    except OSError:
        pass
    try:
        d = _ethtool(name, struct.pack("=I", 0x3) + b"\0" * 240)
        out["driver"] = _text(d[4:36]) or None
        out["firmware"] = _text(d[68:100]) or None
    except OSError:
        pass
    return out


def bonds():
    """Bonded interfaces: {"bond0": {"mode": ..., "members": {"eth0": "up"}}}."""
    out = {}
    try:
        names = sorted(os.listdir("/proc/net/bonding"))
    except OSError:
        return out
    for name in names:
        out[name] = parse_bond(read_file("/proc/net/bonding/" + name, "") or "")
    return out


def parse_bond(text):
    bond, member = {"mode": None, "members": {}}, None
    for line in text.splitlines():
        key, _, value = line.strip().partition(": ")
        if key == "Bonding Mode":
            bond["mode"] = value
        elif key == "Slave Interface":
            member = value
        elif key == "MII Status" and member:
            bond["members"][member] = value
    return bond


def wireless():
    """Signal per Wi-Fi interface, from /proc/net/wireless."""
    out = {}
    for line in (read_file("/proc/net/wireless", "") or "").splitlines()[2:]:
        name, _, rest = line.partition(":")
        f = rest.split()
        if len(f) >= 4:
            out[name.strip()] = {"quality": float(f[1]), "signal_dbm": float(f[2]), "noise_dbm": float(f[3])}
    return out


# --- sockets and counters -------------------------------------------------------

def tcp_sockets():
    """TCP sockets with tcp_info (RTT, retransmits...), via sock_diag, or /proc as a fallback."""
    out = []
    try:
        for fam in (socket.AF_INET, socket.AF_INET6):
            req = struct.pack("=BBBBI", fam, socket.IPPROTO_TCP, 1 << 1, 0, 0xFFF) + b"\0" * 48
            for m in _netlink(4, 20, req):
                out.append(_diag(m, fam))
        return out
    except OSError:
        pass
    for path in ("tcp", "tcp6"):
        out += _proc_sockets(path, TCP_STATES)
    return out


def _unmap(ip):
    a = ipaddress.ip_address(ip)
    return str(a.ipv4_mapped) if a.version == 6 and a.ipv4_mapped else ip


def _diag(m, fam):
    state, _, retrans = struct.unpack_from("=BBB", m, 1)
    sport, dport = struct.unpack_from("!HH", m, 4)
    size = 4 if fam == socket.AF_INET else 16
    src, dst = _ip(m[8:8 + size]), _ip(m[24:24 + size])
    _, rq, wq, uid, inode = struct.unpack_from("=IIIII", m, 52)
    s = {"proto": "tcp", "state": TCP_STATES.get(state, str(state)), "local": _unmap(src), "lport": sport,
         "remote": _unmap(dst), "rport": dport, "recvq": rq, "sendq": wq, "uid": uid, "inode": inode}
    info = _attrs(m, 72).get(2, b"")
    if len(info) >= 104 and s["state"] != "LISTEN":
        f = struct.unpack_from("=24I", info, 8)
        s.update({"rtt_ms": f[15] / 1000.0, "rttvar_ms": f[16] / 1000.0, "mss": f[2], "pmtu": f[13],
                  "cwnd": f[18], "retrans": f[23], "unacked": f[4], "lost": f[6]})
    return s


def _proc_addr(text):
    host, port = text.split(":")
    raw = bytes.fromhex(host)
    raw = b"".join(struct.pack("=I", int.from_bytes(raw[i:i + 4], "big")) for i in range(0, len(raw), 4))
    return _unmap(_ip(raw)), int(port, 16)


def _proc_sockets(name, states):
    out = []
    for line in (read_file("/proc/net/" + name, "") or "").splitlines()[1:]:
        f = line.split()
        if len(f) < 10:
            continue
        local, lport = _proc_addr(f[1])
        remote, rport = _proc_addr(f[2])
        tx, rx = f[4].split(":")
        s = {"proto": name.rstrip("6"), "state": states.get(int(f[3], 16), f[3]), "local": local, "lport": lport,
             "remote": remote, "rport": rport, "recvq": int(rx, 16), "sendq": int(tx, 16),
             "uid": int(f[7]), "inode": int(f[9])}
        if name.startswith("udp") and len(f) > 12:
            s["drops"] = int(f[12])
        out.append(s)
    return out


def udp_sockets():
    states = {1: "CONNECTED", 7: "UNCONN"}
    return _proc_sockets("udp", states) + _proc_sockets("udp6", states)


def socket_owners():
    """inode -> "name[pid]" for the processes we are allowed to inspect."""
    out = {}
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            fds = os.listdir("/proc/%s/fd" % pid)
        except OSError:
            continue
        name = None
        for fd in fds:
            try:
                target = os.readlink("/proc/%s/fd/%s" % (pid, fd))
            except OSError:
                continue
            m = re.match(r"socket:\[(\d+)\]", target)
            if m:
                name = name or read_file("/proc/%s/comm" % pid, "?")
                out.setdefault(int(m.group(1)), "%s[%s]" % (name, pid))
    return out


def proto_counters():
    """/proc/net/snmp + /proc/net/netstat as {"Tcp.RetransSegs": 12, ...}."""
    out = {}
    for path in ("/proc/net/snmp", "/proc/net/netstat"):
        lines = (read_file(path, "") or "").splitlines()
        for keys, vals in zip(lines[::2], lines[1::2]):
            prefix, _, keys = keys.partition(":")
            for k, v in zip(keys.split(), vals.partition(":")[2].split()):
                out["%s.%s" % (prefix, k)] = int(v)
    return out


def conntrack():
    """(entries, limit), or None when connection tracking is not loaded."""
    n = read_int("/proc/sys/net/netfilter/nf_conntrack_count")
    limit = read_int("/proc/sys/net/netfilter/nf_conntrack_max")
    return None if n is None or not limit else (n, limit)


def sysctl(name):
    return read_file("/proc/sys/" + name.replace(".", "/"))


_vendors = None


def vendor(mac):
    """NIC vendor, if some package on this host ships the IEEE OUI list."""
    global _vendors
    if not mac:
        return None
    if int(mac[:2], 16) & 2:
        return "(locally administered)"
    if _vendors is None:
        _vendors = {}
        for path in ("/usr/share/nmap/nmap-mac-prefixes", "/usr/share/arp-scan/ieee-oui.txt",
                     "/usr/share/ieee-data/oui.txt", "/var/lib/ieee-data/oui.txt", "/usr/share/hwdata/oui.txt"):
            for line in (read_file(path, "") or "").splitlines():
                m = re.match(r"\s*([0-9A-Fa-f]{6})\s+(?:\(base 16\)\s*)?(\S.*)", line)
                if m:
                    _vendors[m.group(1).lower()] = m.group(2).strip()
            if _vendors:
                break
    return _vendors.get(mac.replace(":", "")[:6])
