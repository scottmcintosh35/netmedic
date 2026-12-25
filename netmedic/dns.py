"""A small DNS client: UDP, TCP and DNS-over-TLS queries, and iterative resolution from the root."""
import ipaddress
import os
import re
import select
import socket
import ssl
import struct
import time

from . import settings
from .core import UserError, read_file, run

TYPES = {"A": 1, "NS": 2, "CNAME": 5, "SOA": 6, "PTR": 12, "HINFO": 13, "MX": 15, "TXT": 16, "AAAA": 28,
         "SRV": 33, "NAPTR": 35, "DS": 43, "SSHFP": 44, "RRSIG": 46, "NSEC": 47, "DNSKEY": 48, "NSEC3": 50,
         "TLSA": 52, "SVCB": 64, "HTTPS": 65, "ANY": 255, "CAA": 257}
NAMES = {v: k for k, v in TYPES.items()}
RCODES = {0: "NOERROR", 1: "FORMERR", 2: "SERVFAIL", 3: "NXDOMAIN", 4: "NOTIMP", 5: "REFUSED", 9: "NOTAUTH"}
ROOTS = ["198.41.0.4", "199.9.14.201", "192.33.4.12", "199.7.91.13", "192.203.230.10", "192.5.5.241"]
PUBLIC = [("Cloudflare", "1.1.1.1"), ("Google", "8.8.8.8"), ("Quad9", "9.9.9.9")]


INTERNAL_ENDINGS = (".local", ".lan", ".internal", ".intranet", ".corp", ".home", ".private", ".home.arpa", ".localdomain", ".in-addr.arpa", ".ip6.arpa")


class DnsError(Exception):
    pass


class PolicyError(UserError, DnsError):
    """The administrator does not allow asking this server."""


# --- which servers may be asked ----------------------------------------------------------------------

def policy():
    s = settings.current()
    return "offline" if s["offline"] else s["dns_policy"]


def permitted(server, how=None):
    """May this server be asked at all, under the administrator's policy?"""
    how = how or policy()
    s = settings.current()
    if how in ("ask", "public"):
        return True
    try:
        private = not ipaddress.ip_address(server.split("%")[0]).is_global
    except ValueError:
        return False
    if how == "approved":
        return server in s["dns_approved"] or server.startswith("127.")
    if how == "internal":
        return private or server in s["dns_internal"] or server in [ip for ip, _ in resolvers()]
    return private


def is_internal(name):
    """Names that must never be sent to a public server without being asked to."""
    name = name.lower().rstrip(".")
    domains = settings.current()["internal_domains"] + [d.lower().strip(".") for d in search_domains()]
    return "." not in name or name.endswith(INTERNAL_ENDINGS) or any(d and (name == d or name.endswith("." + d)) for d in domains)


def second_opinions(name):
    """[(server, label)] to ask automatically when a name does not resolve: configured ones, and public ones only with permission."""
    s = settings.current()
    out = resolvers()[:3]
    if is_internal(name):
        out += [(ip, "internal DNS") for ip in s["dns_internal"]]
    elif policy() == "public":
        out += [(ip, n) for n, ip in PUBLIC[:1]]
    seen = set()
    return [(ip, label) for ip, label in out if permitted(ip) and not (ip in seen or seen.add(ip))]


def evaluate(reply, rtype="A"):
    """One meaning of a DNS answer for every tool: (kind, usable, words). `reply` may be a DnsError."""
    if isinstance(reply, Exception):
        return "failed", False, str(reply)
    if reply["status"] == "NXDOMAIN":
        return "missing", False, "NXDOMAIN"
    if reply["status"] != "NOERROR":
        return "failed", False, reply["status"]
    if not any(a["type"] == rtype or rtype == "ANY" for a in reply["answers"]):
        return "empty", False, "no address record" if rtype in ("A", "AAAA") else "no records of this type"
    return "usable", True, "NOERROR"


def ask_address(server, name, timeout=2.0, tries=2):
    """Ask for an IPv4 address and, if there is none, for an IPv6 one. Returns (kind, usable, words, ms)."""
    ms = 0.0
    for rtype in ("A", "AAAA"):
        try:
            r = query(server, name, rtype, timeout, tries)
        except DnsError as e:
            return evaluate(e) + (None,)
        ms += r["ms"]
        kind, usable, words = evaluate(r, rtype)
        if usable or kind != "empty":
            break
    return kind, usable, words, ms


def encode_name(name):
    out = b""
    name = name.rstrip(".")
    for label in name.split(".") if name else []:
        try:
            raw = label.encode("ascii") if label.isascii() else label.encode("idna")
        except UnicodeError:
            raise UserError("not a valid DNS name: %s" % name)
        if not 0 < len(raw) < 64:
            raise UserError("not a valid DNS name: %s" % name)
        out += bytes([len(raw)]) + raw
    if len(out) > 254:
        raise UserError("DNS name too long: %s" % name)
    return out + b"\0"


