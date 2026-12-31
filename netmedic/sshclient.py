"""One OpenSSH client for each session of the Live Terminal, and the test of a connection.

Local Shell receives a PTY from the companion. Only ssh and ssh-keygen run here, with fixed arguments. What they need of
the stored logins they get through memory (memfd), so no key and no password is written to a disk, is part of a command line
or stands in the environment.
"""
import errno
import fcntl
import ipaddress
import json
import os
import re
import select
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time

from . import kernel
from .core import UserError
from .termstore import HOSTKEY

SSH, KEYGEN = "/usr/bin/ssh", "/usr/bin/ssh-keygen"
KEEP, LAG, CHUNK = 1 << 20, 1 << 18, 1 << 16             # bytes of output that a session remembers; how far a page may be behind before ssh has to wait; one read
MAX_INPUT = 1 << 18
ASKPASS = "NETMEDIC_ASKPASS"
# Set a controlling terminal in a fresh interpreter, avoiding preexec_fn in a threaded server.
EXEC = "import os,sys,fcntl,termios;fcntl.ioctl(0,termios.TIOCSCTTY,0);os.execv(sys.argv[1],sys.argv[1:])"
NEWS = threading.Condition()                              # told whenever a session has something new for a page
NEWS.count = 0
_helper = threading.Lock()


def tell():
    with NEWS:
        NEWS.count += 1
        NEWS.notify_all()


class Hidden:
    """A file that exists only in memory. ssh opens it through /proc, because it closes everything it inherits."""

    def __init__(self, content=b""):
        try:
            self.fd = os.memfd_create("netmedic", os.MFD_CLOEXEC)
        except (AttributeError, OSError):
            raise UserError("this system cannot keep a login in memory; SSH needs a newer Linux")
        os.fchmod(self.fd, 0o600)
        os.write(self.fd, content)
        self.path = "/proc/%d/fd/%d" % (os.getpid(), self.fd)

    def read(self):
        return os.pread(self.fd, 1 << 20, 0)

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None


def askpass(argv):
    """What ssh runs when it wants a stored password or passphrase: say it once, and only for a question that ssh itself asks."""
    question = argv[1] if len(argv) > 1 else ""
    try:
        with open(os.environ[ASKPASS], encoding="utf-8") as f:
            secret = json.load(f)
    except (OSError, ValueError, KeyError):
        return 1
    kind = "passphrase" if question.startswith(("Enter passphrase for ", "Enter passphrase:")) else "password" if re.search(r"(?i)pass(word|code)[^\n]{0,20}:\s*$", question) else None
    if not kind or not secret.get(kind):
        return 1
    sys.stdout.write(secret[kind] + "\n")
    return 0


