"""Over time: monitor (catch intermittent faults), snapshot/diff (what changed?), report (for a ticket)."""
import csv
import hashlib
import io
import ipaddress
import json
import os
import re
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

from . import dns, kernel, probe
from .cmd_app import http_error, http_fetch
from .cmd_transport import SYSCTLS, firewall_state
from .core import VERSION, UserError, dump_json, human_time, read_file, ui


# --- monitor ------------------------------------------------------------------------------

def lookup_soon(host, limit=2.0):
    """probe.lookup, but give up early: the system may take 10 s or more over dead DNS servers, and one
    waiting target would hold up the whole round and hide a short outage of all the others."""
    result = {}

    def find():
        try:
            result["ip"] = probe.lookup(host)
        except (OSError, UserError) as e:
            result["error"] = e
    t = threading.Thread(target=find, daemon=True)
    t.start()
    t.join(limit)
    if "ip" in result:
        return result["ip"]
    raise result.get("error") or UserError("cannot resolve %s: no answer from DNS" % host)


def parse_check(text):
    """A monitor target -> (label, function returning (ok, ms, detail))."""
    if text.startswith(("http://", "https://")):
        def web():
            lookup_soon(urlsplit(text).hostname or "")
            t = http_fetch(text, 5.0)
            return t["status"] < 400, t["total_ms"], "HTTP %d" % t["status"]
        return web
    if text.startswith("dns:"):
        name, _, server = text[4:].partition("@")

        def lookup():
            servers = [server] if server else [s for s, _ in dns.resolvers()][:1]
            if not servers:
                return False, None, "no nameserver configured"
            r = dns.query(servers[0], name, "A", 2.0, tries=1)
            return r["status"] == "NOERROR" and bool(r["answers"]), r["ms"], r["status"]
        return lookup
    host, port = probe.parse_target(text)

    def reach():
        ip = lookup_soon(host)
        if port:
            r = probe.tcp_check(ip, port, 2.0)
            return r["state"] == "open", r["ms"], r["state"]
        st = probe.ping(ip, 1, timeout=1.5)
        return bool(st.received), st.avg, "; ".join(st.errors) or ("ok" if st.received else "timed out")
    return reach


def cmd_monitor(args):
    targets = args.targets
    if not targets:
        gw = next((r["gateway"] for r in kernel.routes() if r["dst"] == "default" and r["gateway"]), None)
        targets = ([gw] if gw else []) + ["1.1.1.1", "dns:www.google.com"]
    checks = {t: parse_check(t) for t in targets}
    state = {t: {"up": None, "since": None, "ok": 0, "bad": 0, "ms": [], "outages": [], "misses": 0} for t in targets}
    f = writer = None
    if args.log:
        try:
            f = open(args.log, "a", newline="", encoding="utf-8")
        except OSError as e:
            raise UserError("cannot write %s: %s" % (args.log, e.strerror))
        writer = csv.writer(f)
        if f.tell() == 0:
            writer.writerow(["time", "target", "ok", "ms", "detail"])
    ui.head("Monitoring %s every %g s; Ctrl-C for the summary" % (", ".join(targets), args.interval))
    start = time.time()

    def one(t):
        try:
            return checks[t]()
        except (OSError, UserError, dns.DnsError) as e:
            return False, None, http_error(e) if isinstance(e, OSError) else str(e)

    try:
        with ThreadPoolExecutor(min(32, len(targets))) as pool:
            while not args.time or time.time() - start < args.time:
                t0 = time.time()
                stamp = time.strftime("%Y-%m-%d %H:%M:%S")
                for t, (ok, took, detail) in zip(targets, pool.map(one, targets)):
                    s = state[t]
                    s["ok" if ok else "bad"] += 1
                    if ok and took is not None:
                        s["ms"].append(took)
                    if writer:
                        writer.writerow([stamp, t, int(ok), "%.2f" % took if took else "", detail])
                    if ok:
                        if s["up"] is False:
                            gone = t0 - s["since"]
                            s["outages"][-1]["seconds"] = round(gone, 1)
                            ui.item("ok", "%s  %s is back after %s" % (stamp, t, human_time(gone)))
                        elif s["up"] is None:
                            ui.item("ok", "%s  %s is up%s" % (stamp, t, " (%.1f ms)" % took if took else ""))
                        s["up"], s["misses"] = True, 0
                    else:
                        s["misses"] += 1
                        if s["misses"] == 1:
                            s["first_miss"] = t0
                        if s["misses"] >= args.fail_after and s["up"] is not False:
                            s["up"], s["since"] = False, s["first_miss"]
                            s["outages"].append({"start": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(s["since"])),
                                                 "detail": detail, "seconds": None})
                            ui.item("bad", "%s  %s is DOWN: %s" % (stamp, t, detail))
                if f:
                    f.flush()
                time.sleep(max(0, args.interval - (time.time() - t0)))
    except KeyboardInterrupt:
        pass
    finally:
        if f:
            f.close()
    ui.head("Summary of %s" % human_time(time.time() - start))
    rows, data = [], []
    for t in targets:
        s = state[t]
        n = s["ok"] + s["bad"]
        for o in s["outages"]:
            if o["seconds"] is None:
                o["seconds"], o["ongoing"] = round(time.time() - s["since"], 1), True
        ordered = sorted(s["ms"])
        d = {"target": t, "checks": n, "availability_percent": round(100.0 * s["ok"] / n, 3) if n else None,
             "outages": s["outages"], "avg_ms": sum(ordered) / len(ordered) if ordered else None,
             "p95_ms": ordered[int(len(ordered) * 0.95)] if ordered else None, "max_ms": ordered[-1] if ordered else None}
        data.append(d)
        rows.append([t, n, ("%.2f%%" % (d["availability_percent"] or 0), "ok" if not s["bad"] else "bad"), len(s["outages"]),
                     human_time(sum(o["seconds"] for o in s["outages"])),
                     *["%.1f ms" % d[k] if d[k] is not None else None for k in ("avg_ms", "p95_ms", "max_ms")]])
    ui.table(["TARGET", "CHECKS", "UP", "OUTAGES", "DOWN FOR", "AVG", "P95", "MAX"], rows)
    blame = blame_outage(data)
    if blame:
        ui.item("info", blame)
    return {"targets": data, "note": blame}, int(any(d["outages"] for d in data))


