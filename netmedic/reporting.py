"""Reports for people: which kinds there are, the period each is about, and the frame that all of them share.

A kind is a function that gets a Paper and writes on it: figures, charts, findings with what to do about them, tables, and
how much is known. It uses only what was recorded, and says so where nothing was. The kinds are in reportnet.py and
reportdev.py; reports.py turns the finished report into a page, a text, a table or JSON.
"""
import datetime
import re

from . import daybook, incidents, localtime, reports, results, settings
from .core import VERSION, UserError
from .localtime import lasting
from .parts import plain
from .permissions import allowed
from .privacy import Redactor
from .uptime import join, length
from .widgets import RANK, Round

KINDS = {}                                             # {id: about}, in the order of the page
DAYS = {"7d": 7, "30d": 30, "90d": 90}                 # whole days, today included
PERIODS = {"24h": "The last 24 hours", "today": "Today so far", "yesterday": "Yesterday", "week": "This week so far", "last-week": "Last week", "month": "This month so far", "last-month": "Last month", "7d": "The last 7 days",
           "30d": "The last 30 days", "90d": "The last 90 days", "day": "Another day", "custom": "From … to …"}
BROAD = ("last-week", "last-month", "week", "month", "7d", "30d", "90d", "yesterday", "custom")
LABEL = dict(results.STATUS, untested="Not enough is known")
FOUND = {"problem": "Problem", "attention": "Attention", "healthy": "Good to know", "untested": "Not known"}
LONGEST = 400                                          # days of a period that somebody chooses
SHOWN = 100                                            # rows of a table in the preview; the files have all of them
# What helps when a part fails. Only for what has really failed.
ADVICE = {"gateway": "Check the router: its power, its cables, and its own log at the times of the interruptions.",
          "internet": "Give the internet provider the times of the interruptions, and ask for the cause.",
          "dns": "Check the name server, or enter a second one.",
          "service": "Ask whoever runs %s what happened at these times.",
          "device": "Check the power, the cable and the network port of %s.",
          "port": "Check the cable of %s, and what it leads to.",
          "site": "Check the network and the NetMedic there: %s.",
          "vcluster": "Check the network between the nodes of the cluster %s.",
          "vnode": "Check the power, the network and the log of the node %s.",
          "vceph": "Read the explanation of the warnings of %s on its page.",
          "vstore": "Check %s and the network to it.",
          "vguest": "Look at the last tasks and the log of %s.",
          "vbackup": "Check the power, the network and the log of the backup server %s.",
          "mdevice": "Check the power of %s, its cable, and the switch that it is connected to.",
          "mwan": "Check the modem and the cable of %s. If both are fine, call the provider.",
          "mvpn": "Check the internet connection of %s and of the locations that cannot be reached."}


def kind(id, label, text, icon, asks=("period",), periods=BROAD, need="read", here=False, csv=True):
    """Registers a kind. asks: what can be chosen; the first of the periods is the one without a choice. here: it is only about this installation."""
    def add(make):
        KINDS[id] = {"id": id, "label": label, "text": text, "icon": icon, "asks": list(asks), "periods": list(periods) if "period" in asks else [], "need": need, "here": here, "csv": csv, "make": make}
        return make
    return add


def kinds():
    from . import reportdev, reportnet, reportout, reportvirt, reportmeraki, reportvoip         # noqa: F401 - they register their kinds
    return KINDS


def may(who, k):
    return allowed(who, k["need"]) and (who.get("here", True) or not k["here"])


def date_text(seconds):
    return localtime.parts(seconds).strftime("%m/%d/%Y" if settings.current()["time_format"] == "12" else "%Y-%m-%d")


class Span:
    """The time that a report is about: from start to end; until is now, if it is not over yet."""

    def __init__(self, key, start, end, now, unit, words):
        self.key, self.start, self.end, self.now, self.until, self.unit, self.running = key, start, end, now, min(end, now), unit, end > now
        one = date_text(start) == date_text(self.until - 1)
        self.words = words or (date_text(start) if one else "%s to %s" % (date_text(start), date_text(self.until - 1)))

    @property
    def seconds(self):
        return max(1.0, self.until - self.start)

    def days(self):
        """[(date, start, end)] of the days in it, the one of today only until now."""
        out, d = [], localtime.parts(self.start).date()
        while True:
            a, b = daybook.bounds(d.isoformat())
            if a >= self.until:
                return out
            out.append((d.isoformat(), max(a, self.start), min(b, self.until)))
            d += datetime.timedelta(days=1)


