"""How people get in: own roles, blocked people, and the rules for passwords and sessions, in access.json.

Everything here is optional. Without the file, signing in works as in the versions before. If the file is damaged, nobody
gets more than before: own roles and directories do not work, and the main password still does.
"""
import ipaddress
import json
import os
import re
import secrets
import threading

from . import directory, journal, permissions, sso
from .core import UserError
from .settings import write_json

MAX_ROLES, MAX_BLOCKED = 30, 500
SECOND = [("nobody", "Nobody has to; everybody may"), ("administrators", "Administrators have to"), ("everybody", "Everybody with an account of NetMedic has to")]
# key: (default, lowest, highest)
NUMBERS = {"idle_hours": (12, 1, 168), "max_hours": (0, 0, 720), "tries": (5, 3, 20), "password_min": (10, 10, 64), "log_days": (365, 30, 3650)}
RULES = dict({k: v[0] for k, v in NUMBERS.items()}, second="nobody", proxies=[])
# what a backup leaves out, and the settings that have to be the same for the secret that is used now to fit
SECRETS = {"directory": ("password", ("kind", "servers", "security", "user"), directory.EMPTY), "sso": ("secret", ("issuer", "client"), sso.EMPTY)}


def _line(data, key, limit, what, empty=True):
    v = data.get(key, "")
    if not isinstance(v, str) or len(v) > limit or re.search(r"[\x00-\x1f\x7f]", v):
        raise UserError("%s must be one line with up to %d characters" % (what, limit))
    if not v.strip() and not empty:
        raise UserError("%s is missing" % what)
    return v.strip()


# Permissions that 1.7.1 does not know. It would call the whole file damaged, so they are stored next to the roles, where it does not look.
NEWER = {"people", "glpi", "share dashboards", "wallboards", "map", "status page", "branding"}


def clean_role(data):
    if not isinstance(data, dict) or set(data) - {"id", "name", "text", "can"}:
        raise UserError("bad request")
    can = data.get("can")
    if not isinstance(can, list) or any(c not in permissions.NEEDS for c in can):
        raise UserError("choose what the role may do")
    if permissions.RESERVED & set(can):
        raise UserError("only the role Administrator may manage accounts, backups and the setup")
    name = _line(data, "name", 40, "the name of the role", False)
    if name.lower() in [r[1].lower() for r in permissions.ROLES] + [r[0] for r in permissions.ROLES]:
        raise UserError("there is a role with this name already")
    return {"name": name, "text": _line(data, "text", 200, "the description"), "can": [c for c in permissions.NEEDS if c in can]}


def clean_rules(data, old):
    if not isinstance(data, dict) or set(data) - set(RULES):
        raise UserError("bad request")
    out = dict(old)
    for k, (_, low, high) in NUMBERS.items():
        v = data.get(k, old[k])
        if isinstance(v, bool) or not isinstance(v, int) or not low <= v <= high:
            raise UserError("%s must be a number from %d to %d" % (k, low, high))
        out[k] = v
    if out["max_hours"] and out["max_hours"] < out["idle_hours"]:
        raise UserError("the longest time of a session cannot be shorter than the time without use")
    out["second"] = data.get("second", old["second"])
    if out["second"] not in [s[0] for s in SECOND]:
        raise UserError("bad choice for the second step")
    proxies = data.get("proxies", old["proxies"])
    if not isinstance(proxies, list) or len(proxies) > 20 or any(not isinstance(p, str) for p in proxies):
        raise UserError("bad request")
    try:
        out["proxies"] = [str(ipaddress.ip_network(p.strip())) for p in proxies if p.strip()]
    except ValueError:
        raise UserError("a trusted proxy is an address or a network, such as 10.0.0.5 or 172.18.0.0/16")
    if any(ipaddress.ip_network(p).prefixlen == 0 for p in out["proxies"]):
        raise UserError("not every address can be a trusted proxy: anybody could then pretend to come from somewhere else")
    return out


