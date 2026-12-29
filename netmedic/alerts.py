"""Messages by email or webhook when something that is watched fails, slows down or recovers.

One cause makes one message: what hangs on a failed router or internet connection is named in its message and sends none
of its own. Nothing is sent during maintenance, before the chosen waiting time, or more often than allowed. Messages wait
in the history file until they are delivered, so a failed connection or a restart only delays them.

Passwords, tokens and webhook addresses stay in alerts.json, which only its owner can read. They are never sent back to
the browser, logged, or put into an error text.
"""
import hashlib
import hmac
import http.client
import json
import os
import re
import secrets
import smtplib
import socket
import ssl
import threading
import time
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from urllib.parse import urlsplit

from . import incidents, journal, localtime, notices, settings
from .core import VERSION, UserError
from .parts import ORDER, VIRTUAL, plain
from .privacy import safe_text
from .reports import when
from .settings import host_name, web_url, write_json
from .timelimit import Whole

FORMATS = [("json", "JSON, for a program of your own"), ("text", "Slack, Mattermost or Google Chat"), ("discord", "Discord"), ("teams", "Microsoft Teams (workflow)"), ("plain", "Plain text, for example ntfy")]
SECURITY = [("starttls", "STARTTLS (usually port 587)"), ("tls", "TLS (usually port 465)"), ("none", "None (only inside your own network)")]
EMAIL = {"on": False, "host": "", "port": 587, "security": "starttls", "verify": True, "user": "", "password": "", "sender": "", "to": []}
WEBHOOK = {"on": False, "url": "", "format": "json", "secret": "", "verify": True}
REPEAT = [("once", "Once"), ("daily", "Every day"), ("weekly", "Every week")]
ADDRESS = re.compile(r"^[^\s@<>\",;:\\()\[\]\x00-\x1f\x7f]{1,64}@[A-Za-z0-9.-]{1,253}$")
GROUP = 15                                             # seconds in which several problems become one message
RETRY = [60, 120, 300, 600, 900, 1800, 3600]           # seconds until the next try; after a day a message is given up
GIVE_UP, LATE, TIMEOUT = 86400, 600, 15
MAX_WINDOWS = 50


def _text(data, key, limit):
    v = data.get(key, "")
    if not isinstance(v, str) or len(v) > limit or re.search(r"[\x00-\x1f\x7f]", v):
        raise UserError("%s must be one line of text" % key)
    return v.strip()


def _flag(data, key, default):
    v = data.get(key, default)
    if not isinstance(v, bool):
        raise UserError("%s must be on or off" % key)
    return v


def _choice(data, key, choices, default):
    v = data.get(key, default)
    if v not in [c[0] for c in choices]:
        raise UserError("bad choice for %s" % key)
    return v


def _secret(data, key, old, limit=500):
    """Empty or missing: keep what is stored. None: remove it."""
    if key in data and data[key] is None:
        return ""
    return _text(data, key, limit) or old


def clean_email(data, old):
    if not isinstance(data, dict) or set(data) - set(EMAIL):
        raise UserError("bad request")
    port = data.get("port", old["port"])
    if isinstance(port, bool) or not re.match(r"^\d{1,5}$", str(port)) or not 0 < int(port) < 65536:
        raise UserError("the port must be a number from 1 to 65535")
    host = _text(data, "host", 253)
    out = {"on": _flag(data, "on", old["on"]), "host": host_name(host, "mail server") if host else "", "port": int(port), "security": _choice(data, "security", SECURITY, old["security"]), "verify": _flag(data, "verify", old["verify"]),
           "user": _text(data, "user", 200), "sender": _text(data, "sender", 320)}
    moved = (out["host"], out["user"]) != (old["host"], old["user"])
    out["password"] = "" if not out["user"] else _secret(data, "password", "" if moved else old["password"])
    if moved and old["password"] and out["user"] and not out["password"]:
        raise UserError("Enter the password again, because the mail server or the user name was changed.")
    to = data.get("to", old["to"])
    if isinstance(to, str):
        to = [x for x in re.split(r"[\s,;]+", to) if x]
    if not isinstance(to, list) or len(to) > 20 or not all(isinstance(x, str) and ADDRESS.match(x) for x in to):
        raise UserError("enter at most 20 email addresses, one per line")
    out["to"] = list(dict.fromkeys(to))
    if out["sender"] and not ADDRESS.match(out["sender"]):
        raise UserError("the sender must be an email address")
    if out["on"] and not (out["host"] and out["sender"] and out["to"]):
        raise UserError("email needs a mail server, a sender and at least one recipient")
    if out["password"] and out["security"] == "none":
        raise UserError("Without encryption the password could be read on the way. Choose STARTTLS or TLS, or use a mail server that needs no password.")
    return out