def span_of(key, now, date="", first="", last=""):
    """The Span of a choice in PERIODS."""
    today = localtime.parts(now).date()
    at = lambda d: localtime.moment(d.year, d.month, d.day)          # noqa: E731
    after = lambda d, n=1: d + datetime.timedelta(days=n)          # noqa: E731
    if key == "24h":
        return Span(key, now - 86400, now, now, "time", "The last 24 hours")
    if key in ("today", "yesterday", "day"):
        d = today if key == "today" else after(today, -1) if key == "yesterday" else localtime.parts(daybook.bounds(date)[0]).date()
        if d > today:
            raise UserError("that day is still to come")
        return Span(key, at(d), at(after(d)), now, "day", "")
    if key in ("week", "last-week"):
        d = after(today, -today.weekday() - (7 if key == "last-week" else 0))
        return Span(key, at(d), at(after(d, 7)), now, "week", "")
    if key in ("month", "last-month"):
        d = today.replace(day=1)
        d = after(d, -1).replace(day=1) if key == "last-month" else d
        return Span(key, at(d), at(after(d, 32).replace(day=1)), now, "month", "")
    if key in DAYS:
        return Span(key, at(after(today, 1 - DAYS[key])), at(after(today)), now, "time", "")
    if key != "custom":
        raise UserError("bad request")
    a, b = [localtime.parts(daybook.bounds(x)[0] + 7200).date() for x in (first, last)]
    if a > b:
        raise UserError("the first day must not be after the last one")
    if a > today:
        raise UserError("that time is still to come")
    if (b - a).days >= LONGEST:
        raise UserError("a report can be about %d days at the most" % LONGEST)
    return Span(key, at(a), at(after(b)), now, "time", "")


