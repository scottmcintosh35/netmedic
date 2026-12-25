"""The browser interface: a small HTTP server that runs netmedic commands and streams their results.

Security model. Whoever signs in can probe the network from this host, so:
  * nothing but the login page and /healthz answers without a session;
  * commands start from the argparse definitions, as an argument list, never through a shell;
  * values can never be read as options, and files are only read and written in one folder;
  * state-changing requests need a custom header, which other web sites cannot send.
"""
import argparse
import hashlib
import hmac
import http.server
import json
import os
import pkgutil
import re
import secrets
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs, unquote, urlsplit

from . import dns, guide, kernel
from .core import VERSION, UserError, ui

ASSETS = {"/": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "text/javascript; charset=utf-8"),
          "/style.css": ("style.css", "text/css; charset=utf-8"), "/icon.svg": ("icon.svg", "image/svg+xml")}
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; "
       "base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
HIDDEN_COMMANDS = {"web", "completion", "tools"}
HIDDEN_OPTIONS = {"help", "json", "no_color", "netns"}
SAVED = {("capture", "write"): "capture-%s.pcap", ("report", "output"): "report-%s.txt", ("monitor", "log"): "monitor-%s.csv"}
DROPPED = {("snapshot", "file"), ("report", "output"), ("capture", "max_mb"), ("perf", "idle")}
MAIN = {"doctor": "offline", "check": "family", "links": "", "ping": "count size", "trace": "tcp udp port asn", "mtr": "count tcp port asn", "arp": "iface", "neigh": "iface",
        "lldp": "iface time", "dhcp": "iface", "port": "udp banner", "sockets": "listening established port", "tcp": "time", "firewall": "rules all",
        "listen": "udp time", "perf": "server udp time", "dns": "server compare trace dnssec", "http": "headers insecure", "tls": "starttls", "snmp": "community",
        "capture": "iface time count write", "watch": "count", "whois": "full", "pcap": "print", "monitor": "time log", "report": "redact offline",
        "route": "all", "sweep": "", "subnet": "split contains"}
LABELS = {"iface": "Interface", "df": "Do not fragment", "tos": "ToS", "ttl": "TTL", "dscp": "DSCP (QoS)", "sni": "Server name (SNI)", "asn": "Show network owners",
          "ip": "Address", "url": "URL", "udp": "UDP", "tcp": "TCP", "tls": "DNS over TLS", "oid": "OID", "v1": "SNMP version 1", "dnssec": "DNSSEC",
          "timeout": "Timeout (seconds)", "interval": "Interval (seconds)", "time": "Duration (seconds)", "size": "Payload size (bytes)", "queries": "Probes per hop",
          "max_hops": "Maximum hops", "no_names": "Skip name lookups", "portal_url": "Captive portal test URL", "max": "Largest size to try", "source": "Source address",
          "fail_after": "Misses that count as an outage", "old": "Compare", "new": "With", "no_follow": "Do not follow redirects", "no_promisc": "Only traffic to this host",
          "insecure": "Accept any certificate", "headers": "Show response headers", "method": "HTTP method", "community": "SNMP community", "all": "Show everything",
          "compare": "Compare resolvers", "trace": "Follow the delegation", "quiet": "Statistics only", "print": "List every packet", "top": "Rows per list",
          "rules": "Show the full rule set", "listening": "Listening only", "established": "Connections only", "server": "Server", "redact": "Hide private details", "full": "Full record",
          "banner": "Read the banner", "ports": "Ports", "parallel": "Ports at once", "type": "Record type", "values": "Networks", "split": "Split into /", "oid": "OID to walk", "count": "How many",
          "write": "Save as a Wireshark file", "output": "Save", "log": "Save every result as CSV", "file": "Capture file",
          "ntp": "NTP server", "internet": "Internet test addresses", "name": "Name", "once": "Exit after this many tests", "starttls": "STARTTLS"}
