"""SNMP, versions 1, 2c and 3: asking a device, and reading the messages (traps) that devices send. Nothing here can change a device.

Version 3 is the user-based security model of RFC 3414, with the hashes of RFC 7860 and the AES of RFC 3826. Hashing is done by
Python's hashlib and hmac, encryption by the library "cryptography". Where that is not installed, signing in works, and encryption
is refused with an explanation; it is never left out silently.
"""
import functools
import hashlib
import hmac
import os
import select
import socket
import time

from . import probe
from .ber import ber, ber_int, ber_items, ber_read
from .core import UserError

try:
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms
    try:
        from cryptography.hazmat.decrepit.ciphers.modes import CFB          # where newer versions keep it
    except ImportError:
        from cryptography.hazmat.primitives.ciphers.modes import CFB
except ImportError:                                        # optional; everything but encryption works without it
    Cipher = None

# id: (what people call it, the name in hashlib, bytes of the signature that are sent)
AUTH = {"md5": ("MD5", "md5", 12), "sha": ("SHA-1", "sha1", 12), "sha224": ("SHA-224", "sha224", 16), "sha256": ("SHA-256", "sha256", 24), "sha384": ("SHA-384", "sha384", 32), "sha512": ("SHA-512", "sha512", 48)}
PRIV = {"aes": ("AES-128", 16), "aes256": ("AES-256", 32)}
VERSIONS = {"1": 0, "2c": 1, "3": 3}
GET, NEXT, RESPONSE, TRAP1, BULK, INFORM, TRAP2, REPORT = 0xA0, 0xA1, 0xA2, 0xA4, 0xA5, 0xA6, 0xA7, 0xA8
USM = "1.3.6.1.6.3.15.1.1."                            # what a device reports when it does not accept a message of version 3
TRAPS = "1.3.6.1.6.3.1.1.5."
WINDOW = 150                                           # seconds that the clock in a message may differ, RFC 3414
NEEDS_LIBRARY = "Encrypted SNMP needs the Python package \"cryptography\" on the server (python3-cryptography on Debian and Ubuntu). The Docker image contains it."


class SnmpError(UserError):
    """kind: silent, closed, user, password, encryption, level, clock, answer."""

    def __init__(self, kind, text):
        super().__init__(text)
        self.kind = kind


# --- values --------------------------------------------------------------------------------------------------------------

def ber_oid(oid):
    parts = [int(x) for x in oid.strip(".").split(".")]
    out = _seven(parts[0] * 40 + parts[1])
    for p in parts[2:]:
        out += _seven(p)
    return ber(6, out)


def _seven(p):
    chunk = [p & 127]
    while p > 127:
        p >>= 7
        chunk.append(p & 127 | 128)
    return bytes(reversed(chunk))


