"""Who may do what in the browser interface. The server checks every request here; hiding a button is never the protection.

The password that netmedic is started with is the administrator, as before. An administrator can add named accounts;
as long as there are none, signing in works exactly as in earlier versions.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import threading

from .core import UserError
from .settings import write_json

STANDARD, TECHNICIAN, ADMINISTRATOR = "standard", "technician", "administrator"
ROLES = [(STANDARD, "Standard user", "Guided tests, saved services, the monitoring page and simple reports. Sees only their own runs and no internal addresses."),
         (TECHNICIAN, "Technician", "Everything above, plus all tools, captures, files, snapshots, known good baselines, incidents, devices, everybody's runs and technician reports."),
         (ADMINISTRATOR, "Administrator", "Everything above, plus settings, monitoring, alerts, locations, backups, saved services and accounts.")]
RANK = {r[0]: n for n, r in enumerate(ROLES)}
NEEDS = {"solve": STANDARD, "read": STANDARD, "tools": TECHNICIAN, "files": TECHNICIAN, "favorites": TECHNICIAN, "all runs": TECHNICIAN, "technical details": TECHNICIAN, "baselines": TECHNICIAN, "incidents": TECHNICIAN, "devices": TECHNICIAN, "sites": ADMINISTRATOR, "backup": ADMINISTRATOR, "setup": ADMINISTRATOR, "system": TECHNICIAN,
         "settings": ADMINISTRATOR, "services": ADMINISTRATOR, "accounts": ADMINISTRATOR, "history": ADMINISTRATOR, "monitoring": ADMINISTRATOR, "alerts": ADMINISTRATOR}
ROUNDS = 600000
MAX_ACCOUNTS = 100
MAIN = "administrator"                                 # the name of whoever uses the main password
_NAME = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._@ -]{0,38}[A-Za-z0-9])?$")


def allowed(role, what):
    return RANK.get(role, -1) >= RANK[NEEDS[what]]


def _hash(password, salt, rounds):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8", "replace"), bytes.fromhex(salt), rounds).hex()


def usable(a):
    """Is this a password hash that check() can work with?"""
    return bool(isinstance(a.get("hash"), str) and re.match(r"^[0-9a-f]{64}$", a["hash"]) and isinstance(a.get("salt"), str) and re.match(r"^[0-9a-f]{32}$", a["salt"]) and not isinstance(a.get("rounds"), bool) and isinstance(a.get("rounds"), int) and 100000 <= a["rounds"] <= 10000000)


class Accounts:
    """Named accounts in accounts.json: a salted, slow hash of each password, never the password."""

    def __init__(self, folder):
        self.path, self.busy, self.lock = os.path.join(folder, "accounts.json"), threading.BoundedSemaphore(2), threading.Lock()
        self.all, self.damaged = {}, False
        try:
            with open(self.path, encoding="utf-8") as f:
                for a in json.load(f):
                    if _NAME.match(a["name"]) and a["role"] in RANK and re.match(r"^[0-9a-f]{64}$", a["hash"]) and re.match(r"^[0-9a-f]{32}$", a["salt"]) and 100000 <= int(a["rounds"]) <= 10000000:
                        self.all[a["name"].lower()] = {k: a[k] for k in ("name", "role", "hash", "salt", "rounds")}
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
        return [{"name": a["name"], "role": a["role"]} for a in sorted(self.all.values(), key=lambda a: a["name"].lower())]

    def save(self, name, role, password=None):
        """Add an account, or change its role or password."""
        if not isinstance(name, str) or not _NAME.match(name) or name.lower() == MAIN:
            raise UserError("a name has 1 to 40 letters, digits, spaces, dots, dashes or @, and cannot be \"%s\"" % MAIN)
        if role not in RANK:
            raise UserError("choose a role")
        if password in (None, "") and name.lower() not in self.all:
            raise UserError("a new account needs a password")
        if password not in (None, "") and (not isinstance(password, str) or not 10 <= len(password) <= 200):
            raise UserError("the password must have at least 10 characters")
        with self.lock:
            old = self.all.get(name.lower())
            if not old and len(self.all) >= MAX_ACCOUNTS:
                raise UserError("there are already %d accounts" % MAX_ACCOUNTS)
            a = dict(old or {}, name=old["name"] if old else name, role=role)
            if password:
                a.update(salt=secrets.token_hex(16), rounds=ROUNDS)
                a["hash"] = _hash(password, a["salt"], ROUNDS)
            new = dict(self.all)
            new[name.lower()] = a
            write_json(self.path, list(new.values()))
            self.all, self.damaged = new, False

    def replace(self, wanted):
        """The accounts of a backup instead of the present ones. Without its password in the backup, an account keeps the present one; if it has none, it is left out. Returns the names of those that changed."""
        with self.lock:
            new = {}
            for k, a in wanted.items():
                if usable(a):
                    new[k] = a
                elif k in self.all:
                    new[k] = dict(self.all[k], role=a["role"])
            write_json(self.path, list(new.values()))
            changed = [a["name"] for k, a in self.all.items() if new.get(k) != a] + [a["name"] for k, a in new.items() if k not in self.all]
            self.all, self.damaged = new, False
            return changed

    def delete(self, name):
        with self.lock:
            if name.lower() not in self.all:
                raise UserError("that account does not exist")
            new = {k: a for k, a in self.all.items() if k != name.lower()}
            write_json(self.path, list(new.values()))
            self.all = new
