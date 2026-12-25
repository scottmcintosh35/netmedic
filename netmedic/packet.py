"""Packet decoding and building: Ethernet, ARP, IP, TCP, UDP, ICMP, LLDP, CDP, DHCP, pcap files."""
import fcntl
import ipaddress
import socket
import struct

from .core import NeedRoot, UserError
from .probe import checksum

ETH_P_ALL = 0x0003
SOL_PACKET = 263
LINKTYPE_ETHERNET, LINKTYPE_RAW, LINKTYPE_SLL = 1, 101, 113
PROTOS = {1: "ICMP", 2: "IGMP", 4: "IPIP", 6: "TCP", 17: "UDP", 41: "6in4", 47: "GRE", 50: "ESP", 51: "AH",
          58: "ICMPv6", 89: "OSPF", 103: "PIM", 112: "VRRP", 132: "SCTP"}
ICMP4 = {0: "echo reply", 3: "unreachable", 5: "redirect", 8: "echo request", 11: "time exceeded"}
ICMP6 = {1: "unreachable", 2: "packet too big", 3: "time exceeded", 128: "echo request", 129: "echo reply",
         133: "router solicitation", 134: "router advertisement", 135: "neighbour solicitation",
         136: "neighbour advertisement"}


def mac(b):
    return ":".join("%02x" % x for x in b)


def mac_bytes(text):
    return bytes(int(x, 16) for x in text.split(":"))


def packet_socket(iface, ethertype=ETH_P_ALL):
    """An AF_PACKET socket bound to one interface."""
    try:
        s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(ethertype))
    except PermissionError:
        raise NeedRoot("Sending or capturing raw frames")
    try:
        s.bind((iface, ethertype))
    except OSError as e:
        s.close()
        raise UserError("cannot open interface %s: %s" % (iface, e.strerror))
    return s


def hw_address(iface):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            return fcntl.ioctl(s.fileno(), 0x8927, struct.pack("256s", iface.encode()[:15]))[18:24]
        except OSError as e:
            raise UserError("%s: %s" % (iface, e.strerror))


# --- decoding ---------------------------------------------------------------------

def decode(frame, linktype=LINKTYPE_ETHERNET):
    """Decode one frame to a flat dict. Malformed input yields a partial dict, never an error."""
    p = {"len": len(frame), "proto": "?", "src": None, "dst": None, "info": ""}
    try:
        _decode(frame, linktype, p)
    except (struct.error, IndexError, ValueError, OSError):      # OSError: inet_ntoa on a short address
        p["info"] = (p["info"] + " [truncated]").strip()
    return p


def _decode(f, linktype, p):
    if linktype == LINKTYPE_RAW:
        etype, off = (0x86DD if f[0] >> 4 == 6 else 0x0800), 0
    elif linktype == LINKTYPE_SLL:
        etype, off = struct.unpack_from("!H", f, 14)[0], 16
    else:
        p["dmac"], p["smac"] = mac(f[0:6]), mac(f[6:12])
        etype, off = struct.unpack_from("!H", f, 12)[0], 14
    while etype in (0x8100, 0x88A8):
        tci, etype = struct.unpack_from("!HH", f, off)
        p.setdefault("vlans", []).append(tci & 0xFFF)
        off += 4
    p["ethertype"] = etype
    if etype == 0x0800:
        ihl = (f[off] & 15) * 4
        total, ident, frag = struct.unpack_from("!HHH", f, off + 2)
        p.update(version=4, ttl=f[off + 8], df=bool(frag & 0x4000), ipid=ident,
                 src=socket.inet_ntoa(f[off + 12:off + 16]), dst=socket.inet_ntoa(f[off + 16:off + 20]))
        proto, end = f[off + 9], off + total if total else len(f)
        p["proto"] = PROTOS.get(proto, "IP/%d" % proto)
        if frag & 0x1FFF:
            p.update(fragment=True, info="fragment at offset %d" % ((frag & 0x1FFF) * 8))
            return
        p["fragment"] = bool(frag & 0x2000)
        _transport(f, off + ihl, end, proto, p)
    elif etype == 0x86DD:
        plen, nxt, hop = struct.unpack_from("!HBB", f, off + 4)
        p.update(version=6, ttl=hop, df=True, src=str(ipaddress.ip_address(f[off + 8:off + 24])),
                 dst=str(ipaddress.ip_address(f[off + 24:off + 40])))
        end = off + 40 + plen
        off += 40
        while nxt in (0, 43, 44, 60):
            nxt2, hlen = f[off], f[off + 1]
            frag = nxt == 44 and struct.unpack_from("!H", f, off + 2)[0] & 0xFFF8
            off += 8 if nxt == 44 else (hlen + 1) * 8
            nxt = nxt2
            if frag:
                p.update(proto=PROTOS.get(nxt, "?"), fragment=True, info="fragment")
                return
        p["proto"] = PROTOS.get(nxt, "IP/%d" % nxt)
        _transport(f, off, end, nxt, p)
    elif etype == 0x0806:
        op, smac, sip, _, tip = struct.unpack_from("!H6s4s6s4s", f, off + 6)
        p.update(proto="ARP", src=socket.inet_ntoa(sip), dst=socket.inet_ntoa(tip), arp_op=op, arp_mac=mac(smac))
        p["info"] = ("who has %s? tell %s" % (p["dst"], p["src"]) if op == 1
                     else "%s is at %s" % (p["src"], p["arp_mac"]))
    elif etype == 0x88CC:
        p.update(proto="LLDP", src=p.get("smac"), dst=p.get("dmac"))
    elif etype < 1536:
        llc = f[off:off + 8]
        name = "STP" if llc[:2] == b"\x42\x42" else "CDP" if llc[3:8] == b"\x00\x00\x0c\x20\x00" else "LLC"
        p.update(proto=name, src=p.get("smac"), dst=p.get("dmac"))
    else:
        p.update(proto="0x%04x" % etype, src=p.get("smac"), dst=p.get("dmac"))


