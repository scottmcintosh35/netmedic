"""Which address a device had, from when on, and why it changed.

The list of devices knows only the addresses of now. Here, each change is written down: by a scan, by GLPI, or by a person. So one can
also ask the other way round: which device had this address last month? A failure of a connection changes no address, and so writes nothing.
"""
import time

from . import unify
from .core import UserError

SOURCES = {"hand": "Entered by hand", "scan": "Seen in the network", "glpi": "GLPI", "netbox": "NetBox", "zabbix": "Zabbix", "proxmox": "Proxmox VE", "start": "Known when this history began", "undo": "A repair was undone", "merge": "Joined with a found device"}
PAGE = 50
FIELDS = ("time", "device", "born", "name", "ip_before", "ip_after", "mac_before", "mac_after", "source", "who", "reason", "batch", "verified")


def now_is(d):
    """The address under which NetMedic looks for a device, and its hardware address."""
    return d["address"] or d["ip"] or "", d["mac"] or ""


def entry(d, before, after, source, now, who="", reason="", batch="", verified=False):
    """The step that writes one change. before and after: (address, hardware address)."""
    return "INSERT INTO address_log (%s) VALUES (%s)" % (", ".join(FIELDS), ", ".join("?" * len(FIELDS))), (now, d["id"], d["created"], d["name"], before[0], after[0], before[1], after[1], source, who, reason, batch, int(verified))


def last(store):
    """{device: its newest entry}."""
    return {r["device"]: r for r in store.all("SELECT * FROM address_log WHERE id IN (SELECT max(id) FROM address_log GROUP BY device)")}


def sync(store, now, who=""):
    """Write down what has changed since the last time. who: the person whose request has just been carried out."""
    known, steps, begun = last(store), [], store.one("SELECT 1 AS x FROM address_log")
    hints = {(r["device"], r["born"]): r["given"] for r in store.all("SELECT * FROM device_net WHERE given != ''")}
    for d in store.all("SELECT id, created, name, address, ip, mac, last, source, state FROM device"):
        old, new = known.get(d["id"]), now_is(d)
        if old and old["born"] != d["created"]:
            old = None                                     # the number belonged to another device before
        before = (old["ip_after"], old["mac_after"]) if old else ("", "")
        if new == before or old and not new[0] and before[0] and new[1] == before[1]:          # it was only forgotten for a moment, because somebody has edited the device
            continue
        if not any(new):
            continue
        only_hint = not d["address"] and d["ip"] and hints.get((d["id"], d["created"])) == d["ip"]
        source = "hand" if who and (d["address"] or new[0] == before[0]) else "glpi" if only_hint else "hand" if d["address"] and new[0] != before[0] else "scan" if d["last"] else "hand"
        reason = "" if old or begun else "This was known when NetMedic began to keep the history of addresses"
        steps.append(entry(d, before, new, source if old or begun else "start", now, who if source == "hand" else "", reason or ("Entered in the list of devices" if source == "hand" else "GLPI has supplied it" if source == "glpi" else "The device was found there" if new[0] != before[0] else "Its hardware address was seen in the network"), verified=source == "scan"))
    if steps:
        store.write(*steps)
    return len(steps)


def shown(r, there):
    return dict({k: r[k] for k in FIELDS if k != "born"}, id=r["id"], source_text=SOURCES.get(r["source"], r["source"]), verified=bool(r["verified"]), there=there.get(r["device"]) == r["born"])


def _there(store, rows):
    ids = sorted({r["device"] for r in rows})
    return {d["id"]: d["created"] for at in range(0, len(ids), 500) for d in store.all("SELECT id, created FROM device WHERE id IN (%s)" % ",".join("?" * len(ids[at:at + 500])), *ids[at:at + 500])}


def of(store, key, page=0):
    """The addresses of one device, the newest first."""
    d = store.one("SELECT id, created FROM device WHERE id = ?", key)
    if not d:
        raise UserError("that device no longer exists")
    n = store.one("SELECT count(*) AS n FROM address_log WHERE device = ? AND born = ?", key, d["created"])["n"]
    rows = store.all("SELECT * FROM address_log WHERE device = ? AND born = ? ORDER BY id DESC LIMIT ? OFFSET ?", key, d["created"], PAGE, page * PAGE)
    return {"rows": [shown(r, {key: d["created"]}) for r in rows], "total": n, "page": page, "pages": (n + PAGE - 1) // PAGE}


def search(store, q, page=0):
    """Which devices have used an address, or part of one? Also those that were deleted."""
    q = (q or "").strip().lower()[:60]
    if not q:
        return {"q": "", "rows": [], "total": 0, "page": 0, "pages": 0}
    ip = unify.plain_ip(q)
    like = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    cond, more = ("ip_after = ? OR ip_before = ?", [ip, ip]) if ip else ("ip_after LIKE ? ESCAPE '\\' OR ip_before LIKE ? ESCAPE '\\' OR mac_after LIKE ? ESCAPE '\\' OR mac_before LIKE ? ESCAPE '\\'", [like + "%"] * 4)
    n = store.one("SELECT count(*) AS n FROM address_log WHERE " + cond, *more)["n"]
    rows = store.all("SELECT * FROM address_log WHERE %s ORDER BY id DESC LIMIT ? OFFSET ?" % cond, *(more + [PAGE, page * PAGE]))
    return {"q": q, "rows": [shown(r, _there(store, rows)) for r in rows], "total": n, "page": page, "pages": (n + PAGE - 1) // PAGE}


def clean_up(store, days, now=None):
    """Older than the history is kept: but the newest entry of each device stays."""
    store.write(("DELETE FROM address_log WHERE time < ? AND id NOT IN (SELECT max(id) FROM address_log GROUP BY device)", ((now or time.time()) - max(days, 730) * 86400,)))