class Paper:
    """One report while it is written."""

    def __init__(self, r, k, span, options, hide, deep):
        self.r, self.kind, self.span, self.options, self.hide, self.deep = r, k, span, options, hide, deep          # hide: it goes to somebody outside. deep: with the technical part at the end
        self.now, self.store, self.technical = r.now, r.store, r.technical
        self.facts, self.parts, self.found, self.todo, self.more, self.known, self.end = [], [], [], [], [], [], []
        self.status, self.headline, self.words, self.values, self.wide, self.mark, self.empty = None, "", [], None, False, "", False
        self.title = k["label"]

    # --- what a kind writes

    def fact(self, label, value):
        if value not in (None, ""):
            self.facts.append([label, str(value)])

    def figures(self, *rows):
        """rows: (label, text) or (label, text, note)."""
        rows = [dict(zip(("label", "text", "note"), x)) for x in rows if x and x[1] is not None]
        if rows:
            self.parts.append({"type": "figures", "title": "At a glance", "rows": rows})

    def say(self, *sentences):
        self.words += [s for s in sentences if s]

    def finding(self, status, text, action=None):
        """Something that a reader should know, and what helps."""
        if text not in [f["text"] for f in self.found]:
            self.found.append({"status": status, "text": text})
        if action and action not in self.todo:
            self.todo.append(action)

    def chart(self, title, data, deep=False):
        if data["shape"] == "lines":
            data = dict(data, series=[q for q in data["series"] if any(p[1] is not None for p in q["points"])])
        if data["shape"] == "bars" and not data.get("max"):
            data = dict(data, max=max([x["value"] or 0 for x in data["rows"]] + [0]) or 1)          # all bars of a chart have one scale, on the page and on paper
        if data.get("series") if data["shape"] == "lines" else data["rows"]:
            (self.end if deep else self.parts).append({"type": "chart", "title": title, "data": data})

    def days(self, title, names, rows):
        self.parts.append({"type": "days", "title": title, "days": names, "rows": rows})

    def table(self, title, headers, rows, note=None, empty=None, deep=False, first=False):
        """deep: only in the technical part. first: before the findings, not after them."""
        if rows or empty:
            (self.end if deep else self.parts if first else self.more).append({"type": "table", "title": title, "headers": headers, "rows": rows, **({"note": note} if note else {}), **({"empty": empty} if empty else {})})

    def cover(self, *lines):
        """How much is known, and what this report cannot tell."""
        self.known += [x for x in lines if x and x not in self.known]

    def table_of_values(self, headers, rows):
        """The same for a spreadsheet: plain numbers, all rows."""
        self.values = {"headers": headers, "rows": rows}

    # --- what several kinds need

    def cases(self, site=None, root=None):
        """The incidents of the period, without those in a maintenance, the newest first."""
        cond, values = ["planned = 0", "start < ?", "ifnull(end, 9e15) > ?", incidents.within(self.r.names)], [self.span.until, self.span.start]
        if site is not None:
            cond.append("(site = %d OR part = 'site' AND root = 'site:%d')" % (site, site) if site else "site = 0 AND part != 'site'")
        if root:
            cond.append("root = ?")
            values.append(root)
        return self.store.all("SELECT * FROM cases WHERE %s ORDER BY start DESC, id DESC" % " AND ".join(cond), *values)

    def lasted(self, c):
        """Seconds of an incident inside the period."""
        return max(0.0, min(c["end"] or self.span.until, self.span.until) - max(c["start"], self.span.start))

    def together(self, cases):
        """Seconds in which at least one of them went on."""
        return length(join([(max(c["start"], self.span.start), min(c["end"] or self.span.until, self.span.until)) for c in cases]))

    def where(self, c):
        """The name of the location of an incident, if there are several."""
        return self.r.names.get(int(c["root"][5:]) if c["part"] == "site" else c["site"], "") if len(self.r.names) > 1 else ""

    def named(self, c):
        """An incident in a few words: with its location, if there are several."""
        head = plain("down", c["part"], c["name"])[0]
        return "%s: %s" % (self.where(c), head) if self.where(c) and c["part"] != "site" else head

    def advice(self, c):
        a = ADVICE[c["part"]]
        name = c["name"] + (" (%s)" % self.where(c) if self.where(c) and c["part"] != "site" else "")
        return a % name if "%s" in a else (self.where(c) + ": " + a[0].lower() + a[1:] if self.where(c) else a)

    def judge(self, cases, most=6):
        """Findings from incidents: what still goes on, what came again and again, and the longest one. An incident is never passed over in silence."""
        had = len(self.found)
        for c in [c for c in cases if c["end"] is None][:most]:
            self.finding("problem", "%s. It still goes on, since %s." % (self.named(c), reports.when(c["start"])), self.advice(c))
        groups = {}
        for c in cases:
            groups.setdefault((c["site"], c["root"]), []).append(c)
        for g in sorted((g for g in groups.values() if len(g) >= 3), key=lambda g: -len(g))[:most]:
            self.finding("attention", "%s: %d times in this period, together for %s." % (self.named(g[0]), len(g), lasting(self.together(g))), self.advice(g[0]))
        ended = [c for c in cases if c["end"]]
        if ended:
            c = max(ended, key=self.lasted)
            if self.lasted(c) >= 1800 or len(self.found) == had:
                self.finding("attention", "%s: %s, for %s from %s." % ("The longest interruption that is over" if len(ended) > 1 else "An interruption that is over", self.named(c), lasting(self.lasted(c)), reports.when(max(c["start"], self.span.start))), self.advice(c))

    def per_day(self, cases):
        """Columns: incidents that began on each day, or in each week of a long period."""
        days = self.span.days()
        step = 7 if len(days) > 45 else 1
        rows = [{"date": days[i][0], "value": sum(days[i][1] <= c["start"] < days[min(i + step, len(days)) - 1][2] for c in cases), "week": step == 7} for i in range(0, len(days), step)]
        return {"shape": "columns", "unit": "", "rows": rows, "note": "Each column is a week, and its date is the first day." if step == 7 else None}

    def places(self):
        """[{"id", "name", "uptime", "share", "incidents", "down", "status", "words", "silent"}] of the locations, each day as it was judged."""
        days, now = self.span.days(), {x["id"]: x for x in self.r.places()["sites"]}
        out = []
        for key, name in self.r.names.items():
            total = daybook.add_up(daybook.days(self.store, key, days[0][0], days[-1][0], self.now), self.span.seconds)
            x = now.get(key, {})
            cases = self.cases(key)
            out.append(dict(total, id=key, name=name or "This location", cases=len(cases), down=self.together(cases), status=x.get("status", "unknown"), words=x.get("words", ""), status_text=x.get("status_text", "")))
        return out

    def case_table(self, cases, title="The incidents", most=25, deep=False):
        many = len(self.r.names) > 1
        rows = [[plain("down", c["part"], c["name"])[0]] + ([self.where(c) or "-"] if many else []) + [reports.when(c["start"]), reports.when(c["end"]) if c["end"] else "still going on", lasting((c["end"] or self.now) - c["start"]), {"open": "Open", "recovered": "Over", "resolved": "Resolved"}[incidents.state(c)]] for c in cases]
        self.table(title, ["What"] + (["Location"] if many else []) + ["Began", "Ended", "Lasted", "State"], rows[:most], note="The latest %d of %d. The table for spreadsheets has all of them." % (most, len(rows)) if len(rows) > most else None, empty="There was no incident.", deep=deep)

    def case_values(self, cases):
        iso = lambda t: localtime.parts(t).strftime("%Y-%m-%d %H:%M:%S") if t else None          # noqa: E731
        self.table_of_values(["Incident", "Location", "Part", "What", "Began", "Ended", "Seconds", "State"],
                             [[c["id"], self.r.names.get(c["site"], ""), c["name"], plain("down", c["part"], c["name"])[0], iso(c["start"]), iso(c["end"]), round((c["end"] or self.now) - c["start"]), incidents.state(c)] for c in cases])

    def share(self, share, who="NetMedic"):
        """One line about how much of the time was watched; also a finding if it was too little."""
        if share is None or share <= 0:
            self.cover("%s did not watch in this period. Nothing is known about it." % who)
        elif share < 0.995:
            text = "%s watched for %s of the time. Nothing is known about the rest, and it is not counted." % (who, "less than 1%" if share < 0.01 else "%d%%" % int(share * 100))
            self.cover(text)
            if share < 0.9:
                self.finding("attention", text)
        else:
            self.cover("%s watched for the whole period." % who)

    # --- the finished report

    def finish(self):
        s, o = settings.current(), self.options
        worst = min([f["status"] for f in self.found] or ["healthy"], key=lambda x: RANK[x])
        status = self.status or worst
        head = [["Period", self.span.words + (" (not over yet)" if self.span.running and self.span.unit != "time" else "")]] if self.span else [["As of", reports.when(self.now)]]
        head += self.facts + ([["Made", reports.when(self.now)]] if self.span else [])
        out = [{"type": "pairs", "title": None, "rows": head}, {"type": "status", "title": "Summary", "status": status, "label": LABEL[status], "text": self.headline, "more": " ".join(self.words)}] + self.parts
        rank = sorted(self.found, key=lambda f: RANK[f["status"]]) or [{"status": status, "text": "Nothing is known." if self.empty else "Nothing was found that needs attention."}]
        out.append({"type": "found", "title": "Important findings", "rows": [dict(f, label=FOUND[f["status"]]) for f in rank]})
        if self.todo:
            out.append({"type": "steps", "title": "Recommended actions", "rows": self.todo[:10]})
        out += self.more
        out.append({"type": "list", "title": "What this report is based on", "rows": self.known + ["Times are in the time zone %s." % (s["timezone"] or localtime.zone_name(self.now))]})
        if self.deep and self.end:
            out += [{"type": "part", "title": "Technical appendix"}] + self.end
        day = localtime.parts(self.span.start if self.span else self.now).strftime("%Y-%m-%d")
        name = "-".join(x for x in ("NM", self.kind["id"].upper(), self.mark, day) if x)
        report = {"id": name, "kind": self.kind["id"], "title": self.title, "status": status, "status_text": LABEL[status], "hidden": self.hide, "version": VERSION, "created": self.now, "wide": self.wide, "sections": out, "values": self.values}
        if not self.technical or self.hide:
            report = Redactor(o["names"], internal=True).tree(report)
        return dict(report, id=name)


