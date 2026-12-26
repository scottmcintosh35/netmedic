"""Guided troubleshooting: one test per problem, built from the same tests that the other commands use.

`netmedic solve PROBLEM` runs one in a terminal. The browser starts the same command and shows its steps, progress and result.
With NETMEDIC_RESTRICTED=1 (set by the server for standard users) only approved destinations, saved services and,
if the administrator allows it, public websites can be tested.
"""
import ipaddress
import os
import time
from concurrent.futures import ThreadPoolExecutor

from . import cmd_history, dns, kernel, probe, profiles, results, settings
from .cmd_app import http_error, http_fetch
from .core import CannotTest, UserError, human_time, ui
from .diagnose import PARTS, check_steps, check_target, conclude, doctor, doctor_steps, only_approved, refuse_nothing, split_target
from .privacy import display_target

# input: None, or what the page has to ask for. types: the saved services that fit.
WORKFLOWS = [
    {"id": "internet", "title": "My internet is not working", "icon": "globe-off", "short": "Finds out where the connection to the internet stops.", "input": None, "types": []},
    {"id": "slow", "title": "My internet is slow", "icon": "gauge", "short": "Measures delay, lost data, name lookup and stability.", "input": None, "types": []},
    {"id": "website", "title": "I cannot access a website", "icon": "browser", "short": "Tests one website from its name to its page.", "types": ["website"],
     "input": {"label": "Address of the website", "placeholder": "www.example.com", "help": "Copy it from the address bar of your browser. Passwords and tokens in it are not stored."}},
    {"id": "email", "title": "My email is not working", "icon": "mail", "short": "Checks whether the mail server or the webmail page answers.", "types": ["website", "tcp", "host"],
     "input": {"label": "Address of the webmail page or the mail server", "placeholder": "mail.example.com", "help": "For webmail, copy it from the address bar of your browser. Your administrator can save it, so that nobody has to type it."}},
    {"id": "printer", "title": "My printer is not working", "icon": "printer", "short": "Checks whether the printer can be reached and accepts print jobs.", "types": ["printer"],
     "input": {"label": "Name or address of the printer", "placeholder": "printer.example.com", "help": "It is often on the printer's display, under Network."}},
    {"id": "share", "title": "I cannot access a shared folder", "icon": "folder", "short": "Checks whether the file server answers.", "types": ["share"],
     "input": {"label": "Name of the file server", "placeholder": "fileserver", "help": "In \\\\fileserver\\documents, it is the part after the first two backslashes."}},
    {"id": "drops", "title": "My connection keeps dropping", "icon": "pulse", "short": "Watches the connection and records every interruption.", "types": [], "input": None, "minutes": [1, 5, 15, 30]},
    {"id": "calls", "title": "My phone calls are breaking up", "icon": "phone", "short": "Estimates the quality of internet phone calls.", "types": ["phone"], "input": None},
    {"id": "vpn", "title": "My VPN is not connecting", "icon": "vpn", "short": "Checks whether the VPN server answers.", "types": ["vpn"],
     "input": {"label": "Address of the VPN server", "placeholder": "vpn.example.com", "help": "Your administrator can save it, so that nobody has to type it."}},
    {"id": "app", "title": "I cannot access an application", "icon": "app", "short": "Tests a program that your company uses.", "types": ["tcp", "website", "host", "share", "printer", "phone"],
     "input": {"label": "Address of the application", "placeholder": "app.example.com:8443", "help": "A web address, or name:port."}},
    {"id": "health", "title": "Run a complete health check", "icon": "heart", "short": "Tests everything, from the cable to the websites.", "input": None, "types": []},
]
BY_ID = {w["id"]: w for w in WORKFLOWS}
SERVER_ONLY = "It shows the connection of the NetMedic server. Your own computer may be connected differently, for example over Wi-Fi."
LIMITS = {
    "internet": [SERVER_ONLY],
    "slow": [SERVER_ONLY, "It does not measure the download speed; it measures what makes a connection feel slow."],
    "website": [SERVER_ONLY, "A browser may still show an error because of its cookies, extensions or a sign-in. This test does not run the programs of a page."],
    "email": [SERVER_ONLY, "It shows whether the mail server can be reached. It does not sign in: it cannot see a wrong password, a full mailbox or a message that was refused."],
    "printer": ["It cannot see paper jams, an empty tray, toner, or a paused printer queue. Look at the display of the printer.",
                "It cannot see your own computer: check there that the right printer is chosen and that no old print job is stuck."],
    "share": ["It cannot tell whether you have permission to open a folder. If the server answers but the folder does not open, ask IT to check your permissions.",
              "It does not sign in and does not list any folders."],
    "drops": [SERVER_ONLY, "It only sees what happens while it runs. Start it when the problem usually appears."],
    "calls": [SERVER_ONLY, "The quality is estimated from delay, jitter and lost data. It does not make a real call and does not test a headset."],
    "vpn": ["It does not see the VPN program on your own computer, and it does not sign in.", "It shows whether the VPN server can be reached from the NetMedic server."],
    "app": [SERVER_ONLY, "It shows whether the program can be reached, not whether you may sign in or whether every function works."],
    "health": [SERVER_ONLY],
}