def _transport(f, off, end, proto, p):
    if proto == 6:
        sport, dport, seq, ack, hdr, win = struct.unpack_from("!HHIIHH", f, off)
        flags = "".join(c for i, c in enumerate("FSRPAUEC") if hdr & 1 << i)
        size = max(0, end - off - (hdr >> 12) * 4)
        p.update(sport=sport, dport=dport, seq=seq, ack=ack, flags=flags, window=win, payload=size,
                 data=f[off + (hdr >> 12) * 4:end])
        p["info"] = "[%s] seq %d ack %d win %d len %d" % (flags, seq, ack, win, size)
    elif proto == 17:
        sport, dport, length = struct.unpack_from("!HHH", f, off)
        p.update(sport=sport, dport=dport, payload=length - 8, data=f[off + 8:end])
        p["info"] = "len %d" % (length - 8)
        if 53 in (sport, dport):
            p["info"] = _dns_info(p)
        elif sport in (67, 68) and dport in (67, 68):
            d = parse_dhcp(p["data"])
            p["info"] = "DHCP %s" % d["type"] if d else p["info"]
    elif proto in (1, 58):
        kind, code = f[off], f[off + 1]
        names = ICMP4 if proto == 1 else ICMP6
        p.update(icmp_type=kind, icmp_code=code, info=names.get(kind, "type %d" % kind))
        if proto == 1 and kind == 3:
            from .probe import UNREACH4
            p["info"] = UNREACH4.get(code, "unreachable code %d" % code)
            if code == 4:
                p["info"] += ", next-hop MTU %d" % struct.unpack_from("!H", f, off + 6)[0]
        elif proto == 58 and kind == 2:
            p["info"] += ", MTU %d" % struct.unpack_from("!I", f, off + 4)[0]


def _dns_info(p):
    from . import dns
    try:
        d = dns.parse(p["data"])
    except dns.DnsError:
        return "DNS"
    p["dns"] = d
    if not d["response"]:
        return "DNS query %s" % d["question"]
    return "DNS %s %s %s" % (d["status"], d["question"], ", ".join(a["data"] for a in d["answers"][:3]))


# --- link discovery ----------------------------------------------------------------

def _printable(b):
    return b.decode("utf-8", "replace").strip("\0 ")


def _id(subtype, b, mac_subtype):
    if subtype == mac_subtype and len(b) == 6:
        return mac(b)
    if len(b) == 5 and b[0] == 1:
        return socket.inet_ntoa(b[1:])
    return _printable(b)