def clean_webhook(data, old):
    if not isinstance(data, dict) or set(data) - set(WEBHOOK):
        raise UserError("bad request")
    out = {"on": _flag(data, "on", old["on"]), "url": _secret(data, "url", old["url"], 2000), "format": _choice(data, "format", FORMATS, old["format"]), "secret": _secret(data, "secret", old["secret"], 200), "verify": _flag(data, "verify", old["verify"])}
    if out["url"]:
        try:
            web_url(out["url"])
        except UserError:                                  # do not repeat it: it may contain a token
            raise UserError("the webhook address is not a valid web address")
    if data.get("url") and data["url"].strip() != old["url"] and old["secret"] and not data.get("secret"):
        out["secret"] = ""                                 # a secret belongs to the receiver that it was made for
    if out["on"] and not out["url"]:
        raise UserError("enter the address of the webhook")
    return out


def clean_window(data):
    """A maintenance window. "start" is local text such as 2026-12-31T22:00 (once), or 22:00."""
    if not isinstance(data, dict) or set(data) - {"id", "name", "repeat", "start", "days", "minutes", "targets", "now"}:
        raise UserError("bad request")
    out = {"name": _text(data, "name", 60) or "Maintenance", "repeat": _choice(data, "repeat", REPEAT, "once")}
    minutes, days, targets, start = data.get("minutes"), data.get("days", []), data.get("targets", []), data.get("start", "")
    if isinstance(minutes, bool) or not re.match(r"^\d{1,5}$", str(minutes)) or not 5 <= int(minutes) <= (43200 if out["repeat"] == "once" else 1440):
        raise UserError("a maintenance window lasts 5 minutes to %s" % ("30 days" if out["repeat"] == "once" else "24 hours"))
    if data.get("now") is True:
        out["repeat"], start = "once", localtime.parts(time.time()).strftime("%Y-%m-%dT%H:%M")
    pattern = r"^(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d)$" if out["repeat"] == "once" else r"^(\d\d):(\d\d)$"
    m = re.match(pattern, start) if isinstance(start, str) else None
    try:
        if not m:
            raise ValueError
        when = [int(x) for x in m.groups()]
        if out["repeat"] == "once":
            if when[1] not in range(1, 13) or when[2] not in range(1, 32) or not 2000 < when[0] < 2200:
                raise ValueError
            localtime.moment(*when)
        elif when[0] > 23 or when[1] > 59:
            raise ValueError
    except (ValueError, OverflowError):
        raise UserError("enter when the maintenance begins")
    if not isinstance(days, list) or any(isinstance(d, bool) or d not in range(7) for d in days) or out["repeat"] == "weekly" and not days:
        raise UserError("choose at least one day of the week")
    if not isinstance(targets, list) or len(targets) > 200 or not all(isinstance(t, str) and re.match(r"^(gateway|internet|dns|service:[0-9a-f]{12}|(device|site):\d{1,9}|port:\d{1,9}:\d{1,9})$", t) for t in targets):
        raise UserError("unknown target")
    return dict(out, start=start, minutes=int(minutes), days=sorted(set(days)) if out["repeat"] == "weekly" else [], targets=list(dict.fromkeys(targets)))


