"""What the receivers of messages have in common: SNMP traps (traps.py) and log messages (logs.py) that devices send by themselves.

Each listens at a UDP port that an administrator has chosen, finds out from which device of the list a message is, and drops what comes too often.
"""
import errno
import ipaddress
import os
import socket
import threading
import time

from . import journal, kernel, probe
from .connections import Service, clean
from .core import UserError


class Receiver(Service):
    per_minute, high, others = 120, 1162, "another program"          # messages of one sender per minute; a port that needs no special right; who often has the usual port

    def __init__(self, links, ports):
        self.ports, self.sock, self.thread, self.at, self.error, self.stop_ = ports, None, None, None, None, False
        self.counts, self.seen, self.devices, self.looked = {}, {"accepted": 0, "ignored": 0, "last": None}, {}, 0.0
        super().__init__(links)
        self.monitor = links.monitor

    def check(self, s):
        try:
            ipaddress.ip_address(s["listen"])
        except ValueError:
            raise UserError("enter an address of this server, or 0.0.0.0 for all of them")
        return s

    def save(self, data):
        with self.lock:
            out = self.check(clean(self.fields, data, self.set))
            from .settings import write_json
            write_json(self.path, self.outward({k: v for k, v in out.items() if v != {f[1]: f[3] for f in self.fields}[k]}))
            self.set, self.damaged = out, False
        self.close()
        if self.on:
            self.tick(None, time.time())
        self.links.wake()

    def restore(self, stored):
        self.close()
        if stored is not None:
            return super().restore(stored)
        if os.path.exists(self.path):                      # the messages that arrived stay
            os.unlink(self.path)
        self.load()

    # --- listening

    def quiet(self):
        """Stop listening at the UDP port."""
        sock, thread, self.sock, self.thread, self.at = self.sock, self.thread, None, None, None
        if sock:
            sock.close()
            if thread and thread is not threading.current_thread():
                thread.join(2)

    def close(self):
        self.quiet()

    rest = close

    def tick(self, s, now):
        where = (self.set["listen"], self.set["port"])
        if self.sock and self.at == where and self.thread.is_alive():
            return
        self.quiet()
        family = socket.AF_INET6 if ":" in where[0] else socket.AF_INET
        sock = socket.socket(family, socket.SOCK_DGRAM)
        try:
            if family == socket.AF_INET6:
                sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0 if where[0] == "::" else 1)
            sock.bind(where)
            sock.settimeout(0.5)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 << 20)          # many messages at once wait here; the system may allow less
        except OSError as e:
            sock.close()
            error = self.why(e, *where)
            if error != self.error:
                journal.note(self.title, error, "warning")
            self.error = error
            return
        self.error, self.sock, self.at = None, sock, where
        self.thread = threading.Thread(target=self._listen, args=(sock,), daemon=True)
        self.thread.start()

    def why(self, e, address, port, kind="UDP"):
        """Why it cannot listen, in words that help."""
        if e.errno == errno.EADDRINUSE:
            try:
                owners = kernel.socket_owners()
                who = sorted({owners[x["inode"]].split("[")[0] for x in (kernel.udp_sockets() if kind == "UDP" else kernel.tcp_sockets()) if x["lport"] == port and x["inode"] in owners})
            except (OSError, ValueError):
                who = []
            return "Another program on this server already receives on %s port %d%s. Stop that program, or choose another port here and in the devices." % (kind, port, " (%s)" % ", ".join(who) if who else "; often it is " + self.others)
        if e.errno in (errno.EACCES, errno.EPERM):
            return "NetMedic may not use %s port %d, because ports below 1024 need a special right. Use port %d here and in the devices, or allow NET_BIND_SERVICE for the container (see the guide)." % (kind, port, self.high)
        if e.errno == errno.EADDRNOTAVAIL:
            return "This server does not have the address %s." % address
        return "The receiver cannot listen at %s, port %d: %s" % (address, port, e.strerror or e)

    def _listen(self, sock):
        while self.sock is sock:
            try:
                data, peer = sock.recvfrom(65535)
            except socket.timeout:
                data = None
            except OSError:
                return
            try:
                if data is not None:
                    self.arrived(data, peer[0].replace("::ffff:", "").split("%")[0], time.time(), lambda out: sock.sendto(out, peer))
                self.idle(time.time())
            except UserError as e:
                journal.note(self.title, e, "warning")
            except Exception:
                journal.trouble(self.title)

    def idle(self, now):
        """Called after each message, and twice a second when none arrives."""

    # --- what arrives

    def _device(self, source, now):
        """The device of the list that has this address, or None."""
        if not 0 <= now - self.looked < 30:
            store, self.looked, found = self.monitor.store, now, {}
            for d in store.all("SELECT id, name, address, ip, created FROM device WHERE state != 'ignored'") if store else ():
                for a in (d["ip"], d["address"]):
                    if a:
                        found.setdefault(a, d)
            for key, setup in self.ports.setups().items():
                try:
                    ip = str(ipaddress.ip_address(setup["address"]))
                except ValueError:
                    try:
                        ip = probe.lookup(setup["address"])
                    except (OSError, UserError):
                        continue
                d = store and store.one("SELECT id, name, address, ip, created FROM device WHERE id = ?", key)
                if d:
                    found[ip] = d
            self.devices = found
        return self.devices.get(source)

    def _too_many(self, source, now):
        minute, n = self.counts.get(source, (0, 0))
        n = n + 1 if minute == now // 60 else 1
        if len(self.counts) > 5000:
            self.counts.clear()
        self.counts[source] = (now // 60, n)
        if n == self.per_minute + 1:
            journal.note(self.title, "%s sends more than %d messages in a minute; the rest is dropped" % (source, self.per_minute), "warning")
        return n > self.per_minute

    def _ignore(self):
        self.seen["ignored"] += 1

    # --- what the pages show

    def state(self):
        status, words = ("problem", "The settings are damaged; save them again") if self.damaged else ("untested", "Turned off") if not self.on else ("problem", "Cannot listen") if self.error else ("healthy", "Listening on UDP port %d" % self.set["port"]) if self.sock else ("untested", "Starting")
        return {"id": self.name, "title": self.title, "on": self.on, "status": status, "text": words, "worked": self.seen["last"], "tried": None, "error": self.error if self.on else None, "next": None, "busy": False, "info": dict(self.seen)}