MAX_JOBS, KEEP_JOBS, MAX_EVENTS, MAX_SECONDS = 12, 40, 20000, 24 * 3600
MAX_UPLOAD, MAX_STORE, MAX_FAVORITES = 200 << 20, 2 << 30, 100
FILE_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}$")


# --- describing commands to the browser, and building argument lists from its answers -----------

def describe_commands():
    from .cli import GROUPS, build_parser
    _, commands = build_parser()
    samples = json.loads(pkgutil.get_data("netmedic", "samples.json").decode())
    out = []
    for name, c in commands.items():
        if name not in HIDDEN_COMMANDS:
            g, fields = guide.GUIDE[name], fields_of(name, c["parser"])
            examples = [{"run": run, "text": text, "values": guide.form_values(c["parser"], run, fields)} for run, text in g["examples"]]
            out.append({"name": name, "group": c["group"], "help": c["help"].replace(" (root)", ""), "fields": fields, "about": g["about"], "when": g["when"],
                        "read": g["read"], "examples": examples, "sample": samples.get(name)})
    return {"groups": [{"name": g, "note": n} for g, n in GROUPS], "commands": out}


def fields_of(command, parser):
    fields, by_dest = [], {}
    for a in parser._actions:
        if a.dest in HIDDEN_OPTIONS or (command, a.dest) in DROPPED:
            continue
        f = {"dest": a.dest, "label": LABELS.get(a.dest, a.dest.replace("_", " ").capitalize()), "help": (a.help or "").replace("%%", "%").replace("until Ctrl-C", "until you press Stop").replace("default: $NETMEDIC_SNMP_COMMUNITY, or public", "default: public"),
             "main": not a.option_strings or a.dest in MAIN.get(command, "").split(),
             "positional": not a.option_strings, "default": None, "required": False}
        if isinstance(a, argparse._StoreConstAction) and not isinstance(a, argparse._StoreTrueAction):
            if a.dest in by_dest:                       # -4 and -6 share one field
                by_dest[a.dest]["choices"].append([str(a.const), "IPv%s only" % a.const])
                continue
            f.update(kind="select", label="IP version", help="", choices=[["", "Automatic"], [str(a.const), "IPv%s only" % a.const]])
        elif isinstance(a, argparse._StoreTrueAction):
            f["kind"] = "flag"
        elif (command, a.dest) in SAVED:
            f["kind"] = "flag"
        elif command == "pcap" and a.dest == "file":
            f.update(kind="file", required=True)
        elif command == "diff":
            f.update(kind="snapshot", default=a.default)
        elif a.choices:
            f.update(kind="select", choices=[["", "None"]] + [[c, c] for c in a.choices])
        else:
            many = a.nargs in ("*", "+")
            f.update(kind="secret" if a.dest == "community" else "number" if a.type in (int, float) else "text", many=many,
                     integer=a.type is int, default=a.default if isinstance(a.default, (str, int, float)) else None,
                     required=f["positional"] and a.nargs not in ("?", "*"))
            if a.dest == "iface":
                f["kind"] = "iface"
        by_dest[a.dest] = f
        fields.append(f)
    return fields


