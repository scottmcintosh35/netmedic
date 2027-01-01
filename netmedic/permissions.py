"""Who may do what in the browser interface. The server checks every request here; hiding a button is never the protection.

The password that netmedic is started with is the administrator, as before. An administrator can add named accounts;
as long as there are none, signing in works exactly as in earlier versions.
"""
import datetime
import hashlib
import hmac
import json
import os
import re
import secrets
import threading

from . import journal, totp
from .core import UserError
from .settings import write_json

STANDARD, TECHNICIAN, ADMINISTRATOR = "standard", "technician", "administrator"
ROLES = [(STANDARD, "Standard user", "Guided tests, saved services, the monitoring page and simple reports. Sees only their own runs and no internal addresses."),
         (TECHNICIAN, "Technician", "Everything above, plus all tools, captures, files, snapshots, known good baselines, incidents, devices, tickets, everybody's runs and technician reports."),
         (ADMINISTRATOR, "Administrator", "Everything above, plus settings, monitoring, alerts, locations, connections to other systems, backups, saved services and accounts.")]
RANK = {r[0]: n for n, r in enumerate(ROLES)}
NEEDS = {"solve": STANDARD, "read": STANDARD, "tools": TECHNICIAN, "files": TECHNICIAN, "favorites": TECHNICIAN, "all runs": TECHNICIAN, "technical details": TECHNICIAN, "baselines": TECHNICIAN, "incidents": TECHNICIAN, "devices": TECHNICIAN, "zabbix": TECHNICIAN, "tickets": TECHNICIAN, "people": TECHNICIAN, "netbox": ADMINISTRATOR, "glpi": ADMINISTRATOR, "connections": ADMINISTRATOR, "sites": ADMINISTRATOR, "backup": ADMINISTRATOR, "setup": ADMINISTRATOR, "system": TECHNICIAN,
         "settings": ADMINISTRATOR, "share dashboards": ADMINISTRATOR, "wallboards": ADMINISTRATOR, "map": ADMINISTRATOR, "status page": ADMINISTRATOR, "branding": ADMINISTRATOR, "services": ADMINISTRATOR, "accounts": ADMINISTRATOR, "history": ADMINISTRATOR, "monitoring": ADMINISTRATOR, "alerts": ADMINISTRATOR, "configurations": ADMINISTRATOR, "conversations": ADMINISTRATOR}
LABELS = {"solve": "Run guided tests", "read": "Read monitoring, incidents, calendar and reports, without addresses", "technical details": "See addresses and technical details", "all runs": "See everybody's runs",
          "tools": "Use all tools (Advanced mode)", "files": "Captures, files and snapshots", "favorites": "Change the shared favorites", "baselines": "Save and delete baselines",
          "incidents": "Acknowledge and solve incidents, write notes", "devices": "Manage the list of devices", "system": "See System Health", "configurations": "See copies of the configuration of firewalls and switches", "conversations": "See with which addresses each device was connected", "services": "Manage saved services", "zabbix": "Acknowledge problems in Zabbix", "tickets": "Create tickets in Zoho Desk and write notes to them", "netbox": "Approve changes in NetBox and import from it", "people": "See who uses a device, as GLPI says", "glpi": "Take over information about devices from GLPI", "connections": "Set up connections: Zabbix, NetBox, GLPI, Zoho Desk, SNMP", "monitoring": "Manage monitoring and maintenance of its data",
          "alerts": "Manage email, webhook and maintenance windows", "sites": "Manage locations", "settings": "Change the server settings", "share dashboards": "Share dashboards with others", "wallboards": "Set up wallboards and their screens", "map": "Edit the network map", "status page": "Publish the service status page and announcements", "branding": "Change the name, logo and color of these pages", "history": "Delete stored runs",
          "backup": "Backups", "setup": "Setup assistant", "accounts": "Accounts, roles, sign-in and the access log"}
RESERVED = {"accounts", "backup", "setup"}             # never part of an own role: each of them would let somebody make themselves an administrator
ALWAYS = {"solve", "read"}
EVERYWHERE = {"wallboards", "map", "status page", "branding", "sites", "netbox", "glpi", "connections", "settings", "alerts", "history", "configurations", "conversations"} | RESERVED                       # not for somebody who is limited to some locations
ELSEWHERE = {"read", "incidents", "technical details"}                                  # all that is left without this installation itself
IMPLIED = {"configurations": ("devices",), "conversations": ("devices",), "files": ("tools",), "favorites": ("tools",), "tools": ("technical details",), "devices": ("technical details",), "services": ("technical details",), "zabbix": ("technical details",), "tickets": ("technical details",), "netbox": ("devices",), "people": ("devices",), "glpi": ("devices", "people"), "connections": ("devices",), "monitoring": ("technical details",),
           "system": ("technical details",), "settings": ("technical details",), "wallboards": ("technical details",), "map": ("devices",), "alerts": ("technical details",), "sites": ("technical details",)}
