"""What the Live Terminal keeps: SSH connections, the logins for them, and presets of guided diagnostics.

One SQLite file of its own, terminal.db, so that an older version of NetMedic simply does not see it. Passwords, private keys
and passphrases are encrypted (Fernet, of the library "cryptography") before they are written, and no page ever gets them back.
The key for that is in the file terminal.key next to it, or wherever NETMEDIC_VAULT_KEY_FILE says: for example a Docker secret,
so that a copy of the data folder alone is worth nothing.
"""
import base64
import hashlib
import json
import os
import re

from .core import UserError
from .dashstore import line
from .permissions import _NAME, MAIN
from .store import Database

try:
    from cryptography.fernet import Fernet, InvalidToken
except ImportError:                                        # optional; logins can then be typed, but not stored
    Fernet = None

FILE, KEY, EVERYBODY = "terminal.db", "terminal.key", "*"
MAX_CONNECTIONS, MAX_CREDENTIALS, MAX_PRESETS, RECENT = 2000, 500, 200, 10
USER = re.compile(r"^[A-Za-z_][A-Za-z0-9._-]{0,63}$")
HOSTKEY = re.compile(r"^(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp(?:256|384|521)|sk-[a-z0-9@.-]{5,60}) [A-Za-z0-9+/]{20,4000}={0,2}$")
KINDS = {"key": "SSH key", "password": "Password"}
NEEDS_LIBRARY = "Storing a login needs the Python package \"cryptography\" on the server. The Docker image contains it. Without it, use connections that ask each time."
CREDENTIAL = ("id", "name", "kind", "secret", "public", "asks", "people", "created", "changed", "who")
CONNECTION = ("id", "name", "folder", "device", "born", "port", "user", "credential", "people", "idle", "longest", "hostkey", "created", "changed", "who")
PRESET = ("id", "owner", "name", "shared", "steps", "created")
MARK = ("user", "connection", "favorite", "used")


def fingerprint(public):
    """SHA256:… of a public key, as OpenSSH writes it."""
    return "SHA256:" + base64.b64encode(hashlib.sha256(base64.b64decode(public.split()[1])).digest()).decode().rstrip("=")


def person_of(who):
    """Whose name counts. Somebody called "administrator" in a directory is not the one with the main password."""
    name = who["name"].lower()
    return name if name != MAIN or is_main(who) else "~" + name


def in_list(who, people):
    return EVERYBODY in people or person_of(who) in people


def is_main(who):
    return who.get("how") == "main"


def names(value):
    """The administrators who may use something: a list of names, or everybody."""
    if not isinstance(value, list) or len(value) > 100 or any(not isinstance(x, str) or not (x == EVERYBODY or _NAME.match(x)) for x in value):
        raise UserError("choose the administrators who may use this")
    return [EVERYBODY] if EVERYBODY in value else sorted({x.lower() for x in value})


def number(value, label, least, most):
    if isinstance(value, bool) or not isinstance(value, int) or not least <= value <= most:
        raise UserError("%s must be a number from %d to %d" % (label, least, most))
    return value


def vault_problem(data):
    """Why logins cannot be stored here, or an empty text."""
    if not Fernet:
        return NEEDS_LIBRARY
    vault = Vault(data)
    if vault.own and not os.path.exists(vault.path):       # it is made with the first login
        return ""
    try:
        vault._box()
        return ""
    except UserError as e:
        return str(e)