def build_argv(command, values, folder):
    """Turn form values into (argument list, extra environment, saved file name). Raises UserError."""
    from .cli import build_parser
    _, commands = build_parser()
    if command not in commands or command in HIDDEN_COMMANDS:
        raise UserError("unknown command")
    parser = commands[command]["parser"]
    if not isinstance(values, dict) or len(values) > 60:
        raise UserError("bad request")
    known = {f["dest"]: f for f in fields_of(command, parser)}
    if set(values) - set(known):
        raise UserError("unknown option: %s" % ", ".join(sorted(map(str, set(values) - set(known)))))
    for group in parser._mutually_exclusive_groups:
        chosen = [known[a.dest]["label"] for a in group._group_actions if a.dest in known and values.get(a.dest) is True]
        if len(chosen) > 1:
            raise UserError("choose only one of: " + ", ".join(chosen))
    options, positionals, env, saved = [], [], {}, None
    for a in parser._actions:
        f, v = known.get(a.dest), values.get(a.dest)
        if v in (None, "") and f and f["positional"] and f["default"] is not None:
            v = f["default"]                           # so that a later positional keeps its place
        if f is None or v is None or v is False or v == "":
            if f and f["required"]:
                raise UserError("%s is required" % f["label"])
            continue
        if f["kind"] == "flag":
            if v is not True:
                raise UserError("%s must be on or off" % f["label"])
            if (command, a.dest) in SAVED:
                saved = SAVED[command, a.dest] % (time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2))
                options.append("%s=%s" % (a.option_strings[-1], os.path.join(folder, saved)))
            else:
                options.append(a.option_strings[-1])
            continue
        v = str(v).strip()
        if len(v) > 2000 or re.search(r"[\x00-\x1f\x7f]", v):
            raise UserError("%s contains characters that are not allowed" % f["label"])
        if f["kind"] == "select":
            if v not in [c[0] for c in f["choices"]]:
                raise UserError("bad choice for %s" % f["label"])
            if isinstance(a, argparse._StoreConstAction):
                if str(a.const) == v:
                    options.append(a.option_strings[-1])
                continue
        if f["kind"] in ("file", "snapshot"):
            if not FILE_NAME.match(v):
                raise UserError("bad file name")
            if f["kind"] == "file":
                v = os.path.join(folder, v)
                if not os.path.isfile(v):
                    raise UserError("that file no longer exists")
        elif a.dest == "name" and command == "snapshot" and not FILE_NAME.match(v):
            raise UserError("snapshot names may only contain letters, digits, dot, dash and underscore")
        if f["kind"] == "secret":
            env["NETMEDIC_SNMP_COMMUNITY"] = v         # an argument would be visible in the process list
            continue
        if f["kind"] == "number":
            try:
                int(v) if a.type is int else float(v)
            except ValueError:
                raise UserError("%s must be a number" % f["label"])
        words = v.split() if f.get("many") else [v]
        if command == "dns" and a.dest != "server":                           # dig style: "example.com @1.1.1.1"
            options += ["--server=" + w[1:] for w in v.split() if len(w) > 1 and w[0] == "@"]
            words = [w for w in v.split() if w[0] != "@"]
        if f["positional"]:
            if any(w.startswith("-") for w in words):
                raise UserError("%s may not start with a dash" % f["label"])
            positionals += words
        else:
            options.append("%s=%s" % (a.option_strings[-1], v))
    if command == "report" and not saved:
        saved = SAVED["report", "output"] % (time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2))
        options.append("--output=" + os.path.join(folder, saved))
    if command == "capture" and saved:
        options.append("--max-mb=200")
    return [command] + options + (["--"] + positionals if positionals else []), env, saved


def title_of(command, argv, saved, folder):
    """How a run is called on the page: like the command line, target first, without the server's folders."""
    split = argv.index("--") if "--" in argv else len(argv)
    words = argv[split + 1:] + [a for a in argv[1:split] if not a.startswith("--max-mb=")]
    text = " ".join([command] + [a.replace(folder + os.sep, "") for a in words])
    return text.replace("=" + saved, "") if saved else text


# --- running commands --------------------------------------------------------------------------------

