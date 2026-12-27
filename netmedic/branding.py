"""How NetMedic is called and what it looks like for one organization: names, pictures, one color and how to reach IT.

Everything is empty until an administrator fills it in. The page About always says that this is NetMedic, and which version.
Pictures are checked by what is in them, not by their name; SVG files may contain programs and are not accepted.
"""
import hashlib
import re
import struct
import zlib

from . import settings
from .alerts import ADDRESS
from .core import UserError
from .dashstore import flag, line, only, words

DEFAULTS = {"organization": "", "app_name": "", "accent": "", "welcome": "", "phone": "", "email": "", "portal": "", "hours": "", "report_header": "", "report_footer": "", "wall_logo": True, "wall_name": True}
ASSETS = {"logo": "Logo", "logo-light": "Logo for the light theme", "logo-dark": "Logo for the dark theme", "favicon": "Small picture in the browser tab"}
MAX_PICTURE, MAX_SIDE = 512 << 10, 4096
KINDS = {b"\x89PNG\r\n\x1a\n": "image/png", b"\xff\xd8\xff": "image/jpeg", b"GIF87a": "image/gif", b"GIF89a": "image/gif", b"\x00\x00\x01\x00": "image/x-icon"}
COLOR = re.compile(r"^#[0-9a-f]{6}$")
SURFACES = {"light": ("#ffffff", "#f2f4f8"), "dark": ("#1b212b", "#0b1424")}                  # the panels and pages of the two themes, as in style.css


def light(color):
    """Relative luminance as WCAG defines it."""
    parts = [int(color[i:i + 2], 16) / 255.0 for i in (1, 3, 5)]
    r, g, b = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in parts]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    x, y = sorted((light(a), light(b)), reverse=True)
    return (x + 0.05) / (y + 0.05)


def blend(color, other, share):
    return "#" + "".join("%02x" % round(int(color[i:i + 2], 16) * (1 - share) + int(other[i:i + 2], 16) * share) for i in (1, 3, 5))


def shades(color):
    """The chosen color, for each theme as close as possible, but always readable: 4.5 to 1 as text on every background of the theme."""
    out = {}
    for theme, grounds in SURFACES.items():
        toward, c = ("#000000", "#ffffff")[theme == "dark"], color
        soft = blend(color, grounds[0], 0.86)
        for step in range(41):
            c = blend(color, toward, step / 40.0)
            soft = blend(c, grounds[0], 0.86)
            if all(contrast(c, g) >= 4.5 for g in grounds + (soft,)):
                break
        out[theme] = {"accent": c, "text": max(("#ffffff", "#0a1626"), key=lambda t: contrast(c, t)), "soft": soft}
    return out


def size_of(kind, data):
    """(width, height) of a picture; raises an error if it is not a picture of this kind."""
    if kind == "image/png":
        if data[12:16] != b"IHDR" or len(data) < 57 or b"IEND" not in data[-16:]:
            raise ValueError
        if zlib.crc32(data[12:29]) & 0xffffffff != struct.unpack(">I", data[29:33])[0]:
            raise ValueError
        return struct.unpack(">II", data[16:24])
    if kind == "image/gif":
        return struct.unpack("<HH", data[6:10])
    if kind == "image/x-icon":
        count = struct.unpack("<H", data[4:6])[0]
        if not 1 <= count <= 20 or len(data) < 6 + 16 * count:
            raise ValueError
        for i in range(count):
            length, start = struct.unpack("<II", data[6 + 16 * i + 8:6 + 16 * i + 16])
            if start + length > len(data):
                raise ValueError
        return max(data[6 + 16 * i] or 256 for i in range(count)), max(data[7 + 16 * i] or 256 for i in range(count))
    i = 2                                                  # JPEG: from marker to marker until the one with the size
    while i + 9 < len(data):
        if data[i] != 0xff:
            raise ValueError
        mark, length = data[i + 1], struct.unpack(">H", data[i + 2:i + 4])[0]
        if mark in (0xc0, 0xc1, 0xc2):
            high, wide = struct.unpack(">HH", data[i + 5:i + 9])
            return wide, high
        if length < 2:
            raise ValueError
        i += 2 + length
    raise ValueError