def restricted():
    return os.environ.get("NETMEDIC_RESTRICTED") == "1"


def guard_for(service=None):
    """What a run may contact. A saved service is approved; where it forwards to is checked again."""
    if not restricted():
        return refuse_nothing
    if not service:
        return only_approved
    home = split_target(service["address"])[0].lower()
    return lambda host, ips, port, scheme: None if host.lower() == home else only_approved(host, ips, port, scheme)


def _common():
    s = settings.current()
    return {"offline": s["offline"], "internet": s["internet_targets"], "port": s["internet_port"], "name": s["test_name"], "portal_url": s["portal_url"], "ntp": s["ntp"]}


def _internet_only(ips):
    if settings.current()["offline"] and ips and all(ipaddress.ip_address(i.split("%")[0]).is_global for i in ips):
        raise UserError("NetMedic is in offline mode and does not contact the internet. Ask your administrator.")


# --- the network itself --------------------------------------------------------------------------------

def measure_service(service, pings=3):
    """One short test of a saved service: {"ok", "words", "ms", "loss", "jitter", "ip"}. ok None: silence, which alone proves nothing."""
    limit, out = float(service["timeout"] or settings.current()["timeout"]), {"ok": False, "words": "", "ms": None, "loss": None, "jitter": None, "ip": None}
    try:
        if service["type"] == "website":
            r = http_fetch(service["address"], limit, verify="tls" in service["checks"], limit=1 << 16)
            c = results.classify_response(r["status"], asked_for_page=True)
            good = results.accepts(service["expected"], r["status"]) if service["expected"] else c["severity"] == "ok"
            return dict(out, ok=good, words="status %d%s" % (r["status"], "" if good else ", " + c["label"]), ms=r["total_ms"], ip=r.get("ip"))
        out["ip"] = ip = probe.lookup(service["address"])
        port = service["port"]
        if service["type"] == "printer" and not port:
            with ThreadPoolExecutor(len(PRINT_PORTS)) as pool:          # together: a printer without power then costs one time limit, not three
                for port, r in zip(PRINT_PORTS, pool.map(lambda p: probe.tcp_check(ip, p, limit), PRINT_PORTS)):
                    if r["state"] == "open":
                        return dict(out, ok=True, words="port %d is open" % port, ms=r["ms"])
            return dict(out, words="no printing service answers")
        if port and service.get("protocol") != "udp" and service["type"] != "phone":
            r = probe.tcp_check(ip, port, limit)
            return dict(out, ok=r["state"] == "open", words="port %d is %s" % (port, r["state"]), ms=r["ms"] if r["state"] == "open" else None)
        st = probe.ping(ip, pings, 0.2, min(limit, 2.0))
        return dict(out, ok=True if st.received else None, words="ping answers" if st.received else "no answer to ping, which alone proves nothing", ms=st.avg, loss=st.loss, jitter=st.jitter)
    except CannotTest as e:
        return dict(out, ok=None, words=str(e), unable=True)
    except (OSError, UserError, dns.DnsError, results.http.client.HTTPException) as e:
        return dict(out, words=http_error(e) if isinstance(e, (OSError, results.http.client.HTTPException)) else str(e))


