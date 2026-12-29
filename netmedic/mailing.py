"""Reports that are sent by email regularly: every day, every Monday, or on the first of each month.

A report is made with the rights of an administrator, and private details are hidden as the settings say. It goes into the same
outbox as every other message, so a mail server that does not answer for a while gets it later. After a break of the server,
a report that is less than two days late is still sent, once.
"""
import datetime
import json
import re
import threading

from . import localtime, reporting, reports
from .alerts import ADDRESS
from .core import UserError
from .permissions import MAIN, person

EVERY = [("day", "Every day"), ("week", "Every Monday"), ("month", "On the first of each month")]
FORMS = [("html", "Web page"), ("csv", "Spreadsheet (CSV)"), ("json", "JSON")]
ABOUT = {"day": ("yesterday", "24h", "7d"), "week": ("last-week", "7d", "30d"), "month": ("last-month", "30d")}          # which period belongs to it: the first one that the kind has
MOST, LATE, LARGEST = 50, 2 * 86400, 10 << 20


def period(kind, every):
    return next((p for p in ABOUT[every] if p in kind["periods"]), None)


def usable():
    """The kinds that can be sent, with the frequencies that make sense for each."""
    out = []
    for k in reporting.kinds().values():
        ways = [e for e, _ in EVERY if not k["periods"] or period(k, e)]
        if ways:
            out.append({"id": k["id"], "label": k["label"], "every": ways, "csv": k["csv"], "sites": "site" in k["asks"]})
    return out


def due_at(every, at, now):
    """The latest moment at which it should have been sent, and the next one."""
    hour, minute = [int(x) for x in at.split(":")]
    today = localtime.parts(now).date()
    if every == "month":
        first = today.replace(day=1)
        days = [(first - datetime.timedelta(days=1)).replace(day=1), first, (first + datetime.timedelta(days=32)).replace(day=1)]
    else:
        step = 1 if every == "day" else 7
        start = today - datetime.timedelta(days=today.weekday() if step == 7 else 0)
        days = [start + datetime.timedelta(days=n * step) for n in (-1, 0, 1)]
    times = [localtime.moment(d.year, d.month, d.day, hour, minute) for d in days]
    return max(t for t in times if t <= now), min(t for t in times if t > now)


def clean(data, names):
    fields = {"kind", "every", "at", "forms", "to", "site", "on"}
    if not isinstance(data, dict) or set(data) - fields or not isinstance(data.get("on", True), bool):
        raise UserError("bad request")
    kind = next((k for k in usable() if k["id"] == data.get("kind")), None)
    if not kind:
        raise UserError("choose a report")
    if data.get("every") not in kind["every"]:
        raise UserError("this report cannot be sent that often")
    if not isinstance(data.get("at"), str) or not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", data["at"]):
        raise UserError("enter a time such as 07:00")
    forms = data.get("forms")
    if not isinstance(forms, list) or not forms or any(f not in dict(FORMS) for f in forms):
        raise UserError("choose at least one kind of file")
    if "csv" in forms and not kind["csv"]:
        raise UserError("this report has no spreadsheet")
    to = data.get("to", [])
    to = [x for x in re.split(r"[\s,;]+", to) if x] if isinstance(to, str) else to
    if not isinstance(to, list) or len(to) > 20 or not all(isinstance(x, str) and ADDRESS.match(x) for x in to):
        raise UserError("enter at most 20 email addresses, one per line")
    site = data.get("site")
    if site is not None and (isinstance(site, bool) or site not in names):
        raise UserError("this location does not exist")
    if site is not None and "site" not in reporting.kinds()[kind["id"]]["asks"]:
        raise UserError("this report is always about all locations")
    return {"kind": kind["id"], "every": data["every"], "at": data["at"], "forms": [f for f, _ in FORMS if f in forms], "to": list(dict.fromkeys(to)), "site": site, "on": data.get("on", True)}