def parse_lldp(f):
    out, off = {"protocol": "LLDP"}, 14
    if struct.unpack_from("!H", f, 12)[0] == 0x8100:
        off = 18
    while off + 2 <= len(f):
        head = struct.unpack_from("!H", f, off)[0]
        kind, n = head >> 9, head & 0x1FF
        v = f[off + 2:off + 2 + n]
        off += 2 + n
        if kind == 0:
            break
        if not v:
            continue
        if kind == 1:
            out["chassis"] = _id(v[0], v[1:], 4)
        elif kind == 2:
            out["port"] = _id(v[0], v[1:], 3)
        elif kind == 4:
            out["port_description"] = _printable(v)
        elif kind == 5:
            out["system"] = _printable(v)
        elif kind == 6:
            out["platform"] = _printable(v).split("\n")[0]
        elif kind == 8 and len(v) >= 6 and v[1] == 1:
            out["management"] = socket.inet_ntoa(v[2:6])
        elif kind == 127 and v[:4] == b"\x00\x80\xc2\x01" and len(v) >= 6:
            out["native_vlan"] = struct.unpack_from("!H", v, 4)[0]
        elif kind == 127 and v[:4] == b"\x00\x12\x0f\x04" and len(v) >= 6:
            out["mtu"] = struct.unpack_from("!H", v, 4)[0]
    return out


def parse_cdp(f):
    out, off = {"protocol": "CDP"}, 26
    while off + 4 <= len(f):
        kind, n = struct.unpack_from("!HH", f, off)
        if n < 4:
            break
        v = f[off + 4:off + n]
        off += n
        if kind == 1:
            out["system"] = _printable(v)
        elif kind == 2 and len(v) >= 13 and v[4:6] == b"\x01\x01":
            out["management"] = socket.inet_ntoa(v[9:13])
        elif kind == 3:
            out["port"] = _printable(v)
        elif kind == 6:
            out["platform"] = _printable(v)
        elif kind == 10 and len(v) >= 2:
            out["native_vlan"] = struct.unpack_from("!H", v)[0]
        elif kind == 11 and v:
            out["duplex"] = "full" if v[0] else "half"
    return out


# --- ARP ------------------------------------------------------------------------------

def arp_request(src_mac, src_ip, target_ip):
    eth = b"\xff" * 6 + src_mac + b"\x08\x06"
    return eth + struct.pack("!HHBBH6s4s6s4s", 1, 0x0800, 6, 4, 1, src_mac, socket.inet_aton(src_ip),
                             b"\0" * 6, socket.inet_aton(target_ip))


# --- DHCP -------------------------------------------------------------------------------

DHCP_TYPES = {1: "DISCOVER", 2: "OFFER", 3: "REQUEST", 4: "DECLINE", 5: "ACK", 6: "NAK", 7: "RELEASE", 8: "INFORM"}


def dhcp_discover(src_mac, xid, vendor=b"netmedic"):
    """A broadcast DHCPDISCOVER frame. It never requests a lease, so nothing is allocated."""
    bootp = struct.pack("!BBBBIHH4s4s4s4s16s192x", 1, 1, 6, 0, xid, 0, 0x8000,
                        b"\0" * 4, b"\0" * 4, b"\0" * 4, b"\0" * 4, src_mac)
    options = b"\x63\x82\x53\x63" + b"\x35\x01\x01" + b"\x3c" + bytes([len(vendor)]) + vendor
    options += b"\x37\x08" + bytes([1, 3, 6, 15, 26, 42, 51, 54]) + b"\xff"
    body = (bootp + options).ljust(300, b"\0")
    udp = struct.pack("!HHHH", 68, 67, 8 + len(body), 0) + body
    pseudo = b"\0" * 4 + b"\xff" * 4 + struct.pack("!BBH", 0, 17, len(udp))
    udp = udp[:6] + struct.pack("!H", checksum(pseudo + udp) or 0xFFFF) + body
    ip = struct.pack("!BBHHHBBH4s4s", 0x45, 0x10, 20 + len(udp), 0, 0, 64, 17, 0, b"\0" * 4, b"\xff" * 4)
    ip = ip[:10] + struct.pack("!H", checksum(ip)) + ip[12:]
    return b"\xff" * 6 + src_mac + b"\x08\x00" + ip + udp


