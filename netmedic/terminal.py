"""Fixed guided probes and supervised OpenSSH clients. Never execute a local shell."""
import base64
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time

from . import kernel, probe, settings
from .core import CannotTest, UserError
from .permissions import allowed

ROOT = Path("/etc/netmedic-ssh")
IDLE, ABSOLUTE, LOST = 600, 3600, 45
LOCK = threading.RLock()
SESSIONS = {}
PRIVATE = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))


def target(app, who, key):
    if type(key) is not int or not 0 <= key < 2**63:
        raise UserError("Invalid device.")
    if not key:
        return "127.0.0.1"
    if not allowed(who, "devices") or not app.monitor.store:
        raise UserError("Device access required.")
    row = app.monitor.store.one("SELECT ip,address FROM device WHERE id=? AND state='known'", key)
    if row:
        try:
            ip = ipaddress.IPv4Address(row["ip"] or row["address"])
            if any(ip in n for n in PRIVATE):
                return str(ip)
        except ValueError:
            pass
    raise UserError("Choose a known device with a private IPv4 address.")


def guided(ip, tool):
    if tool == "ping":
        stat = probe.ping(ip, 1, timeout=1.0)
        if not stat.received:
            return "warn", "No reply. The device may filter ping or be offline."
        return ("warn" if stat.avg > 100 else "ok"), "Reply in %.1f ms. The destination answered." % stat.avg
    if tool == "route":
        r = kernel.route_get(ip)
        return "ok", "Local route via %s. A route alone does not prove connectivity." % (r.get("iface") or "the network")
    if tool == "web" and ip != "127.0.0.1":
        state = probe.tcp_check(ip, 443)["state"]
        return ("ok" if state == "open" else "warn"), "HTTPS port %s. This checks TCP, not the certificate." % state
    if tool == "storage" and ip == "127.0.0.1":
        disk = shutil.disk_usage(settings.path() if settings.path() and os.path.exists(settings.path()) else "/")
        free = disk.free * 100 / disk.total
        return ("warn" if free < 15 else "ok"), "%.1f%% storage free. Low space can interrupt monitoring." % free
    raise UserError("Unknown guided test.")


def profiles(who, key, ip):
    if not key or who["role"] != "administrator" or not allowed(who, "accounts"):
        return {}
    try:
        data = json.loads((ROOT / "profiles.json").read_text())
        return {p["name"]: p for p in data if p["device"] == key and p["ip"] == ip
                and who["name"] in p["operators"] and isinstance(p["operators"], list)
                and re.fullmatch(r"[A-Za-z0-9_-]{1,48}", p["name"])
                and re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", p["user"]) and p["user"] != "root"
                and type(p["port"]) is int and 1 <= p["port"] <= 65535}
    except (OSError, ValueError, TypeError, KeyError):
        return {}


def command(p):
    key = ROOT / (p["name"] + ".key")
    try:
        check = subprocess.run(["/usr/bin/ssh-keygen", "-y", "-P", "", "-f", str(key)],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                               timeout=5, env={"LC_ALL": "C"})
        if not check.returncode or b"incorrect passphrase" not in check.stderr:
            raise UserError("Use an encrypted OpenSSH private key with permissions 0600.")
        if not (ROOT / "known_hosts").is_file() or key.stat().st_mode & 0o077:
            raise UserError("Check known_hosts and key permissions (0600).")
        if p["ip"] in {r["address"] for r in kernel.addresses()}:
            raise UserError("Host sessions are disabled.")
    except (subprocess.TimeoutExpired, ValueError, OSError) as exc:
        raise UserError("Check the SSH installation, encrypted key and host configuration.") from exc
    return ["/usr/bin/ssh", "-F", "/dev/null", "-T" if p.get("pty") is False else "-tt", "-e", "none", "-x", "-a",
            "-oStrictHostKeyChecking=yes", "-oUserKnownHostsFile=" + str(ROOT / "known_hosts"),
            "-oGlobalKnownHostsFile=/dev/null", "-oUpdateHostKeys=no", "-oIdentitiesOnly=yes",
            "-oPreferredAuthentications=publickey", "-oClearAllForwardings=yes", "-oConnectTimeout=10",
            "-oServerAliveInterval=15", "-oServerAliveCountMax=2", "-i", str(key),
            "-p", str(p["port"]), "-l", p["user"], p["ip"]]


# Set a controlling terminal in a fresh interpreter, avoiding preexec_fn in a threaded server.
EXEC = "import os,sys,fcntl,termios;fcntl.ioctl(0,termios.TIOCSCTTY,0);os.execv(sys.argv[1],sys.argv[1:])"


