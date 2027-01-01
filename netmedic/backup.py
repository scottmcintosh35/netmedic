"""Backups: everything that people entered, and the recorded history if wanted, in one zip file.

A backup never holds the main password or captured network traffic. Other passwords, webhook addresses, account passwords
and the keys of locations and of screens are left out, unless somebody asks for them; then the backup has to be encrypted. Encryption is
done by the library "cryptography" (scrypt and Fernet); where it is not installed, there are no encrypted backups.

Before anything is restored, the whole file is checked, the page shows what would change, and the present state is saved as a
safety backup. That one stays on the server: it holds the passwords, so that a restore can be undone completely.
Logins of the Live Terminal and tokens of clusters and of Cisco Meraki are in it as they are on the disk, sealed with the key of this server.
"""
import base64
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import socket
import tempfile
import threading
import time
import zipfile

from . import alerts, connections, devices, journal, localtime, lookbackup, merakistore, notices, permissions, profiles, settings, sites, termstore, virtstore
from .core import VERSION, UserError
from .dashstore import Dash
from .settings import write_json
from .store import FILE, SCHEMA, Store, StoreError

try:
    from cryptography.fernet import Fernet, InvalidToken
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
except ImportError:                                        # optional; everything else works without it
    Fernet = None

FORMAT, MAGIC = 7, b"NETMEDIC ENCRYPTED BACKUP 1\n"
NAME = re.compile(r"^netmedic-(manual|auto|safety|upload)-\d{8}-\d{6}(?:-\d{1,3})?\.(zip|nmb)$")
KINDS = {"manual": "Made by hand", "auto": "Made by schedule", "safety": "Made before a restore", "upload": "Uploaded"}
PARTS = [("settings", "Settings"), ("services", "Saved services"), ("devices", "Devices and their maintenance history"), ("sites", "Locations"), ("alerts", "Email, webhook and maintenance windows"), ("accounts", "Accounts, roles and ways to sign in"), ("connections", "Connections to other systems"), ("baselines", "Known good baselines"),
         ("favorites", "Favorites")] + lookbackup.PARTS + [("terminal", "SSH connections, their logins and the presets of the Live Terminal"), ("history", "Monitoring history, incidents, notifications, stored runs, traffic of ports and tickets")]
FILES = {"settings": r"settings\.json", "services": r"services\.json", "devices": r"(?:devices|look/remarks)\.json", "sites": r"(?:sites|reporting)\.json", "alerts": r"alerts\.json", "accounts": r"(?:accounts|access)\.json", "baselines": r"baselines/[0-9a-f]{12}\.json", "favorites": r"favorites\.json", "connections": r"connections\.json",
         "history": r"history/(?:monitor\.db|connect\.db|dash\.db|virt\.db|meraki\.db|runs/[0-9a-f]{16}\.json)"}
FILES.update(lookbackup.FILES, terminal=r"terminal\.json")
MAX_JSON, MAX_TOTAL, MAX_FILES, MAX_SEALED = 20 << 20, 6 << 30, 20000, 200 << 20         # MAX_SEALED: Fernet needs the whole file in memory
WAYS = {"rules": "Rules for signing in", "blocked": "Blocked names", "directory": "Signing in with a directory", "sso": "Single sign-on"}
KEEP_SAFETY, KEEP_UPLOADS, RETRY = 5, 3, 3600
NET = ("device", "born", "given", "time", "url")
DEVICE = ("id",) + devices.FIELDS + ("ip", "state", "source", "created", "first", "last")
VIRT, CLOUD = "history/" + virtstore.FILE, "history/" + merakistore.FILE
DATABASES = ("history/" + FILE, "history/" + connections.FILE, lookbackup.HISTORY, VIRT, CLOUD)
_busy = threading.Lock()


# --- encryption, by an established library ---------------------------------------------------------------------------------

def _key(password, salt):
    if not isinstance(password, str) or not 12 <= len(password) <= 200:
        raise UserError("the password for the backup must have 12 to 200 characters")
    return base64.urlsafe_b64encode(Scrypt(salt=salt, length=32, n=2 ** 17, r=8, p=1).derive(password.encode()))


def seal(data, password):
    if not Fernet:
        raise UserError("Encrypted backups need the Python package \"cryptography\" on the server (python3-cryptography on Debian and Ubuntu). The Docker image contains it.")
    if len(data) > MAX_SEALED:
        raise UserError("This backup is too large to be encrypted (limit %d MB). Leave the history out." % (MAX_SEALED >> 20))
    salt = os.urandom(16)
    return MAGIC + salt + Fernet(_key(password, salt)).encrypt(data)


def unseal(data, password):
    if not Fernet:
        raise UserError("This backup is encrypted. To open it, the Python package \"cryptography\" has to be installed on the server.")
    token = data[len(MAGIC) + 16:]
    try:
        if len(token) % 4 or not re.fullmatch(rb"[A-Za-z0-9_-]+={0,2}", token):          # before 3.14, Python ignores what follows the end
            raise InvalidToken
        return Fernet(_key(password, data[len(MAGIC):len(MAGIC) + 16])).decrypt(token)
    except InvalidToken:
        raise UserError("The password is wrong, or the file was changed.")


# --- the present state ------------------------------------------------------------------------------------------------------------