class Access:
    def __init__(self, folder):
        self.path, self.lock, self.damaged = os.path.join(folder, "access.json"), threading.Lock(), False
        self.roles, self.rules, self.blocked, self.directory, self.sso = {}, dict(RULES), [], dict(directory.EMPTY), dict(sso.EMPTY)
        self.load()

    def load(self):
        self.damaged = False
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            self.take(d)
        except FileNotFoundError:
            self.take({})
        except (OSError, ValueError, KeyError, TypeError, AttributeError, UserError):
            self.take({})
            self.damaged = True
            journal.note("access", "access.json is damaged: own roles and other ways to sign in do not work until the settings are saved again. The main password and the accounts work.")

    def take(self, d):
        """Use this content of the file; everything in it is checked first."""
        for k, v in self.parse(d).items():
            setattr(self, k, v)

    @staticmethod
    def parse(d):
        """The content of the file, checked: {attribute: value}. Whatever is wrong with it raises an error."""
        if not isinstance(d, dict):
            raise ValueError
        roles = {}
        for r in d.get("roles", []):
            if not permissions._OWN.match(r["id"]):
                raise ValueError
            more = d.get("more", {}).get(r["id"], [])
            if not isinstance(more, list) or not isinstance(r.get("can"), list):
                raise ValueError
            roles[r["id"]] = clean_role(dict({k: v for k, v in r.items() if k != "id"}, can=r["can"] + more))
        rules = clean_rules(d.get("rules", {}), RULES)
        blocked = d.get("blocked", [])
        if not isinstance(blocked, list) or any(not isinstance(b, str) for b in blocked):
            raise ValueError
        known = lambda r: r in permissions.RANK or r in roles
        people, single = directory.clean(d.get("directory", {}), directory.EMPTY, known), sso.clean(d.get("sso", {}), sso.EMPTY, known)
        return {"roles": roles, "rules": rules, "blocked": blocked[:MAX_BLOCKED], "directory": people, "sso": single}

    def dump(self):
        out = {"roles": [dict(r, id=i, can=[c for c in r["can"] if c not in NEWER]) for i, r in self.roles.items()], "more": {i: [c for c in r["can"] if c in NEWER] for i, r in self.roles.items() if NEWER & set(r["can"])}, "rules": {k: v for k, v in self.rules.items() if v != RULES[k]}, "blocked": self.blocked,
               "directory": {k: v for k, v in self.directory.items() if v != directory.EMPTY[k]}, "sso": {k: v for k, v in self.sso.items() if v != sso.EMPTY[k]}}
        return {k: v for k, v in out.items() if v}

    # --- backups

    def for_backup(self, private):
        """What a backup holds: without private, no secrets, and a note that there was one."""
        out = self.dump()
        for part, (secret, _, _) in SECRETS.items():
            if not private and secret in out.get(part, {}):
                out[part] = dict({k: v for k, v in out[part].items() if k != secret}, left_out=True)
        return out

    def fitting(self, saved):
        """(content, what is turned off): the content of a backup as it can be used here. A secret that it lacks is taken from the present settings if it is for the same server and account."""
        if not isinstance(saved, dict):
            raise ValueError
        content, missing = dict(saved), []
        for part, (secret, same, empty) in SECRETS.items():
            if not isinstance(content.get(part), dict):
                continue
            c, mine = dict(empty, **content[part]), getattr(self, part)
            if c.pop("left_out", False):
                c[secret] = mine[secret] if all(c[k] == mine[k] for k in same) else ""
                if c["on"] and not c[secret]:
                    c["on"] = False
                    missing.append(part)
            content[part] = c
        return content, missing

    def replace(self, saved):
        """The content of a backup instead of the present one."""
        with self.lock:
            self._change(**self.parse(self.fitting(saved)[0]))

    def _store(self):
        write_json(self.path, self.dump())
        self.damaged = False

    def _change(self, **new):
        """Change something and save it; if that fails, everything stays as it was."""
        old = {k: getattr(self, k) for k in new}
        for k, v in new.items():
            setattr(self, k, v)
        try:
            self._store()
        except UserError:
            for k, v in old.items():
                setattr(self, k, v)
            raise

    # --- roles

    def known(self, role):
        return role in permissions.RANK or role in self.roles

    def label(self, role):
        return next((r[1] for r in permissions.ROLES if r[0] == role), None) or self.roles.get(role, {}).get("name") or "A role that no longer exists"

    def describe_roles(self):
        return [{"id": i, "label": label, "help": text, "own": False, "can": [w for w in permissions.NEEDS if permissions.allowed(i, w)]} for i, label, text in permissions.ROLES] + \
               [{"id": i, "label": r["name"], "help": r["text"], "own": True, "can": [w for w in permissions.NEEDS if w in permissions.complete(r["can"])], "chosen": r["can"]}
                for i, r in sorted(self.roles.items(), key=lambda x: x[1]["name"].lower())]

    def save_role(self, data):
        with self.lock:
            key, new = data.get("id") if isinstance(data, dict) else None, clean_role(data)
            if key is not None and key not in self.roles:
                raise UserError("that role does not exist")
            if any(r["name"].lower() == new["name"].lower() and i != key for i, r in self.roles.items()):
                raise UserError("there is a role with this name already")
            if key is None and len(self.roles) >= MAX_ROLES:
                raise UserError("there are already %d roles" % MAX_ROLES)
            key = key or "own-" + secrets.token_hex(4)
            self._change(roles=dict(self.roles, **{key: new}))
            return key

    def delete_role(self, key, users):
        """users: the names of everything that still has the role."""
        with self.lock:
            if key not in self.roles:
                raise UserError("that role does not exist")
            if users:
                raise UserError("the role is still used by %s" % ", ".join(users[:5]) + (" and %d more" % (len(users) - 5) if len(users) > 5 else ""))
            self._change(roles={i: r for i, r in self.roles.items() if i != key})

    def users_of(self, role):
        """What else has this role: groups of the directory and of single sign-on."""
        return ["the group " + g["dn"] for g in self.directory["groups"] if g["role"] == role] + ["the group " + (g["name"] or g["value"]) for g in self.sso["groups"] if g["role"] == role]

    # --- directory

    def view_directory(self):
        """The settings without the password."""
        return dict({k: v for k, v in self.directory.items() if k != "password"}, password_set=bool(self.directory["password"]), kinds=directory.KINDS, securities=directory.SECURITY)

    def save_directory(self, data):
        with self.lock:
            self._change(directory=directory.clean(data, self.directory, self.known))

    def try_directory(self, data, name):
        """The settings as they are on the page, saved or not. They do not have to be complete enough to be turned on."""
        c = directory.clean(dict(data, on=False), self.directory, self.known)
        if not c["servers"] or not c["base"]:
            raise UserError("enter a server and the place to search first")
        return directory.Directory(c).try_out(name if isinstance(name, str) else "")

    # --- single sign-on

    def view_sso(self):
        """The settings without the secret."""
        return dict({k: v for k, v in self.sso.items() if k != "secret"}, secret_set=bool(self.sso["secret"]), kinds=sso.KINDS, answer=sso.ANSWER)

    def save_sso(self, data):
        with self.lock:
            self._change(sso=sso.clean(data, self.sso, self.known))

    def try_sso(self, data):
        c = sso.clean(dict(data, on=False), self.sso, self.known)
        if not c["issuer"]:
            raise UserError("enter the address of the provider first")
        return sso.try_out(c)

    # --- rules and blocked people

    def save_rules(self, data):
        with self.lock:
            self._change(rules=clean_rules(data, self.rules))
            return self.rules

    def is_blocked(self, name):
        return name.lower() in self.blocked

    def block(self, name, on):
        """For people whose account is somewhere else, such as in a directory. Own accounts have a switch of their own."""
        name = _line({"name": name}, "name", 200, "the name", False).lower()
        if name == permissions.MAIN:
            raise UserError("the main password cannot be blocked")
        with self.lock:
            rest = [b for b in self.blocked if b != name]
            if on and len(rest) >= MAX_BLOCKED:
                raise UserError("there are already %d blocked names" % MAX_BLOCKED)
            self._change(blocked=sorted(rest + [name] * bool(on)))
