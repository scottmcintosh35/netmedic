"""Active probes: ping, traceroute, path MTU, TCP/UDP port checks, name lookup.

Everything here runs unprivileged where the kernel allows it: datagram ICMP sockets for
ping, and the socket error queue (IP_RECVERR) to see ICMP errors without raw sockets.
"""
import errno
import ipaddress
import os
import select
import socket
import struct
import time

from .core import CannotTest, UserError, run

IP_TTL, IP_TOS, IP_MTU_DISCOVER, IP_RECVERR, IP_RECVTTL = 2, 1, 10, 11, 12
IPV6_UNICAST_HOPS, IPV6_MTU_DISCOVER, IPV6_RECVERR, IPV6_RECVHOPLIMIT, IPV6_HOPLIMIT, IPV6_TCLASS = 16, 23, 25, 51, 52, 67
PMTUDISC_DONT, PMTUDISC_DO, PMTUDISC_PROBE = 0, 2, 3
MSG_ERRQUEUE = 0x2000
SO_BINDTODEVICE = 25

UNREACH4 = {0: "network unreachable", 1: "host unreachable", 2: "protocol unreachable", 3: "port unreachable",
            4: "fragmentation needed", 5: "source route failed", 9: "network prohibited", 10: "host prohibited",
            13: "administratively prohibited"}
UNREACH6 = {0: "no route", 1: "administratively prohibited", 3: "address unreachable", 4: "port unreachable",
            5: "source address failed policy", 6: "route rejected"}


def lookup(name, family=0, want_all=False):
    """Resolve like an application would (hosts file, nsswitch, DNS). Returns one IP or a list."""
    name = name.strip("[]")
    try:
        ip = ipaddress.ip_address(name.split("%")[0])
        if family and ip.version != family:
            raise UserError("%s is not an IPv%d address" % (name, family))
        return [name] if want_all else name
    except ValueError:
        pass
    fam = {0: socket.AF_UNSPEC, 4: socket.AF_INET, 6: socket.AF_INET6}[family]
    try:
        infos = socket.getaddrinfo(name, None, fam, socket.SOCK_STREAM)
    except socket.gaierror as e:
        raise UserError("cannot resolve %s: %s" % (name, e.strerror))
    except UnicodeError:
        raise UserError("not a valid host name: %s" % name)
    ips = list(dict.fromkeys(i[4][0] for i in infos))
    return ips if want_all else ips[0]


def reverse(ip):
    try:
        return socket.getnameinfo((ip, 0), socket.NI_NAMEREQD)[0]
    except (OSError, UnicodeError):
        return None


def own_addresses(networks):
    """The addresses that this server uses to reach these networks, without asking the kernel for its list. Nothing is sent."""
    out = set()
    for net in networks:
        n = ipaddress.ip_network(net)
        with socket.socket(socket.AF_INET6 if n.version == 6 else socket.AF_INET, socket.SOCK_DGRAM) as s:
            try:
                s.connect((str(n[1] if n.num_addresses > 1 else n[0]), 9))
                out.add(s.getsockname()[0])
            except OSError:
                pass
    return out


def family_of(ip):
    return socket.AF_INET6 if ":" in ip else socket.AF_INET


def parse_target(text, default_port=None):
    """host, host:port, [v6]:port or bare v6 -> (host, port)."""
    port = None
    if text.startswith("["):
        host, sep, rest = text[1:].partition("]")
        if not sep or (rest and not rest.startswith(":")):
            raise UserError("bad address: %s" % text)
        port = rest[1:] or None
    elif text.count(":") == 1:
        host, port = text.split(":")
    else:
        host = text
    if not host:
        raise UserError("missing host in %r" % text)
    if port is None:
        return host, default_port
    if not port.isdigit() or not 0 < int(port) < 65536:
        raise UserError("bad port in %r" % text)
    return host, int(port)