class Client:
    def __init__(self, owner, profile, audit):
        self.owner, self.profile, self.audit = owner, profile, audit
        self.start = self.active = self.seen = time.monotonic()
        self.pending = b""
        args = command(profile)
        self.fd, slave = os.openpty()
        try:
            os.set_blocking(self.fd, False)
            self.proc = subprocess.Popen([sys.executable, "-I", "-c", EXEC, *args],
                                         stdin=slave, stdout=slave, stderr=slave, start_new_session=True,
                                         env={"TERM": "dumb", "LANG": "C.UTF-8", "PATH": "/usr/bin:/bin"})
        except Exception:
            os.close(self.fd)
            raise
        finally:
            os.close(slave)

    def expired(self, now):
        return now-self.active >= IDLE or now-self.start >= ABSOLUTE or now-self.seen >= LOST

    def close(self, reason):
        os.close(self.fd)
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait()
        self.audit(reason)

    def exchange(self, data):
        if not isinstance(data, str) or len(data) > 4096 or len(self.pending) > 16384:
            raise UserError("Input too long.")
        self.seen = time.monotonic()
        if data:
            self.active = self.seen
            self.pending += data.encode()
        try:
            if self.pending:
                self.pending = self.pending[os.write(self.fd, self.pending):]
            chunk = os.read(self.fd, 16384)
        except BlockingIOError:
            chunk = b""
        except OSError:
            return {"done": True, "output": ""}
        return {"done": not chunk and self.proc.poll() is not None, "output": base64.b64encode(chunk).decode()}


def reap():
    while True:
        time.sleep(2)
        with LOCK:
            for sid, client in list(SESSIONS.items()):
                if client.expired(time.monotonic()) or not settings.current()["terminal"]:
                    SESSIONS.pop(sid).close("expired")
            if not SESSIONS:
                return


def handle(handler, who, body):
    app = handler.app
    if not settings.current()["terminal"] or not who["here"] or not allowed(who, "solve"):
        raise UserError("Live Terminal is disabled. See Settings → Server → Diagnostics.")
    key, action = body.get("device", 0), body.get("action")
    ip = target(app, who, key)
    secure = app.secure or handler.over_https()
    if action == "info":
        return dict(profiles=list(profiles(who, key, ip)) if secure else [], secure=secure)
    if action == "guided":
        tool = body.get("tool")
        if not isinstance(tool, str) or tool not in ("ping", "route", "storage", "web"):
            raise UserError("Invalid diagnostic.")
        if not key and tool == "route":
            raise UserError("Select a device first.")
        handler.note(who, "data", "Guided terminal: " + tool, "Device %d" % key)
        try:
            level, text = guided(ip, tool)
        except (CannotTest, OSError):
            level, text = "error", "The server could not complete this check. Check its network permissions."
        return dict(level=level, text=text)
    if not secure or not key or who["role"] != "administrator" or not allowed(who, "accounts"):
        raise UserError("SSH requires HTTPS and an authorized administrator.")
    owner = (who["name"], hashlib.sha256(handler._token().encode()).digest())
    with LOCK:
        if action == "open":
            p = profiles(who, key, ip).get(str(body.get("profile")))
            if not p:
                raise UserError("No approved SSH profile.")
            if len(SESSIONS) >= 16 or sum(c.owner == owner for c in SESSIONS.values()) >= 4:
                raise UserError("Close another session first.")
            sid = secrets.token_hex(24)
            address = handler.visitor()
            def audit(reason):
                app.log.add("data", "SSH session " + reason, who["name"], who["how"], address,
                            "Device %d / %s / %s" % (key, p["name"], sid[:8]))
            audit("requested")
            first = not SESSIONS
            SESSIONS[sid] = Client(owner, p, audit)
            if first:
                threading.Thread(target=reap, daemon=True).start()
            return {"session": sid}
        sid = str(body.get("session"))
        c = SESSIONS.get(sid)
        if not c or c.owner != owner or c.profile["device"] != key:
            raise UserError("Session unavailable.")
        if c.expired(time.monotonic()) or profiles(who, key, ip).get(c.profile["name"]) != c.profile:
            SESSIONS.pop(sid).close("expired")
            raise UserError("Session expired or authorization changed.")
        if action == "close":
            SESSIONS.pop(sid).close("closed")
            return {"done": True}
        if action != "io":
            raise UserError("Invalid operation.")
        result = c.exchange(body.get("input", ""))
        if result["done"]:
            SESSIONS.pop(sid).close("ended")
        return result
