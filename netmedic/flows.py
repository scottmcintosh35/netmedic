"""Reading the reports about traffic that firewalls, routers and switches send: NetFlow 5 and 9, IPFIX, and sFlow 5.

A report says who sent how much to whom over which port, and never what. NetFlow 9 and IPFIX explain the form of their records in
templates that come every few minutes; until then the records cannot be read. Anything in a packet may be wrong or made up, so
nothing here trusts a length or a number.
"""
import socket
import struct
import time

TEMPLATES, FIELDS, KEPT = 4000, 200, 7200                  # templates that are kept; fields of one; seconds until one that was not repeated is forgotten
MOST = 1 << 50                                             # bytes of one flow: more is nonsense
REVERSE = 29305                                            # the number under which IPFIX describes the way back of a connection
SFLOW = {5: "sFlow 5"}


class Strange(Exception):
    """The packet is none that can be read."""


def _ip(raw):
    """An address as text. One of IPv4 that is packed in IPv6 is written as IPv4."""
    if len(raw) == 4:
        return socket.inet_ntop(socket.AF_INET, raw)
    if len(raw) == 16:
        return socket.inet_ntop(socket.AF_INET, raw[12:]) if raw[:12] == b"\0" * 10 + b"\xff\xff" else socket.inet_ntop(socket.AF_INET6, raw)
    return ""


