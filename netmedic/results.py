"""Structured diagnostic results: status, confidence, findings, stages and the summary that every page and report uses.

Nothing here looks at English text to decide something; every finding carries a code.
"""
import http.client
import re
import socket
import ssl
import time

from . import explanations
from .core import ui
from .privacy import display_target, safe_values

HEALTHY, ATTENTION, PROBLEM, INCOMPLETE, RUNNING, STOPPED, UNABLE = "healthy", "attention", "problem", "incomplete", "running", "stopped", "unable"
STATUS = {HEALTHY: "Healthy", ATTENTION: "Attention Needed", PROBLEM: "Problem Detected", INCOMPLETE: "Incomplete", RUNNING: "Running", STOPPED: "Stopped", UNABLE: "Unable to Run"}
CONFIDENCE = {"confirmed": "Confirmed", "likely": "Likely", "possible": "Possible", "unknown": "Unknown"}
OF_SEVERITY = {"ok": HEALTHY, "info": HEALTHY, "warn": ATTENTION, "bad": PROBLEM, "skip": INCOMPLETE}

# The first word of a code names its category; the category decides where it belongs in the diagram.
CATEGORY = {"LINK": "Network connection", "ADDR": "Network address", "ROUTE": "Routing", "GATEWAY": "Router", "INTERNET": "Internet", "MTU": "Packet size", "IPV6": "IPv6",
            "PORTAL": "Internet", "DNS": "Name lookup", "TCP": "This server", "HOST": "This server", "CLOCK": "This server", "WEB": "Website", "TLS": "Certificate", "TARGET": "Destination",
            "PORT": "Destination", "SERVICE": "Destination", "VOICE": "Call quality", "STABLE": "Stability", "STEP": "Test"}
STAGE = {"LINK": "local", "ADDR": "local", "ROUTE": "gateway", "GATEWAY": "gateway", "INTERNET": "internet", "MTU": "internet", "IPV6": "internet", "PORTAL": "internet", "DNS": "dns",
         "TCP": "host", "HOST": "host", "CLOCK": "host", "WEB": "destination", "TLS": "destination", "TARGET": "destination", "PORT": "destination", "SERVICE": "destination"}
STAGES = [("host", "NetMedic host", "The computer that NetMedic runs on. Every test starts here."),
          ("local", "Local network", "The cable or Wi-Fi of the NetMedic host, and its network address."),
          ("gateway", "Router (gateway)", "The device that passes traffic on to other networks and the internet."),
          ("internet", "Internet", "Everything beyond your own router: your provider and the networks behind it."),
          ("dns", "Name lookup (DNS)", "Translates names such as example.com into addresses. It is asked before a connection starts; traffic does not pass through it."),
          ("destination", "Destination", "The website, server or device that was tested.")]


def category_of(code):
    return code.partition("_")[0]


class Problem(tuple):
    """(severity, text, fix) as the tools print it, plus the code of the finding."""

    def __new__(cls, severity, text, fix=None, code="HOST_NOTE", **more):
        self = super().__new__(cls, (severity, text, fix))
        self.code, self.more = code, more
        return self


