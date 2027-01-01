"""The browser interface: a small HTTP server that runs netmedic commands and streams their results.

Security model. Whoever signs in can probe the network from this host, so:
  * nothing but the login page and /healthz answers without a session;
  * every request is checked against the role of whoever sends it (permissions.py), whatever the page shows;
  * passwords, tokens and sensitive parts of addresses are removed before anything is kept (privacy.py);
  * commands start from the argparse definitions, as an argument list, never through a shell;
  * values can never be read as options, and files are only read and written in one folder;
  * state-changing requests need a custom header, which other web sites cannot send.
"""
import argparse
import gzip
import hashlib
import html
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

from . import addressplan, accesslog, boards, branding, dns, early, endpoints, glpi_oauth, guide, journal, kernel, lookroutes, makers, permissions, profiles, reports, results, settings, signin, sso, summaries, terminal, voipwatch, wallboards, workflows
from .access import Access
from .backup import Backups
from .connections import installed
from .baselines import Baselines
from .core import VERSION, UserError, ui
from .dashstore import Desk as Look
from .depends import Depends
from .history import History
from .monitoring import PERIODS, Monitor
from .outages import Outages
from .permissions import MAIN, allowed
from .profile import Recorder
from .privacy import HIDDEN, display_target, safe_text, safe_values
from .mailing import Mailing
from .trail import Trail
from .wizard import Wizard

SCRIPTS = ["terminal", "app", "api", "access", "account", "qr", "dashboard", "simple", "advanced", "results", "charts", "reports", "reporting", "mailings", "settings", "help", "icons", "print", "monitor", "changes", "watching", "incidents", "notices", "calendar", "warnings", "outages", "outageview", "depend", "changelog", "tablekit", "views", "devices", "addresses", "phones", "device", "sites", "system", "setup", "connections", "ports", "traps", "logs", "wazuh", "wazuhrows", "zabbix", "netbox", "glpi", "glpiimport", "glpirepair", "glpinets", "devicenet", "importpreview", "virt", "virtparts", "virtguests", "virtha", "virtceph", "virtsave", "virtplan", "virtset", "meraki", "merakiparts", "merakiswitch", "merakidevice", "merakiclients", "merakireview", "merakiconf", "traffic", "merakiset", "merakisync", "merakiwifi", "makers", "merakialerts", "merakihome", "trace", "columns", "importer", "tickets", "termview", "termlink", "termpanes", "termguide", "termready", "termssh", "pdf", "about", "frame", "search", "branding", "widgets", "boardgrid", "boards", "boardedit", "wall", "walls", "known", "techhome", "statusview", "statuspage", "status", "map", "mapdraw", "mapmany", "mapside", "maplayout"]
STYLES = ["style", "frame", "boards", "wall", "map", "device", "status", "reports", "terminal", "virt", "meraki"]
VENDOR = {"xterm.mjs": "text/javascript; charset=utf-8", "xterm-fit.mjs": "text/javascript; charset=utf-8", "xterm-search.mjs": "text/javascript; charset=utf-8", "xterm-links.mjs": "text/javascript; charset=utf-8", "xterm.css": "text/css; charset=utf-8", "xterm-license.txt": "text/plain; charset=utf-8"}          # xterm.js, unchanged; only the Live Terminal loads it
ASSETS = {"/": ("index.html", "text/html; charset=utf-8"), "/wall": ("wall.html", "text/html; charset=utf-8"), "/status": ("status.html", "text/html; charset=utf-8"), "/icon.svg": ("icon.svg", "image/svg+xml")}
ASSETS.update({"/%s.js" % n: (n + ".js", "text/javascript; charset=utf-8") for n in SCRIPTS})
ASSETS.update({"/" + n: (n, kind) for n, kind in VENDOR.items()})
ASSETS.update({"/%s.css" % n: (n + ".css", "text/css; charset=utf-8") for n in STYLES})
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; "
       "base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
HIDDEN_COMMANDS = {"web", "completion", "tools", "solve", "history"}
HIDDEN_OPTIONS = {"help", "json", "no_color", "netns"}
SAVED = {("capture", "write"): "capture-%s.pcap", ("report", "output"): "report-%s.txt", ("monitor", "log"): "monitor-%s.csv"}
DROPPED = {("snapshot", "file"), ("report", "output"), ("capture", "max_mb"), ("perf", "idle")}
SHOWN_FIRST = {"doctor": "offline", "check": "family", "links": "", "ping": "count size", "trace": "tcp udp port asn", "mtr": "count tcp port asn", "arp": "iface", "neigh": "iface",
        "lldp": "iface time", "dhcp": "iface", "port": "udp banner", "sockets": "listening established port", "tcp": "time", "firewall": "rules all",
        "listen": "udp time", "perf": "server udp time", "dns": "server compare trace dnssec", "http": "headers insecure", "tls": "starttls", "snmp": "community user auth auth_password priv priv_password",
        "capture": "iface time count write", "watch": "count", "whois": "full", "pcap": "print", "monitor": "time log", "report": "redact offline",
        "route": "all", "sweep": "", "subnet": "split contains"}
LABELS = {"iface": "Interface", "df": "Do not fragment", "tos": "ToS", "ttl": "TTL", "dscp": "DSCP (QoS)", "sni": "Server name (SNI)", "asn": "Show network owners",
          "ip": "Address", "url": "URL", "udp": "UDP", "tcp": "TCP", "tls": "DNS over TLS", "oid": "OID", "v1": "SNMP version 1", "dnssec": "DNSSEC",
          "timeout": "Timeout (seconds)", "interval": "Interval (seconds)", "time": "Duration (seconds)", "size": "Payload size (bytes)", "queries": "Probes per hop",
          "max_hops": "Maximum hops", "no_names": "Skip name lookups", "portal_url": "Captive portal test URL", "max": "Largest size to try", "source": "Source address",
          "fail_after": "Misses that count as an outage", "old": "Compare", "new": "With", "no_follow": "Do not follow redirects", "no_promisc": "Only traffic to this host",
          "insecure": "Accept any certificate", "headers": "Show response headers", "method": "HTTP method", "community": "SNMP community", "user": "User name (version 3)", "auth": "Signing in (version 3)", "auth_password": "Password for signing in", "priv": "Encryption (version 3)", "priv_password": "Password for encryption", "all": "Show everything",
          "compare": "Compare resolvers", "trace": "Follow the delegation", "quiet": "Statistics only", "print": "List every packet", "top": "Rows per list",
          "rules": "Show the full rule set", "listening": "Listening only", "established": "Connections only", "server": "Server", "redact": "Hide private details", "full": "Full record",
          "banner": "Read the banner", "ports": "Ports", "parallel": "Ports at once", "type": "Record type", "values": "Networks", "split": "Split into /", "oid": "OID to walk", "count": "How many",
          "write": "Save as a Wireshark file", "output": "Save", "log": "Save every result as CSV", "file": "Capture file",
          "ntp": "NTP server", "internet": "Internet test addresses", "name": "Name", "once": "Exit after this many tests", "starttls": "STARTTLS"}
