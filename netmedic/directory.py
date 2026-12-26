"""Signing in with an account of Active Directory or another LDAP directory.

NetMedic looks a person up with an account of its own that may only read, checks the password by signing in as that person,
and takes the role from their groups. The password is used once and forgotten: it is not stored, logged or passed on.
"""
import re
import threading
import time

from . import ldap
from .core import UserError

KINDS = [("ad", "Active Directory"), ("ldap", "Another LDAP directory, such as OpenLDAP or FreeIPA")]
SECURITY = [("tls", "LDAPS (usually port 636)"), ("starttls", "StartTLS (usually port 389)")]
EMPTY = {"on": False, "kind": "ad", "servers": [], "security": "tls", "ca": "", "user": "", "password": "", "base": "", "groups_base": "", "login": "uid", "groups": [], "recheck": 15, "grace": 240}
MAX_GROUPS, MAX_FOUND, SKIP = 50, 2000, 60             # own groups with a role; groups of one person; seconds that a failed server is asked last
OFF, NEVER = 2, (0, 0x7FFFFFFFFFFFFFFF)                # Active Directory: the flag of a disabled account, and the dates that mean "does not end"
DATA = {"525": "Unknown name", "52e": "Wrong password", "530": "The directory does not allow signing in at this time", "531": "The directory does not allow signing in from here", "532": "The password has expired", "533": "The account is disabled",
        "701": "The account has ended", "773": "The password has to be changed first", "775": "The account is locked"}


class Refused(UserError):
    """The directory works, but this person does not get in. The text is for administrators and the access log only. name: the full name, if there is such a person."""
    name = ""


def same(dn):
    """A DN in a form that can be compared."""
    return re.sub(r"\s*([,=+])\s*", r"\1", dn.strip()).lower()


def one(entry, name, default=""):
    values = entry.get(name.lower())
    return values[0].decode("utf-8", "replace") if values else default


def _line(data, key, old, limit, what):
    v = data.get(key, old)
    if not isinstance(v, str) or len(v) > limit or re.search(r"[\x00-\x1f\x7f]", v):
        raise UserError("%s must be one line of text" % what)
    return v.strip()


def server(text, security):
    """(host, port) of an entry such as dc1.example.com or [2001:db8::1]:636."""
    m = re.match(r"^(?:ldaps?://)?(?:\[([0-9A-Fa-f:.]+)\]|([A-Za-z0-9](?:[A-Za-z0-9._-]{0,252})))(?::(\d{1,5}))?/?$", text.strip()) if isinstance(text, str) else None
    port = int(m.group(3)) if m and m.group(3) else 636 if security == "tls" else 389
    if not m or not 0 < port < 65536:
        raise UserError("a server is a name such as dc1.example.com, or a name with a port such as dc1.example.com:636")
    return m.group(1) or m.group(2), port