def parse_dhcp(b):
    if len(b) < 241 or b[236:240] != b"\x63\x82\x53\x63":
        return None
    out = {"op": b[0], "xid": struct.unpack_from("!I", b, 4)[0], "offered": socket.inet_ntoa(b[16:20]),
           "relay": socket.inet_ntoa(b[24:28]), "type": "?"}
    ips = lambda v: [socket.inet_ntoa(v[i:i + 4]) for i in range(0, len(v) - 3, 4)]
    off = 240
    while off < len(b) and b[off] != 255:
        if b[off] == 0:
            off += 1
            continue
        if off + 2 > len(b):
            break
        kind, n = b[off], b[off + 1]
        v = b[off + 2:off + 2 + n]
        off += 2 + n
        if len(v) != n:
            break
        if kind == 53 and v:
            out["type"] = DHCP_TYPES.get(v[0], str(v[0]))
        elif kind == 1 and n == 4:
            out["netmask"] = ips(v)[0]
        elif kind == 3:
            out["routers"] = ips(v)
        elif kind == 6:
            out["dns"] = ips(v)
        elif kind == 42:
            out["ntp"] = ips(v)
        elif kind == 15:
            out["domain"] = _printable(v)
        elif kind == 26 and n == 2:
            out["mtu"] = struct.unpack("!H", v)[0]
        elif kind == 51 and n == 4:
            out["lease_seconds"] = struct.unpack("!I", v)[0]
        elif kind == 54 and n == 4:
            out["server"] = ips(v)[0]
    return out


# --- capture files ---------------------------------------------------------------------------

class PcapWriter:
    def __init__(self, path, linktype, snaplen):
        self.f = open(path, "wb")
        self.f.write(struct.pack("=IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, snaplen, linktype))

    def write(self, ts, frame, original):
        self.f.write(struct.pack("=IIII", int(ts), int(ts % 1 * 1e6), len(frame), original) + frame)

    def close(self):
        self.f.close()


def read_pcap(path):
    """Yield (timestamp, linktype, frame, original length) from a pcap or pcapng file."""
    try:
        f = open(path, "rb")
    except OSError as e:
        raise UserError("cannot open %s: %s" % (path, e.strerror))
    with f:
        magic = f.read(4)
        if magic == b"\x0a\x0d\x0d\x0a":
            f.seek(0)
            yield from _read_pcapng(f)
            return
        for end in "<>":
            m = struct.unpack(end + "I", magic)[0] if len(magic) == 4 else 0
            if m in (0xA1B2C3D4, 0xA1B23C4D):
                break
        else:
            raise UserError("%s is not a pcap or pcapng file (gzip? decompress it first)" % path)
        scale = 1e6 if m == 0xA1B2C3D4 else 1e9
        linktype = struct.unpack(end + "HHiIII", f.read(20))[5] & 0xFFFF
        while True:
            head = f.read(16)
            if len(head) < 16:
                return
            sec, frac, n, orig = struct.unpack(end + "IIII", head)
            if n > 1 << 24:
                raise UserError("corrupt record in %s" % path)
            frame = f.read(n)
            if len(frame) < n:
                return
            yield sec + frac / scale, linktype, frame, orig


def _read_pcapng(f):
    end, ifaces = "<", []
    while True:
        head = f.read(8)
        if len(head) < 8:
            return
        if head[:4] == b"\x0a\x0d\x0d\x0a":
            order = f.read(4)
            end = "<" if order == b"\x4d\x3c\x2b\x1a" else ">"
            n = struct.unpack(end + "I", head[4:])[0]
            f.read(n - 12)
            ifaces = []
            continue
        kind, n = struct.unpack(end + "II", head)
        if n < 12 or n > 1 << 26:
            raise UserError("corrupt pcapng block")
        body = f.read(n - 8)[:-4]
        if len(body) < n - 12:
            return
        if kind == 1:
            link, off, res = struct.unpack_from(end + "H", body)[0], 8, 1e6
            while off + 4 <= len(body):
                code, size = struct.unpack_from(end + "HH", body, off)
                if code == 0:
                    break
                if code == 9 and size == 1:
                    r = body[off + 4]
                    res = 2.0 ** (r & 127) if r & 128 else 10.0 ** r
                off += 4 + (size + 3 & ~3)
            ifaces.append((link, res))
        elif kind == 6:
            idx, hi, lo, cap, orig = struct.unpack_from(end + "IIIII", body)
            if idx < len(ifaces):
                yield ((hi << 32) + lo) / ifaces[idx][1], ifaces[idx][0], body[20:20 + cap], orig
        elif kind == 3 and ifaces:
            orig = struct.unpack_from(end + "I", body)[0]
            yield 0.0, ifaces[0][0], body[4:4 + orig], orig
