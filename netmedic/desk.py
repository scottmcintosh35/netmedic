"""The connection to Zoho Desk: tickets from incidents, devices, warnings and tests, and how far they are.

A ticket is made when somebody has read it and presses the button. Automatic tickets are off until an administrator turns them
on; they wait for a while, are kept back during maintenance, and belong together when the failures do. One incident gets one
ticket. NetMedic never closes a ticket and never deletes one.

Whatever cannot be sent now waits in connect.db. Every ticket carries a reference such as [NM-7F3A2C] in its subject, by which it
is found again when a connection broke at the wrong moment, so that nothing is made twice.
"""
import calendar
import html
import json
import os
import re
import secrets
import threading
import time
from urllib.parse import urlsplit

from . import journal, merakifind, profiles, tickettext, unify, workflows
from .connections import Refused, Service, Unsure, patience, request, without
from .core import UserError
from .devices import CATEGORIES
from .incidents import AGAIN
from .privacy import Redactor, safe_note

SERVER = "NETMEDIC_DESK_SERVER"                        # another address for tests, in the environment
REGIONS = [("com", "United States and others (zoho.com)", "accounts.zoho.com", "desk.zoho.com"), ("eu", "Europe (zoho.eu)", "accounts.zoho.eu", "desk.zoho.eu"), ("in", "India (zoho.in)", "accounts.zoho.in", "desk.zoho.in"),
           ("com.au", "Australia (zoho.com.au)", "accounts.zoho.com.au", "desk.zoho.com.au"), ("jp", "Japan (zoho.jp)", "accounts.zoho.jp", "desk.zoho.jp"), ("ca", "Canada (zohocloud.ca)", "accounts.zohocloud.ca", "desk.zohocloud.ca"),
           ("sa", "Saudi Arabia (zoho.sa)", "accounts.zoho.sa", "desk.zoho.sa")]
SCOPES = "Desk.tickets.READ,Desk.tickets.CREATE,Desk.tickets.UPDATE,Desk.basic.READ,Desk.agents.READ"
LEAST = [("outage", "Outages only"), ("problem", "Outages and urgent warnings, for example a power failure"), ("attention", "Outages and all warnings")]
ZABBIX = [(0, "None"), (3, "Average and higher"), (4, "High and higher"), (5, "Disaster only")]
FIELDS = [
    ("access", "on", "flag", False, "Use Zoho Desk", "", None),
    ("access", "region", "choice", "com", "Where your Zoho account is", "It is the end of the address that you see when you use Zoho Desk.", [r[:2] for r in REGIONS]),
    ("access", "client_id", "line", "", "Client ID", "Made at the API console of Zoho: Add Client > Self Client > Client Secret.", None),
    ("access", "client_secret", "secret", "", "Client secret", "Next to the client ID.", None),
    ("access", "code", "secret", "", "One-time code", "Only for the first time: Self Client > Generate Code, with the permissions shown above. It is valid for a few minutes, so save right after making it.", None),
    ("access", "refresh", "kept", "", "Access", "", None),
    ("new", "org", "pick", "", "Organization", "The choice appears after the first successful connection.", None),
    ("new", "department", "pick", "", "Department for new tickets", "", None),
    ("new", "email", "line", "", "Email address of the contact", "Zoho Desk needs a contact for every ticket. Zoho may send its usual messages about tickets to this address.", None),
    ("new", "contact", "line", "NetMedic", "Name of the contact", "Only used if Zoho Desk does not know the address yet.", None),
    ("new", "agent", "pick", "", "Assigned to", "Empty: the rules of Zoho Desk decide.", None),
    ("new", "category", "pick", "", "Category", "Empty: none.", "free"),
    ("new", "high", "pick", "", "Priority when something is down", "Empty: none.", "free"),
    ("new", "low", "pick", "", "Priority of everything else", "Empty: none.", "free"),
    ("new", "rules", "rules", [], "Rules", "The first rule that fits decides instead of the choices above.", None),
    ("text", "addresses", "flag", False, "Write internal addresses into tickets", "Without it, they are replaced by words such as PRIVATE-IP-1. Passwords and tokens are always taken out.", None),
    ("text", "attach", "flag", False, "Attach the report", "As a page without internal addresses, for incidents and tests. You can change it for each ticket.", None),
    ("text", "note", "flag", False, "Write a private note when the problem is over", "With the time and how long it lasted. The ticket stays open.", None),
    ("text", "every", "choice", 10, "Read the state of open tickets every", "", [(5, "5 minutes"), (10, "10 minutes"), (15, "15 minutes"), (30, "30 minutes"), (60, "1 hour")]),
    ("text", "widget", "flag", True, "Show open tickets on the start page", "", None),
    ("auto", "auto", "flag", False, "Create tickets automatically", "Only for what begins after you turn it on, and at most one ticket for each incident.", None),
    ("auto", "auto_least", "choice", "outage", "For", "", LEAST),
    ("auto", "auto_zabbix", "choice", 0, "Also for problems of Zabbix", "Only those that NetMedic has no incident for.", ZABBIX),
    ("auto", "auto_wait", "number", 10, "Only after so many minutes", "What is over before gets no ticket.", (1, 1440)),
    ("auto", "auto_group", "number", 15, "Put failures at one location into one ticket if they come within so many minutes", "0: a ticket for each. Failures of the same device always belong together.", (0, 240)),
    ("auto", "auto_many", "number", 5, "At most so many tickets in one hour", "What comes on top is added to the newest one.", (1, 60)),
    ("auto", "auto_sites", "flag", False, "Also for incidents of other locations", "Leave it off if NetMedic makes tickets there by itself.", None),
    ("auto", "skip_devices", "numbers", [], "Never for these devices", "", None),
    ("auto", "skip_parts", "picks", [], "Never for these services", "", None),
    ("auto", "skip_places", "picks", [], "Never for these locations", "", None),
    ("auto", "auto_since", "kept", 0, "Since", "", None),
]
GROUPS = [("access", "Signing in", "NetMedic uses OAuth 2.0: it gets an access of its own that you can take back in Zoho at any time."), ("new", "New tickets", ""), ("text", "What is written and read", ""),
          ("auto", "Automatic tickets", "Off until you turn it on. Nothing is sent during maintenance, and before sending, NetMedic checks once more whether the problem is still there.")]
BY = [("place", "Location"), ("department", "Department"), ("kind", "Kind of device")]
STATES = {"waiting": "Waiting to be sent", "sending": "Being sent", "unsure": "Not known yet whether it arrived", "there": "", "failed": "Zoho Desk refused it", "dropped": "Not sent, because it was over before", "withdrawn": "Withdrawn", "gone": "No longer in Zoho Desk"}
LIVE = "('waiting', 'sending', 'unsure', 'there')"
WIDE, PAGE, STUCK, TELL = 5, 50, 180, 300              # so many separate failures at once are one widespread outage; rows; seconds until "sending" has failed; between two notes about more failures
WAIT = [60, 120, 300, 600, 1800, 3600]
WORDS = {"INVALID_OAUTH": "Zoho Desk does not accept the access any more; make a new one-time code", "UNAUTHORIZED": "Zoho Desk does not accept the access; make a new one-time code", "SCOPE_MISMATCH": "the access lacks a permission; make the one-time code again with all the permissions shown in the settings",
         "OAUTH_ORG_MISMATCH": "the access belongs to another organization than the chosen one", "FORBIDDEN": "the Zoho user behind this access may not do that", "LICENSE_ACCESS_LIMITED": "the edition of your Zoho Desk does not allow that", "URL_NOT_FOUND": "Zoho Desk no longer has this entry"}