def blame_outage(data):
    """If the targets were listed near to far, say which segment the outages belong to."""
    down = [d for d in data if d["outages"]]
    if not down or len(data) < 2:
        return None
    if len(down) == len(data):
        return "every target failed at some point: suspect this host or its local network"
    if not data[0]["outages"]:
        return "%s never failed, so the fault lies beyond it" % data[0]["target"]
    return None


# --- snapshot and diff -----------------------------------------------------------------------

def state_dir():
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return os.path.join(base, "netmedic")


def take_snapshot():
    """Configuration and state that should not change by itself. Counters are left out on purpose."""
    links = {}
    for l in kernel.links():
        nic = kernel.nic_details(l["name"])
        links[l["name"]] = {"up": l["admin_up"], "carrier": l["carrier"], "mtu": l["mtu"], "mac": l["mac"],
                            "speed": nic["speed"], "duplex": nic["duplex"], "member of": l["master"]}
    addrs = {"%s %s/%d" % (a["iface"], a["address"], a["prefix"]): "present" for a in kernel.addresses() if a["scope"] != "link"}
    routes = {}
    for r in kernel.routes(all_tables=True):
        key = "%s metric %d table %s" % (r["dst"], r["metric"], kernel.TABLES.get(r["table"], r["table"]))
        routes.setdefault(key, []).append("%s via %s dev %s" % (r["type"], r["gateway"], r["iface"]))
    routes = {k: "; ".join(sorted(v)) for k, v in routes.items()}
    gateways = {r["gateway"] for r in kernel.routes() if r["gateway"]}
    listening = {}
    owners = kernel.socket_owners()
    for s in kernel.tcp_sockets() + kernel.udp_sockets():
        if s["state"] in ("LISTEN", "UNCONN") and s["lport"] < 32768:
            listening["%s %s port %d" % (s["proto"], s["local"], s["lport"])] = re.sub(r"\[\d+\]$", "", owners.get(s["inode"]) or "listening")
    fw = {}
    for name, b in firewall_state()["backends"].items():
        text = re.sub(r"\[\d+:\d+\]|packets \d+ bytes \d+|^#.*$", "", b["text"], flags=re.M)
        fw[name] = hashlib.sha256(text.encode()).hexdigest()[:16]
    return {"version": 1, "taken": time.strftime("%Y-%m-%d %H:%M:%S"), "host": socket.gethostname(), "root": os.geteuid() == 0,
            "interface": links, "address": addrs, "route": routes,
            "rule": {"%s from %s to %s fwmark %s" % (r["priority"], r["from"], r["to"], r["fwmark"]): "table " + r["table"] for r in kernel.rules()},
            "gateway MAC": {n["ip"]: n["mac"] for n in kernel.neighbours() if n["ip"] in gateways and n["mac"]},
            "nameserver": {ip: where for ip, where in dns.resolvers()}, "search domain": {d: "present" for d in dns.search_domains()},
            "listening": listening, "sysctl": {k: re.sub(r"\s+", " ", v) for k, v in ((k, kernel.sysctl(k)) for k in SYSCTLS) if v},
            "hosts file": {l: "present" for l in (read_file("/etc/hosts", "") or "").splitlines() if l.strip() and not l.startswith("#")},
            "firewall": fw}


