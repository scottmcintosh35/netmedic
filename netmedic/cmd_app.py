"""Application layer: dns, http, tls, ntp, snmp, whois."""
import calendar
import http.client
import os
import re
import select
import socket
import ssl
import struct
import tempfile
import time
from urllib.parse import urljoin, urlsplit

from . import dns, probe, settings
from .cmd_path import _family
from .core import UserError, clean, human_time, ms, run, ui
from .privacy import safe_url
from .results import Problem, classify_response


# --- dns -----------------------------------------------------------------------------

def _print_answers(rows):
    ui.table(["NAME", "TTL", "TYPE", "DATA"], [[r["name"], r["ttl"], r["type"], r["data"]] for r in rows])


def cmd_dns(args):
    name, rtype = args.name, args.type.upper()
    try:
        ip = probe.lookup(name) if re.match(r"^[\d.]+$|:", name) else None
        if ip:
            name, rtype = dns.reverse_name(ip), "PTR"
    except (UserError, ValueError):
        pass
    if args.trace:
        ui.head("Delegation path for %s %s" % (name, rtype))

        def show(s):
            ui.item("ok" if s["status"] in ("NOERROR",) else "bad", "%-24s asked %s (%s) %s  %s" % (
                s["zone"], s["ns"], s["server"], ms(s["ms"]), s["status"]))
            for f in s["failures"]:
                ui.item("warn", "    " + f)
        steps = dns.trace(name, rtype, args.timeout, show)
        if steps[-1]["answers"]:
            _print_answers(steps[-1]["answers"])
        return steps, 0 if steps[-1]["answers"] else 1

    if args.server:
        servers = [(probe.lookup(args.server), "given")]
    else:
        servers = dns.resolvers()
        if not servers and not args.compare:
            raise UserError("no nameserver in /etc/resolv.conf; use @SERVER, for example: netmedic dns %s @1.1.1.1" % name)
        if args.compare:
            servers += [(ip, "internal DNS") for ip in settings.current()["dns_internal"] if ip not in [s for s, _ in servers]]
            servers += [(ip, label) for label, ip in dns.PUBLIC if ip not in [s for s, _ in servers]]
            refused = [ip for ip, _ in servers if not dns.permitted(ip)]
            servers = [s for s in servers if s[0] not in refused]
            if refused:
                ui.item("info", "not asked, because the DNS policy of netmedic does not allow it: %s" % ", ".join(refused))
            if not servers:
                raise UserError("the DNS policy of this netmedic allows none of the servers")
        else:
            servers = servers[:1]
    results = []
    for ip, label in servers:
        try:
            r = dns.query(ip, name, rtype, args.timeout, tcp=args.tcp, tls=args.tls, dnssec=args.dnssec)
        except dns.PolicyError:
            raise
        except dns.DnsError as e:
            r = {"server": ip, "status": "FAILED", "error": str(e), "answers": [], "ms": None}
        r["label"] = label
        r["usable"] = "error" not in r and dns.evaluate(r, rtype)[1]
        results.append(r)
    if args.compare:
        ui.head("%s %s, asked of every resolver" % (name, rtype))
        ui.table(["SERVER", "WHERE", "STATUS", "TIME", "ANSWER"],
                 [[r["server"], r["label"], (r["status"], "ok" if r["usable"] else "warn" if r["status"] == "NOERROR" else "bad"), ms(r["ms"]),
                   r.get("error") or not r["usable"] and r["status"] == "NOERROR" and "no records of this type" or ", ".join(sorted(a["data"] for a in r["answers"]))[:100]] for r in results])
        good = [r for r in results if r["usable"]]
        sets = {tuple(sorted(a["data"] for a in r["answers"] if a["type"] == rtype)) for r in good}
        if len({(r["status"], r["usable"]) for r in results}) > 1:
            ui.item("warn", "the resolvers disagree about whether this name exists or can be reached")
        elif len(sets) > 1:
            ui.item("info", "answers differ: normal for CDNs and load balancing, otherwise stale caches or split DNS",
                    "Clear the local cache: " + dns.flush_hint())
        elif good:
            ui.item("ok", "every resolver gives the same answer")
        else:
            ui.item("warn", "no resolver has a record of this type")
        return results, 0 if good else 1
    r = results[0]
    ui.head("%s %s from %s" % (name, rtype, r["server"]))
    if r["status"] == "FAILED":
        ui.item("bad", r["error"])
        return r, 1
    if r["answers"]:
        _print_answers(r["answers"])
    ui.item("ok" if r["status"] == "NOERROR" and r["answers"] else "bad" if r["status"] != "NOERROR" else "warn",
            "%s%s in %.1f ms over %s%s%s" % (r["status"], "" if r["answers"] else " with no records of this type", r["ms"],
                                             r["transport"].upper(), ", authoritative" if r["authoritative"] else "",
                                             ", DNSSEC validated" if r["authenticated"] else ""),
            {"NXDOMAIN": "The name does not exist. Check the spelling and the search domains.",
             "SERVFAIL": "The resolver failed: broken delegation or DNSSEC. Try: netmedic dns %s --trace" % name,
             "REFUSED": "This server does not answer queries from you."}.get(r["status"]))
    return r, 0 if r["status"] == "NOERROR" and r["answers"] else 1