class Vault:
    """Encrypts and decrypts with a key that is made when the first login is stored."""

    def __init__(self, data):
        self.own = not os.environ.get("NETMEDIC_VAULT_KEY_FILE")
        self.path = os.environ.get("NETMEDIC_VAULT_KEY_FILE") or os.path.join(data, KEY)

    def _box(self, make=False):
        if not Fernet:
            raise UserError(NEEDS_LIBRARY)
        try:
            with open(self.path, "rb") as f:
                raw = f.read(4096).strip()
        except FileNotFoundError:
            if not (make and self.own):
                raise UserError("the key for stored logins is missing: %s" % ("enter the logins again" if self.own else "check NETMEDIC_VAULT_KEY_FILE"))
            raw = Fernet.generate_key()
            with os.fdopen(os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
                f.write(raw + b"\n")
        except OSError as e:
            raise UserError("the key for stored logins cannot be read: %s" % e.strerror)
        if len(raw) < 32:
            raise UserError("the key for stored logins is too short: it needs at least 32 characters")
        return Fernet(base64.urlsafe_b64encode(hashlib.sha256(raw).digest()))

    def seal(self, secret):
        return self._box(True).encrypt(json.dumps(secret).encode()).decode()

    def open(self, token):
        try:
            return json.loads(self._box().decrypt(token.encode()))
        except (InvalidToken, ValueError):
            raise UserError("this stored login was made with another key and cannot be read any more. Enter it again.")

    def readable(self, token):
        try:
            return bool(token and self.open(token))
        except UserError:
            return False

    def key(self):
        """For an encrypted backup: with it, the logins also work on another server."""
        try:
            with open(self.path, "rb") as f:
                return f.read(4096).strip().decode("ascii", "replace")
        except OSError:
            return None

    def translate(self, token, key):
        """A login out of a backup that carries its own key, encrypted anew with the key of this server."""
        if not Fernet or not token:
            return ""
        try:
            return self.seal(json.loads(Fernet(base64.urlsafe_b64encode(hashlib.sha256(key.encode()).digest())).decrypt(token.encode())))
        except (InvalidToken, ValueError):
            return ""


class TermStore(Database):
    file, schema, words = FILE, 1, "The file with the SSH connections"
    tables = ["""
CREATE TABLE credential (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, kind TEXT NOT NULL, secret TEXT NOT NULL, public TEXT NOT NULL DEFAULT '', asks INTEGER NOT NULL DEFAULT 0, people TEXT NOT NULL, created REAL NOT NULL, changed REAL NOT NULL, who TEXT NOT NULL);
CREATE TABLE connection (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, folder TEXT NOT NULL DEFAULT '', device INTEGER NOT NULL, born REAL NOT NULL, port INTEGER NOT NULL, user TEXT NOT NULL, credential INTEGER, people TEXT NOT NULL,
  idle INTEGER NOT NULL DEFAULT 0, longest INTEGER NOT NULL DEFAULT 0, hostkey TEXT NOT NULL DEFAULT '', created REAL NOT NULL, changed REAL NOT NULL, who TEXT NOT NULL);
CREATE INDEX connection_device ON connection (device);
CREATE TABLE mark (user TEXT NOT NULL, connection INTEGER NOT NULL, favorite INTEGER NOT NULL DEFAULT 0, used REAL, PRIMARY KEY (user, connection)) WITHOUT ROWID;
CREATE TABLE preset (id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL, name TEXT NOT NULL, shared INTEGER NOT NULL DEFAULT 0, steps TEXT NOT NULL, created REAL NOT NULL);
"""]

    def __init__(self, data):
        super().__init__(data)
        self.vault = Vault(data)

    # --- logins

    def credentials(self):
        return {r["id"]: dict(r, people=json.loads(r["people"])) for r in self.all("SELECT * FROM credential ORDER BY name COLLATE NOCASE")}

    def credential(self, who, key):
        """A login that this person may use, or an error."""
        row = self.credentials().get(key) if type(key) is int else None
        if not row or not in_list(who, row["people"]):
            raise UserError("you may not use the stored login of this connection; its owner can share it with you")
        return row

    def save_credential(self, who, key, name, kind, secret, public, asks, people, now):
        if key is None:
            if self.one("SELECT count(*) AS n FROM credential")["n"] >= MAX_CREDENTIALS:
                raise UserError("there are already %d logins" % MAX_CREDENTIALS)
            return self.write(("INSERT INTO credential (name, kind, secret, public, asks, people, created, changed, who) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                               (name, kind, self.vault.seal(secret), public, int(asks), json.dumps(people), now, now, who["name"])))
        steps = [("UPDATE credential SET name = ?, people = ?, changed = ? WHERE id = ?", (name, json.dumps(people), now, key))]
        if secret is not None:
            steps.append(("UPDATE credential SET kind = ?, secret = ?, public = ?, asks = ? WHERE id = ?", (kind, self.vault.seal(secret), public, int(asks), key)))
        self.write(*steps)
        return key

    def drop_credential(self, key):
        n = self.one("SELECT count(*) AS n FROM connection WHERE credential = ?", key)["n"]
        if n:
            raise UserError("%d connection%s still use%s this login; change %s first" % ((n, "", "s", "it") if n == 1 else (n, "s", "", "them")))
        self.write(("DELETE FROM credential WHERE id = ?", (key,)))

    # --- connections

    def connections(self, device=None):
        rows = self.all("SELECT * FROM connection" + (" WHERE device = ?" if device else "") + " ORDER BY folder COLLATE NOCASE, name COLLATE NOCASE", *([device] if device else []))
        return [dict(r, people=json.loads(r["people"])) for r in rows]

    def connection(self, key):
        row = self.one("SELECT * FROM connection WHERE id = ?", key) if type(key) is int else None
        return row and dict(row, people=json.loads(row["people"]))

    def clean(self, r):
        """The entries of the form for a connection. Raises UserError."""
        user = r.get("user")
        if not isinstance(user, str) or not USER.match(user):
            raise UserError("enter the user name on the device: letters, digits, dot, dash and underscore")
        if user.lower() == "root":
            raise UserError("signing in as root is not possible; use an account of its own on the device")
        return {"name": line(r, "name", 60, True), "folder": line(r, "folder", 60), "port": number(r.get("port", 22), "the port", 1, 65535), "user": user, "people": names(r.get("people")),
                "idle": number(r.get("idle", 0), "the minutes without typing", 0, 1440), "longest": number(r.get("longest", 0), "the minutes in all", 0, 1440)}

    def save_connection(self, who, old, c, device, born, credential, now):
        if not old:
            if self.one("SELECT count(*) AS n FROM connection")["n"] >= MAX_CONNECTIONS:
                raise UserError("there are already %d connections" % MAX_CONNECTIONS)
            return self.write(("INSERT INTO connection (name, folder, device, born, port, user, credential, people, idle, longest, created, changed, who) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                               (c["name"], c["folder"], device, born, c["port"], c["user"], credential, json.dumps(c["people"]), c["idle"], c["longest"], now, now, who["name"])))
        same = (old["device"], old["born"], old["port"]) == (device, born, c["port"])          # elsewhere, another key is to be expected: somebody has to look at it again
        self.write(("UPDATE connection SET name = ?, folder = ?, device = ?, born = ?, port = ?, user = ?, credential = ?, people = ?, idle = ?, longest = ?, hostkey = ?, changed = ? WHERE id = ?",
                    (c["name"], c["folder"], device, born, c["port"], c["user"], credential, json.dumps(c["people"]), c["idle"], c["longest"], old["hostkey"] if same else "", now, old["id"])))
        return old["id"]

    def trust(self, key, hostkey):
        self.write(("UPDATE connection SET hostkey = ? WHERE id = ?", (hostkey, key)))

    def drop_connection(self, key):
        self.write(("DELETE FROM connection WHERE id = ?", (key,)), ("DELETE FROM mark WHERE connection = ?", (key,)))

    def marks(self, who):
        return {r["connection"]: r for r in self.all("SELECT * FROM mark WHERE user = ?", person_of(who))}

    def mark(self, who, key, favorite=None, used=None):
        me = person_of(who)
        steps = [("INSERT OR IGNORE INTO mark (user, connection) VALUES (?, ?)", (me, key))]
        if favorite is not None:
            steps.append(("UPDATE mark SET favorite = ? WHERE user = ? AND connection = ?", (int(favorite), me, key)))
        if used is not None:
            steps.append(("UPDATE mark SET used = ? WHERE user = ? AND connection = ?", (used, me, key)))
        self.write(*steps)

    # --- presets

    def presets(self, who):
        return [{"id": r["id"], "name": r["name"], "shared": bool(r["shared"]), "own": r["owner"] == person_of(who), "steps": json.loads(r["steps"])}
                for r in self.all("SELECT * FROM preset WHERE owner = ? OR shared = 1 ORDER BY name COLLATE NOCASE", person_of(who))]

    def save_preset(self, who, name, shared, steps, now):
        if self.one("SELECT count(*) AS n FROM preset WHERE owner = ?", person_of(who))["n"] >= MAX_PRESETS:
            raise UserError("there are already %d presets" % MAX_PRESETS)
        return self.write(("INSERT INTO preset (owner, name, shared, steps, created) VALUES (?, ?, ?, ?, ?)", (person_of(who), name, int(shared), json.dumps(steps), now)))

    def drop_preset(self, who, key, anybody=False):
        if not self.one("SELECT 1 AS x FROM preset WHERE id = ?" + ("" if anybody else " AND owner = ?"), key, *([] if anybody else [person_of(who)])):
            raise UserError("that preset is not yours, or is gone")
        self.write(("DELETE FROM preset WHERE id = ?", (key,)))

    # --- when something else goes

    def forget_device(self, device):
        self.write(("DELETE FROM mark WHERE connection IN (SELECT id FROM connection WHERE device = ?)", (device,)), ("DELETE FROM connection WHERE device = ?", (device,)))

    def forget_person(self, name):
        """An account was deleted. Somebody new with the same name must not inherit anything."""
        name, steps = name.lower(), [("DELETE FROM mark WHERE user = ?", (name.lower(),)), ("DELETE FROM preset WHERE owner = ?", (name.lower(),))]
        for table, rows in (("credential", self.credentials().values()), ("connection", self.connections())):
            steps += [("UPDATE %s SET people = ? WHERE id = ?" % table, (json.dumps([p for p in r["people"] if p != name]), r["id"])) for r in rows if name in r["people"]]
        self.write(*steps)

    # --- backups: a login is in them only as it is stored, that is encrypted

    def for_backup(self, private, portable=False):
        rows = lambda table, fields: self.all("SELECT %s FROM %s" % (", ".join(fields), table))
        out = {"credentials": [dict(r, secret=r["secret"] if private else "") for r in rows("credential", CREDENTIAL)], "connections": rows("connection", CONNECTION), "presets": rows("preset", PRESET), "marks": rows("mark", MARK)}
        if portable and out["credentials"]:
            out["key"] = self.vault.key()
        return out

    @staticmethod
    def checked(x):
        """The same out of a backup, with every value looked at. Raises ValueError, KeyError or TypeError."""
        def row(r, fields, whole=(), text=(), times=()):
            if set(r) != set(fields) or any(type(r[k]) is not int for k in whole) or any(not isinstance(r[k], str) or len(r[k]) > 60000 for k in text) or any(isinstance(r[k], bool) or not isinstance(r[k], (int, float)) for k in times):
                raise ValueError
            return dict(r)

        def once(rows, key):
            if len({key(r) for r in rows}) != len(rows):
                raise ValueError
            return rows
        if set(x) - {"key"} != {"credentials", "connections", "presets", "marks"} or not isinstance(x.get("key"), (str, type(None))):
            raise ValueError
        out = {"key": x.get("key")}
        out["credentials"] = once([row(r, CREDENTIAL, ("id", "asks"), ("name", "kind", "secret", "public", "people", "who"), ("created", "changed")) for r in x["credentials"][:MAX_CREDENTIALS]], lambda r: r["id"])
        out["connections"] = once([row(r, CONNECTION, ("id", "device", "port", "idle", "longest"), ("name", "folder", "user", "people", "hostkey", "who"), ("born", "created", "changed")) for r in x["connections"][:MAX_CONNECTIONS]], lambda r: r["id"])
        out["presets"] = once([row(r, PRESET, ("id", "shared"), ("owner", "name", "steps"), ("created",)) for r in x["presets"]], lambda r: r["id"])
        out["marks"] = once([row(r, MARK, ("connection", "favorite"), ("user",)) for r in x["marks"]], lambda r: (r["user"], r["connection"]))
        for r in out["credentials"]:
            names(json.loads(r["people"]))
            if r["kind"] not in KINDS:
                raise ValueError
        for r in out["connections"]:
            TermStore.clean(None, dict(r, people=json.loads(r["people"])))
            if r["hostkey"] and not HOSTKEY.match(r["hostkey"]) or type(r["credential"]) not in (int, type(None)):
                raise ValueError
        from . import guided
        for r in out["presets"]:
            guided.steps_of(json.loads(r["steps"]))
        return out

    def lost(self, x):
        """The logins of a backup that will have to be entered again."""
        return [r["name"] for r in x["credentials"] if not (self.vault.translate(r["secret"], x["key"]) if x["key"] else self.vault.readable(r["secret"])) and not self._kept(r)]

    def _kept(self, r):
        old = self.one("SELECT secret, created FROM credential WHERE id = ?", r["id"])
        return old["secret"] if old and old["created"] == r["created"] and self.vault.readable(old["secret"]) else ""

    def replace(self, x):
        steps = [("DELETE FROM " + t, ()) for t in ("credential", "connection", "preset", "mark")]
        for r in x["credentials"]:
            token = self.vault.translate(r["secret"], x["key"]) if x["key"] else r["secret"] if self.vault.readable(r["secret"]) else ""
            r = dict(r, secret=token or self._kept(r))
            steps.append(("INSERT INTO credential (%s) VALUES (%s)" % (", ".join(CREDENTIAL), ", ".join("?" * len(CREDENTIAL))), [r[k] for k in CREDENTIAL]))
        for table, fields, rows in (("connection", CONNECTION, x["connections"]), ("preset", PRESET, x["presets"]), ("mark", MARK, x["marks"])):
            steps += [("INSERT INTO %s (%s) VALUES (%s)" % (table, ", ".join(fields), ", ".join("?" * len(fields))), [r[k] for k in fields]) for r in rows]
        self.write(*steps)

    def empty(self):
        return not any(self.one("SELECT count(*) AS n FROM " + t)["n"] for t in ("credential", "connection", "preset"))