def oid_text(b):
    parts, v = [], 0
    for x in b:
        v = v << 7 | x & 127
        if not x & 128:
            parts.append(v)
            v = 0
    if not parts:
        return ""
    first = min(parts[0] // 40, 2)
    return ".".join(map(str, [first, parts[0] - first * 40] + parts[1:]))


def value(tag, b):
    """An SNMP value: numbers, text as bytes, None for "there is no such thing"."""
    if tag == 2:
        return int.from_bytes(b, "big", signed=True)
    if tag in (0x41, 0x42, 0x43, 0x46):
        return int.from_bytes(b, "big")
    if tag == 0x40:
        return socket.inet_ntoa(b) if len(b) == 4 else None
    if tag == 6:
        return oid_text(b)
    return b if tag in (4, 0x44) else None                 # not: Null, noSuchObject, noSuchInstance, endOfMibView


def text(v):
    """Bytes as text, or as hexadecimal numbers if they are none."""
    if not isinstance(v, bytes):
        return v
    t = v.rstrip(b"\0").decode("utf-8", "replace")
    return t if t.replace("\n", "").replace("\r", "").replace("\t", "").isprintable() else ":".join("%02x" % x for x in v)


def bindings(b):
    """[(OID, tag, value)] of a list of variables."""
    out = []
    for _, vb in ber_items(b):
        (_, oid), (tag, val) = list(ber_items(vb))[:2]
        out.append((oid_text(oid), tag, value(tag, val)))
    return out


def read_pdu(b):
    """(number of the request, error, index, variables)."""
    n, error, index, binds = list(ber_items(b))[:4]
    whole = lambda x: int.from_bytes(x[1], "big", signed=True)
    return whole(n), whole(error), whole(index), bindings(binds[1])


# --- version 3 --------------------------------------------------------------------------------------------------------------

@functools.lru_cache(256)
def _long_key(name, password):
    """RFC 3414 A.2: the hash of the password, repeated until it is a megabyte long."""
    p = password.encode()
    return hashlib.new(name, (p * ((1 << 20) // len(p) + 1))[:1 << 20]).digest()


def local_key(auth, password, engine):
    """The key of a password for one device."""
    name = AUTH[auth][1]
    key = _long_key(name, password)
    return hashlib.new(name, key + engine + key).digest()


def _sign(auth, key, message):
    return hmac.new(key, message, AUTH[auth][1]).digest()[:AUTH[auth][2]]


def _aes(key, boots, clock, salt):
    if not Cipher:
        raise SnmpError("encryption", NEEDS_LIBRARY)
    return Cipher(algorithms.AES(key), CFB(boots.to_bytes(4, "big") + clock.to_bytes(4, "big") + salt))


def keys_of(access, engine):
    """(key for signing, key for encrypting) of a saved access for one device; None where it is not used."""
    if not access.get("auth"):
        return None, None
    priv = access.get("priv")
    return local_key(access["auth"], access["auth_password"], engine), local_key(access["auth"], access["priv_password"], engine)[:PRIV[priv][1]] if priv else None


def _part(b, off):
    """(tag, begin and end of the content) at a place in a message."""
    tag, body, end = ber_read(b, off)
    return tag, end - len(body), end


def read_message(data):
    """The outside of a message: {"version", "community", "pdu"}, or for version 3 what is needed to check and open it. Raises ValueError."""
    try:
        _, off, _ = _part(data, 0)
        _, a, b = _part(data, off)
        version = int.from_bytes(data[a:b], "big")
        if version in (0, 1):
            _, community, off = ber_read(data, b)
            tag, body, _ = ber_read(data, off)
            return {"version": version, "community": community, "pdu": (tag, body)}
        if version != 3:
            raise ValueError("unknown version")
        _, head, off = ber_read(data, b)
        number, _, flags, model = [x[1] for x in ber_items(head)][:4]
        _, a, off = _part(data, off)                       # the security parameters are a sequence inside of bytes
        _, a, _ = _part(data, a)
        spots = []
        for _ in range(6):
            _, s, a = _part(data, a)
            spots.append((s, a))
        engine, boots, clock, user, mac, salt = [data[s:e] for s, e in spots]
        tag, body, _ = ber_read(data, off)
        return {"version": 3, "id": int.from_bytes(number, "big"), "flags": flags[0], "model": int.from_bytes(model, "big"), "engine": engine, "boots": int.from_bytes(boots, "big"), "time": int.from_bytes(clock, "big"),
                "user": user, "mac": mac, "spot": spots[4], "salt": salt, "payload": (tag, body)}
    except (IndexError, TypeError) as e:
        raise ValueError(str(e))


def signed(data, m, auth, key):
    """Was this message signed with that key?"""
    a, b = m["spot"]
    return b - a == AUTH[auth][2] and hmac.compare_digest(_sign(auth, key, data[:a] + bytes(b - a) + data[b:]), m["mac"])


def opened(m, key):
    """The inside of a message of version 3: (engine, name of the context, (tag, content) of the request). key: for encrypting, or None."""
    tag, body = m["payload"]
    if m["flags"] & 2:
        if key is None or len(m["salt"]) != 8:
            raise ValueError("encrypted")
        plain = _aes(key, m["boots"], m["time"], m["salt"]).decryptor()
        body = plain.update(body) + plain.finalize()
        if body[:1] != b"\x30":
            raise ValueError("wrong key")
        _, body, _ = ber_read(body)
    elif tag != 0x30:
        raise ValueError("not a sequence")
    engine, context, inner = list(ber_items(body))[:3]
    return engine[1], context[1], inner


_salts = [int.from_bytes(os.urandom(8), "big")]


def message3(number, access, keys, engine, boots, clock, pdu, reportable=True):
    """A message of version 3, signed and encrypted as the access says. keys: from keys_of()."""
    sign, hide = keys
    flags, salt = (4 if reportable else 0) | (1 if sign else 0) | (2 if hide else 0), b""
    body = ber(0x30, ber(4, engine) + ber(4, access.get("context", "").encode()) + pdu)
    if hide:
        _salts[0] = (_salts[0] + 1) % (1 << 64)            # never the same twice with one key
        salt = _salts[0].to_bytes(8, "big")
        lock = _aes(hide, boots, clock, salt).encryptor()
        body = ber(4, lock.update(body) + lock.finalize())
    head = ber(0x30, ber_int(number) + ber_int(65507) + ber(4, bytes([flags])) + ber_int(3))
    user = access.get("user", "").encode()
    whole = lambda mac: ber(0x30, ber_int(3) + head + ber(4, ber(0x30, ber(4, engine) + ber_int(boots) + ber_int(clock) + ber(4, user) + ber(4, mac) + ber(4, salt))) + body)
    return whole(_sign(access["auth"], sign, whole(bytes(AUTH[access["auth"]][2])))) if sign else whole(b"")


REFUSED = {"1": ("level", "%s does not allow this kind of access for the user: it wants another combination of signing in and encryption"),
           "3": ("user", "%s does not know this user name"),
           "5": ("password", "%s refuses the password for signing in, or it uses another method (such as SHA-256 instead of SHA-1)"),
           "6": ("encryption", "%s cannot decrypt the request: the password for encryption or its method is wrong")}


# --- asking --------------------------------------------------------------------------------------------------------------------

class Snmp:
    """One device. access: {"version": "1", "2c" or "3", "community", "user", "auth", "auth_password", "priv", "priv_password", "context"}."""

    def __init__(self, ip, access, port=161, timeout=2.0, tries=3):
        self.ip, self.port, self.access, self.timeout, self.tries, self.version = ip, port, access, timeout, max(1, tries), VERSIONS[access["version"]]
        self.engine, self.boots, self.clock, self.anchor, self.keys, self.asked = b"", 0, 0, 0.0, (None, None), 0
        self.sock = socket.socket(probe.family_of(ip), socket.SOCK_DGRAM)
        try:
            self.sock.connect((ip, port))
        except OSError as e:
            self.sock.close()
            raise SnmpError("silent", "%s cannot be reached: %s" % (ip, e.strerror or e))

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.sock.close()

    def _receive(self, message, fits):
        """Send, wait, and send again. fits(data): what the answer means, or None if it is not the answer to this."""
        for _ in range(self.tries):
            self.asked += 1
            try:
                self.sock.send(message)
                end = time.monotonic() + self.timeout
                while select.select([self.sock], [], [], max(0, end - time.monotonic()))[0]:
                    try:
                        got = fits(self.sock.recv(65535))
                    except (IndexError, ValueError):       # not SNMP, or not for us
                        continue
                    if got is not None:
                        return got
            except ConnectionRefusedError:
                raise SnmpError("closed", "SNMP port is closed on %s" % self.ip)
            except OSError as e:
                raise SnmpError("silent", "%s cannot be reached: %s" % (self.ip, e.strerror or e))
        return None

    def _heard(self, m):
        self.boots, self.clock, self.anchor = m["boots"], m["time"], time.monotonic()

    def _discover(self):
        """Ask a device of version 3 for its identity and its clock, which every later message has to contain."""
        number = int.from_bytes(os.urandom(3), "big") + 1
        nobody = {"version": "3", "user": ""}

        def fits(data):
            m = read_message(data)
            return m if m["version"] == 3 and m["id"] == number and m["engine"] else None
        m = self._receive(message3(number, nobody, (None, None), b"", 0, 0, ber(GET, ber_int(number) + ber_int(0) + ber_int(0) + ber(0x30, b""))), fits)
        if not m:
            raise SnmpError("silent", "no SNMP answer from %s: SNMP version 3 is off there, or an access list or firewall blocks it" % self.ip)
        self.engine = m["engine"]
        self.keys = keys_of(self.access, self.engine)
        self._heard(m)

    def request(self, pdu, oids, a=0, b=0):
        """[(OID, tag, value)]. Empty if a device of version 1 does not know it."""
        binds = b"".join(ber(0x30, ber_oid(o) + b"\x05\x00") for o in oids)
        for _ in range(4):                                 # version 3: the clock or the identity of the device may have to be learned first
            rid = int.from_bytes(os.urandom(3), "big") + 1
            body = ber(pdu, ber_int(rid) + ber_int(a) + ber_int(b) + ber(0x30, binds))
            if self.version != 3:
                community = self.access.get("community", "").encode()

                def fits(data):
                    m = read_message(data)
                    if m["version"] != self.version or m["pdu"][0] != RESPONSE:
                        return None
                    got = read_pdu(m["pdu"][1])
                    return got if got[0] == rid else None
                got = self._receive(ber(0x30, ber_int(self.version) + ber(4, community) + body), fits)
            else:
                got = self._ask3(rid, body)
                if got == "again":
                    continue
            if got is None:
                raise SnmpError("silent", "no SNMP answer from %s: %s" % (self.ip, "wrong community, SNMP off, or an access list (devices never say which)" if self.version != 3 else "it answered at first and then stopped" + (". Often the password or the method of the encryption is wrong then" if self.access.get("priv") else "")))
            _, error, _, found = got
            if error == 1:
                raise SnmpError("answer", "the answer of %s would be too long" % self.ip)
            if error in (6, 16):
                raise SnmpError("level", "%s accepts the login, but lets it read nothing: check the view of this user and whether encryption is required" % self.ip)
            return [] if error else found
        raise SnmpError("clock", "%s refuses the time in the messages again and again; its SNMP agent may be restarting" % self.ip)

    def _ask3(self, rid, body):
        if not self.engine:
            self._discover()
        clock = min(self.clock + int(time.monotonic() - self.anchor), 2 ** 31 - 1)

        def fits(data):
            m = read_message(data)
            if m["version"] != 3 or m["id"] != rid or m["user"] != self.access.get("user", "").encode() and m["user"]:
                return None
            real = bool(self.keys[0]) and bool(m["flags"] & 1) and m["engine"] == self.engine and signed(data, m, self.access["auth"], self.keys[0])
            if m["flags"] & 2 and not real:
                return None
            _, _, (tag, inner) = opened(m, self.keys[1])
            got = read_pdu(inner)
            if tag == REPORT:
                return m, real, next((o[len(USM):].split(".")[0] for o, _, _ in got[3] if o.startswith(USM)), "")
            if tag != RESPONSE or got[0] != rid or self.keys[0] and not real or self.keys[1] and not m["flags"] & 2:
                return None                                # an answer that is not signed or not encrypted as agreed does not count
            if self.keys[0] and (m["boots"] < self.boots or m["boots"] == self.boots and m["time"] < clock - WINDOW):
                return None                                # an old answer, sent once more by somebody
            if self.keys[0]:
                self._heard(m)
            return got
        got = self._receive(message3(rid, self.access, self.keys, self.engine, self.boots, clock, body), fits)
        if got is None or len(got) == 4:
            return got
        m, real, why = got
        if why == "2" and (real or not self.keys[0]):
            self._heard(m)
            return "again"
        if why == "4":
            self.engine = b""
            return "again"
        if why in REFUSED:
            raise SnmpError(REFUSED[why][0], REFUSED[why][1] % self.ip)
        raise SnmpError("answer", "%s refuses the request without a reason that NetMedic knows" % self.ip)

    def get(self, *oids):
        out = {}
        for n in range(0, len(oids), 20):
            out.update({o: v for o, t, v in self.request(GET, oids[n:n + 20]) if t < 0x80})
        return out

    def walk(self, root, limit=20000):
        """(OID, value) of everything below an OID."""
        root = cur = root.strip(".")
        n, size = 0, 25
        while n < limit:
            try:
                rows = self.request(BULK, [cur], 0, size) if self.version else self.request(NEXT, [cur])
            except SnmpError as e:
                if e.kind != "answer" or size == 1:
                    raise
                size = size // 5 or 1
                continue
            if not rows:
                return
            for oid, tag, val in rows:
                if not oid.startswith(root + ".") or tag >= 0x80 or not _after(oid, cur):
                    return
                cur = oid
                n += 1
                yield oid, val

    def columns(self, *roots):
        """Several columns of a table at once: {root: {what follows it: value}}. A column that the device does not have stays empty."""
        out = {r: {} for r in roots}
        for n in range(0, len(roots), 6):
            part = list(roots[n:n + 6])
            if not self.version or len(part) == 1 or not self._together(part, out):
                for r in part:
                    out[r] = {o[len(r) + 1:]: v for o, v in self.walk(r)}
        return out

    def _together(self, roots, out):
        where = {r: r for r in roots}
        while where:
            keys = list(where)
            try:
                rows = self.request(BULK, [where[r] for r in keys], 0, max(2, 48 // len(keys)))
            except SnmpError as e:
                if e.kind == "answer":
                    return False
                raise
            if len(rows) < len(keys):                      # some devices cannot do this
                return False
            for n, (oid, tag, val) in enumerate(rows):
                r = keys[n % len(keys)]
                if r not in where:
                    continue
                if not oid.startswith(r + ".") or tag >= 0x80 or not _after(oid, where[r]) or len(out[r]) > 20000:
                    del where[r]
                else:
                    out[r][oid[len(r) + 1:]], where[r] = val, oid
        return True


def _after(a, b):
    return [int(x) for x in a.split(".")] > [int(x) for x in b.split(".")]


# --- traps -----------------------------------------------------------------------------------------------------------------------

def read_trap(tag, body):
    """{"oid", "uptime", "values": [(OID, value)], "agent", "answer"} of what a device sent by itself. An event of version 1 gets the number that it has in version 2 (RFC 3584). Raises ValueError."""
    try:
        if tag == TRAP1:
            enterprise, agent, generic, special, up, binds = list(ber_items(body))[:6]
            enterprise, generic, special = oid_text(enterprise[1]), int.from_bytes(generic[1], "big"), int.from_bytes(special[1], "big")
            return {"oid": TRAPS + str(generic + 1) if generic < 6 else "%s.0.%d" % (enterprise, special), "uptime": int.from_bytes(up[1], "big"), "agent": value(0x40, agent[1]), "answer": None, "values": [(o, v) for o, _, v in bindings(binds[1])]}
        if tag not in (TRAP2, INFORM):
            raise ValueError("not a trap")
        rid, _, _, found = read_pdu(body)
        up = next((v for o, _, v in found if o == "1.3.6.1.2.1.1.3.0"), None)
        oid = next((v for o, _, v in found if o == "1.3.6.1.6.3.1.1.4.1.0"), None)
        if not isinstance(oid, str) or not oid:
            raise ValueError("no event")
        agent = next((v for o, _, v in found if o == "1.3.6.1.6.3.18.1.3.0"), None)
        return {"oid": oid, "uptime": up, "agent": agent, "answer": rid if tag == INFORM else None, "values": [(o, v) for o, _, v in found if o not in ("1.3.6.1.2.1.1.3.0", "1.3.6.1.6.3.1.1.4.1.0", "1.3.6.1.6.3.18.1.3.0", "1.3.6.1.6.3.18.1.4.0", "1.3.6.1.6.3.1.1.4.3.0")]}
    except (IndexError, TypeError) as e:
        raise ValueError(str(e))


def confirm(data, m, rid):
    """The answer to an INFORM of version 2c: the same message with another sign in front of it."""
    _, error, index, _ = list(ber_items(m["pdu"][1]))[:4]
    binds = list(ber_items(m["pdu"][1]))[3][1]
    return ber(0x30, ber_int(m["version"]) + ber(4, m["community"]) + ber(RESPONSE, ber_int(rid) + ber_int(0) + ber_int(0) + ber(0x30, binds)))
