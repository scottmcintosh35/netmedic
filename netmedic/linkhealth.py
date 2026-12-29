"""How the connections to other systems are: each synchronization with its duration and what came of it, the certificate, and what helps.

The Integration Health Center on the page of the connections shows this. Nothing here changes anything in another system.
"""
import socket
import ssl
import zlib
from urllib.parse import urlsplit

from . import ldap
from .core import UserError
from .localtime import lasting

KEEP, CERT_EVERY, SOON = 60, 12 * 3600, 30 * 86400          # rounds that are kept of each connection; seconds between two looks at a certificate; when its end is near
WRITING = {"zabbix": ("ack", "send"), "netbox": ("write",)}          # the switches that allow NetMedic to write to the other system; for tickets, that is the purpose
# What a failure means, and what helps. The first one that fits counts.
KINDS = {
    "certificate": ("The certificate is not accepted", ["Open the address in a browser and look at its certificate: its name, and until when it is valid.", "If your own authority has issued it, paste the certificate of that authority into the settings of the connection.", "NetMedic never goes on without a valid certificate."]),
    "refused": ("The access is not accepted", ["The token or the sign-in may have expired or been withdrawn. Make a new one in the other system, and enter it in the settings.", "Then press Test Connection."]),
    "permission": ("The access may not do enough", ["Compare the rights of the account or token with those in the administrator guide.", "Reading is enough, unless writing was turned on here."]),
    "limit": ("The other system asks to wait", ["NetMedic waits by itself and goes on later.", "If it comes again and again, synchronize less often."]),
    "timeout": ("It answers too slowly", ["Look at the load of the other system.", "NetMedic tries again by itself, with longer and longer pauses."]),
    "unreachable": ("It cannot be reached", ["Is the other system running, and are its address and port right?", "Look at firewalls between this server and the other system."]),
    "address": ("It is not what was expected at this address", ["Check the address in the settings, and enter it as in a browser, without a page behind it."]),
    "server": ("The other system has an error of its own", ["Look at its log. NetMedic tries again by itself."]),
    "other": ("The last synchronization did not work", ["Press Test Connection; it says which step does not work."])}


def kind_of(e):
    """Which of KINDS an error is."""
    status, text = getattr(e, "status", 0) or 0, str(e).lower()
    if "certificate" in text or "no encrypted connection" in text:
        return "certificate"
    if status == 429 or "to wait" in text:
        return "limit"
    if status == 401 or any(w in text for w in ("not accepted", "invalid token", "not authori", "expired", "sign in again")):
        return "refused"
    if status == 403 or "may not" in text or "permission" in text:
        return "permission"
    if "in time" in text or "took too long" in text:
        return "timeout"
    if any(w in text for w in ("cannot be found", "refused the connection", "no route", "unreachable", "connection failed", "reset")):
        return "unreachable"
    if status in (301, 302, 303, 307, 308, 404) or "address right" in text or "another address" in text:
        return "address"
    return "server" if 500 <= status < 600 else "other"


def marks(db, name):
    """{record: a short mark of its content}, to count what a synchronization has changed."""
    return {(r["kind"], r["ref"]): zlib.crc32((r["name"] + "\0" + r["data"]).encode()) for r in db.all("SELECT kind, ref, name, data FROM remote WHERE service = ?", name)}


def wrote(db, name, now, seconds, before=None, error=None, after=None):
    """One synchronization is over."""
    got = changed = None
    if error is None:
        after = marks(db, name) if after is None else after
        got = len(after) + (db.one("SELECT count(*) AS n FROM problem")["n"] if name == "zabbix" else db.one("SELECT count(*) AS n FROM ticket WHERE ref IS NOT NULL")["n"] if name == "desk" else 0)
        changed = sum(1 for k in set(before or {}) | set(after) if (before or {}).get(k) != after.get(k))
    db.write(("INSERT INTO sync_round (service, time, seconds, got, changed, problem, error) VALUES (?, ?, ?, ?, ?, ?, ?)", (name, now, seconds, got, changed, None if error is None else kind_of(error), None if error is None else error.words)),
             ("DELETE FROM sync_round WHERE service = ? AND id NOT IN (SELECT id FROM sync_round WHERE service = ? ORDER BY id DESC LIMIT ?)", (name, name, KEEP)))


class Trouble(Exception):
    """An error with the text that may be shown."""

    def __init__(self, e, words):
        super().__init__(str(e))
        self.status, self.words = getattr(e, "status", 0), words


def address(x):
    """Where the other system is, or an empty text."""
    if x.name == "desk":
        return x.servers(x.set)[1]
    return x.address_now() if hasattr(x, "address_now") else x.set.get("url") or ""


def certificate(url, ca, timeout=8):
    """{"end", "issuer", "error"} of the certificate behind an address."""
    u = urlsplit(url)
    try:
        with socket.create_connection((u.hostname, u.port or 443), timeout) as raw, ldap.context(ca).wrap_socket(raw, server_hostname=u.hostname) as s:
            c = s.getpeercert()
        issuer = {k: v for part in c.get("issuer", ()) for k, v in part}
        return {"end": ssl.cert_time_to_seconds(c["notAfter"]), "issuer": (issuer.get("organizationName") or issuer.get("commonName") or "")[:120], "error": ""}
    except OSError as e:
        return {"end": None, "issuer": "", "error": ldap.why_not(e), "bad": isinstance(e, ssl.SSLError)}
    except (UserError, ValueError, KeyError) as e:
        return {"end": None, "issuer": "", "error": str(e) if isinstance(e, UserError) else "its certificate cannot be read"}


