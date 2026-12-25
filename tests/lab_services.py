"""Fake servers for the fault lab. Written independently of netmedic, so its bugs cannot cancel out.

usage: lab_services.py internet CERT KEY MODE    DNS, HTTP, HTTPS, NTP, SNMP (MODE: ok, portal, servfail, nodns, noaddress)
       lab_services.py dhcp IFACE SERVER_IP OFFER_IP ROUTER
       lab_services.py lldp IFACE [NAME]
"""
import http.server
import socket
import ssl
import struct
import sys
import threading
import time

ZONE = {b"\x03www\x06google\x03com\x00": "203.0.113.80", b"\x04pool\x03ntp\x03org\x00": "203.0.113.80",
        b"\x11connectivitycheck\x07gstatic\x03com\x00": "203.0.113.80", b"\x03web\x03lab\x00": "203.0.113.80",
        b"\x05stale\x03lab\x00": "203.0.113.99", b"\x05multi\x03lab\x00": "203.0.113.80 203.0.113.99", b"\x04both\x03lab\x00": "203.0.113.80 203.0.113.81",
        b"\x05empty\x03lab\x00": ""}
ASKED = []                                              # names the public servers were asked for


KEEP = []


def spawn(f, *a):
    threading.Thread(target=f, args=a, daemon=True).start()


def dns_reply(q, mode):
    end = q.index(b"\0", 12) + 1
    name, qtype = q[12:end].lower(), struct.unpack("!H", q[end:end + 2])[0]
    ip = ZONE.get(name)
    ASKED.append(name)
    rcode = 2 if mode == "servfail" else 3 if ip is None else 0
    ips = ip.split() if ip and qtype == 1 and not rcode and mode != "noaddress" else []
    answers = len(ips)
    out = q[:2] + struct.pack("!HHHHH", 0x8180 | rcode, 1, answers, 0, 0) + q[12:end + 4]
    for ip in ips:
        out += b"\xc0\x0c" + struct.pack("!HHIH", 1, 1, 60, 4) + socket.inet_aton(ip)
    return out


def dns_udp(ip, mode):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind((ip, 53))
    while True:
        q, a = s.recvfrom(4096)
        s.sendto(dns_reply(q, mode), a)


def dns_tcp(ip, mode):
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind((ip, 53))
    s.listen(8)
    while True:
        c, _ = s.accept()
        with c:
            n = struct.unpack("!H", c.recv(2))[0]
            r = dns_reply(c.recv(n), mode)
            c.sendall(struct.pack("!H", len(r)) + r)


def ntp():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("203.0.113.80", 123))
    while True:
        q, a = s.recvfrom(512)
        now = time.time() + 2208988800
        stamp = struct.pack("!II", int(now), int(now % 1 * 2 ** 32))
        s.sendto(b"\x24\x02\x03\xec" + b"\0" * 12 + stamp + q[40:48] + stamp + stamp, a)


def snmp():
    """Answers a GETBULK/GET with fixed values: one interface that is admin up, oper down, with errors."""
    def tlv(t, b):
        return bytes([t]) + (bytes([len(b)]) if len(b) < 128 else b"\x82" + struct.pack("!H", len(b))) + b
    i = lambda v, t=2: tlv(t, v.to_bytes(4, "big"))
    o = lambda s: tlv(6, bytes([43]) + b"".join(bytes([x]) for x in s))
    sys_, if_, ifx = (6, 1, 2, 1, 1), (6, 1, 2, 1, 2, 2, 1), (6, 1, 2, 1, 31, 1, 1, 1)
    mib = sorted([(sys_ + (1, 0), tlv(4, b"Lab Switch 9000")), (sys_ + (3, 0), i(360000, 0x43)), (sys_ + (4, 0), tlv(4, b"noc")),
                  (sys_ + (5, 0), tlv(4, b"sw-lab-1")), (sys_ + (6, 0), tlv(4, b"rack 4")),
                  (if_ + (2, 7), tlv(4, b"Gi0/7")), (if_ + (5, 7), i(1000000000, 0x42)), (if_ + (7, 7), i(1)), (if_ + (8, 7), i(2)),
                  (if_ + (13, 7), i(3, 0x41)), (if_ + (14, 7), i(4242, 0x41)), (if_ + (19, 7), i(0, 0x41)), (if_ + (20, 7), i(0, 0x41)),
                  (ifx + (1, 7), tlv(4, b"Gi0/7")), (ifx + (15, 7), i(1000, 0x42)), (ifx + (18, 7), tlv(4, b"uplink"))])

    def items(b):
        out, p = [], 0
        while p < len(b):
            t, n, p = b[p], b[p + 1], p + 2
            if n & 128:
                k = n & 127
                n, p = int.from_bytes(b[p:p + k], "big"), p + k
            out.append((t, b[p:p + n]))
            p += n
        return out
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("203.0.113.80", 161))
    while True:
        q, a = s.recvfrom(4096)
        ver, com, (pdu, body) = items(items(q)[0][1])
        if com[1] != b"labsecret":
            continue
        rid, _, _, binds = items(body)
        oids = [tuple(items(vb)[0][1][1:]) for _, vb in items(binds[1])]
        rows = []
        for want in oids:
            if pdu == 0xA0:
                rows += [(k, v) for k, v in mib if k == want]
            else:
                rows += [(k, v) for k, v in mib if k > want][:25] or [(want, b"\x82\x00")]
        vbs = b"".join(tlv(0x30, o(k) + v) for k, v in rows)
        s.sendto(tlv(0x30, tlv(2, ver[1]) + tlv(4, com[1]) + tlv(0xA2, tlv(2, rid[1]) + i(0) + i(0) + tlv(0x30, vbs))), a)