ROUNDS = 600000
MAX_ACCOUNTS = 100
MAIN = "administrator"                                 # the name of whoever uses the main password
_NAME = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._@ -]{0,38}[A-Za-z0-9])?$")
_OWN = re.compile(r"^own-[0-9a-f]{8}$")                # the id of a role that an administrator made


class Names(dict):
    """{number: name} of the locations that somebody may see. only: their numbers as text for a query, or None for all of them."""
    only = None

    @classmethod
    def of(cls, names, who):
        sites = who.get("sites")
        out = cls(names if sites is None else {k: v for k, v in names.items() if k in sites})
        out.only = None if sites is None else ",".join(str(int(s)) for s in sites) or "-1"
        return out


def allowed(who, what):
    """who: a person, as person() describes one, or the id of a built-in role."""
    if isinstance(who, dict):
        can = who.get("can")
        return what in can if can is not None else allowed(who.get("role"), what)
    return RANK.get(who, -1) >= RANK[NEEDS[what]]


def complete(wanted):
    """The permissions of an own role: what was chosen, what it needs to make sense, and what everybody has."""
    out, more = set(ALWAYS), [w for w in wanted if w in NEEDS and w not in RESERVED]
    while more:
        w = more.pop()
        if w not in out:
            out.add(w)
            more += IMPLIED.get(w, ())
    return out


def person(name, role, own=None, sites=None, **more):
    """Who somebody is and what they may do, or None if the role does not exist. own: {id: own role}. sites: the numbers of the locations that they may see; None: all."""
    if role in RANK:
        can, text = {w for w in NEEDS if allowed(role, w)}, next(r[1] for r in ROLES if r[0] == role)
    elif own and role in own:
        can, text = complete(own[role]["can"]), own[role]["name"]
    else:
        return None
    if sites is not None:
        can -= EVERYWHERE
        if 0 not in sites:
            can &= ELSEWHERE
    return dict(more, name=name, role=role, role_text=text, can=can, sites=None if sites is None else sorted(set(sites)), here=sites is None or 0 in sites)


def _hash(password, salt, rounds):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8", "replace"), bytes.fromhex(salt), rounds).hex()


def good_password(password, name, shortest=10):
    if not isinstance(password, str) or not shortest <= len(password) <= 200:
        raise UserError("the password must have at least %d characters" % shortest)
    if len(name) > 3 and name.lower() in password.lower() and len(password) - len(name) < 6:
        raise UserError("the password is too similar to the name")


def usable(a):
    """Is this a password hash that check() can work with?"""
    return bool(isinstance(a.get("hash"), str) and re.match(r"^[0-9a-f]{64}$", a["hash"]) and isinstance(a.get("salt"), str) and re.match(r"^[0-9a-f]{32}$", a["salt"]) and not isinstance(a.get("rounds"), bool) and isinstance(a.get("rounds"), int) and 100000 <= a["rounds"] <= 10000000
                and ("second" not in a or totp.usable(a["second"])))          # an account with a damaged second step must not get in without one


DETAILS, KEPT = ("sites", "until", "blocked", "change"), ("hash", "salt", "rounds", "second")          # second: the second step, see totp.py


def details(a):
    """What else is stored about an account, checked: the locations that it is limited to, blocked, the last day, and that the password has to be changed."""
    out, sites, until = {}, a.get("sites"), a.get("until")
    if sites is not None:
        if not isinstance(sites, list) or not sites or len(sites) > 200 or any(isinstance(s, bool) or not isinstance(s, int) or s < 0 for s in sites):
            raise UserError("choose at least one location")
        out["sites"] = sorted(set(sites))
    if until:
        try:
            out["until"] = datetime.date(*map(int, re.match(r"^(\d{4})-(\d\d)-(\d\d)$", until).groups())).isoformat()
        except (AttributeError, TypeError, ValueError):
            raise UserError("the last day must be a date such as 2027-12-31")
    for k in ("blocked", "change"):
        if not isinstance(a.get(k, False), bool):
            raise UserError("bad request")
        if a.get(k):
            out[k] = True
    return out


def on_disk(a):
    """An account as it is stored. NetMedic 1.5 knows no blocked or limited accounts and no second step, and would let these people in with a password alone. The "+" makes it skip them: after a step back they cannot sign in."""
    return dict(a, role="+" + a["role"]) if any(a.get(k) for k in ("sites", "until", "blocked", "second")) else a