class Findings:
    """Collects results in the order of the tests, showing them as they arrive."""

    def __init__(self, kind="doctor"):
        self.kind, self.items, self.layer = kind, [], None
        self.started, self.measured, self.steps, self.current = time.time(), {}, [], None
        self.carried, self.path, self.stopped, self.target = {}, None, False, None
        self.rename = {}                                # {code: a more specific code} while testing, for example, a printer

    # progress: which steps there are, and which one is running
    def plan(self, steps):
        """[(id, label, stage or None)]"""
        self.steps = [{"id": i, "label": l, "stage": s, "state": "waiting", "severity": None} for i, l, s in steps]
        ui.event("plan", steps=[{k: s[k] for k in ("id", "label", "stage")} for s in self.steps])

    def step(self, name):
        self.finish_step()
        step = next((s for s in self.steps if s["id"] == name), None)
        if step:
            step["state"], self.current = "running", (step, len(self.items))
            ui.event("step", id=name, state="running")

    def finish_step(self):
        if self.current:
            step, first = self.current
            new = [i["severity"] for i in self.items[first:]]
            step["severity"] = next((s for s in ("bad", "warn", "skip", "ok") if s in new), "ok" if new else "skip")
            step["state"], self.current = "skipped" if step["severity"] == "skip" else "done", None
            ui.event("step", id=step["id"], state=step["state"], severity=step["severity"])

    def progress(self, done, total, note=""):
        """How far the running step really is; only for steps whose length is known."""
        if self.current:
            ui.event("progress", id=self.current[0]["id"], done=round(done, 1), total=total, note=note)

    def finish_plan(self):
        self.finish_step()
        for s in self.steps:
            if s["state"] == "waiting":
                s["state"] = "skipped"
                ui.event("step", id=s["id"], state="skipped", severity="skip")

    def section(self, layer):
        self.layer = layer
        ui.head(layer)

    def add(self, severity, text, fix=None, code="HOST_NOTE", confidence=None, observed=None, expected=None, target=None, stage=None):
        """`fix` is technical advice; the plain explanation comes from the code."""
        code = self.rename.get(code, code)
        x = explanations.explain(code, severity, target or self.target)
        group = category_of(code)
        self.items.append({"severity": severity, "layer": self.layer, "text": text, "fix": fix, "code": code, "category": CATEGORY.get(group, "Test"), "status": OF_SEVERITY[severity],
                           "confidence": confidence or x["confidence"], "observed": observed, "expected": expected, "title": x["title"], "explanation": x["meaning"],
                           "technical": text, "action": x["do"][0] if x["do"] else None, "actions": x["do"], "contact_it": x["it"] and severity in ("bad", "warn"),
                           "when_it": x["when"], "stage": stage or STAGE.get(group), "time": round(time.time(), 1)})
        ui.item(severity, text, fix if severity in ("bad", "warn") else None)

    def problem(self, p, code="HOST_NOTE"):
        """Add a (severity, text, fix) from one of the tools; `code` is for those that carry none of their own."""
        self.add(*p, **dict(getattr(p, "more", {}), code=getattr(p, "code", code)))

    def measure(self, **values):
        self.measured.update({k: round(v, 2) if isinstance(v, float) else v for k, v in values.items() if v is not None})

    def passed(self, stage, why):
        """A stage that was not tested by itself, but that has demonstrably carried traffic."""
        self.carried[stage] = why

    def worst(self):
        for sev in ("bad", "warn"):
            for i in self.items:
                if i["severity"] == sev:
                    return i
        return None

    def count(self, sev):
        return sum(i["severity"] == sev for i in self.items)

    def has(self, *codes, severity=None):
        return any(i["code"] in codes and (severity is None or i["severity"] == severity) for i in self.items)

    def status(self):
        if self.stopped:
            return STOPPED
        if self.count("bad"):
            return PROBLEM
        if self.count("warn"):
            return ATTENTION
        return INCOMPLETE if self.count("skip") or not self.count("ok") else HEALTHY


def status_of_run(code, stopped, severities, timed_out=False):
    """The status of a tool that has no structured result, from its exit code and the severities it printed."""
    if timed_out:
        return INCOMPLETE
    if stopped:
        return STOPPED
    if code == 1:
        return PROBLEM
    if code == 0:
        return ATTENTION if "warn" in severities or "bad" in severities else HEALTHY
    return UNABLE if code == 2 else INCOMPLETE


def stages(f, target=None):
    """What is known about each part of the network, for the diagram. Nothing is guessed: no evidence means untested."""
    out = []
    order = f.path or ["host", "local", "gateway", "internet", "dns", "destination"]
    for name, label, what in STAGES:
        if name not in order:
            continue
        mine = [n for n, i in enumerate(f.items) if i["stage"] == name]
        sev = {f.items[n]["severity"] for n in mine}
        status = next((OF_SEVERITY[s] for s in ("bad", "warn", "ok") if s in sev), None)
        why = next((f.items[n]["title"] for s in ("bad", "warn", "ok") for n in mine if f.items[n]["severity"] == s), None)
        if status is None and name in f.carried:
            status, why = HEALTHY, f.carried[name]
        if status is None and name == "host":
            status, why = HEALTHY, "NetMedic runs here"
        if name == "destination" and not mine and not target:
            continue
        out.append({"id": name, "label": label, "what": what, "status": status or "untested", "summary": why or "Not tested", "findings": mine, "on_path": name != "dns",
                    "name": target if name == "destination" else socket.gethostname() if name == "host" else None})
    return out


