"""The Live Terminal: who may do what, the open sessions, and the one stream that keeps a page up to date.

Guided diagnostics are for everybody who may run guided tests, also over plain HTTP. SSH is for administrators, over HTTPS
only, to known private devices through shared connections or Quick SSH. Optional Local Shell uses a companion PTY.
The companion network requires separate egress controls.
"""
import base64
import hashlib
import ipaddress
import json
from pathlib import Path
import re
import secrets
import subprocess
import threading
import time

from . import guided, permissions, ready, settings, shellbridge, sshclient, termstore
from .core import UserError
from .permissions import allowed
from .sshclient import NEWS, Client
from .store import StoreError

ROOT = Path("/etc/netmedic-ssh")                         # connections that the owner of the server has put there; see LIVE-TERMINAL.md
PRIVATE = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
MOST, MOST_EACH, KEEP_ENDED, PAGE_ID = 16, 8, 60, re.compile(r"^[0-9a-f]{32}$")
WHY = {"ended": "The device has ended the session.", "lost": "The connection to the device was lost, or the sign-in did not work. To see at which step it fails, use Test under Live Terminal \u2192 Connections.", "closed": "Closed.", "idle": "Closed, because nothing was typed for too long.", "longest": "Closed, because the longest time for a session is over.",
       "page": "Closed, because its page was gone for too long.", "signout": "Closed, because you are not signed in any more.", "changed": "Closed, because the connection, the device or your permissions were changed.", "terminated": "An administrator has ended this session.", "off": "Closed, because the server of NetMedic was stopped."}


def target(app, who, key):
    """(address, its row in the list of devices). 0 is the server of NetMedic, which only guided diagnostics may ask."""
    if type(key) is not int or not 0 <= key < 2 ** 63:
        raise UserError("Invalid device.")
    if not key:
        return "127.0.0.1", None
    if not allowed(who, "devices") or not app.monitor.store:
        raise UserError("Device access required.")
    row = app.monitor.store.one("SELECT id, name, ip, address, created FROM device WHERE id = ? AND state = 'known'", key)
    ip = row and address_of(row)
    if not ip:
        raise UserError("Choose a known device with a private IPv4 address.")
    return ip, row


def address_of(row):
    try:
        ip = ipaddress.IPv4Address(row["ip"] or row["address"])
    except ValueError:
        return None
    return str(ip) if any(ip in n for n in PRIVATE) else None


def administrator(who):
    return who["role"] == permissions.ADMINISTRATOR and allowed(who, "accounts") and allowed(who, "devices") and who.get("here", True)


# --- connections that the owner of the server keeps in a folder ---------------------------------------------------------------

def profiles(who, key, ip):
    """{name: profile} for one device: those that name this administrator."""
    if not key or not administrator(who):
        return {}
    try:
        data = json.loads((ROOT / "profiles.json").read_text())
        return {p["name"]: p for p in data if p["device"] == key and p["ip"] == ip
                and isinstance(p["operators"], list) and who["name"] in p["operators"]
                and re.fullmatch(r"[A-Za-z0-9_-]{1,48}", p["name"])
                and re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", p["user"]) and p["user"] != "root"
                and type(p["port"]) is int and 1 <= p["port"] <= 65535}
    except (OSError, ValueError, TypeError, KeyError):
        return {}


def folder_devices():
    try:
        return sorted({p["device"] for p in json.loads((ROOT / "profiles.json").read_text()) if type(p["device"]) is int})
    except (OSError, ValueError, TypeError, KeyError):
        return []