def picture(name, data):
    """(kind, data) of an uploaded picture, or an error that says what is wrong with it."""
    if not data:
        raise UserError("the file is empty")
    if len(data) > MAX_PICTURE:
        raise UserError("the picture is too large: at most %d KB" % (MAX_PICTURE >> 10))
    kind = next((k for head, k in KINDS.items() if data.startswith(head)), None)
    if not kind and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        raise UserError("WebP is not accepted, because reports and older browsers may not show it. Save the picture as PNG")
    if not kind or kind == "image/x-icon" and name != "favicon":
        raise UserError("only PNG, JPEG and GIF pictures are accepted%s. An SVG file can contain a program; export it as PNG" % (", and ICO for the browser tab" if name == "favicon" else ""))
    try:
        wide, high = size_of(kind, data)
    except (ValueError, struct.error, IndexError):
        raise UserError("the picture is damaged or not complete")
    if not 8 <= wide <= MAX_SIDE or not 8 <= high <= MAX_SIDE:
        raise UserError("the picture must be from 8 to %d pixels wide and high; this one is %d x %d" % (MAX_SIDE, wide, high))
    return kind, data


def clean(data):
    only(data, *DEFAULTS)
    out = dict(DEFAULTS)
    for key, limit in (("organization", 80), ("app_name", 40), ("phone", 60), ("hours", 120), ("report_header", 160)):
        out[key] = line(data, key, limit, label=key.replace("_", " "))
    for key, limit in (("welcome", 300), ("report_footer", 400)):
        out[key] = words(data, key, limit, key.replace("_", " "))
    accent = line(data, "accent", 7).lower()
    if accent and not COLOR.match(accent):
        raise UserError("the color must look like #1b62c4")
    email = line(data, "email", 254, label="email address")
    if email and not ADDRESS.match(email):
        raise UserError("that is not an email address")
    portal = line(data, "portal", 500, label="address of the support portal")
    out.update(accent=accent, email=email, portal=settings.web_url(portal) if portal else "", wall_logo=flag(data, "wall_logo", True), wall_name=flag(data, "wall_name", True))
    return out


def stored(db):
    kept = db.get("branding", {})
    return dict(DEFAULTS, **{k: v for k, v in kept.items() if k in DEFAULTS})


def assets(db):
    """{name: mark} of the pictures; the mark changes with the picture, so that a browser never shows an old one."""
    return {r["name"]: r["mark"] for r in db.all("SELECT name, mark FROM asset")}


def public(db):
    """What every page needs, also the one for signing in. Nothing in it is secret."""
    b, have = stored(db), assets(db)
    here = lambda *names: next(("/brand/%s?%s" % (n, have[n]) for n in names if n in have), "")
    return {"name": b["app_name"] or "NetMedic", "organization": b["organization"], "welcome": b["welcome"], "contact": {k: b[k] for k in ("phone", "email", "portal", "hours")}, "own": bool(b["app_name"] or b["organization"] or have),
            "logo": {"light": here("logo-light", "logo"), "dark": here("logo-dark", "logo")}, "favicon": here("favicon"), "colors": shades(b["accent"]) if b["accent"] else None, "wall": {"logo": b["wall_logo"], "name": b["wall_name"]}}


def view(db):
    have = assets(db)
    return {"values": stored(db), "defaults": DEFAULTS, "assets": [{"name": k, "label": v, "mark": have.get(k, "")} for k, v in ASSETS.items()], "public": public(db)}


def save(db, data):
    db.put("branding", clean(data))


def upload(db, name, data):
    if name not in ASSETS:
        raise UserError("there is no such picture")
    kind, data = picture(name, data)
    db.write(("INSERT OR REPLACE INTO asset VALUES (?, ?, ?, ?)", (name, kind, hashlib.sha256(data).hexdigest()[:12], data)))


def remove(db, name=None):
    """Without a name: everything goes back to how it was delivered."""
    if name is None:
        db.write(("DELETE FROM asset", ()))
        db.put("branding", {})
    else:
        db.write(("DELETE FROM asset WHERE name = ?", (name,)))


def load(db, name):
    """(kind, data) of a picture, or None."""
    r = db.one("SELECT kind, data FROM asset WHERE name = ?", name)
    return r and (r["kind"], bytes(r["data"]))


def letterhead(db):
    """What a report carries of the organization: (kind, data) of the logo, the name, one readable color, and the lines above and below."""
    b = stored(db)
    s = shades(b["accent"])["light"] if b["accent"] else None
    return {"organization": b["organization"], "header": b["report_header"], "footer": b["report_footer"], "logo": load(db, "logo-light") or load(db, "logo"), "accent": s and s["accent"], "accent_text": s and s["text"]}


def css(db):
    """A style sheet with the color of the organization. The policy of the pages allows no styles inside a page."""
    accent = stored(db)["accent"]
    if not accent:
        return ""
    s = shades(accent)
    rule = lambda c: "--accent:%s;--accent-text:%s;--accent-soft:%s" % (c["accent"], c["text"], c["soft"])
    return ":root{%s}\n:root[data-theme=\"dark\"]{%s}\n" % (rule(s["light"]), rule(s["dark"]))