def _read(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


class Backups:
    def __init__(self, app):
        self.app, self.data = app, app.data
        self.folder = os.path.abspath(os.environ.get("NETMEDIC_BACKUPS") or os.path.join(app.data, "backups"))
        self.error, self.next_try, self.running, self.seen = None, 0.0, False, {}
        for name in os.listdir(self.folder) if os.path.isdir(self.folder) else ():
            path = os.path.join(self.folder, name)         # left behind when NetMedic was stopped in the middle
            if re.match(r"^netmedic-(manual|auto|safety|upload)-[\d-]+\.(zip|nmb)(\.links|\.look)?(\.db)?\.part$", name):
                os.unlink(path)
            elif re.match(r"^(check|restore)-[a-z0-9_]{8}$", name) and os.path.isdir(path):
                shutil.rmtree(path, ignore_errors=True)

    def collect(self, history, private):
        """{part: {file name: content}}: JSON values, or the path of a file for the history."""
        store, a = self.app.monitor.store, self.app.monitor.alerts
        out = {"settings": {"settings.json": _read(os.path.join(self.data, "settings.json"), {})}, "services": {"services.json": list(profiles.load(self.data).values())}, "favorites": {"favorites.json": self.app.favorites}}
        with a.lock:
            channels = {"email": dict(a.email), "webhook": dict(a.webhook), "windows": a.windows, "link": a.link, "details": a.details}
        accounts = [dict(x) for x in self.app.accounts.all.values()]
        if not private:
            for name, key in (("email", "password"), ("webhook", "secret"), ("webhook", "url")):
                channels[name]["left_out"] = channels[name].get("left_out", []) + [key] * bool(channels[name].pop(key))
            accounts = [dict(permissions.details(x), name=x["name"], role=x["role"]) for x in accounts]
        out["alerts"], out["accounts"] = {"alerts.json": channels}, {"accounts.json": accounts, "access.json": self.app.access.for_backup(private)}
        out["baselines"] = {"baselines/%s.json" % b["id"]: self.app.baselines._read(b["id"]) for b in self.app.baselines.list()}
        if store:
            out["devices"] = {"devices.json": {"devices": [{k: d[k] for k in DEVICE} for d in store.all("SELECT * FROM device")], "log": store.all("SELECT device, time, author, text FROM device_log ORDER BY id")}}
            net = store.all("SELECT n.* FROM device_net n JOIN device d ON d.id = n.device AND d.created = n.born WHERE n.given != '' OR n.url != ''")
            if net:                                        # only when there is any, so that an older version can read the backups of everybody else
                out["devices"]["devices.json"]["net"] = net
            out["sites"] = {"sites.json": store.all("SELECT id, name, text, department, created" + (", key" if private else "") + " FROM site")}
            if private and self.app.monitor.sites.reporting["on"]:
                out["sites"]["reporting.json"] = self.app.monitor.sites.reporting
        links = self.app.links.for_backup(private)
        if private or links["services"] or links["agents"] or links["links"]:
            out["connections"] = {"connections.json": links}
        for part, content in lookbackup.collect(self.app, private).items():
            out.setdefault(part, {}).update(content)
        term = self.app.terminal.store
        if term and not term.empty():
            out["terminal"] = {"terminal.json": term.for_backup(private)}
        if history:
            runs = self.app.history.folder
            out["history"] = {"history/runs/" + n: os.path.join(runs, n) for n in sorted(os.listdir(runs)) if re.match(r"^[0-9a-f]{16}\.json$", n)}
        return out

    # --- making one -----------------------------------------------------------------------------------------------------------------

    def _place(self, kind, end):
        try:
            os.makedirs(self.folder, mode=0o700, exist_ok=True)
        except OSError as e:
            raise UserError("cannot make the folder for backups: %s" % e.strerror)
        stamp, n = time.strftime("%Y%m%d-%H%M%S"), 0
        while True:
            name = "netmedic-%s-%s%s.%s" % (kind, stamp, "-%d" % n if n else "", end)
            if not os.path.exists(os.path.join(self.folder, name)):
                return name, os.path.join(self.folder, name)
            n += 1

    def make(self, kind="manual", history=False, private=False, password=None):
        """Make a backup and return its name. private: with passwords and keys; only encrypted, or as a safety backup."""
        if private and not password and kind != "safety":
            raise UserError("A backup with passwords has to be encrypted. Enter a password for it.")
        if password and not Fernet:
            seal(b"", password)
        if password:
            _key(password, b"0" * 16)                      # refuse a short password before any work
        with _busy:
            name, where = self._place(kind, "nmb" if password else "zip")
            part, temp, other, load, virt, cloud = where + ".part", None, None, None, None, None
            try:
                files, term = self.collect(history, private), self.app.terminal.store
                if term and kind == "safety" or term and password and private and "terminal" in files:
                    files["terminal"] = {"terminal.json": term.for_backup(True, bool(password))}          # a safety backup also says that there was nothing
                if kind == "safety" and "connections" in files:          # it is not encrypted: the tokens of clusters, the key of Meraki and that of the log receiver stay sealed in it, as they are on the disk
                    for x in self.app.links.virtual.all() + [self.app.links.services["meraki"], self.app.links.services["wazuh"], self.app.links.logs]:
                        if x.name in files["connections"]["connections.json"]["services"]:
                            files["connections"]["connections.json"]["services"][x.name] = x.for_backup(True, True)
                store = self.app.monitor.store
                if history and store:
                    links, look, meraki = self.app.links, self.app.look, self.app.links.services["meraki"]
                    if shutil.disk_usage(self.folder).free < 3 * (store.size() + (links.db.size() if links.used() else 0) + (look.db.size() if look.usable() else 0) + (links.virtual.db.size() if links.virtual.used() else 0) + (meraki.db.size() if meraki.used() else 0)) + (50 << 20):
                        raise UserError("There is not enough free disk space for a backup with the history.")
                    temp = where + ".db.part"
                    store.copy(temp)
                    _forget_secrets(temp, private)
                    files["history"]["history/" + FILE] = temp
                    if links.used():
                        other = where + ".links.db.part"
                        links.db.copy(other)
                        if not private:
                            _forget_people(other)
                        files["history"]["history/" + connections.FILE] = other
                    if look.usable() and look.db.one("SELECT 1 AS x FROM gauge LIMIT 1"):
                        load = where + ".look.db.part"
                        lookbackup.copy_gauges(look.db, load)
                        files["history"][lookbackup.HISTORY] = load
                    if links.virtual.used():
                        virt = where + ".virt.db.part"
                        links.virtual.db.copy(virt)
                        files["history"][VIRT] = virt
                    if meraki.used():
                        cloud = where + ".meraki.db.part"
                        meraki.db.copy(cloud)
                        if not private:
                            _forget_users(cloud)
                        files["history"][CLOUD] = cloud
                manifest = {"format": FORMAT if cloud or {"meraki", "wazuh"}.intersection(files.get("connections", {}).get("connections.json", {}).get("services", {})) else 6 if virt or "virtual" in files.get("connections", {}).get("connections.json", {}) else 5 if "terminal" in files else _format(files.get("connections", {}).get("connections.json"), other, load or lookbackup.REMARKS in files.get("devices", {}) or any(p in files for p, _ in lookbackup.PARTS)), "program": "netmedic", "version": VERSION, "schema": SCHEMA, "links": connections.Links.schema, "look": Dash.schema, "virt": virtstore.Virt.schema, "meraki": merakistore.Store.schema, "created": time.time(), "host": socket.gethostname(), "name": settings.current()["site_name"], "kind": kind, "private": private, "files": {}, "parts": [k for k, _ in PARTS if k in files]}
                with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f, zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
                    for content in files.values():
                        for inner, value in content.items():
                            manifest["files"][inner] = _put(z, inner, value)
                    z.writestr("manifest.json", json.dumps(manifest, indent=1))
                if password:
                    with open(part, "rb") as f:
                        data = f.read(MAX_SEALED + 1)
                    sealed = seal(data, password)
                    with open(part, "wb") as f:
                        f.write(sealed)
                self.check(part, password)                 # a backup that cannot be read is worse than none
                os.replace(part, where)
            except OSError as e:
                raise UserError("the backup could not be written: %s" % (e.strerror or e))
            finally:
                for x in (part, temp, other, load, virt, cloud):
                    if x and os.path.exists(x):
                        os.unlink(x)
        self.tidy()
        return name

    def tidy(self):
        """Delete old scheduled and safety backups. What somebody made or uploaded on purpose stays; of uploads, the last few."""
        for kind, keep in (("auto", settings.current()["backup_keep"]), ("safety", KEEP_SAFETY), ("upload", KEEP_UPLOADS)):
            for x in [f for f in self.list() if f["kind"] == kind][keep:]:
                os.unlink(os.path.join(self.folder, x["name"]))

    # --- the files ----------------------------------------------------------------------------------------------------------------------

    def path(self, name):
        if not isinstance(name, str) or not NAME.match(name) or not os.path.isfile(os.path.join(self.folder, name)):
            raise UserError("that backup no longer exists")
        return os.path.join(self.folder, name)

    def list(self):
        """Newest first."""
        out = []
        for name in os.listdir(self.folder) if os.path.isdir(self.folder) else ():
            if not NAME.match(name):
                continue
            path = os.path.join(self.folder, name)
            try:
                st = os.stat(path)
                key = (name, st.st_mtime_ns, st.st_size)
                if self.seen.get(name, (None,))[0] != key:
                    self.seen[name] = (key, _glance(path))
            except OSError:
                continue
            out.append(dict(self.seen[name][1], name=name, kind=NAME.match(name).group(1), kind_text=KINDS[NAME.match(name).group(1)], size=st.st_size, time=st.st_mtime, encrypted=name.endswith(".nmb")))
        return sorted(out, key=lambda x: (-x["time"], x["name"]))

    def last(self):
        """When the last complete backup was made, by hand or by schedule."""
        return max([x["time"] for x in self.list() if x["kind"] in ("manual", "auto")] or [None], key=lambda t: t or 0)

    def upload(self, stream, length):
        """Take a file from a browser. It is only looked at when somebody opens it."""
        _, where = self._place("upload", "zip")
        if length > shutil.disk_usage(self.folder).free // 2:
            raise UserError("there is not enough free disk space for this file")
        part, begin = where + ".part", b""
        try:
            with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
                while length:
                    data = stream.read(min(length, 1 << 16))
                    if not data:
                        raise ConnectionError
                    begin = begin or data[:64]
                    f.write(data)
                    length -= len(data)
            if begin.startswith(MAGIC):
                where = where[:-3] + "nmb"
            elif not zipfile.is_zipfile(part):
                raise UserError("this is not a backup of NetMedic")
            os.replace(part, where)
        finally:
            if os.path.exists(part):
                os.unlink(part)
        self.tidy()
        return os.path.basename(where)

    # --- checking ---------------------------------------------------------------------------------------------------------------------------

    def check(self, path, password=None, folder=None):
        """Read and check a whole backup. Returns (manifest, {part: content}, notes). With `folder`, the history is unpacked there."""
        with open(path, "rb") as f:
            head = f.read(len(MAGIC))
            if head == MAGIC:
                if not password:
                    raise UserError("This backup is encrypted. Enter its password.")
                if os.path.getsize(path) > 2 * MAX_SEALED:
                    raise UserError("the file is too large")
                f = io.BytesIO(unseal(head + f.read(), password))
            f.seek(0)
            try:
                with zipfile.ZipFile(f) as z:
                    return self._check(z, folder)
            except (zipfile.BadZipFile, zipfile.LargeZipFile, EOFError, NotImplementedError, RuntimeError, ValueError) as e:
                raise UserError("The backup is damaged or not complete: %s" % str(e)[:100])

    def _check(self, z, folder):
        infos = z.infolist()
        names = [i.filename for i in infos]
        if "manifest.json" not in names:
            raise UserError("this is not a backup of NetMedic")
        if len(names) != len(set(names)) or len(names) > MAX_FILES or sum(i.file_size for i in infos) > MAX_TOTAL:
            raise UserError("the backup has too many files or is too large")
        m = json.loads(_get(z, "manifest.json").decode())
        if not isinstance(m, dict) or m.get("program") != "netmedic" or not isinstance(m.get("files"), dict) or isinstance(m.get("format"), bool) or not isinstance(m.get("format"), int) or not isinstance(m.get("created"), (int, float)) or not isinstance(m.get("version"), str):
            raise UserError("this is not a backup of NetMedic")
        if m["format"] > FORMAT:
            raise UserError("This backup was made by NetMedic %s, which is newer than this one (%s). Update NetMedic first." % (m["version"][:20], VERSION))
        if set(names) != set(m["files"]) | {"manifest.json"}:
            raise UserError("The backup is not complete: its list of contents does not fit.")
        parts, notes = {}, []
        for part, pattern in FILES.items():
            mine = [n for n in names if re.match("^" + pattern + "$", n)]
            for n in mine:
                names.remove(n)
                is_db = n in DATABASES
                target = os.path.join(folder, n[8:]) if folder and is_db else None
                size, digest, data = _digest(z, n, None if is_db else MAX_JSON, target)
                want = m["files"][n]
                if not isinstance(want, dict) or (size, digest) != (want.get("size"), want.get("sha256")):
                    raise UserError("The backup is damaged: %s is not as it was when the backup was made." % n)
                parts.setdefault(part, {})[n] = target if is_db else json.loads(data.decode())
        for part in m["parts"] if isinstance(m.get("parts"), list) else ():
            if part in ("baselines", "history"):
                parts.setdefault(part, {})                 # it was saved, and there was nothing
        if names != ["manifest.json"]:
            raise UserError("The backup contains something that does not belong there: %s" % next(n for n in names if n != "manifest.json")[:60])
        if "history" in parts and "history/" + FILE in parts["history"]:
            schema, others, look, virt, cloud = m.get("schema"), m.get("links", 1), m.get("look", 1), m.get("virt", 1), m.get("meraki", 1)
            if any(isinstance(x, bool) or not isinstance(x, int) for x in (schema, others, look, virt, cloud)) or schema > SCHEMA or others > connections.Links.schema or look > Dash.schema or virt > virtstore.Virt.schema or cloud > merakistore.Store.schema:
                raise UserError("The history in this backup was written by a newer NetMedic (%s). Update this one first." % m["version"][:20])
        return m, self._clean(parts, notes), notes

    def _clean(self, parts, notes):
        """Every value goes through the same checks as if somebody entered it now."""
        out = {}
        for part, files in parts.items():
            first = next(iter(files.values()), None)
            try:
                if part == "settings":
                    known = {r[1] for r in settings.SCHEMA}
                    strange = sorted(k for k in first if k not in known)
                    if strange:
                        notes.append("Settings that this version does not know are left out: %s." % ", ".join(k[:40] for k in strange[:10]))
                    out[part] = settings.validate({k: v for k, v in first.items() if k in known})
                elif part == "services":
                    if not all(re.match(r"^[0-9a-f]{12}$", x["id"]) for x in first):
                        raise ValueError
                    out[part] = {x["id"]: dict(profiles.validate(x), id=x["id"]) for x in first}
                elif part == "favorites":
                    out[part] = [{"command": str(x["command"]), "values": dict(x["values"]), "title": str(x["title"])[:300]} for x in first][:500]
                elif part == "alerts":
                    windows = [dict(alerts.clean_window({k: v for k, v in w.items() if k != "id"}), id=str(w["id"])[:32]) for w in first.get("windows", [])]
                    mail, hook = ({k: v for k, v in dict(first.get(k, {})).items()} for k in ("email", "webhook"))
                    out[part] = {"email": mail, "webhook": hook, "windows": windows[:alerts.MAX_WINDOWS], "link": settings.web_url(first["link"]) if first.get("link") else "", "details": first.get("details") is True}
                    self._channels(out[part], self.app.monitor.alerts)
                elif part == "accounts":
                    people = files["accounts.json"]
                    for x in people:
                        if not permissions._NAME.match(x["name"]) or x["name"].lower() == permissions.MAIN or not (x["role"] in permissions.RANK or permissions._OWN.match(x["role"])) or "hash" in x and not permissions.usable(x):
                            raise ValueError
                    ways = files.get("access.json")                                        # not in a backup of 1.5 or earlier
                    if ways is not None:
                        self.app.access.parse(self.app.access.fitting(ways)[0])
                    out[part] = {"people": {x["name"].lower(): dict({k: x[k] for k in ("name", "role") + permissions.KEPT if k in x}, **permissions.details(x)) for x in people}, "ways": ways}
                elif part == "connections":
                    out[part] = self.app.links.checked(first)
                elif part == "baselines":
                    for n, b in files.items():
                        if b["id"] != n[10:22] or not isinstance(b["name"], str) or not isinstance(b["config"], dict) or not isinstance(b["measured"], dict) or isinstance(b["created"], bool) or not isinstance(b["created"], (int, float)):
                            raise ValueError
                    out[part] = {b["id"]: b for b in files.values()}
                elif part == "devices":
                    x = files["devices.json"]
                    out[part] = {"devices": [_device(d) for d in x["devices"]][:devices.MAX_DEVICES], "log": [_log(x) for x in x["log"]], "net": [_net(n) for n in x.get("net", [])], "remarks": lookbackup.remarks(files[lookbackup.REMARKS]) if lookbackup.REMARKS in files else None}
                elif part in lookbackup.FILES:
                    out[part] = lookbackup.clean(part, first, notes)
                elif part == "terminal":
                    out[part] = termstore.TermStore.checked(first)
                elif part == "sites":
                    rows = files.get("sites.json", [])
                    for r in rows:
                        if not 0 < r["id"] < 10 ** 9 or not r["name"].strip() or len(r["name"]) > 60 or len(r["text"]) > 200 or len(r["department"]) > 60 or "key" in r and not re.match(r"^[0-9a-f]{64}$", r["key"]):
                            raise ValueError
                    out[part] = {"sites": {r["id"]: r for r in rows}, "reporting": files.get("reporting.json")}
                    c = out[part]["reporting"]
                    if c and (set(c) != set(sites.KEPT) or not re.match(r"^[0-9a-f]{64}$", c["key"]) or not settings.web_url(c["address"])):
                        raise ValueError
                else:
                    for n, r in files.items():
                        if n.startswith("history/runs/") and (r["id"] != n[13:29] or not isinstance(r["started"], (int, float)) or not isinstance(r["title"], str)):
                            raise ValueError
                    out[part] = files
            except UserError as e:
                raise UserError("The part \"%s\" of the backup is not valid: %s." % (dict(PARTS)[part], str(e).rstrip(".")))
            except (KeyError, TypeError, ValueError, AttributeError):
                raise UserError("The part \"%s\" of the backup is not valid." % dict(PARTS)[part])
        return out

    def _channels(self, wanted, now):
        """The email and webhook settings as they will be: with their own secrets, else with those that are used now for the same server."""
        out, missing = {}, []
        for name, clean, base in (("email", alerts.clean_email, alerts.EMAIL), ("webhook", alerts.clean_webhook, alerts.WEBHOOK)):
            c = dict(base, **{k: v for k, v in wanted[name].items() if k != "left_out"})
            left = wanted[name].get("left_out", [])
            mine = getattr(now, name)
            same = name == "webhook" or (mine["host"], mine["user"]) == (c["host"], c["user"])
            for key in left if isinstance(left, list) else ():
                if key in ("password", "url", "secret") and key in base:
                    c[key] = mine[key] if same else ""
            if c["on"] and ("password" in left and not c.get("password") or "url" in left and not c.get("url")):
                c["on"] = False
                missing.append(name)
            out[name] = clean(c, dict(base, **{k: c[k] for k in ("host", "user", "password") if k in base}) if name == "email" else dict(base, url=c["url"], secret=c["secret"]))
        return out, missing

    # --- what would change -----------------------------------------------------------------------------------------------------------------------------

    def preview(self, name, password=None):
        """What is in a backup and what each part would change, without changing anything."""
        folder = tempfile.mkdtemp(prefix="check-", dir=self.folder)
        try:
            m, parts, notes = self.check(self.path(name), password, folder)
            old = self._old_history(parts, folder)
            now = self.collect(False, True)
            now = self._clean({k: v for k, v in now.items()}, [])
            rows = [dict({"part": k, "label": l}, **self._compare(k, parts[k], now.get(k), old)) for k, l in PARTS if k in parts]
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        return {"name": name, "created": m["created"], "version": m["version"], "this_version": VERSION, "host": str(m.get("host"))[:100], "site_name": str(m.get("name") or "")[:60], "private": m.get("private") is True, "parts": rows, "notes": notes}

    def _old_history(self, parts, folder):
        """Open the history of the backup as NetMedic would do it after the restore: an older one is upgraded in the temporary folder."""
        if not (parts.get("history") or {}).get("history/" + FILE):
            return None
        try:
            s = Store(folder)
        except StoreError as e:
            raise UserError("The history in the backup cannot be used: %s" % e)
        try:
            if s.note_text:
                raise UserError("The history in the backup is damaged.")
            if "history/" + connections.FILE in parts["history"]:
                other = connections.Links(folder)
                damaged = other.note_text
                other.close()
                if damaged:
                    raise UserError("The history in the backup is damaged.")
            if lookbackup.HISTORY in parts["history"]:
                load = Dash(folder)
                damaged = load.note_text
                load.close()
                if damaged:
                    raise UserError("The history in the backup is damaged.")
            if CLOUD in parts["history"]:
                cloud = merakistore.Store(folder)
                damaged = cloud.note_text
                cloud.close()
                if damaged:
                    raise UserError("The history in the backup is damaged.")
            if VIRT in parts["history"]:
                virt = virtstore.Virt(folder)
                damaged = virt.note_text
                virt.close()
                if damaged:
                    raise UserError("The history in the backup is damaged.")
            r = s.one("SELECT min(start) AS a, max(end) AS b FROM span")
            return {"from": r["a"], "to": r["b"], "incidents": s.one("SELECT count(*) AS n FROM cases")["n"]}
        finally:
            s.close()

    def _compare(self, part, new, now, old):
        lines, warn = [], []
        lists = lambda add, change, gone: ["Added: %s" % _names(add)] * bool(add) + ["Changed: %s" % _names(change)] * bool(change) + ["Removed: %s" % _names(gone)] * bool(gone)
        if part == "settings":
            labels = {r[1]: r[4] for r in settings.SCHEMA}
            have = settings.current()
            lines = ["%s: %s, now %s" % (labels[k], _show(v), _show(have[k])) for k, v in new.items() if v != have[k]]
        elif part in ("services", "accounts", "baselines"):
            ways, now = new.get("ways") if part == "accounts" else None, now or {}
            if part == "accounts":
                new, now = new["people"], now["people"]
            fields = lambda x, y: set(x) | (set(y) & set(permissions.DETAILS) if ways is not None else set())
            lines = lists([x["name"] for k, x in new.items() if k not in now and (part != "accounts" or "hash" in x)], [x["name"] for k, x in new.items() if k in now and any(now[k].get(f) != x.get(f) for f in fields(x, now[k]))], [x["name"] for k, x in now.items() if k not in new])
            if part == "accounts":
                lost = [x["name"] for k, x in new.items() if k not in now and "hash" not in x]
                warn += ["These accounts have to be added again by hand, because the backup does not contain their passwords: %s" % _names(lost)] * bool(lost)
            if ways is not None:
                access = self.app.access
                content, missing = access.fitting(ways)
                content = access.parse(content)
                a, b = content["roles"], access.roles
                lines += lists(["role " + r["name"] for k, r in a.items() if k not in b], ["role " + r["name"] for k, r in a.items() if k in b and b[k] != r], ["role " + r["name"] for k, r in b.items() if k not in a])
                lines += [text for k, text in WAYS.items() if content[k] != getattr(access, k)]
                warn += ["%s will be turned off until you enter its %s again, because the backup does not contain it." % (WAYS[x], "password" if x == "directory" else "client secret") for x in missing]
        elif part == "favorites":
            lines = ["%d favorites, now %d" % (len(new), len(now or []))] if new != now else []
        elif part == "alerts":
            channels, missing = self._channels(new, self.app.monitor.alerts)
            have = self.app.monitor.alerts
            lines = ["%s: %s" % (label, "turned on" if channels[k]["on"] else "turned off" if getattr(have, k)["on"] else "changed") for k, label in (("email", "Email"), ("webhook", "Webhook")) if channels[k] != getattr(have, k)]
            titles = lambda w: {x["id"]: x for x in w}
            a, b = titles(new["windows"]), titles(have.windows)
            lines += lists(["maintenance window " + x["name"] for k, x in a.items() if k not in b], ["maintenance window " + x["name"] for k, x in a.items() if k in b and b[k] != x], ["maintenance window " + x["name"] for k, x in b.items() if k not in a])
            lines += ["Address of the pages in messages"] * ((new["link"], new["details"]) != (have.link, have.details))
            warn += ["The %s will be turned off until you enter %s again, because the backup does not contain it." % ("email" if x == "email" else "webhook", "its password" if x == "email" else "its address") for x in missing]
        elif part == "connections":
            links, now = self.app.links, now or {"links": [], "agents": [], "ports": []}
            if new.get("left_out"):                        # these stay as they are
                now = dict(now, **{k: [r for r in now.get(k, []) if r["field"] not in new["left_out"]] for k in ("facts", "ignored")})
            stay = {x.name for x in links.virtual.all()} if links.virtual and "virtual" not in new else ()          # a backup from before 1.12.0 does not know them
            stay = set(stay) | ({"meraki", "wazuh"} - set(new["services"]))          # neither does one from before 1.13.0 know Cisco Meraki
            for x in links.all():
                stored = new["services"].get(x.name)
                if x.name not in stay and (stored is not None or os.path.exists(x.path)):
                    then = x.fitting(stored or {})[0]
                    lines += ["%s: %s" % (x.title, "turned on" if then["on"] and not x.on else "turned off" if x.on and not then["on"] else "changed")] * x.differs(stored or {})
            fresh = [k for k in new["services"] if not links.named(k)]
            lines += ["%s: new" % links.meant(k, new["services"][k]).title for k in fresh]
            if "virtual" in new and new["virtual"] != now.get("virtual"):
                lines.append("Policies of the backups of guests, and which guest has which: changed")
            lines += ["%s: %d, now %d" % (words, len(new[k]), len(now.get(k, []))) for k, words in (("links", "Devices joined with entries of other systems"), ("agents", "Devices read with SNMP"), ("ports", "Ports with settings of their own"), ("facts", "Information about devices from GLPI"), ("ignored", "Differences to GLPI left as they are")) if k in new and [dict(r, time=0, synced=0) for r in new[k]] != [dict(r, time=0, synced=0) for r in now.get(k, [])]]
            warn += ["%s: %s to be entered again, because the backup does not contain %s." % (name, "%d passwords or tokens have" % len(m) if len(m) > 1 else "a password or token has", "them" if len(m) > 1 else "it") for name, m in links.missing(new).items()]
        elif part == "devices":
            a, b = {d["id"]: d for d in new["devices"]}, {d["id"]: d for d in (now or {"devices": []})["devices"]}
            differ = lambda x, y: any(x[f] != y[f] for f in devices.FIELDS + ("state",))
            lines = lists([d["name"] for k, d in a.items() if k not in b], [d["name"] for k, d in a.items() if k in b and differ(d, b[k])], [d["name"] for k, d in b.items() if k not in a])
            if (now or {}).get("log", []) != new["log"]:
                lines.append("Maintenance history: %d entries, now %d" % (len(new["log"]), len((now or {}).get("log", []))))
            have = (now or {}).get("remarks") or []
            if new["remarks"] is not None and new["remarks"] != have:
                lines.append("Notes about devices: %d, now %d" % (len(new["remarks"]), len(have)))
        elif part == "terminal":
            a, b = ({r["id"]: r for r in (x or {"connections": []})["connections"]} for x in (new, now))
            lines = lists([r["name"] for k, r in a.items() if k not in b], [r["name"] for k, r in a.items() if k in b and any(r[f] != b[k][f] for f in r if f != "changed")], [r["name"] for k, r in b.items() if k not in a])
            lines += ["%s: %d, now %d" % (words, len(new[k]), len((now or {}).get(k, []))) for k, words in (("credentials", "Logins"), ("presets", "Presets")) if [(r["id"], r["name"]) for r in new[k]] != [(r["id"], r["name"]) for r in (now or {}).get(k, [])]]
            lost = self.app.terminal.db().lost(new)
            warn += ["These logins have to be entered again, because the backup does not contain them or they were made with another key: %s" % _names(lost)] * bool(lost)
        elif part in lookbackup.FILES:
            three, more, warn = lookbackup.compare(part, new, now)
            lines = lists(*three) + more
        elif part == "sites":
            a, b = new["sites"], (now or {"sites": {}})["sites"]
            lines = lists([r["name"] for k, r in a.items() if k not in b], [r["name"] for k, r in a.items() if k in b and any(r[f] != b[k][f] for f in r if f != "created")], [r["name"] for k, r in b.items() if k not in a])
            fresh = [r["name"] for k, r in a.items() if k not in b and "key" not in r]
            warn += ["These locations need a new connection code, because the backup does not contain their keys: %s" % _names(fresh)] * bool(fresh)
            gone = [r["name"] for k, r in b.items() if k not in a]
            warn += ["With a location, its incidents and calendar are deleted: %s" % _names(gone)] * bool(gone)
        else:
            runs = sum(1 for n in new if n.startswith("history/runs/"))
            if old:
                have = self.app.monitor.store.one("SELECT min(start) AS a, max(end) AS b FROM span") if self.app.monitor.store else {"a": None, "b": None}
                show = lambda a, b: "from %s to %s" % (_day(a), _day(b)) if a else "nothing"
                lines.append("The recorded history is replaced: %s, now %s" % (show(old["from"], old["to"]), show(have["a"], have["b"])))
                if "history/" + connections.FILE in new:
                    lines.append("The recorded traffic of ports, traps and tickets are replaced as well")
                if VIRT in new:
                    lines.append("The recorded history of clusters, guests, Ceph and backups is replaced as well")
                if CLOUD in new:
                    lines.append("The recorded history of Cisco Meraki is replaced as well")
                if lookbackup.HISTORY in new:
                    lines.append("The recorded processor and memory load of devices is replaced as well")
                warn.append("Everything that was recorded after the backup is lost, unless you restore the safety backup.")
            lines.append("%d stored runs, now %d" % (runs, sum(1 for j in self.app.jobs.values() if j.ended)))
        return {"changes": lines[:100], "warnings": warn}

    # --- restoring -----------------------------------------------------------------------------------------------------------------------------------------

    def restore(self, name, wanted, password, who):
        """Restore some parts of a backup, after a safety backup. If that fails half way, the state from before is put back."""
        if not isinstance(wanted, list) or not wanted or any(p not in dict(PARTS) for p in wanted):
            raise UserError("choose at least one part to restore")
        path = self.path(name)
        folder = tempfile.mkdtemp(prefix="restore-", dir=self.folder)
        try:
            m, parts, _ = self.check(path, password, folder)
            lacking = [dict(PARTS)[p] for p in wanted if p not in parts]
            if lacking:
                raise UserError("this backup does not contain: %s" % _names(lacking))
            self._old_history({"history": parts["history"]} if "history" in wanted else {}, folder)
            safety = self.make("safety", "history" in wanted, True)
            try:
                self._apply({k: v for k, v in parts.items() if k in wanted})
            except Exception as e:
                journal.trouble("restoring a backup")
                try:
                    again = os.path.join(folder, "undo")
                    os.mkdir(again)
                    _, before, _ = self.check(self.path(safety), None, again)
                    self._old_history({"history": before["history"]} if "history" in wanted else {}, again)
                    self._apply({k: v for k, v in before.items() if k in wanted})
                except Exception:
                    journal.trouble("undoing a restore")
                    raise UserError("The restore failed (%s), and the state from before could not be put back completely. Restore the backup %s." % (e, safety))
                raise UserError("The restore failed, and everything was put back as it was: %s" % e)
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        store, now = self.app.monitor.store, time.time()
        if store:
            notices.add(store, now, "backup", "healthy", "A backup was restored", "%s restored the backup of %s: %s. The state from before is kept as a safety backup." % (who, _day(m["created"], True), ", ".join(dict(PARTS)[p] for p in wanted)), link="#/settings/backup", technical=True)
        journal.note("backup", "%s restored %s (%s)" % (who, name, ", ".join(wanted)), "info")
        return {"safety": safety, "parts": wanted}

    def _apply(self, parts):
        app, monitor = self.app, self.app.monitor
        with monitor.lock:
            if "history" in parts:
                before = lookbackup.before_history(app)
                self._replace_history(parts["history"])
                if "history/" + FILE in parts["history"]:
                    lookbackup.after_history(app, before, parts["history"].get(lookbackup.HISTORY))
            store = monitor.store
            if ("devices" in parts or "sites" in parts) and not store:
                raise UserError(monitor.problem or "there is no history file")
            steps = []
            if "devices" in parts:
                steps += _rows("device", parts["devices"]["devices"], DEVICE) + _rows("device_log", parts["devices"]["log"], ("device", "time", "author", "text")) + _rows("device_net", parts["devices"]["net"], NET)
            if "sites" in parts:
                have = {r["id"]: r for r in store.all("SELECT * FROM site")}
                for key in set(have) - set(parts["sites"]["sites"]):
                    monitor.sites.remove(key)
                for key, r in parts["sites"]["sites"].items():
                    if key in have:
                        steps.append(("UPDATE site SET name = ?, text = ?, department = ?, key = ? WHERE id = ?", (r["name"], r["text"], r["department"], r.get("key") or have[key]["key"], key)))
                    else:
                        steps.append(("INSERT INTO site (id, name, text, department, key, created) VALUES (?, ?, ?, ?, ?, ?)", (key, r["name"], r["text"], r["department"], r.get("key") or secrets.token_hex(32), r["created"])))
                steps = [("UPDATE site SET name = 'x' || id", ())] + steps if have else steps          # so that two locations can exchange their names
            if steps:
                store.write(*steps)
            lookbackup.apply(app, parts)
            if "sites" in parts and parts["sites"]["reporting"]:
                write_json(monitor.sites.path, parts["sites"]["reporting"])
                monitor.sites.load()
        if "settings" in parts:
            write_json(os.path.join(self.data, "settings.json"), {k: v for k, v in parts["settings"].items() if v != settings.DEFAULTS[k]})
        if "services" in parts:
            profiles._store(self.data, parts["services"])
        if "favorites" in parts:
            write_json(os.path.join(self.data, "favorites.json"), parts["favorites"])
        if "alerts" in parts:
            a = monitor.alerts
            channels, _ = self._channels(parts["alerts"], a)
            with a.lock:
                a._save(windows=parts["alerts"]["windows"], link=parts["alerts"]["link"], details=parts["alerts"]["details"], **channels)
        if "accounts" in parts:
            ways = parts["accounts"]["ways"]
            if ways is not None:
                app.access.replace(ways)
            for name in app.accounts.replace(parts["accounts"]["people"], ways is None):
                app.signin.end_all(name)
            app.signin.look_again_soon()
        if "connections" in parts:
            app.links.restore(parts["connections"])
        if parts.get("history", {}).get(CLOUD):            # after the connection: another address there means that everything known before is forgotten
            app.links.services["meraki"].swap(parts["history"][CLOUD])
        if "terminal" in parts:
            app.terminal.db().replace(parts["terminal"])
        if "baselines" in parts:
            folder = app.baselines.folder
            os.makedirs(folder, mode=0o700, exist_ok=True)
            for b in parts["baselines"].values():
                write_json(os.path.join(folder, b["id"] + ".json"), b)
            for b in app.baselines.list():
                if b["id"] not in parts["baselines"]:
                    app.baselines.delete(b["id"])
        app.reload()

    def _replace_history(self, files):
        """Put the history of the backup in the place of the present one. Devices, locations and the journal of now stay."""
        app, monitor, now = self.app, self.app.monitor, time.time()
        new = files.get("history/" + FILE)
        if new:
            old = monitor.store
            keep = {t: old.all("SELECT * FROM " + t) for t in ("device", "device_log", "device_net", "site", "log")} if old else {}
            s = Store(os.path.dirname(new))
            try:
                steps = [("UPDATE message SET next = NULL WHERE next IS NOT NULL", ()), ("UPDATE incident SET cleared = ifnull(cleared, ?), noticed = ifnull(noticed, ?)", (now, now))]          # old problems are not told again
                for t, rows in keep.items():
                    steps += _rows(t, rows, list(rows[0])) if rows else [("DELETE FROM " + t, ())]
                if old:
                    steps += [("DELETE FROM %s WHERE site != 0 AND site NOT IN (SELECT id FROM site)" % t, ()) for t in ("cases", "day", "notice")]
                s.write(*steps)
            finally:
                s.close()
            monitor.swap(new)
            other = files.get("history/" + connections.FILE)
            if other:
                app.links.swap(other)
            else:
                app.links.other_history()
            if files.get(VIRT):
                app.links.virtual.swap(files[VIRT])
        folder = app.history.folder
        for n, r in files.items():
            if n.startswith("history/runs/"):
                write_json(os.path.join(folder, n[13:]), r)
        for n in os.listdir(folder):
            job = app.jobs.get(n[:-5])
            if n.endswith(".json") and "history/runs/" + n not in files and not (job and not job.ended):
                os.unlink(os.path.join(folder, n))

    # --- by schedule ------------------------------------------------------------------------------------------------------------------------------------------------

    def due(self, s, now):
        """When the next scheduled backup is due, or None."""
        if not s["backup_every"]:
            return None
        hour, minute = [int(x) for x in s["backup_time"].split(":")]
        last = max([x["time"] for x in self.list() if x["kind"] == "auto"] or [0])
        d, weekly = localtime.parts(now), s["backup_every"] == 7
        moment = localtime.moment(d.year, d.month, d.day - (d.weekday() if weekly else 0), hour, minute)
        if moment > now:
            moment = localtime.moment(d.year, d.month, d.day - (d.weekday() + 7 if weekly else 1), hour, minute)
        if last < moment:
            return max(moment, self.next_try)
        d = localtime.parts(moment)
        return localtime.moment(d.year, d.month, d.day + s["backup_every"], hour, minute)

    def tick(self, s, now):
        """Called by the monitoring every few seconds, also when nothing is watched."""
        if s["backup_every"] and not self.running and now >= self.next_try:
            when = self.due(s, now)
            if when and when <= now:
                self.running = True
                threading.Thread(target=self._scheduled, args=(s,), daemon=True).start()
            else:
                self.next_try = now + 60                    # the folder is not read every second

    def _scheduled(self, s):
        try:
            self.make("auto", s["backup_history"])
            self.error, self.next_try = None, 0.0
        except Exception as e:
            now, self.next_try = time.time(), time.time() + RETRY
            self.error = str(e) if isinstance(e, UserError) else type(e).__name__
            journal.note("backup", self.error)
            if self.app.monitor.store:
                try:
                    notices.add(self.app.monitor.store, now, "backup", "problem", "The scheduled backup failed", "%s NetMedic tries again in an hour." % (self.error.rstrip(".") + "."), link="#/settings/backup", tag="backup:failed:" + time.strftime("%Y-%m-%d"), technical=True)
                except UserError:
                    pass
        finally:
            self.running = False

    def view(self):
        s, now = settings.current(), time.time()
        return {"now": now, "files": self.list(), "folder": self.folder, "parts": PARTS, "encryption": bool(Fernet), "last": self.last(), "next": self.due(s, now), "error": self.error, "running": self.running, "every": s["backup_every"], "keep": s["backup_keep"]}


# --- small helpers -------------------------------------------------------------------------------------------------------------------------------------------------------

def _put(z, name, value):
    """Write one file into the zip: JSON, or the file at a path. Returns its size and checksum."""
    h, size = hashlib.sha256(), 0
    with z.open(zipfile.ZipInfo(name, time.localtime()[:6]), "w", force_zip64=True) as out:
        if isinstance(value, str):
            with open(value, "rb") as f:
                while True:
                    data = f.read(1 << 20)
                    if not data:
                        break
                    h.update(data)
                    size += len(data)
                    out.write(data)
        else:
            data = json.dumps(value, indent=1).encode()
            h.update(data)
            size = len(data)
            out.write(data)
    return {"size": size, "sha256": h.hexdigest()}


def _digest(z, name, limit, target):
    """(size, checksum, content or None). It stops at the limit, whatever the file claims about its size."""
    h, size, parts = hashlib.sha256(), 0, []
    out = open(target, "wb") if target else None
    try:
        with z.open(name) as f:
            while True:
                data = f.read(1 << 20)
                if not data:
                    break
                size += len(data)
                if size > (limit or MAX_TOTAL):
                    raise UserError("the backup is too large")
                h.update(data)
                if out:
                    out.write(data)
                elif limit:
                    parts.append(data)
    finally:
        if out:
            out.close()
            os.chmod(target, 0o600)
    return size, h.hexdigest(), b"".join(parts) if limit else None


def _get(z, name):
    return _digest(z, name, MAX_JSON, None)[2]


def _glance(path):
    """What the list shows of a backup, without checking all of it."""
    try:
        with zipfile.ZipFile(path) as z:
            m = json.loads(_get(z, "manifest.json").decode())
        return {"version": str(m["version"])[:20], "created": float(m["created"]), "history": "history" in m["parts"], "private": m["private"] is True, "readable": True}
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile, NotImplementedError, RuntimeError, UserError):
        return {"version": None, "created": None, "history": None, "private": None, "readable": path.endswith(".nmb")}