MAX_JOBS, KEEP_JOBS, MAX_EVENTS, MAX_SECONDS = 12, 40, 20000, 24 * 3600
MAX_PER_USER, SOLVE_SECONDS = 3, 300                    # running tests of one standard user; time limit of a guided test
MAX_UPLOAD, MAX_STORE, MAX_FAVORITES = 200 << 20, 2 << 30, 100
SECRETS = {"community": "NETMEDIC_SNMP_COMMUNITY", "auth_password": "NETMEDIC_SNMP_AUTH", "priv_password": "NETMEDIC_SNMP_PRIV"}          # fields of the SNMP tool that are never stored, and how the tool gets them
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
        f = {"dest": a.dest, "label": LABELS.get(a.dest, a.dest.replace("_", " ").capitalize()), "help": (a.help or "").replace("%%", "%").replace("until Ctrl-C", "until you press Stop").replace("default: $NETMEDIC_SNMP_COMMUNITY, or public", "default: public").replace("default: $NETMEDIC_SNMP_AUTH", "at least 8 characters").replace("default: $NETMEDIC_SNMP_PRIV", "at least 8 characters"),
             "main": not a.option_strings or a.dest in SHOWN_FIRST.get(command, "").split(),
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
            f.update(kind="secret" if a.dest in SECRETS else "number" if a.type in (int, float) else "text", many=many,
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
        if HIDDEN in v:
            raise UserError("%s contained a password or token, which is never stored. Type it again." % f["label"])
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
            env[SECRETS[a.dest]] = v                   # an argument would be visible in the process list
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
    """One run: a child process while it lasts, afterwards its result and, if the settings allow it, its output."""

    def __init__(self, record):
        self.__dict__.update(record)
        self.process, self.original = None, None
        self.changed = threading.Condition()

    @classmethod
    def new(cls, command, argv, env, saved, folder, values, owner, title=None, problem=None, note="", limit=MAX_SECONDS, network=None, on_end=None):
        job = cls({"id": secrets.token_hex(8), "command": command, "title": title or safe_text(title_of(command, argv, None, folder)), "problem": problem, "owner": owner, "note": note,
                   "values": values, "started": time.time(), "ended": None, "code": None, "stopped": False, "timed_out": False, "file": saved, "status": results.RUNNING,
                   "result": None, "network": network, "host": socket.gethostname(), "verdict": None})
        job.events, job.limit, job.on_end, job.severities = [], limit, on_end, set()
        script = os.path.abspath(sys.argv[0])
        run = ["-m", "netmedic"] if script.endswith("__main__.py") else [script]
        full = {k: v for k, v in os.environ.items() if not k.startswith("NETMEDIC_PASSWORD")}
        full.update(env, NETMEDIC_EVENTS="1", PYTHONUNBUFFERED="1")
        if run[0] == "-m":
            full["PYTHONPATH"] = os.path.dirname(os.path.dirname(script))
        job.process = subprocess.Popen([sys.executable] + run + argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                       stderr=subprocess.STDOUT, cwd=folder, env=full, start_new_session=True)
        return job

    def follow(self):
        threading.Thread(target=self._read, daemon=True).start()

    def record(self):
        return {k: getattr(self, k) for k in ("id", "command", "title", "problem", "owner", "note", "values", "started", "ended", "code", "stopped", "timed_out", "file", "status", "result", "network", "host", "verdict")}

    def add(self, event):
        with self.changed:
            if len(self.events) == MAX_EVENTS:
                self.events.append({"t": "item", "severity": "warn", "text": "Too much output: further lines are not shown", "hint": None})
            if len(self.events) <= MAX_EVENTS or event["t"] in ("head", "table", "item", "pairs") and len(self.events) < MAX_EVENTS + 500 or event["t"] in ("done", "result", "step"):
                self.events.append(event)
            self.changed.notify_all()

    def _read(self):
        for line in self.process.stdout:
            text = line.decode("utf-8", "replace").rstrip("\n")
            try:
                event = json.loads(text)
                if not isinstance(event, dict) or event.get("t") not in ("head", "item", "table", "pairs", "line", "plan", "step", "progress", "sample", "result"):
                    raise ValueError
            except ValueError:
                event = {"t": "line", "text": text, "style": None}
            event = safe_values(event)
            if event["t"] == "item":
                self.severities.add(event["severity"])
                if event["severity"] in ("bad", "warn", "ok"):
                    self.verdict = event["text"]
            elif event["t"] == "result":
                self.result = event["data"]
            self.add(event)
        self.code = self.process.wait()
        if self.timed_out or self.stopped:
            self.status = results.INCOMPLETE if self.timed_out else results.STOPPED
        else:
            self.status = self.result["status"] if self.result else results.status_of_run(self.code, False, self.severities)
        if self.result and self.status != self.result["status"]:
            self.result.update(status=self.status, status_text=results.STATUS[self.status])
        self.ended = time.time()
        self.add({"t": "done", "code": self.code, "stopped": self.stopped, "timed_out": self.timed_out, "file": self.file, "status": self.status, "status_text": results.STATUS[self.status]})
        self.on_end(self)

    def stop(self, timed_out=False):
        """Ask politely first, so that the command can still print its summary."""
        if self.ended or self.stopped or self.timed_out:
            return
        self.stopped, self.timed_out = not timed_out, timed_out
        # A command that is still starting may not hear it, so ask again. Once it has shown something, a second time would cut off its summary.
        asking = ((signal.SIGINT, 12),) if self.events else ((signal.SIGINT, 1),) * 12

        def work():
            for sig, wait in asking + ((signal.SIGKILL, 5),):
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

    def summary(self, technical=True):
        r = self.result or {}
        out = {"now": time.time(), "id": self.id, "report_id": reports.report_id(self.record()), "problem": self.problem, "title": self.title if technical or not self.problem else r.get("problem") or self.title, "target": r.get("target"),
               "started": self.started, "ended": self.ended, "stopped": self.stopped, "timed_out": self.timed_out, "status": self.status, "status_text": results.STATUS[self.status], "note": self.note,
               "headline": r.get("headline"), "failures": r.get("failures"), "warnings": r.get("warnings"), "score": (r.get("health") or {}).get("score")}
        if technical:
            out.update(command=self.command, code=self.code, file=self.file, values=self.values, verdict=self.verdict if self.ended else None, owner=self.owner, output=self.events is not None)
        return out


def without_secrets(command, values):
    """Form values that may be stored and shown again."""
    return {k: display_target(v) if isinstance(v, str) else v for k, v in values.items() if k not in SECRETS and v not in (None, "", False)}


SSO_PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">%s<title>NetMedic</title><link rel="icon" href="/icon.svg" type="image/svg+xml"><link rel="stylesheet" href="/style.css"></head>
<body><main id="login" class="panel"><div class="brand"><img src="/icon.svg" alt="" width="40" height="40"><h1>NetMedic</h1></div><h2>%s</h2><p>%s</p><p><a class="button primary" href="%s">Continue</a></p></main></body></html>
"""
SSO_DONE = (SSO_PAGE % ('<meta http-equiv="refresh" content="0; url=/">', "You are signed in", "One moment, NetMedic opens.", "/")).encode()
ONLY_ASKS = ("/api/terminal", "/api/widgets", "/api/notices/read", "/api/brand/try", "/api/map/layout")        # sent often, and nothing changes that others see
HERE = tuple("/api/" + x for x in ("solve", "status", "jobs", "commands", "overview", "favorites", "files", "monitor", "changes", "baselines", "warnings", "devices", "device", "addresses", "plan", "phones", "map", "services", "system", "connections", "ports", "traps", "logs", "traffic", "wazuh", "zabbix", "netbox", "glpi", "tickets", "about", "trail", "dependencies", "mailings", "virtual", "meraki", "trace", "makers"))       # what is about this installation itself


class App:
    """State shared by all requests."""

    def __init__(self, password, data, secure=False):
        self.data, self.folder, self.secure, self.fingerprint = data, os.path.join(data, "files"), secure, ""         # fingerprint: SHA-256 of the own certificate
        self.wizard = Wizard(data)                     # looks at the folder before anything else is made there
        os.environ["XDG_STATE_HOME"] = data            # snapshots of the child processes go here too
        os.makedirs(self.folder, mode=0o700, exist_ok=True)
        os.environ["NETMEDIC_DATA"] = data             # and they read the settings and saved services here
        self.jobs = {}
        self.lock, self.saving = threading.Lock(), threading.Lock()          # who needs both takes saving first
        self.commands = describe_commands()
        self.favorites = self._load_favorites()
        self.access, self.log = Access(data), accesslog.AccessLog(data)
        self.accounts, self.history, self.signin = permissions.Accounts(data), History(data), signin.SignIn(self, password)
        self.monitor, self.baselines = Monitor(data), Baselines(data)
        self.comparing, self.compared = threading.Lock(), (None, 0.0, None)
        self._load_runs()
        self.clean_up()
        makers.use(data)
        self.links, self.look = installed(self.monitor, data, self.log), Look(data)
        self.links.notes = lambda device: self.look.usable() and self.look.db.one("SELECT 1 AS x FROM remark WHERE device = ?", device)
        self.links.ports.told, self.monitor.alerts.letterhead = Recorder(self.look), self.letterhead
        self.depends = Depends(self)
        self.monitor.mind = Outages(self)
        self.links.virtual.app = self
        self.monitor.trail = self.links.trail = self.trail = Trail(self)
        self.mailing = Mailing(self)
        self.terminal = terminal.Terminal(self)
        self.backups = Backups(self)
        self.monitor.chores += [addressplan.Watch(self).tick, voipwatch.Watch(self).tick, self.backups.tick, self.signin.look_again, lambda s, now: self.log.clean(self.access.rules["log_days"], now), self.links.tick, self.depends.tick, self.trail.tick, self.mailing.tick]

    def _load_runs(self):
        for d in self.history.load():
            job = d["id"] not in self.jobs and self._restore(d)
            if job:
                self.jobs[job.id] = job

    def reload(self):
        """Files were replaced by a restore: read them again."""
        self.commands = describe_commands()
        self.favorites = self._load_favorites()
        stored = {d["id"] for d in self.history.load()}
        with self.lock:
            for key in [k for k, j in self.jobs.items() if j.ended and k not in stored]:
                del self.jobs[key]
        self._load_runs()
        self.compared, self.monitor.cleaned = (None, 0.0, None), 0.0
        self.look.shelf.clear()
        self.depends.dirty()
        self.trail.settings = dict(settings.current())
        self.links.reload()
        self.monitor.refresh()

    def _restore(self, d):
        """A run from before the start of this server. One that never ended was interrupted: its result is incomplete."""
        base = {"command": "", "problem": None, "owner": MAIN, "note": "", "values": {}, "ended": None, "code": None, "stopped": False, "timed_out": False, "file": None, "status": results.INCOMPLETE,
                "result": None, "network": None, "host": None, "verdict": None}
        job = Job(dict(base, **{k: v for k, v in d.items() if k in base or k in ("id", "title", "started")}))
        job.events = [] if d.get("has_output") else None
        job.stored = bool(d.get("has_output"))
        if job.status not in results.STATUS or not isinstance(job.result, (dict, type(None))) or not isinstance(job.values, dict):
            return None
        if not job.ended:
            job.ended, job.status, job.verdict = job.started, results.INCOMPLETE, "NetMedic was restarted during this run, so it has no result."
        return job

    def output_of(self, job):
        """The events of a run, from memory or from disk; None if they were not kept."""
        if getattr(job, "stored", False):
            d = self.history.read(job.id)
            return d and d.get("events")
        return job.events

    def finished(self, job):
        with self.saving:                              # somebody may delete it as soon as it has ended: then it must not be written any more
            kept = self.jobs.get(job.id) is job and self.history.finish(job.record(), job.events)
        if kept:
            with self.lock:                            # keep the output of the latest runs in memory, read the others from disk
                mine = sorted((j for j in self.jobs.values() if j.ended and j.process and j.events is not None and not getattr(j, "stored", False)), key=lambda j: -j.started)
                for old in mine[KEEP_JOBS:]:
                    old.stored, old.events = True, []

    def clean_up(self):
        """Apply the settings for how long runs and files are kept."""
        s = settings.current()
        with self.saving, self.lock:
            for j in self.history.too_old(list(self.jobs.values())):
                self.history.delete(j.id)
                self.jobs.pop(j.id, None)
            if s["store_output"] == "none":
                done = sorted((j for j in self.jobs.values() if j.ended), key=lambda j: -j.started)
                for j in done[KEEP_JOBS:]:
                    del self.jobs[j.id]
        if s["file_days"]:
            for f in self.files():
                if f["modified"] < time.time() - s["file_days"] * 86400:
                    try:
                        os.unlink(os.path.join(self.folder, f["name"]))
                    except OSError:
                        pass

    def forget(self, job):
        if not job.ended:
            raise UserError("stop the test first")
        with self.saving, self.lock:
            self.history.delete(job.id)
            self.jobs.pop(job.id, None)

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
        given, values = values, without_secrets(command, values)
        with self.lock:
            new = [f for f in self.favorites if (f["command"], f["values"]) != (command, values)]
            if on:
                if len(new) >= MAX_FAVORITES:
                    raise UserError("there are already %d favorites; remove one first" % MAX_FAVORITES)
                title = command
                if values:
                    argv, _, saved = build_argv(command, {k: v for k, v in given.items() if k in values}, self.folder)
                    title = safe_text(title_of(command, argv, saved, self.folder))
                new.append({"command": command, "values": values, "title": title})
            settings.write_json(os.path.join(self.data, "favorites.json"), new)
            self.favorites = new
            return new

    def login(self, password, address, name="", browser=""):
        """A session token, None if it is refused, or the seconds to wait after too many tries. No name: the main password."""
        return self.signin.login(password, address, name, browser)

    def who(self, token, touch=True):
        return self.signin.who(token, touch)

    def names_needed(self):
        """Does somebody who signs in have to say who they are?"""
        return bool(self.accounts.all or self.access.directory["on"])

    def _launch(self, who, again=None, **job):
        with self.lock:
            running = [j for j in self.jobs.values() if j.ended is None]
            if len(running) >= MAX_JOBS:
                raise UserError("%d commands are already running; stop one first" % MAX_JOBS)
            if not allowed(who, "tools") and sum(j.owner == who["name"] for j in running) >= MAX_PER_USER:
                raise UserError("%d of your tests are already running; stop one first" % MAX_PER_USER)
            new = Job.new(owner=who["name"], network=self.network(), on_end=self.finished, **job)
            new.original = again
            self.jobs[new.id] = new
        self.history.begin(new.record())
        new.follow()
        return new

    def start(self, who, command, values):
        argv, env, saved = build_argv(command, values, self.folder)
        return self._launch(who, ("tool", command, dict(values)), command=command, argv=argv, env=env, saved=saved, folder=self.folder, values=without_secrets(command, values))

    def solve(self, who, request):
        """Start a guided test. Standard users get the restricted form, whatever they send."""
        problem, target, service, minutes, note = (request.get(k) for k in ("problem", "target", "service", "minutes", "note"))
        w = workflows.BY_ID.get(problem) if isinstance(problem, str) else None
        if not w or set(request) - {"problem", "target", "service", "minutes", "note"}:
            raise UserError("unknown test")
        note = note or ""
        if not isinstance(note, str) or len(note) > 1000:
            raise UserError("the description is too long")
        argv, label = ["solve", problem], None
        if service:
            saved = self.services().get(service) if isinstance(service, str) else None
            if not saved:
                raise UserError("that service no longer exists")
            if saved["type"] not in w["types"] and problem != "drops":
                raise UserError("that service does not fit this test")
            argv += ["--service=" + saved["id"]]
            label = saved["name"]
        elif target:
            if not isinstance(target, str) or len(target) > 2000 or re.search(r"[\x00-\x1f\x7f]", target) or not (w["input"] or problem in ("drops", "calls")):
                raise UserError("that is not a valid address")
            target = target.strip()
            if HIDDEN in target:
                raise UserError("The address contained a password or token, which is never stored. Type it again.")
            if target.startswith("-") or " " in target:
                raise UserError("that is not a valid address")
            label = display_target(target)
        elif w["input"]:
            raise UserError("enter an address, or choose a saved service")
        limit = SOLVE_SECONDS
        if w.get("minutes"):
            minutes = settings.current()["duration"] // 60 if minutes is None else minutes
            if isinstance(minutes, bool) or minutes not in w["minutes"]:
                raise UserError("choose %s minutes" % ", ".join(map(str, w["minutes"])))
            argv.append("--minutes=%d" % minutes)
            limit = minutes * 60 + 60
        if target and not service:
            argv += ["--", problem, target]
            del argv[1]
        env = {"NETMEDIC_RESTRICTED": "" if allowed(who, "tools") else "1"}
        values = {k: v for k, v in (("service", service), ("target", display_target(target) if target and not service else None), ("minutes", minutes if w.get("minutes") else None)) if v}
        return self._launch(who, ("solve", dict(request)), command="solve", argv=argv, env=env, saved=None, folder=self.folder, values=values, title=w["title"] + (": " + label if label else ""),
                            problem=problem, note=safe_text(note.strip()), limit=limit)

    def again(self, who, job):
        """Run the same thing once more: with the original values if this server still knows them, else with the stored ones."""
        if job.original:
            kind, *what = job.original
        elif job.problem:
            kind, what = "solve", [dict({k: v for k, v in job.values.items() if k in ("service", "target", "minutes")}, problem=job.problem, note=job.note)]
        else:
            kind, what = "tool", [job.command, job.values]
        if kind == "solve":
            return self.solve(who, what[0])
        if not allowed(who, "tools"):
            raise Reply(403, {"error": "Your account may not do this."})
        return self.start(who, *what)

    def services(self):
        return profiles.load(self.data)

    def letterhead(self):
        """What reports carry of the organization, or None."""
        return branding.letterhead(self.look.db) if self.look.usable() else None

    def names(self):
        """Host names of saved services: hidden from standard users and in their reports."""
        return [workflows.split_target(s["address"])[0] for s in self.services().values()]

    def tidy(self):
        while True:
            time.sleep(5)
            now = time.time()
            for j in list(self.jobs.values()):
                if not j.ended and now - j.started > j.limit:
                    j.stop(timed_out=True)
            if now - getattr(self, "cleaned", 0) > 600:
                self.cleaned = now
                self.clean_up()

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

    def network(self):
        """What the network of this server looks like now: kept with each run, and compared later to see whether a result is still true."""
        o = self.overview()
        return {"gateway": o["gateway"], "gateway_iface": o["gateway_iface"], "dns": o["dns"],
                "links": [{k: l[k] for k in ("name", "up", "addresses")} for l in o["links"] if not l["loopback"] and not l["member"]][:40]}

    def status(self, who):
        """The home page: what is known now, from recent runs. Without a recent test a part is untested; nothing is made up."""
        s, now, net = settings.current(), time.time(), self.network()
        done = sorted((j for j in self.jobs.values() if j.ended and j.result), key=lambda j: -j.ended)
        same = lambda j: j.network and (j.network.get("gateway"), j.network.get("dns")) == (net["gateway"], net["dns"])
        fresh = [j for j in done if now - j.ended < s["fresh_minutes"] * 60 and same(j)]
        mine = lambda j: j.id if allowed(who, "all runs") or j.owner == who["name"] else None
        names, technical = self.names(), allowed(who, "technical details")
        watched = self.monitor.cards(now)

        def card(name, label, find):
            seen = watched.get(name)                       # monitoring, unless somebody has tested this part since
            for j in fresh:
                if seen and seen[2] >= j.ended:
                    break
                got = find(j.result)
                if got:
                    return {"id": name, "label": label, "status": got[0], "value": got[1], "time": j.ended, "run": mine(j)}
            if seen:
                return {"id": name, "label": label, "status": seen[0], "value": seen[1], "time": seen[2], "run": None, "watched": True}
            return {"id": name, "label": label, "status": "untested", "value": None, "time": None, "run": None}

        def stage(name, kinds=None):
            def find(r):
                x = next((x for x in r["stages"] if x["id"] == name and x["status"] != "untested"), None)
                return x and (not kinds or r["kind"] in kinds) and (x["status"], x["summary"])
            return find

        def grade(value, good, bad):
            return "healthy" if value <= good else "attention" if value <= bad else "problem"

        def latency(r):
            m = r["measurements"]
            if m.get("internet_ms") is not None:
                v = m["internet_ms"]
                return "healthy" if v <= s["latency_warn_ms"] else "attention", "%.0f ms to the internet" % v
            if s["offline"] and m.get("gateway_ms") is not None:
                return "healthy" if m["gateway_ms"] <= s["gateway_warn_ms"] else "attention", "%.1f ms to the router" % m["gateway_ms"]

        def loss(r):
            m = r["measurements"]
            v = [m[k] for k in ("internet_loss", "gateway_loss") if m.get(k) is not None]
            return v and (grade(max(v), 0, s["loss_bad_percent"] - 0.001), "%.1f%% lost" % max(v) if max(v) else "Nothing lost")

        def stability(r):
            w = r.get("watched")
            if w and w["targets"]:
                gaps = sum(t["interruptions"] for t in w["targets"])
                failed = sum(t["failed"] for t in w["targets"])
                minutes = "%d s" % w["seconds"] if w["seconds"] < 100 else "%d min" % round(w["seconds"] / 60.0)
                return "problem" if gaps else "attention" if failed else "healthy", "%s in %s" % ("%d interruption%s" % (gaps, "s" if gaps > 1 else "") if gaps else "%d single failures" % failed if failed else "No interruption", minutes)
        whole = ("doctor", "health", "internet", "slow")
        cards = [card("network", "Network Connection", stage("local")), card("internet", "Internet Access", stage("internet")), card("dns", "DNS", stage("dns")), card("gateway", "Gateway", stage("gateway")),
                 card("latency", "Latency", latency), card("loss", "Packet Loss", loss), card("stability", "Connection Stability", stability), card("website", "Website Connectivity", stage("destination", whole))]
        if s["offline"]:
            for c in cards:
                if c["id"] in ("internet", "website") and c["status"] == "untested":
                    c["value"] = "Offline mode"
        server = card("host", "NetMedic server", stage("host", whole))       # no card of its own, but its warnings must not get lost
        server = server if server["status"] in ("attention", "problem") else None
        watch = self.watching(technical)
        known = [c["status"] for c in cards] + ([server["status"]] if server else []) + watch.pop("services", [])
        overall = next((x for x in ("problem", "attention", "healthy") if x in known), "untested")
        scored = next((j for j in fresh if (j.result.get("health") or {}).get("score") is not None), None)
        last = next((j for j in done if j.status in (results.HEALTHY, results.ATTENTION, results.PROBLEM)), None)
        health = scored and (scored.result if technical else reports.public_result(scored.result, names))["health"]
        out = {"now": now, "host": socket.gethostname(), "overall": overall, "overall_text": results.STATUS.get(overall, "Not Tested"), "problems": known.count("problem"), "warnings": known.count("attention"), "cards": cards, "server": server,
               "last": last and {"time": last.ended, "run": mine(last), "status": last.status, "headline": last.result["headline"] if mine(last) else None}, "health": health and dict(health, time=scored.ended, run=mine(scored)),
               "running": [j.summary(technical) for j in self.jobs.values() if not j.ended and mine(j)], "offline": s["offline"], "monitor": watch}
        return out if technical else safe_values(out)

    def watching(self, technical=True):
        """One line about the monitoring for the home page."""
        m = self.monitor
        with m.lock:
            if not m.on:
                return {"on": False, "problem": m.problem if settings.current()["monitor"] else None}
            status, headline, text = m.overall()
            return {"on": True, "status": status, "headline": headline, "text": text, "problem": m.problem, "warnings": early.standing(m.store, technical), "services": [t.state() for t in m.targets.values() if t.kind in ("service", "device") and (t.down or t.slow)]}

    def compare(self, who, key):
        """What changed since a baseline. One comparison at a time, and its result serves everybody who asks within ten seconds."""
        with self.comparing:
            if self.compared[0] != (key,) or time.time() - self.compared[1] > 10:
                self.compared = ((key,), time.time(), self.baselines.changes(key))
                self.compared = (self.compared[0], time.time(), self.compared[2])
            d = self.compared[2]
        if not allowed(who, "technical details"):
            d = dict(d, changes=[{k: v for k, v in c.items() if k != "detail"} for c in d["changes"]], baseline={k: v for k, v in d["baseline"].items() if k != "author"})
        return d

    def about(self, who):
        """What the page needs to know once after signing in."""
        s, here = settings.current(), who.get("here", True)              # here: may this person see this location, or only others?
        return {"name": who["name"], "label": who.get("label", ""), "role": who["role"], "how": who.get("how", ""), "must": who.get("must", ""), "role_text": who.get("role_text") or dict(r[:2] for r in permissions.ROLES)[who["role"]], "can": [k for k in permissions.NEEDS if allowed(who, k)], "here": here, "version": VERSION,
                "host": socket.gethostname() if here else "", "site_name": s["site_name"] if here else "", "setup": self.wizard.state if allowed(who, "setup") else None, "locations": len([k for k in self.monitor.names() if k and (who.get("sites") is None or k in who["sites"])]), "sites": who.get("sites"), "links": [x.name for x in self.links.all() if x.on], "widgets": [x.name for x in self.links.services.values() if x.on and x.set.get("widget")] if here and allowed(who, "technical details") else [], "password_min": self.access.rules["password_min"], **lookroutes.about(self, who), "settings": {k: s[k] for k in ("terminal", "mode", "theme", "timezone", "time_format", "duration", "offline", "website_access", "redact_reports", "score")},
                "workflows": workflows.WORKFLOWS, "services": sorted((profiles.public(x) for x in (self.services().values() if here else ())), key=lambda x: (x["category"].lower(), x["name"].lower())), "statuses": results.STATUS}

    def report(self, who, job, query):
        """(content type, body, file name or None, extra headers) of a report in the wanted form."""
        get = lambda k, d="": query.get(k, [d])[0]
        technical = allowed(who, "technical details")
        kind, form = get("type", "user"), get("format", "json")
        if not job.ended:
            raise UserError("the test is still running")
        if kind == "technician" and not technical:
            raise Reply(403, {"error": "Your account may not do this."})
        if kind not in ("user", "technician") or form not in ("json", "text", "html", "copy"):
            raise UserError("bad request")
        hide = not technical or get("hide", "1" if settings.current()["redact_reports"] else "0") != "0"
        names, run = self.names(), job.record()
        if hide and kind == "user" and run["result"]:
            run["result"] = dict(reports.public_result(run["result"], names), root_cause=None)
        output = self.output_of(job) if get("output") == "1" and technical else None
        report = reports.build(run, kind, hide, bool(output), names, output)
        name = "%s%s" % (report["id"], "-technician" if kind == "technician" else "")
        if form == "copy":
            return "text/plain; charset=utf-8", reports.for_it(run, run["result"], report), None, ()
        if form == "text":
            return "text/plain; charset=utf-8", reports.as_text(report), name + ".txt", ()
        if form == "html":
            brand = self.letterhead()
            return "text/html; charset=utf-8", reports.as_html(report, brand), name + ".html" if get("download") == "1" else None, (("Content-Security-Policy", reports.policy(brand)),)
        return "application/json", json.dumps(report, indent=2, default=str), name + ".json" if get("download") == "1" else None, ()

    def overview(self):
        blocked = None
        try:
            links, addrs, routes = kernel.links(), kernel.addresses(), kernel.routes()
        except kernel.Blocked as e:                        # tests can still be run; only what this server is connected to is not known
            links, addrs, routes, blocked = [], [], [], str(e)
        gateway = next((r for r in sorted(routes, key=lambda r: (r["family"], r["metric"])) if r["dst"] == "default"), None)
        return {"blocked": blocked, "host": socket.gethostname(), "version": VERSION, "time": time.time(), "root": os.geteuid() == 0,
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
    disable_nagle_algorithm = True                         # head and body are two writes; otherwise the second one waits 40 ms for the receipt of the first
    app = None
    reply = Reply

    def log_message(self, fmt, *args):
        pass

    def _log_change(self):
        """Every change that succeeds is in the access log before the visitor hears of it."""
        who, self.actor = self.actor, None
        change = who and self.command in ("POST", "DELETE") and accesslog.change_of(self.command, urlsplit(self.path).path, self.sent)
        if change:
            self.note(who, *change)
        if who and self.command in ("POST", "DELETE") and not self.path.startswith(ONLY_ASKS):
            self.app.trail.safely(self.app.trail.done, who, self.command, urlsplit(self.path).path, change)

    def _head(self, code, kind, length=None, extra=()):
        if self.actor and self.command not in ("GET", "HEAD") and not self.path.startswith(ONLY_ASKS):
            self.app.look.shelf.clear()                    # before somebody hears that a change has worked, nothing from before it is left; also after an error, when a part of it may be stored
        if code < 400:
            self._log_change()
        self.begun = True
        self.send_response(code)
        self.send_header("Content-Type", kind)
        headers = {"X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Content-Security-Policy": CSP, "Cache-Control": "no-store", "X-Frame-Options": "DENY"}
        for k, v in dict(headers, **{k: v for k, v in extra if k != "Set-Cookie"}).items():
            self.send_header(k, v)
        for k, v in extra:
            if k == "Set-Cookie":                          # there can be more than one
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
        if len(body) > 8192 and "gzip" in self.headers.get("Accept-Encoding", ""):          # the map of a large network has megabytes, and most of it repeats
            body, extra = gzip.compress(body, 1), tuple(extra) + (("Content-Encoding", "gzip"), ("Vary", "Accept-Encoding"))
        self._head(code, "application/json", len(body), extra)
        if self.command != "HEAD":
            self.wfile.write(body)

    def visitor(self):
        return signin.client(self.client_address[0], self.headers.get("X-Forwarded-For"), self.app.access.rules["proxies"])

    def over_https(self):
        """Does a trusted proxy say that the visitor came with HTTPS?"""
        return self.headers.get("X-Forwarded-Proto", "").strip().lower() == "https" and bool(self.headers.get("X-Forwarded-For", "").strip()) and signin.trusted(self.client_address[0], self.app.access.rules["proxies"])

    def note(self, who, action, text, detail=""):
        """Write into the access log what somebody has done."""
        self.app.log.add(action, text, who["name"], who.get("how", ""), self.visitor(), detail)

    def _enter(self, result):
        """The answer to somebody who has signed in, or has to wait, or has to take the second step."""
        if isinstance(result, int):
            raise Reply(429, {"error": "Too many attempts. Try again in %d seconds." % result})
        if isinstance(result, dict):
            return self._json(result)
        return self._json({"ok": True}, extra=(("Set-Cookie", self._cookie(result)),))

    def _sso(self, path, query):
        """Send the browser to the provider of single sign-on, or take it back. These are pages, not parts of the interface."""
        app, c, query = self.app, self.app.access.sso, {k: v[0] for k, v in query.items()}
        safe = "; Secure" if app.secure or self.over_https() else ""
        gone = ("Set-Cookie", "netmedic_sso=; HttpOnly; SameSite=Lax; Path=/sso; Max-Age=0" + safe)

        def page(code, title, text, extra=(), more=""):
            body = SSO_PAGE % (more, title, html.escape(text), "/")
            self._head(code, "text/html; charset=utf-8", len(body.encode()), extra)
            self.wfile.write(body.encode())
        if path == sso.START:
            if not c["on"]:
                return page(404, "This did not work", "Single sign-on is not turned on.")
            here = urlsplit(c["address"])
            try:
                if self.headers.get("Host", "").lower() != here.netloc.lower() and not query.get("again"):          # the cookie has to be there when the provider sends the browser back to that address
                    return self._head(302, "text/plain", 0, (("Location", c["address"] + sso.START + "?again=1"),))
                where, kept = sso.begin(c)
            except UserError as e:
                journal.note("sso", "Nobody can sign in with single sign-on: %s" % e)
                return page(502, "This did not work", "The provider for single sign-on cannot be reached. Try again later, or sign in with a password.")
            return self._head(302, "text/plain", 0, (("Location", where), ("Set-Cookie", "netmedic_sso=%s; HttpOnly; SameSite=Lax; Path=/sso; Max-Age=%d%s" % (kept, sso.MINUTES * 60, safe))))
        m = re.search(r"(?:^|;\s*)netmedic_sso=([\w.-]{20,300})", self.headers.get("Cookie", ""))
        try:
            result = app.signin.answer(m and m.group(1), query, self.visitor(), signin.browser_of(self.headers.get("User-Agent")))
        except sso.Refused as e:
            return page(403, "This did not work", e.public or "Try again. If it does not help, your administrator finds the reason in the access log.", (gone,))
        if isinstance(result, int):
            return page(429, "This did not work", "Too many attempts. Try again in %d seconds." % result, (gone,))
        # a page that leads on, not a redirect: the cookie of the session is not sent along on a way that began at another website
        self._head(200, "text/html; charset=utf-8", len(SSO_DONE), (gone, ("Set-Cookie", self._cookie(result))))
        self.wfile.write(SSO_DONE)

    def _glpi(self, query):
        """GLPI has sent the browser of an administrator back, with a code or with a reason. The cookie of the session is not there on this way, so the attempt itself is what counts, see glpi_oauth.py."""
        app, m = self.app, re.search(r"(?:^|;\s*)%s=([\w-]{20,100})" % glpi_oauth.COOKIE, self.headers.get("Cookie", ""))

        def may(token):
            who = app.who(token, False)
            return bool(who and who["here"] and not who.get("must") and allowed(who, "connections"))
        try:
            app.links.services["glpi"].access.finish({k: v[0] for k, v in query.items()}, m and m.group(1), may)
            code, title, text = 200, "NetMedic is connected to GLPI", "It reads your assets now. You can close GLPI."
        except UserError as e:
            code, title, text = 400, "This did not work", str(e)[:1].upper() + str(e)[1:] + "."
        body = (SSO_PAGE % ("", title, html.escape(text), "/#/settings/connections?show=glpi")).encode()
        self._head(code, "text/html; charset=utf-8", len(body), (("Set-Cookie", self.short_cookie(glpi_oauth.COOKIE, "", glpi_oauth.CALLBACK, 0)),))
        self.wfile.write(body)

    def short_cookie(self, name, value, path, seconds):
        """A cookie that comes back when another website sends the browser here, but only to this one address."""
        return "%s=%s; HttpOnly; SameSite=Lax; Path=%s; Max-Age=%d%s" % (name, value, path, seconds, "; Secure" if self.app.secure or self.over_https() else "")

    def session_token(self):
        return self._token()

    def send_json(self, data, extra=()):
        self._json(data, extra=extra)

    def _session_name(self):
        """With HTTPS the cookie has a name of its own: a browser never lets a page without encryption replace a secure cookie, so nobody could sign in over HTTP any more."""
        return ("__Host-netmedic", "; Secure") if self.app.secure or self.over_https() else ("netmedic_session", "")

    def _cookie(self, token, seconds=7 * 86400):
        name, safe = self._session_name()
        return "%s=%s; HttpOnly; SameSite=Strict; Path=/; Max-Age=%d%s" % (name, token, seconds, safe)

    def _token(self):
        m = re.search(r"(?:^|;\s*)%s=([\w-]{20,100})" % self._session_name()[0], self.headers.get("Cookie", ""))
        return m.group(1) if m else ""

    def _body(self, limit):
        length = self.headers.get("Content-Length", "")
        if not length.isdigit():
            raise Reply(411, {"error": "length required"})
        if int(length) > limit:
            raise Reply(413, {"error": "that is too large (limit %d MB)" % (limit >> 20 or 1)})
        return int(length)

    def _request_json(self, limit=65536):
        try:
            data = json.loads(self.rfile.read(self._body(limit)).decode())
            if not isinstance(data, dict):
                raise ValueError
            self.sent = data
            return data
        except ValueError:
            raise Reply(400, {"error": "bad request"})

    def _dispatch(self):
        url, self.actor, self.sent, self.begun = urlsplit(self.path), None, {}, False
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
        except Exception as e:
            self._failed(e)

    def _failed(self, e):
        """Something that nobody expected. The visitor gets an answer in any case, and the reason is noted for the administrator."""
        journal.trouble("browser interface")
        self.close_connection = True                       # the request may not have been read to its end
        if self.begun:
            return
        text = str(e) if isinstance(e, kernel.Blocked) else "the server says \"%s\"" % e.strerror if isinstance(e, OSError) and e.strerror else "an internal error"
        try:
            self._json({"error": "NetMedic could not do this: %s. The page System health shows more to an administrator." % text}, 503 if isinstance(e, kernel.Blocked) else 500)
        except OSError:
            pass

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
        if get and path.startswith("/brand") and lookroutes.public(self, app, path):
            return None
        if get and path == "/healthz":
            return self._json({"ok": True})
        if self.command == "POST" and path == "/api/login":
            r, began = self._request_json(), time.monotonic()
            result = app.login(str(r.get("password", "")), self.visitor(), str(r.get("name") or ""), signin.browser_of(self.headers.get("User-Agent")))
            if result is None:
                time.sleep(max(0.5, 1.5 - (time.monotonic() - began)) if app.access.directory["on"] else 0.5)          # whether there is such a person cannot be told from the time it takes
                raise Reply(401, {"error": "Wrong name or password" if app.names_needed() else "Wrong password"})
            return self._enter(result)
        if self.command == "GET" and path in (sso.START, sso.ANSWER):
            return self._sso(path, query)
        if self.command == "GET" and path == glpi_oauth.CALLBACK:
            return self._glpi(query)
        if self.command == "POST" and path == "/api/login/second":
            r = self._request_json()
            result = app.signin.second(r.get("ticket"), r.get("code"), self.visitor(), signin.browser_of(self.headers.get("User-Agent")))
            if result is None:
                time.sleep(0.5)
                raise Reply(401, {"error": "That number is not right. Wait for the next one, or use a recovery code."})
            if result is False:
                raise Reply(401, {"error": "That took too long, or there were too many wrong numbers. Begin again.", "again": True})
            return self._enter(result)
        if self.command == "POST" and path == "/api/sites/report":
            return endpoints.site_report(self, app)        # another NetMedic: its signature is checked there
        if path.startswith("/api/wall/"):
            return wallboards.screen(self, app, path)      # a screen: it has a cookie of its own, which opens nothing else
        who = app.who(self._token(), touch=not path.startswith("/api/terminal"))
        if get and path == "/api/public/status":
            return lookroutes.status(self, app, who)       # the status page, if an administrator has opened it
        if get and path == "/api/session":                 # the only thing told to strangers: is a name needed to sign in?
            return self._json(app.about(who) if who else {"accounts": app.names_needed(), "sso": sso.button(app.access.sso) if app.access.sso["on"] else "", **lookroutes.about(app, None)})
        if not who:
            raise Reply(401, {"error": "Please sign in"})
        self.actor = who
        if who.get("must") and path not in ("/api/logout", "/api/me/password") and not (who["must"] == "second" and path.startswith("/api/me/second")):
            raise Reply(403, {"error": "Choose a new password first." if who["must"] == "password" else "Set up the second step for signing in first.", "must": who["must"]})
        if not who["here"] and path.startswith(HERE):
            raise Reply(403, {"error": "Your account is limited to other locations."})

        def need(what):
            if not allowed(who, what):
                raise Reply(403, {"error": "Your account may not do this."})
        post = self.command == "POST"
        if post and path == "/api/terminal":
            payload = self._request_json()
            self.sent = {}                                 # what somebody types into a terminal is not for the access log
            return self._json(app.terminal.handle(self, who, payload))
        if self.command == "GET" and path == "/api/terminal/stream":
            place = app.terminal.attach(self, who, query)
            self._head(200, "text/event-stream", extra=(("X-Accel-Buffering", "no"),))
            return app.terminal.stream(self, who, *place)
        if post and path == "/api/logout":
            self._request_json()
            app.signin.logout(self._token())
            app.log.add("signout", "Signed out", who["name"], who["how"], self.visitor())
            return self._json({"ok": True}, extra=(("Set-Cookie", self._cookie("", 0)),))
        if get and path == "/api/status":
            return self._json(app.status(who))
        if get and path == "/api/help":
            return self._json(guide.describe_help(allowed(who, "tools")))
        technical, everything = allowed(who, "technical details"), allowed(who, "all runs")
        if post and path == "/api/solve":
            return self._json(app.solve(who, self._request_json()).summary(technical), 201)
        if get and path == "/api/jobs":
            return self._json([j.summary(technical) for j in sorted(app.jobs.values(), key=lambda j: -j.started) if everything or j.owner == who["name"]])
        m = re.match(r"^/api/jobs/([0-9a-f]{16})(/events|/stop|/again|/report|/result|/note)?$", path)
        if m:
            job = app.jobs.get(m.group(1))
            if not job or not everything and job.owner != who["name"]:
                raise Reply(404, {"error": "That run is no longer available"})
            if get and m.group(2) == "/events":
                return self._stream(job, query, who)
            if get and m.group(2) == "/result":
                r = job.result if technical else reports.public_result(job.result, app.names())
                return self._json({"run": job.summary(technical), "result": r, "network": job.network if technical else None})
            if get and m.group(2) == "/report":
                kind, body, name, extra = app.report(who, job, query)
                body = body.encode()
                self._head(200, kind, len(body), extra + ((("Content-Disposition", 'attachment; filename="%s"' % name),) if name else ()))
                return self.wfile.write(body) if self.command != "HEAD" else None
            if post and m.group(2) == "/stop":
                self._request_json()
                job.stop()
                return self._json({"ok": True})
            if post and m.group(2) == "/again":
                self._request_json()
                return self._json(app.again(who, job).summary(technical), 201)
            if post and m.group(2) == "/note":
                note = self._request_json().get("note")
                if not isinstance(note, str) or len(note) > 1000:
                    raise UserError("the description is too long")
                job.note = safe_text(note.strip())
                if job.ended:
                    app.history.change(job.id, note=job.note)
                return self._json(job.summary(technical))
            if self.command == "DELETE" and not m.group(2):
                app.forget(job)
                return self._json({"ok": True})
            if get and not m.group(2):
                return self._json(job.summary(technical))
        if path.startswith(("/api/commands", "/api/overview", "/api/jobs")):
            need("tools")
        if path == "/api/favorites":
            need("favorites")
        if path.startswith("/api/files"):
            need("files")
        if get and path == "/api/commands":
            return self._json(app.commands)
        if get and path == "/api/favorites":
            return self._json(app.favorites)
        if post and path == "/api/favorites":
            r = self._request_json()
            return self._json(app.star(r.get("command"), r.get("values", {}), r.get("on")))
        if get and path == "/api/overview":
            return self._json(app.overview())
        if post and path == "/api/jobs":
            r = self._request_json()
            return self._json(app.start(who, r.get("command"), r.get("values", {})).summary(), 201)
        if get and path == "/api/monitor":
            return self._json(app.monitor.view(self._period(query), technical))
        if get and path == "/api/monitor/series":
            return self._json(app.monitor.series(query.get("target", [""])[0], self._period(query)))
        m = re.match(r"^/api/monitor/reports(?:/([\w-]{1,40}))?$", path)
        if get and m:
            return self._health_report(m.group(1), query, technical)
        if get and path == "/api/baselines":
            return self._json([b if technical else {k: v for k, v in b.items() if k != "author"} for b in app.baselines.list()])
        if get and path == "/api/changes":
            return self._json(app.compare(who, query.get("baseline", [None])[0]))
        if post and path == "/api/baselines":
            need("baselines")
            r = self._request_json()
            b, found = app.baselines.save(r.get("name", ""), who["name"], r.get("anyway") is True)
            if not b:
                raise Reply(409, {"error": "The network does not look healthy right now: %s." % "; ".join(found), "problems": found})
            app.compared = (None, 0.0, None)
            return self._json({k: b[k] for k in ("id", "name", "created", "healthy", "problems")}, 201)
        m = re.match(r"^/api/baselines/([0-9a-f]{12})$", path)
        if m and self.command == "DELETE":
            need("baselines")
            app.baselines.delete(m.group(1))
            return self._json({"ok": True})
        if path == "/api/monitor" and self.command == "DELETE":
            need("monitoring")
            app.monitor.forget()
            return self._json({"ok": True})
        if path.startswith("/api/alerts"):
            need("alerts")
            return self._alerts(path, get, post)
        if path.startswith(("/api/settings", "/api/services", "/api/accounts", "/api/history")):
            need(path.split("/")[2])
            return self._administer(path, get, post)
        if get and path == "/api/files":
            return self._json({"files": app.files(), "snapshots": app.snapshots()})
        m = re.match(r"^/api/files/([^/]+)$", path)
        if m:
            name = unquote(m.group(1))
            if not FILE_NAME.match(name):
                raise Reply(400, {"error": "File names may only contain letters, digits, dot, dash and underscore"})
            return self._file(name)
        answer = endpoints.route(self, app, who, path, query)
        if answer is endpoints.MISSING:
            raise Reply(404, {"error": "not found"})
        return self._json(answer) if answer is not None else None

    def _period(self, query):
        period = query.get("period", ["24h"])[0]
        if period not in PERIODS:
            raise UserError("unknown period")
        return period

    def _health_report(self, key, query, technical):
        """The list of weekly and monthly reports, or one of them as JSON, text or a page."""
        store, now, form = self.app.monitor.store, time.time(), query.get("format", ["json"])[0]
        if not store:
            raise UserError(self.app.monitor.problem or "there is no monitoring history")
        if not key:
            return self._json(summaries.listing(store, now))
        self.send_report(summaries.render(summaries.load(store, key, now), technical), form, query.get("download") == ["1"])

    def send_file(self, name, kind, body):
        """Something made for a download."""
        self._head(200, kind, len(body), (("Content-Disposition", 'attachment; filename="%s"' % name),))
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_path(self, path):
        """A file from the disk, as a download."""
        with open(path, "rb") as f:
            self._head(200, "application/octet-stream", os.fstat(f.fileno()).st_size, (("Content-Disposition", 'attachment; filename="%s"' % os.path.basename(path)),))
            if self.command != "HEAD":
                shutil.copyfileobj(f, self.wfile)

    def send_report(self, r, form, download):
        """A report as JSON, text, table or a page with the letterhead of the organization."""
        brand = self.app.letterhead() if form == "html" else None
        kind, body, name = {"json": ("application/json", lambda: json.dumps(r, default=str), ".json"), "text": ("text/plain; charset=utf-8", lambda: reports.as_text(r), ".txt"),
                            "csv": ("text/csv; charset=utf-8", lambda: reports.as_csv(r), ".csv"), "html": ("text/html; charset=utf-8", lambda: reports.as_html(r, brand), ".html")}.get(form) or (None, None, None)
        if not kind or form == "csv" and not r.get("values"):
            raise UserError("bad request")
        data = body().encode()
        extra = (("Content-Security-Policy", reports.policy(brand)),) if form == "html" else ()
        self._head(200, kind, len(data), extra + ((("Content-Disposition", 'attachment; filename="%s%s"' % (r["id"], name)),) if download else ()))
        if self.command != "HEAD":
            self.wfile.write(data)

    def _alerts(self, path, get, post):
        """Channels and maintenance windows. The caller has checked the role."""
        alerts, m = self.app.monitor.alerts, re.match(r"^/api/alerts/windows/([0-9a-f]{12})$", path)
        if post and path == "/api/alerts":
            alerts.save(self._request_json())
        elif post and path == "/api/alerts/test":
            alerts.test(self._request_json().get("channel"))
            return self._json({"ok": True})
        elif post and path == "/api/alerts/windows":
            alerts.save_window(self._request_json())
        elif self.command == "DELETE" and m:
            alerts.delete_window(m.group(1))
        elif not (get and path == "/api/alerts"):
            raise Reply(404, {"error": "not found"})
        return self._json(alerts.describe(time.time()))

    def _administer(self, path, get, post):
        """Settings, saved services, accounts and stored runs. The caller has checked the role."""
        app, m = self.app, re.match(r"^/api/(services|accounts)/([^/]+)$", path)
        if path == "/api/settings":
            if get:
                return self._json(dict(settings.describe(), values=settings.current()))
            if post:
                values = settings.save(os.path.join(app.data, "settings.json"), self._request_json())
                app.commands = describe_commands()         # the defaults of the tools follow the settings
                app.clean_up()
                app.monitor.cleaned = 0.0
                app.monitor.refresh()
                return self._json({"values": values})
        if path == "/api/services":
            if get:
                return self._json(dict(profiles.describe(), services=list(app.services().values())))
            if post:
                saved = profiles.save(app.data, self._request_json())
                app.monitor.refresh()
                return self._json(saved)
        if path == "/api/accounts":
            if get:
                return self._json({"accounts": app.accounts.list(), "damaged": app.accounts.damaged, "roles": app.access.describe_roles()})
            if post:
                r = self._request_json()
                more = {k: r[k] for k in ("sites", "until", "blocked", "change") if k in r}
                app.accounts.save(r.get("name"), r.get("role"), r.get("password"), more if more else None, app.access.known, app.access.rules["password_min"])
                if r.get("second") is False:               # the phone is gone: from now on the password is enough, or the app has to be connected again
                    app.accounts.set_second(r["name"])
                app.signin.end_all(r["name"])              # a new role or password: sign in again
                return self._json({"accounts": app.accounts.list()})
        if self.command == "DELETE" and m:
            name = unquote(m.group(2))
            if m.group(1) == "services":
                profiles.delete(app.data, name)
                app.monitor.refresh()
            else:
                app.accounts.delete(name)
                if app.terminal.store:
                    app.terminal.store.forget_person(name)
                if app.look.usable():
                    boards.gone(app.look.db, name)
                app.signin.end_all(name)
            return self._json({"ok": True})
        if self.command == "DELETE" and path == "/api/history":
            done = [j for j in list(app.jobs.values()) if j.ended]
            for j in done:
                app.forget(j)
            return self._json({"deleted": len(done)})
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

    def _stream(self, job, query, who):
        """Server-sent events: everything so far, then live output until the command ends."""
        technical, names = allowed(who, "technical details"), self.app.names()
        start = self.headers.get("Last-Event-ID") or query.get("from", ["0"])[0]
        n = int(start) if start.isdigit() else 0
        events = self.app.output_of(job) if job.ended else job.events
        if events is None:                                 # only the result was kept
            events = ([{"t": "result", "data": job.result}] if job.result else []) + [{"t": "done", "code": job.code, "stopped": job.stopped, "timed_out": job.timed_out, "file": job.file, "status": job.status,
                                                                                       "status_text": results.STATUS[job.status], "no_output": True}]
        self._head(200, "text/event-stream", extra=(("X-Accel-Buffering", "no"),))
        while True:
            with job.changed:
                if len(events) <= n and not job.ended:
                    job.changed.wait(15)
                batch = events[n:n + 500]
            if not batch and job.ended and n >= len(events):
                return
            if not batch:
                self.wfile.write(b": still running\n\n")
            if not self.app.who(self._token(), touch=False):            # signed out, or the account was removed
                return
            for e in batch:
                n += 1
                if not technical:                          # plain progress and the plain result; commands and output stay here
                    if e["t"] not in ("plan", "step", "progress", "sample", "result", "done"):
                        continue
                    if e["t"] == "result":
                        e = {"t": "result", "data": reports.public_result(e["data"], names)}
                    elif e["t"] == "done":
                        e = {k: v for k, v in e.items() if k not in ("code", "file")}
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

    leaving = False

    def service_actions(self):                   # serve_forever asks here after every request, and several times a second
        if self.leaving:
            raise KeyboardInterrupt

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
        if cert:
            with open(cert, encoding="ascii", errors="replace") as f:
                first = re.search(r"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----", f.read(), re.S)
            Handler.app.fingerprint = hashlib.sha256(ssl.PEM_cert_to_DER_cert(first.group())).hexdigest() if first else ""
    except OSError as e:
        raise UserError("cannot start: %s" % e)
    try:
        server = Server((bind, int(port)), Handler, context)
    except OSError as e:
        raise UserError("cannot listen on %s port %s: %s" % (bind, port, e.strerror))
    threading.Thread(target=Handler.app.tidy, daemon=True).start()
    Handler.app.monitor.start()
    shown = socket.gethostname() if bind in ("0.0.0.0", "::") else bind
    ui.head("netmedic %s web interface" % VERSION)
    ui.line("  http%s://%s:%s/" % ("s" if context else "", "[%s]" % shown if ":" in shown else shown, port))
    if new:
        ui.line("  password: %s   (made up now, stored in %s)" % (password, os.path.join(data, "password")))
    if not context and bind not in ("127.0.0.1", "::1", "localhost"):
        ui.item("warn", "plain HTTP: use it on a trusted network, or add --cert and --key, or put an HTTPS proxy in front")

    def leave(*_):
        """Only a note: an exception from here can get lost if the server is just taking a request, and then it would never end."""
        if server.leaving:                       # asked a second time
            raise KeyboardInterrupt
        server.leaving = True
    for s in (signal.SIGTERM, signal.SIGINT):
        if signal.getsignal(s) != signal.SIG_IGN:
            signal.signal(s, leave)
    try:
        server.serve_forever(0.2)
    except KeyboardInterrupt:
        pass
    Handler.app.terminal.stop()
    Handler.app.monitor.stop()
    Handler.app.links.stop()
    for j in Handler.app.jobs.values():
        if not j.ended and j.process:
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