def clean(data, old, known):
    """The settings as they are stored. known: does this role exist?"""
    if not isinstance(data, dict) or set(data) - set(EMPTY):
        raise UserError("bad request")
    out = dict(old)
    if not isinstance(data.get("on", old["on"]), bool):
        raise UserError("bad request")
    out["on"] = data.get("on", old["on"])
    for key, choices in (("kind", KINDS), ("security", SECURITY)):
        out[key] = data.get(key, old[key])
        if out[key] not in [c[0] for c in choices]:
            raise UserError("bad choice for %s" % key)
    servers = data.get("servers", old["servers"])
    if not isinstance(servers, list) or len(servers) > 5:
        raise UserError("enter up to 5 servers")
    out["servers"] = [s.strip() for s in servers if isinstance(s, str) and s.strip()]
    where = [server(s, out["security"]) for s in out["servers"]]
    for key, limit, what in (("user", 300, "the account of NetMedic"), ("base", 300, "the place to search"), ("groups_base", 300, "the place of the groups"), ("login", 60, "the attribute with the name")):
        out[key] = _line(data, key, old[key], limit, what)
    if not re.match(r"^[A-Za-z][A-Za-z0-9-]*$", out["login"] or "uid"):
        raise UserError("the attribute with the name is a word such as uid or mail")
    out["login"] = out["login"] or "uid"
    ca = data.get("ca", old["ca"])
    if not isinstance(ca, str) or len(ca) > 60000:
        raise UserError("the certificate of the authority is too long")
    out["ca"] = ca.strip()
    if out["ca"]:
        ldap.context(out["ca"])
    moved = where != [server(s, old["security"]) for s in old["servers"]] or out["user"] != old["user"]
    password = data.get("password", "")
    if password is not None and (not isinstance(password, str) or len(password) > 500):
        raise UserError("bad request")
    out["password"] = "" if password is None else password or ("" if moved else old["password"])          # a stored password never goes to another server or account
    for key, low, high in (("recheck", 5, 1440), ("grace", 0, 10080)):
        v = data.get(key, old[key])
        if isinstance(v, bool) or not isinstance(v, int) or not low <= v <= high:
            raise UserError("%s must be a number of minutes from %d to %d" % (key, low, high))
        out[key] = v
    groups = data.get("groups", old["groups"])
    if not isinstance(groups, list) or len(groups) > MAX_GROUPS:
        raise UserError("enter up to %d groups" % MAX_GROUPS)
    out["groups"] = [group(g, known) for g in groups]
    if len({same(g["dn"]) for g in out["groups"]}) < len(out["groups"]):
        raise UserError("the same group is there twice")
    if out["on"]:
        for ok, text in ((out["servers"], "enter at least one server"), (re.search(r"=", out["base"]), "enter the place to search, such as DC=example,DC=com"), (out["groups"], "choose a role for at least one group; without a group nobody gets in"),
                         (out["user"] or out["kind"] == "ldap", "enter the account that NetMedic uses to read the directory"), (out["password"] or not out["user"], "enter the password of the account that NetMedic uses")):
            if not ok:
                raise UserError(text)
    return out


def group(g, known):
    if not isinstance(g, dict) or set(g) - {"dn", "role", "sites"} or not isinstance(g.get("dn"), str) or not re.match(r"^[^\x00-\x1f\x7f]{3,400}$", g["dn"]) or "=" not in g["dn"]:
        raise UserError("a group is written with its full name, such as CN=IT-Support,OU=Groups,DC=example,DC=com")
    if not isinstance(g.get("role"), str) or not known(g["role"]):
        raise UserError("choose a role for the group %s" % g["dn"][:80])
    sites = g.get("sites")
    if sites is not None and (not isinstance(sites, list) or not sites or len(sites) > 200 or any(isinstance(s, bool) or not isinstance(s, int) or s < 0 for s in sites)):
        raise UserError("choose at least one location for the group %s" % g["dn"][:80])
    return dict({"dn": g["dn"].strip(), "role": g["role"]}, **({} if sites is None else {"sites": sorted(set(sites))}))