def quick_test(service):
    """Is a saved service there? (works, technical words). Used by the health check."""
    r = measure_service(service)
    return r["ok"], r["words"]


def check_saved(f, services):
    f.section("Saved services")
    with ThreadPoolExecutor(8) as pool:
        for s, (ok, words) in zip(services, pool.map(quick_test, services)):
            if ok is None:
                f.add("info", "%s: %s" % (s["name"], words), code="TARGET_NO_PING")
            else:
                f.add("ok" if ok else "bad", "%s: %s" % (s["name"], words), None if ok else "Details: netmedic solve app --service \"%s\"" % s["name"],
                      "SERVICE_OK" if ok else "SERVICE_SAVED_DOWN", observed=words, stage="destination")


def health(f, args):
    c, s = _common(), settings.current()
    folder = os.environ.get("NETMEDIC_DATA")
    services = list(profiles.load(folder).values())[:50] if folder and "services" in s["health_checks"] else []
    if services and c["offline"]:
        services = [x for x in services if not _is_outside(x)]
    steps = doctor_steps(c["offline"], s["health_checks"])
    f.plan(steps + ([("services", "Checking the saved services", "destination")] if services else []))
    doctor(f, c["offline"], c["internet"], c["port"], c["name"], c["portal_url"], c["ntp"], s["health_checks"], planned=True)
    if services and f.has("LINK_OK"):
        f.step("services")
        check_saved(f, services)
    return {"good": ("The network works", "Every part that was tested works from this server."), "scored": True}


def _is_outside(service):
    try:
        return ipaddress.ip_address(probe.lookup(split_target(service["address"])[0]).split("%")[0]).is_global
    except (UserError, ValueError):
        return False


def internet(f, args):
    c = _common()
    if c["offline"]:
        f.add("info", "offline mode: nothing on the internet is tested", code="INTERNET_OFFLINE")
    doctor(f, c["offline"], c["internet"], c["port"], c["name"], c["portal_url"], c["ntp"], ("internet", "ipv6", "dns", "web"))
    if c["offline"]:
        return {"good": ("The local network works", "Internet tests are turned off, so only the local network was tested."), "scored": True}
    return {"good": ("The internet connection works", "The network, the router, the internet and name lookup all work from this server."), "scored": True}


def slow(f, args):
    c, s = _common(), settings.current()
    parts = ("internet", "dns", "transport", "web")
    f.plan(doctor_steps(c["offline"], parts) + [("stable", "Watching the connection", None)])
    doctor(f, c["offline"], c["internet"], c["port"], c["name"], c["portal_url"], c["ntp"], parts, pings=50, planned=True)
    if f.has("GATEWAY_OK", "GATEWAY_LOSS", "GATEWAY_SLOW", "GATEWAY_SILENT", "INTERNET_OK", "INTERNET_SLOW", "INTERNET_LOSS"):
        f.step("stable")
        gw = next((r["gateway"] for r in kernel.attempt(kernel.routes) if r["dst"] == "default" and r["gateway"]), None)
        observe(f, near_to_far(None if f.has("GATEWAY_SILENT") else gw), 20, s)
    return {"good": ("The connection is fast enough", "Delay, lost data, name lookup and stability are all in the normal range from this server."), "scored": True}


# --- watching for a while --------------------------------------------------------------------------------