def decode_name(msg, off):
    labels, end, jumps = [], None, 0
    while True:
        n = msg[off]
        if n & 0xC0 == 0xC0:
            if end is None:
                end = off + 2
            off = (n & 0x3F) << 8 | msg[off + 1]
            jumps += 1
            if jumps > 60:
                raise DnsError("compression loop in reply")
            continue
        off += 1
        if n == 0:
            break
        labels.append(msg[off:off + n].decode("latin-1"))
        off += n
    return ".".join(labels) + ".", end if end is not None else off


def build(name, rtype, recurse=True, dnssec=False):
    qid = struct.unpack("!H", os.urandom(2))[0]
    msg = struct.pack("!HHHHHH", qid, 0x0100 if recurse else 0, 1, 0, 0, 1)
    msg += encode_name(name) + struct.pack("!HH", rtype, 1)
    return qid, msg + b"\0" + struct.pack("!HHIH", 41, 1232, 0x8000 if dnssec else 0, 0)


def _rdata(msg, off, length, rtype):
    raw = msg[off:off + length]
    if rtype in (1, 28):
        return str(ipaddress.ip_address(raw))
    if rtype in (2, 5, 12):
        return decode_name(msg, off)[0]
    if rtype == 6:
        mname, p = decode_name(msg, off)
        rname, p = decode_name(msg, p)
        return "%s %s %d %d %d %d %d" % ((mname, rname) + struct.unpack_from("!5I", msg, p))
    if rtype == 15:
        return "%d %s" % (struct.unpack_from("!H", raw)[0], decode_name(msg, off + 2)[0])
    if rtype == 16:
        parts, p = [], 0
        while p < len(raw):
            parts.append(raw[p + 1:p + 1 + raw[p]].decode("utf-8", "replace"))
            p += 1 + raw[p]
        return '"%s"' % "".join(parts)
    if rtype == 33:
        return "%d %d %d %s" % (struct.unpack_from("!HHH", raw) + (decode_name(msg, off + 6)[0],))
    if rtype == 257:
        n = raw[1]
        return '%d %s "%s"' % (raw[0], raw[2:2 + n].decode("latin-1"), raw[2 + n:].decode("latin-1"))
    if rtype == 43:
        return "%d %d %d %s" % (struct.unpack_from("!HBB", raw) + (raw[4:].hex(),))
    if rtype == 48:
        flags, proto, alg = struct.unpack_from("!HBB", raw)
        return "%d %d %d (%s, %d-byte key)" % (flags, proto, alg, "KSK" if flags & 1 else "ZSK", len(raw) - 4)
    if rtype == 46:
        covered, alg, _, _, expires, start, tag = struct.unpack_from("!HBBIIIH", raw)
        fmt = lambda t: time.strftime("%Y-%m-%d", time.gmtime(t))
        return "%s alg %d key %d valid %s to %s by %s" % (
            NAMES.get(covered, covered), alg, tag, fmt(start), fmt(expires), decode_name(msg, off + 18)[0])
    if rtype == 52:
        return "%d %d %d %s" % (raw[0], raw[1], raw[2], raw[3:].hex())
    if rtype in (64, 65):
        return "%d %s (+%d bytes of parameters)" % (
            struct.unpack_from("!H", raw)[0], decode_name(msg, off + 2)[0], length - 3)
    return raw.hex()


def parse(msg):
    try:
        qid, flags, qd, an, ns, ar = struct.unpack_from("!HHHHHH", msg)
        off = 12
        question = None
        for _ in range(qd):
            question, off = decode_name(msg, off)
            off += 4
        sections = []
        for count in (an, ns, ar):
            rows = []
            for _ in range(count):
                name, off = decode_name(msg, off)
                rtype, _, ttl, length = struct.unpack_from("!HHIH", msg, off)
                off += 10
                if off + length > len(msg):
                    raise DnsError("truncated reply")
                if rtype != 41:
                    rows.append({"name": name, "type": NAMES.get(rtype, "TYPE%d" % rtype), "ttl": ttl,
                                 "data": _rdata(msg, off, length, rtype)})
                off += length
            sections.append(rows)
    except (struct.error, IndexError, ValueError):
        raise DnsError("malformed reply")
    return {"id": qid, "question": question, "status": RCODES.get(flags & 15, str(flags & 15)),
            "response": bool(flags & 0x8000), "authoritative": bool(flags & 0x400),
            "truncated": bool(flags & 0x200), "recursion_available": bool(flags & 0x80),
            "authenticated": bool(flags & 0x20), "answers": sections[0], "authority": sections[1],
            "additional": sections[2]}


def _recv_exact(s, n):
    data = b""
    while len(data) < n:
        part = s.recv(n - len(data))
        if not part:
            raise DnsError("connection closed")
        data += part
    return data


