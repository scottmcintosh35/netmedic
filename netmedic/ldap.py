"""A small LDAP client: connect with TLS, sign in with a name and a password, and search. RFC 4511.

There is no way to send a password over a connection that is not encrypted, or to a server whose certificate was not
checked. Filters are put together from parts and never written as text, so that a name cannot change what is searched for.
"""
import re
import socket
import ssl
import time

from .ber import ber, ber_int, ber_items, ber_read
from .core import UserError

BASE, ONE, ALL = 0, 1, 2                               # how deep a search goes
MAX_MESSAGE, MAX_ENTRIES = 4 << 20, 1000
STARTTLS = b"1.3.6.1.4.1.1466.20037"
CODES = {1: "operations error", 2: "protocol error", 3: "time limit exceeded", 4: "too many entries", 7: "this way of signing in is not supported", 8: "the server wants a stronger way to sign in", 10: "referral to another server",
         11: "a limit of the server was exceeded", 13: "the server wants an encrypted connection", 32: "there is no such entry", 34: "that is not a valid name (DN)", 48: "this way of signing in is not allowed", 49: "wrong name or password",
         50: "no permission", 51: "the server is busy", 52: "the server is not available", 53: "the server refuses to do this"}


class LdapError(UserError):
    """The directory answered, but with an error. code: its number; text: what the server adds."""

    def __init__(self, code, text=""):
        self.code, self.text = code, re.sub(r"[\x00-\x1f\x7f]+", " ", text)[:300].strip()
        super().__init__(CODES.get(code, "error %d" % code))


class Unreachable(UserError):
    """No usable connection: another server may help."""


def _text(v):
    return v if isinstance(v, bytes) else str(v).encode("utf-8")


def equal(attribute, value):
    return ber(0xa3, ber(4, _text(attribute)) + ber(4, _text(value)))


def every(*parts):
    return ber(0xa0, b"".join(parts))


def some(*parts):
    return ber(0xa1, b"".join(parts))


def there(attribute):
    return ber(0x87, _text(attribute))


def context(ca=""):
    """TLS with a checked certificate and name. ca: the certificates of an own authority as PEM text, or nothing for the public ones."""
    try:
        c = ssl.create_default_context(cadata=ca or None)
    except (ssl.SSLError, ValueError):
        raise UserError("the certificate of the authority cannot be read; paste the whole text from BEGIN CERTIFICATE to END CERTIFICATE")
    c.minimum_version = ssl.TLSVersion.TLSv1_2
    if ca:
        c.verify_flags &= ~getattr(ssl, "VERIFY_X509_STRICT", 0)              # many company authorities lack an extension that Python 3.13 insists on
    return c


def why_not(e):
    """A connection error in plain English."""
    if isinstance(e, ssl.SSLCertVerificationError):
        text = (e.verify_message or "").lower()
        if "hostname" in text or "ip address mismatch" in text:
            return "its certificate is for another name; enter the server exactly as the certificate names it"
        if "expired" in text:
            return "its certificate has expired"
        return "its certificate was issued by an authority that is not known here; add the certificate of your authority"
    if isinstance(e, ssl.SSLError):
        return "no encrypted connection is possible (%s)" % (e.reason or "TLS error").lower().replace("_", " ")
    if isinstance(e, socket.gaierror):
        return "its name cannot be found"
    if isinstance(e, (socket.timeout, TimeoutError)):
        return "it did not answer in time"
    if isinstance(e, ConnectionRefusedError):
        return "it refused the connection; is the port right?"
    return (getattr(e, "strerror", None) or str(e) or "the connection failed").lower()