def build(f, title, target=None, health=None, good=None):
    """The complete result of a diagnosis: what the pages, the reports and --json show. `good` is the text for a healthy result."""
    status, worst = f.status(), f.worst()
    first = {"bad": PROBLEM, "warn": ATTENTION}
    actions, when, meaning, confidence = [], None, "", "confirmed"
    if worst:
        headline, meaning, confidence = worst["title"], worst["explanation"], worst["confidence"]
        for i in f.items:                           # advice for the main finding first, then for others of the same weight
            if i["severity"] == worst["severity"]:
                actions += [a for a in i["actions"] if a not in actions]
        actions, when = actions[:5], worst["when_it"]
    elif status == HEALTHY:
        headline, meaning = good or ("Everything that was tested works", "No problem was found from this server.")
        actions = ["If something still does not work on your own computer, the cause is probably there or between your computer and this server."]
        when = "Contact IT if the problem continues, and include this result."
    elif status == INCOMPLETE:
        headline, meaning, confidence = "The test could not be completed", "Not every step could be tested, so this result says nothing about the missing parts.", "unknown"
        actions = ["Run the test again."]
        when = "Contact IT if it cannot be completed again."
    if f.stopped:
        meaning = ("Until then this was found: %s. %s" % (worst["title"], worst["explanation"]) if worst else "Until then no problem was found, but not everything was tested." if f.count("ok") else
                   "There was no result yet.")
        actions, headline = ["Run the test again and let it finish."] + actions[:3], "The test was stopped"
        confidence, when = confidence if worst else "unknown", when or "Contact IT if the problem continues."
    return safe_values({
        "schema": 1, "kind": f.kind, "problem": title, "target": display_target(target) if target else None, "host": socket.gethostname(), "started": f.started, "ended": time.time(),
        "status": status, "status_text": STATUS[status], "confidence": confidence, "headline": headline, "meaning": meaning, "actions": actions,
        "when": when or "Contact your IT department if the problem continues.", "contact_it": any(i["contact_it"] for i in f.items if i["status"] == first.get(worst["severity"])) if worst else False,
        "failures": f.count("bad"), "warnings": f.count("warn"), "findings": f.items, "measurements": f.measured, "steps": f.steps,
        "stages": stages(f, target), "health": health})


def unable(f, title, why):
    """The result of a test that could not be started, for example because of a mistyped address."""
    f.add("skip", why, code="STEP_FAILED")
    f.finish_plan()
    out = build(f, title)
    out.update(status=UNABLE, status_text=STATUS[UNABLE], headline="The test could not be run", meaning=safe_values(why[:1].upper() + why[1:] + ("" if why.endswith(".") else ".")),
               actions=["Check what you entered and try again."], confidence="unknown", contact_it=False, when="Contact IT if you do not know what to enter.")
    return out


# --- one meaning for every HTTP answer --------------------------------------------------------------

def classify_response(status=None, error=None, asked_for_page=False):
    """What an HTTP status or a failure says about the network and about the application.

    network: did the connection work?   available: does the application serve this request, or ask to sign in?
    `asked_for_page` is True when a certain page was requested; a missing page is then a problem, not a hint.
    """
    def out(kind, label, severity, network, available, code):
        return {"kind": kind, "label": label, "severity": severity, "network": network, "available": available, "code": code, "status": status}
    if error is not None:
        if isinstance(error, ssl.SSLCertVerificationError):
            return out("certificate", "certificate not trusted", "bad", True, False, "TLS_UNTRUSTED")
        if isinstance(error, ssl.SSLError):
            return out("certificate", "secure connection failed", "bad", True, False, "TLS_HANDSHAKE")
        if isinstance(error, http.client.HTTPException):
            return out("protocol", "not a valid web server answer", "bad", True, False, "WEB_NOT_HTTP")
        if isinstance(error, ConnectionRefusedError):
            return out("connection", "connection refused", "bad", False, False, "WEB_REFUSED")
        if isinstance(error, socket.timeout):
            return out("connection", "no answer in time", "bad", False, False, "WEB_TIMEOUT")
        return out("connection", "connection failed", "bad", False, False, "WEB_NO_CONNECTION")
    missing = "bad" if asked_for_page else "warn"
    if status in (401, 407):
        return out("sign-in", "sign-in required", "ok", True, True, "WEB_SIGN_IN")
    if status == 403:
        return out("denied", "access denied", "warn", True, False, "WEB_DENIED")
    if status in (404, 410):
        return out("missing", "page not found", missing, True, False, "WEB_NOT_FOUND")
    if status == 429:
        return out("limited", "too many requests", "warn", True, False, "WEB_RATE_LIMIT")
    if 200 <= status < 300:
        return out("success", "success", "ok", True, True, "WEB_OK")
    if 300 <= status < 400:
        return out("redirect", "redirect", "ok", True, True, "WEB_REDIRECT")
    if status in (502, 503, 504):
        return out("server", "service unavailable", "bad", True, False, "WEB_UNAVAILABLE")
    if status >= 500:
        return out("server", "server application error", "bad", True, False, "WEB_SERVER_ERROR")
    if 400 <= status < 500:
        return out("client", "request not accepted", missing, True, False, "WEB_REJECTED")
    return out("protocol", "unexpected status", "warn", True, False, "WEB_UNEXPECTED")


def accepts(expected, status):
    """Does `status` match an administrator's text such as "200-299, 401"? Empty means: whatever classify_response accepts."""
    for part in re.split(r"[\s,]+", expected.strip()):
        low, _, high = part.partition("-")
        if low and int(low) <= status <= int(high or low):
            return True
    return False