# --- tls -----------------------------------------------------------------------------

def _decode_der(der):
    """Certificate fields without verification: CPython's own decoder, or the openssl program."""
    pem = ssl.DER_cert_to_PEM_cert(der)
    fd, path = tempfile.mkstemp(suffix=".pem")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(pem)
        try:
            return ssl._ssl._test_decode_cert(path)
        except (AttributeError, ssl.SSLError):
            code, out, _ = run(["openssl", "x509", "-in", path, "-noout", "-subject", "-issuer", "-enddate", "-startdate"])
            if code:
                return {}
            get = lambda k: (re.search(k + r"=\s*(.+)", out) or [None, ""])[1]
            return {"notAfter": get("notAfter"), "notBefore": get("notBefore"),
                    "subject": ((("commonName", get("subject")),),), "issuer": ((("commonName", get("issuer")),),)}
    finally:
        os.unlink(path)


def _rdn(name):
    d = {k: v for part in name or () for k, v in part}
    return d.get("commonName") or d.get("organizationName") or "?"


STARTTLS = {"smtp": (b"EHLO netmedic\r\n", b"STARTTLS\r\n", 25), "imap": (None, b"a1 STARTTLS\r\n", 143),
            "pop3": (None, b"STLS\r\n", 110), "ftp": (None, b"AUTH TLS\r\n", 21)}


def _starttls(s, proto):
    hello, cmd, _ = STARTTLS[proto]
    s.recv(4096)
    if hello:
        s.sendall(hello)
        s.recv(4096)
    s.sendall(cmd)
    answer = s.recv(4096)
    if not re.match(rb"(220|a1 OK|\+OK|234)", answer):
        raise UserError("server refused STARTTLS: %s" % clean(answer[:80].decode("latin-1")))


def tls_connect(ip, port, sni, timeout=5.0, verify=True, version=None, starttls=None, alpn=None):
    ctx = ssl.create_default_context()
    if not verify:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    if version:
        ctx.set_ciphers("ALL:@SECLEVEL=0")
        ctx.minimum_version = ctx.maximum_version = version
    if alpn:
        ctx.set_alpn_protocols(alpn)
    raw = socket.create_connection((ip, port), timeout)
    try:
        if starttls:
            _starttls(raw, starttls)
        return ctx.wrap_socket(raw, server_hostname=sni)
    except BaseException:
        raw.close()
        raise