class Job:
    def __init__(self, command, argv, env, saved, folder, values):
        self.id = secrets.token_hex(8)
        self.command, self.saved, self.started, self.ended, self.code = command, saved, time.time(), None, None
        self.title, self.values = title_of(command, argv, None, folder), values
        self.events, self.stopped = [], False
        self.changed = threading.Condition()
        script = os.path.abspath(sys.argv[0])
        run = ["-m", "netmedic"] if script.endswith("__main__.py") else [script]
        full = {k: v for k, v in os.environ.items() if not k.startswith("NETMEDIC_PASSWORD")}
        full.update(env, NETMEDIC_EVENTS="1", PYTHONUNBUFFERED="1")
        if run[0] == "-m":
            full["PYTHONPATH"] = os.path.dirname(os.path.dirname(script))
        self.process = subprocess.Popen([sys.executable] + run + argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, cwd=folder, env=full, start_new_session=True)
        threading.Thread(target=self._read, daemon=True).start()

    def add(self, event):
        with self.changed:
            if len(self.events) == MAX_EVENTS:
                self.events.append({"t": "item", "severity": "warn", "text": "Too much output: further lines are not shown", "hint": None})
            if len(self.events) <= MAX_EVENTS or event["t"] in ("head", "table", "item", "pairs") and len(self.events) < MAX_EVENTS + 500 or event["t"] == "done":
                self.events.append(event)
            self.changed.notify_all()

    def _read(self):
        for line in self.process.stdout:
            text = line.decode("utf-8", "replace").rstrip("\n")
            try:
                event = json.loads(text)
                if not isinstance(event, dict) or event.get("t") not in ("head", "item", "table", "pairs", "line"):
                    raise ValueError
            except ValueError:
                event = {"t": "line", "text": text, "style": None}
            self.add(event)
        self.code = self.process.wait()
        self.ended = time.time()
        self.add({"t": "done", "code": self.code, "stopped": self.stopped, "file": self.saved})

    def stop(self):
        """Ask politely first, so that the command can still print its summary."""
        if self.ended:
            return
        self.stopped = True

        def work():
            for sig, wait in ((signal.SIGINT, 8), (signal.SIGKILL, 5)):
                try:
                    os.killpg(self.process.pid, sig)
                except OSError:
                    return
                end = time.time() + wait
                while time.time() < end:
                    if self.ended:
                        return
                    time.sleep(0.1)
        threading.Thread(target=work, daemon=True).start()

    def summary(self):
        verdict = next((e["text"] for e in reversed(self.events) if e["t"] == "item" and e["severity"] in ("bad", "warn", "ok")), None)
        return {"now": time.time(), "id": self.id, "command": self.command, "title": self.title, "started": self.started, "ended": self.ended,
                "code": self.code, "stopped": self.stopped, "file": self.saved, "values": self.values, "verdict": verdict if self.ended else None}


def without_secrets(command, values):
    """Form values that may be stored and shown again."""
    return {k: v for k, v in values.items() if not (command == "snmp" and k == "community") and v not in (None, "", False)}


