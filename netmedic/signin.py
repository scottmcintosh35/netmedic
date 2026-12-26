"""Signing in: the throttle, the sessions, and who somebody is at this moment.

A session only remembers a name and how that person got in. What they may do is looked up for each request, so that a
new role, a blocked account or the end of an account applies at once.
"""
import hashlib
import hmac
import ipaddress
import re
import secrets
import threading
import time

from . import localtime
from .permissions import ADMINISTRATOR, MAIN, person

WAIT, LONGEST, REMEMBER = 30, 900, 900                 # seconds: the first wait, the longest one, and how long a wrong try counts
MAX_KEYS = 20000


def digest(token):
    return hashlib.sha256(token.encode("utf-8", "replace")).hexdigest()


def browser_of(agent):
    """A few words such as "Firefox on Windows" for the list of sessions."""
    agent = agent or ""
    name = next((n for key, n in (("Edg", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"), ("Chrome/", "Chrome"), ("Safari/", "Safari"), ("curl/", "curl"), ("Python", "Python")) if key in agent), "A browser")
    system = next((n for key, n in (("Windows", "Windows"), ("Android", "Android"), ("iPhone", "iPhone"), ("iPad", "iPad"), ("Mac OS", "macOS"), ("Linux", "Linux")) if key in agent), "")
    return name + (" on " + system if system else "")


def client(peer, forwarded, proxies):
    """The address of the visitor. What a proxy says counts only if the proxy is trusted; the first address from the right that is not a trusted one is the visitor."""
    plain = lambda a: getattr(a, "ipv4_mapped", None) or a                 # ::ffff:10.0.0.5 is 10.0.0.5
    try:
        nets, address = [ipaddress.ip_network(p) for p in proxies], plain(ipaddress.ip_address(peer.split("%")[0]))
        for text in reversed([x.strip() for x in (forwarded or "").split(",") if x.strip()][-20:]):
            if not any(address in n for n in nets):
                break
            address = plain(ipaddress.ip_address(re.sub(r"^\[(.*)\](?::\d+)?$|^(\d+\.\d+\.\d+\.\d+):\d+$", lambda m: m.group(1) or m.group(2), text)))
        return str(address)
    except ValueError:
        return peer


class SignIn:
    def __init__(self, app, password):
        self.app, self.password, self.lock = app, hashlib.sha256(password.encode()).digest(), threading.Lock()
        self.sessions, self.failures = {}, {}

    # --- throttle

    def _keys(self, address, name):
        """What a wrong try counts for, and after how many of them one has to wait. The main password is never held up by tries from elsewhere: it is the way in when all else fails."""
        tries = self.app.access.rules["tries"]
        return [((address, name), tries), ((address, None), tries * 4)] + ([((None, name), tries * 3)] if name != MAIN else [])

    def _wait(self, keys, now):
        """Seconds to wait, or None. Counted before the slow check, so that parallel guesses count too."""
        with self.lock:
            wait = 0
            for key, limit in keys:
                recent = [t for t in self.failures.get(key, []) if 0 <= now - t < REMEMBER]
                if len(recent) >= limit:
                    wait = max(wait, min(LONGEST, WAIT * 2 ** min(10, len(recent) - limit)) - (now - recent[-1]))
            if wait > 0:
                return int(wait) + 1
            if len(self.failures) > MAX_KEYS:
                self.failures = {k: v for k, v in self.failures.items() if v and now - v[-1] < REMEMBER}
            for key, _ in keys:
                self.failures[key] = [t for t in self.failures.get(key, []) if 0 <= now - t < REMEMBER][-60:] + [now]

    def _forgive(self, keys):
        with self.lock:
            for key, _ in keys:
                if None not in key:
                    self.failures.pop(key, None)
                elif self.failures.get(key):
                    self.failures[key].pop()                                 # only this try: the others may have been somebody else

    # --- signing in

    def login(self, password, address, name="", browser=""):
        """A session token, None if it is refused, or the seconds to wait after too many tries. No name: the main password."""
        now, name = time.time(), name.strip()
        key = MAIN if name.lower() in ("", MAIN) else name.lower()[:200]
        keys, log = self._keys(address, key), self.app.log
        wait = self._wait(keys, now)
        if wait:
            log.add("refused", "Too many wrong tries", key if key == MAIN or self.app.accounts.all.get(key) else "", address=address, now=now)
            return wait
        got, why = self._check(key, name, password, now)
        if not got:
            log.add("refused", why, key if key == MAIN or self.app.accounts.all.get(key) else "", address=address, now=now)
            return None
        self._forgive(keys)
        return self.begin(got, address, browser, now)

    def _check(self, key, name, password, now):
        """({"name", "how"} or None, why not)."""
        if key == MAIN:
            return ({"name": MAIN, "how": "main"}, "") if hmac.compare_digest(hashlib.sha256(password.encode("utf-8", "replace")).digest(), self.password) else (None, "Wrong password")
        known = self.app.accounts.all.get(key)
        a = self.app.accounts.check(name, password)
        if not a:
            return None, "Wrong password" if known else "Unknown name"
        why = self.closed(a, now)
        return (None, why) if why else ({"name": a["name"], "how": "own"}, "")

    def confirm(self, address, name, password):
        """Somebody who is signed in enters their password once more. Returns what is wrong, or nothing. It counts like signing in."""
        now, keys = time.time(), self._keys(address, name.lower())
        wait = self._wait(keys, now)
        if wait:
            return "too many attempts; try again in %d seconds" % wait
        if not isinstance(password, str) or not self.app.accounts.check(name, password):
            return "the present password is wrong"
        self._forgive(keys)
        return ""

    def closed(self, account, now):
        """Why an own account cannot be used, or nothing."""
        if account.get("blocked"):
            return "The account is blocked"
        if account.get("until") and localtime.parts(now).date().isoformat() > account["until"]:
            return "The account has ended"
        return "" if self.app.access.known(account["role"]) else "The role of the account no longer exists"

    def begin(self, got, address, browser, now):
        token = secrets.token_urlsafe(32)
        with self.lock:
            self.sessions = {k: s for k, s in self.sessions.items() if self._alive(s, now)}
            self.sessions[digest(token)] = dict(got, began=now, seen=now, address=address, browser=browser)
        self.app.log.add("signin", "Signed in", got["name"], got["how"], address, browser, now)
        return token

    # --- sessions

    def _alive(self, s, now):
        rules = self.app.access.rules
        return now - s["seen"] < rules["idle_hours"] * 3600 and not (rules["max_hours"] and now - s["began"] >= rules["max_hours"] * 3600)

    def _person(self, s, now):
        if s["how"] == "main":
            return person(MAIN, ADMINISTRATOR, how="main")
        if s["how"] == "own":
            a = self.app.accounts.all.get(s["name"].lower())
            return None if not a or self.closed(a, now) else person(a["name"], a["role"], self.app.access.roles, a.get("sites"), how="own", must="password" if a.get("change") else "")
        return None

    def who(self, token, touch=True):
        """The person of a session as permissions.person() describes one, or None."""
        now, key = time.time(), digest(token)
        with self.lock:
            s = self.sessions.get(key)
            p = s and self._alive(s, now) and self._person(s, now)
            if not p:
                self.sessions.pop(key, None)
                return None
            if touch:
                s["seen"] = now
            return dict(p, session=key[:16])

    def list(self, name=None, own=""):
        """The open sessions, the latest first. name: only of this person. own: the session that asks."""
        now = time.time()
        with self.lock:
            rows = [(k, s, self._person(s, now)) for k, s in self.sessions.items() if self._alive(s, now)]
        return [{"id": k[:16], "name": s["name"], "how": s["how"], "role_text": p["role_text"], "began": s["began"], "seen": s["seen"], "address": s["address"], "browser": s["browser"], "own": k[:16] == own}
                for k, s, p in sorted(rows, key=lambda r: -r[1]["seen"]) if p and (name is None or s["name"].lower() == name.lower())]

    def end(self, key, name=None):
        """End the session with this number; name: only if it belongs to this person. Returns the name of whom it was, or None."""
        with self.lock:
            full = next((k for k, s in self.sessions.items() if k[:16] == key and (name is None or s["name"].lower() == name.lower())), None)
            return self.sessions.pop(full)["name"] if full else None

    def end_all(self, name, keep=""):
        """End what somebody with an account has open, except for the session `keep`."""
        with self.lock:
            self.sessions = {k: s for k, s in self.sessions.items() if s["how"] == "main" or s["name"].lower() != name.lower() or k[:16] == keep}

    def logout(self, token):
        with self.lock:
            return self.sessions.pop(digest(token), None)