def checksum(data):
    if len(data) % 2:
        data += b"\0"
    s = sum(struct.unpack("!%dH" % (len(data) // 2), data))
    s = (s >> 16) + (s & 0xFFFF)
    return ~(s + (s >> 16)) & 0xFFFF


def _bind(s, fam, iface, source):
    if iface:
        try:
            s.setsockopt(socket.SOL_SOCKET, SO_BINDTODEVICE, iface.encode() + b"\0")
        except OSError as e:
            raise UserError("cannot use interface %s: %s" % (iface, e.strerror))
    if source:
        try:
            s.bind((source, 0))
        except OSError as e:
            raise UserError("cannot use source address %s: %s" % (source, e.strerror))


def _set(s, fam, ttl=None, pmtu=None, tos=None, recverr=True):
    v6 = fam == socket.AF_INET6
    level = socket.IPPROTO_IPV6 if v6 else socket.IPPROTO_IP
    if recverr:
        s.setsockopt(level, IPV6_RECVERR if v6 else IP_RECVERR, 1)
    if ttl:
        s.setsockopt(level, IPV6_UNICAST_HOPS if v6 else IP_TTL, ttl)
    if pmtu is not None:
        s.setsockopt(level, IPV6_MTU_DISCOVER if v6 else IP_MTU_DISCOVER, pmtu)
    if tos:
        s.setsockopt(level, IPV6_TCLASS if v6 else IP_TOS, tos)


def read_error(s):
    """Pop one entry off a socket's error queue, as a dict, or None if it is empty.

    'origin' is "icmp" when a device on the path sent the error, or "local" when this
    host's own kernel did (no ARP answer, packet larger than the interface MTU...).
    """
    try:
        data, cmsgs, _, _ = s.recvmsg(2048, 512, MSG_ERRQUEUE)
    except OSError:
        return None
    for level, kind, c in cmsgs:
        if (level, kind) in ((socket.IPPROTO_IP, IP_RECVERR), (socket.IPPROTO_IPV6, IPV6_RECVERR)):
            err, origin, etype, code, _, info, _ = struct.unpack_from("=IBBBBII", c)
            offender = None
            sa = c[16:]
            if origin in (2, 3) and len(sa) >= 8:
                fam = struct.unpack_from("=H", sa)[0]
                if fam == socket.AF_INET:
                    offender = socket.inet_ntop(fam, sa[4:8])
                elif fam == socket.AF_INET6 and len(sa) >= 24:
                    offender = socket.inet_ntop(fam, sa[8:24])
            if offender and err == errno.EHOSTUNREACH and offender == s.getsockname()[0].split("%")[0]:
                origin = 1               # our own kernel, after ARP or ND got no answer
                offender = None
            return {"errno": err, "origin": "icmp" if origin in (2, 3) else "local", "v6": origin == 3,
                    "type": etype, "code": code, "info": info, "from": offender, "data": data}
    return None


def describe(e):
    """A socket-error dict in words."""
    if e["origin"] == "local":
        if e["errno"] == errno.EHOSTUNREACH:
            return "no ARP/ND answer (host unreachable on the local link)"
        return os.strerror(e["errno"])
    if e["type"] == (3 if e["v6"] else 11):
        return "TTL expired in transit"
    if e["v6"]:
        return "packet too big" if e["type"] == 2 else UNREACH6.get(e["code"], "unreachable code %d" % e["code"])
    return UNREACH4.get(e["code"], "unreachable code %d" % e["code"]) if e["type"] == 3 else "ICMP type %d" % e["type"]


# --- ICMP echo ------------------------------------------------------------------

class NoIcmp(Exception):
    """This user may not open ICMP sockets."""


class Echo:
    """An ICMP echo socket: datagram ICMP if this user may use it, raw ICMP otherwise."""

    def __init__(self, ip, ttl=None, df=False, tos=None, iface=None, source=None, connect=True):
        self.ip, self.fam = ip, family_of(ip)
        self.v6 = self.fam == socket.AF_INET6
        proto = socket.IPPROTO_ICMPV6 if self.v6 else socket.IPPROTO_ICMP
        self.sock = None
        for kind in (socket.SOCK_DGRAM, socket.SOCK_RAW):
            try:
                self.sock = socket.socket(self.fam, kind, proto)
                break
            except PermissionError:
                continue
            except OSError as e:
                if e.errno in (errno.EAFNOSUPPORT, errno.EPROTONOSUPPORT):
                    continue
                raise
        if not self.sock:
            raise NoIcmp()
        self.is_raw = kind == socket.SOCK_RAW
        self.ident = struct.unpack("=H", os.urandom(2))[0]
        try:
            _bind(self.sock, self.fam, iface, source)
            _set(self.sock, self.fam, ttl, PMTUDISC_PROBE if df else PMTUDISC_DONT, tos)
            level, opt = ((socket.IPPROTO_IPV6, IPV6_RECVHOPLIMIT) if self.v6 else (socket.IPPROTO_IP, IP_RECVTTL))
            self.sock.setsockopt(level, opt, 1)
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)
            if connect:
                addr = socket.getaddrinfo(ip, 0, self.fam, socket.SOCK_DGRAM)[0][4]
                self.sock.connect(addr)
        except BaseException:
            self.sock.close()
            raise

    def send(self, seq, size=56, to=None):
        """Send one echo request with `size` payload bytes. Returns the send time."""
        kind = 128 if self.v6 else 8
        body = (b"netmedic" * (size // 8 + 1))[:size]
        head = struct.pack("!BBHHH", kind, 0, 0, self.ident, seq & 0xFFFF)
        if not self.v6:
            head = struct.pack("!BBHHH", kind, 0, checksum(head + body), self.ident, seq & 0xFFFF)
        t = time.perf_counter()
        if to:
            self.sock.sendto(head + body, (to, 0))
        else:
            self.sock.send(head + body)
        return t

    def events(self, timeout):
        """Wait up to `timeout` seconds; return a list of reply and error dicts (maybe empty)."""
        p = select.poll()
        p.register(self.sock, select.POLLIN | select.POLLERR)
        ready = p.poll(max(0, timeout * 1000))
        now = time.perf_counter()
        out = []
        if not ready:
            return out
        if ready[0][1] & select.POLLERR:
            while True:
                e = read_error(self.sock)
                if not e:
                    break
                e["seq"] = struct.unpack_from("!H", e["data"], 6)[0] if len(e["data"]) >= 8 else None
                ours = len(e["data"]) >= 8 and struct.unpack_from("!H", e["data"], 4)[0] == self.ident
                if ours or not self.is_raw:
                    e["time"] = now
                    out.append(e)
            self.sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
        while True:
            try:
                data, cmsgs, _, addr = self.sock.recvmsg(65535, 256, socket.MSG_DONTWAIT)
            except (BlockingIOError, InterruptedError):
                break
            except OSError:
                continue          # a pending socket error; reading clears it
            if self.is_raw and not self.v6:
                data = data[(data[0] & 15) * 4:]
            if len(data) < 8:
                continue
            kind, _, _, ident, seq = struct.unpack_from("!BBHHH", data)
            if kind != (129 if self.v6 else 0) or (self.is_raw and ident != self.ident):
                continue
            ttl = None
            for level, ctype, c in cmsgs:
                if (level, ctype) in ((socket.IPPROTO_IP, IP_TTL), (socket.IPPROTO_IPV6, IPV6_HOPLIMIT)):
                    ttl = struct.unpack("=i", c[:4])[0]
            out.append({"origin": "reply", "seq": seq, "time": now, "from": addr[0], "ttl": ttl, "size": len(data)})
        return out

    def close(self):
        self.sock.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class PingStats:
    def __init__(self, ip):
        self.ip, self.sent, self.rtts, self.errors, self.dups, self.ttls = ip, 0, [], [], 0, set()

    @property
    def received(self):
        return len(self.rtts)

    @property
    def loss(self):
        return 100.0 * (self.sent - self.received) / self.sent if self.sent else 0.0

    @property
    def avg(self):
        return sum(self.rtts) / len(self.rtts) if self.rtts else None

    @property
    def jitter(self):
        d = [abs(a - b) for a, b in zip(self.rtts, self.rtts[1:])]
        return sum(d) / len(d) if d else (0.0 if self.rtts else None)

    def percentile(self, p):
        if not self.rtts:
            return None
        s = sorted(self.rtts)
        return s[min(len(s) - 1, int(len(s) * p / 100.0))]

    @property
    def mos(self):
        """Estimated voice quality, 1.0 (unusable) to 4.4 (excellent), from the simplified E-model."""
        if not self.rtts:
            return 1.0
        d = self.avg / 2 + self.jitter * 2 + 10
        r = 93.2 - d / 40 if d < 160 else 93.2 - (d - 120) / 10
        r = max(0.0, min(100.0, r - 2.5 * self.loss))
        return max(1.0, 1 + 0.035 * r + 7e-6 * r * (r - 60) * (100 - r))

    def as_dict(self):
        return {"ip": self.ip, "sent": self.sent, "received": self.received, "loss_percent": round(self.loss, 2),
                "min_ms": min(self.rtts) if self.rtts else None, "avg_ms": self.avg,
                "max_ms": max(self.rtts) if self.rtts else None, "p95_ms": self.percentile(95),
                "jitter_ms": self.jitter, "mos": round(self.mos, 2), "duplicates": self.dups,
                "ttl": sorted(self.ttls), "errors": sorted(set(self.errors))}


def ping(ip, count=5, interval=0.2, timeout=1.0, size=56, ttl=None, df=False, tos=None,
         iface=None, source=None, on_event=None):
    """Ping one address. count=None runs until KeyboardInterrupt. Returns PingStats."""
    st = PingStats(ip)
    try:
        echo = Echo(ip, ttl, df, tos, iface, source)
    except NoIcmp:
        return _system_ping(ip, count or 10, interval, timeout, size, st)
    except OSError as e:
        st.sent = count or 1
        st.errors.append(e.strerror or str(e))
        return st
    pending = {}
    notify = on_event or (lambda *a: None)

    def drain(wait):
        for e in echo.events(wait):
            sent = pending.pop(e["seq"], None)
            if e["origin"] == "reply":
                if sent is None:
                    st.dups += 1
                    continue
                rtt = (e["time"] - sent) * 1000
                st.rtts.append(rtt)
                st.ttls.add(e["ttl"])
                notify("reply", e["seq"], rtt, e)
            elif sent is not None:
                text = describe(e) + (" (from %s)" % e["from"] if e["from"] else "")
                st.errors.append(text)
                notify("error", e["seq"], None, text)

    try:
        seq = 0
        while count is None or seq < count:
            seq += 1
            start = time.perf_counter()
            st.sent += 1
            try:
                pending[seq & 0xFFFF] = echo.send(seq, size)
            except OSError as e:
                text = ("packet larger than the interface MTU" if e.errno == errno.EMSGSIZE else
                        "blocked by the local firewall" if e.errno == errno.EPERM else e.strerror or str(e))
                st.errors.append(text)
                notify("error", seq, None, text)
            last = count is not None and seq == count
            end = start + (timeout if last else interval)
            while time.perf_counter() < end and not (last and not pending):
                drain(end - time.perf_counter())
            for s in [s for s, t in pending.items() if time.perf_counter() - t > timeout]:
                del pending[s]
                notify("timeout", s, None, None)
    except KeyboardInterrupt:
        if count is not None:
            raise
        st.sent -= len(pending)          # still in flight, so neither received nor lost
    finally:
        echo.close()
    return st


def _system_ping(ip, count, interval, timeout, size, st):
    """Last resort for users without ICMP rights: the setuid/setcap `ping` binary."""
    import re
    code, out, err = run(["ping", "-n", "-c", str(count), "-i", str(max(0.2, interval)), "-W",
                          str(max(1, int(timeout))), "-s", str(size), ip], timeout=count * (interval + 1) + timeout + 5)
    if code == 127:
        raise CannotTest("no permission for ICMP and no `ping` program; re-run with sudo")
    st.sent = count
    st.rtts = [float(x) for x in re.findall(r"time[=<]([\d.]+) ?ms", out)][:count]
    st.ttls = {int(x) for x in re.findall(r"ttl=(\d+)", out)}
    if not st.rtts and re.search(r"not permitted|permission denied", err, re.I) and "sendmsg" not in err:        # sendmsg: a firewall of this server, which is a finding
        raise CannotTest("no permission for ICMP, neither here nor for the `ping` program; re-run with sudo")
    if not st.rtts and err.strip():
        st.errors.append(err.strip().splitlines()[0])
    return st


# --- traceroute -------------------------------------------------------------------

class _TraceProbe:
    """One traceroute probe on its own socket, so replies can never be confused."""

    def __init__(self, ip, ttl, mode, port, index, timeout, iface, source, tos):
        self.ip, self.ttl, self.mode, self.result = ip, ttl, mode, None
        fam = family_of(ip)
        self.echo = None
        if mode == "icmp":
            self.echo = Echo(ip, ttl, tos=tos, iface=iface, source=source)
            self.sock = self.echo.sock
            self.sent = self.echo.send(index)
        else:
            self.sock = socket.socket(fam, socket.SOCK_DGRAM if mode == "udp" else socket.SOCK_STREAM)
            self.sock.setblocking(False)
            _bind(self.sock, fam, iface, source)
            _set(self.sock, fam, ttl, tos=tos)
            addr = socket.getaddrinfo(ip, port + (index if mode == "udp" else 0), fam)[0][4]
            self.sent = time.perf_counter()
            if mode == "udp":
                self.sock.connect(addr)
                self.sock.send(b"netmedic-trace-probe-0123456789ab")
            else:
                self.sock.connect_ex(addr)
        self.deadline = self.sent + timeout

    def _done(self, addr, note=None, reached=False, now=None):
        self.result = {"addr": addr, "rtt": ((now or time.perf_counter()) - self.sent) * 1000,
                       "note": note, "reached": reached}

    def _error(self, e):
        if e["origin"] == "local":
            self._done(None, describe(e))
            self.result["rtt"] = None
            self.result["final"] = True
        elif e["type"] == (3 if e["v6"] else 11):
            self._done(e["from"])
        else:
            port_unreach = e["code"] == (4 if e["v6"] else 3)
            same = e["from"] == self.ip.split("%")[0]
            self._done(e["from"], None if port_unreach and same else describe(e), reached=same)
            self.result["final"] = True

    def check(self):
        """Called when poll() says the socket has something. Sets self.result when finished."""
        now = time.perf_counter()
        if self.mode == "icmp":
            for e in self.echo.events(0):
                if e["origin"] == "reply":
                    self._done(e["from"].split("%")[0], reached=True, now=now)
                else:
                    self._error(e)
                return
            return
        e = read_error(self.sock)
        if e:
            return self._error(e)
        err = self.sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
        if self.mode == "tcp":
            if err == 0:
                self._done(self.ip, "open", True, now)
            elif err == errno.ECONNREFUSED:
                self._done(self.ip, "closed", True, now)
            else:
                self._done(None, None, now=now)
        elif err == 0:
            self._done(self.ip, reached=True, now=now)

    def close(self):
        self.sock.close()


def trace(ip, mode="icmp", max_hops=30, queries=3, timeout=1.0, port=None, window=6,
          iface=None, source=None, tos=None, first=1):
    """Traceroute. Returns {"hops": [{"ttl", "probes": [...]}], "reached": bool, "mode": str}.

    Probes `window` TTLs at a time, so a path with silent routers does not take minutes.
    """
    if mode == "icmp":
        try:
            Echo(ip).close()
        except NoIcmp:
            mode = "udp"
        except OSError as e:
            raise UserError("cannot trace to %s: %s" % (ip, e.strerror))
    port = port or (33434 if mode == "udp" else 443)
    hops, reached, stop = [], False, False
    index = 0
    ttl = first

    def collect(wait):
        """Handle replies the moment they arrive, or their round-trip times would be wrong."""
        for fd, _ in poller.poll(max(0, wait * 1000)):
            p = by_fd.get(fd)
            if p:
                p.check()
                if p.result:
                    poller.unregister(fd)
                    del by_fd[fd]
    while ttl <= max_hops and not stop:
        batch = []
        poller = select.poll()
        by_fd = {}
        try:
            for t in range(ttl, min(ttl + window, max_hops + 1)):
                for _ in range(queries):
                    index += 1
                    try:
                        p = _TraceProbe(ip, t, mode, port, index, timeout, iface, source, tos)
                    except OSError as e:
                        raise UserError("cannot trace to %s: %s" % (ip, e.strerror))
                    batch.append(p)
                    by_fd[p.sock.fileno()] = p
                    poller.register(p.sock, (select.POLLOUT if mode == "tcp" else select.POLLIN) | select.POLLERR)
                    pause = time.perf_counter() + 0.002      # do not trip the routers' ICMP rate limits
                    while time.perf_counter() < pause:
                        collect(pause - time.perf_counter())
            while by_fd:
                wait = min(p.deadline for p in by_fd.values()) - time.perf_counter()
                collect(wait)
                now = time.perf_counter()
                for fd in [fd for fd, p in by_fd.items() if p.deadline <= now]:
                    poller.unregister(fd)
                    del by_fd[fd]
        finally:
            for p in batch:
                p.close()
        for t in range(ttl, min(ttl + window, max_hops + 1)):
            results = [p.result for p in batch if p.ttl == t]
            hops.append({"ttl": t, "probes": results})
            if any(r and r["reached"] for r in results):
                reached = stop = True
            if any(r and r.get("final") for r in results):
                stop = True
            if stop:
                break
        ttl += window
    if not reached:                       # drop the long silent tail, but keep one line of it
        while len(hops) > 1 and not any(hops[-1]["probes"]) and not any(hops[-2]["probes"]):
            hops.pop()
    return {"hops": hops, "reached": reached, "mode": mode}


# --- path MTU -----------------------------------------------------------------------

def path_mtu(ip, high, timeout=1.0, iface=None, on_step=None):
    """Find the largest packet that crosses the path unfragmented.

    Returns {"mtu", "icmp_from", "blackhole", "reachable"}. "blackhole" means packets above
    the limit vanish with no "fragmentation needed" message, which is what stalls TCP.
    """
    overhead = 48 if ":" in ip else 28
    low = 1280 if ":" in ip else 576
    out = {"mtu": None, "icmp_from": None, "blackhole": False, "reachable": False, "tested_up_to": high}

    def attempt(size):
        """True = got through; False = lost; int = a router told us its MTU."""
        for _ in range(3):
            seq[0] += 1
            try:
                echo.send(seq[0], size - overhead)
            except OSError as e:
                if e.errno == errno.EMSGSIZE:
                    return -1
                raise UserError("cannot send: %s" % e.strerror)
            end = time.perf_counter() + timeout
            while time.perf_counter() < end:
                for e in echo.events(end - time.perf_counter()):
                    if e["seq"] != seq[0] & 0xFFFF:
                        continue
                    if e["origin"] == "reply":
                        return True
                    if e["errno"] == errno.EMSGSIZE:
                        if e["origin"] == "icmp":
                            out["icmp_from"] = e["from"]
                            return e["info"] or -1
                        return -1
                    end = 0
        return False

    seq = [0]
    try:
        echo = Echo(ip, df=True, iface=iface)
    except NoIcmp:
        raise UserError("path MTU discovery needs ICMP rights; re-run with sudo")
    with echo:
        if high < low:
            low = 68
        if attempt(low) is not True:
            return out
        out["reachable"] = True
        silent = False
        good, bad = low, high + 1
        size = high
        while bad - good > 1:
            r = attempt(size)
            if on_step:
                on_step(size, r)
            if r is True:
                good = size
            else:
                bad = size
                silent = silent or r is False
                if r is not False and r is not True and good < r < bad:
                    size = r              # jump straight to the MTU the router reported
                    if attempt(size) is True:
                        good = size
                    else:
                        bad = size
            size = (good + bad) // 2
        out["mtu"] = good
        out["blackhole"] = silent and out["icmp_from"] is None and good < high
    return out


# --- ports ----------------------------------------------------------------------------

def tcp_check(ip, port, timeout=2.0, iface=None, source=None, banner=False):
    """Try a TCP connection. state: open, closed (RST), filtered (silence), unreachable (ICMP)."""
    fam = family_of(ip)
    out = {"ip": ip, "port": port, "state": "filtered", "ms": None, "detail": None, "banner": None}
    with socket.socket(fam, socket.SOCK_STREAM) as s:
        s.setblocking(False)
        _bind(s, fam, iface, source)
        _set(s, fam)
        t0 = time.perf_counter()
        try:
            err = s.connect_ex(socket.getaddrinfo(ip, port, fam, socket.SOCK_STREAM)[0][4])
        except OSError as e:
            err = e.errno
        if err == errno.EINPROGRESS:
            p = select.poll()
            p.register(s, select.POLLOUT | select.POLLERR | select.POLLHUP)
            if not p.poll(timeout * 1000):
                return out
            e = read_error(s)
            err = s.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
            if e and e["origin"] == "icmp":
                out.update(state="unreachable", detail="%s, from %s" % (describe(e), e["from"]))
                return out
            if e:
                err = e["errno"]             # reading the queue cleared SO_ERROR
        out["ms"] = (time.perf_counter() - t0) * 1000
        if err == 0:
            out["state"] = "open"
            if banner:
                out["banner"] = _banner(s)
        elif err == errno.ECONNREFUSED:
            out["state"] = "closed"
        elif err == errno.ETIMEDOUT:
            out["ms"] = None
        else:
            out.update(state="unreachable", ms=None,
                       detail="no ARP/ND answer or no route" if err == errno.EHOSTUNREACH else os.strerror(err))
    return out


def _banner(s):
    p = select.poll()
    p.register(s, select.POLLIN)
    try:
        if not p.poll(700):
            s.send(b"HEAD / HTTP/1.0\r\n\r\n")
            if not p.poll(700):
                return None
        lines = s.recv(256).decode("latin-1").splitlines()
        return lines[0][:80] if lines else None
    except OSError:
        return None


UDP_PAYLOADS = {
    53: bytes.fromhex("6e6d01000001000000000000") + b"\0" + bytes.fromhex("00020001"),
    123: b"\x23" + b"\0" * 47,
    161: bytes.fromhex("302602010104067075626c6963a01902046e6d0001020100020100300b300906052b060102010500"),
}


def udp_check(ip, port, timeout=2.0, iface=None, source=None):
    """UDP has no handshake: silence means either open or filtered, and cannot tell which."""
    fam = family_of(ip)
    out = {"ip": ip, "port": port, "state": "open|filtered", "ms": None, "detail": None, "banner": None}
    with socket.socket(fam, socket.SOCK_DGRAM) as s:
        s.setblocking(False)
        _bind(s, fam, iface, source)
        _set(s, fam)
        p = select.poll()
        p.register(s, select.POLLIN | select.POLLERR)
        try:
            s.connect(socket.getaddrinfo(ip, port, fam, socket.SOCK_DGRAM)[0][4])
        except OSError as e:
            out.update(state="unreachable", detail=e.strerror)
            return out
        for _ in range(2):
            t0 = time.perf_counter()
            try:
                s.send(UDP_PAYLOADS.get(port, b"\r\n"))
            except OSError:
                pass
            if p.poll(timeout * 500):
                e = read_error(s)
                if e:
                    closed = e["origin"] == "icmp" and e["code"] == (4 if e["v6"] else 3)
                    out.update(state="closed" if closed else "unreachable",
                               detail=None if closed else describe(e))
                else:
                    out.update(state="open", ms=(time.perf_counter() - t0) * 1000)
                return out
    return out