OAUTH = {"invalid_client": "Zoho does not know this client ID. Is the right region chosen?", "invalid_client_secret": "the client secret does not belong to this client ID", "invalid_code": "the one-time code is no longer valid. It can be used once, and only for a few minutes; make a new one",
         "access_denied": "Zoho asks to wait, because it was asked for access too often"}


def _json(text):
    return unify.stored_json(text)


class Desk(Service):
    name, title, fields, groups, writes, where = "desk", "Zoho Desk", FIELDS, GROUPS, True, ("region", "client_id")

    def __init__(self, links):
        self.token, self.traded, self.rest, self.working, self.work_due, self.asking, self.hand = ("", 0.0, ""), {}, 0.0, False, 0.0, threading.Lock(), threading.RLock()
        super().__init__(links)                            # token: (the access token, valid until, for which refresh token); rest: until when Zoho wants to be left alone

    # --- settings

    needs = {"on": ("client_secret", "refresh")}

    def restore(self, stored):
        if stored and stored.get("auto"):
            stored = dict(stored, auto_since=time.time())  # what is old already gets no automatic ticket
        super().restore(stored)

    def check(self, s):
        if s["on"]:
            if not (s["client_id"] and s["client_secret"]):
                raise UserError("Zoho Desk needs the client ID and the client secret")
            if not (s["refresh"] or s["code"]):
                raise UserError("enter a one-time code, so that NetMedic gets its access")
            if not re.match(r"^[^\s@]+@[^\s@]+\.[^\s@]+$", s["email"]):
                raise UserError("enter the email address of the contact for the tickets")
        for r in s["rules"]:
            if set(r) != {"by", "is", "agent", "priority", "category"} or r["by"] not in dict(BY) or not r["is"].strip() or not (r["agent"] or r["priority"] or r["category"]):
                raise UserError("a rule needs a condition and at least one thing to set")
        return s

    def save(self, data):
        with self.lock:
            s = self.cleaned(data)
            if s["code"]:
                s["refresh"], s["code"] = self.trade(s), ""
            if s["auto"] and not (self.set["auto"] and s["auto_since"]):
                s["auto_since"] = time.time()
            new = s["on"] and s["refresh"] and (s["refresh"] != self.set["refresh"] or s["org"] != self.set["org"] or not s["department"])
            self.keep(s)
            if new:                                        # so that the page can offer the departments at once
                s = dict(s)
                try:
                    self.read_lists(s, time.time())
                except UserError as e:
                    journal.note("Zoho Desk", without(e, *self.hidden(s)), "warning")          # the state shows it after the next round
                self.keep(s)

    def hidden(self, s):
        return [s["client_secret"], s["refresh"], s["code"], self.token[0]]

    def moved(self):
        db = self.links.db
        db.write(("UPDATE ticket SET state = 'withdrawn', next = NULL, error = 'The connection was changed before it was sent' WHERE state IN ('waiting', 'sending')", ()))
        self.token = ("", 0.0, "")
        super().moved()

    def known(self, kind):
        """[[value, name]] of what was read from Zoho Desk."""
        return [[r["ref"], r["name"]] for r in self.links.db.all("SELECT ref, name FROM remote WHERE service = 'desk' AND kind = ? ORDER BY name COLLATE NOCASE", kind)] if self.links.used() else []

    def _places(self):
        store = self.links.monitor.store
        found = {d["location"] for d in store.all("SELECT DISTINCT location FROM device WHERE location != ''")} if store else set()
        return [[p, p] for p in sorted(found | {n for n in self.links.monitor.names().values() if n}, key=str.lower)]

    def picks(self, key):
        if key in ("org", "department", "agent", "category"):
            return self.known(key)
        if key in ("high", "low"):
            return self.known("priority") or [[p, p] for p in ("High", "Medium", "Low")]
        if key == "skip_parts":
            return [[t.key, t.name] for t in sorted(self.links.monitor.targets.values(), key=lambda t: t.name.lower()) if t.kind in ("gateway", "internet", "dns", "service")]
        if key == "skip_places":
            return self._places()
        if key == "rules":
            store = self.links.monitor.store
            return {"by": BY, "place": self._places(), "department": [[d["department"]] * 2 for d in store.all("SELECT DISTINCT department FROM device WHERE department != '' ORDER BY department COLLATE NOCASE")] if store else [], "kind": CATEGORIES, "agent": self.known("agent"), "priority": self.picks("high"), "category": self.known("category")}
        return []

    def view(self):
        return dict(super().view(), scopes=SCOPES, connected=bool(self.set["refresh"]))

    # --- talking to it

    def servers(self, s):
        test = os.environ.get(SERVER)
        r = next(r for r in REGIONS if r[0] == s["region"])
        return (test, test) if test else ("https://" + r[2], "https://" + r[3])

    def oauth(self, s, **form):
        """One request to the server that gives access."""
        try:
            status, headers, answer = request(self.servers(s)[0] + "/oauth/v2/token", form=dict({"client_id": s["client_id"], "client_secret": s["client_secret"]}, **form))
        except Unsure as e:
            raise UserError(str(e))                        # nothing was written to Zoho Desk by this
        answer = answer if isinstance(answer, dict) else {}
        if status == 200 and answer.get("access_token"):
            return answer
        code = str(answer.get("error") or "").lower().replace(" ", "_")
        if status == 429 or code == "access_denied":
            raise Refused(OAUTH["access_denied"], 429, patience(headers) or 600, code)
        if status >= 500:
            raise UserError("the server that gives access to Zoho has a fault (status %d)" % status)
        raise Refused(OAUTH.get(code) or "Zoho did not give access: %s" % (without(code, *self.hidden(s)) or "status %d" % status), status, None, code)

    def trade(self, s):
        """The one-time code becomes the access that stays. It works only once, so the test and the saving share the result."""
        if s["code"] not in self.traded:
            got = self.oauth(s, grant_type="authorization_code", code=s["code"])
            if not got.get("refresh_token"):
                raise UserError("Zoho gave no lasting access. Make the code at Self Client > Generate Code")
            self.traded = {s["code"]: got["refresh_token"]}
            self.token = (got["access_token"], time.monotonic() + 3000, got["refresh_token"])
        return self.traded[s["code"]]

    def access(self, s, fresh=False):
        """A token that is valid now. It is kept only in memory."""
        with self.asking:
            token, until, belongs = self.token
            if fresh or belongs != s["refresh"] or until <= time.monotonic():
                got = self.oauth(s, grant_type="refresh_token", refresh_token=s["refresh"])
                try:
                    seconds = float(got.get("expires_in") or 3600)
                except (TypeError, ValueError):
                    seconds = 3600.0
                self.token = (got["access_token"], time.monotonic() + max(30.0, min(seconds, 3600.0) - 300), s["refresh"])
            return self.token[0]

    def call(self, method, path, query=None, data=None, body=None, kind=None, s=None, org=True):
        """One request to Zoho Desk. Raises Refused with an explanation when it says no."""
        s = s or self.set
        if not s["refresh"]:
            raise UserError("NetMedic has no access to Zoho Desk yet; enter a one-time code in the settings")
        if s is self.set and time.monotonic() < self.rest:
            raise Refused("Zoho Desk asked to wait, because there were too many requests", 429, self.rest - time.monotonic(), "TOO_MANY_REQUESTS")
        url = self.servers(s)[1] + "/api/v1" + path + ("?" + "&".join("%s=%s" % x for x in query) if query else "")
        for again in (False, True):
            token = self.access(s, again)
            status, headers, answer = request(url, method=method, data=data, body=body, kind=kind, headers=dict({"Authorization": "Zoho-oauthtoken " + token}, **({"orgId": s["org"]} if org else {})))
            code = str(answer.get("errorCode") or "") if isinstance(answer, dict) else ""
            if not (status == 401 and code in ("INVALID_OAUTH", "UNAUTHORIZED", "")) or again:
                break
        if 200 <= status < 300:
            if isinstance(answer, dict) or status == 204:                                    # 204: there is nothing
                return answer or {}
            raise (Refused if method == "GET" else Unsure)("%s does not answer like Zoho Desk" % urlsplit(url).hostname)
        wait = patience(headers)
        if status == 429:
            wait = wait or 60
            self.rest = time.monotonic() + wait
            raise Refused("Zoho Desk asks to wait, because there were too many requests", 429, wait, code)
        said = answer.get("message") if isinstance(answer, dict) else ""
        wrong = ", ".join(str(x.get("fieldName", "")).strip("/") for x in answer.get("errors") or [] if isinstance(x, dict)) if isinstance(answer, dict) and isinstance(answer.get("errors"), list) else ""
        words = WORDS.get(code) or ("Zoho Desk does not accept: %s" % wrong if wrong else "Zoho Desk says: %s" % said if said else "Zoho Desk answers with status %d" % status)
        raise Refused(without(words, token, *self.hidden(s)), status, wait, code)

    def rows(self, path, s, query=(), org=True):
        got = self.call("GET", path, query, s=s, org=org)
        found = got.get("data", got.get("teams", None if got else []))
        if not isinstance(found, list) or any(not isinstance(x, dict) or not x for x in found):
            raise Refused("Zoho Desk sent a list that NetMedic does not understand")          # never take it for an empty one: a ticket could be made twice
        return found

    def read_lists(self, s, now):
        """Organizations, departments, technicians and what a ticket can have. Fills in what is clear without asking anybody."""
        orgs = [(str(o["id"]), o.get("companyName") or o.get("portalName") or str(o["id"]), bool(o.get("isDefault"))) for o in self.rows("/organizations", s, org=False)]
        if not orgs:
            raise UserError("the Zoho user behind this access has no Zoho Desk")
        if s["org"] not in [o[0] for o in orgs]:
            s["org"], s["department"] = next((o[0] for o in orgs if o[2]), orgs[0][0]), ""
        parts = [(str(d["id"]), str(d.get("name") or d["id"]), bool(d.get("isDefault"))) for d in self.rows("/departments", s, [("isEnabled", "true"), ("limit", 200)])]
        if s["department"] not in [d[0] for d in parts]:
            s["department"] = next((d[0] for d in parts if d[2] or len(parts) == 1), "")
        found = {"org": orgs, "department": parts, "agent": [], "priority": [], "category": []}
        try:
            found["agent"] = [(str(a["id"]), " ".join(x for x in (a.get("firstName"), a.get("lastName")) if x) or a.get("emailId") or str(a["id"])) for a in self.rows("/agents", s, [("status", "ACTIVE"), ("limit", 200)] + ([("departmentIds", s["department"])] if s["department"] else []))]
        except Refused as e:                               # not needed: tickets then go to nobody in particular
            if e.status == 429:
                raise
        try:
            for f in self.rows("/organizationFields", s, [("module", "tickets")] + ([("departmentId", s["department"])] if s["department"] else [])):
                key = {"priority": "priority", "category": "category"}.get(str(f.get("apiName") or f.get("name") or "").lower())
                if key:
                    found[key] = [(v, v) for v in (str(x.get("value") if isinstance(x, dict) else x) for x in f.get("allowedValues") or []) if v and v != "-None-"]
        except Refused as e:
            if e.status == 429:
                raise
        self.links.db.write(("DELETE FROM remote WHERE service = 'desk'", ()), *[("INSERT OR REPLACE INTO remote VALUES ('desk', ?, ?, ?, '{}', ?)", (kind, x[0], safe_note(str(x[1]))[:200], now)) for kind, xs in found.items() for x in xs])

    # --- in the background

    def round(self, now):
        old = self.links.db.one("SELECT * FROM service WHERE name = 'desk'") or {}
        info, s = _json(old.get("info")), dict(self.set)
        if not info.get("lists_at") or not 0 <= now - info["lists_at"] < 86400 or not old.get("next"):
            self.read_lists(s, now)
            info["lists_at"] = now
            if (s["org"], s["department"]) != (self.set["org"], self.set["department"]):
                with self.lock:
                    self.keep(dict(self.set, org=s["org"], department=s["department"]))
        if not self.set["department"]:
            raise UserError("choose the department for new tickets in the settings")
        if not self.read_states(now):                      # is the access still good?
            self.rows("/organizations", self.set, org=False)
        name = lambda kind, v: next((t for k, t in self.known(kind) if k == v), "")
        return dict(info, org=name("org", s["org"]), department=name("department", s["department"]), open=self.links.db.one("SELECT count(*) AS n FROM ticket WHERE state = 'there' AND closed = 0")["n"])

    def read_states(self, now):
        """How far the tickets are. Closed ones are looked at once a day for a week, because they can be opened again. Returns how many were read."""
        n = 0
        for t in self.links.db.all("SELECT * FROM ticket WHERE state = 'there' AND (closed = 0 OR ifnull(changed, created) > ? AND ifnull(checked, 0) < ?) ORDER BY checked LIMIT 60", now - 7 * 86400, now - 86400):
            if _json(t["data"]).get("org") == self.set["org"]:
                self.look_at(t, now)
                n += 1
        return n

    def look_at(self, t, now):
        try:
            got = self.call("GET", "/tickets/" + t["ref"], [("include", "assignee")])
            if str(got.get("id")) != t["ref"]:
                raise Refused("Zoho Desk sent something else instead of the ticket")
        except Refused as e:
            if e.status != 404:
                raise
            self.links.db.write(("UPDATE ticket SET state = 'gone', closed = 1, checked = ? WHERE id = ?", (now, t["id"])))
            return self.log(t["id"], now, "Zoho Desk", "Gone", "The ticket is no longer in Zoho Desk.")
        self.take(t, got, now)

    def take(self, t, got, now):
        """What Zoho Desk says about a ticket. Changes are written into its history."""
        text = lambda v: safe_note(str(v or ""))[:200]
        person = got.get("assignee") if isinstance(got.get("assignee"), dict) else {}
        agent = text(" ".join(x for x in (person.get("firstName"), person.get("lastName")) if x) or dict(self.known("agent")).get(str(got.get("assigneeId"))) or "")
        new = {"status": text(got.get("status")), "priority": text(got.get("priority")), "assignee": agent, "closed": int(str(got.get("statusType") or got.get("status")).lower() == "closed")}
        url = str(got.get("webUrl") or t["url"] or "")
        url = url if re.match(r"^https://[\w.-]+/[^\s\"'<>]*$", url) or os.environ.get(SERVER) and url.startswith(os.environ[SERVER]) else ""
        self.links.db.write(("UPDATE ticket SET ref = ?, number = ?, url = ?, subject = ?, status = ?, priority = ?, assignee = ?, closed = ?, changed = ?, checked = ? WHERE id = ?",
                             (t["ref"] or str(got["id"]), text(got.get("ticketNumber") or t["number"]), url[:1000], text(got.get("subject") or t["subject"]), new["status"], new["priority"], new["assignee"], new["closed"], _time(got.get("modifiedTime")) or t["changed"] or now, now, t["id"])))
        if t["status"] is not None:
            for key, word in (("status", "Status"), ("priority", "Priority"), ("assignee", "Assigned to")):
                if (t[key] or "") != new[key]:
                    self.log(t["id"], now, "Zoho Desk", word, "%s, before: %s" % (new[key] or "nobody" if key == "assignee" else new[key] or "none", t[key] or ("nobody" if key == "assignee" else "none")))

    def also(self, now):
        """The queue is looked at more often than the states are read."""
        if not self.working and self.work_due <= time.monotonic():
            self.working, self.work_due = True, time.monotonic() + 15
            self.links.submit(self.work)

    def work(self, now=None):
        """Automatic tickets, what waits to be sent, and notes about the end of a problem. Never raises."""
        now = now or time.time()
        try:
            if self.set["auto"]:
                self.look(now)
            for t in self.links.db.all("SELECT * FROM ticket WHERE state IN ('waiting', 'unsure', 'sending') ORDER BY id"):
                if time.monotonic() < self.rest:
                    return
                if t["state"] == "sending" and now - (t["checked"] or t["created"]) > STUCK:          # NetMedic was stopped at that moment
                    t["state"] = "unsure"
                if t["state"] != "sending" and (t["next"] or 0) <= now and not (self.find(t, now) if t["state"] == "unsure" else self.send(t["id"], now)):
                    return                                 # Zoho Desk cannot be reached: the others would not arrive either
            if self.set["note"]:
                self.recovered(now)
            for t in self.links.db.all("SELECT * FROM ticket WHERE state = 'there' AND next <= ? ORDER BY id LIMIT 50", now):
                if time.monotonic() < self.rest or not self.follow(t, now):
                    return
        except UserError as e:
            journal.note("Zoho Desk", without(e, *self.hidden(self.set)), "warning")
        except Exception:
            journal.trouble("Zoho Desk")
        finally:
            self.working = False

    # --- the tickets in connect.db

    def log(self, tid, now, who, action, text):
        self.links.db.write(("INSERT INTO ticket_log (ticket, time, who, action, text) VALUES (?, ?, ?, ?, ?)", (tid, now, who, action, safe_note(text)[:4000])))

    def wrote(self, t, now, who, action, text, ok=True, detail=""):
        """What was sent to Zoho Desk stands in the history of the ticket, in the list of changes, and in the access log."""
        target = "%s%s" % ("#%s " % t["number"] if t["number"] else "", t["subject"])
        self.log(t["id"], now, who, action if ok else action + ": failed", text if ok else "%s\n%s" % (detail, text))
        self.links.db.note(now, "desk", who, action, target, None, text, ok, detail)
        if ok:
            self.links.audit("data", action + " in Zoho Desk", who, target)

    def one(self, tid):
        t = self.links.db.one("SELECT * FROM ticket WHERE id = ?", tid) if self.links.used() else None
        if not t:
            raise UserError("that ticket no longer exists")
        return t

    def put(self, tid, **values):
        data = values.pop("data", None)
        if data is not None:
            values["data"] = json.dumps(data)
        self.links.db.write(("UPDATE ticket SET %s WHERE id = ?" % ", ".join(k + " = ?" for k in values), tuple(values.values()) + (tid,)))

    def about(self, tid, things, now):
        """Write down what a ticket is about. What was over when it was made needs no note about its end."""
        rows = {}
        for f in things:
            rows[f["kind"], f["ref"]] = now if f["end"] else None
            for x in f["also"]:
                rows.setdefault(x, None)
            for d in f["devices"]:
                rows.setdefault(("device", str(d)), None)
        self.links.db.write(*[("INSERT OR IGNORE INTO ticket_about VALUES (?, ?, ?, ?)", (tid, k, r, noted)) for (k, r), noted in rows.items()])

    def about_any(self, pairs, live=True):
        """The tickets about any of these things, the newest first."""
        if not pairs or not self.links.used():
            return []
        pairs = sorted(pairs)[:200]
        return self.links.db.all("SELECT * FROM ticket WHERE id IN (SELECT ticket FROM ticket_about WHERE (kind, ref) IN (VALUES %s))%s ORDER BY id DESC LIMIT 50" % (", ".join("(?, ?)" for _ in pairs), " AND closed = 0 AND state IN " + LIVE if live else ""), *[v for p in pairs for v in p])

    @staticmethod
    def same(f):
        """The things that would be the same trouble as this one."""
        return ({(f["kind"], f["ref"])} | f["also"]) if f["kind"] != "device" else set()

    def names(self):
        return [workflows.split_target(s["address"])[0] for s in profiles.load(self.links.data).values()]

    def decide(self, f):
        """(technician, priority, category) for a ticket about this."""
        s, given = self.set, {"place": f["place"], "department": f["department"], "kind": f["category"]}
        rule = next((r for r in s["rules"] if given[r["by"]] and given[r["by"]].lower() == r["is"].strip().lower()), {})
        return rule.get("agent") or s["agent"], rule.get("priority") or s["high" if f["severity"] == "problem" else "low"], rule.get("category") or s["category"]

    # --- a ticket by hand

    def draft(self, kind, ref, now, run=None):
        """What a ticket about this would say. Nothing is sent."""
        self.ready()
        f = tickettext.facts(self.links, kind, ref, now, run)
        subject, text = tickettext.compose(self.links, [f], now, self.set["addresses"], self.names())
        agent, priority, category = self.decide(f)
        same = self.about_any(self.same(f))
        return {"now": now, "kind": kind, "ref": ref, "title": f["title"], "mark": "NM-" + secrets.token_hex(3).upper(), "subject": subject, "text": text, "agent": agent, "priority": priority, "category": category, "email": self.set["email"], "report": kind in ("case", "run"), "attach": self.set["attach"],
                "same": [self.shown(t) for t in same], "others": [self.shown(t) for t in self.about_any({("device", str(d)) for d in f["devices"]}) if t["id"] not in [x["id"] for x in same]], "choices": {"agent": self.known("agent"), "priority": self.picks("high"), "category": self.known("category")},
                "department": next((t for k, t in self.known("department") if k == self.set["department"]), ""), "hides": not self.set["addresses"]}

    def ready(self):
        if not self.on:
            raise UserError("the connection to Zoho Desk is turned off")
        if not (self.set["refresh"] and self.set["org"] and self.set["department"]):
            raise UserError("the connection to Zoho Desk is not complete: choose the department in the settings")

    def create(self, who, body, now, run=None):
        """Somebody has read a ticket and wants it sent. Returns its number here."""
        self.ready()
        diagnostic = None
        if isinstance(body, dict) and "terminal" in body:
            body = body.copy()
            diagnostic = self.diagnostics(body.pop("terminal"))
            if body.get("kind") != "device":
                raise UserError("Invalid diagnostic attachment.")
        if not isinstance(body, dict) or set(body) != {"kind", "ref", "mark", "subject", "text", "agent", "priority", "category", "email", "attach"} or not isinstance(body["attach"], bool) or any(not isinstance(v, str) for k, v in body.items() if k != "attach") or not re.match(r"^NM-[0-9A-F]{6}$", body["mark"]):
            raise UserError("bad request")
        subject, text = " ".join(safe_note(body["subject"]).split()), safe_note(body["text"]).strip()
        if not subject or len(subject) > 230 or not text or len(text) > 30000:
            raise UserError("a ticket needs a subject of at most 230 characters and a description")
        if not re.match(r"^[^\s@]+@[^\s@]+\.[^\s@]+$", body["email"].strip()) or len(body["email"]) > 200:
            raise UserError("enter the email address of the contact")
        if body["agent"] and body["agent"] not in [a[0] for a in self.known("agent")] or any(len(body[k]) > 200 for k in ("priority", "category")):
            raise UserError("bad request")
        with self.hand:
            old = self.links.db.one("SELECT id FROM ticket WHERE mark = ?", body["mark"])
            if old:
                return old["id"]                           # the button was pressed twice
            f = tickettext.facts(self.links, body["kind"], body["ref"], now, run)
            there = self.about_any(self.same(f))
            if there:
                raise UserError("there is a ticket about this already: %s" % ("#" + there[0]["number"] if there[0]["number"] else there[0]["subject"]))
            data = {"org": self.set["org"], "main": [[f["kind"], f["ref"]]], "names": {"%s:%s" % (f["kind"], f["ref"]): f["title"]}, "body": self.body(subject, body["mark"], text, body["agent"], body["priority"].strip(), body["category"].strip(), body["email"].strip()), "text": text}
            if diagnostic:
                data["report"] = ("guided-terminal.html", diagnostic)
            elif body["attach"]:
                data["report"] = tickettext.report_of(self.links, f["kind"], f["ref"], now, run, self.names())
            tid = self.links.db.write(("INSERT INTO ticket (mark, subject, state, auto, created, who, data) VALUES (?, ?, 'waiting', 0, ?, ?, ?)", (body["mark"], subject, now, who, json.dumps(data))))
            self.about(tid, [f], now)
        try:
            self.send(tid, now, by_hand=True)
        except UserError:
            self.links.db.write(("DELETE FROM ticket WHERE id = ?", (tid,)), ("DELETE FROM ticket_about WHERE ticket = ?", (tid,)), ("DELETE FROM ticket_log WHERE ticket = ?", (tid,)))
            raise                                          # it was refused: somebody corrects the text and tries again
        return tid

    def body(self, subject, mark, text, agent, priority, category, email):
        """A ticket as Zoho Desk wants it. Its description is a page, so nothing in the text may act as one."""
        out = {"subject": "%s [%s]" % (subject, mark), "departmentId": self.set["department"], "contact": {"lastName": self.set["contact"] or "NetMedic", "email": email}, "description": html.escape(text).replace("\n", "<br>")}
        return dict(out, **{k: v for k, v in (("assigneeId", agent), ("priority", priority), ("category", category)) if v})

    def later(self, t, e, now, state):
        """Try again after a while. A clear answer of Zoho Desk says how long."""
        tries = t["tries"] + 1
        self.put(t["id"], state=state, tries=tries, next=now + max(getattr(e, "wait", None) or 0, WAIT[min(tries, len(WAIT)) - 1]), error=without(e, *self.hidden(self.set)))

    def send(self, tid, now, by_hand=False):
        """Send a waiting ticket. Returns False if Zoho Desk cannot be reached now. by_hand: raise the error if it was refused for good."""
        with self.hand:
            t = self.one(tid)
            if t["state"] != "waiting":
                return True
            if t["auto"] and not self.renew(t, now):
                return True
            t = self.one(tid)
            self.put(tid, state="sending", checked=now)
        try:
            got = self.call("POST", "/tickets", data=_json(t["data"])["body"])
            if not got.get("id"):
                raise Unsure("Zoho Desk did not say which ticket it made")
        except Unsure as e:
            self.later(t, e, now, "unsure")
            return False
        except Refused as e:
            if e.status >= 500:                            # it may have been made all the same
                self.later(t, e, now, "unsure")
                return False
            if e.status == 429 or e.status in (401, 403) and not by_hand or e.status == 400 and e.code in OAUTH and not by_hand:
                self.later(t, e, now, "waiting")
                return False
            self.put(tid, state="failed", next=None, error=without(e, *self.hidden(self.set)))
            if by_hand:
                raise
            self.wrote(t, now, t["who"], "Ticket created", t["subject"], False, str(e))
            return True
        except UserError as e:
            self.later(t, e, now, "waiting")
            return False
        self.arrived(t, got, now)
        return True

    def arrived(self, t, got, now):
        data = _json(t["data"])
        text = data.get("body", {}).get("subject", t["subject"])
        data.pop("body", None)
        self.put(t["id"], state="there", error=None, tries=0, next=now if data.get("report") or data.get("tell") else None, data=data)
        self.take(dict(t, status=None), dict(got, subject=got.get("subject") or text), now)
        self.wrote(self.one(t["id"]), now, t["who"], "Ticket created", data.get("text") or "")
        if data.get("report"):
            self.follow(self.one(t["id"]), now)

    def find(self, t, now):
        """The connection broke while a ticket was sent. Is it there? Only when it is certainly not, it is sent again."""
        try:
            got = next((x for x in self.rows("/tickets", self.set, [("departmentIds", self.set["department"]), ("sortBy", "-createdTime"), ("limit", 100)]) if "[%s]" % t["mark"] in str(x.get("subject"))), None)
        except UserError as e:
            self.later(t, e, now, "unsure")
            return False
        data = _json(t["data"])
        if got:
            self.arrived(t, got, now)
        elif data.get("missed"):
            self.put(t["id"], state="waiting", next=now, data=dict(data, missed=False))
        else:                                              # once more, after a while
            self.put(t["id"], state="unsure", next=now + 120, data=dict(data, missed=True))
        return True

    def link(self, who, kind, ref, number, now, run=None):
        """This belongs to a ticket that is in Zoho Desk already."""
        self.ready()
        if not isinstance(number, str) or not re.match(r"^#?\d{1,18}$", number.strip()):
            raise UserError("enter the number of the ticket, for example 1234")
        number = number.strip().lstrip("#")
        f = tickettext.facts(self.links, kind, ref, now, run)
        got = next((x for x in self.rows("/tickets/search", self.set, [("ticketNumber", number), ("limit", 10)]) if str(x.get("ticketNumber")) == number), None)
        if not got:
            raise UserError("Zoho Desk has no ticket #%s, or this access may not see it" % number)
        with self.hand:
            t = self.links.db.one("SELECT * FROM ticket WHERE ref = ?", str(got["id"]))
            tid = t["id"] if t else self.links.db.write(("INSERT INTO ticket (ref, mark, subject, state, created, who, data) VALUES (?, ?, ?, 'there', ?, ?, ?)", (str(got["id"]), "zoho:%s" % got["id"], str(got.get("subject") or "")[:200], now, who, json.dumps({"org": self.set["org"]}))))
            t = self.one(tid)
            data = _json(t["data"])
            data["main"] = data.get("main", []) + [x for x in [[f["kind"], f["ref"]]] if x not in data.get("main", [])]
            data["names"] = dict(data.get("names", {}), **{"%s:%s" % (f["kind"], f["ref"]): f["title"]})
            self.put(tid, data=data)
            self.about(tid, [f], now)
        self.look_at(self.one(tid), now)
        self.log(tid, now, who, "Linked", f["title"])
        self.links.audit("data", "Linked with a ticket in Zoho Desk", who, "#%s: %s" % (number, f["title"]))
        return tid

    def note(self, who, tid, text, now):
        """A private note of a technician."""
        self.ready()
        t = self.one(tid)
        if not isinstance(text, str) or not text.strip() or len(text) > 10000:
            raise UserError("write a text of at most 10000 characters")
        if t["state"] != "there":
            raise UserError("this ticket is not in Zoho Desk")
        text = safe_note("".join(c for c in text if c >= " " or c == "\n").strip())
        try:
            self.comment(t, "%s\n\n(%s, NetMedic)" % (text, who))
        except UserError as e:
            self.wrote(t, now, who, "Private note", text, False, ("It is not known whether this arrived. " if isinstance(e, Unsure) else "") + str(e))
            raise
        self.wrote(t, now, who, "Private note", text)

    def diagnostics(self, value):
        """Results of the guided terminal as a page: without passwords and internal addresses, and with nothing in it that acts."""
        if not isinstance(value, str) or not 0 < len(value) <= 16000:
            raise UserError("Invalid diagnostic attachment.")
        return "<meta charset=utf-8><h1>Guided diagnostics</h1><pre>" + html.escape(Redactor(self.names(), internal=True)(safe_note(value))) + "</pre>"

    def attach(self, who, tid, value, now):
        """Results of the guided terminal for a ticket that is there already; the contact does not see them."""
        self.ready()
        t, page = self.one(tid), self.diagnostics(value)
        if t["state"] != "there":
            raise UserError("this ticket is not in Zoho Desk")
        name = "guided-terminal-%s.html" % time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
        try:
            self.upload(t, name, page)
        except UserError as e:
            self.wrote(t, now, who, "Diagnostics attached", name, False, ("It is not known whether this arrived. " if isinstance(e, Unsure) else "") + str(e))
            raise
        self.wrote(t, now, who, "Diagnostics attached", name)

    def comment(self, t, text):
        self.call("POST", "/tickets/%s/comments" % t["ref"], data={"content": text[:30000], "isPublic": False, "contentType": "plainText"})

    def withdraw(self, who, tid, now):
        with self.hand:
            if self.one(tid)["state"] not in ("waiting", "failed"):
                raise UserError("this ticket has been sent already")
            self.put(tid, state="withdrawn", next=None, error=None)
        self.log(tid, now, who, "Withdrawn", "It is not sent.")
        self.links.audit("data", "Waiting ticket withdrawn", who, self.one(tid)["subject"])

    # --- what follows after a ticket was made: the report, more failures, and the end

    def follow(self, t, now):
        """Do what is still to be done for a ticket. Returns False if Zoho Desk cannot be reached now."""
        data = _json(t["data"])
        for key, action in (("report", "Report attached"), ("tell", "Note about more failures"), ("over", "Note about the recovery")):
            if not data.get(key):
                continue
            if t["closed"] and key != "report":            # somebody has closed it: a note would only stir it up
                data.pop(key)
                continue
            if key == "tell" and now - data.get("told", 0) < TELL:
                self.put(t["id"], next=data["told"] + TELL, data=data)
                return True
            text = {"report": lambda: data["report"][0], "tell": lambda: "Also affected:\n" + "\n".join("- " + x for x in data["tell"][:50]), "over": lambda: data["over"]}[key]()
            try:
                if key == "report":
                    self.upload(t, *data["report"])
                else:
                    self.comment(t, text)
                self.wrote(t, now, "NetMedic" if key != "report" else t["who"], action, text)
            except UserError as e:
                if not isinstance(e, Unsure) and (not isinstance(e, Refused) or e.status in (401, 429) or e.status >= 500 or e.code in OAUTH):
                    self.put(t["id"], data=data)
                    self.later(t, e, now, "there")
                    return False
                self.wrote(t, now, "NetMedic", action, text, False, ("It is not known whether this arrived. " if isinstance(e, Unsure) else "") + str(e))
            data.pop(key)
            if key == "tell":
                data["told"] = now
        self.put(t["id"], next=None, error=None, tries=0, data=data)
        return True

    def upload(self, t, name, page):
        """Attach a file, not visible for the contact."""
        edge = "netmedic-" + secrets.token_hex(12)
        body = ("--%s\r\nContent-Disposition: form-data; name=\"file\"; filename=\"%s\"\r\nContent-Type: text/html; charset=utf-8\r\n\r\n%s\r\n--%s--\r\n" % (edge, re.sub(r"[^\w.-]", "-", name), page, edge)).encode()
        self.call("POST", "/tickets/%s/attachments" % t["ref"], [("isPublic", "false")], body=body, kind="multipart/form-data; boundary=" + edge)

    def ended(self, kind, ref, now):
        """(began, ended) of something that is over for good, None if it still goes on, or False if nobody knows any more."""
        db, sql = (self.links.db, "SELECT start, end FROM problem WHERE event = ?") if kind == "zabbix" else (self.links.monitor.store, "SELECT start, end FROM cases WHERE id = ?" if kind == "case" else "SELECT first AS start, ended AS end FROM warning WHERE id = ?")
        if kind == "warning" and str(ref).isdigit() and int(ref) >= tickettext.SPOT:
            db = self.links.services["meraki"].db
            ref, sql = db and merakifind.by_number(db, int(ref)), "SELECT ifnull(begun, first) AS start, ended AS end FROM finding WHERE key = ?"
        elif kind == "warning" and str(ref).isdigit() and int(ref) >= tickettext.CLOUD:          # an alert of Cisco Meraki, from its own database
            db, ref, sql = self.links.services["meraki"].db, int(ref) - tickettext.CLOUD, "SELECT ifnull(start, first) AS start, coalesce(resolved, dismissed, gone) AS end FROM alert WHERE id = ?"
        r = db.one(sql, ref) if db else None
        return False if not r else (r["start"], r["end"]) if r["end"] and now - r["end"] > AGAIN else None

    def recovered(self, now):
        """Prepare the note for tickets where everything is over."""
        db = self.links.db
        for t in db.all("SELECT * FROM ticket WHERE state = 'there' AND id IN (SELECT ticket FROM ticket_about WHERE noted IS NULL AND kind IN ('case', 'zabbix', 'warning'))"):
            data = _json(t["data"])
            left = {(r["kind"], r["ref"]) for r in db.all("SELECT kind, ref FROM ticket_about WHERE ticket = ? AND noted IS NULL", t["id"])}
            main = [tuple(m) for m in data.get("main", []) if m[0] in tickettext.TROUBLE and tuple(m) in left] or [x for x in sorted(left) if x[0] == "case"]          # a ticket about a port ends with the incident of that port
            if not main:
                continue
            ends = {m: self.ended(m[0], m[1], now) for m in main}
            if None in ends.values():
                continue
            db.write(*[("UPDATE ticket_about SET noted = ? WHERE ticket = ? AND kind = ? AND ref = ?", (now, t["id"], k, r)) for k, r in left if k in tickettext.TROUBLE])
            things = [tickettext.facts(self.links, *m, now) for m, e in ends.items() if e]
            if things and not t["closed"] and now - max(f["end"] for f in things) < 86400:
                self.put(t["id"], next=now, data=dict(data, over=tickettext.recovery(self.links, things, now)))

    # --- automatic tickets

    def candidates(self, now):
        """What is going on now, long enough and bad enough for a ticket, and has none yet."""
        s, links = self.set, self.links
        store, before, since = links.monitor.store, now - s["auto_wait"] * 60, s["auto_since"] or now
        if not store:
            return []
        found = [("case", str(c["id"]), c["root"]) for c in store.all("SELECT id, root FROM cases WHERE end IS NULL AND planned = 0 AND start > ? AND start <= ?%s ORDER BY start" % ("" if s["auto_sites"] else " AND site = 0"), since, before)] if links.monitor.on else []
        if s["auto_least"] != "outage":
            found += [("warning", str(w["id"]), "") for w in store.all("SELECT id FROM warning WHERE ended IS NULL AND dismissed IS NULL AND first > ? AND first <= ?%s ORDER BY first" % (" AND severity = 'problem'" if s["auto_least"] == "problem" else ""), since, before)]
        if s["auto_zabbix"] and links.services["zabbix"].on:
            found += [("zabbix", p["event"], "") for p in links.db.all("SELECT event FROM problem WHERE end IS NULL AND suppressed = 0 AND severity >= ? AND start > ? AND start <= ? ORDER BY start", s["auto_zabbix"], since, before)]
        out, skip = [], {p.lower() for p in s["skip_places"]}
        for kind, ref, root in found[:500]:
            if self.links.db.one("SELECT 1 AS x FROM ticket_about a JOIN ticket t ON t.id = a.ticket WHERE a.kind = ? AND a.ref = ? AND t.state != 'dropped'", kind, ref):
                continue                                   # also when somebody has closed or withdrawn it
            f = tickettext.facts(links, kind, ref, now)
            if root in s["skip_parts"] or f["devices"] and f["devices"][0] in s["skip_devices"] or f["place"].lower() in skip or self.quiet(f, now):
                continue
            other = self.about_any(f["also"])
            if other:                                      # Zabbix and NetMedic have seen the same: it is written down there, and nothing is made twice
                self.join(other[0], f, now)
            else:
                out.append(f)
        return out

    def quiet(self, f, now):
        """Is there maintenance for it right now?"""
        return bool(self.links.monitor.alerts.maintenance(f["root"] or ("device:%d" % f["devices"][0] if f["devices"] else ""), now))

    def look(self, now):
        """Make automatic tickets, or add what belongs to one that is there."""
        new = self.candidates(now)
        cases = {(f["kind"], f["ref"]) for f in new if f["kind"] == "case"}
        new = [f for f in new if f["kind"] == "case" or not f["also"] & cases]          # the ticket about the incident covers what Zabbix says about it
        if not new:
            return
        s, db = self.set, self.links.db
        window = s["auto_group"] * 60
        mine = [dict(t, data=_json(t["data"]), devices={int(r["ref"]) for r in db.all("SELECT ref FROM ticket_about WHERE ticket = ? AND kind = 'device'", t["id"])}) for t in db.all("SELECT * FROM ticket WHERE auto = 1 AND closed = 0 AND state IN %s AND id IN (SELECT ticket FROM ticket_about WHERE noted IS NULL AND kind IN ('case', 'zabbix', 'warning')) ORDER BY id DESC LIMIT 100" % LIVE)]

        def home(f):
            for t in mine:
                near = now - t["created"] <= window
                if t["devices"] & set(f["devices"]) or near and (t["data"].get("wide") or f["place"] and t["data"].get("place") == f["place"]):
                    return t
        groups = []
        for f in new:
            t = home(f)
            if t:
                self.join(self.one(t["id"]), f, now)
                continue
            g = next((g for g in groups if any(set(f["devices"]) & set(o["devices"]) or (f["kind"], f["ref"]) in o["also"] or (o["kind"], o["ref"]) in f["also"] or window and f["place"] and f["place"] == o["place"] and abs(f["start"] - o["start"]) <= window for o in g)), None)
            g.append(f) if g else groups.append([f])
        wide = len(groups) >= WIDE
        for g in [sum(groups, [])] if wide else groups:
            if db.one("SELECT count(*) AS n FROM ticket WHERE auto = 1 AND state != 'dropped' AND created > ?", now - 3600)["n"] >= s["auto_many"]:
                last = db.one("SELECT * FROM ticket WHERE auto = 1 AND closed = 0 AND state IN %s ORDER BY id DESC LIMIT 1" % LIVE)
                for f in g if last else []:
                    self.join(self.one(last["id"]), f, now)
                continue                                   # without one, it waits until the hour is over
            data = {"org": s["org"], "main": [[f["kind"], f["ref"]] for f in g], "names": {"%s:%s" % (f["kind"], f["ref"]): f["title"] for f in g}, "place": g[0]["place"], "wide": wide}
            tid = db.write(("INSERT INTO ticket (mark, subject, state, auto, created, who, data, next) VALUES (?, ?, 'waiting', 1, ?, 'NetMedic', ?, ?)", ("NM-" + secrets.token_hex(3).upper(), g[0]["title"][:200], now, json.dumps(data), now)))
            self.about(tid, g, now)

    def join(self, t, f, now):
        """One more failure belongs to this ticket."""
        data = _json(t["data"])
        data["main"] = data.get("main", []) + [[f["kind"], f["ref"]]]
        data["names"] = dict(data.get("names", {}), **{"%s:%s" % (f["kind"], f["ref"]): f["title"]})
        more = {}
        if t["state"] == "there" and (f["kind"], f["ref"]) not in {x for m in data["main"][:-1] for x in [tuple(m)]} and not self.links.db.one("SELECT 1 AS x FROM ticket_about WHERE ticket = ? AND kind = ? AND ref = ?", t["id"], f["kind"], f["ref"]):
            data["tell"] = data.get("tell", []) + ["%s, since %s" % (f["title"], tickettext.reports.when(f["start"]))]
            more["next"] = t["next"] or now
        self.put(t["id"], data=data, **more)
        self.about(t["id"], [f], now)
        self.log(t["id"], now, "NetMedic", "Also affected", f["title"])

    def renew(self, t, now):
        """Write an automatic ticket just before it is sent, from what is still going on. Returns False if there is nothing left."""
        data, things = _json(t["data"]), []
        for kind, ref in data["main"]:
            try:
                f = tickettext.facts(self.links, kind, ref, now)
            except UserError:
                continue
            if not f["end"]:
                things.append(f)
        if not things:
            self.put(t["id"], state="dropped", next=None, error=None)
            self.log(t["id"], now, "NetMedic", "Not sent", "It was over before the ticket was sent.")
            return False
        things = [f for f in things if not self.quiet(f, now)]
        if not things:                                     # maintenance has begun in the meantime: look again when it may be over
            self.put(t["id"], next=now + 300)
            return False
        things.sort(key=lambda f: f["severity"] != "problem")
        subject, text = tickettext.compose(self.links, things, now, self.set["addresses"], self.names())
        if data.get("wide"):
            subject = "Widespread outage: %s" % subject
        agent, priority, category = self.decide(things[0])
        data.update(body=self.body(subject[:230], t["mark"], text, agent, priority, category, self.set["email"]), text=text)
        first = next((f for f in things if f["kind"] == "case"), None)
        if self.set["attach"] and first:
            data["report"] = tickettext.report_of(self.links, "case", first["ref"], now, None, self.names())
        self.put(t["id"], subject=subject[:230], data=data)
        return True

    # --- what the pages show

    def shown(self, t):
        """One ticket for the pages."""
        data, abouts = _json(t["data"]), []
        for kind, ref in data.get("main", [])[:30]:
            link = {"wazuh": "#/wazuh?problem=%s", "case": "#/incidents/%s", "device": "#/devices/%s", "zabbix": "#/zabbix/%s", "warning": "#/warnings", "run": "#/job/%s", "port": ""}[kind]
            if kind == "port":
                r = self.links.db.one("SELECT device FROM nic WHERE id = ?", ref)
                link = "#/devices/%d/ports" % r["device"] if r else ""
            cloud = kind == "warning" and ref.isdigit() and int(ref) >= tickettext.CLOUD
            spot = cloud and int(ref) >= tickettext.SPOT
            if spot:
                db = self.links.services["meraki"].db
                key = db and merakifind.by_number(db, int(ref))
                found = key and db.one("SELECT body FROM finding WHERE key = ?", key)
                link = json.loads(found["body"])["link"] if found else "#/meraki/failures?net=%s&mac=%s&one=1" % tuple(key.split(":", 2)[1:]) if key else "#/meraki"
            elif cloud:
                link = "#/meraki/alerts/%d" % (int(ref) - tickettext.CLOUD)
            abouts.append({"kind": kind, "kind_text": "Finding in Cisco Meraki" if spot else "Alert of Cisco Meraki" if cloud else tickettext.KINDS[kind], "text": re.sub("^Problem with ", "", data.get("names", {}).get("%s:%s" % (kind, ref), "")), "link": link if spot else link % ref if "%s" in link else link})
        look = "untested" if t["closed"] or t["state"] in ("dropped", "withdrawn", "gone") else "problem" if t["state"] == "failed" else "attention" if t["state"] in ("unsure", "waiting") and t["error"] else "running" if t["state"] in ("waiting", "sending", "unsure") else "healthy" if t["assignee"] else "attention"
        return {"id": t["id"], "number": t["number"], "link": t["url"] or "", "subject": t["subject"], "state": t["state"], "state_text": STATES[t["state"]] or t["status"] or "In Zoho Desk", "status": look, "closed": bool(t["closed"]), "priority": t["priority"] or "", "assignee": t["assignee"] or "", "auto": bool(t["auto"]),
                "created": t["created"], "changed": t["changed"], "checked": t["checked"], "who": t["who"], "next": t["next"] if t["state"] in ("waiting", "unsure") else None, "error": t["error"], "about": abouts}

    def hidden_from(self, names):
        """A condition that leaves out tickets about incidents of locations that somebody may not see."""
        only = getattr(names, "only", None)
        if only is None:
            return ""
        seen = {str(c["id"]) for c in self.links.monitor.store.all("SELECT id FROM cases c WHERE " + tickettext.incidents.within(names, "c."))}
        bad = {r["ticket"] for r in self.links.db.all("SELECT ticket, ref FROM ticket_about WHERE kind = 'case'") if r["ref"] not in seen}
        return " AND id NOT IN (%s)" % ",".join(str(int(b)) for b in bad) if bad else ""

    def search(self, names, q="", state="open", device=None, page=0, now=None):
        db, where, values = self.links.db, [{"open": "closed = 0 AND state IN " + LIVE, "closed": "closed = 1", "all": "1", "unsent": "state IN ('waiting', 'sending', 'unsure', 'failed')"}[state]], []
        if q:
            like = "%" + re.sub(r"([\\%_])", r"\\\1", q.strip().lstrip("#")[:200]) + "%"
            where.append("(subject LIKE ? ESCAPE '\\' OR number LIKE ? ESCAPE '\\' OR assignee LIKE ? ESCAPE '\\' OR mark LIKE ? ESCAPE '\\' OR data LIKE ? ESCAPE '\\')")
            values += [like] * 5
        if device is not None:
            where.append("id IN (SELECT ticket FROM ticket_about WHERE kind = 'device' AND ref = ?)")
            values.append(str(device))
        cond = " AND ".join(where) + self.hidden_from(names)
        total = db.one("SELECT count(*) AS n FROM ticket WHERE " + cond, *values)["n"]
        return {"now": now or time.time(), "tickets": [self.shown(t) for t in db.all("SELECT * FROM ticket WHERE %s ORDER BY id DESC LIMIT ? OFFSET ?" % cond, *(values + [PAGE, page * PAGE]))], "total": total, "page": page, "pages": (total + PAGE - 1) // PAGE, "state": self.state()}

    def detail(self, tid, names=None):
        t = self.one(tid)
        if names is not None and not self.links.db.one("SELECT 1 AS x FROM ticket WHERE id = ?" + self.hidden_from(names), tid):
            raise UserError("that ticket no longer exists")
        devices = {str(d["id"]): d["name"] for d in self.links.monitor.store.all("SELECT id, name FROM device")}
        return {"now": time.time(), "ticket": dict(self.shown(t), text=_json(t["data"]).get("text", ""), devices=[[int(r["ref"]), devices[r["ref"]]] for r in self.links.db.all("SELECT ref FROM ticket_about WHERE ticket = ? AND kind = 'device'", tid) if r["ref"] in devices],
                                                      log=self.links.db.all("SELECT time, who, action, text FROM ticket_log WHERE ticket = ? ORDER BY id DESC LIMIT 200", tid)), "state": self.state()}

    def related(self, kind, ref, now, run=None):
        """The tickets about one thing, also those about the same trouble in another system, for the page of that thing."""
        f = tickettext.facts(self.links, kind, ref, now, run)
        pairs = {("device", ref)} if kind == "device" else self.same(f)
        rows = self.about_any(pairs, False)
        return {"now": now, "tickets": [self.shown(t) for t in rows], "blocked": kind != "device" and any(not t["closed"] and t["state"] in ("waiting", "sending", "unsure", "there") for t in rows)}

    def widget(self, names):
        db, hide = self.links.db, self.hidden_from(names)
        rows = db.all("SELECT * FROM ticket WHERE closed = 0 AND state IN %s%s ORDER BY id DESC LIMIT 5" % (LIVE, hide))
        count = lambda cond: db.one("SELECT count(*) AS n FROM ticket WHERE closed = 0 AND %s%s" % (cond, hide))["n"]
        return {"state": self.state(), "open": count("state = 'there'"), "free": count("state = 'there' AND ifnull(assignee, '') = ''"), "waiting": count("state IN ('waiting', 'sending', 'unsure')"), "tickets": [self.shown(t) for t in rows]}

    def clean_up(self, db, s, now, born):
        old = now - s["monitor_days"] * 86400
        db.write(("DELETE FROM ticket WHERE (closed = 1 OR state IN ('dropped', 'withdrawn', 'failed', 'gone')) AND ifnull(changed, created) < ?", (old,)), ("DELETE FROM ticket_about WHERE ticket NOT IN (SELECT id FROM ticket)", ()), ("DELETE FROM ticket_log WHERE ticket NOT IN (SELECT id FROM ticket)", ()))

    # --- the button "Test Connection"

    def try_settings(self, data):
        s, steps = self.cleaned(dict(data, on=False)), []
        say = lambda ok, text: steps.append({"ok": ok, "text": text})
        if not (s["client_id"] and s["client_secret"]):
            raise UserError("enter the client ID and the client secret")
        try:
            if s["code"]:
                s["refresh"] = self.trade(s)
                say(True, "Zoho has accepted the one-time code. Save the settings now, so that the access is kept.")
            if not s["refresh"]:
                say(False, "There is no access yet. Make a one-time code and enter it above.")
                return steps
            self.access(s, True)
            say(True, "Zoho gives access.")
            orgs = self.rows("/organizations", s, org=False)
            names = {str(o["id"]): o.get("companyName") or o.get("portalName") or str(o["id"]) for o in orgs}
            s["org"] = s["org"] or next((str(o["id"]) for o in orgs if o.get("isDefault")), next(iter(names), ""))
            if s["org"] not in names:
                say(False, "The chosen organization is not there for this access.")
                return steps
            say(True, "Organization: %s." % names[s["org"]])
            parts = {str(d["id"]): d.get("name") for d in self.rows("/departments", s, [("isEnabled", "true"), ("limit", 200)])}
            say(None if not s["department"] else s["department"] in parts, "Choose the department for new tickets after saving." if not s["department"] else "Department: %s." % parts[s["department"]] if s["department"] in parts else "The chosen department is not there any more.")
            self.call("GET", "/tickets", [("limit", 1)] + ([("departmentIds", s["department"])] if s["department"] in parts else []), s=s)
            say(True, "It may read tickets.")
            try:
                n = len(self.rows("/agents", s, [("status", "ACTIVE"), ("limit", 200)]))
                say(True, "It may read the list of technicians (%d)." % n)
            except Refused as e:
                say(None, "The technicians cannot be read (%s). Tickets can be made all the same, but not assigned here." % e)
            say(None, "Whether it may create tickets shows with the first one. Nothing was changed for this test.")
        except UserError as e:
            say(False, without(e, *self.hidden(s)))
        return steps


def _time(text):
    """2026-12-26T14:05:00.000Z -> seconds."""
    m = re.match(r"^(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)(?:\.\d+)?Z$", str(text or ""))
    return float(calendar.timegm(tuple(int(x) for x in m.groups()) + (0, 0, 0))) if m else None