class Ldap:
    def __init__(self, host, port, starttls=False, tls=None, timeout=6.0):
        self.host, self.number, self.sock, self.rest = host, 0, None, b""
        self.end = time.monotonic() + timeout * 3                               # for everything together
        try:
            raw = socket.create_connection((host, port), timeout)
            raw.settimeout(timeout)
            self.sock = raw
            if starttls:
                self._start_tls()
            self.sock = (tls or context()).wrap_socket(raw, server_hostname=host)
        except LdapError as e:
            self.close()
            raise Unreachable("%s: it offers no encrypted connection on this port (%s)" % (host, e))
        except (OSError, ValueError) as e:                                      # ValueError: a name that TLS cannot use
            self.close()
            raise Unreachable("%s: %s" % (host, why_not(e)))

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close(True)

    def close(self, polite=False):
        if self.sock:
            try:
                if polite:
                    self._send(ber(0x42, b""))
            except (OSError, UserError):
                pass
            self.sock.close()
            self.sock = None

    # --- messages

    def _send(self, operation):
        self.number += 1
        self.sock.sendall(ber(0x30, ber_int(self.number) + operation))

    def _receive(self):
        """The next (tag, content) that belongs to the last request."""
        while True:
            while True:
                try:
                    if len(self.rest) > 1:
                        _, message, used = ber_read(self.rest)
                        break
                except IndexError:
                    pass
                if len(self.rest) > MAX_MESSAGE or time.monotonic() > self.end:
                    raise Unreachable("%s: %s" % (self.host, "the answer is too large" if len(self.rest) > MAX_MESSAGE else "it did not answer in time"))
                got = self.sock.recv(65536)
                if not got:
                    raise Unreachable("%s: it closed the connection" % self.host)
                self.rest += got
            self.rest = self.rest[used:]
            try:
                items = list(ber_items(message))
                number, (tag, body) = int.from_bytes(items[0][1], "big"), items[1]
            except (IndexError, ValueError):
                raise Unreachable("%s: it sent something that is not LDAP" % self.host)
            if number == self.number:
                return tag, body
            if number == 0:                                                     # the server announces that it hangs up
                raise Unreachable("%s: it ended the connection" % self.host)

    def _ask(self, operation, answer):
        """Send a request and check its result."""
        try:
            self._send(operation)
            tag, body = self._receive()
        except OSError as e:
            raise Unreachable("%s: %s" % (self.host, why_not(e)))
        if tag != answer:
            raise Unreachable("%s: it sent an unexpected answer" % self.host)
        self._result(body)

    @staticmethod
    def _result(body):
        try:
            items = list(ber_items(body))
            code, text = int.from_bytes(items[0][1], "big"), items[2][1].decode("utf-8", "replace")
        except IndexError:
            raise Unreachable("the directory sent something that is not LDAP")
        if code:
            raise LdapError(code, text)

    def _start_tls(self):
        self._ask(ber(0x77, ber(0x80, STARTTLS)), 0x78)
        if self.rest:                                                           # sent before the encryption began: somebody may have slipped it in
            raise OSError("unexpected data before the encryption")

    # --- what it can do

    def bind(self, name, password):
        """Sign in. Without a password a server says yes to every name, so that is never even asked."""
        if not isinstance(self.sock, ssl.SSLSocket):
            raise UserError("a password is never sent without encryption")
        if not password or not name:
            raise LdapError(49)
        self._ask(ber(0x60, ber_int(3) + ber(4, _text(name)) + ber(0x80, _text(password))), 0x61)

    def search(self, base, depth, wanted, attributes, limit=MAX_ENTRIES):
        """[(DN, {attribute in small letters: [values as bytes]})]"""
        found = []
        try:
            self._send(ber(0x63, ber(4, _text(base)) + ber_int(depth, 0x0a) + ber_int(0, 0x0a) + ber_int(limit) + ber_int(10) + ber(1, b"\x00") + wanted + ber(0x30, b"".join(ber(4, _text(a)) for a in attributes))))
            while True:
                tag, body = self._receive()
                if tag == 0x64:
                    dn, values = [x[1] for x in ber_items(body)][:2]
                    entry = {}
                    for _, a in ber_items(values):
                        name, content = [x[1] for x in ber_items(a)][:2]
                        entry[name.decode("utf-8", "replace").lower()] = [v for _, v in ber_items(content)]
                    found.append((dn.decode("utf-8", "replace"), entry))
                    if len(found) > limit:
                        raise LdapError(4)
                elif tag == 0x65:
                    self._result(body)
                    return found
                elif tag != 0x73:                                               # a hint at another server: not followed
                    raise Unreachable("%s: it sent an unexpected answer" % self.host)
        except OSError as e:
            raise Unreachable("%s: %s" % (self.host, why_not(e)))
        except (IndexError, ValueError):
            raise Unreachable("%s: it sent something that is not LDAP" % self.host)