class Web(http.server.BaseHTTPRequestHandler):
    portal = False

    def do_GET(self):
        if self.portal:
            self.send_response(302)
            self.send_header("Location", "http://portal.lab/login")
        elif self.path == "/generate_204":
            self.send_response(204)
        elif self.path == "/loop":
            self.send_response(302)
            self.send_header("Location", "/loop")
        elif self.path == "/evil":
            self.send_response(200)
            self.send_header("X-Evil", "\x1b[31mred")
        elif self.path[1:].isdigit():
            self.send_response(int(self.path[1:]))
        elif self.path.startswith("/old"):
            self.send_response(301)
            self.send_header("Location", "/login?token=abcdef")
        elif self.path == "/away":
            self.send_response(302)
            self.send_header("Location", "http://stale.lab/")
        elif self.path == "/asked":                    # which names did the public DNS servers see?
            self.send_response(200)
            self.send_header("X-Asked", ",".join(sorted({n[1:].replace(b"\x03", b".").strip(b"\0").decode("latin-1") for n in ASKED})))
        elif self.path.startswith("/login") and self.path != "/login?user=7&token=abcdef" and self.path != "/login?token=abcdef":
            self.send_response(404)                    # only the whole address, with its query, is this page
        else:
            self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()
    do_HEAD = do_GET

    def log_message(self, *a):
        pass


def internet(cert, key, mode):
    Web.portal = mode == "portal"
    web = http.server.ThreadingHTTPServer(("0.0.0.0", 80), Web)
    tls = http.server.ThreadingHTTPServer(("0.0.0.0", 443), Web)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    tls.socket = ctx.wrap_socket(tls.socket, server_side=True)
    six = socket.socket(socket.AF_INET6)
    six.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
    six.bind(("::", 443))
    six.listen(8)
    if mode != "nodns":
        for ip in ("1.1.1.1", "8.8.8.8"):
            spawn(dns_udp, ip, mode)
            spawn(dns_tcp, ip, mode)
    KEEP.append(six)
    for f in (web.serve_forever, tls.serve_forever, ntp, snmp):
        spawn(f)


def dhcp(iface, server, offer, router):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    s.setsockopt(socket.SOL_SOCKET, 25, iface.encode() + b"\0")
    s.bind(("0.0.0.0", 67))
    ip = socket.inet_aton
    while True:
        q, _ = s.recvfrom(4096)
        head = b"\x02" + q[1:16] + ip(offer) + ip(server) + ip("0.0.0.0") + q[28:236]
        opts = b"\x63\x82\x53\x63\x35\x01\x02\x36\x04" + ip(server) + b"\x33\x04\x00\x00\x0e\x10\x01\x04\xff\xff\xff\x00"
        opts += b"\x03\x04" + ip(router) + b"\x06\x08" + ip("1.1.1.1") + ip("8.8.8.8") + b"\x0f\x03lab\xff"
        s.sendto(head + opts, ("255.255.255.255", 68))


def lldp(iface, name="core-sw\x1b[31m"):
    s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW)
    s.bind((iface, 0))
    t = lambda k, v: struct.pack("!H", k << 9 | len(v)) + v
    f = bytes.fromhex("0180c200000e02000000aa0188cc") + t(1, b"\x04\x02\0\0\0\xaa\x01") + t(2, b"\x05Gi1/0/24") + t(3, b"\0\x78")
    f += t(4, b"Office uplink") + t(5, name.encode()) + t(8, b"\x05\x01\x0a\0\0\x02\x02\0\0\0\x01\0") + t(127, b"\0\x80\xc2\x01\0\x2a") + t(0, b"")
    while True:
        s.send(f)
        time.sleep(0.5)


if __name__ == "__main__":
    if sys.argv[1] == "internet":
        internet(*sys.argv[2:])
    else:
        spawn({"dhcp": dhcp, "lldp": lldp}[sys.argv[1]], *sys.argv[2:])
        time.sleep(0.3)
    print("ready", flush=True)
    while True:
        time.sleep(60)