class Directory:
    """One look into the directory. c: the settings."""

    failed, lock = {}, threading.Lock()

    def __init__(self, c, timeout=6.0):
        self.c, self.timeout, self.tls = c, timeout, ldap.context(c["ca"])

    # --- connections

    def connect(self):
        """The first server that answers; one that has just failed is asked last."""
        now, problems = time.monotonic(), []
        with self.lock:
            order = sorted(self.c["servers"], key=lambda s: now - self.failed.get(s, -SKIP) < SKIP)
        for s in order:
            host, port = server(s, self.c["security"])
            try:
                got = ldap.Ldap(host, port, self.c["security"] == "starttls", self.tls, self.timeout)
                with self.lock:
                    self.failed.pop(s, None)
                return got
            except ldap.Unreachable as e:
                problems.append(str(e))
                with self.lock:
                    self.failed[s] = now
        raise ldap.Unreachable("; ".join(problems) or "no server is entered")

    def reader(self):
        """A connection with the account of NetMedic."""
        d = self.connect()
        try:
            if self.c["user"]:
                d.bind(self.c["user"], self.c["password"])
            return d
        except ldap.LdapError as e:
            d.close()
            raise UserError("the directory refuses the account that NetMedic uses: %s" % (self.reason(e) or str(e)).lower())
        except UserError:
            d.close()
            raise

    @staticmethod
    def reason(e):
        """What Active Directory hides in the text of a refused sign-in."""
        m = re.search(r"\bdata ([0-9a-f]{3})\b", e.text)
        return DATA.get(m.group(1)) if m and e.code == 49 else None

    # --- people

    def find(self, d, name):
        """(DN, attributes) of the person who uses this name to sign in."""
        name = name.strip()
        if self.c["kind"] == "ad":
            short = name.split("\\")[-1]
            fits = [ldap.equal("sAMAccountName", short)] + ([ldap.equal("userPrincipalName", short)] if "@" in short else [])
            wanted = ldap.every(ldap.equal("objectCategory", "person"), ldap.equal("objectClass", "user"), ldap.some(*fits))
            wanted_values = ["sAMAccountName", "userPrincipalName", "displayName", "userAccountControl", "accountExpires", "objectClass"]
        else:
            wanted, wanted_values = ldap.every(ldap.there("objectClass"), ldap.equal(self.c["login"], name)), [self.c["login"], "cn", "displayName", "uid", "gidNumber", "nsAccountLock", "pwdAccountLockedTime", "shadowExpire"]
        found = d.search(self.c["base"], ldap.ALL, wanted, wanted_values, 5)
        if not found:
            raise Refused("Unknown name")
        if len(found) > 1:
            raise Refused("The directory has %d people with this name" % len(found))
        return found[0]

    def closed(self, entry, now):
        """Why the directory itself does not want this person to sign in, as far as it can be read."""
        if self.c["kind"] == "ad":
            flags, ends = one(entry, "userAccountControl", "0"), one(entry, "accountExpires", "0")
            if flags.lstrip("-").isdigit() and int(flags) & OFF:
                return "The account is disabled"
            if ends.isdigit() and int(ends) not in NEVER and int(ends) / 1e7 - 11644473600 < now:
                return "The account has ended"
            return ""
        if one(entry, "nsAccountLock").lower() == "true":
            return "The account is disabled"
        if one(entry, "pwdAccountLockedTime"):
            return "The account is locked"
        ends = one(entry, "shadowExpire")
        return "The account has ended" if ends.isdigit() and 0 < int(ends) * 86400 <= now else ""

    def groups_of(self, d, dn, entry):
        """Those of the groups with a role that somebody belongs to, directly or through other groups, in the order of the list."""
        mine = self.c["groups"]
        if self.c["kind"] == "ad":
            rows = d.search(dn, ldap.BASE, ldap.there("objectClass"), ["tokenGroups"], 1)          # Active Directory has worked out all nested groups itself
            tokens = set(rows[0][1].get("tokengroups", [])) if rows else set()
            sids = {same(g): e.get("objectsid", [b""])[0] for g, e in d.search(self.c["base"], ldap.ALL, ldap.some(*[ldap.equal("distinguishedName", g["dn"]) for g in mine]), ["objectSid"], MAX_GROUPS + 1)}
            return [g for g in mine if sids.get(same(g["dn"])) in tokens and sids.get(same(g["dn"]))]
        base, seen, level, first = self.c["groups_base"] or self.c["base"], {}, [dn], True
        while level and len(seen) < MAX_FOUND:
            found = []
            for n in range(0, len(level), 40):
                fits = [ldap.equal(a, x) for x in level[n:n + 40] for a in ("member", "uniqueMember")]
                if first:
                    numbers = [ldap.equal("memberUid", one(entry, "uid") or one(entry, self.c["login"]))] + ([ldap.equal("gidNumber", one(entry, "gidNumber"))] if one(entry, "gidNumber") else [])
                    fits.append(ldap.every(ldap.equal("objectClass", "posixGroup"), ldap.some(*numbers)))          # only groups: people have a gidNumber as well, and would pass on their own groups
                found += [g for g, _ in d.search(base, ldap.ALL, ldap.some(*fits), ["cn"])]
            first, level = False, [g for g in found if same(g) not in seen and same(g) != same(dn)]
            seen.update((same(g), g) for g in level)
        return [g for g in mine if same(g["dn"]) in seen]

    def full_name(self, dn, entry, typed):
        """The name under which NetMedic knows somebody. It always contains an @, so that it cannot be taken for an account of NetMedic."""
        if self.c["kind"] == "ad" and "@" in one(entry, "userPrincipalName"):
            return one(entry, "userPrincipalName").lower()[:200]
        name = one(entry, "sAMAccountName" if self.c["kind"] == "ad" else self.c["login"]) or typed
        domain = ".".join(re.findall(r"(?:^|,)\s*dc\s*=\s*([^,]+)", dn, re.I)) or "directory"
        return (name if "@" in name else "%s@%s" % (name, domain.replace(" ", ""))).lower()[:200]

    def describe(self, d, dn, entry, typed, now):
        """What a session has to know, or Refused."""
        why = self.closed(entry, now)
        if why:
            raise Refused(why)
        groups = self.groups_of(d, dn, entry)
        if not groups:
            raise Refused("Not in a group that has a role")
        return {"name": self.full_name(dn, entry, typed), "how": "directory", "label": one(entry, "displayName") or one(entry, "cn"), "dn": dn, "role": groups[0]["role"], "sites": groups[0].get("sites"), "group": groups[0]["dn"], "checked": now}

    def check(self, name, password, now=None):
        """Name and password of somebody who wants to get in. Returns what a session has to know. Refused: not this person; another UserError: the directory does not work."""
        if not name.strip() or len(name) > 200 or re.search(r"[\x00-\x1f\x7f]", name):
            raise Refused("Unknown name")
        if not password:
            raise Refused("No password")
        with self.reader() as d:
            dn, entry = self.find(d, name)
            try:
                with self.connect() as own:
                    try:
                        own.bind(dn, password)
                    except ldap.LdapError as e:
                        raise Refused(self.reason(e) or ("Wrong password" if e.code == 49 else "The directory refuses to sign in: %s" % e))
                return self.describe(d, dn, entry, name, now or time.time())
            except Refused as e:
                e.name = self.full_name(dn, entry, name)
                raise

    def again(self, d, dn, name, now=None):
        """The same for somebody who is signed in, without a password: is everything still as it was?"""
        attributes = ["sAMAccountName", "userPrincipalName", "displayName", "userAccountControl", "accountExpires"] if self.c["kind"] == "ad" else [self.c["login"], "cn", "displayName", "uid", "gidNumber", "nsAccountLock", "pwdAccountLockedTime", "shadowExpire"]
        try:
            rows = d.search(dn, ldap.BASE, ldap.there("objectClass"), attributes, 1)
        except ldap.LdapError as e:
            if e.code != 32:
                raise
            rows = []
        if not rows:
            raise Refused("The account no longer exists")
        return self.describe(d, rows[0][0], rows[0][1], name, now or time.time())

    # --- the test for administrators

    def try_out(self, name=""):
        """Every step on its own, in plain English: [{"ok", "text"}]. It never needs a password of a person."""
        steps = []

        def say(ok, text):
            steps.append({"ok": ok, "text": text})
            return ok
        for s in self.c["servers"]:
            host, port = server(s, self.c["security"])
            began = time.monotonic()
            try:
                ldap.Ldap(host, port, self.c["security"] == "starttls", self.tls, self.timeout).close(True)
                say(True, "%s answers, with a valid certificate (%d ms)" % (s, (time.monotonic() - began) * 1000))
            except UserError as e:
                say(False, "%s cannot be used. %s." % (s, str(e).rstrip(".")))
        if not any(s["ok"] for s in steps):
            return steps
        try:
            with self.reader() as d:
                say(True, "The account of NetMedic can sign in" if self.c["user"] else "The directory can be read without an account")
                try:
                    d.search(self.c["base"], ldap.BASE, ldap.there("objectClass"), ["objectClass"], 1)
                    say(True, "The place to search exists: %s" % self.c["base"])
                except ldap.LdapError as e:
                    say(False, "The place to search cannot be read: %s. Check %s." % (e, self.c["base"]))
                    return steps
                for g in self.c["groups"]:
                    try:
                        rows = d.search(g["dn"], ldap.BASE, ldap.there("objectClass"), ["groupType"], 1)
                    except ldap.LdapError:
                        rows = []
                    kind = one(rows[0][1], "groupType") if rows else ""
                    if not rows:
                        say(False, "The group %s does not exist" % g["dn"])
                    elif self.c["kind"] == "ad" and kind.lstrip("-").isdigit() and not int(kind) & 0x80000000:
                        say(False, "%s is a distribution group. Only security groups can give a role." % g["dn"])
                    else:
                        say(True, "The group %s exists" % g["dn"])
                if name.strip():
                    try:
                        got = self.describe(d, *self.find(d, name), name, time.time())
                        say(True, "%s is known as %s and gets the role from %s" % (name, got["name"], got["group"]))
                        steps[-1].update(role=got["role"], sites=got["sites"])
                    except Refused as e:
                        say(False, "%s would not get in: %s" % (name, str(e)[:1].lower() + str(e)[1:]))
        except UserError as e:
            say(False, str(e)[:1].upper() + str(e)[1:])
        return steps