def command(p):
    """The arguments of ssh for such a profile. Its key has to be encrypted; ssh asks for the passphrase in the terminal."""
    key, known = ROOT / (p["name"] + ".key"), ROOT / "known_hosts"
    try:
        check = subprocess.run([sshclient.KEYGEN, "-y", "-P", "", "-f", str(key)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=5, env={"LC_ALL": "C"})
        if not check.returncode or b"incorrect passphrase" not in check.stderr:
            raise UserError("Use an encrypted OpenSSH private key with permissions 0600.")
        if not known.is_file() or key.stat().st_mode & 0o077:
            raise UserError("Check known_hosts and key permissions (0600).")
    except (subprocess.TimeoutExpired, ValueError, OSError) as e:
        raise UserError("Check the SSH installation, encrypted key and host configuration.") from e
    return sshclient.arguments(p["ip"], p["port"], p["user"], str(known), pty=p.get("pty") is not False, auth="key", key=str(key))


ONLY = "SSH is only for administrators who may see the accounts and the devices"


class Terminal:
    def __init__(self, app):
        self.app, self.lock, self.sessions, self.pages, self.tools = app, threading.Lock(), {}, {}, {}
        self.opening, self.reaping, self.found, self.testing = [], False, {}, threading.BoundedSemaphore(3)
        self.store, self.problem = None, None
        self.reload()

    def reload(self):
        try:
            self.store = self.store or termstore.TermStore(self.app.data)
            self.problem = self.store.note_text
        except (StoreError, OSError) as e:
            self.problem = str(e)

    def db(self):
        if not self.store:
            raise UserError("the connections cannot be opened: %s" % self.problem)
        return self.store

    # --- who may what ------------------------------------------------------------------------------------------------------------

    def entry(self, who):
        """Raises UserError unless this person may use the Live Terminal at all."""
        if not settings.current()["terminal"] or not who.get("here", True) or not allowed(who, "solve"):
            raise UserError("Live Terminal is disabled. See Settings → Server → Diagnostics.")

    def ssh(self, who, secure):
        if not administrator(who):
            raise UserError(ONLY)
        if not secure:
            raise UserError("SSH needs HTTPS: over HTTP, others in the network could read passwords and everything that you type. Live Terminal → SSH setup shows what to do. Guided diagnostics work without it.")

    def entitled(self, who, ref):
        """Everything that decides about a session, or UserError. A running session is ended as soon as any of it is different."""
        s = settings.current()
        if not s["terminal"] or not administrator(who):
            raise UserError(ONLY)
        if isinstance(ref, str) and ref.startswith("host:"):
            for key in folder_devices():
                try:
                    ip, row = target(self.app, who, key)
                except UserError:
                    continue
                p = profiles(who, key, ip).get(ref[5:])
                if p:
                    sshclient.refuse(ip, s["terminal_blocked"])
                    return {"ip": ip, "device": key, "device_name": row["name"], "name": p["name"], "user": p["user"], "port": p["port"], "folder": p}
            raise UserError("No approved SSH profile.")
        if not s["terminal_ssh"]:
            raise UserError("Saved SSH connections are turned off. See Settings → Server → Diagnostics.")
        if ref == "shell":
            if not s["terminal_shell"] or not shellbridge.available():
                raise UserError("Local Shell requires the shell companion and the Local Shell setting.")
            return dict(name="Local Shell", device=0, device_name="Isolated container", ip="", user="shell", local=True)
        if isinstance(ref, str) and ref.startswith("quick:"):
            parts = ref.split(":")
            if len(parts) != 5:
                raise UserError("Invalid Quick SSH destination.")
            _, key, requested, user, port = parts
            if not re.fullmatch(r"[1-9][0-9]{0,18}", key) or not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535:
                raise UserError("Choose a device and a port from 1 to 65535.")
            if not termstore.USER.fullmatch(user) or user.lower() == "root":
                raise UserError("Use a non-root SSH account.")
            ip, row = target(self.app, who, int(key))
            if requested != ip:
                raise UserError("Device address changed. Select it again.")
            sshclient.refuse(ip, s["terminal_blocked"])
            return dict(name="Quick SSH", device=int(key), device_name=row["name"], ip=ip,
                        user=user, port=int(port), quick=True, born=row["created"])
        c = self.db().connection(ref)
        if not c or not termstore.in_list(who, c["people"]):
            raise UserError("this connection does not exist, or it is not shared with you")
        ip, row = target(self.app, who, c["device"])
        if row["created"] != c["born"]:
            raise UserError("the device of this connection was deleted; choose the device again")
        sshclient.refuse(ip, s["terminal_blocked"])
        login = self.db().credential(who, c["credential"]) if c["credential"] else None
        return {"ip": ip, "device": c["device"], "device_name": row["name"], "name": c["name"], "user": c["user"], "port": c["port"], "connection": {k: c[k] for k in ("id", "port", "user", "hostkey", "idle", "longest")}, "login": login and {k: login[k] for k in ("id", "kind", "secret")}}

    def owner(self, handler, who):
        return termstore.person_of(who), hashlib.sha256((handler._token() or "").encode()).hexdigest()

    # --- requests ------------------------------------------------------------------------------------------------------------------

    def handle(self, handler, who, body):
        if body.get("action") in ("ready", "https") and administrator(who):          # explains, and works while everything is still turned off
            r = ready.check(self.app, handler, body.get("scheme"))
            return r if body["action"] == "ready" else ready.files(body.get("name"), body.get("port", 443), body.get("public") is True, r["own_network"], r["port"])
        self.entry(who)
        action, secure = body.get("action"), self.app.secure or handler.over_https()
        f = {"info": self.info, "run": self.run, "preset": self.save_preset, "preset-delete": self.drop_preset}.get(action) if isinstance(action, str) else None
        if f:
            return f(handler, who, body, secure)
        f = {"connections": self.manager, "sessions": self.active, "terminate": self.terminate, "close": self.close}.get(action) if isinstance(action, str) else None
        if f and administrator(who):
            return f(handler, who, body, secure)
        self.ssh(who, secure)
        f = {"open": self.open, "input": self.input, "resize": self.resize, "connection": self.save_connection, "connection-delete": self.drop_connection, "favorite": self.favorite, "login": self.save_login, "login-delete": self.drop_login,
             "test": self.test, "trust": self.trust}.get(action) if isinstance(action, str) else None
        if not f:
            raise UserError("Invalid operation.")
        return f(handler, who, body, secure)

    def info(self, handler, who, body, secure):
        key, s, admin = body.get("device", 0), settings.current(), administrator(who)
        problem, ip = "", ""
        try:
            ip, _ = target(self.app, who, key)
        except UserError as e:
            if type(key) is not int or not key:
                raise
            problem = str(e)
        out = {"secure": secure, "ip": ip, "problem": problem, "tools": guided.describe(not key), "presets": guided.built_in() + (self.store.presets(who) if self.store else []), "ssh": {"may": admin, "on": s["terminal_ssh"], "installed": sshclient.installed()}, "sessions": [], "connections": []}
        if admin:
            out["ssh"]["shell"] = secure and s["terminal_ssh"] and s["terminal_shell"] and shellbridge.available()
            out["sessions"] = [x for x in self.active(handler, who, {}, secure)["sessions"] if x["own"] and not x["ended"]]
            out["connections"] = [c for c in self.shown(who) if c["device"] == key or not key]
        return out

    # --- guided diagnostics

    def run(self, handler, who, body, secure):
        key, tool = body.get("device", 0), body.get("tool")
        ip, _ = target(self.app, who, key)
        command_, values = guided.request(tool, body.get("options") or {}, ip, not key)
        page = self.page_of(handler, who, body.get("page"))
        handler.note(who, "data", "Guided terminal: " + tool, "Device %d" % key)
        if not command_:
            return {"result": guided.storage()}
        from .web import build_argv
        argv, env, saved = build_argv(command_, values, self.app.folder)
        job = self.app._launch(who, ("tool", command_, dict(values)), command=command_, argv=argv, env=env, saved=saved, folder=self.app.folder, values=values)
        with self.lock:
            self.tools = {k: v for k, v in self.tools.items() if k in self.app.jobs}
            self.tools[job.id] = tool
            page["jobs"][job.id] = 0
        sshclient.tell()
        return {"job": job.id}

    def save_preset(self, handler, who, body, secure):
        name, shared = termstore.line(body, "name", 60, True), body.get("shared") is True
        if shared and not allowed(who, "settings"):
            raise UserError("only an administrator can share a preset with everybody")
        self.db().save_preset(who, name, shared, guided.steps_of(body.get("steps")), time.time())
        return {"presets": guided.built_in() + self.store.presets(who)}

    def drop_preset(self, handler, who, body, secure):
        self.db().drop_preset(who, termstore.number(body.get("id"), "the preset", 1, 2 ** 62), allowed(who, "settings"))
        return {"presets": guided.built_in() + self.store.presets(who)}

    # --- the list of connections

    def shown(self, who):
        """The connections that this administrator may see, those of the folder of the server at the end."""
        out, app, main = [], self.app, termstore.is_main(who)
        if self.store:
            rows, marks, logins = [c for c in self.store.connections() if main or termstore.in_list(who, c["people"])], self.store.marks(who), self.store.credentials()
            devices_ = {d["id"]: d for d in app.monitor.store.all("SELECT id, name, ip, address, created, state FROM device")} if rows and app.monitor.store else {}
            for c in rows:
                d, login = devices_.get(c["device"]), logins.get(c["credential"])
                there = d and d["created"] == c["born"] and d["state"] == "known"
                why = "Not shared with you" if not termstore.in_list(who, c["people"]) else "The device is gone" if not there else "The device has no private IPv4 address" if not address_of(d) else "The login is not shared with you" if login and not termstore.in_list(who, login["people"]) \
                    else "The login has to be entered again" if login and not login["secret"] else "Test the connection first and confirm the key of the device" if not c["hostkey"] else ""
                m = marks.get(c["id"], {})
                out.append(dict({k: c[k] for k in ("id", "name", "folder", "device", "port", "user", "credential", "people", "idle", "longest")}, device_name=d["name"] if there else "", ip=address_of(d) if there else "", login=login["name"] if login else "", kind=login["kind"] if login else "ask",
                                asks=not login or bool(login["asks"]), why=why, trusted=termstore.fingerprint(c["hostkey"]) if c["hostkey"] else "", favorite=bool(m.get("favorite")), used=m.get("used"), host=False))
        for key in folder_devices():
            try:
                ip, row = target(app, who, key)
            except UserError:
                continue
            out += [{"id": "host:" + p["name"], "name": p["name"], "folder": "Folder of the server", "device": key, "device_name": row["name"], "ip": ip, "port": p["port"], "user": p["user"], "login": "", "kind": "key", "asks": True, "why": "", "favorite": False, "used": None, "host": True} for p in profiles(who, key, ip).values()]
        return out

    def manager(self, handler, who, body, secure):
        s, known = settings.current(), [permissions.MAIN] + sorted(a["name"].lower() for a in self.app.accounts.all.values() if a["role"] == permissions.ADMINISTRATOR)
        logins = [{k: r[k] for k in ("id", "name", "kind", "public", "people", "changed")} for r in self.store.credentials().values() if termstore.is_main(who) or termstore.in_list(who, r["people"])] if self.store else []
        for r in logins:
            row = self.store.credentials()[r["id"]]
            r.update(asks=bool(row["asks"]), usable=bool(row["secret"]) and termstore.in_list(who, row["people"]), broken=not self.store.vault.readable(row["secret"]), print=termstore.fingerprint(r["public"]) if r["public"] else "")
        store = self.app.monitor.store
        return {"now": time.time(), "connections": self.shown(who), "logins": logins, "administrators": known, "me": termstore.person_of(who), "secure": secure, "on": s["terminal_ssh"], "installed": sshclient.installed(), "storing": bool(termstore.Fernet), "problem": self.problem,
                "limits": {"idle": s["terminal_idle"], "longest": s["terminal_longest"]}, "devices": [{"id": d["id"], "name": d["name"], "ip": address_of(d)} for d in store.all("SELECT id, name, ip, address FROM device WHERE state = 'known' ORDER BY name COLLATE NOCASE") if address_of(d)] if store else []}

    def mine(self, who, key, what="connection"):
        """A connection or login that this person may change."""
        row = (self.db().connection(key) if what == "connection" else self.db().credentials().get(key)) if type(key) is int else None
        if not row or not (termstore.in_list(who, row["people"]) or termstore.is_main(who)):
            raise UserError("this %s does not exist, or it is not shared with you" % what)
        return row

    def audit(self, handler, who, text, detail=""):
        handler.note(who, "data", text, detail)

    def save_connection(self, handler, who, body, secure):
        db, key = self.db(), body.get("id")
        old, c = self.mine(who, key) if key is not None else None, db.clean(body)
        ip, row = target(self.app, who, body.get("device"))
        if not row:
            raise UserError("choose a device")
        sshclient.refuse(ip, settings.current()["terminal_blocked"])
        login = body.get("credential")
        if login is not None and not (old and (login, row["id"], c["port"], c["user"]) == (old["credential"], old["device"], old["port"], old["user"])):
            db.credential(who, login)                      # nobody may send a login elsewhere that is not shared with them
        key = db.save_connection(who, old, c, row["id"], row["created"], login, time.time())
        self.audit(handler, who, "SSH connection %s" % ("changed" if old else "added"), "%s / Device %d / %s" % (c["name"], row["id"], ", ".join(c["people"])))
        return dict(self.manager(handler, who, {}, secure), id=key)

    def drop_connection(self, handler, who, body, secure):
        old = self.mine(who, body.get("id"))
        self.db().drop_connection(old["id"])
        self.audit(handler, who, "SSH connection deleted", "%s / Device %d" % (old["name"], old["device"]))
        return self.manager(handler, who, {}, secure)

    def favorite(self, handler, who, body, secure):
        self.db().mark(who, self.mine(who, body.get("id"))["id"], favorite=body.get("on") is True)
        return {"ok": True}

    def save_login(self, handler, who, body, secure):
        db, key, kind, public, asks = self.db(), body.get("id"), body.get("kind"), "", False
        old, name, people = self.mine(who, key, "login") if key is not None else None, termstore.line(body, "name", 60, True), termstore.names(body.get("people"))
        text = lambda k: body.get(k) if isinstance(body.get(k), str) and len(body[k]) <= 20000 else ""
        secret = None
        if kind not in termstore.KINDS:
            raise UserError("choose an SSH key or a password")
        if body.get("make") is True and kind == "key":
            private, public = sshclient.new_key()
            secret = {"key": private}
        elif kind == "key" and text("key"):
            private, public, asks = sshclient.look_at_key(text("key"), text("passphrase"))
            secret = dict({"key": private}, **({"passphrase": text("passphrase")} if text("passphrase") else {}))
        elif kind == "password" and text("password"):
            if len(text("password")) > 1000 or re.search(r"[\x00-\x1f]", text("password")):
                raise UserError("this password contains characters that cannot be sent")
            secret = {"password": text("password")}
        if secret is None and (not old or old["kind"] != kind):
            raise UserError("enter the password" if kind == "password" else "choose the private key, or let NetMedic make one")
        if old and secret is None and not termstore.in_list(who, old["people"]) and termstore.person_of(who) in people:
            raise UserError("enter the login again: you cannot share a login with yourself that somebody else has stored")
        key = db.save_credential(who, key, name, kind, secret, public, asks, people, time.time())
        self.audit(handler, who, "SSH login %s" % ("changed" if old else "added"), "%s / %s" % (name, ", ".join(people)))
        return dict(self.manager(handler, who, {}, secure), id=key)

    def drop_login(self, handler, who, body, secure):
        old = self.mine(who, body.get("id"), "login")
        self.db().drop_credential(old["id"])
        self.audit(handler, who, "SSH login deleted", old["name"])
        return self.manager(handler, who, {}, secure)

    def test(self, handler, who, body, secure):
        """Look at the key of the device and, if it is the confirmed one, try the stored login."""
        facts = self.entitled(who, body.get("id"))
        c = facts.get("connection")
        if not c:
            raise UserError("this connection is kept in the folder of the server; it can only be tested by opening it")
        if not self.testing.acquire(blocking=False):
            raise UserError("other connections are being tested right now; try again in a moment")
        try:
            self.audit(handler, who, "SSH connection tested", "%s / Device %d" % (facts["name"], facts["device"]))
            seen, why = sshclient.host_key(facts["ip"], c["port"], c["user"])
            if not seen:
                return {"steps": [{"level": "bad", "title": "The device answers", "text": why}], "key": None}
            steps, state = [{"level": "ok", "title": "The device answers", "text": "%s port %d speaks SSH." % (facts["ip"], c["port"])}], "new" if not c["hostkey"] else "same" if c["hostkey"] == seen else "changed"
            with self.lock:
                self.found[c["id"]] = (seen, time.monotonic(), facts["ip"])
            key = {"state": state, "print": termstore.fingerprint(seen), "type": seen.split()[0], "before": termstore.fingerprint(c["hostkey"]) if c["hostkey"] else ""}
            steps.append({"new": {"level": "warn", "title": "The key of the device is not confirmed yet", "text": "Compare it with what the device itself shows, then confirm it."}, "same": {"level": "ok", "title": "It is the confirmed device", "text": key["print"]},
                          "changed": {"level": "bad", "title": "The device shows another key than before", "text": "Either it was replaced or set up anew, or somebody else answers in its place. Find out which before you confirm it."}}[state])
            if state == "same":
                login = facts["login"]
                secret = login and self.db().vault.open(login["secret"])
                if not login or self.db().credentials()[login["id"]]["asks"]:
                    steps.append({"level": "info", "title": "The sign-in was not tried", "text": "This connection asks for its %s each time it is opened." % ("passphrase" if login else "password")})
                else:
                    ok, why = sshclient.sign_in(facts["ip"], c, secret)
                    steps.append({"level": "ok" if ok else "bad", "title": "The sign-in works" if ok else "The sign-in does not work", "text": why or "The stored login was accepted."})
            return {"steps": steps, "key": key}
        finally:
            self.testing.release()

    def trust(self, handler, who, body, secure):
        facts = self.entitled(who, body.get("id"))
        with self.lock:
            seen, at, ip = self.found.pop(facts["connection"]["id"] if facts.get("connection") else None, ("", 0, ""))
        if not seen or time.monotonic() - at > 600 or ip != facts["ip"] or termstore.fingerprint(seen) != body.get("print"):
            raise UserError("test the connection again, and confirm the key that you see then")
        self.db().trust(facts["connection"]["id"], seen)
        self.audit(handler, who, "Key of a device confirmed for SSH", "%s / Device %d / %s" % (facts["name"], facts["device"], termstore.fingerprint(seen)))
        return {"ok": True}

    # --- sessions --------------------------------------------------------------------------------------------------------------------

    def open(self, handler, who, body, secure):
        ref, owner, size = body.get("connection"), self.owner(handler, who), sshclient.size_of(body.get("rows", 24), body.get("cols", 80))
        page = self.page_of(handler, who, body.get("page"))
        facts, s = self.entitled(who, ref), settings.current()
        if facts.get("connection") and not facts["connection"]["hostkey"]:
            raise UserError("test the connection first, and confirm the key of the device")
        with self.lock:                                    # only the place is taken here: what follows may take seconds, and others go on meanwhile
            live = [c for c in self.sessions.values() if c.ended is None]
            if len(live) + len(self.opening) >= MOST:
                raise UserError("%d SSH sessions are open, the most that NetMedic allows. Close one under Live Terminal \u2192 Active sessions" % MOST)
            if sum(c.owner[0] == owner[0] for c in live) + self.opening.count(owner[0]) >= MOST_EACH:
                raise UserError("You have %d open SSH sessions, the most for one person. Close one under Live Terminal \u2192 Active sessions" % MOST_EACH)
            self.opening.append(owner[0])
        sid, address = secrets.token_hex(16), handler.visitor()
        detail = "Device %d / %s / %s" % (facts["device"], facts["name"], sid[:8])
        if facts.get("quick"):
            detail += " / %(user)s@%(ip)s:%(port)d" % facts
        label = "Local Shell" if facts.get("local") else "SSH session"
        note = lambda text, more="": self.app.log.add("data", text, who["name"], who.get("how", ""), address, detail + more)
        try:
            note(label + " requested")
            if facts.get("local"):
                args, env, holds = None, {}, []
            elif facts.get("quick"):
                # OpenSSH asks for the fingerprint and password in the PTY each time.
                args = sshclient.arguments(facts["ip"], facts["port"], facts["user"], "/dev/null", strict="ask")
                env, holds = sshclient.environment(), []
            elif "folder" in facts:
                args, env, holds = command(facts["folder"]), sshclient.environment(), []
            else:
                args, env, holds = sshclient.prepare(facts["ip"], facts["connection"], self.db().vault.open(facts["login"]["secret"]) if facts["login"] else None)

            def ended(c):
                note(label + " " + {"terminated": "terminated by an administrator", "page": "expired", "idle": "expired", "longest": "expired", "signout": "ended by signing out", "changed": "ended: authorization changed", "lost": "lost"}.get(c.reason, c.reason), " / %d s / %s" % (time.time() - c.began, c.reason))
            c = Client(args, env, holds, size, ended)
            limit = lambda own, general: 60 * (min(own, general) if own else general)
            mine = facts.get("connection") or {"idle": 0, "longest": 0}
            c.id, c.owner, c.ref, c.facts, c.token, c.idle, c.longest, c.who, c.address, c.page = sid, owner, ref, facts, handler._token(), limit(mine["idle"], s["terminal_idle"]), limit(mine["longest"], s["terminal_longest"]), who["name"], address, body.get("page")
            with self.lock:                                # out of one list and into the other at the same moment
                self.sessions[sid] = c
                self.opening.remove(owner[0])
                page["ssh"][sid] = 0
                if not self.reaping:
                    self.reaping = True
                    threading.Thread(target=self.reap, daemon=True).start()
        except Exception as e:
            with self.lock:
                self.opening.remove(owner[0])
            if isinstance(e, OSError):
                raise UserError("the session cannot be started: %s" % (e.strerror or e))
            raise
        if self.store and not isinstance(ref, str):
            self.store.mark(who, ref, used=time.time())
        sshclient.tell()
        return {"session": self.describe(c, owner)}

    def session(self, handler, who, body):
        with self.lock:
            c = self.sessions.get(body.get("session")) if isinstance(body.get("session"), str) else None
        if not c or c.owner != self.owner(handler, who):
            raise UserError("Session unavailable.")
        return c

    def input(self, handler, who, body, secure):
        c = self.session(handler, who, body)
        if not self.valid(c):
            raise UserError("Session expired or authorization changed.")
        c.write(body.get("data"))
        self.app.who(handler._token(), touch=True)         # somebody types: that is being there
        return {"ok": True}

    def resize(self, handler, who, body, secure):
        self.session(handler, who, body).resize(body.get("rows"), body.get("cols"))
        return {"ok": True}

    def close(self, handler, who, body, secure):
        c = self.session(handler, who, body)
        c.close("closed")
        with self.lock:
            for p in self.pages.values():
                p["ssh"].pop(c.id, None)
            if c.ended is not None:
                self.sessions.pop(c.id, None)
        return {"done": True}

    def describe(self, c, owner):
        now = time.monotonic()
        return {"id": c.id, "own": c.owner == owner, "who": c.who, "address": c.address, "connection": c.ref, "name": c.facts["name"], "user": c.facts["user"], "device": c.facts["device"], "device_name": c.facts["device_name"], "ip": c.facts["ip"], "began": c.began, "watched": c.watchers > 0,
                "idle": round(now - c.active), "idle_limit": c.idle, "longest": c.longest, "ended": c.ended is not None, "asks": not c.facts.get("login")}

    def active(self, handler, who, body, secure):
        """All open sessions for an administrator: also those of others, to be able to end them."""
        with self.lock:
            rows = list(self.sessions.values())
        return {"now": time.time(), "sessions": sorted((self.describe(c, self.owner(handler, who)) for c in rows if c.ended is None), key=lambda x: x["began"]), "most": MOST}

    def terminate(self, handler, who, body, secure):
        with self.lock:
            c = self.sessions.get(body.get("session")) if isinstance(body.get("session"), str) else None
        if not c or c.ended is not None:
            raise UserError("that session is over already")
        c.close("closed" if c.owner[0] == termstore.person_of(who) else "terminated")
        self.audit(handler, who, "SSH session terminated", "%s / Device %d / %s / of %s" % (c.facts["name"], c.facts["device"], c.id[:8], c.who))
        return {"ok": True}

    def valid(self, c):
        """Is everything that this session rests on still so? Ends it if not."""
        if c.ended is not None:
            return False
        now, why = time.monotonic(), None
        if now - c.active >= c.idle:
            why = "idle"
        elif now - c.start >= c.longest:
            why = "longest"
        elif not c.watchers and now - c.seen >= settings.current()["terminal_grace"]:
            why = "page"
        else:
            who = self.app.who(c.token, touch=False)
            if not who or who.get("must"):
                why = "signout"
            else:
                try:
                    if self.entitled(who, c.ref) != c.facts:
                        why = "changed"
                except UserError:
                    why = "changed"
        if why:
            c.close(why)
        return not why

    def reap(self):
        """Ends what nobody watches, nobody uses or nobody may have any more."""
        while True:
            time.sleep(1)
            with self.lock:
                rows, now = list(self.sessions.values()), time.monotonic()
                for c in rows:
                    if c.ended is not None and now - c.ended > KEEP_ENDED:
                        self.sessions.pop(c.id, None)
                if not self.sessions and not self.opening:
                    self.reaping = False
                    return
            for c in rows:
                if c.ended is None:
                    try:
                        self.valid(c)
                    except Exception:                      # whatever it is: a session that cannot be checked does not go on
                        c.close("changed")

    def stop(self):
        """The server ends: tell ssh, and wait a moment so that it is in the access log."""
        with self.lock:
            rows = [c for c in self.sessions.values() if c.ended is None]
        for c in rows:
            c.close("off")
        end = time.monotonic() + 3
        while time.monotonic() < end and any(c.ended is None for c in rows):
            time.sleep(0.05)

    # --- the stream ---------------------------------------------------------------------------------------------------------------------

    def page_of(self, handler, who, page):
        """What a page shows: {"ssh": {session: how far}, "jobs": {run: how far}}."""
        if not isinstance(page, str) or not PAGE_ID.match(page):
            raise UserError("bad request")
        owner, now = self.owner(handler, who), time.monotonic()
        with self.lock:
            for k in [k for k, p in self.pages.items() if not p["open"] and now - p["seen"] > 3600]:
                del self.pages[k]
            p = self.pages.setdefault(page, {"owner": owner, "turn": 0, "open": 0, "seen": now, "ssh": {}, "jobs": {}})
        if p["owner"] != owner:
            raise UserError("bad request")
        return p

    def attach(self, handler, who, query):
        """Before the stream begins: where it goes on. ssh=session:offset,… and jobs=run:number,…"""
        self.entry(who)
        page = self.page_of(handler, who, query.get("page", [""])[0])
        want = {}
        for kind, rule in (("ssh", r"([0-9a-f]{32}):(\d{1,15})"), ("jobs", r"([0-9a-f]{16}):(\d{1,9})")):
            parts = [p for p in query.get(kind, [""])[0].split(",") if p][:50]
            found = [re.fullmatch(rule, p) for p in parts]
            if not all(found):
                raise UserError("bad request")
            want[kind] = {m.group(1): int(m.group(2)) for m in found}
        owner = self.owner(handler, who)
        with self.lock:
            page["turn"] += 1
            page["ssh"], page["jobs"] = dict(page["ssh"]), dict(page["jobs"])          # an earlier stream that is just ending keeps its own
            for sid, at in want["ssh"].items():
                c = self.sessions.get(sid)
                if c and c.owner != owner:
                    continue
                for p in self.pages.values():              # a session is shown in one place
                    if p is not page:
                        p["ssh"].pop(sid, None)
                page["ssh"][sid] = at
            for k, at in want["jobs"].items():
                job = self.app.jobs.get(k)
                if job and job.owner == who["name"]:
                    page["jobs"][k] = at
            sshclient.tell()
            return page, page["turn"], page["ssh"], page["jobs"]

    def stream(self, handler, who, page, turn, places, runs):
        """Everything new for one page, as one stream: a browser allows only a few connections at once, but a page can have many panes."""
        out, technical, watched, last, checked = handler.wfile, allowed(who, "technical details"), {}, time.monotonic(), time.monotonic()

        def send(event):
            out.write(b"data: %s\n\n" % json.dumps(event).encode())
        with self.lock:
            page["open"] += 1
        try:
            send({"hello": True})
            out.flush()
            while page["turn"] == turn:
                before, sent, running = NEWS.count, 0, False
                with self.lock:
                    ssh, jobs, live = dict(places), dict(runs), {k: self.sessions.get(k) for k in places}
                for sid in [k for k in watched if live.get(k) is not watched[k]]:
                    c = watched.pop(sid)
                    c.watch(False)
                    if sid not in ssh and live.get(sid) is None and c.ended is None:
                        send({"s": sid, "end": "moved", "text": "This session goes on in another window."})
                        sent += 1
                for sid, at in ssh.items():
                    c = live[sid]
                    if not c:
                        send({"s": sid, "end": "gone", "text": "This session is over."})
                        places.pop(sid, None)
                        sent += 1
                        continue
                    if sid not in watched:
                        c.watch(True)
                        watched[sid] = c
                    over = c.ended is not None             # looked at first: nothing comes after it
                    start, data = c.since(at)
                    if data:
                        send(dict({"s": sid, "at": start + len(data), "d": base64.b64encode(data).decode()}, **({"cut": True} if start > at else {})))
                        places[sid] = start + len(data)
                        sent += len(data)
                    elif over:
                        send({"s": sid, "end": c.reason, "text": WHY.get(c.reason, "Closed."), "code": c.code})
                        places.pop(sid, None)
                        sent += 1
                for key, at in jobs.items():
                    job = self.app.jobs.get(key)
                    if not job:
                        runs.pop(key, None)
                        send({"j": key, "done": True, "explain": {"level": "warn", "title": "This result was deleted", "meaning": "", "next": []}})
                        continue
                    running = True
                    with job.changed:
                        events, over = (self.app.output_of(job) if job.ended else job.events) or [], bool(job.ended)
                        batch = events[at:at + 200]
                    for e in batch:
                        if e["t"] in ("head", "item", "table", "pairs", "line") and (technical or e["t"] == "item"):
                            send({"j": key, "n": at + 1, "e": e})
                        at += 1
                    runs[key] = at
                    sent += len(batch)
                    if over and at >= len(events):
                        send({"j": key, "done": True, "explain": guided.explain(self.tools.get(key), job, events)})
                        runs.pop(key, None)
                now = time.monotonic()
                if sent:
                    out.flush()
                    last = now
                elif now - last > 10:
                    send({"hello": True})                  # the page notices when these stop
                    out.flush()
                    last = now
                if now - checked > 3:
                    checked = now
                    if not self.app.who(handler._token(), touch=False) or not settings.current()["terminal"]:
                        return
                if sent:
                    time.sleep(0.01)                       # what comes right behind goes in one piece: a flood of short lines would keep a processor busy
                else:
                    with NEWS:
                        NEWS.wait_for(lambda: NEWS.count != before, 0.1 if running else 2)
        finally:
            for c in watched.values():
                c.watch(False)
            with self.lock:
                page["open"] -= 1
                page["seen"] = time.monotonic()
