"""Makes the packets that firewalls and switches send about the traffic: NetFlow 5 and 9, IPFIX and sFlow 5. The addresses are invented.

A flow is (from, to, protocol, port, port, bytes, packets)."""
import ipaddress
import struct


def ip(text):
    return ipaddress.ip_address(text).packed


def five(flows, rate=0):
    out = struct.pack("!HHIIIIBBH", 5, len(flows), 1, 0, 0, 0, 0, 0, (1 << 14 | rate) if rate else 0)
    for a, b, proto, sport, dport, size, n in flows:
        out += ip(a) + ip(b) + ip("0.0.0.0") + struct.pack("!HHIIIIHHBBBBHHBBH", 1, 2, n, size, 0, 0, sport, dport, 0, 0, proto, 0, 0, 0, 24, 24, 0)
    return out


def _set(number, body):
    body += b"\0" * (-len(body) % 4)
    return struct.pack("!HH", number, 4 + len(body)) + body


def _form(six=False, more=()):
    return [(27 if six else 8, 16 if six else 4), (28 if six else 12, 16 if six else 4), (4, 1), (7, 2), (11, 2), (1, 8), (2, 4)] + list(more)


def _template(number, fields):
    return struct.pack("!HH", number, len(fields)) + b"".join(struct.pack("!HH", *f) for f in fields)


def _rows(flows, more=b""):
    return b"".join(ip(a) + ip(b) + struct.pack("!BHHQI", proto, sport, dport, size, n) + more for a, b, proto, sport, dport, size, n in flows)


def nine(flows, template=True, six=False, way=None, rate=0, domain=1):
    """way: 0 for what comes in, 1 for what goes out. rate: says in a record of its own that one of so many packets was counted."""
    more = [(61, 1)] if way is not None else []
    out = struct.pack("!HHIIII", 9, 1, 1, 0, 0, domain)
    if template:
        out += _set(0, _template(256, _form(six, more)))
    if rate:
        out += _set(1, struct.pack("!HHH", 300, 4, 4) + struct.pack("!HHHH", 1, 4, 34, 4)) + _set(300, struct.pack("!II", 0, rate))
    return out + _set(256, _rows(flows, bytes([way]) if way is not None else b""))


def ipfix(flows, template=True, back=None, text=b""):
    """back: bytes of the way back, in a field of their own. text: a field without a fixed length before it."""
    fields = b"".join(struct.pack("!HH", *f) for f in _form()) + (struct.pack("!HHI", 0x8001, 8, 29305) if back is not None else b"") + (struct.pack("!HH", 82, 65535) if text else b"")
    n = 7 + (back is not None) + bool(text)
    size = bytes([len(text)]) + text if len(text) < 255 else b"\xff" + struct.pack("!H", len(text)) + text
    body = (_set(2, struct.pack("!HH", 256, n) + fields) if template else b"") + _set(256, _rows(flows, (struct.pack("!Q", back) if back is not None else b"") + (size if text else b"")))
    return struct.pack("!HHIII", 10, 16 + len(body), 0, 0, 1) + body


def packet(a, b, proto, sport, dport, vlan=None):
    """The beginning of an Ethernet packet."""
    six = ":" in a
    head = b"\0\0\x5e\0\x53\x01\0\0\x5e\0\x53\x02" + (struct.pack("!HH", 0x8100, vlan) if vlan else b"") + struct.pack("!H", 0x86dd if six else 0x0800)
    return head + (struct.pack("!IHBB", 6 << 28, 8, proto, 64) if six else struct.pack("!BBHHHBBH", 0x45, 0, 100, 1, 0, 64, proto, 0)) + ip(a) + ip(b) + struct.pack("!HHHH", sport, dport, 8, 0)


def sflow(flows, rate=512, vlan=None, wide=False, plain=False):
    """Each flow is one packet with so many bytes. wide: the longer form of a sample. plain: without the packet itself."""
    out = struct.pack("!III", 0, 0, 0)[:0] + struct.pack("!II", 5, 1) + ip("192.0.2.9") + struct.pack("!IIII", 0, 1, 1, len(flows))
    for a, b, proto, sport, dport, size, _ in flows:
        if plain:
            kind, r = 3, struct.pack("!II", size, proto) + ip(a) + ip(b) + struct.pack("!IIII", sport, dport, 0, 0)
        else:
            p = packet(a, b, proto, sport, dport, vlan)
            kind, r = 1, struct.pack("!IIII", 1, size, 4, len(p)) + p + b"\0" * (-len(p) % 4)
        head = struct.pack("!IIIIIIIIIII", 1, 0, 3, rate, 0, 0, 0, 3, 0, 4, 1) if wide else struct.pack("!IIIIIIII", 1, 3, rate, 0, 0, 3, 4, 1)
        body = head + struct.pack("!II", kind, len(r)) + r
        out += struct.pack("!II", 3 if wide else 1, len(body)) + body
    return out