def _forget_secrets(path, private):
    """The keys of the locations are not in the history of a backup; they have a part of their own. Names in GLPI can contain who uses a device, so without a password they stay out, too."""
    import sqlite3
    db = sqlite3.connect(path)
    try:
        db.execute("PRAGMA secure_delete = ON")
        db.execute("UPDATE site SET key = ''")
        if not private and db.execute("SELECT 1 FROM sqlite_master WHERE name = 'trail_state'").fetchone():          # the next synchronization reads it again, and reports nothing as new
            db.execute("DELETE FROM trail_state WHERE source = 'glpi'")
            db.execute("DELETE FROM trail WHERE source = 'glpi' AND (kind = 'name' OR device IS NULL)")
        db.commit()
        db.execute("VACUUM")
    finally:
        db.close()


def _forget_users(path):
    """Who is signed in at a device of the network is not in a backup without a password either, and neither are the copies of the configuration."""
    import sqlite3
    db = sqlite3.connect(path)
    try:
        db.execute("PRAGMA secure_delete = ON")
        db.execute("UPDATE client SET user = ''")
        for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name IN ('conf', 'conf_log', 'conf_read', 'conf_key', 'conf_wish')").fetchall():
            db.execute("DELETE FROM " + t)
        db.commit()
        db.execute("VACUUM")
    finally:
        db.close()