def occurrences(w, now):
    """(start, end) of the window that is open now or comes next, or None."""
    length = w["minutes"] * 60
    if w["repeat"] == "once":
        date, _, clock = w["start"].partition("T")
        start = localtime.moment(*[int(x) for x in date.split("-") + clock.split(":")])
        return (start, start + length) if start + length > now else None
    today, (hour, minute) = localtime.parts(now), [int(x) for x in w["start"].split(":")]
    for ahead in range(-1, 9):                             # from yesterday: a window may go past midnight
        start = localtime.moment(today.year, today.month, today.day + ahead, hour, minute)
        if start + length > now and (w["repeat"] == "daily" or (today.weekday() + ahead) % 7 in w["days"]):
            return start, start + length
    return None


# --- what a message says ----------------------------------------------------------------------------------

def source(link="", host=None):
    name = settings.current()["site_name"]
    return "Tested from the NetMedic server %s%s." % (host or socket.gethostname(), " (%s)" % name if name else "") + ("\nHistory: %s" % link if link else "")


def again(i):
    """(headline, text) about a problem that is over."""
    name = {"gateway": "The router", "internet": "The internet connection", "dns": "Name lookup"}.get(i["part"], i["name"])
    return "%s works again" % name if i["kind"] == "down" else "%s is back to normal" % name, \
        "It %s from %s to %s (%s)." % ("was down" if i["kind"] == "down" else "was slow or lost data", when(i["start"]), when(i["end"]), localtime.lasting(max(0, i["end"] - i["start"])))


def compose(items, host, link="", details=False):
    """(title, body, facts for the JSON form) of one message about one or more problems. items: see Alerts.tick."""
    lines, heads = [], []
    for i in items:
        head, meaning = plain(i["kind"], i["part"], i["name"])
        head, meaning = i.get("head", head), i.get("meaning", meaning)
        lasted = localtime.lasting(max(0, (i["end"] or i["now"]) - i["start"]))
        if i["event"] == "recovered":
            head, text = again(i)
            lines += [head + ".", text]
        else:
            lines += [("Still a problem: " if i["event"] == "reminder" else "") + head + ".", meaning, "Since %s%s." % (when(i["start"]), " (%s)" % lasted if i["event"] == "reminder" else "")]
        if i.get("also"):
            lines.append(("Also over: %s." if i["event"] == "recovered" else "Also affected: %s.") % ", ".join(i["also"]))
        lines += i.get("lines", [])
        if details and i.get("detail"):
            lines.append("Details: %s" % i["detail"])
        if i.get("held"):
            lines.append("This changes often. NetMedic holds back further messages about it for up to an hour.")
        lines.append("")
        heads.append(head)
    title = "NetMedic: " + (heads[0] if len(heads) == 1 else "%s, and %d more" % (heads[0], len(heads) - 1))
    lines.append(source(link, host))
    facts = [{"event": i["event"], "kind": i["kind"], "target": i["name"], "part": i["part"], "start": i["start"], "end": i["end"], "also_affected": i.get("also", [])} for i in items]
    return title, "\n".join(lines), facts


def payload(form, title, body, facts, host):
    """(content type, bytes) for one kind of receiver."""
    if form == "plain":
        return "text/plain; charset=utf-8", body.encode()
    if form == "text":
        data = {"text": "*%s*\n%s" % (title, body)}
    elif form == "discord":
        data = {"content": ("**%s**\n%s" % (title, body))[:1990], "allowed_mentions": {"parse": []}}
    elif form == "teams":
        card = {"type": "AdaptiveCard", "$schema": "http://adaptivecards.io/schemas/adaptive-card.json", "version": "1.4",
                "body": [{"type": "TextBlock", "text": title, "weight": "Bolder", "wrap": True}] + [{"type": "TextBlock", "text": x, "wrap": True, "spacing": "Small"} for x in body.split("\n") if x]}
        data = {"type": "message", "attachments": [{"contentType": "application/vnd.microsoft.card.adaptive", "content": card}]}
    else:
        data = {"source": "netmedic", "version": VERSION, "host": host, "time": time.time(), "title": title, "text": body, "events": facts}
    return "application/json", json.dumps(data).encode()


def _context(verify):
    ctx = ssl.create_default_context()
    if not verify:
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    return ctx