def look(x, db, now):
    """Read the certificate of a connection from time to time."""
    url = address(x)
    old = db.one("SELECT * FROM certificate WHERE service = ?", x.name)
    if not url.lower().startswith("https://"):
        return db.write(("DELETE FROM certificate WHERE service = ?", (x.name,))) if old else None
    if old and old["url"] == url and 0 <= now - old["time"] < CERT_EVERY and not old["error"]:
        return None
    got = certificate(url, x.set.get("ca") or "")
    if got["error"] and not got.get("bad"):
        return None                                        # it could not be reached: that says nothing about the certificate
    db.write(("INSERT OR REPLACE INTO certificate (service, url, time, end, issuer, error) VALUES (?, ?, ?, ?, ?, ?)", (x.name, url, now, got["end"], got["issuer"], got["error"])))


def cloud(x, now):
    """What is special about Cisco Meraki: how much of its API was used, what was read when, and what is joined."""
    from . import merakiwatch
    own, ways, info = {r["mac"] for r in x.links.monitor.store.all("SELECT mac FROM device WHERE state = 'known' AND mac IS NOT NULL")} if x.links.monitor.store else set(), len(merakiwatch.joined(x.links)), x.state().get("info") or {}
    online = {r["mac"] for r in x.db.all("SELECT mac FROM client WHERE online = 1")}
    jobs = [dict(j, old=bool(j["worked"] and now - j["worked"] > j_limit(x, j["name"]))) for j in x.jobs()]
    return {"usage": x.usage(now), "wait": round(x.budget.ahead(), 1), "jobs": jobs, "devices": len(x.parts("dev")), "joined": ways, "clients": len(online), "known": len(online & own),
            "ports": len(x.parts("port")), "nets": len(x.parts("net")), "orgs": len(x.parts("org")), "notes": info.get("notes") or [], "seconds": info.get("seconds")}


def j_limit(x, name):
    """When something of Meraki counts as out of date: after three times its usual pause."""
    from . import merakiread
    pause = next((j[1] for j in merakiread.JOBS if j[0] == name), None)
    return 3 * (pause or x.set["clients"] * 60 if name == "clients" else pause or x.every()) + 900


def view(links, now):
    """The health of every connection that is synchronized: [{...}], and of the others what they say themselves."""
    out, db = [], links.db if links.used() else None
    for x in links.all():
        s = x.state()
        r = dict({k: s.get(k) for k in ("id", "title", "on", "status", "text", "worked", "tried", "error", "next", "busy")}, syncs=x.name in links.services, testable=hasattr(x, "try_settings"), writes=bool(x.on and (x.name == "desk" or any(x.set.get(k) is True for k in WRITING.get(x.name, ())))), every=x.every() if x.name in links.services else None)
        rounds = [dict(q) for q in db.all("SELECT * FROM sync_round WHERE service = ? ORDER BY id DESC LIMIT 20", x.name)] if db and r["syncs"] else []
        good = next((q for q in rounds if q["error"] is None), None)
        last = rounds[0] if rounds else None
        r.update(rounds=[{k: q[k] for k in ("time", "seconds", "got", "changed", "problem", "error")} for q in rounds], seconds=good and good["seconds"], got=good and good["got"], changed=good and good["changed"], failures=next((n for n, q in enumerate(rounds) if q["error"] is None), len(rounds)),
                 stale=bool(x.on and r["syncs"] and s.get("worked") and now - s["worked"] > 3 * x.every() + 600), advice=[], cause="", access="")
        if x.on and r["syncs"]:
            bad = last["problem"] if last and last["error"] is not None else None
            r["access"] = "Accepted" if good and not bad else {"refused": "Not accepted", "permission": "Not enough rights"}.get(bad, "Not known now" if bad else "Not tested yet")
            if bad:
                r["cause"], r["advice"] = KINDS[bad]
        told = (s.get("info") or {}).get("addresses") if x.on and x.name == "glpi" else None
        if told:
            r["addresses"] = told
            if told.get("problem"):
                r["cause"], r["advice"] = r["cause"] or told["problem"], r["advice"] + [told["help"]] * bool(told.get("help"))
        if x.on and x.name == "meraki" and x.used():
            r["cloud"] = cloud(x, now)
            r["advice"] = r["advice"] + ["The API key may not read: %s. Everything else goes on." % ", ".join(sorted(j["title"] for j in r["cloud"]["jobs"] if j["refused"]))] * any(j["refused"] for j in r["cloud"]["jobs"])
        c = db.one("SELECT * FROM certificate WHERE service = ?", x.name) if db and x.on else None
        if x.on and r["syncs"]:
            url = address(x)
            if not url.lower().startswith("https://"):
                r["certificate"] = {"status": "attention", "text": "Not encrypted"} if url else None
            elif not c or c["url"] != url:
                r["certificate"] = {"status": "untested", "text": "Not looked at yet"}
            elif c["error"]:
                r["certificate"] = {"status": "problem", "text": c["error"][0].upper() + c["error"][1:]}
            else:
                left = c["end"] - now
                r["certificate"] = {"status": "problem" if left < 0 else "attention" if left < SOON else "healthy", "text": "Expired" if left < 0 else "Valid for %s" % lasting(left), "end": c["end"], "issuer": c["issuer"]}
                if left < SOON:
                    r["advice"] = r["advice"] + ["The certificate of the other system has to be renewed."]
        out.append(r)
    return out