def tls_inspect(ip, port, sni, timeout=5.0, versions=False, starttls=None):
    out = {"ip": ip, "port": port, "sni": sni, "trusted": False, "verify_error": None}
    try:
        with tls_connect(ip, port, sni, timeout, starttls=starttls):
            out["trusted"] = True
    except ssl.SSLCertVerificationError as e:
        out["verify_error"] = e.verify_message
        out["verify_code"] = e.verify_code
    except ssl.SSLError as e:
        out["verify_error"] = "handshake failed: %s" % (e.reason or e)
    except ValueError as e:
        out["verify_error"] = str(e)
    try:
        with tls_connect(ip, port, sni, timeout, False, starttls=starttls, alpn=["h2", "http/1.1"]) as s:
            out.update(version=s.version(), cipher=s.cipher()[0], alpn=s.selected_alpn_protocol())
            cert = _decode_der(s.getpeercert(True))
    except ssl.SSLError as e:
        out["handshake_error"] = str(e.reason or e)
        return out
    out.update(subject=_rdn(cert.get("subject")), issuer=_rdn(cert.get("issuer")), not_before=cert.get("notBefore"),
               not_after=cert.get("notAfter"), names=[v for _, v in cert.get("subjectAltName", ())])
    if cert.get("notAfter"):
        out["days_left"] = int((ssl.cert_time_to_seconds(cert["notAfter"]) - time.time()) // 86400)
    if versions:
        out["versions"] = {}
        for label, v in (("TLS 1.0", "TLSv1"), ("TLS 1.1", "TLSv1_1"), ("TLS 1.2", "TLSv1_2"), ("TLS 1.3", "TLSv1_3")):
            try:
                with tls_connect(ip, port, sni, timeout, False, getattr(ssl.TLSVersion, v), starttls):
                    out["versions"][label] = True
            except ValueError:
                out["versions"][label] = None      # this host's OpenSSL cannot speak it
            except (ssl.SSLError, OSError):
                out["versions"][label] = False
    return out


def tls_problems(t):
    out = []
    if t.get("handshake_error"):
        return [Problem("bad", "TLS handshake failed: %s" % t["handshake_error"], "Is this really a TLS port? Protocol or cipher mismatch?", "TLS_HANDSHAKE", observed=t["handshake_error"])]
    days = t.get("days_left")
    if days is not None and days < 0:
        out.append(Problem("bad", "the certificate expired %d days ago" % -days, "Renew it. If it looks valid elsewhere, check this host's clock.", "TLS_EXPIRED",
                           observed="expired %d days ago" % -days, expected="a valid certificate"))
    elif days is not None and days < settings.current()["cert_warn_days"]:
        out.append(Problem("warn", "the certificate expires in %d days" % days, "Check that automatic renewal works.", "TLS_EXPIRES_SOON", observed="%d days left" % days,
                           expected="%d days or more" % settings.current()["cert_warn_days"]))
    err = t["verify_error"]
    if err and not (days is not None and days < 0 and t.get("verify_code") == 10):
        hint = {18: "Self-signed: clients need this certificate installed as trusted.",
                19: "A private or TLS-inspecting CA signed this chain; it is not trusted on this host.",
                20: "The server probably does not send its intermediate certificate, or the CA is private.",
                21: "The server probably does not send its intermediate certificate.",
                62: "The certificate is for other names: %s" % ", ".join(t.get("names", [])[:6]),
                9: "The certificate is not valid yet: check this host's clock."}.get(t.get("verify_code"))
        out.append(Problem("bad", "not trusted: %s" % err, hint, "TLS_UNTRUSTED", observed=err, expected="a trusted certificate"))
    for label in ("TLS 1.0", "TLS 1.1"):
        if t.get("versions", {}).get(label):
            out.append(Problem("warn", "server still accepts obsolete %s" % label, None, "TLS_OLD", observed=label, expected="TLS 1.2 or newer"))
    return out


def cmd_tls(args):
    host, port = probe.parse_target(args.target, STARTTLS[args.starttls][2] if args.starttls else 443)
    ip = probe.lookup(host, args.family)
    ui.head("TLS on %s port %d (%s)" % (host, port, ip))
    try:
        t = tls_inspect(ip, port, args.sni or host, args.timeout, True, args.starttls)
    except OSError as e:
        ui.item("bad", "cannot connect: %s" % (e.strerror or e), "Check the port first: netmedic port %s:%d" % (host, port))
        return {"ip": ip, "port": port, "error": str(e)}, 1
    ui.pairs([("subject", t.get("subject")), ("names", ", ".join(t.get("names", [])[:8])), ("issuer", t.get("issuer")),
              ("valid", "%s to %s" % (t.get("not_before"), t.get("not_after")) if t.get("not_after") else None),
              ("days left", t.get("days_left")), ("negotiated", "%s, %s" % (t.get("version"), t.get("cipher")) if t.get("version") else None),
              ("ALPN", t.get("alpn")),
              ("accepts", ", ".join(k for k, v in t.get("versions", {}).items() if v))])
    problems = tls_problems(t)
    for p in problems:
        ui.item(*p)
    if not problems:
        ui.item("ok", "certificate is trusted and matches %s" % (args.sni or host))
    t["problems"] = [p[1] for p in problems]
    return t, int(any(p[0] == "bad" for p in problems))


# --- http ----------------------------------------------------------------------------

def http_fetch(url, timeout=10.0, verify=True, method="GET", family=0, ip=None, headers=None, limit=1 << 20):
    """One request with every phase timed. No proxy is used."""
    u = urlsplit(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise UserError("not a http(s) URL: %s" % url)
    port = u.port or (443 if u.scheme == "https" else 80)
    t = {"url": url}
    t0 = time.perf_counter()
    ip = ip or probe.lookup(u.hostname, family)
    t1 = time.perf_counter()
    t.update(ip=ip, port=port, dns_ms=(t1 - t0) * 1000)
    s = socket.create_connection((ip, port), timeout)
    try:
        t2 = time.perf_counter()
        t["connect_ms"] = (t2 - t1) * 1000
        if u.scheme == "https":
            ctx = ssl.create_default_context()
            if not verify:
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
            s = ctx.wrap_socket(s, server_hostname=u.hostname)
            t["tls"] = s.version()
        t3 = time.perf_counter()
        t["tls_ms"] = (t3 - t2) * 1000 if u.scheme == "https" else None
        c = http.client.HTTPConnection(u.hostname, port, timeout=timeout)
        c.sock = s
        path = (u.path or "/") + ("?" + u.query if u.query else "")
        host = "[%s]" % u.hostname if ":" in u.hostname else u.hostname
        if u.port:
            host += ":%d" % u.port
        c.request(method, path, headers=dict({"Host": host, "User-Agent": "netmedic", "Accept": "*/*"}, **(headers or {})))
        r = c.getresponse()
        t4 = time.perf_counter()
        body = r.read(limit)
        t5 = time.perf_counter()
    finally:
        s.close()
    t.update(first_byte_ms=(t4 - t3) * 1000, transfer_ms=(t5 - t4) * 1000, total_ms=(t5 - t0) * 1000,
             status=r.status, reason=r.reason, headers=r.getheaders(), bytes=len(body), body=body)
    return t


def http_error(e):
    if isinstance(e, ssl.SSLCertVerificationError):
        return "certificate not trusted: %s" % e.verify_message
    if isinstance(e, ssl.SSLError):
        return "TLS handshake failed: %s" % (e.reason or e)
    if isinstance(e, socket.timeout):
        return "timed out"
    if isinstance(e, http.client.HTTPException):
        return "not a valid HTTP reply (%s)" % type(e).__name__
    return getattr(e, "strerror", None) or str(e)


def cmd_http(args):
    url = args.url if "://" in args.url else "https://" + args.url
    steps, code = [], 0
    for _ in range(10):
        ui.head("%s %s" % (args.method, safe_url(url)))
        try:
            t = http_fetch(url, args.timeout, not args.insecure, args.method, args.family, args.ip if not steps else None)
        except (OSError, http.client.HTTPException) as e:
            ui.item("bad", http_error(e), "Look closer with: netmedic check %s" % urlsplit(url).netloc.rpartition("@")[2])
            steps.append({"url": safe_url(url), "error": http_error(e), "classification": classify_response(error=e)["kind"]})
            return steps, 1
        t.pop("body")
        meaning = classify_response(t["status"])
        t.update(url=safe_url(url), classification=meaning["kind"])
        steps.append(t)
        good = t["status"] < 400
        ui.item("ok" if good else "bad", "%d %s from %s%s, %d bytes%s" % (t["status"], t["reason"], t["ip"], ", " + t["tls"] if t.get("tls") else "", t["bytes"],
                                                                        "" if meaning["kind"] == "success" else " (%s)" % meaning["label"]),
                None if good else "The network is fine: the server answered. The cause is the application, the address or your permission.")
        phases = [("DNS", t["dns_ms"]), ("TCP connect", t["connect_ms"]), ("TLS handshake", t["tls_ms"]),
                  ("wait for first byte", t["first_byte_ms"]), ("transfer", t["transfer_ms"])]
        biggest = max(v or 0 for _, v in phases)
        for label, v in phases:
            if v is not None:
                ui.raw("      %-20s %9.1f ms  %s" % (label, v, ui.paint("#" * int(30 * v / biggest) if biggest else "", "info")))
        ui.raw("      %-20s %9.1f ms" % ("total", t["total_ms"]))
        if t["total_ms"] > 1000:
            slow = max(phases, key=lambda p: p[1] or 0)[0]
            ui.item("warn", "slow, and most of it is: " + slow, {
                "DNS": "The resolver is slow: netmedic dns NAME --compare", "TCP connect": "Network latency or SYN loss: netmedic mtr HOST --tcp",
                "TLS handshake": "Latency, packet loss, or an MTU problem: netmedic mtu HOST",
                "wait for first byte": "The network is fine; the server application is slow.",
                "transfer": "Throughput: loss, congestion or a small window."}[slow])
        if args.headers:
            ui.pairs([(k, v) for k, v in t["headers"]], indent=6)
        location = next((v for k, v in t["headers"] if k.lower() == "location"), None)
        if location and 300 <= t["status"] < 400 and not args.no_follow:
            url = urljoin(url, location)
            continue
        code = 0 if good else 1
        break
    else:
        ui.item("bad", "redirect loop: gave up after 10 redirects")
        code = 1
    return steps, code


# --- ntp -----------------------------------------------------------------------------

def sntp(ip, timeout=2.0):
    """Clock offset against one NTP server, in seconds (positive: this host is behind)."""
    with socket.socket(probe.family_of(ip), socket.SOCK_DGRAM) as s:
        s.connect((ip, 123))
        t1 = time.time()
        tag = struct.pack("!II", int(t1) + 2208988800 & 0xFFFFFFFF, int(t1 % 1 * 2 ** 32))
        s.send(b"\x23" + b"\0" * 39 + tag)
        while True:
            if not select.select([s], [], [], max(0, t1 + timeout - time.time()))[0]:
                raise UserError("no answer")
            data = s.recv(512)
            t4 = time.time()
            if len(data) >= 48 and data[24:32] == tag:
                break
    fields = struct.unpack("!BBbb11I", data[:48])

    def stamp(i):
        sec = fields[i] - 2208988800
        return sec + (2 ** 32 if sec < 0 else 0) + fields[i + 1] / 2 ** 32
    t2, t3 = stamp(11), stamp(13)
    if fields[1] == 0:
        raise UserError("server refused (kiss code %s)" % clean(data[12:16].decode("latin-1")))
    return {"server": ip, "offset": ((t2 - t1) + (t3 - t4)) / 2, "delay_ms": ((t4 - t1) - (t3 - t2)) * 1000,
            "stratum": fields[1], "synchronised": fields[0] >> 6 != 3}


def cmd_ntp(args):
    out, code = [], 1
    ui.head("Clock")
    ui.line("  this host says %s" % time.strftime("%Y-%m-%d %H:%M:%S %Z"))
    for name in args.servers or ["pool.ntp.org", "time.cloudflare.com"]:
        try:
            r = sntp(probe.lookup(name, args.family), args.timeout)
        except (UserError, OSError) as e:
            ui.item("bad", "%s: %s" % (name, e), "UDP port 123 may be blocked.")
            out.append({"server": name, "error": str(e)})
            continue
        off = r["offset"]
        sev = "ok" if abs(off) < 1 else "warn" if abs(off) < 60 else "bad"
        if sev != "bad":
            code = 0
        ui.item(sev, "%s (%s): this host is %.3f s %s; stratum %d, delay %.1f ms%s" % (
            name, r["server"], abs(off), "behind" if off > 0 else "ahead", r["stratum"], r["delay_ms"],
            "" if r["synchronised"] else ", server itself is NOT synchronised"),
            "A wrong clock breaks TLS, Kerberos and logs: timedatectl set-ntp true" if abs(off) >= 1 else None)
        out.append(dict(r, name=name))
    status = run(["chronyc", "tracking"], 3)[1] or run(["timedatectl", "timesync-status"], 3)[1]
    if status:
        ui.head("Local time service")
        for l in status.strip().splitlines()[:8]:
            ui.line("  " + l)
    return out, code


# --- snmp (v1/v2c, read only) -----------------------------------------------------------

def _ber(tag, body):
    n = len(body)
    head = bytes([n]) if n < 128 else bytes([0x80 | (n.bit_length() + 7) // 8]) + n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([tag]) + head + body


def _ber_int(v):
    return _ber(2, v.to_bytes(v.bit_length() // 8 + 1, "big", signed=True))


def _ber_oid(oid):
    parts = [int(x) for x in oid.strip(".").split(".")]
    out = bytes([parts[0] * 40 + parts[1]])
    for p in parts[2:]:
        chunk = [p & 127]
        while p > 127:
            p >>= 7
            chunk.append(p & 127 | 128)
        out += bytes(reversed(chunk))
    return _ber(6, out)


def _ber_read(b, off=0):
    tag, n = b[off], b[off + 1]
    off += 2
    if n & 128:
        size = n & 127
        n = int.from_bytes(b[off:off + size], "big")
        off += size
    if off + n > len(b):
        raise IndexError("short")
    return tag, b[off:off + n], off + n


def _ber_items(b):
    off = 0
    while off < len(b):
        tag, body, off = _ber_read(b, off)
        yield tag, body


def _oid_text(b):
    out, v = [str(b[0] // 40), str(b[0] % 40)], 0
    for x in b[1:]:
        v = v << 7 | x & 127
        if not x & 128:
            out.append(str(v))
            v = 0
    return ".".join(out)


def _snmp_value(tag, b):
    if tag == 2:
        return int.from_bytes(b, "big", signed=True)
    if tag in (0x41, 0x42, 0x43, 0x46):
        return int.from_bytes(b, "big")
    if tag == 0x40:
        return socket.inet_ntoa(b)
    if tag == 6:
        return _oid_text(b)
    if tag == 4:
        text = b.decode("utf-8", "replace")
        return text if text.isprintable() or "\n" in text else ":".join("%02x" % x for x in b)
    return None      # Null, noSuchObject, endOfMibView...


class Snmp:
    def __init__(self, ip, community, port=161, timeout=2.0, version=1):
        self.addr, self.community, self.timeout, self.version = (ip, port), community.encode(), timeout, version
        self.sock = socket.socket(probe.family_of(ip), socket.SOCK_DGRAM)
        self.sock.connect(self.addr)

    def request(self, pdu, oids, a=0, b=0):
        rid = int.from_bytes(os.urandom(3), "big")
        binds = b"".join(_ber(0x30, _ber_oid(o) + b"\x05\x00") for o in oids)
        body = _ber(pdu, _ber_int(rid) + _ber_int(a) + _ber_int(b) + _ber(0x30, binds))
        msg = _ber(0x30, _ber_int(self.version) + _ber(4, self.community) + body)
        for _ in range(3):
            self.sock.send(msg)
            end = time.monotonic() + self.timeout
            while select.select([self.sock], [], [], max(0, end - time.monotonic()))[0]:
                try:
                    data = self.sock.recv(65535)
                    _, inner, _ = _ber_read(data)
                    _, _, (_, reply) = list(_ber_items(inner))
                    got, err, _, binds = list(_ber_items(reply))
                    if int.from_bytes(got[1], "big") != rid:
                        continue
                    if int.from_bytes(err[1], "big") == 2:
                        return []
                    out = []
                    for _, vb in _ber_items(binds[1]):
                        (_, oid), (tag, val) = list(_ber_items(vb))
                        out.append((_oid_text(oid), tag, _snmp_value(tag, val)))
                    return out
                except ConnectionRefusedError:
                    raise UserError("SNMP port is closed on %s" % self.addr[0])
                except (IndexError, ValueError):
                    continue
        raise UserError("no SNMP answer from %s: wrong community, SNMP off, or an access list (agents never say which)" % self.addr[0])

    def get(self, *oids):
        return {o: v for o, t, v in self.request(0xA0, oids) if t < 0x80}

    def walk(self, root, limit=20000):
        root, cur, n = root.strip("."), root.strip("."), 0
        while n < limit:
            rows = self.request(0xA5, [cur], 0, 25) if self.version else self.request(0xA1, [cur])
            if not rows:
                return
            for oid, tag, val in rows:
                if not oid.startswith(root + ".") or tag >= 0x80 or oid == cur:
                    return
                cur = oid
                n += 1
                yield oid, val


IF = "1.3.6.1.2.1.2.2.1."
IFX = "1.3.6.1.2.1.31.1.1.1."


def cmd_snmp(args):
    host, port = probe.parse_target(args.target, 161)
    ip = probe.lookup(host)
    if args.oid and not re.match(r"^\.?[012](\.\d+)+$", args.oid):
        raise UserError("give a numeric OID such as 1.3.6.1.2.1.1")
    community = args.community or os.environ.get("NETMEDIC_SNMP_COMMUNITY") or "public"
    s = Snmp(ip, community, port, args.timeout, 0 if args.v1 else 1)
    if args.oid:
        ui.head("SNMP walk of %s on %s" % (args.oid, host))
        rows = []
        for oid, val in s.walk(args.oid):
            rows.append({"oid": oid, "value": val})
            ui.line("  %s = %s" % (oid, val))
        if not rows:
            for oid, val in s.get(args.oid).items():
                rows.append({"oid": oid, "value": val})
                ui.line("  %s = %s" % (oid, val))
        if not rows:
            ui.item("warn", "nothing at that OID")
        return rows, 0 if rows else 1
    base = "1.3.6.1.2.1.1."
    sysinfo = s.get(*[base + x for x in ("1.0", "3.0", "4.0", "5.0", "6.0")])
    up = sysinfo.get(base + "3.0")
    ui.head("Device %s" % host)
    ui.pairs([("name", sysinfo.get(base + "5.0")), ("description", str(sysinfo.get(base + "1.0") or "").split("\n")[0]),
              ("location", sysinfo.get(base + "6.0")), ("contact", sysinfo.get(base + "4.0")),
              ("uptime", human_time(up / 100) if isinstance(up, int) else None)])
    table = {}
    columns = {"name": IFX + "1", "descr": IF + "2", "alias": IFX + "18", "admin": IF + "7", "oper": IF + "8",
               "speed": IF + "5", "high_speed": IFX + "15", "in_errors": IF + "14", "out_errors": IF + "20",
               "in_discards": IF + "13", "out_discards": IF + "19"}
    for col, oid in columns.items():
        for o, v in s.walk(oid):
            table.setdefault(int(o.rsplit(".", 1)[1]), {})[col] = v
    ui.head("Interfaces")
    state = {1: ("up", "ok"), 2: ("down", "dim")}
    rows = []
    for idx, r in sorted(table.items()):
        speed = r.get("high_speed") or (r.get("speed") or 0) // 1000000
        bad = r.get("admin") == 1 and r.get("oper") != 1
        rows.append([idx, r.get("name") or r.get("descr"), r.get("alias"),
                     ("down", "warn") if bad else ("shut", "dim") if r.get("admin") == 2 else state.get(r.get("oper"), ("?", None)),
                     "%d" % speed if speed else None] +
                    [(r.get(k, 0), "bad" if r.get(k) else None) for k in ("in_errors", "out_errors", "in_discards", "out_discards")])
    ui.table(["#", "NAME", "ALIAS", "STATE", "MBIT/S", "IN ERR", "OUT ERR", "IN DISC", "OUT DISC"], rows)
    return {"system": sysinfo, "interfaces": table}, 0


# --- whois ---------------------------------------------------------------------------------

def _whois(server, text):
    with socket.create_connection((server, 43), 8) as s:
        s.sendall(text.encode("idna" if not text.isascii() else "ascii") + b"\r\n")
        data = b""
        while len(data) < 1 << 20:
            part = s.recv(65536)
            if not part:
                break
            data += part
    return data.decode("utf-8", "replace")


def cmd_whois(args):
    if not re.match(r"^[\w.:/-]+$", args.query):
        raise UserError("whois needs a domain, IP address or AS number")
    server, text, seen = "whois.iana.org", "", []
    try:
        while server and server not in seen and len(seen) < 4:
            seen.append(server)
            new = _whois(server, ("n + " if server == "whois.arin.net" else "") + args.query)
            text = new if len(new) > 100 or not text else text
            m = re.search(r"^\s*(?:refer|whois|ReferralServer|Registrar WHOIS Server):\s*(?:r?whois://)?([\w.-]+)", new, re.M | re.I)
            server = m.group(1).lower() if m else None
    except OSError as e:
        if not text:
            raise UserError("whois server %s: %s" % (server, e.strerror or e))
    lines = [l.rstrip() for l in text.splitlines() if l.strip() and l.lstrip()[0] not in "%#>"]
    ui.head("%s, from %s" % (args.query, seen[-1]))
    for l in lines if args.full else lines[:45]:
        ui.line("  " + l)
    if len(lines) > 45 and not args.full:
        ui.item("info", "%d more lines with --full" % (len(lines) - 45))
    return {"query": args.query, "servers": seen, "text": text}, 0 if lines else 1


def register(add):
    p = add("dns", "Application", "look up names; compare resolvers; follow the delegation", cmd_dns)
    p.add_argument("name", help="a name, or an IP address for a reverse lookup")
    p.add_argument("type", nargs="?", default="A", help="A AAAA MX NS TXT SOA CNAME SRV CAA DS HTTPS ... (default A)")
    p.add_argument("-s", "--server", help="ask this server; @SERVER works too")
    p.add_argument("-c", "--compare", action="store_true", help="ask your resolvers and three public ones")
    p.add_argument("--trace", action="store_true", help="follow the delegation from the root servers")
    p.add_argument("--tcp", action="store_true")
    p.add_argument("--tls", action="store_true", help="DNS over TLS")
    p.add_argument("--dnssec", action="store_true", help="also fetch signatures")
    p.add_argument("--timeout", type=float, default=2.0)
    p = add("http", "Application", "fetch a URL and time every phase, following redirects", cmd_http)
    p.add_argument("url")
    p.add_argument("-k", "--insecure", action="store_true", help="accept any certificate")
    p.add_argument("-H", "--headers", action="store_true", help="show response headers")
    p.add_argument("-X", "--method", default="GET")
    p.add_argument("--no-follow", action="store_true")
    p.add_argument("--ip", help="connect to this address instead: test one server behind a load balancer")
    p.add_argument("--timeout", type=float, default=10.0)
    _family(p)
    p = add("tls", "Application", "certificate, expiry, trust chain and protocol versions", cmd_tls)
    p.add_argument("target", help="host or host:port (default port 443)")
    p.add_argument("--sni", help="ask for this name instead")
    p.add_argument("--starttls", choices=sorted(STARTTLS))
    p.add_argument("--timeout", type=float, default=5.0)
    _family(p)
    p = add("ntp", "Application", "is this host's clock right?", cmd_ntp)
    p.add_argument("servers", nargs="*")
    p.add_argument("--timeout", type=float, default=2.0)
    _family(p)
    p = add("snmp", "Application", "ask a switch or router for its identity, ports and errors (v1/v2c)", cmd_snmp)
    p.add_argument("target")
    p.add_argument("oid", nargs="?", help="walk this OID instead of showing the summary")
    p.add_argument("-c", "--community", help="default: $NETMEDIC_SNMP_COMMUNITY, or public")
    p.add_argument("--v1", action="store_true")
    p.add_argument("--timeout", type=float, default=2.0)
    p = add("whois", "Application", "who owns a domain, address or AS number", cmd_whois)
    p.add_argument("query")
    p.add_argument("--full", action="store_true")