class App:
    """State shared by all requests."""

    def __init__(self, password, data, secure=False):
        self.password = hashlib.sha256(password.encode()).digest()
        self.data, self.folder, self.secure = data, os.path.join(data, "files"), secure
        os.makedirs(self.folder, mode=0o700, exist_ok=True)
        os.environ["XDG_STATE_HOME"] = data            # snapshots of the child processes go here too
        self.sessions, self.failures, self.jobs = {}, {}, {}
        self.lock = threading.Lock()
        self.commands = describe_commands()
        self.favorites = self._load_favorites()

    def _load_favorites(self):
        try:
            with open(os.path.join(self.data, "favorites.json"), encoding="utf-8") as f:
                known = {c["name"] for c in self.commands["commands"]}
                return [{"command": x["command"], "values": dict(x["values"]), "title": str(x["title"])} for x in json.load(f) if x["command"] in known]
        except (OSError, ValueError, KeyError, TypeError):
            return []

    def star(self, command, values, on):
        """Add or remove a favorite: a tool (no values), or a tool with everything filled in."""
        if not isinstance(values, dict) or not isinstance(on, bool) or command not in [c["name"] for c in self.commands["commands"]]:
            raise UserError("bad request")
        values = without_secrets(command, values)
        with self.lock:
            new = [f for f in self.favorites if (f["command"], f["values"]) != (command, values)]
            if on:
                if len(new) >= MAX_FAVORITES:
                    raise UserError("there are already %d favorites; remove one first" % MAX_FAVORITES)
                title = command
                if values:
                    argv, _, saved = build_argv(command, values, self.folder)
                    title = title_of(command, argv, saved, self.folder)
                new.append({"command": command, "values": values, "title": title})
            path = os.path.join(self.data, "favorites.json")
            try:
                with open(path + ".part", "w", encoding="utf-8") as f:
                    json.dump(new, f, indent=1)
                os.replace(path + ".part", path)
            except OSError as e:
                raise UserError("cannot save the favorites: %s" % e.strerror)
            self.favorites = new
            return new

    def login(self, password, address):
        """A session token, None for a wrong password, or the seconds to wait after too many tries."""
        now = time.time()
        with self.lock:
            recent = [t for t in self.failures.get(address, []) if now - t < 900]
            if len(recent) >= 5 and now - recent[-1] < min(900, 30 * 2 ** (len(recent) - 5)):
                return int(min(900, 30 * 2 ** (len(recent) - 5)) - (now - recent[-1])) + 1
            if not hmac.compare_digest(hashlib.sha256(password.encode("utf-8", "replace")).digest(), self.password):
                if len(self.failures) > 5000:
                    self.failures.clear()
                self.failures[address] = recent + [now]
                return None
            self.failures.pop(address, None)
            self.sessions = {k: t for k, t in self.sessions.items() if t > now}
            token = secrets.token_urlsafe(32)
            self.sessions[hashlib.sha256(token.encode()).hexdigest()] = now + 12 * 3600
            return token

    def valid(self, token):
        key = hashlib.sha256(token.encode("utf-8", "replace")).hexdigest()
        with self.lock:
            if self.sessions.get(key, 0) < time.time():
                return False
            self.sessions[key] = time.time() + 12 * 3600
            return True

    def logout(self, token):
        with self.lock:
            self.sessions.pop(hashlib.sha256(token.encode()).hexdigest(), None)

    def start(self, command, values):
        argv, env, saved = build_argv(command, values, self.folder)
        with self.lock:
            if sum(j.ended is None for j in self.jobs.values()) >= MAX_JOBS:
                raise UserError("%d commands are already running; stop one first" % MAX_JOBS)
            job = Job(command, argv, env, saved, self.folder, without_secrets(command, values))
            self.jobs[job.id] = job
            done = [j for j in self.jobs.values() if j.ended]
            for old in sorted(done, key=lambda j: j.started)[:max(0, len(self.jobs) - KEEP_JOBS)]:
                del self.jobs[old.id]
        return job

    def tidy(self):
        while True:
            time.sleep(30)
            for j in list(self.jobs.values()):
                if not j.ended and time.time() - j.started > MAX_SECONDS:
                    j.stop()

    def files(self):
        out = []
        for name in os.listdir(self.folder):
            path = os.path.join(self.folder, name)
            if FILE_NAME.match(name) and os.path.isfile(path) and not name.endswith(".part"):
                st = os.stat(path)
                out.append({"name": name, "size": st.st_size, "modified": st.st_mtime})
        return sorted(out, key=lambda f: -f["modified"])

    def snapshots(self):
        try:
            return sorted(n[:-5] for n in os.listdir(os.path.join(self.data, "netmedic")) if n.endswith(".json"))
        except OSError:
            return []

    def overview(self):
        links = kernel.links()
        addrs = kernel.addresses()
        gateway = next((r for r in sorted(kernel.routes(), key=lambda r: (r["family"], r["metric"])) if r["dst"] == "default"), None)
        return {"host": socket.gethostname(), "version": VERSION, "time": time.time(), "root": os.geteuid() == 0,
                "gateway": gateway and gateway["gateway"], "gateway_iface": gateway and gateway["iface"],
                "dns": [ip for ip, _ in dns.resolvers()], "links": [{
                    "name": l["name"], "up": l["admin_up"] and l["carrier"], "kind": l["kind"], "loopback": l["loopback"], "member": l["master"],
                    "rx_bytes": l["stats"].get("rx_bytes", 0), "tx_bytes": l["stats"].get("tx_bytes", 0),
                    "errors": l["stats"].get("rx_errors", 0) + l["stats"].get("tx_errors", 0),
                    "addresses": [a["address"] for a in addrs if a["iface"] == l["name"] and a["scope"] == "global"]} for l in links]}


