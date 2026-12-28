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

from . import directory, journal, localtime, sso, totp
from .core import UserError
from .permissions import ADMINISTRATOR, MAIN, person

WAIT, LONGEST, REMEMBER = 30, 900, 900                 # seconds: the first wait, the longest one, and how long a wrong try counts
MAX_KEYS, MAX_TICKETS = 20000, 2000
TICKET, GUESSES, SETUP = 300, 5, 900                   # seconds for the second step and wrong numbers for it; seconds to connect an app


def digest(token):
    return hashlib.sha256(token.encode("utf-8", "replace")).hexdigest()


def browser_of(agent):
    """A few words such as "Firefox on Windows" for the list of sessions."""
    agent = agent or ""
    name = next((n for key, n in (("Edg", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"), ("Chrome/", "Chrome"), ("Safari/", "Safari"), ("curl/", "curl"), ("Python", "Python")) if key in agent), "A browser")
    system = next((n for key, n in (("Windows", "Windows"), ("Android", "Android"), ("iPhone", "iPhone"), ("iPad", "iPad"), ("Mac OS", "macOS"), ("Linux", "Linux")) if key in agent), "")
    return name + (" on " + system if system else "")


def trusted(peer, proxies):
    """Is this the address of a proxy that an administrator trusts?"""
    try:
        address = ipaddress.ip_address(peer.split("%")[0])
        address = getattr(address, "ipv4_mapped", None) or address
        return any(address in ipaddress.ip_network(p) for p in proxies)
    except ValueError:
        return False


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
        self.sessions, self.failures, self.busy, self.tried = {}, {}, False, 0.0
        self.tickets, self.setups = {}, {}                 # who has entered the right password, and who is connecting an app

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
        """A session token, None if it is refused, the seconds to wait after too many tries, or {"ticket"} if a second step is needed. No name: the main password."""
        now, name = time.time(), name.strip()
        key = MAIN if name.lower() in ("", MAIN) else name.lower()[:200]
        keys, log = self._keys(address, key), self.app.log
        wait = self._wait(keys, now)
        if wait:
            log.add("refused", "Too many wrong tries", key if key == MAIN or self.app.accounts.all.get(key) else "", address=address, now=now)
            return wait
        got, why, known = self._check(key, name, password, now)
        if got and got["how"] != "main" and self.app.access.is_blocked(got["name"]):
            got, why, known = None, "The name is blocked", got["name"]
        if not got:
            log.add("refused", why, known, address=address, now=now)
            return None
        self._forgive(keys)
        if got["how"] == "own" and "second" in self.app.accounts.all.get(key, {}):
            ticket = secrets.token_urlsafe(32)
            with self.lock:
                self.tickets = dict([(k, t) for k, t in self.tickets.items() if 0 <= now - t["began"] < TICKET][-MAX_TICKETS:])
                self.tickets[digest(ticket)] = {"got": got, "began": now, "wrong": 0}
            return {"ticket": ticket}
        return self.begin(got, address, browser, now)

    def second(self, ticket, typed, address, browser=""):
        """The second step: a session token, None if the number is wrong, the seconds to wait, or False if one has to begin with the password again."""
        now, key = time.time(), digest(ticket if isinstance(ticket, str) else "")
        with self.lock:
            t = self.tickets.get(key)
            if not t or not 0 <= now - t["began"] < TICKET:
                self.tickets.pop(key, None)
                return False
        name, log = t["got"]["name"], self.app.log
        keys = self._keys(address, "second step of " + name.lower())
        wait = self._wait(keys, now)
        if wait:
            log.add("refused", "Too many wrong tries at the second step", name, "own", address, now=now)
            return wait
        how = self.app.accounts.check_second(name, typed, now)
        a = self.app.accounts.all.get(name.lower())
        why = "The account no longer exists" if not a else self.closed(a, now) or ("" if how else "Wrong number at the second step")          # it may have been blocked in the meantime
        with self.lock:
            t["wrong"] += not how
            if how or t["wrong"] >= GUESSES or not a:
                if not self.tickets.pop(key, None):
                    return False                           # the same step at the same time, twice
        if why:
            log.add("refused", why, name, "own", address, now=now)
            return None
        self._forgive(keys)
        if how == "code":
            left = len(a["second"]["codes"]) if "second" in a else 0
            log.add("account", "Used a recovery code", name, "own", address, "%d left" % left, now)
        return self.begin(t["got"], address, browser, now)

    # --- single sign-on

    def answer(self, kept, query, address, browser=""):
        """The browser comes back from the provider: a session token, the seconds to wait, or sso.Refused with what the person may read."""
        now, c, log = time.time(), self.app.access.sso, self.app.log
        keys = [((address, "single sign-on"), self.app.access.rules["tries"]), ((address, None), self.app.access.rules["tries"] * 4)]          # not for a name: nobody can hold up the others
        if not c["on"]:
            raise sso.Refused("Single sign-on is not turned on", public="Single sign-on is not turned on.")
        wait = self._wait(keys, now)
        if wait:
            return wait
        try:
            got = sso.finish(c, kept, query, now)
            if self.app.access.is_blocked(got["name"]):
                raise sso.Refused("The name is blocked", got["name"], public="Your sign-in worked, but NetMedic has no role for you. Ask your administrator.")
        except sso.Refused as e:
            log.add("refused", str(e), e.name, "sso", address, e.detail, now)
            raise
        except UserError as e:
            journal.note("sso", "Nobody can sign in with single sign-on: %s" % e)
            log.add("refused", "Single sign-on cannot be used: %s" % e, "", "sso", address, now=now)
            raise sso.Refused(str(e))
        self._forgive(keys)
        return self.begin(got, address, browser, now)

    # --- setting up the second step

    def second_needed(self, account):
        """Do the rules demand a second step that this account does not have yet?"""
        rule = self.app.access.rules["second"]
        return "second" not in account and (rule == "everybody" or rule == "administrators" and account["role"] == ADMINISTRATOR)

    def connect(self, name):
        """Begin: a new secret for the app. It counts only after a number from the app was entered."""
        now, secret = time.time(), totp.new_secret()
        with self.lock:
            self.setups = {k: s for k, s in self.setups.items() if 0 <= now - s[1] < SETUP}
            self.setups[name.lower()] = (secret, now)
        return secret

    def connected(self, name, typed):
        """The number from the app: turns the second step on, and returns the recovery codes."""
        now = time.time()
        with self.lock:
            secret, began = self.setups.get(name.lower(), ("", 0))
        if not 0 <= now - began < SETUP:
            raise UserError("that took too long; begin again")
        step = totp.fitting_step(secret, typed, now)
        if not step:
            raise UserError("that number is not right. If it stays wrong, compare the clock of the phone with the one of the server: it is %s there" % localtime.parts(now).strftime("%H:%M:%S"))
        codes = self.app.accounts.set_second(name, secret, step)
        with self.lock:
            self.setups.pop(name.lower(), None)
        return codes

    def _check(self, key, name, password, now):
        """({"name", "how"...} or None, why not, the name if there is somebody with it)."""
        if key == MAIN:
            return ({"name": MAIN, "how": "main"}, "", MAIN) if hmac.compare_digest(hashlib.sha256(password.encode("utf-8", "replace")).digest(), self.password) else (None, "Wrong password", MAIN)
        known, c = self.app.accounts.all.get(key), self.app.access.directory
        if not known and c["on"]:                          # an own account comes first; its password is never sent to the directory
            try:
                return directory.Directory(c).check(name, password, now), "", ""
            except directory.Refused as e:
                return None, str(e), e.name
            except UserError as e:
                journal.note("directory", "Nobody can sign in with the directory: %s" % e)
                return None, "The directory cannot be used: %s" % e, ""
        a = self.app.accounts.check(name, password)
        if not a:
            return None, "Wrong password" if known else "Unknown name", known["name"] if known else ""
        why = self.closed(a, now)
        return (None, why, a["name"]) if why else ({"name": a["name"], "how": "own"}, "", a["name"])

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
        if s["how"] == "sso" and now - s["began"] >= self.app.access.sso["hours"] * 3600:
            return False                                   # the provider is not asked again before, so this is how long somebody who has left could stay
        return now - s["seen"] < rules["idle_hours"] * 3600 and not (rules["max_hours"] and now - s["began"] >= rules["max_hours"] * 3600)

    def _person(self, s, now):
        if s["how"] == "main":
            return person(MAIN, ADMINISTRATOR, how="main")
        if s["how"] == "own":
            a = self.app.accounts.all.get(s["name"].lower())
            return None if not a or self.closed(a, now) or self.app.access.is_blocked(a["name"]) else person(a["name"], a["role"], self.app.access.roles, a.get("sites"), how="own", must="password" if a.get("change") else "second" if self.second_needed(a) else "")
        if s["how"] == "directory":
            c = self.app.access.directory
            if not c["on"] or self.app.access.is_blocked(s["name"]) or now - s["checked"] > (c["recheck"] + c["grace"]) * 60 + 120:
                return None
            return person(s["name"], s["role"], self.app.access.roles, s["sites"], how="directory", label=s["label"])
        if s["how"] == "sso":                              # which role the groups give is looked up each time, so that a change applies at once
            c = self.app.access.sso
            g = sso.match(c, s["groups"]) if c["on"] and (c["issuer"], c["claim"]) == (s["issuer"], s["claim"]) and not self.app.access.is_blocked(s["name"]) else None
            return g and person(s["name"], g["role"], self.app.access.roles, g.get("sites"), how="sso", label=s["label"])
        return None

    # --- is everybody from the directory still allowed in?

    def look_again(self, _, now):
        """Called every few seconds: ask the directory about those who were not checked for a while, in a thread of its own."""
        c = self.app.access.directory
        with self.lock:
            due = [s for s in self.sessions.values() if s["how"] == "directory" and now - s["checked"] >= c["recheck"] * 60]
            if not c["on"] or not due or self.busy or 0 <= now - self.tried < 60:
                return
            self.busy, self.tried = True, now
        threading.Thread(target=self._look_again, args=(c, now), daemon=True).start()

    def look_again_soon(self):
        """The settings have changed: check everybody as soon as possible."""
        with self.lock:
            self.tried = 0.0
            for s in self.sessions.values():
                if s["how"] == "directory":
                    s["checked"] = min(s["checked"], time.time() - self.app.access.directory["recheck"] * 60)

    def _look_again(self, c, now):
        try:
            with self.lock:
                people = {s["dn"]: s["name"] for s in self.sessions.values() if s["how"] == "directory" and now - s["checked"] >= c["recheck"] * 60}
            look = directory.Directory(c)
            with look.reader() as d:
                for dn, name in people.items():
                    try:
                        got, why = look.again(d, dn, name.split("@")[0], now), ""
                    except directory.Refused as e:
                        got, why = None, str(e)
                    with self.lock:
                        for k, s in list(self.sessions.items()):
                            if s.get("dn") == dn and got:
                                s.update({f: got[f] for f in ("role", "sites", "group", "checked", "label")})
                            elif s.get("dn") == dn:
                                del self.sessions[k]
                    if not got:
                        self.app.log.add("ended", "The directory no longer lets this person in", name, "directory", detail=why, now=now)
        except UserError as e:
            journal.note("directory", "The directory cannot be asked whether people may still use NetMedic: %s. They stay signed in for up to %d minutes." % (str(e).rstrip("."), c["grace"]), "warning")
        except Exception:
            journal.trouble("directory")
        finally:
            with self.lock:
                self.busy = False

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