class Accounts:
    """Named accounts in accounts.json: a salted, slow hash of each password, never the password."""

    def __init__(self, folder):
        self.path, self.busy, self.lock = os.path.join(folder, "accounts.json"), threading.BoundedSemaphore(2), threading.Lock()
        self.all, self.damaged = {}, False
        try:
            with open(self.path, encoding="utf-8") as f:
                for a in json.load(f):
                    a = dict(a, role=re.sub(r"^\+", "", a["role"]))
                    if _NAME.match(a["name"]) and (a["role"] in RANK or _OWN.match(a["role"])) and usable(a):
                        self.all[a["name"].lower()] = dict({k: a[k] for k in ("name", "role") + KEPT if k in a}, **details(a))
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError):
            self.damaged = True                        # nobody but the main password gets in

    def role(self, name):
        a = self.all.get(name.lower())
        return a and a["role"]

    def check(self, name, password):
        """The account, or None. An unknown name takes as long as a wrong password."""
        a = self.all.get(name.lower())
        with self.busy:
            got = _hash(password[:1000], a["salt"] if a else "00" * 16, a["rounds"] if a else ROUNDS)
        return a if hmac.compare_digest(got, a["hash"] if a else "0" * 64) and a else None

    def list(self):
        return [dict({"name": a["name"], "role": a["role"], "second": "second" in a}, **details(a)) for a in sorted(self.all.values(), key=lambda a: a["name"].lower())]

    def save(self, name, role, password=None, more=None, known=RANK.__contains__, shortest=10):
        """Add an account, or change it. more: what details() reads; None keeps it as it is. known: does this role exist?"""
        if not isinstance(name, str) or not _NAME.match(name) or name.lower() == MAIN:
            raise UserError("a name has 1 to 40 letters, digits, spaces, dots, dashes or @, and cannot be \"%s\"" % MAIN)
        if not isinstance(role, str) or not known(role):
            raise UserError("choose a role")
        extra = None if more is None else details(more)
        if password in (None, "") and name.lower() not in self.all:
            raise UserError("a new account needs a password")
        if password not in (None, ""):
            good_password(password, name, shortest)
        with self.lock:
            old = self.all.get(name.lower())
            if not old and len(self.all) >= MAX_ACCOUNTS:
                raise UserError("there are already %d accounts" % MAX_ACCOUNTS)
            a = dict({k: v for k, v in (old or {}).items() if extra is None or k not in DETAILS}, name=old["name"] if old else name, role=role, **(extra or {}))
            if password:
                a.update(salt=secrets.token_hex(16), rounds=ROUNDS)
                a["hash"] = _hash(password, a["salt"], ROUNDS)
            new = dict(self.all)
            new[name.lower()] = a
            write_json(self.path, [on_disk(a) for a in new.values()])
            self.all, self.damaged = new, False

    # --- the second step

    def _second(self, key, second):
        """Store the second step of an account, or take it away. The caller holds the lock."""
        a = {k: v for k, v in self.all[key].items() if k != "second"}
        new = dict(self.all, **{key: dict(a, second=second) if second else a})
        write_json(self.path, [on_disk(a) for a in new.values()])
        self.all = new

    def set_second(self, name, secret=None, step=0):
        """Turn the second step on, or off without a secret. Returns the recovery codes."""
        plain, hashes = totp.new_codes()
        with self.lock:
            if name.lower() not in self.all:
                raise UserError("that account does not exist")
            self._second(name.lower(), {"secret": secret, "last": step, "codes": hashes} if secret else None)
        return plain if secret else []

    def new_codes(self, name):
        """New recovery codes; the old ones no longer work."""
        plain, hashes = totp.new_codes()
        with self.lock:
            a = self.all.get(name.lower())
            if not a or "second" not in a:
                raise UserError("the second step is not turned on")
            self._second(name.lower(), dict(a["second"], codes=hashes))
        return plain

    def check_second(self, name, typed, now):
        """"app", "code" for a recovery code, or nothing. Whatever was right is used up."""
        with self.lock:
            a = self.all.get(name.lower())
            s = a and a.get("second")
            if not s or not isinstance(typed, str) or len(typed) > 40:
                return ""
            step, hashed = totp.fitting_step(s["secret"], typed, now, s["last"]), totp.stored(typed)
            if step:
                how, s = "app", dict(s, last=step)
            elif any([hmac.compare_digest(hashed, c) for c in s["codes"]]):
                how, s = "code", dict(s, codes=[c for c in s["codes"] if c != hashed])
            else:
                return ""
            try:
                self._second(name.lower(), s)
            except UserError as e:                         # a full disk must not keep people out; until the next start it is remembered here
                self.all = dict(self.all, **{name.lower(): dict(a, second=s)})
                journal.note("access", "accounts.json cannot be written: %s" % e)
            return how

    def replace(self, wanted, older=False):
        """The accounts of a backup instead of the present ones. Without its password in the backup, an account keeps the present one; if it has none, it is left out. older: the backup is from a version that did not know
        limits; those that an account has now stay, so that a restore opens nothing. Returns the names of those that changed."""
        with self.lock:
            new = {}
            for k, a in wanted.items():
                have = self.all.get(k, {})
                if usable(a) or have:
                    new[k] = dict({f: v for f, v in have.items() if f in KEPT and not usable(a) or f in DETAILS and older}, **a)
            write_json(self.path, [on_disk(a) for a in new.values()])
            changed = [a["name"] for k, a in self.all.items() if new.get(k) != a] + [a["name"] for k, a in new.items() if k not in self.all]
            self.all, self.damaged = new, False
            return changed

    def delete(self, name):
        with self.lock:
            if name.lower() not in self.all:
                raise UserError("that account does not exist")
            new = {k: a for k, a in self.all.items() if k != name.lower()}
            write_json(self.path, [on_disk(a) for a in new.values()])
            self.all = new