def _forget_people(path):
    """Who uses which device is not in the history of a backup without a password. What was read from GLPI comes back with the next synchronization."""
    import sqlite3
    db = sqlite3.connect(path)
    try:
        db.execute("PRAGMA secure_delete = ON")
        db.execute("DELETE FROM remote WHERE service = 'glpi'")
        for table in ("fact", "enrich", "ignored"):
            db.execute("DELETE FROM %s WHERE field IN ('user', 'text')" % table)
        db.commit()
        db.execute("VACUUM")
    finally:
        db.close()


def _format(links, history, look=None):
    """The oldest format that can hold this, so that a version before can still read a backup without anything new in it."""
    if look:
        return 4
    if links is None:
        return 3 if history else 2
    new = "glpi" in links["services"] or links.get("facts") or links.get("ignored") or "skip" in links["services"].get("netbox", {})
    return 4 if new else 3


def _rows(table, rows, fields):
    return [("DELETE FROM " + table, ())] + [("INSERT INTO %s (%s) VALUES (%s)" % (table, ", ".join(fields), ", ".join("?" * len(fields))), [r[f] for f in fields]) for r in rows]


def _device(d):
    plan = json.loads(d["schedule"]) if d["schedule"] else None
    c = devices.clean({f: bool(d[f]) if f in ("important", "tell") else plan if f == "schedule" else d[f] for f in devices.FIELDS})
    out = dict(d, **{f: json.dumps(c[f]) if f == "schedule" and c[f] else c[f] for f in devices.FIELDS})
    if isinstance(d["id"], bool) or not isinstance(d["id"], int) or d["state"] not in ("known", "new", "ignored") or d["source"] not in ("manual", "csv", "found", "zabbix", "netbox", "glpi") or any(isinstance(d[k], bool) or not isinstance(d[k], (int, float, type(None))) for k in ("created", "first", "last")) or not isinstance(d["ip"], (str, type(None))):
        raise ValueError
    return {k: out[k] for k in DEVICE}