def cmd_snapshot(args):
    snap = take_snapshot()
    path = args.file or os.path.join(state_dir(), args.name + ".json")
    if not args.file and not re.match(r"^[\w.-]+$", args.name):
        raise UserError("snapshot names may only contain letters, digits, dot, dash and underscore")
    try:
        if not args.file:
            os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(dump_json(snap))
    except OSError as e:
        raise UserError("cannot write %s: %s" % (path, e.strerror))
    ui.item("ok", "saved to %s" % path, "Later, see what changed with: netmedic diff%s" % (" " + (args.file or args.name) if args.file or args.name != "baseline" else ""))
    return {"file": path, "snapshot": snap}, 0


def load_snapshot(name):
    path = name if os.path.exists(name) else os.path.join(state_dir(), name + ".json")
    try:
        with open(path, encoding="utf-8") as f:
            snap = json.load(f)
        if snap["version"] != 1:
            raise KeyError
        return snap
    except FileNotFoundError:
        raise UserError("no snapshot %r; make one while the network works: netmedic snapshot" % name)
    except (OSError, ValueError, KeyError, TypeError):
        raise UserError("%s is not a netmedic snapshot" % path)


def compare(old, new):
    out = []
    skip = {"version", "taken", "host", "root"}
    if old.get("root") != new.get("root"):
        skip |= {"firewall", "listening"}      # an unprivileged view of these is not comparable
    for section in old:
        if section in skip:
            continue
        a, b = old[section], new.get(section, {})
        for key in list(a) + [k for k in b if k not in a]:
            if a.get(key) == b.get(key):
                continue
            if key not in b or key not in a:
                out.append({"what": section, "item": key, "change": "added" if key not in a else "removed",
                            "old": a.get(key), "new": b.get(key)})
            elif isinstance(a[key], dict):
                for k in a[key]:
                    if a[key][k] != b[key].get(k):
                        out.append({"what": section, "item": "%s %s" % (key, k), "change": "changed", "old": a[key][k], "new": b[key].get(k)})
            else:
                out.append({"what": section, "item": key, "change": "changed", "old": a[key], "new": b[key]})
    return out


def cmd_diff(args):
    old = load_snapshot(args.old)
    new = load_snapshot(args.new) if args.new else take_snapshot()
    changes = compare(old, new)
    ui.head("Changes since %s" % old["taken"] + (", up to %s" % new["taken"] if args.new else ""))
    if old["host"] != new["host"]:
        ui.item("warn", "these are two different hosts: %s and %s" % (old["host"], new["host"]))
    if old.get("root") != new.get("root"):
        ui.item("info", "one side was taken without root, so firewall and listening ports are not compared")
    for c in changes:
        if c["change"] == "changed":
            text = "%s %s: %s -> %s" % (c["what"], c["item"], c["old"], c["new"])
        else:
            value = c["new"] if c["change"] == "added" else c["old"]
            text = "%s %s: %s%s" % (c["what"], c["change"], c["item"], " (%s)" % value if isinstance(value, str) and value != "present" else "")
        ui.item({"added": "info", "removed": "bad", "changed": "warn"}[c["change"]], text)
    if not changes:
        ui.item("ok", "nothing changed")
    return changes, int(bool(changes))


# --- report -----------------------------------------------------------------------------------

SECTIONS = [["doctor"], ["links"], ["route", "-a"], ["neigh"], ["sockets"], ["tcp", "-t", "1"], ["firewall", "-r"], ["trace", "1.1.1.1"]]
SECRETS = re.compile(r"(?i)((?:password|passwd|secret|token|private[-_ ]?key|community|psk)\s*[=: ]\s*)\S+")