class Reader:
    """Remembers the templates of each sender. read() returns (kind, [(from, to, protocol, port, port, bytes, packets)], was it only a sample)."""

    def __init__(self):
        self.templates, self.rates, self.ways = {}, {}, {}
        self.waiting = 0                                   # sets of records whose template was not there yet

    def read(self, data, source, now=None):
        now = time.time() if now is None else now
        try:
            version = struct.unpack_from("!H", data)[0]
            if version == 5:
                return self._five(data)
            if version == 9:
                return self._nine(data, source, now)
            if version == 10:
                return self._ipfix(data, source, now)
            if version == 0 and struct.unpack_from("!I", data)[0] == 5:
                return self._sflow(data)
        except (struct.error, IndexError, ValueError):
            raise Strange("it is cut off or damaged")
        raise Strange("it is neither NetFlow 5 or 9, IPFIX nor sFlow 5")

    # --- NetFlow 5

    @staticmethod
    def _five(data):
        n, mode = struct.unpack_from("!H", data, 2)[0], struct.unpack_from("!H", data, 22)[0]
        rate, out = max(1, mode & 0x3fff) if mode >> 14 else 1, []
        for i in range(min(n, 30, (len(data) - 24) // 48)):
            at = 24 + 48 * i
            packets, octets = struct.unpack_from("!II", data, at + 16)
            sport, dport = struct.unpack_from("!HH", data, at + 32)
            out.append((_ip(data[at:at + 4]), _ip(data[at + 4:at + 8]), data[at + 38], sport, dport, octets * rate, packets * rate))
        return "NetFlow 5", out, rate > 1

    # --- NetFlow 9 and IPFIX

    def _nine(self, data, source, now):
        domain = struct.unpack_from("!I", data, 16)[0]
        return self._sets(data, 20, len(data), (source, 9, domain), now, "NetFlow 9", 0, 1)

    def _ipfix(self, data, source, now):
        length, domain = struct.unpack_from("!H", data, 2)[0], struct.unpack_from("!I", data, 12)[0]
        return self._sets(data, 16, min(length, len(data)), (source, 10, domain), now, "IPFIX", 2, 3)

    def _sets(self, data, at, end, who, now, kind, plain, options):
        out = []
        while at + 4 <= end:
            number, length = struct.unpack_from("!HH", data, at)
            if length < 4 or at + length > end:
                break
            body = data[at + 4:at + length]
            at += length
            if number == plain:
                self._learn(body, who, now)
            elif number == options:
                self._learn_options(body, who, now)
            elif number >= 256:
                t = self.templates.get(who + (number,))
                if not t or not 0 <= now - t[0] < KEPT:
                    self.waiting += 1
                    continue
                self._records(body, who, t, now, out)
        rate = self.rates.get(who, 1)
        if rate > 1:
            out = [f[:5] + (f[5] * rate, f[6] * rate) for f in out]
        return kind, out, rate > 1

    def _store(self, key, now, options, fields):
        if len(self.templates) >= TEMPLATES and key not in self.templates:
            for k in sorted(self.templates, key=lambda k: self.templates[k][0])[:TEMPLATES // 4]:
                del self.templates[k]
        least = sum(1 if n == 65535 else n for _, n, _ in fields)
        if least:                                          # one without any length would never end
            self.templates[key] = (now, options, fields, least)

    @staticmethod
    def _fields(body, at, n, company):
        """[(number, length, company)] and where they end. company: IPFIX marks the fields of other companies with the highest bit."""
        out = []
        for _ in range(n):
            kind, length = struct.unpack_from("!HH", body, at)
            at, owner = at + 4, 0
            if company and kind & 0x8000:
                kind, owner, at = kind & 0x7fff, struct.unpack_from("!I", body, at)[0], at + 4
            out.append((kind, length, owner))
        return out, at

    def _learn(self, body, who, now):
        at = 0
        while at + 4 <= len(body):
            number, n = struct.unpack_from("!HH", body, at)
            if number < 256 or n > FIELDS:
                return
            at += 4
            if not n:                                      # IPFIX takes a template back
                self.templates.pop(who + (number,), None)
                continue
            fields, at = self._fields(body, at, n, who[1] == 10)
            self._store(who + (number,), now, False, fields)

    def _learn_options(self, body, who, now):
        """Templates of records about the sender itself. Only one thing in them matters: of how many packets one was counted."""
        if who[1] == 9:
            number, scope, rest = struct.unpack_from("!HHH", body)
            n, at = (scope + rest) // 4, 6
        else:
            number, n, _ = struct.unpack_from("!HHH", body)
            at = 6
        if number < 256 or not 0 < n <= FIELDS:
            return
        fields, _ = self._fields(body, at, n, who[1] == 10)
        if who[1] == 9:                                    # the first ones say what it is about, with numbers of their own
            fields = [(0 if 4 * i < scope else k, length, c) for i, (k, length, c) in enumerate(fields)]
        self._store(who + (number,), now, True, fields)

    def _records(self, body, who, template, now, out):
        _, options, fields, least = template
        at = 0
        while at + least <= len(body):
            v = {}
            for kind, length, owner in fields:
                if length == 65535:
                    length, at = body[at], at + 1
                    if length == 255:
                        length, at = struct.unpack_from("!H", body, at)[0], at + 2
                raw, at = body[at:at + length], at + length
                if at > len(body):
                    return
                if not owner:
                    v.setdefault(kind, raw)
                elif owner == REVERSE and kind in (1, 2):
                    v[-kind] = raw
            if options:
                self._rate(who, v)
            else:
                self._flow(who, v, now, out)

    def _rate(self, who, v):
        """Field 34, 50 or 305: one packet of so many. 306 is how many follow each other are left out after those of 305."""
        n = {k: int.from_bytes(v[k], "big") for k in (34, 50, 305, 306) if k in v}
        rate = (n[305] + n[306]) // max(1, n[305]) if n.get(305) and 306 in n else n.get(34) or n.get(50) or 0
        if 0 < rate <= 1 << 20:
            if len(self.rates) > TEMPLATES:
                self.rates.clear()
            self.rates[who] = rate

    def _flow(self, who, v, now, out):
        number = lambda *keys: next((int.from_bytes(v[k], "big") for k in keys if k in v), 0)          # noqa: E731
        a, b = _ip(v.get(8) or v.get(27) or b""), _ip(v.get(12) or v.get(28) or b"")
        if not a or not b:
            return
        if 61 in v:                                        # a sender that counts what comes in and what goes out counts everything twice
            if not number(61):
                if len(self.ways) > TEMPLATES:
                    self.ways.clear()
                self.ways[who] = now
            elif 0 <= now - self.ways.get(who, -KEPT) < KEPT:
                return
        proto, sport, dport = number(4) & 255, number(7) & 65535, number(11) & 65535
        there, back = number(1, 231, 85, 23), number(-1, 232)
        for f in ((a, b, proto, sport, dport, there, number(2, 298, 86, 24)), (b, a, proto, dport, sport, back, number(-2, 299))):
            if 0 < f[5] < MOST:
                out.append(f)

    # --- sFlow 5: the beginning of one packet of many

    def _sflow(self, data):
        at = 8 + {1: 4, 2: 16}[struct.unpack_from("!I", data, 4)[0]] + 12 if struct.unpack_from("!I", data, 4)[0] in (1, 2) else None
        if at is None:
            raise Strange("the address of the sender is of an unknown kind")
        n, out, sampled = struct.unpack_from("!I", data, at)[0], [], False
        at += 4
        for _ in range(min(n, 500)):
            if at + 8 > len(data):
                break
            kind, length = struct.unpack_from("!II", data, at)
            body, at = data[at + 8:at + 8 + length], at + 8 + length
            if kind not in (1, 3) or len(body) < length:
                continue
            rate, records = struct.unpack_from("!I", body, 8 if kind == 1 else 12)[0], struct.unpack_from("!I", body, 28 if kind == 1 else 40)[0]
            f = self._sample(body, 32 if kind == 1 else 44, records)
            rate = min(max(1, rate), 1 << 24)
            sampled = sampled or rate > 1
            if f:
                out.append(f[:5] + (f[5] * rate, rate))
        return "sFlow 5", out, sampled

    def _sample(self, body, at, records):
        found = None
        for _ in range(min(records, 50)):
            if at + 8 > len(body):
                break
            kind, length = struct.unpack_from("!II", body, at)
            r, at = body[at + 8:at + 8 + length], at + 8 + (length + 3 & ~3)
            if kind == 1 and len(r) >= 16:
                protocol, size, _, held = struct.unpack_from("!IIII", r)
                f = self._packet(protocol, r[16:16 + held], size)
                if f:
                    return f
            elif kind == 3 and len(r) >= 24:
                size, proto = struct.unpack_from("!II", r)
                sport, dport = struct.unpack_from("!II", r, 16)
                found = (_ip(r[8:12]), _ip(r[12:16]), proto & 255, sport & 65535, dport & 65535, size)
            elif kind == 4 and len(r) >= 48:
                size, proto = struct.unpack_from("!II", r)
                sport, dport = struct.unpack_from("!II", r, 40)
                found = (_ip(r[8:24]), _ip(r[24:40]), proto & 255, sport & 65535, dport & 65535, size)
        return found

    @staticmethod
    def _packet(protocol, p, size):
        """What the beginning of a packet says: protocol 1 is Ethernet, 11 IPv4, 12 IPv6."""
        at, kind = 0, {11: 0x0800, 12: 0x86dd}.get(protocol)
        if protocol == 1:
            at, kind = 14, int.from_bytes(p[12:14], "big")
            while kind in (0x8100, 0x88a8, 0x9100) and at + 4 <= len(p):          # the number of a VLAN
                kind, at = int.from_bytes(p[at + 2:at + 4], "big"), at + 4
        p = p[at:]
        if kind == 0x0800 and len(p) >= 20 and p[0] >> 4 == 4:
            proto, a, b, rest, piece = p[9], p[12:16], p[16:20], p[4 * (p[0] & 15):], struct.unpack_from("!H", p, 6)[0] & 0x1fff
        elif kind == 0x86dd and len(p) >= 40 and p[0] >> 4 == 6:
            proto, a, b, rest, piece = p[6], p[8:24], p[24:40], p[40:], 0
        else:
            return None
        sport, dport = struct.unpack_from("!HH", rest) if proto in (6, 17, 132) and len(rest) >= 4 and not piece else (0, 0)
        return (_ip(a), _ip(b), proto, sport, dport, size) if 0 < size < 1 << 20 else None
