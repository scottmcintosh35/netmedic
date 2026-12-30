"""Who made a network card, from its hardware address, without asking anybody: the registration lists of the IEEE come with NetMedic.

The lists are public (IEEE Registration Authority: oui.csv, mam.csv, oui36.csv; "IEEE does not assert any copyright in the OUI Public Listing").
Only names are kept, no street addresses. An administrator can bring newer lists as files, or let NetMedic download them. Then only the
lists are fetched; a hardware address never leaves this server.

A manufacturer is a hint. It never says which device it is, or whose.
"""
import csv
import gzip
import http.client
import io
import os
import pkgutil
import re
import ssl
import threading
import time

from .core import UserError

FILE = "makers.gz"                                         # with NetMedic, and a newer one in the data folder
SIZES = {6: "MA-L", 7: "MA-M", 9: "MA-S"}                  # digits of the prefix
SITE, LISTS = "standards-oui.ieee.org", {"oui.csv": "/oui/oui.csv", "mam.csv": "/oui28/mam.csv", "oui36.csv": "/oui36/oui36.csv"}
LEAST = {6: 20000, 7: 2000, 9: 2000}                       # a list with fewer entries is not complete
MAX_FILE, KEPT = 24 << 20, 20000                           # bytes of one list; answers that are remembered
BLOCK = "IEEE Registration Authority"                      # the block was divided and given out in smaller parts
RAW = re.compile(r"^(?:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|[0-9a-f]{12,40}|k[0-9a-f]{5,}|(?:[0-9a-f]{2}[:.-]?){6}|\d+)$", re.I)          # numbers and addresses, no names
RANDOM, UNKNOWN = "Randomized address", "Unknown manufacturer"

_lock, _folder, _book, _seen = threading.RLock(), None, None, {}


def use(folder):
    """Where a newer list is kept."""
    global _folder, _book
    with _lock:
        _folder, _book = folder, None
        _seen.clear()


def _parse(raw):
    lines = gzip.decompress(raw).decode("utf-8").splitlines()
    return lines[0].lstrip("#"), dict(x.split("\t", 1) for x in lines[1:])


def _load():
    """(date of the lists, {prefix: name}, "included" or "updated", when it was updated)"""
    global _book
    with _lock:
        if _book is None:
            date, names = _parse(pkgutil.get_data("netmedic", FILE))
            _book = (date, names, "included", None)
            try:
                with open(os.path.join(_folder or "", FILE), "rb") as f:
                    mine, own = _parse(f.read())
                if mine >= date:                           # an update of NetMedic may bring a newer one
                    _book = (mine, own, "updated", os.path.getmtime(os.path.join(_folder, FILE)))
            except (OSError, ValueError, EOFError, TypeError, IndexError):
                pass
        return _book


def clean(mac):
    """A hardware address in any usual way of writing as 12 digits, or ""."""
    v = re.sub(r"[^0-9a-f]", "", str(mac or "").lower())
    return v if len(v) == 12 and re.match(r"^[0-9a-fA-F:.\- ]+$", str(mac).strip()) else ""


def find(mac):
    """{"state": known, private, random, unknown, group or bad, "name", "prefix", "list"}"""
    v = clean(mac)
    if not v:
        return {"state": "bad", "name": "", "prefix": "", "list": ""}
    got = _seen.get(v)
    if got is None:
        got = _find(v)
        if len(_seen) >= KEPT:
            _seen.clear()
        _seen[v] = got
    return got


def _find(v):
    out = {"state": "unknown", "name": "", "prefix": "", "list": ""}
    if int(v[1], 16) & 1:
        return dict(out, state="group")                    # for many devices at once, never of one card
    if int(v[1], 16) & 2:
        return dict(out, state="random")
    names = _load()[1]
    for n in (9, 7, 6):                                    # the longest part that is registered
        name = names.get(v[:n])
        if name and name != BLOCK:
            return {"state": "private" if name == "Private" else "known", "name": "" if name == "Private" else name, "prefix": v[:n], "list": SIZES[n]}
    return out


def name(mac):
    """The manufacturer, or "" if nobody can tell."""
    return find(mac)["name"]


def words(mac):
    """For people: the manufacturer, or why there is none."""
    f = find(mac)
    return f["name"] or {"random": RANDOM, "private": "Registered without a name", "unknown": UNKNOWN}.get(f["state"], "")


ABOUT = {"random": "Phones, laptops and virtual machines make up such an address, often to protect the privacy of their owner. It says nothing about the manufacturer, and it may change.",
         "private": "The manufacturer has asked the IEEE not to publish its name.", "unknown": "This address is not in the registration lists of the IEEE. The lists may be older than the device.", "known": "This block of addresses is registered to this company. It made the network card, which is not always the maker of the device."}