def _net(x):
    if isinstance(x["device"], bool) or not isinstance(x["device"], int) or any(isinstance(x[k], bool) or not isinstance(x[k], (int, float) + ((type(None),) if k == "time" else ())) for k in ("born", "time")) or not isinstance(x["given"], str) or len(x["given"]) > 60 or not isinstance(x["url"], str) or len(x["url"]) > 300 or x["url"] and not x["url"].startswith(("http://", "https://")):
        raise ValueError
    return {k: x[k] for k in NET}


def _log(x):
    if isinstance(x["time"], bool) or not isinstance(x["device"], int) or not isinstance(x["time"], (int, float)) or not isinstance(x["author"], str) or not isinstance(x["text"], str) or len(x["text"]) > 2000:
        raise ValueError
    return {k: x[k] for k in ("device", "time", "author", "text")}


def _names(names):
    return ", ".join(names[:15]) + (" and %d more" % (len(names) - 15) if len(names) > 15 else "")


def _show(v):
    return "on" if v is True else "off" if v is False else "nothing" if v in ("", []) else ", ".join(map(str, v))[:100] if isinstance(v, list) else str(v)[:100]


def _day(t, clock=False):
    return localtime.parts(t).strftime("%d %b %Y" + (", %H:%M" if clock else "")).lstrip("0") if t else "-"