def send_email(c, title, body, report=None, files=()):
    """report: (file name, html) of an attached page."""
    m = EmailMessage()
    m["Subject"], m["From"], m["To"] = re.sub(r"\s+", " ", title)[:200], c["sender"], ", ".join(c["to"])
    m["Date"], m["Message-ID"], m["Auto-Submitted"] = formatdate(), make_msgid(domain="netmedic.invalid"), "auto-generated"
    m.set_content(body)
    if report:
        m.add_attachment(report[1].encode(), maintype="text", subtype="html", filename=report[0])
    for name, kind, text in files:
        m.add_attachment(text.encode(), maintype=kind.split("/")[0], subtype=kind.split("/")[1], filename=name)
    name = socket.gethostname() or "netmedic"
    if c["security"] == "tls":
        server = smtplib.SMTP_SSL(c["host"], c["port"], local_hostname=name, timeout=TIMEOUT, context=_context(c["verify"]))
    else:
        server = smtplib.SMTP(c["host"], c["port"], local_hostname=name, timeout=TIMEOUT)
    with Whole(server, 8 * TIMEOUT), server:
        if c["security"] == "starttls":
            server.starttls(context=_context(c["verify"]))
        if c["user"]:
            server.login(c["user"], c["password"])
        server.send_message(m, c["sender"], c["to"])


def send_webhook(c, title, body, facts, host):
    u = urlsplit(c["url"])
    kind, data = payload(c["format"], title, body, facts, host)
    head = {"Content-Type": kind, "User-Agent": "netmedic"}
    if c["secret"]:
        head["X-Netmedic-Signature"] = "sha256=" + hmac.new(c["secret"].encode(), data, hashlib.sha256).hexdigest()
    if c["format"] == "plain":
        head["Title"] = title.encode("ascii", "replace").decode()
    con = http.client.HTTPSConnection(u.hostname, u.port, timeout=TIMEOUT, context=_context(c["verify"])) if u.scheme.lower() == "https" else http.client.HTTPConnection(u.hostname, u.port, timeout=TIMEOUT)
    with Whole(con, 3 * TIMEOUT):
        con.request("POST", (u.path or "/") + ("?" + u.query if u.query else ""), data, head)
        status = con.getresponse().status
    if not 200 <= status < 300:                            # a redirect is not followed: it could lead anywhere
        raise UserError("the receiver answered with status %d" % status)


def why(e, c):
    """A failed delivery in one line, without passwords, tokens or the webhook address."""
    if isinstance(e, smtplib.SMTPAuthenticationError):
        return "the mail server did not accept the user name or password"
    if isinstance(e, smtplib.SMTPRecipientsRefused):
        return "the mail server refused every recipient"
    if isinstance(e, smtplib.SMTPNotSupportedError):
        return "the mail server does not support this (%s)" % str(e)[:80]
    if isinstance(e, smtplib.SMTPResponseException):
        text = e.smtp_error.decode("utf-8", "replace") if isinstance(e.smtp_error, bytes) else str(e.smtp_error)
        text = "the mail server answered %d %s" % (e.smtp_code, text)
    elif isinstance(e, ssl.SSLCertVerificationError):
        text = "the certificate is not trusted: %s" % e.verify_message
    elif isinstance(e, ssl.SSLError):
        text = "the encrypted connection failed: %s" % (e.reason or "unknown reason")
    elif isinstance(e, socket.timeout):
        text = "no answer in %d seconds" % TIMEOUT
    elif isinstance(e, socket.gaierror):
        text = "the name of the server was not found"
    elif isinstance(e, smtplib.SMTPServerDisconnected):
        text = "the mail server closed the connection; is the kind of encryption right?"
    elif isinstance(e, http.client.HTTPException):
        text = "that is not a web server"
    else:
        text = getattr(e, "strerror", None) or str(e) or type(e).__name__
    for private in (c.get("password"), c.get("secret"), c.get("url"), urlsplit(c.get("url") or "").path.strip("/"), c.get("user")):
        if private:
            text = text.replace(private, "[hidden]")
    return safe_text(re.sub(r"\s+", " ", text))[:200]