class Mailing:
    def __init__(self, app):
        self.app, self.busy = app, threading.Lock()

    @property
    def store(self):
        return self.app.monitor.store

    def rows(self):
        return [dict(json.loads(r["data"]), id=r["id"], last=r["last"], sent=r["sent"], error=r["error"]) for r in self.store.all("SELECT * FROM mailing ORDER BY id")]

    def view(self, now):
        from . import reportmeraki, reportvirt                           # it registers its kinds after the others
        kinds, names = {k["id"]: k for k in usable()}, self.app.monitor.names()
        mine, hidden = person(MAIN, "administrator"), {"virt-": reportvirt, "meraki-": reportmeraki}
        rows = [dict(r, label=kinds.get(r["kind"], {}).get("label", r["kind"]), site_name=names.get(r["site"], ""), next=due_at(r["every"], r["at"], now)[1] if r["on"] else None) for r in self.rows()]
        email = self.app.monitor.alerts.email
        return {"now": now, "rows": rows, "kinds": [k for k in kinds.values() if all(not k["id"].startswith(start) or about.usable(self.app, mine) for start, about in hidden.items())], "every": EVERY, "forms": FORMS, "sites": [{"id": k, "name": v or "This location"} for k, v in names.items()] if len(names) > 1 else [], "email": bool(email["on"]), "usual": email["to"]}

    def save(self, data, now, key=None):
        x = clean(data, self.app.monitor.names())
        if key is not None and not self.store.one("SELECT 1 AS x FROM mailing WHERE id = ?", key):
            raise UserError("this entry does not exist any more")
        if key is None and self.store.one("SELECT count(*) AS n FROM mailing")["n"] >= MOST:
            raise UserError("there can be at most %d of these" % MOST)
        # What was due before this change is not sent afterwards.
        if key is None:
            self.store.write(("INSERT INTO mailing (data, last) VALUES (?, ?)", (json.dumps(x), now)))
        else:
            self.store.write(("UPDATE mailing SET data = ?, last = ?, error = '' WHERE id = ?", (json.dumps(x), now, key)))

    def remove(self, key):
        self.store.write(("DELETE FROM mailing WHERE id = ?", (key,)))

    def send(self, x, now):
        """Make the report and put it into the outbox."""
        alerts, k = self.app.monitor.alerts, reporting.kinds()[x["kind"]]
        if not alerts.email["on"]:
            raise UserError("email is turned off in the settings")
        values = {"period": period(k, x["every"]) if k["periods"] else "", "site": "" if x["site"] is None else str(x["site"])}
        r = reporting.make(self.app, person(MAIN, "administrator"), x["kind"], lambda f: values.get(f, ""), now)
        make = {"html": lambda: reports.as_html(r, self.app.letterhead()), "csv": lambda: reports.as_csv(r) if r.get("values") else None, "json": lambda: json.dumps(r, default=str)}
        files = [[r["id"] + "." + f, {"html": "text/html", "csv": "text/csv", "json": "application/json"}[f], text] for f, text in ((f, make[f]()) for f in x["forms"]) if text]
        if sum(len(f[2]) for f in files) > LARGEST:
            raise UserError("the report is too large for an email; choose fewer kinds of files")
        body = dict({"body": reports.as_text(r), "facts": [], "files": files}, **({"to": x["to"]} if x["to"] else {}))
        self.store.write(("INSERT INTO message (created, channel, kind, title, body, next) VALUES (?, 'email', 'report', ?, ?, ?)", (now, "NetMedic: %s, %s" % (r["title"].lower(), r["status_text"].lower()), json.dumps(body), now)))
        alerts.wake.set()

    def now(self, key, now):
        """Send one of them at once, to see what it looks like."""
        x = next((r for r in self.rows() if r["id"] == key), None)
        if not x:
            raise UserError("this entry does not exist any more")
        self.send(x, now)

    def tick(self, s, now):
        if self.store and self.app.monitor.side and not self.busy.locked() and any(self.waits(x, now) for x in self.rows()):
            self.app.monitor.side.submit(self.round, now)

    @staticmethod
    def waits(x, now):
        return x["on"] and due_at(x["every"], x["at"], now)[0] > (x["last"] or 0)

    def round(self, now):
        if not self.busy.acquire(False):
            return
        try:
            for x in self.rows():
                if not self.waits(x, now):
                    continue
                error, late = "", now - due_at(x["every"], x["at"], now)[0] > LATE
                self.store.write(("UPDATE mailing SET last = ? WHERE id = ?", (now, x["id"])))          # first, so that a report that breaks something is not made again and again
                try:
                    if late:
                        raise UserError("NetMedic was not running when it was due")
                    self.send(x, now)
                except Exception as e:                     # one broken report must not stop the others, nor the monitoring
                    error = str(e)[:200] if isinstance(e, UserError) else "It could not be made (%s)" % type(e).__name__
                self.store.write(("UPDATE mailing SET sent = CASE WHEN ? = '' THEN ? ELSE sent END, error = ? WHERE id = ?", (error, now, error, x["id"])))
        finally:
            self.busy.release()