class Redactor:
    """Replace identifying values by stable placeholders, so a report can go to an outsider."""

    def __init__(self):
        self.seen = {}

    def _name(self, kind, value):
        return self.seen.setdefault((kind, value), "%s-%d" % (kind, sum(k[0] == kind for k in self.seen) + 1))

    def __call__(self, text):
        host = socket.gethostname()

        def ip(m):
            try:
                a = ipaddress.ip_address(m.group())
            except ValueError:
                return m.group()
            if not a.is_global or str(a) in ("1.1.1.1", "8.8.8.8", "2606:4700:4700::1111"):
                return m.group()
            return self._name("PUBLIC-IP", str(a))
        text = re.sub(r"\b(?:[0-9a-f]{2}:){5}[0-9a-f]{2}\b", lambda m: m.group() if m.group() in (
            "00:00:00:00:00:00", "ff:ff:ff:ff:ff:ff") else self._name("MAC", m.group()), text)
        text = re.sub(r"(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?![\w-]|\.\d)", ip, text)
        text = re.sub(r"(?<![\w:])(?:[0-9a-f]{0,4}:){2,7}[0-9a-f]{0,4}(?![\w:])", ip, text)
        for name in {host, host.split(".")[0]}:
            if len(name) > 2 and name != "localhost":
                text = re.sub(r"\b%s\b" % re.escape(name), "HOSTNAME", text)
        return SECRETS.sub(r"\1[removed]", text)


def cmd_report(args):
    from .cli import run_command
    path = args.output or "netmedic-%s.txt" % time.strftime("%Y%m%d-%H%M%S")
    redact = Redactor() if args.redact else (lambda t: t)
    out = io.StringIO()
    out.write("netmedic %s report\nhost: %s\nkernel: %s\ntime: %s\nroot: %s\n" % (
        VERSION, socket.gethostname(), os.uname().release, time.strftime("%Y-%m-%d %H:%M:%S %Z"), os.geteuid() == 0))
    ui.head("Collecting a report")
    sections = [s + (["--offline"] if args.offline and s[0] == "doctor" else []) for s in SECTIONS if not (args.offline and s[0] == "trace")]
    if args.redact:            # reverse DNS names often spell out the public IP address
        sections = [s + ["-n"] if s[0] == "trace" else s for s in sections]
    if args.target:
        sections.insert(1, ["check", args.target])
    done = []
    for argv in sections:
        ui.line("  " + " ".join(argv), "dim")
        text, code = run_command(argv)
        out.write("\n\n%s\n$ netmedic %s   (exit %d)\n%s\n%s" % ("=" * 78, " ".join(argv), code, "=" * 78, text))
        done.append({"command": argv, "exit": code})
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(redact(out.getvalue()))
    except OSError as e:
        raise UserError("cannot write %s: %s" % (path, e.strerror))
    ui.item("ok", "saved to %s" % path, "Public IPs, MAC addresses and the hostname were replaced; read it once before you share it." if args.redact
            else "It contains your addresses and firewall rules. For outsiders, use --redact.")
    return {"file": path, "sections": done}, 0


def register(add):
    p = add("monitor", "Over time", "watch targets for hours, log outages, and catch intermittent faults", cmd_monitor)
    p.add_argument("targets", nargs="*", help="host, host:port, http(s)://..., dns:NAME[@SERVER]; list them near to far")
    p.add_argument("-t", "--interval", type=float, default=2.0)
    p.add_argument("--time", type=float, help="stop after this many seconds")
    p.add_argument("--fail-after", type=int, default=2, metavar="N", help="misses in a row that count as an outage (default 2)")
    p.add_argument("-l", "--log", metavar="FILE", help="append every result to this CSV file")
    p = add("snapshot", "Over time", "save the network configuration while it works", cmd_snapshot)
    p.add_argument("name", nargs="?", default="baseline")
    p.add_argument("-f", "--file", help="write to this path instead")
    p = add("diff", "Over time", "what changed since the snapshot?", cmd_diff)
    p.add_argument("old", nargs="?", default="baseline")
    p.add_argument("new", nargs="?", help="a second snapshot (default: the network right now)")
    p = add("report", "Over time", "collect everything into one file for a ticket", cmd_report)
    p.add_argument("target", nargs="?", help="also run `check` on this target")
    p.add_argument("-o", "--output")
    p.add_argument("--redact", action="store_true", help="hide public IPs, MACs and the hostname")
    p.add_argument("--offline", action="store_true", help="contact nothing on the internet")