def near_to_far(gw):
    """[(what it is called, monitor target, stage)] so that an interruption can be blamed on one part of the way."""
    s = settings.current()
    out = [("Router", gw, "gateway")] if gw else []
    if not s["offline"]:
        out.append(("Internet", s["internet_targets"][0], "internet"))
        if dns.resolvers() and dns.permitted(dns.resolvers()[0][0]):
            out.append(("Name lookup", "dns:" + s["test_name"], "dns"))
    return out


def observe(f, targets, seconds, limits):
    """Test every target once a second; findings, and the measured values for the chart."""
    f.section("Watching %s for %s" % (", ".join(t[0].lower() for t in targets), human_time(seconds)))
    keys, series = {t: label for label, t, _ in targets}, []

    def on_round(elapsed, state):
        point = {"at": round(elapsed, 1), "ms": {keys[t]: round(s["last"], 1) if s["last"] is not None else None for t, s in state.items()}}
        series.append(point)
        failed = sum(s["bad"] for s in state.values())
        f.progress(min(elapsed, seconds), seconds, "%d tests, %d without an answer" % (sum(s["ok"] + s["bad"] for s in state.values()), failed))
        ui.event("sample", **point)
    start = time.time()
    data, stopped = cmd_history.watch([t for _, t, _ in targets], 1.0, seconds, on_round=on_round)
    cmd_history.show_watched(data, time.time() - start)
    f.stopped = f.stopped or stopped
    rows, breaks = [], []
    for (label, _, stage), d in zip(targets, data):
        if not d["checks"]:
            continue
        gone = sum(o["seconds"] for o in d["outages"])
        rows.append({"name": label, "tests": d["checks"], "failed": d["failed"], "loss_percent": d["loss_percent"], "interruptions": len(d["outages"]), "seconds_down": round(gone, 1),
                     "avg_ms": d["avg_ms"], "max_ms": d["max_ms"], "jitter_ms": d["jitter_ms"]})
        breaks += [{"name": label, "start": o["time"], "seconds": o["seconds"], "ongoing": bool(o.get("ongoing"))} for o in d["outages"]]
        name = {"Router": "gateway", "Internet": "internet"}.get(label)
        if d["outages"]:
            f.add("bad", "%s: %d interruption%s, %s in total" % (label, len(d["outages"]), "s" if len(d["outages"]) > 1 else "", human_time(gone)), None, "STABLE_OUTAGE",
                  observed="%d interruptions" % len(d["outages"]), expected="none", stage=stage)
        elif d["failed"]:
            f.add("warn", "%s: %d of %d single tests failed" % (label, d["failed"], d["checks"]), "Find the hop: netmedic mtr", "STABLE_SHORT", observed="%.1f%% failed" % d["loss_percent"], expected="0%", stage=stage)
        else:
            f.add("ok", "%s: %d tests, no interruption" % (label, d["checks"]), code="STABLE_OK", observed="0 failed", stage=stage)
        if name and "%s_ms" % name not in f.measured:
            f.measure(**{name + "_ms": d["avg_ms"], name + "_loss": d["loss_percent"], name + "_jitter_ms": d["jitter_ms"]})
        if name == "internet" and d["avg_ms"] and d["avg_ms"] > limits["latency_warn_ms"] and not f.has("INTERNET_SLOW"):
            f.add("warn", "%s answers in %.0f ms on average" % (label, d["avg_ms"]), None, "INTERNET_SLOW", observed="%.0f ms" % d["avg_ms"], expected="under %d ms" % limits["latency_warn_ms"])
    down = [r for r in rows if r["interruptions"]]
    if down and rows[0]["name"] == "Router" and len(rows) > 1:
        local = rows[0]["interruptions"] > 0
        f.add("info", "the router %s" % ("was interrupted too: suspect this host or its local network" if local else "never failed, so the fault lies beyond it"),
              code="STABLE_WHERE_LOCAL" if local else "STABLE_WHERE_BEYOND")
    step = max(1, len(series) // 360)                     # a chart needs no more points than that; keep the gaps
    f.watched = {"seconds": round(time.time() - start, 1), "targets": rows, "interruptions": breaks, "series": thin(series, step)}


def thin(series, step):
    """Every `step`-th point, but a point without an answer always wins over its neighbours."""
    return series if step == 1 else [min(series[i:i + step], key=lambda p: sum(v is not None for v in p["ms"].values())) for i in range(0, len(series), step)]


def drops(f, args):
    gw, silent = cmd_history.router()
    targets, service = near_to_far(None if silent else gw), args.saved
    beyond = len(targets)
    if service or args.target:
        place = service["address"] if service else args.target
        host, port, scheme, _ = split_target(place, service["port"] if service else None)
        ips = probe.lookup(host, want_all=True)
        guard_for(service)(host, ips, port, scheme)
        _internet_only(ips)
        shown = "[%s]" % ips[0] if ":" in ips[0] else ips[0]
        targets.append((service["name"] if service else display_target(args.target), "%s:%d" % (shown, port) if port else ips[0], "destination"))
    if not targets:
        raise UserError("there is no router and nothing else to watch on this server")
    seconds = int(args.minutes * 60)
    f.plan([("watch", "Watching the connection for %g minute%s" % (args.minutes, "" if args.minutes == 1 else "s"), None)])
    f.path = ["host", "local", "gateway"] + ([] if settings.current()["offline"] else ["internet", "dns"]) + (["destination"] if len(targets) > beyond else [])
    f.step("watch")
    if silent:
        f.add("info", "the router %s is present but ignores ping, so it is not watched" % gw, code="GATEWAY_SILENT")
        f.passed("gateway", "The router is there; it ignores ping")
    observe(f, targets, seconds, settings.current())
    if f.has("STABLE_OK", "STABLE_SHORT"):
        f.passed("local", "Tests passed through it")
    return {"good": ("The connection was stable", "There was no interruption while the test was running."), "target": targets[-1][0] if targets[-1][2] == "destination" else None}


def calls(f, args):
    s, service = settings.current(), args.saved
    place = service["address"] if service else args.target
    f.plan([("name", "Finding the address", "dns")] * bool(place) + [("call", "Measuring the quality of the connection", "destination" if place else "internet")] + [("port", "Checking the phone system", "destination")] * bool(service and service["port"]))
    gw = next((r["gateway"] for r in kernel.attempt(kernel.routes) if r["dst"] == "default" and r["gateway"]), None)
    if place:
        f.step("name")
        f.section("1. Name")
        host, port, scheme, _ = split_target(place)
        ips = probe.lookup(host, want_all=True)
        guard_for(service)(host, ips, port, scheme)
        _internet_only(ips)
        ip = ips[0]
        f.add("ok", "%s is %s" % (host, ip), code="DNS_NAME_OK" if ip != host else "DNS_NAME_IS_ADDRESS")
        f.path = ["host", "local", "gateway"] + (["internet"] if ipaddress.ip_address(ip.split("%")[0]).is_global else []) + ["dns", "destination"]
    else:
        ip = gw if s["offline"] else s["internet_targets"][0]
        f.path = ["host", "local", "gateway"] + ([] if s["offline"] else ["internet"])
    if not ip:
        raise UserError("there is nothing to measure: no router, and internet tests are turned off")
    f.step("call")
    f.section("2. Quality")
    count, seen = 300, [0, 0.0]

    def on_event(*_):
        seen[0] += 1
        if time.time() - seen[1] > 0.4:
            seen[1] = time.time()
            f.progress(min(seen[0], count), count, "%d of %d test packets answered" % (seen[0], count))
    with ThreadPoolExecutor(1) as pool:                  # packets of the size and rhythm of a call
        near = pool.submit(probe.ping, gw, 60, 0.1, 1.0, 172) if gw and gw != ip else None
        st = probe.ping(ip, count, 0.02, 1.0, 172, on_event=on_event)
        near = near.result() if near else None
    where = "destination" if place else "gateway" if ip == gw else "internet"
    call = None
    if near and near.received:
        f.measure(gateway_ms=near.avg, gateway_loss=near.loss, gateway_jitter_ms=near.jitter)
    if st.received:
        call = {"mos": round(st.mos, 1), "latency_ms": round(st.avg, 1), "jitter_ms": round(st.jitter, 1), "loss_percent": round(st.loss, 1)}
        f.measure(**dict({where.replace("destination", "target") + "_" + k: v for k, v in (("ms", st.avg), ("loss", st.loss), ("jitter_ms", st.jitter))}, mos=round(st.mos, 2)))
        sev, code = ("ok", "VOICE_GOOD") if st.mos >= 4.0 else ("warn", "VOICE_FAIR") if st.mos >= 3.5 else ("bad", "VOICE_POOR")
        f.add(sev, "estimated call quality %.1f of 4.4: delay %.0f ms, jitter %.1f ms, %.1f%% lost" % (st.mos, st.avg, st.jitter, st.loss),
              "Find the hop: netmedic mtr %s. Give voice packets priority (DSCP EF) on the slow line." % ip, code, observed="%.1f" % st.mos, expected="4.0 or more", stage=where)
        if sev != "ok" and near and near.received and (near.loss >= 1 or near.jitter > s["jitter_warn_ms"]):
            f.add("bad" if sev == "bad" else "warn", "already the way to the router loses %.1f%% and varies by %.0f ms" % (near.loss, near.jitter), "Wi-Fi, a cable or a busy router.", "VOICE_LOCAL",
                  observed="%.1f%% loss" % near.loss, expected="0%", stage="gateway")
        for part in ("local", "gateway") + (("internet",) if "internet" in f.path else ()):
            f.passed(part, "The test packets passed through it")
    else:
        f.add("skip", "%s does not answer ping, so the quality cannot be measured" % ip, None, "VOICE_UNKNOWN", stage=where)
    if service and service["port"]:
        f.step("port")
        f.section("3. Phone system")
        r = probe.tcp_check(ip, service["port"], float(service["timeout"] or s["timeout"]))
        if r["state"] == "open":
            f.add("ok", "port %d is open" % service["port"], code="PORT_OPEN")
        else:                                              # many phone systems use only UDP, which never says no
            f.add("info", "port %d is %s over TCP; phones may still use UDP" % (service["port"], r["state"]), code="PORT_UNKNOWN")
    return {"good": ("The connection is good enough for calls", "Delay, jitter and lost data are low enough for clear calls from this server."), "target": service["name"] if service else place, "extra": {"call": call}}


# --- one destination ----------------------------------------------------------------------------------

PRINT_PORTS = (9100, 631, 515)
MAIL_PORTS = (443, 993, 587, 25, 465, 143)               # webmail first; then reading, sending, and mail from other servers


def destination(f, args, default_port=None, scheme=None, ports=(), rename=None, good=None):
    """Follow the connection to a saved service or to the address that was typed."""
    service, s = args.saved, settings.current()
    place = service["address"] if service else args.target
    guess = scheme and "://" not in place
    if guess:
        place = scheme + "://" + place
    host, port, scheme, path = split_target(place, service["port"] if service else None)
    settings.host_name(host)                              # a clear message for a mistyped address
    port, guard = port or default_port, guard_for(service)
    f.target = service["name"] if service else display_target(args.target)
    f.rename = rename or {}
    limit = float((service or {}).get("timeout") or s["timeout"])
    f.plan(check_steps(port or (ports or [None])[0], scheme))
    try:
        ips = probe.lookup(host, want_all=True)
    except UserError:
        ips = []                                           # check_target explains it
    if ips:
        guard(host, ips, port, scheme)
        _internet_only(ips)
        if not port and ports:
            with ThreadPoolExecutor(4) as pool:            # which of the usual ports is it?
                states = list(pool.map(lambda p: probe.tcp_check(ips[0], p, limit)["state"], ports))
            port = next((p for p, state in zip(ports, states) if state == "open"), ports[0])
        elif guess and port == 443 and probe.tcp_check(ips[0], 443, limit)["state"] == "closed" and probe.tcp_check(ips[0], 80, limit)["state"] == "open":
            scheme, port = "http", 80                      # nobody typed https://, and this site has none
    check_target(f, host, port, scheme, path, 0, len(ips) > 1, guard, limit, (service or {}).get("expected", ""), (service or {}).get("contains", ""),
                 service["checks"] if service else None)
    f.rename = {}
    return {"good": good or ("%s works" % f.target, "The connection from this server was tested step by step, and every step works."), "target": f.target, "address": display_target(place)}


def website(f, args):
    return destination(f, args, scheme="https", good=("The website works", "Its name, the connection, the certificate and the page itself all work from this server."))


def email(f, args):
    return destination(f, args, ports=MAIL_PORTS, good=("The mail server can be reached", "The mail server is there and accepts connections from this server."))


def printer(f, args):
    return destination(f, args, ports=PRINT_PORTS, rename={"PORT_OPEN": "SERVICE_PRINTER_OK", "PORT_CLOSED": "SERVICE_PRINTER_OFF"},
                       good=("The printer can be reached", "The printer is on the network and accepts print jobs from this server."))


def share(f, args):
    if not args.saved:
        args.target = args.target.strip().replace("\\", "/")
        if args.target.lower().startswith(("smb://", "//")):
            args.target = args.target.split("//", 1)[1]
        args.target = args.target.split("/")[0]            # \\server\folder: only the server is tested
    return destination(f, args, 445, rename={"PORT_OPEN": "SERVICE_SHARE_OK", "PORT_CLOSED": "SERVICE_SHARE_OFF"},
                       good=("The file server can be reached", "The file server is on the network and its file sharing service accepts connections from this server."))


def vpn(f, args):
    service, extra = args.saved, []
    if service:
        extra = service["resources"]
    if service and service["protocol"] == "udp":
        f.plan([("name", "Finding the address", "dns"), ("reach", "Checking whether it answers", "destination")] + [("behind", "Checking the internal systems", None)] * bool(extra))
        f.target, f.path = service["name"], ["host", "local", "gateway", "internet", "dns", "destination"]
        f.step("name")
        f.section("1. Name")
        ip = probe.lookup(service["address"])
        _internet_only([ip])
        f.add("ok", "%s is %s" % (service["address"], ip), code="DNS_NAME_OK")
        f.step("reach")
        f.section("2. VPN server")
        st, r = probe.ping(ip, 5, 0.2, 1.5), probe.udp_check(ip, service["port"], float(service["timeout"] or settings.current()["timeout"]))
        if st.received:
            f.add("ok", "ping answers in %.1f ms" % st.avg, code="TARGET_OK")
            f.measure(target_ms=st.avg, target_loss=st.loss)
            for part in ("local", "gateway", "internet"):
                f.passed(part, "Traffic to the destination passed through it")
        if r["state"] == "open":
            f.add("ok", "UDP port %d answers" % service["port"], code="PORT_OPEN")
        elif r["state"] == "closed":
            f.add("bad", "UDP port %d is closed" % service["port"], "Is the VPN service running?", "PORT_CLOSED", observed="closed", expected="open or silent")
        elif r["state"] == "unreachable":
            f.add("bad", "UDP port %d: %s" % (service["port"], r["detail"]), None, "PORT_REJECTED", observed=r["detail"])
        else:
            f.add("info" if st.received else "skip", "UDP port %d gives no answer, which is normal for a VPN" % service["port"], code="PORT_UNKNOWN")
        out = {"good": ("The VPN server can be reached", "The VPN server is on. Its VPN service does not answer strangers, so more cannot be said from here."), "target": service["name"], "address": service["address"]}
    else:
        out = destination(f, args, 443, good=("The VPN server can be reached", "The VPN server accepts connections from this server."))
        if extra:
            f.steps.append({"id": "behind", "label": "Checking the internal systems", "stage": None, "state": "waiting", "severity": None})
            ui.event("plan", steps=f.steps)
    if extra:
        f.step("behind")
        f.section("Internal systems")

        def one(text):
            host, port = profiles.split_resource(text)
            try:
                ip = probe.lookup(host)
                return bool(probe.tcp_check(ip, port, 4.0)["state"] == "open" if port else probe.ping(ip, 3, 0.2, 1.5).received)
            except (UserError, OSError):
                return False
        with ThreadPoolExecutor(8) as pool:
            for text, ok in zip(extra, pool.map(one, extra)):
                f.add("ok" if ok else "bad", "%s %s" % (text, "answers" if ok else "cannot be reached"), None, "SERVICE_BEHIND_OK" if ok else "SERVICE_BEHIND_DOWN", observed="answers" if ok else "no answer", expected="an answer")
    return out


def app(f, args):
    kind = args.saved["type"] if args.saved else None
    if kind == "printer":
        return printer(f, args)
    if kind == "share":
        return share(f, args)
    if kind == "phone":
        return calls(f, args)
    return destination(f, args)


RUN = {"health": health, "internet": internet, "slow": slow, "website": website, "email": email, "printer": printer, "share": share, "drops": drops, "calls": calls, "vpn": vpn, "app": app}


def cmd_solve(args):
    if not args.problem:
        ui.head("How can we help you today?")
        ui.table(["PROBLEM", "", "WHAT IT DOES"], [[w["id"], w["title"], w["short"]] for w in WORKFLOWS])
        ui.line("  Run one with: netmedic solve PROBLEM", "dim")
        return [{k: w[k] for k in ("id", "title", "short")} for w in WORKFLOWS], 0
    w = BY_ID[args.problem]
    f = results.Findings(args.problem)
    try:
        args.saved = profiles.find(args.service) if args.service else None
        if args.saved and args.saved["type"] not in w["types"] and args.problem != "drops":
            raise UserError("%s is not a service for this test" % args.saved["name"])
        if not args.saved and w["input"] and not args.target:
            raise UserError("enter an address, or choose a saved service")
        if not 0 < args.minutes <= 60:
            raise UserError("--minutes may be at most 60")
        ui.head(w["title"])
        try:
            info = RUN[args.problem](f, args)
        except KeyboardInterrupt:
            f.stopped, info = True, {"good": ("The test was stopped", "")}
        except dns.DnsError as e:
            raise UserError(str(e))
        result, code = conclude(f, "everything that was tested", w["title"], info.get("target") or f.target, info.get("scored", False), settings.current()["offline"], info.get("good"),
                                dict(info.get("extra", {}), limits=LIMITS[args.problem], address=info.get("address"), watched=getattr(f, "watched", None)))
        return result, code
    except UserError as e:
        ui.event("result", data=dict(results.unable(f, w["title"], str(e)), limits=LIMITS[args.problem]))
        raise


def register(add):
    p = add("solve", "Diagnose", "guided tests: describe the problem, get a plain answer", cmd_solve)
    p.add_argument("problem", nargs="?", choices=[w["id"] for w in WORKFLOWS], help="one of: " + ", ".join(w["id"] for w in WORKFLOWS))
    p.add_argument("target", nargs="?", help="address to test, where the problem needs one")
    p.add_argument("--service", help="name of a service saved in the browser interface")
    p.add_argument("--minutes", type=float, default=settings.current()["duration"] / 60.0, help="how long to watch a connection that keeps dropping")