class Reply(Exception):
    def __init__(self, code, data):
        super().__init__(code)
        self.code, self.data = code, data


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version, sys_version = "netmedic", ""
    timeout = 30
    app = None

    def log_message(self, fmt, *args):
        pass

    def _head(self, code, kind, length=None, extra=()):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        for k, v in (("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"), ("Content-Security-Policy", CSP),
                     ("Cache-Control", "no-store"), ("X-Frame-Options", "DENY")) + tuple(extra):
            self.send_header(k, v)
        if length is None:
            self.close_connection = True
        else:
            self.send_header("Content-Length", str(length))
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()

    def _json(self, data, code=200, extra=()):
        body = json.dumps(data, default=str).encode()
        self._head(code, "application/json", len(body), extra)
        if self.command != "HEAD":
            self.wfile.write(body)

    def _token(self):
        m = re.search(r"(?:^|;\s*)netmedic_session=([\w-]{20,100})", self.headers.get("Cookie", ""))
        return m.group(1) if m else ""

    def _body(self, limit):
        length = self.headers.get("Content-Length", "")
        if not length.isdigit():
            raise Reply(411, {"error": "length required"})
        if int(length) > limit:
            raise Reply(413, {"error": "that is too large (limit %d MB)" % (limit >> 20 or 1)})
        return int(length)

    def _request_json(self):
        try:
            data = json.loads(self.rfile.read(self._body(65536)).decode())
            if not isinstance(data, dict):
                raise ValueError
            return data
        except ValueError:
            raise Reply(400, {"error": "bad request"})

    def _dispatch(self):
        url = urlsplit(self.path)
        try:
            if self.command in ("POST", "DELETE") and self.headers.get("X-Netmedic") != "1":
                raise Reply(403, {"error": "missing request header"})
            self._route(url.path, parse_qs(url.query))
        except (Reply, UserError) as e:
            if self.command != "GET":                  # an unread body must not be parsed as the next request
                self.close_connection = True
            self._json(*((e.data, e.code) if isinstance(e, Reply) else ({"error": str(e)}, 400)))
        except (BrokenPipeError, ConnectionError, socket.timeout, ssl.SSLError):
            self.close_connection = True

    do_GET = do_HEAD = do_POST = do_DELETE = _dispatch

    def _route(self, path, query):
        app, get = self.app, self.command in ("GET", "HEAD")
        if get and path in ASSETS:
            name, kind = ASSETS[path]
            body = pkgutil.get_data("netmedic", "webui/" + name)
            self._head(200, kind, len(body))
            if self.command != "HEAD":
                self.wfile.write(body)
            return
        if get and path == "/healthz":
            return self._json({"ok": True})
        if self.command == "POST" and path == "/api/login":
            result = app.login(str(self._request_json().get("password", "")), self.client_address[0])
            if result is None:
                time.sleep(0.5)
                raise Reply(401, {"error": "Wrong password"})
            if isinstance(result, int):
                raise Reply(429, {"error": "Too many attempts. Try again in %d seconds." % result})
            cookie = "netmedic_session=%s; HttpOnly; SameSite=Strict; Path=/; Max-Age=%d%s" % (result, 7 * 86400, "; Secure" if app.secure else "")
            return self._json({"ok": True}, extra=(("Set-Cookie", cookie),))
        if not app.valid(self._token()):
            raise Reply(401, {"error": "Please sign in"})
        if self.command == "POST" and path == "/api/logout":
            self._request_json()
            app.logout(self._token())
            return self._json({"ok": True}, extra=(("Set-Cookie", "netmedic_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"),))
        if get and path == "/api/commands":
            return self._json(app.commands)
        if get and path == "/api/favorites":
            return self._json(app.favorites)
        if self.command == "POST" and path == "/api/favorites":
            r = self._request_json()
            return self._json(app.star(r.get("command"), r.get("values", {}), r.get("on")))
        if get and path == "/api/overview":
            return self._json(app.overview())
        if get and path == "/api/jobs":
            return self._json([j.summary() for j in sorted(app.jobs.values(), key=lambda j: -j.started)])
        if self.command == "POST" and path == "/api/jobs":
            r = self._request_json()
            return self._json(app.start(r.get("command"), r.get("values", {})).summary(), 201)
        m = re.match(r"^/api/jobs/([0-9a-f]{16})(/events|/stop)?$", path)
        if m:
            job = app.jobs.get(m.group(1))
            if not job:
                raise Reply(404, {"error": "That run is no longer available"})
            if get and m.group(2) == "/events":
                return self._stream(job, query)
            if self.command == "POST" and m.group(2) == "/stop":
                self._request_json()
                job.stop()
                return self._json({"ok": True})
            if get and not m.group(2):
                return self._json(job.summary())
        if get and path == "/api/files":
            return self._json({"files": app.files(), "snapshots": app.snapshots()})
        m = re.match(r"^/api/files/([^/]+)$", path)
        if m:
            name = unquote(m.group(1))
            if not FILE_NAME.match(name):
                raise Reply(400, {"error": "File names may only contain letters, digits, dot, dash and underscore"})
            return self._file(name)
        raise Reply(404, {"error": "not found"})

    def _file(self, name):
        path = os.path.join(self.app.folder, name)
        if self.command == "POST":
            if not re.search(r"\.(pcap|pcapng|cap)$", name):
                raise Reply(400, {"error": "Only .pcap, .pcapng and .cap files can be uploaded"})
            left = self._body(MAX_UPLOAD)
            if left + sum(f["size"] for f in self.app.files()) > MAX_STORE or left > shutil.disk_usage(self.app.folder).free // 2:
                raise Reply(507, {"error": "Not enough room: delete some files first"})
            part = "%s.%s.part" % (path, secrets.token_hex(4))
            try:
                with open(part, "wb") as f:
                    while left:
                        data = self.rfile.read(min(left, 1 << 16))
                        if not data:
                            raise ConnectionError
                        f.write(data)
                        left -= len(data)
                os.replace(part, path)
            finally:
                if os.path.exists(part):
                    os.unlink(part)
            return self._json({"name": name}, 201)
        try:
            if self.command == "DELETE":
                os.unlink(path)
                return self._json({"ok": True})
            with open(path, "rb") as f:
                self._head(200, "application/octet-stream", os.fstat(f.fileno()).st_size, (("Content-Disposition", 'attachment; filename="%s"' % name),))
                if self.command != "HEAD":
                    shutil.copyfileobj(f, self.wfile)
        except FileNotFoundError:
            raise Reply(404, {"error": "That file no longer exists"})

    def _stream(self, job, query):
        """Server-sent events: everything so far, then live output until the command ends."""
        start = self.headers.get("Last-Event-ID") or query.get("from", ["0"])[0]
        n = int(start) if start.isdigit() else 0
        self._head(200, "text/event-stream", extra=(("X-Accel-Buffering", "no"),))
        while True:
            with job.changed:
                if len(job.events) <= n and not job.ended:
                    job.changed.wait(15)
                batch = job.events[n:n + 500]
            if not batch and job.ended and n >= len(job.events):
                return
            if not batch:
                self.wfile.write(b": still running\n\n")
            for e in batch:
                n += 1
                self.wfile.write(b"id: %d\ndata: %s\n\n" % (n, json.dumps(e).encode()))
            self.wfile.flush()
            if batch and batch[-1]["t"] == "done":
                return


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64

    def __init__(self, address, handler, context=None):
        self.address_family = socket.AF_INET6 if ":" in address[0] else socket.AF_INET
        self.context, self.slots = context, threading.BoundedSemaphore(200)
        super().__init__(address, handler)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            return self.shutdown_request(request)
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            if self.context:                     # here, so that a slow handshake blocks only its own thread
                request.settimeout(10)
                request = self.context.wrap_socket(request, server_side=True)
            super().process_request_thread(request, client_address)
        except (OSError, ssl.SSLError):
            self.shutdown_request(request)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], (OSError, ssl.SSLError)):
            super().handle_error(request, client_address)