def catalog(app, who, now, wanted=""):
    """What the page needs for its choices. wanted: the kind that is open; only for that one, the long lists come along."""
    r = Round(app, who, now)
    mine = [k for k in kinds().values() if may(who, k)]
    if not r.service("desk"):
        mine = [k for k in mine if k["id"] != "tickets"]
    if not (r.links.ports and r.links.ports.on and r.links.used()):
        mine = [k for k in mine if k["id"] != "interfaces"]
    from .reportvirt import usable
    if not usable(app, who):
        mine = [k for k in mine if not k["id"].startswith("virt-")]
    from . import reportmeraki
    if not reportmeraki.usable(app, who):
        mine = [k for k in mine if not k["id"].startswith("meraki-")]
    out = {"now": now, "kinds": [{f: k[f] for f in ("id", "label", "text", "icon", "asks", "periods", "csv")} for k in mine], "periods": PERIODS, "sites": [{"id": k, "name": v or "This location"} for k, v in r.names.items()],
           "appendix": r.technical, "hide": bool(settings.current()["redact_reports"]) if r.technical else None, "today": localtime.parts(now).strftime("%Y-%m-%d"), "problem": app.monitor.problem if not app.monitor.store else None}
    asks = next((k["asks"] for k in mine if k["id"] == wanted), [])
    if "incident" in asks:
        rows = r.store.all("SELECT id, site, root, name, part, start FROM cases WHERE planned = 0 AND %s ORDER BY start DESC, id DESC LIMIT 50" % incidents.within(r.names))
        out["incidents"] = [{"id": c["id"], "text": "%s, %s" % (reports.when(c["start"]), plain("down", c["part"], c["name"])[0])} for c in rows]
    if "device" in asks or "group" in asks:
        from .devices import CATEGORIES
        rows = r.devices()
        named = lambda f: sorted({d[f] for d in rows if d[f]}, key=str.lower)          # noqa: E731
        out.update(devices=[[d["id"], d["name"]] for d in rows], categories=CATEGORIES, locations=named("location"), departments=named("department"))
    return out


