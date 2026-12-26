"""The second step of signing in: a number from an authenticator app. RFC 6238, as every such app knows it: SHA-1, six digits, 30 seconds.

Recovery codes are for the day when the phone is gone. Each works once, and only a hash of it is stored.
"""
import base64
import hashlib
import hmac
import re
import secrets
import struct
from urllib.parse import quote

STEP, DIGITS, AROUND, CODES = 30, 6, 1, 10             # one step earlier or later is accepted, because clocks differ


def new_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode()


def code(secret, step):
    mac = hmac.new(base64.b32decode(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    at = mac[-1] & 15
    return "%0*d" % (DIGITS, (struct.unpack(">I", mac[at:at + 4])[0] & 0x7FFFFFFF) % 10 ** DIGITS)


def fitting_step(secret, typed, now, last=0):
    """The step that a typed number belongs to, or None. last: the step of the number that was used before; a number works only once."""
    typed = re.sub(r"[\s-]", "", typed) if isinstance(typed, str) else ""
    if not re.match(r"^[0-9]{%d}$" % DIGITS, typed):
        return None
    found = None
    for step in range(max(0, int(now // STEP) - AROUND), int(now // STEP) + AROUND + 1):
        if hmac.compare_digest(code(secret, step), typed) and step > last:
            found = step
    return found


def address(secret, name, issuer):
    """What the QR code contains."""
    label = quote("%s:%s" % (issuer.replace(":", " "), name), safe="@")
    return "otpauth://totp/%s?secret=%s&issuer=%s&algorithm=SHA1&digits=%d&period=%d" % (label, secret, quote(issuer.replace(":", " ")), DIGITS, STEP)


def new_codes():
    """(what the person writes down, what is stored)."""
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"                                           # nothing that looks like something else
    plain = ["".join(secrets.choice(alphabet) for _ in range(10)) for _ in range(CODES)]
    return [p[:5] + "-" + p[5:] for p in plain], [stored(p) for p in plain]


def stored(text):
    """The codes are random and long enough (49 bits) that a plain hash cannot be turned back."""
    return hashlib.sha256(("netmedic recovery " + re.sub(r"[\s-]", "", text).lower()).encode()).hexdigest()


def usable(d):
    """Is this what an account stores about its second step?"""
    try:
        return bool(isinstance(d, dict) and set(d) == {"secret", "last", "codes"} and len(base64.b32decode(d["secret"])) >= 16 and isinstance(d["last"], int) and not isinstance(d["last"], bool)
                    and isinstance(d["codes"], list) and len(d["codes"]) <= CODES and all(isinstance(c, str) and re.match(r"^[0-9a-f]{64}$", c) for c in d["codes"]))
    except (ValueError, TypeError):
        return False