def helper():
    """The program for SSH_ASKPASS: NetMedic itself where it is one executable file, else a line that starts it."""
    script = os.path.abspath(sys.argv[0])
    if os.path.basename(script) == "netmedic" and os.path.isfile(script) and os.access(script, os.X_OK):
        return script
    with _helper:
        path = getattr(helper, "path", None)
        if not path or not os.path.exists(path):
            path = os.path.join(tempfile.mkdtemp(prefix="netmedic-ask-"), "ask")
            with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o700), "w") as f:
                f.write("#!%s\nimport sys\nsys.path.insert(0, %r)\nfrom netmedic.sshclient import askpass\nsys.exit(askpass(sys.argv))\n" % (sys.executable, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
            helper.path = path
        return path


def environment(secret=None, term="xterm-256color"):
    env = {"TERM": term, "LANG": "C.UTF-8", "PATH": "/usr/local/bin:/usr/bin:/bin"}
    if secret:
        env.update({"SSH_ASKPASS": helper(), "SSH_ASKPASS_REQUIRE": "force", ASKPASS: secret.path})
    return env


# --- where nobody may go ---------------------------------------------------------------------------------------------------

NET = "/sys/class/net"
CONTAINER = ("/.dockerenv", "/run/.containerenv")


def _veth(name):
    """One end of a pair of interfaces: no hardware, and no kind of its own, which bridges, bonds and VLANs of a server have."""
    folder = os.path.join(NET, name or "")
    if os.path.exists(folder + "/device"):
        return False
    try:
        with open(folder + "/uevent") as f:
            return "DEVTYPE=" not in f.read()
    except OSError:
        return True                                        # not known: better one address too many


def _docker_host(addresses):
    """In a container with a network of its own, the way out is the Docker host, in every network that it is part of. Such a container has one end
    of a pair of interfaces in each. On the network of the server, the way out is a router, and that is a device like others."""
    if not any(os.path.exists(x) for x in CONTAINER):
        return set()
    out = {hop["gateway"] for r in kernel.routes(strict=True) for hop in [r] + r["nexthops"] if hop["gateway"] and _veth(hop["iface"] or r["iface"])}
    for a in addresses:                                    # networks without a way out, and the second and third network: Docker takes the first address
        if a["scope"] == "global" and a["prefix"] < (31 if a["family"] == 4 else 127) and _veth(a["iface"]):
            out.add(str(ipaddress.ip_interface("%s/%d" % (a["address"], a["prefix"])).network[1]))
    return out


BLIND = "NetMedic cannot find out its own addresses (%s). Without them it cannot protect the server, so it does not open SSH sessions. Guided diagnostics still work"


def own_addresses():
    """(the addresses of NetMedic, those of the Docker host as far as they can be known). OSError: nobody may use SSH then."""
    addresses = kernel.addresses()
    if not addresses:
        raise OSError("the system names none")
    own = {a["address"] for a in addresses}
    return own, _docker_host(addresses) - own


def refuse(ip, blocked=()):
    """Raises UserError for the server of NetMedic itself, for the Docker host as far as it can be known, and for what an administrator has blocked."""
    address = ipaddress.ip_address(ip)
    if address.is_loopback or address.is_unspecified or address.is_multicast or address.is_link_local:
        raise UserError("SSH to this address is not possible")
    try:
        own, host = own_addresses()
    except OSError as e:
        raise UserError(BLIND % (e.strerror or e))
    if ip in own | host:
        raise UserError("SSH to the server that NetMedic runs on is turned off, so that nobody gets from here to the host of the containers")
    if any(address in ipaddress.ip_network(b, strict=False) for b in blocked if ipaddress.ip_network(b, strict=False).version == address.version):
        raise UserError("an administrator has blocked SSH to this address")


# --- the command line --------------------------------------------------------------------------------------------------------

def arguments(ip, port, user, known, strict="yes", pty=True, auth="ask", key=None, alias=None, prompts=3):
    """ssh with everything turned off that is not a terminal. auth: key, password, ask (the device asks in the terminal) or none (only the host key)."""
    ways = {"key": "publickey", "password": "password,keyboard-interactive", "ask": "keyboard-interactive,password", "none": "none"}[auth]
    out = [SSH, "-F", "/dev/null", "-tt" if pty else "-T", "-e", "none", "-x", "-a", "-oStrictHostKeyChecking=" + strict, "-oUserKnownHostsFile=" + known, "-oGlobalKnownHostsFile=/dev/null", "-oUpdateHostKeys=no", "-oIdentitiesOnly=yes",
           "-oIdentityAgent=none", "-oPreferredAuthentications=" + ways, "-oPubkeyAuthentication=" + ("yes" if auth == "key" else "no"), "-oNumberOfPasswordPrompts=%d" % prompts, "-oClearAllForwardings=yes", "-oForwardAgent=no", "-oPermitLocalCommand=no",
           "-oControlPath=none", "-oHashKnownHosts=no", "-oCheckHostIP=no", "-oConnectTimeout=10", "-oServerAliveInterval=15", "-oServerAliveCountMax=2"]
    if alias:
        out.append("-oHostKeyAlias=" + alias)
    if key:
        out += ["-i", key]
    return out + ["-p", str(port), "-l", user, ip]


def alias(connection):
    return "netmedic-%d" % connection["id"]


def prepare(ip, connection, secret, pty=True):
    """(arguments, environment, what has to live as long as the session) for a stored connection. secret: {"key", "passphrase", "password"} or None."""
    holds = [Hidden(("%s %s\n" % (alias(connection), connection["hostkey"])).encode())]
    try:
        auth, key, asked = "ask", None, None
        if secret and secret.get("key"):
            auth, key = "key", Hidden(secret["key"].encode())
            holds.append(key)
        elif secret:
            auth = "password"
        if secret and (secret.get("passphrase") or secret.get("password")):
            asked = Hidden(json.dumps({k: secret[k] for k in ("passphrase", "password") if secret.get(k)}).encode())
            holds.append(asked)
        args = arguments(ip, connection["port"], connection["user"], holds[0].path, pty=pty, auth=auth, key=key and key.path, alias=alias(connection), prompts=1 if asked else 3)
        return args, environment(asked), holds
    except BaseException:
        for x in holds:
            x.close()
        raise


# --- keys ----------------------------------------------------------------------------------------------------------------------

def _keygen(key, passphrase=None):
    asked = Hidden(json.dumps({"passphrase": passphrase}).encode()) if passphrase else None
    try:
        env = environment(asked) if asked else {"LC_ALL": "C", "PATH": "/usr/bin:/bin"}
        return subprocess.run([KEYGEN, "-y"] + ([] if asked else ["-P", ""]) + ["-f", key.path], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20, env=dict(env, LC_ALL="C"), start_new_session=True)
    except (OSError, subprocess.TimeoutExpired):
        raise UserError("the OpenSSH client is not installed on the server of NetMedic")
    finally:
        if asked:
            asked.close()


def look_at_key(text, passphrase):
    """(the key as it is stored, its public half, does it need a passphrase that is not known?). Raises UserError."""
    if not isinstance(text, str) or len(text) > 20000:
        raise UserError("that is not a private key")
    text = "\n".join(x.strip() for x in text.strip().splitlines()) + "\n"
    if text.startswith("PuTTY-User-Key-File"):
        raise UserError("this is a key of PuTTY. Open it in PuTTYgen, choose Conversions > Export OpenSSH key, and use that file")
    if text.startswith(("ssh-", "ecdsa-", "sk-")):
        raise UserError("this is the public half of a key. The private one begins with -----BEGIN")
    if not re.match(r"^-----BEGIN [A-Z ]*PRIVATE KEY-----\n", text):
        raise UserError("that is not a private key in the format of OpenSSH")
    key = Hidden(text.encode())
    try:
        r = _keygen(key)
        locked = r.returncode != 0 and b"incorrect passphrase" in r.stderr
        if locked and passphrase:
            r = _keygen(key, passphrase)
            if r.returncode:
                raise UserError("the passphrase does not fit this key")
        elif r.returncode and not locked:
            raise UserError("OpenSSH cannot read this private key")
        public = " ".join(r.stdout.decode("ascii", "replace").split()[:2]) if not r.returncode else ""
        return text, public if HOSTKEY.match(public) else "", locked and not passphrase
    finally:
        key.close()


def new_key():
    """A fresh Ed25519 key: (private, public)."""
    try:
        from cryptography.hazmat.primitives import serialization as s
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    except ImportError:
        raise UserError("making a key needs the Python package \"cryptography\" on the server")
    k = Ed25519PrivateKey.generate()
    return (k.private_bytes(s.Encoding.PEM, s.PrivateFormat.OpenSSH, s.NoEncryption()).decode(), k.public_key().public_bytes(s.Encoding.OpenSSH, s.PublicFormat.OpenSSH).decode())


# --- one session ------------------------------------------------------------------------------------------------------------------

def size_of(rows, cols):
    if any(isinstance(v, bool) or not isinstance(v, int) for v in (rows, cols)):
        raise UserError("bad size")
    return max(2, min(rows, 500)), max(10, min(cols, 1000))


class Client:
    """ssh at a terminal of its own. A thread moves the bytes, so nobody waits for anybody else: not one session for another, and not reading for writing."""

    def __init__(self, args, env, holds=(), size=(24, 80), on_end=lambda c: None):
        self.start = self.active = self.seen = time.monotonic()
        self.began, self.holds, self.on_end = time.time(), list(holds), on_end
        self.lock, self.pending, self.kept, self.base = threading.Lock(), bytearray(), bytearray(), 0
        self.read_to, self.watchers, self.reason, self.code, self.ended = 0, 0, None, None, None
        self.lease = None
        if args is None:
            from .shellbridge import acquire
            self.fd, self.lease = acquire()
            self.holds.append(self.lease)
            slave = None
        else:
            self.fd, slave = os.openpty()
        self.wake_r, self.wake_w = os.pipe()
        try:
            for fd in (self.fd, self.wake_r, self.wake_w):
                os.set_blocking(fd, False)
            self._size(size)
            if slave is not None:
                self.proc = subprocess.Popen([sys.executable, "-I", "-c", EXEC, *args], stdin=slave, stdout=slave, stderr=slave, start_new_session=True, env=env)
        except BaseException:
            for fd in (self.fd, self.wake_r, self.wake_w):
                os.close(fd)
            for x in self.holds:
                x.close()
            raise
        finally:
            if slave is not None:
                os.close(slave)
        threading.Thread(target=self._work, daemon=True).start()

    @property
    def end(self):
        return self.base + len(self.kept)

    def _size(self, size):
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", size[0], size[1], 0, 0))
        self.size = size

    def resize(self, rows, cols):
        """The system tells ssh, and ssh tells the device."""
        size = size_of(rows, cols)
        with self.lock:
            if self.ended is None and size != self.size:
                self._size(size)

    def _wake(self):
        try:
            os.write(self.wake_w, b"x")
        except OSError:
            pass                                           # full: it is awake already; closed: it is over

    def write(self, text):
        if not isinstance(text, str):
            raise UserError("bad input")
        data = text.encode("utf-8", "replace")
        with self.lock:
            if self.ended is not None:
                return
            if len(self.pending) + len(data) > MAX_INPUT:
                raise UserError("the device does not take any more input right now")
            self.pending += data
            self.active = time.monotonic()
            self._wake()

    def close(self, reason):
        """Ask ssh to end; the thread cleans up. The first reason counts."""
        with self.lock:
            if self.ended is not None or self.reason:
                return
            self.reason = reason
            self._wake()

    def watch(self, on):
        """A page shows this session now, or no longer does. Without one, ssh never has to wait."""
        with self.lock:
            self.watchers += 1 if on else -1
            self.seen = time.monotonic()
            if self.ended is None:
                self._wake()

    def since(self, at):
        """(where the output begins, the output from there on), at most one chunk."""
        with self.lock:
            at = max(self.base, min(at, self.end))
            data = bytes(self.kept[at - self.base:at - self.base + CHUNK])
            self.read_to = max(self.read_to, at + len(data))
            if data and self.ended is None:
                self._wake()                               # there may be room again
            return at, data

    def _work(self):
        poll, code = select.poll(), None
        poll.register(self.wake_r, select.POLLIN)
        if self.lease:
            poll.register(self.lease, select.POLLIN)
        asked = None
        while True:
            with self.lock:
                want = (select.POLLIN if not (self.watchers and self.end - self.read_to > LAG) else 0) | (select.POLLOUT if self.pending else 0)
                if self.reason and asked is None:
                    asked = time.monotonic()
                    self._signal(signal.SIGTERM)
            if asked is not None and time.monotonic() - asked > 2:
                break
            poll.register(self.fd, want)
            over = False
            for fd, what in poll.poll(500 if asked is None else 100):
                if self.lease and fd == self.lease.fileno():
                    # Drain remaining output until PTY EOF, even if the lease ended first.
                    if self.reason:
                        over = True
                    poll.unregister(fd)
                    if asked is None:
                        asked = time.monotonic()
                    continue
                if fd == self.wake_r:
                    try:
                        os.read(self.wake_r, 4096)
                    except OSError:
                        pass
                    continue
                if what & select.POLLOUT:
                    with self.lock:
                        try:
                            del self.pending[:os.write(self.fd, bytes(self.pending[:4096]))]
                        except BlockingIOError:
                            pass
                        except OSError:
                            over = True
                if what & (select.POLLIN | select.POLLHUP | select.POLLERR):
                    try:
                        data = os.read(self.fd, CHUNK)
                        over = over or not data
                        self._keep(data)
                    except BlockingIOError:
                        pass
                    except OSError as e:                   # EIO: ssh has closed the terminal
                        over = e.errno != errno.EINTR
            if over:
                break
        self._signal(signal.SIGTERM)
        try:
            code = 0 if self.lease else self.proc.wait(2)
        except subprocess.TimeoutExpired:
            self._signal(signal.SIGKILL)
            code = self.proc.wait()
        with self.lock:
            self.code, self.ended, self.reason = code, time.monotonic(), self.reason or ("lost" if code == 255 else "ended")
            for fd in (self.fd, self.wake_r, self.wake_w):
                os.close(fd)
            self.wake_w = -1
            self.pending.clear()
            for x in self.holds:
                x.close()
        try:
            self.on_end(self)
        finally:
            tell()

    def _signal(self, sig):
        if self.lease:
            try:
                self.lease.shutdown(2)
            except OSError:
                pass
        elif self.proc.poll() is None:
            try:
                os.killpg(self.proc.pid, sig)
            except OSError:
                pass

    def _keep(self, data):
        with self.lock:
            self.kept += data
            if len(self.kept) > KEEP:
                cut = len(self.kept) - KEEP * 3 // 4
                del self.kept[:cut]
                self.base += cut
        tell()


# --- testing a connection ------------------------------------------------------------------------------------------------------------

WORDS = [(r"Connection refused", "The device answers, but nothing listens on this port. Turn on SSH on the device, or correct the port of the connection."), (r"timed out|Operation timed out", "Nothing answered in time. The device is off, or a firewall drops the connection. Ping it in the Live Terminal first."),
         (r"No route to host|Network is unreachable", "There is no way to this device from the server of NetMedic. Check the address of the device, and whether the server may reach its network."), (r"no matching (host key type|key exchange method|cipher|MAC)", "The device offers only encryption that is too old for OpenSSH. Update its firmware."),
         (r"REMOTE HOST IDENTIFICATION HAS CHANGED|Host key verification failed", "The device shows another key than the one that was confirmed."), (r"Too many authentication failures|Permission denied", "The device refused this login. Check the user name and the stored login."),
         (r"Connection (closed|reset)|kex_exchange_identification", "The device ended the connection before the sign-in. It may allow only certain addresses.")]


def plain(text):
    for rule, words in WORDS:
        if re.search(rule, text):
            return words
    return "The connection did not work, and OpenSSH does not say why. Check with Ping and One port in the Live Terminal whether the device can be reached."


def _attempt(args, env, seconds=25):
    """Run ssh until it has signed in, ended or takes too long: (signed in?, what it said)."""
    try:
        p = subprocess.Popen(args[:1] + ["-v", "-N"] + args[1:], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=env, start_new_session=True)
    except OSError:
        raise UserError("the OpenSSH client is not installed on the server of NetMedic")
    said, end = b"", time.monotonic() + seconds
    poll = select.poll()
    poll.register(p.stderr, select.POLLIN)
    try:
        while time.monotonic() < end and len(said) < 1 << 18:
            if poll.poll(500):
                data = os.read(p.stderr.fileno(), 8192)
                if not data:
                    break
                said += data
                if re.search(rb"(?m)^Authenticated to ", said):
                    return True, said.decode("utf-8", "replace")
        else:
            said += b"\ntimed out"
        return False, said.decode("utf-8", "replace")
    finally:
        if p.poll() is None:
            os.killpg(p.pid, signal.SIGKILL)
        p.wait()
        p.stderr.close()


def host_key(ip, port, user):
    """(the key that the device shows, or None; why not). Nobody signs in for this."""
    seen = Hidden()
    try:
        _, said = _attempt(arguments(ip, port, user, seen.path, strict="accept-new", pty=False, auth="none", alias="netmedic-look"), dict(environment(), SSH_ASKPASS_REQUIRE="never"))
        words = seen.read().decode("ascii", "replace").split("\n")[0].split()
        key = " ".join(words[1:3])
        return (key, "") if HOSTKEY.match(key) else (None, plain(said))
    finally:
        seen.close()


def sign_in(ip, connection, secret):
    """Does the stored login work? Signs in and leaves at once; no command runs on the device."""
    args, env, holds = prepare(ip, connection, secret, pty=False)
    try:
        ok, said = _attempt(args, env)
        return ok, "" if ok else plain(said)
    finally:
        for x in holds:
            x.close()


def installed():
    return os.access(SSH, os.X_OK) and os.access(KEYGEN, os.X_OK)