def get_password(data):
    """(password, was it generated just now). Order: file, environment, stored, new."""
    path = os.environ.get("NETMEDIC_PASSWORD_FILE")
    if path:
        try:
            with open(path, encoding="utf-8") as f:
                password = f.read().strip()
        except OSError as e:
            raise UserError("cannot read NETMEDIC_PASSWORD_FILE: %s" % e.strerror)
    else:
        password = os.environ.get("NETMEDIC_PASSWORD", "")
    if password:
        if len(password) < 10:
            raise UserError("the password must have at least 10 characters")
        return password, False
    stored = os.path.join(data, "password")
    try:
        with open(stored, encoding="utf-8") as f:
            password = f.read().strip()
        if len(password) >= 10:
            return password, False
    except FileNotFoundError:
        pass
    password = secrets.token_urlsafe(15)
    with os.fdopen(os.open(stored, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        f.write(password + "\n")
    return password, True


def cmd_web(args):
    data = os.path.abspath(args.data or os.environ.get("NETMEDIC_DATA") or os.path.join(os.path.expanduser("~"), ".local", "state", "netmedic-web"))
    port = args.port or os.environ.get("NETMEDIC_PORT") or "8787"
    if not str(port).isdigit() or not 0 < int(port) < 65536:
        raise UserError("bad port: %s" % port)
    bind = args.bind or os.environ.get("NETMEDIC_BIND") or "127.0.0.1"
    cert, key = args.cert or os.environ.get("NETMEDIC_CERT"), args.key or os.environ.get("NETMEDIC_KEY")
    try:
        os.makedirs(data, mode=0o700, exist_ok=True)
        password, new = get_password(data)
        context = None
        if cert:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(cert, key or None)
        Handler.app = App(password, data, bool(context))
    except OSError as e:
        raise UserError("cannot start: %s" % e)
    try:
        server = Server((bind, int(port)), Handler, context)
    except OSError as e:
        raise UserError("cannot listen on %s port %s: %s" % (bind, port, e.strerror))
    threading.Thread(target=Handler.app.tidy, daemon=True).start()
    shown = socket.gethostname() if bind in ("0.0.0.0", "::") else bind
    ui.head("netmedic %s web interface" % VERSION)
    ui.line("  http%s://%s:%s/" % ("s" if context else "", "[%s]" % shown if ":" in shown else shown, port))
    if new:
        ui.line("  password: %s   (made up now, stored in %s)" % (password, os.path.join(data, "password")))
    if not context and bind not in ("127.0.0.1", "::1", "localhost"):
        ui.item("warn", "plain HTTP: use it on a trusted network, or add --cert and --key, or put an HTTPS proxy in front")

    def leave(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, leave)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    for j in Handler.app.jobs.values():
        if not j.ended:
            try:
                os.killpg(j.process.pid, signal.SIGKILL)
            except OSError:
                pass
    return {}, 0


def register(add):
    p = add("web", "Help", "the browser interface", cmd_web)
    p.add_argument("-p", "--port", type=int, help="default 8787, or $NETMEDIC_PORT")
    p.add_argument("--bind", help="address to listen on (default 127.0.0.1; 0.0.0.0 = every network), or $NETMEDIC_BIND")
    p.add_argument("--data", help="folder for captures, reports and snapshots, or $NETMEDIC_DATA")
    p.add_argument("--cert", help="certificate file (PEM) for HTTPS")
    p.add_argument("--key", help="its private key")