class Alerts:
    """The channels, the maintenance windows, and the decision what to send. `store` is set by the monitor."""

    def __init__(self, data):
        self.path, self.lock, self.wake, self.store, self.stopping = os.path.join(data, "alerts.json"), threading.RLock(), threading.Event(), None, False
        self.email, self.webhook, self.windows, self.link, self.details = dict(EMAIL), dict(WEBHOOK), [], "", False
        self.letterhead = lambda: None                     # what reports carry of the organization; set by the program around it
        self.waiting, self.damaged = {}, False             # waiting: {(incident, event): since when it could be sent}
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            for key, clean, base in (("email", clean_email, EMAIL), ("webhook", clean_webhook, WEBHOOK)):
                try:
                    setattr(self, key, clean(d.get(key, {}), base))
                except UserError:
                    self.damaged = True
            for w in d.get("windows", []):
                try:
                    self.windows.append(dict(clean_window({k: v for k, v in w.items() if k != "id"}), id=str(w["id"])))
                except (UserError, KeyError, AttributeError):
                    self.damaged = True
            self.link, self.details = web_url(d["link"]) if d.get("link") else "", d.get("details") is True
        except FileNotFoundError:
            pass
        except (OSError, ValueError, AttributeError, UserError):
            self.damaged = True

    # --- settings -----------------------------------------------------------------------------------------

    def _save(self, **new):
        now = dict({"email": self.email, "webhook": self.webhook, "windows": self.windows, "link": self.link, "details": self.details}, **new)
        write_json(self.path, now)
        for k, v in now.items():
            setattr(self, k, v)
        self.damaged = False

    def save(self, data):
        if not isinstance(data, dict) or set(data) - {"email", "webhook", "link", "details"}:
            raise UserError("bad request")
        with self.lock:
            new = {}
            if "email" in data:
                new["email"] = clean_email(data["email"], self.email)
            if "webhook" in data:
                new["webhook"] = clean_webhook(data["webhook"], self.webhook)
            if "link" in data:
                link = _text(data, "link", 300)
                new["link"] = web_url(link) if link else ""
            if "details" in data:
                new["details"] = _flag(data, "details", False)
            self._save(**new)

    def save_window(self, data):
        w = clean_window(data)
        with self.lock:
            key = data.get("id")
            rest = [x for x in self.windows if x["id"] != key]
            if key and len(rest) == len(self.windows):
                raise UserError("that maintenance window no longer exists")
            if len(rest) >= MAX_WINDOWS:
                raise UserError("there are already %d maintenance windows" % MAX_WINDOWS)
            w["id"] = key or secrets.token_hex(6)
            if not occurrences(w, time.time()):
                raise UserError("that maintenance window is already over")
            self._save(windows=rest + [w])
            return w

    def delete_window(self, key):
        with self.lock:
            rest = [x for x in self.windows if x["id"] != key]
            if len(rest) == len(self.windows):
                raise UserError("that maintenance window no longer exists")
            self._save(windows=rest)

    def describe(self, now):
        """The settings page. Secrets are only reported as set or not."""
        with self.lock:
            e, w = self.email, self.webhook
            shown = [dict(x, next=occurrences(x, now)) for x in self.windows]
        return {"email": dict({k: v for k, v in e.items() if k != "password"}, password_set=bool(e["password"])), "damaged": self.damaged, "zone": localtime.zone_name(now), "link": self.link, "details": self.details,
                "webhook": {"on": w["on"], "format": w["format"], "verify": w["verify"], "secret_set": bool(w["secret"]), "url_set": bool(w["url"]), "url_host": urlsplit(w["url"]).hostname if w["url"] else None},
                "formats": FORMATS, "security": SECURITY, "repeat": REPEAT, "windows": sorted(shown, key=lambda x: x["next"][0] if x["next"] else 0),
                "sites": [{"key": "site:%d" % r["id"], "name": r["name"]} for r in self.store.all("SELECT id, name FROM site ORDER BY name COLLATE NOCASE")] if self.store else [],
                "messages": self.store.all("SELECT id, created, channel, kind, title, tries, next, sent, error FROM message ORDER BY id DESC LIMIT 50") if self.store else []}

    def windows_now(self, now):
        """Maintenance that is going on, for the monitoring page."""
        with self.lock:
            found = [(w, occurrences(w, now)) for w in self.windows]
        return [{"name": w["name"], "start": o[0], "end": o[1], "targets": w["targets"]} for w, o in found if o and o[0] <= now]

    def maintenance(self, key, now):
        """The maintenance window in which this target is right now, with its end as "until", or None."""
        with self.lock:
            for w in self.windows:
                if not w["targets"] or key in w["targets"]:
                    o = occurrences(w, now)
                    if o and o[0] <= now:
                        return dict(w, until=o[1])
        return None

    def channels(self):
        return [n for n in ("email", "webhook") if getattr(self, n)["on"]]

    # --- deciding what to send ----------------------------------------------------------------------------------

    def hold(self, monitor, t, i, s, now):
        """Why no message is sent about this open problem yet, or None. Also notes the part that caused it."""
        if self.maintenance(t.key, now) or t.kind in VIRTUAL and i["planned"]:
            return "maintenance"
        if t.kind in ("device", "port") and not t.what["tell"]:
            return "not wanted"
        if self.rests(i, s, now):
            return "quiet"
        cause, early = monitor.blame(t, i, s)
        mind = monitor.mind
        if cause and s["outage_suppress"]:
            return "cause"
        if mind and i["kind"] == "down" and s["outage_suppress"] and mind.told(i):
            return "told"
        if mind and mind.deciding(t, i, s, now):
            return "undecided"
        if early:
            return "undecided"
        if now - i["start"] < s["alert_after"] * 60:
            return "waiting"
        return "often" if self.recent(t, now) >= s["alert_max"] else None

    def rests(self, i, s, now):
        """Do the quiet hours keep back messages about this problem right now?"""
        return bool(notices.quiet_until(s, now)) and not (s["quiet_urgent"] and i["kind"] == "down")

    def recent(self, t, now):
        return self.store.one("SELECT count(*) AS n FROM incident WHERE target = ? AND alerted > ?", t.id, now - 3600)["n"]

    def tick(self, monitor, s, now):
        """Collect what is worth a message; send it as one when nothing new was added for a moment, at the latest after a minute."""
        items, open_now = [], [(t, i) for t in monitor.targets.values() for i in (t.down, t.slow) if i]
        self.inbox(monitor, open_now, s, now)
        if not self.channels():
            self.waiting.clear()
            return
        for t, i in open_now:
            wanted = s["alert_down"] if i["kind"] == "down" else s["alert_slow"]
            if wanted and not i["alerted"] and not self.hold(monitor, t, i, s, now):
                items.append((t, i, "problem"))
            elif i["alerted"] and s["alert_remind"] and now - (i["reminded"] or i["alerted"]) >= s["alert_remind"] * 3600 and not self.maintenance(t.key, now) and not self.rests(i, s, now) and not monitor.cause(t, s)[0]:
                items.append((t, i, "reminder"))
        ended = self.store.all("SELECT i.*, t.key, t.name, t.kind AS part FROM incident i JOIN target t ON t.id = i.target WHERE i.alerted IS NOT NULL AND i.end IS NOT NULL AND i.recovered IS NULL")
        for i in ended:
            if i["cut"] or not s["alert_recovery"]:        # nobody saw it recover, or nobody wants to know
                self.store.write(("UPDATE incident SET recovered = ? WHERE id = ?", (now, i["id"])))
            elif monitor.mind and monitor.mind.unsettled(i, s, now):
                continue                                   # the rest of the incident is not over, or it comes and goes
            elif not self.rests(i, s, now):                # a message about it is sent when the quiet hours are over
                items.append((None, i, "recovered"))
        keys = {(i["id"], event) for _, i, event in items}
        self.waiting = {k: self.waiting.get(k, now) for k in keys}
        if not items or now - max(self.waiting.values()) < GROUP and now - min(self.waiting.values()) < 60:
            return
        out, steps, said = [], [], []
        for t, i, event in items:
            also = [x.name for x, j in open_now if event != "recovered" and x is not t and j["kind"] == "down" and i["kind"] == "down" and (j["cause"] == t.key or j["cid"] and j["cid"] == i["cid"])]
            if event == "recovered" and i.get("cid"):
                also = [p["name"] for p in self.store.parts(i["cid"]) if p["key"] != i["key"] and p["end"]]
            more = {}
            if monitor.mind and i["kind"] == "down" and i.get("cid") and event != "recovered":
                more = dict(zip(("head", "meaning"), monitor.mind.headline(self.store.one("SELECT * FROM cases WHERE id = ?", i["cid"]))), lines=monitor.mind.lines(i["cid"]))
                said.append((i["cid"], "Reminded people" if event == "reminder" else "Told people"))
            elif event == "recovered" and i.get("cid"):
                said.append((i["cid"], "Told people that it works again"))
            also = list(dict.fromkeys(also))
            also = also[:20] + ["%d more" % (len(also) - 20)] * (len(also) > 20)
            out.append(dict(more, **{"event": event, "kind": i["kind"], "part": t.kind if t else i["part"], "name": t.name if t else i["name"], "start": i["start"], "end": i["end"], "now": now, "also": also, "detail": i["detail"],
                        "held": event == "problem" and self.recent(t, now) + 1 >= s["alert_max"] > 1}))
            field = {"problem": "alerted", "reminder": "reminded", "recovered": "recovered"}[event]
            i[field] = now
            steps.append(("UPDATE incident SET %s = ? WHERE id = ?" % field, (now, i["id"])))
        out.sort(key=lambda x: (x["event"] == "recovered", ORDER[x["part"]], x["name"].lower()))
        title, body, facts = compose(out, socket.gethostname(), self.link, self.details)
        self.queue(out[0]["event"], title, body, now, facts, steps)
        for cid, text in said:
            incidents.event(self.store, cid, now, "message", "%s by %s." % (text, " and ".join(self.channels())))
        self.waiting.clear()

    def queue(self, kind, title, body, now, facts=(), steps=(), channels=None, quiet=None, to=()):
        """Put a message into the outbox, in the same transaction that marks what it is about. quiet: settings; then it waits for the end of the quiet hours. to: other people than usual get the email."""
        text = json.dumps(dict({"body": body, "facts": list(facts)}, **({"to": list(to)} if to else {})))
        begin = quiet and notices.quiet_until(quiet, now) or now
        self.store.write(*(list(steps) + [("INSERT INTO message (created, channel, kind, title, body, next) VALUES (?, ?, ?, ?, ?, ?)", (begin, c, kind, title, text, begin)) for c in (channels or self.channels())]))
        self.wake.set()

    def signature(self):
        """The end of every message: which NetMedic sent it."""
        return "\n\n" + source(self.link)

    def inbox(self, monitor, open_now, s, now):
        """Enter problems and their end into the notification center: one entry for one cause, and none during maintenance."""
        where = lambda i: {"site": int(i["key"][5:]) if i["part"] == "site" else 0, "device": int(i["key"].split(":")[1]) if i["part"] in ("device", "port") else None}
        causes = {i["id"]: monitor.blame(t, i, s) for t, i in open_now}
        for t, i in open_now:
            if i["noticed"] or self.maintenance(t.key, now) or t.kind in VIRTUAL and i["planned"] or any(causes[i["id"]]):        # something else is the cause, or it is too early to tell
                continue
            head, meaning = plain(i["kind"], t.kind, t.name)
            also = [x.name for x, j in open_now if x is not t and j["kind"] == "down" and (j["cause"] == t.key or j["cid"] and j["cid"] == i["cid"])] if i["kind"] == "down" else []
            if monitor.mind and i["kind"] == "down" and i["cid"]:
                head, meaning = monitor.mind.headline(self.store.one("SELECT * FROM cases WHERE id = ?", i["cid"]))
            also = also[:20] + ["%d more" % (len(also) - 20)] * (len(also) > 20)
            i["noticed"] = now
            notices.add(self.store, now, "outage" if i["kind"] == "down" else "slow", "problem" if i["kind"] == "down" else "attention", head, "%s Since %s.%s" % (meaning, when(i["start"]), " Also affected: %s." % ", ".join(also) if also else ""),
                        i["detail"], link="#/incidents/%d" % i["cid"] if i["cid"] else "#/monitor", tag="%s:%s" % (i["kind"], t.key), steps=[("UPDATE incident SET noticed = ? WHERE id = ?", (now, i["id"]))], **where({"key": t.key, "part": t.kind}))
        for i in self.store.all("SELECT i.*, t.key, t.name, t.kind AS part FROM incident i JOIN target t ON t.id = i.target WHERE i.cleared IS NULL AND i.end IS NOT NULL"):
            done = ("UPDATE incident SET cleared = ? WHERE id = ?", (now, i["id"]))
            if i["cut"] or i["planned"] or not i["noticed"] and (i["cause"] or i["kind"] != "down" or now - i["end"] > 3600):
                self.store.write(done)                     # nobody saw it end, or nothing was said about it
                continue
            notices.add(self.store, now, "recovered", "healthy", *again(i), link="#/incidents/%d" % i["cid"] if i["cid"] else "#/monitor", tag="end:%s:%s" % (i["kind"], i["key"]), steps=[done], **where(i))

    # --- delivering ---------------------------------------------------------------------------------------------

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def stop(self):
        self.stopping = True
        self.wake.set()

    def _run(self):
        while not self.stopping:
            try:
                self.deliver(time.time())
            except UserError:
                pass                                       # the history cannot be written now; the monitor reports it
            except Exception:
                journal.trouble("messages")
            self.wake.wait(20)
            self.wake.clear()

    def deliver(self, now):
        """Try every message that is due. Returns how many were sent."""
        sent = 0
        for m in self.store.all("SELECT * FROM message WHERE next IS NOT NULL AND next <= ? ORDER BY id LIMIT 20", now) if self.store else ():
            error = self.send(m["channel"], m["kind"], m["title"], m["body"], now - m["created"] > LATE)
            if error is None:
                sent += 1
                self.store.write(("UPDATE message SET sent = ?, next = NULL, error = NULL, tries = tries + 1 WHERE id = ?", (time.time(), m["id"])))
            else:
                again = None if now - m["created"] > GIVE_UP or not getattr(self, m["channel"])["on"] else now + RETRY[min(m["tries"], len(RETRY) - 1)]
                self.store.write(("UPDATE message SET next = ?, error = ?, tries = tries + 1 WHERE id = ?", (again, error, m["id"])))
        return sent

    def send(self, channel, kind, title, text, late=False):
        """Deliver one message now. None if it worked, else why not."""
        with self.lock:
            c = dict(getattr(self, channel))
        if not c["on"] and kind != "test":
            return "this channel was turned off"
        try:
            d = json.loads(text)
            body = ("This message is late, because it could not be sent earlier.\n\n" if late else "") + d["body"]
            if channel == "email":
                send_email(dict(c, to=d["to"]) if d.get("to") else c, title, body, d.get("report"), d.get("files") or ())
            else:
                send_webhook(c, title, body, d["facts"], socket.gethostname())
            return None
        except (OSError, smtplib.SMTPException, http.client.HTTPException, UserError, ValueError) as e:
            return why(e, c)

    def test(self, channel):
        """Send a test message now, with the stored settings."""
        if channel not in ("email", "webhook"):
            raise UserError("unknown channel")
        c = getattr(self, channel)
        if channel == "email" and not (c["host"] and c["sender"] and c["to"]) or channel == "webhook" and not c["url"]:
            raise UserError("save the settings of this channel first")
        body = "This is a test. Messages from NetMedic arrive here.\n\nSent from the NetMedic server %s." % socket.gethostname()
        error = self.send(channel, "test", "NetMedic: test message", json.dumps({"body": body, "facts": [{"event": "test"}]}))
        if error:
            raise UserError("The test message was not sent: %s." % error.rstrip("."))
