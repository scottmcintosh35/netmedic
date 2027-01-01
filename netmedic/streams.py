"""Log messages over TCP and TLS, next to the UDP port of logs.py. Both are off until an administrator turns them on.

One thread serves all connections, so that a slow or silent sender never holds up the others. Messages are divided as RFC 6587 and
RFC 5425 describe: by their length in front of each, or by the end of the line. The private key is never written to the disk in the clear.
"""
import calendar
import os
import re
import selectors
import socket
import ssl
import threading
import time

from . import journal
from .core import UserError

try:
    from cryptography import x509
except ImportError:                                        # then the page cannot say when the certificate ends
    x509 = None

MOST, EACH = 200, 10                                       # connections at the same time; of them from one address
HANDSHAKE, LONGEST, SOON = 10, 8192, 30 * 86400            # seconds to set up the encryption; bytes of a message that are read; before its end, a certificate is worth a warning
COUNT = re.compile(rb"([1-9]\d{0,6}) ")


class Broken(ValueError):
    """What arrives cannot be divided into messages."""


class Frames:
    """Divides what one connection sends into messages. The first one decides in which way."""

    def __init__(self):
        self.buf, self.counted, self.left, self.cut = bytearray(), None, 0, False          # left: bytes of a long message that are skipped; cut: until the end of the line

    def feed(self, data):
        buf, out = self.buf, []
        buf += data
        while buf:
            if self.left:
                n = min(self.left, len(buf))
                del buf[:n]
                self.left -= n
                continue
            if self.counted is not False:
                if self.counted:
                    del buf[:len(buf) - len(buf.lstrip(b"\r\n\0"))]          # some send the end of the line as well
                    if not buf:
                        break
                m = COUNT.match(buf)
                if m:
                    self.counted, n = True, int(m.group(1))
                    take = min(n, LONGEST)
                    if len(buf) < m.end() + take:
                        break
                    out.append(bytes(buf[m.end():m.end() + take]))
                    del buf[:m.end() + take]
                    self.left = n - take
                    continue
                if len(buf) < 8 and buf.isdigit():         # the length has not arrived completely
                    break
                if self.counted:
                    raise Broken
                self.counted = False
            end = buf.find(b"\n")
            if end < 0:
                if self.cut:
                    buf.clear()
                elif len(buf) >= LONGEST:
                    out.append(bytes(buf[:LONGEST]))
                    buf.clear()
                    self.cut = True
                break
            if not self.cut:
                out.append(bytes(buf[:end][:LONGEST]))
            self.cut = False
            del buf[:end + 1]
        return [m for m in out if m.strip(b"\r\n\0 ")]

    def rest(self):
        """The last line, if the sender closed the connection without ending it."""
        return [bytes(self.buf)] if self.counted is False and not self.cut and self.buf.strip(b"\r\n\0 ") else []


def context(cert, key, clients=""):
    """TLS for the receiving side. All three are PEM text; clients: the authority whose certificates senders have to show."""
    if "ENCRYPTED" in key:
        raise UserError("the private key is protected with a password; paste one without a password")
    c = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    c.minimum_version = ssl.TLSVersion.TLSv1_2
    c.options |= ssl.OP_NO_COMPRESSION | getattr(ssl, "OP_NO_RENEGOTIATION", 0)
    c.num_tickets = 0                                      # most senders never read; an unread ticket would turn their goodbye into a reset that loses the last messages
    fd = os.memfd_create("netmedic")                       # Python only takes files: this one is in memory
    try:
        with os.fdopen(os.dup(fd), "wb") as f:
            f.write((cert + "\n" + key + "\n").encode())
        c.load_cert_chain("/proc/self/fd/%d" % fd, password=lambda: b"")          # without the function, OpenSSL would ask at the terminal
    except ssl.SSLError as e:
        raise UserError("the private key does not belong to the certificate" if "MISMATCH" in str(e) else "the certificate or its private key cannot be read; paste the whole text of both, from BEGIN to END, the certificate of this server first")
    finally:
        os.close(fd)
    if clients:
        try:
            c.load_verify_locations(cadata=clients)
        except (ssl.SSLError, ValueError):
            raise UserError("the certificate of the authority for senders cannot be read; paste the whole text from BEGIN CERTIFICATE to END CERTIFICATE")
        c.verify_mode = ssl.CERT_REQUIRED
    return c