def view(mac):
    f = find(mac)
    return dict(f, words=words(mac), about=ABOUT.get(f["state"], ""))


def telling(name):
    """Is this a name, and not only a number or an address?"""
    name = (name or "").strip()
    return bool(name) and not RAW.match(name) and not clean(name)


def short(c):
    """A name for a client from the client itself, where the inventory is not at hand."""
    if telling(c["name"]):
        return c["name"]
    maker = name(c["mac"])
    return "%s device (%s)" % (maker, c["mac"][-5:]) if maker else c["mac"] or c["name"]


# --- what an administrator may do ---------------------------------------------------------------------------------------------------

def info():
    date, names, source, at = _load()
    count = {k: 0 for k in SIZES.values()}
    for p in names:
        count[SIZES[len(p)]] += 1
    return {"date": date, "source": source, "updated": at, "count": count, "total": len(names), "site": SITE, "old": time.time() - time.mktime(time.strptime(date, "%Y-%m-%d")) > 400 * 86400}


def read(raw):
    """One list of the IEEE (CSV) as {prefix: name}. Raises UserError if it is something else or not complete."""
    try:
        rows = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""))
        if not {"Registry", "Assignment", "Organization Name"} <= set(rows.fieldnames or ()):
            raise ValueError
        out = {}
        for r in rows:
            p, n = (r["Assignment"] or "").strip().lower(), re.sub(r"[\x00-\x20\x7f]+", " ", r["Organization Name"] or "").strip()[:120]
            if re.match(r"^[0-9a-f]+$", p) and len(p) in SIZES and n:
                out[p] = n
    except (ValueError, csv.Error):
        raise UserError("this is not a list of the IEEE. Choose oui.csv, mam.csv or oui36.csv, as the IEEE offers them")
    for n in {len(p) for p in out} or {6}:
        if sum(len(p) == n for p in out) < LEAST[n]:
            raise UserError("this list is not complete (%s)" % SIZES[n])
    return out


def bring(found, now):
    """Use newer lists. A kind that is not among them stays as it was."""
    if not _folder:
        raise UserError("there is no data folder")
    with _lock:
        _, names, _, _ = _load()
        kinds = {len(p) for p in found}
        both = dict({p: n for p, n in names.items() if len(p) not in kinds}, **found)
        raw = gzip.compress(("#%s\n" % time.strftime("%Y-%m-%d", time.gmtime(now)) + "".join("%s\t%s\n" % x for x in sorted(both.items()))).encode("utf-8"), 9)
        where = os.path.join(_folder, FILE)
        with open(where + ".new", "wb") as f:
            f.write(raw)
        os.replace(where + ".new", where)
        use(_folder)
    return info()


def back():
    """Use the list that came with NetMedic again."""
    try:
        os.unlink(os.path.join(_folder or "", FILE))
    except OSError:
        pass
    use(_folder)
    return info()


def download(now, get=None):
    """Fetch the lists from the IEEE. Nothing is sent but the names of the files."""
    found = {}
    for path in LISTS.values():
        found.update(read((get or _get)(path)))
    return bring(found, now)


def _get(path):
    con = http.client.HTTPSConnection(SITE, 443, timeout=30, context=ssl.create_default_context())
    try:
        con.request("GET", path, headers={"User-Agent": "NetMedic", "Accept": "text/csv"})
        r = con.getresponse()
        if r.status != 200:
            raise UserError("%s answered with %d. You can also download the lists in your browser and choose them here as files" % (SITE, r.status))
        raw = r.read(MAX_FILE + 1)
        if len(raw) > MAX_FILE:
            raise UserError("the list is larger than expected")
        return raw
    except (OSError, http.client.HTTPException) as e:
        raise UserError("%s cannot be reached (%s). You can also download the lists in your browser and choose them here as files" % (SITE, e))
    finally:
        con.close()


def route(c, rest):
    """/api/makers: what is known about the lists; ?mac= looks one address up. Changes only for administrators."""
    if c.method == "GET" and not rest:
        c.need("devices" if c.get("mac") else "settings")
        return view(c.get("mac")[:40]) if c.get("mac") else info()
    c.need("settings")
    if c.method == "POST" and rest == "/file":
        return bring(read(c.handler.rfile.read(c.handler._body(MAX_FILE))), c.now)
    if c.method == "POST" and rest == "/download":
        return download(c.now)
    if c.method == "POST" and rest == "/back":
        return back()
    from .linkroutes import MISSING
    return MISSING