def query(server, name, rtype="A", timeout=2.0, tries=2, tcp=False, tls=False, recurse=True, dnssec=False, port=None):
    """One query to one server. Adds "ms", "server", "transport" and "size". Raises DnsError."""
    if rtype not in TYPES:
        raise UserError("unknown record type %s (known: %s)" % (rtype, " ".join(TYPES)))
    if not permitted(server):
        raise PolicyError("the DNS policy of this netmedic does not allow asking %s" % server)
    qid, msg = build(name, TYPES[rtype], recurse, dnssec)
    fam = socket.AF_INET6 if ":" in server else socket.AF_INET
    port = port or (853 if tls else 53)
    t0 = time.perf_counter()
    try:
        if tcp or tls:
            with socket.create_connection((server, port), timeout) as s:
                if tls:
                    ctx = ssl.create_default_context()
                    ctx.check_hostname = False       # we only know the server by address
                    ctx.verify_mode = ssl.CERT_NONE
                    s = ctx.wrap_socket(s)
                s.sendall(struct.pack("!H", len(msg)) + msg)
                data = _recv_exact(s, struct.unpack("!H", _recv_exact(s, 2))[0])
                if tls:
                    s.close()
            reply = parse(data)
        else:
            reply = None
            with socket.socket(fam, socket.SOCK_DGRAM) as s:
                s.connect((server, port))
                for _ in range(tries):
                    t0 = time.perf_counter()
                    s.send(msg)
                    end = t0 + timeout
                    while not reply and time.perf_counter() < end:
                        if not select.select([s], [], [], max(0, end - time.perf_counter()))[0]:
                            break
                        data = s.recv(65535)
                        if len(data) >= 12 and struct.unpack_from("!H", data)[0] == qid:
                            reply = parse(data)
                    if reply:
                        break
            if not reply:
                raise DnsError("no answer (timed out)")
            if reply["truncated"]:
                return query(server, name, rtype, timeout, tries, True, False, recurse, dnssec, port)
    except socket.timeout:
        raise DnsError("no answer (timed out)")
    except ConnectionRefusedError:
        raise DnsError("port %d refused: no DNS service there" % port)
    except OSError as e:
        raise DnsError(e.strerror or str(e))
    reply.update(ms=(time.perf_counter() - t0) * 1000, server=server, size=len(data),
                 transport="tls" if tls else "tcp" if tcp else "udp")
    return reply


def resolvers():
    """[(address, where it is configured)], following systemd-resolved to its real upstreams."""
    out = []
    for ip in re.findall(r"^\s*nameserver\s+(\S+)", read_file("/etc/resolv.conf", "") or "", re.M):
        out.append((ip, "resolv.conf"))
    if any(ip.startswith("127.0.0.5") for ip, _ in out):
        text = read_file("/run/systemd/resolve/resolv.conf", "") or ""
        for ip in re.findall(r"^\s*nameserver\s+(\S+)", text, re.M):
            if ip not in [o[0] for o in out]:
                out.append((ip, "systemd-resolved upstream"))
    return out


def search_domains():
    m = re.findall(r"^\s*(?:search|domain)\s+(.+)$", read_file("/etc/resolv.conf", "") or "", re.M)
    return m[-1].split() if m else []


def reverse_name(ip):
    return ipaddress.ip_address(ip).reverse_pointer


def trace(name, rtype, timeout=2.0, on_step=None):
    """Follow the delegation from a root server down. Returns the list of steps."""
    servers = [(ip, "root") for ip in ROOTS]
    zone, steps = ".", []
    for _ in range(20):
        reply, failures = None, []
        for ip, ns in servers[:4]:
            try:
                reply = query(ip, name, rtype, timeout, tries=1, recurse=False)
            except DnsError as e:
                failures.append("%s (%s): %s" % (ns, ip, e))
                continue
            if reply["status"] in ("NOERROR", "NXDOMAIN"):
                break
            failures.append("%s (%s): %s" % (ns, ip, reply["status"]))
            reply = None
        step = {"zone": zone, "failures": failures, "server": ip if servers else None,
                "ns": ns if servers else None, "ms": reply["ms"] if reply else None,
                "status": reply["status"] if reply else "FAILED", "answers": reply["answers"] if reply else []}
        steps.append(step)
        if on_step:
            on_step(step)
        if not reply or reply["answers"] or reply["status"] == "NXDOMAIN" or reply["authoritative"]:
            break
        ns_rows = [r for r in reply["authority"] if r["type"] == "NS"]
        if not ns_rows:
            break
        zone = ns_rows[0]["name"]
        glue = {r["name"].lower(): r["data"] for r in reply["additional"] if r["type"] == "A"}
        servers = [(glue[r["data"].lower()], r["data"]) for r in ns_rows if r["data"].lower() in glue]
        if not servers:                 # no glue: resolve the name server names normally
            for r in ns_rows[:3]:
                try:
                    servers.append((socket.gethostbyname(r["data"]), r["data"]))
                except (OSError, UnicodeError):
                    step["failures"].append("%s: cannot resolve this name server" % r["data"])
    return steps


def flush_hint():
    code, _, _ = run(["resolvectl", "--version"], 3)
    return "resolvectl flush-caches" if code == 0 else "restart nscd or dnsmasq, if you run one"