def make(app, who, key, get, now):
    """One report. get: a function for the values of the address, such as get("period")."""
    k = kinds().get(key)
    if not k:
        raise UserError("there is no such report")
    r = Round(app, who, now)
    period = get("period") or (k["periods"][0] if k["periods"] else "")
    if k["periods"] and period not in k["periods"]:
        raise UserError("this report cannot be about that time")
    span = span_of(period, now, get("date"), get("from"), get("to")) if k["periods"] else None
    options = {"names": app.names()}
    for f in ("site", "device", "incident"):
        text = get(f)
        if text and not re.match(r"^\d{1,12}$", text):
            raise UserError("bad request")
        options[f] = int(text) if text else None
    for f in ("group", "place", "department"):
        options[f] = get(f)[:200]
    if options["site"] is not None and options["site"] not in r.names:
        raise UserError("bad request")
    hide = not r.technical or (get("hide") or ("1" if settings.current()["redact_reports"] else "0")) != "0"
    paper = Paper(r, k, span, options, hide, r.technical and get("appendix") == "1")
    k["make"](paper)
    return paper.finish()


def preview(report):
    """The same for the page: long tables only with their first rows, and without the values for a spreadsheet."""
    out = dict(report, values=None, table=bool(report["values"]))
    out["sections"] = [dict(s, rows=s["rows"][:SHOWN], note="The preview shows the first %d of %d rows. The files have all of them." % (SHOWN, len(s["rows"]))) if s["type"] == "table" and len(s["rows"]) > SHOWN else s for s in report["sections"]]
    return out