def ends(cert):
    """When the certificate ends, or None if that cannot be found out."""
    try:
        c = x509.load_pem_x509_certificate(cert[cert.index("-----BEGIN CERTIFICATE"):].encode())
        return calendar.timegm((getattr(c, "not_valid_after_utc", None) or c.not_valid_after).utctimetuple())
    except (AttributeError, ValueError):
        return None


class Peer:
    def __init__(self, sock, source, kind, now):
        self.sock, self.source, self.kind, self.since, self.frames = sock, source, kind, now, Frames()
        self.ready = kind == "TCP"                         # for TLS: is the encryption set up?


class Streams:
    """The listening ports and their connections. owner: the receiver, with arrived(), idle(), welcome() and why()."""

    def __init__(self, owner):
        self.owner, self.at, self.errors, self.ports, self.until = owner, None, {}, {}, None          # ports: {"TLS": its port} where it listens
        self.thread, self.stop, self.peers, self.said, self.taken, self.lock = None, None, {}, {}, [], threading.RLock()          # taken: ports that another program has

    def close(self):
        with self.lock:
            self._close()

    def _close(self):
        thread, stop, self.thread, self.at, self.ports = self.thread, self.stop, None, None, {}
        if stop:
            stop.set()
        if thread and thread is not threading.current_thread():
            thread.join(2)

    def tick(self, s):
        """Listen as the settings say. Called again and again, so that a port that was taken is used as soon as it is free."""
        with self.lock:
            self._tick(s)

    def _tick(self, s):
        wanted = {kind: s[key + "_port"] for kind, key in (("TCP", "tcp"), ("TLS", "tls")) if s[key]}
        at = (s["listen"], tuple(sorted(wanted.items())), s["cert"], s["key"], s["clients"])
        alive = self.thread and self.thread.is_alive()
        if at == self.at and (alive or not self.ports) and not self._free(s["listen"], self.taken):
            return                                         # nothing is new, and the one that works is not disturbed
        self._close()
        self.taken = []
        old, self.errors, self.at, self.until, listeners, tls = self.errors, {}, at, ends(s["cert"]) if s["tls"] else None, {}, None
        for kind, port in wanted.items():
            try:
                if kind == "TLS":
                    tls = context(s["cert"], s["key"], s["clients"])
                listeners[kind] = self._listen(s["listen"], port)
            except UserError as e:
                self.errors[kind] = "TLS cannot be used: %s" % e
            except OSError as e:
                self.errors[kind] = self.owner.why(e, s["listen"], port, "TCP")
                self.taken.append(port)
            if kind in self.errors and self.errors[kind] != old.get(kind):
                journal.note(self.owner.title, self.errors[kind], "warning")
        if listeners:
            self.ports, self.stop = {k: wanted[k] for k in listeners}, threading.Event()
            self.thread = threading.Thread(target=self._serve, args=(listeners, tls, self.stop), daemon=True)
            self.thread.start()

    def _free(self, address, ports):
        """Can one of these ports be used now?"""
        for port in ports:
            try:
                self._listen(address, port).close()
                return True
            except OSError:
                pass
        return False

    @staticmethod
    def _listen(address, port):
        family = socket.AF_INET6 if ":" in address else socket.AF_INET
        sock = socket.socket(family, socket.SOCK_STREAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if family == socket.AF_INET6:
                sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0 if address == "::" else 1)
            sock.bind((address, port))
            sock.listen(64)
            sock.setblocking(False)
        except OSError:
            sock.close()
            raise
        return sock

    # --- the thread

    def _serve(self, listeners, tls, stop):
        sel, peers = selectors.DefaultSelector(), {}
        self.peers = peers
        for kind, sock in listeners.items():
            sel.register(sock, selectors.EVENT_READ, kind)
        try:
            while not stop.is_set():
                for key, _ in sel.select(0.5):
                    try:
                        if isinstance(key.data, str):
                            self._accept(sel, peers, key.fileobj, key.data, tls)
                        elif not self._read(sel, key.data):
                            self._drop(sel, peers, key.data)
                    except Exception:                      # one connection never stops the others
                        journal.trouble(self.owner.title)
                        if isinstance(key.data, Peer):
                            self._drop(sel, peers, key.data)
                now = time.monotonic()
                for p in [p for p in peers.values() if not p.ready and now - p.since > HANDSHAKE]:
                    self._say(p.source, "%s did not set up the encryption in time" % p.source)
                    self._drop(sel, peers, p)
                try:
                    self.owner.idle(time.time())
                except UserError as e:
                    journal.note(self.owner.title, e, "warning")
                except Exception:
                    journal.trouble(self.owner.title)
        finally:
            for sock in list(listeners.values()) + [p.sock for p in peers.values()]:
                sock.close()
            peers.clear()
            sel.close()

    def _accept(self, sel, peers, listener, kind, tls):
        try:
            sock, address = listener.accept()
        except (BlockingIOError, ConnectionError):
            return
        except OSError:                                    # too many open files: without a pause this would run in circles
            time.sleep(0.2)
            return
        source = address[0].replace("::ffff:", "").split("%")[0]
        same = sum(p.source == source for p in peers.values())
        if not self.owner.welcome(source, time.time()):
            sock.close()
            return
        if len(peers) >= MOST or same >= EACH:
            sock.close()
            self._say(source, "A connection of %s was refused, because %s" % (source, "it already has %d" % EACH if same >= EACH else "there are already %d" % MOST))
            return
        try:
            sock.setblocking(False)
            # A device that lost its power says no goodbye: ask after two minutes of silence, and give up after two more.
            for level, option, value in ((socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1), (socket.IPPROTO_TCP, socket.TCP_KEEPIDLE, 120), (socket.IPPROTO_TCP, socket.TCP_KEEPINTVL, 30), (socket.IPPROTO_TCP, socket.TCP_KEEPCNT, 4)):
                sock.setsockopt(level, option, value)
            if kind == "TLS":
                sock = tls.wrap_socket(sock, server_side=True, do_handshake_on_connect=False)
        except OSError:                                    # it has gone already
            sock.close()
            return
        p = Peer(sock, source, kind, time.monotonic())
        peers[sock.fileno()] = p
        sel.register(sock, selectors.EVENT_READ, p)

    @staticmethod
    def _drop(sel, peers, p):
        fd = p.sock.fileno()
        if peers.pop(fd, None):
            sel.unregister(p.sock)
        p.sock.close()

    def _read(self, sel, p):
        """Take what has arrived. False: the connection is over."""
        try:
            if not p.ready:
                p.sock.do_handshake()
                p.ready = True
                sel.modify(p.sock, selectors.EVENT_READ, p)
            data = p.sock.recv(65536)                      # more than a whole record of TLS, so nothing stays behind in it
        except ssl.SSLWantReadError:
            sel.modify(p.sock, selectors.EVENT_READ, p)
            return True
        except ssl.SSLWantWriteError:
            sel.modify(p.sock, selectors.EVENT_WRITE, p)
            return True
        except BlockingIOError:
            return True
        except ssl.SSLError as e:
            self._say(p.source, "%s could not connect over TLS: %s" % (p.source, self._reason(e)))
            return False
        except OSError:
            data = b""
        if p.kind == "TCP" and p.frames.counted is None and not p.frames.buf and data[:2] == b"\x16\x03":
            self._say(p.source, "%s sends with TLS to the port for TCP without encryption" % p.source)
            return False
        try:
            messages = p.frames.feed(data) if data else p.frames.rest()
        except Broken:
            self._say(p.source, "%s sends something that cannot be divided into messages" % p.source)
            return False
        for m in messages:
            try:
                self.owner.arrived(m, p.source, time.time())
            except UserError as e:
                journal.note(self.owner.title, e, "warning")
            except Exception:
                journal.trouble(self.owner.title)
        return bool(data)

    @staticmethod
    def _reason(e):
        text = str(e).upper().replace(" ", "_")
        for mark, words in (("UNKNOWN_CA", "it does not trust the certificate of NetMedic"), ("DID_NOT_RETURN_A_CERTIFICATE", "it showed no certificate, and the settings ask for one"), ("CERTIFICATE_VERIFY_FAILED", "its certificate is not from the authority in the settings, or is out of date"),
                            ("UNSUPPORTED_PROTOCOL", "it only knows versions before TLS 1.2"), ("VERSION_TOO_LOW", "it only knows versions before TLS 1.2"), ("NO_SHARED_CIPHER", "it has no way of encrypting in common with NetMedic"),
                            ("WRONG_VERSION_NUMBER", "it sends without encryption"), ("HTTP_REQUEST", "it sends without encryption"), ("ALERT", "it ended the connection, probably because of the certificate (%s)" % (e.reason or "no reason given"))):
            if mark in text:
                return words
        return e.reason or "the encryption failed"

    def _say(self, source, text):
        """Into the journal, but the same thing at most once an hour: some devices try again every second."""
        now = time.monotonic()
        if len(self.said) > 1000:
            self.said.clear()
        if now - self.said.get(text, -3600) >= 3600:
            self.said[text] = now
            journal.note(self.owner.title, text, "warning")
