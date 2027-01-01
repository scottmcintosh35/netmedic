"""Read-only Wazuh Indexer snapshots. Keep grouped findings, never the raw logs."""
import base64
import datetime
import hashlib
import json
import re
import time
from urllib.parse import urlsplit

from . import connections, notices
from .core import UserError
from .termstore import Vault

DAY = 86400
SPAN = 1800                             # the window is kept in pieces of half an hour; only those that have changed are read again
WORSE = 4102444800                      # "muted until it gets worse": the year 2100
MUTES = {"day": DAY, "week": 7 * DAY, "month": 30 * DAY, "worse": None}
FIELDS = [
    ("access", "on", "flag", False, "Enable Wazuh", "Read only. Start with Test Connection.", None),
    ("access", "url", "address", "", "Indexer URL", "HTTPS, usually https://indexer.example.org:9200. Use the name on the certificate.", None),
    ("access", "user", "text", "", "Read-only user", "Grant search access to wazuh-alerts-* and any optional indices below.", None),
    ("access", "password", "secret", "", "Password", "Encrypted with the NetMedic vault. Re-enter when changing the server, CA or user.", None),
    ("access", "ca", "pem", "", "Trusted CA certificate", "Paste the issuing CA in PEM format for a private certificate.", None),
    ("access", "dashboard", "address", "", "Dashboard URL", "Optional HTTPS link for investigation.", None),
    ("scope", "minimum", "choice", 7, "Minimum rule level", "Start at medium to reduce load.", [(0, "All"), (7, "Medium and above"), (12, "High and above"), (15, "Critical")]),
    ("scope", "every", "choice", 15, "Refresh interval", "The first refresh reads the last 24 hours, later ones only what has changed.", [(5, "5 minutes"), (15, "15 minutes"), (30, "30 minutes"), (60, "1 hour")]),
    ("scope", "quiet", "choice", 6, "Mark quiet after", "Only after a successful refresh. Quiet does not confirm recovery.", [(1, "1 hour"), (6, "6 hours"), (12, "12 hours"), (24, "24 hours")]),
    ("scope", "agents", "flag", False, "Read agent status", "Requires wazuh-monitoring-*.", None),
    ("scope", "vulns", "flag", False, "Read current vulnerabilities", "Requires wazuh-states-vulnerabilities-*.", None),
    ("scope", "notify", "flag", False, "Notify technicians of new or escalating high and critical problems", "One local notice per problem on opening or escalation, also when several computers have it. No automatic ticket creation.", None),
]
SOURCES = {"alerts": "wazuh-alerts-*", "agents": "wazuh-monitoring-*", "vulns": "wazuh-states-vulnerabilities-*"}
COLUMNS = {
    "alerts": ["timestamp", "agent.id", "agent.name", "agent.ip", "rule.id", "rule.level", "rule.description", "rule.groups",
               "data.win.system.providerName", "data.win.system.eventID", "data.win.system.channel", "data.win.eventdata.data",
               "data.win.eventdata.targetUserName", "data.win.eventdata.ipAddress", "data.win.eventdata.serviceName",
               "data.vulnerability.package.name", "data.win.eventdata.appName", "data.win.eventdata.errorCode",
               "data.srcip", "data.dstuser", "data.srcuser", "data.vulnerability.cve", "syscheck.path", "data.status", "data.url", "location"],
    "agents": ["timestamp", "id", "name", "ip", "status", "version", "agent.id", "agent.name", "agent.ip", "agent.status"],
    "vulns": ["agent.id", "agent.name", "agent.ip", "vulnerability.id", "vulnerability.severity", "package.name", "package.version",
              "vulnerability.score.base", "vulnerability.detected_at"],
}


def val(obj, path):
    for part in path.split("."):
        obj = obj.get(part) if isinstance(obj, dict) else None
    return " ".join(str(obj).split())[:512] if isinstance(obj, (str, int, float)) else ""


def stamp(value):
    try:
        d = datetime.datetime.fromisoformat(re.sub(r"([+-]\d\d)(\d\d)$", r"\1:\2", value.replace("Z", "+00:00")))
        return (d if d.tzinfo else d.replace(tzinfo=datetime.timezone.utc)).timestamp()
    except (ValueError, OverflowError, OSError):
        raise UserError("Wazuh returned an invalid timestamp. The previous snapshot was kept.")


def finding(doc):
    get = lambda path: val(doc, path)
    agent, rule = get("agent.id"), get("rule.id")
    level = get("rule.level")
    if not agent or not rule or not level.isdecimal() or len(level) > 2 or int(level) > 16:
        raise UserError("An alert has no valid agent, rule or level. Check the Wazuh index mapping.")
    provider, event = get("data.win.system.providerName"), get("data.win.system.eventID")
    message = get("data.win.eventdata.data")
    account = get("data.win.eventdata.targetUserName") or get("data.dstuser") or get("data.srcuser")
    source = get("data.win.eventdata.ipAddress") or get("data.srcip")
    cve, path = get("data.vulnerability.cve"), get("syscheck.path")
    service = get("data.win.eventdata.serviceName")
    title = get("rule.description") or "Rule " + rule
    advice = "Review the original event in Wazuh and compare it with recent changes."
    groups = doc["rule"].get("groups") or []
    auth = "authentication_failed" in groups or event == "4625" or "authentication fail" in title.lower()
    family = event
    if provider.lower() == "vmstatsprovider" and "vmware guest api is not running in a virtual machine" in message.lower() and event in ("257", "259"):
        title, family, message = "VMware Guest API error", "guest-api", ""
        advice = ("For a guest migrated to Proxmox VE, check for leftover VMware Tools or performance providers. "
                  "Confirm the guest and review dependencies before removing anything. Verify QEMU Guest Agent separately.")
    elif auth:
        advice = "Check the account, source and saved credentials. Review unexpected attempts in Wazuh."
    # Never use the record number, timestamp, firedtimes or document ID as the problem identity.
    signature = [agent, rule, provider, family, get("data.win.system.channel"), title, message, account, source,
                 cve, path, service, get("data.status"), get("data.url"), get("location")]
    key = hashlib.sha256(json.dumps(signature).encode()).hexdigest()
    # Preserve rule-specific signatures for ticket links, notices and per-rule actions.
    # Only combine this precise event family in the dashboard. Retain all other context.
    rollup = ""
    if family == "guest-api" and not auth and not any((account, source, cve, path)):
        rollup = hashlib.sha256(json.dumps([agent, provider.lower(), family] + signature[4:]).encode()).hexdigest()
    app = get("data.win.eventdata.appName")
    code = get("data.win.eventdata.errorCode")
    if not re.fullmatch(r"[A-Za-z0-9_. -]{1,80}", app):
        app = ""
    if not re.fullmatch(r"(?:0[xX])?[0-9a-fA-F]{1,16}", code):
        code = ""
    if provider and event and family != "guest-api" and not auth:
        advice = "Open Windows Event Viewer on the agent. Match the provider, event ID and time, then check nearby service and application events."
    return key, stamp(get("timestamp")), event, {
        "agent": agent, "name": get("agent.name") or agent, "ip": get("agent.ip"), "rule": rule,
        "rollup": rollup, "app": app, "code": code, "package": get("data.vulnerability.package.name"), "cve": cve,
        "level": int(level), "title": title, "provider": provider, "account": account, "source": source,
        "detail": " · ".join(filter(None, (service, cve, path))), "advice": advice,
        "category": "Authentication" if auth else "Vulnerability" if cve else "Other"}


def gather(docs, only=None):
    """Alerts in pieces of half an hour: {piece: {"count", "skipped", "rows"}}, and what is the same for each problem: {key: fields}.
    An alert that cannot be read is counted and left out. only: the pieces that were asked for."""
    parts, fields = {}, {}
    for doc in docs:
        try:
            key, at, event, facts = finding(doc)
            n, why = int(at // SPAN), None
        except (UserError, AttributeError, TypeError, ValueError) as e:
            n, why = None, str(e) if isinstance(e, UserError) else "Unexpected fields."
        if only and n not in only or n is None:
            n = min(only) if only else min(parts, default=0)          # its count then differs from that of Wazuh, and the piece is read again
        part = parts.setdefault(n, {"count": 0, "skipped": {}, "rows": {}})
        part["count"] += 1
        if why:
            part["skipped"][why] = part["skipped"].get(why, 0) + 1
            continue
        fields[key] = facts
        if len(fields) > 25000:
            raise UserError("More than 25,000 distinct problems. Raise the minimum Wazuh level.")
        row = part["rows"].setdefault(key, [at, at, 0, 0, []])
        row[:4] = min(row[0], at), max(row[1], at), row[2] + 1, max(row[3], facts["level"])
        if event and event not in row[4]:
            row[4].append(event)
    return parts, fields


def merged(parts, fields):
    """The problems of all pieces together."""
    rows = {}
    for n in sorted(parts):
        for key, (first, last, count, level, events) in parts[n]["rows"].items():
            row = rows.setdefault(key, dict(fields[key], first=first, last=last, count=0, level=level, events=[]))
            if len(rows) > 25000:
                raise UserError("More than 25,000 distinct problems. Raise the minimum Wazuh level.")
            row["count"] += count
            row["level"], row["first"], row["last"] = max(row["level"], level), min(row["first"], first), max(row["last"], last)
            row["events"].extend(e for e in events if e not in row["events"])
    return rows


def same(row):
    """What the same problem has in common on all computers; across() in wazuhrows.js shows it as one row."""
    product = row["category"] == "Vulnerability" and (row.get("package") or (re.match(r"CVE-\d{4}-\d+ affects (.+)$", row["title"], re.I) or [None, None])[1])
    what = ["product", product] if product else ["guest", row["title"], row["provider"]] if row.get("rollup") else \
        ["row"] + [row.get(k) for k in ("rule", "provider", "title", "events", "app", "code", "account", "source", "detail")]
    return hashlib.sha256(json.dumps(what).encode()).hexdigest()


def grouped(docs):
    return merged(*gather(docs))


def optional(kind, docs, skipped=None):
    """The rows of an optional source. skipped: a list that takes the reason for each entry that cannot be read."""
    rows, seen, bad = {}, set(), [] if skipped is None else skipped
    for doc in docs:
        try:
            _optional(kind, doc, rows, seen)
        except UserError as e:
            bad.append(str(e))
    if bad and not rows:
        raise UserError(bad[0])
    return list(rows.values())


def _optional(kind, doc, rows, seen):
    get = lambda path: val(doc, path)
    agent = get("agent.id") or get("id")
    name = get("agent.name") or get("name") or agent
    if kind == "agents":
        at, status = stamp(get("timestamp")), get("status") or get("agent.status")
        if not agent or not status:
            raise UserError("Agent status fields are unavailable in the monitoring index.")
        if agent != "000" and (agent not in rows or rows[agent]["at"] < at):
            rows[agent] = dict(agent=agent, name=name, status=status, at=at, version=get("version"), ip=get("agent.ip") or get("ip"))
    else:
        cve = get("vulnerability.id")
        if not cve or not agent:
            raise UserError("Missing vulnerability or agent ID.")
        row = rows.setdefault(cve, dict(cve=cve, severity=get("vulnerability.severity"), hosts={}))
        if re.fullmatch(r"CVE-\d{4}-\d+", cve, re.I):
            row["reference"] = "https://nvd.nist.gov/vuln/detail/" + cve
        row["hosts"][agent] = name
        package, version = get("package.name"), get("package.version")
        identity = (agent, cve, package, version)
        if identity not in seen:
            seen.add(identity)
            row.setdefault("details", []).append(dict(agent=agent, package=package, version=version,
                score=get("vulnerability.score.base"), detected=get("vulnerability.detected_at")))


def ask(s, path, data, method="POST"):
    token = base64.b64encode((s["user"] + ":" + s["password"]).encode()).decode()
    status, _, result = connections.request(s["url"] + path, ca=s["ca"], method=method, data=data,
                                           headers={"Authorization": "Basic " + token})
    if status != 200 or not isinstance(result, dict):
        reason = {401: "login rejected", 403: "read permission denied", 404: "index or API unavailable"}.get(status, "check the indexer URL and index permissions")
        e = UserError("Wazuh HTTP %s — %s" % (status, reason))
        e.status = status
        raise e
    if result.get("terminated_early") or result.get("timed_out") or result.get("_shards", {}).get("failed") or result.get("error"):
        raise UserError("Incomplete Wazuh response. The previous snapshot was kept.")
    return result


def narrowed(s, kind, now):
    """What limits a search to the last 24 hours and the level that was chosen."""
    filters = []
    if kind != "vulns":
        filters.append({"range": {"timestamp": {"gte": int((now - DAY)*1000), "lt": int(now*1000), "format": "epoch_millis"}}})
    if kind == "alerts":
        filters.append({"range": {"rule.level": {"gte": s["minimum"]}}})
    return filters


def tally(s, now):
    """How many alerts Wazuh has in each piece of the window: {piece: count}. None if this server cannot count like that; then everything is read."""
    try:
        r = ask(s, "/" + SOURCES["alerts"] + "/_search?allow_no_indices=false&allow_partial_search_results=false",
                {"size": 0, "track_total_hits": True, "query": {"bool": {"filter": narrowed(s, "alerts", now)}},
                 "aggs": {"pieces": {"date_histogram": {"field": "timestamp", "fixed_interval": "%ds" % SPAN, "min_doc_count": 1}}}})
    except UserError as e:
        if getattr(e, "status", None) == 400:
            return None
        raise
    try:
        out = {int(b["key"]) // (SPAN * 1000): int(b["doc_count"]) for b in r["aggregations"]["pieces"]["buckets"]}
        return out if sum(out.values()) == r["hits"]["total"]["value"] else None
    except (KeyError, TypeError, ValueError):
        return None


def documents(s, kind, now, probe=False, only=None):
    """only: the pieces of the window to read; without it, all of it."""
    filters = narrowed(s, kind, now)
    if only:
        filters.append({"bool": {"minimum_should_match": 1, "should": [{"range": {"timestamp": {
            "gte": n * SPAN * 1000, "lt": (n + 1) * SPAN * 1000, "format": "epoch_millis"}}} for n in sorted(only)]}})
    query = {"size": 0 if probe else 1000, "_source": COLUMNS[kind], "sort": ["_doc"], "track_total_hits": True,
             "query": {"bool": {"filter": filters}}}
    path = "/" + SOURCES[kind] + "/_search?allow_no_indices=false&allow_partial_search_results=false"
    cursor, seen = "", set()
    try:
        page = ask(s, path if probe else path + "&scroll=2m", query)
        cursor = page.get("_scroll_id")
        total = page.get("hits", {}).get("total")
        if isinstance(total, dict):
            total = total.get("value") if total.get("relation") == "eq" else None
        if type(total) is not int or total < 0 or total > 600000:
            raise UserError("Missing or excessive Wazuh result count. Check the URL or raise the minimum level.")
        if probe:
            return
        while len(seen) < total:
            hits = page.get("hits", {}).get("hits")
            if not hits:
                raise UserError("Incomplete Wazuh search. The previous snapshot was kept.")
            before = len(seen)
            for hit in hits:
                ident = (hit.get("_index"), hit.get("_id"))
                if not all(ident):
                    raise UserError("Wazuh search returned an invalid document.")
                if ident not in seen:
                    seen.add(ident)
                    yield hit["_source"] if isinstance(hit.get("_source"), dict) else {}
            if len(seen) == total:
                break
            if not cursor or before == len(seen) or len(seen) > total:
                raise UserError("Wazuh search did not return a complete set of results.")
            page = ask(s, "/_search/scroll", {"scroll": "2m", "scroll_id": cursor})
            cursor = page.get("_scroll_id") or cursor
    finally:
        if cursor:
            try:
                ask(s, "/_search/scroll", {"scroll_id": [cursor]}, "DELETE")
            except UserError:
                pass  # Only the temporary search context expires. Indexed events are never changed.


class Wazuh(connections.Service):
    name, title, fields = "wazuh", "Wazuh", FIELDS
    groups = [("access", "Read-only connection", "Use the Wazuh Indexer, not the dashboard or manager API."),
              ("scope", "Problem grouping", "Matching events share one problem per agent. Raw logs stay in Wazuh.")]
    where = ("url", "user", "ca")
    needs = {"on": ("password",)}

    def __init__(self, links):
        self.progress, self.kept = {}, None          # kept: (settings, pieces, fields) of the last refresh, in memory only
        self.vault = Vault(links.data)
        super().__init__(links)

    def inward(self, stored):
        if isinstance(stored.get("password"), dict):
            return dict(stored, password=self.vault.open(stored["password"].get("sealed", "")))
        return stored

    def outward(self, values):
        return dict(values, password={"sealed": self.vault.seal(values["password"])}) if values.get("password") else values

    def for_backup(self, private, sealed=False):
        out = super().for_backup(private)
        return self.outward(out) if sealed else out

    def fitting(self, stored):
        try:
            values = self.inward(stored)
        except UserError:
            values = dict(stored, password="", left_out=["password"])
        return super().fitting(values)

    def check(self, s):
        for key in ("url", "dashboard"):
            u = urlsplit(s[key])
            if s[key] and (u.scheme != "https" or not u.hostname or u.username is not None):
                raise UserError("Use an HTTPS address without embedded credentials.")
        if ":" in s["user"] or re.search(r"[\x00-\x1f]", s["user"]):
            raise UserError("Invalid Wazuh username.")
        if s["on"] and not all(s[k] for k in ("user", "password", "url")):
            raise UserError("Enter the indexer URL, user and password.")
        return s

    def marks(self):
        return {r["signature"]: r["level"] for r in self.links.db.all("SELECT signature,level FROM wazuh_issue WHERE current=1")}

    def try_settings(self, data):
        if not isinstance(data, dict):
            raise UserError("Invalid Wazuh settings.")
        s = self.cleaned(dict(data, on=True))
        steps = []
        for kind in SOURCES:
            if s.get(kind, True):
                try:
                    list(documents(s, kind, time.time(), True))
                    steps.append(dict(ok=True, text=SOURCES[kind] + " is searchable."))
                except UserError as e:
                    steps.append(dict(ok=False, text=SOURCES[kind] + " — " + str(e)))
        return steps

    def moved(self):
        super().moved()
        self.kept = None
        self.links.db.write(("DELETE FROM wazuh_issue", ()), ("DELETE FROM wazuh_extra", ()))

    def round(self, now):
        s = self.set
        if not self.on:
            raise UserError("Wazuh is disabled.")
        started = time.monotonic()

        def stream(kind, only=None):
            self.progress = {"stage": kind, "processed": 0}
            for n, doc in enumerate(documents(s, kind, now, only=only), 1):
                self.progress["processed"] = n
                yield doc

        counts, kept, read = tally(s, now), self.kept, 0
        parts, fields = {}, {}
        if counts and kept and kept[0] is s:          # a piece with as many alerts as last time has not changed: alerts are only ever added, or fall out of the window
            parts, fields = {n: p for n, p in kept[1].items() if counts.get(n) == p["count"]}, kept[2]
        missing = set(counts or ()) - set(parts)
        if missing or not parts:
            fresh, more = gather(stream("alerts", missing if parts else None), missing if parts else None)
            read = sum(p["count"] for p in fresh.values())
            parts.update(fresh)
            fields = dict(fields, **more)
        rows = merged(parts, fields)
        skipped = {}
        for p in parts.values():
            for why, n in p["skipped"].items():
                skipped[why] = skipped.get(why, 0) + n
        if skipped and not rows:
            raise UserError("None of the %d alerts could be read. %s" % (sum(skipped.values()), max(skipped, key=skipped.get)))
        extra = {}
        for kind in ("agents", "vulns"):
            if s[kind]:
                try:
                    bad = []
                    extra[kind] = {"rows": optional(kind, stream(kind), bad), "skipped": len(bad)}
                except UserError as e:
                    extra[kind] = {"error": str(e), "rows": []}
        with self.lock:
            if self.set is not s or not self.on:
                raise UserError("Wazuh settings changed during refresh. Retry with the current settings.")
            self.publish(rows, extra, now)
            self.kept = (s, parts, {k: fields[k] for k in rows})
        self.progress = {"stage": "complete", "seconds": round(time.monotonic() - started, 1)}
        return {"events": sum(r["count"] for r in rows.values()), "problems": len(rows), "read": read,
                "skipped": sum(skipped.values()), "why": max(skipped, key=skipped.get) if skipped else ""}

    def publish(self, rows, extra, now):
        db, s = self.links.db, self.set
        old = {r["signature"]: r for r in db.all("SELECT * FROM wazuh_issue")}
        steps = [("DELETE FROM wazuh_extra", ()), ("UPDATE wazuh_issue SET quiet=1, current=0", ())]
        steps.extend(("INSERT INTO wazuh_extra VALUES (?,?)", (k, json.dumps(v))) for k, v in extra.items())
        tell = []
        for key, row in rows.items():
            prior = old.get(key)
            quiet = row["last"] <= now - s["quiet"] * 3600
            worse = False
            if prior and prior["muted"] >= WORSE:          # until it gets worse: also when there are far more alerts than at that time
                row["mute_count"] = was = json.loads(prior["payload"]).get("mute_count") or row["count"]
                worse = row["count"] >= max(3 * was, was + 20)
            escalation = prior and (row["level"] > prior["level"] or worse)
            if escalation:
                row.pop("mute_count", None)
            reopened = prior and prior["quiet"] and not quiet and row["last"] > prior["last"]
            ack = prior["ack"] if prior and not (escalation or reopened) else ""
            muted = prior["muted"] if prior and not escalation else 0
            if s["notify"] and not quiet and row["level"] >= 12 and muted <= now and (not prior or escalation or reopened):
                tell.append((key, row))
            values = (row["last"], row["level"], json.dumps(row), quiet, ack, muted, key)
            if prior:
                steps.append(("UPDATE wazuh_issue SET last=?,level=?,payload=?,quiet=?,ack=?,muted=?,current=1 WHERE signature=?", values))
            else:
                steps.append(("INSERT INTO wazuh_issue(last,level,payload,quiet,ack,muted,signature) VALUES(?,?,?,?,?,?,?)", values))
        steps.append(("DELETE FROM wazuh_issue WHERE last < ?", (now - 30 * DAY,)))
        db.write(*steps)
        store = self.links.monitor.store
        if store:
            groups, having = {}, {}
            for key, row in tell:
                groups.setdefault(same(row), []).append((key, row))
            for row in rows.values() if groups else ():
                if row["last"] > now - s["quiet"] * 3600:
                    having.setdefault(same(row), set()).add(row["agent"])
            for what, found in groups.items():          # one for each problem, however many computers have it
                top = max((row for _, row in found), key=lambda row: row["level"])
                new, n = len({row["agent"] for _, row in found}), len(having[what])
                who = "Agent %s" % top["agent"] if n == 1 else "%d computers have the same problem, %s" % (n, "all of them new or worse" if new == n else "%d of them new or worse" % new)
                notices.add(store, now, "warning", "problem", "Wazuh · level %d" % top["level"],
                            "%s · rule %s. Review the problem in Wazuh." % (who, top["rule"]),
                            link="#/wazuh", tag="wazuh:" + what, technical=True)

    def change(self, keys, action, who, now, until="day"):
        """keys: one problem, or several that are shown as one row. until: how long they are muted, see MUTES."""
        keys = [keys] if isinstance(keys, int) else keys
        if not isinstance(keys, list) or not 0 < len(keys) <= 5000 or any(type(k) is not int or not 0 < k < 10 ** 15 for k in keys):
            raise UserError("Unknown Wazuh problems.")
        if action not in ("ack", "undo", "mute", "resume") or not isinstance(until, str) or until not in MUTES:
            raise UserError("Unknown Wazuh action.")
        with self.lock:
            db, steps = self.links.db, []
            for key in dict.fromkeys(keys) if self.on else ():
                r = db.one("SELECT payload FROM wazuh_issue WHERE id=?", key)
                if not r:
                    continue
                if action in ("ack", "undo"):
                    steps.append(("UPDATE wazuh_issue SET ack=? WHERE id=?", (who if action == "ack" else "", key)))
                    continue
                row = json.loads(r["payload"])
                row.pop("mute_count", None)
                if action == "mute" and until == "worse":
                    row["mute_count"] = row["count"]
                end = 0 if action == "resume" else WORSE if until == "worse" else now + MUTES[until]
                steps.append(("UPDATE wazuh_issue SET muted=?, payload=? WHERE id=?", (end, json.dumps(row), key)))
            if not steps:
                raise UserError("This Wazuh problem is unavailable.")
            db.write(*steps)

    def state(self):
        state = super().state()
        state["progress"] = dict(self.progress) if self.busy or not state.get("error") else {}
        return state

    def page(self, now, devices, device_id=None):
        with self.lock:
            result = dict(now=now, state=self.state(), dashboard=self.set["dashboard"], rows=[], extra={}, minimum=self.set["minimum"])
            if not self.on or not self.links.used():
                return result
            store = self.links.monitor.store
            matches, guests = {}, {}
            virtual = self.links.virtual
            if devices and virtual and virtual.used():
                enabled = {x.name for x in virtual.all() if x.on}
                for guest in virtual.db.parts("guest"):
                    if guest["service"] not in enabled or guest["data"].get("template"):
                        continue
                    for value in [guest["name"]] + guest["data"].get("ips", []):
                        if value:
                            guests.setdefault(value.lower(), set()).add(guest["id"])
            if store and devices:
                for d in store.all("SELECT id,name,ip,address FROM device WHERE state='known'"):
                    for v in (d["name"], d["ip"], d["address"]):
                        if v:
                            matches.setdefault(v.lower(), set()).add(d["id"])
            db = self.links.db
            def match(row):
                ids = matches.get(row["name"].lower(), set()) | matches.get(row.get("ip", "").lower(), set())
                if len(ids) == 1:
                    row["device"] = next(iter(ids))
                elif len(ids) > 1:
                    row["ambiguous"] = True

            for r in db.all("SELECT * FROM wazuh_issue ORDER BY quiet,level DESC,last DESC"):
                row = json.loads(r["payload"])
                match(row)
                if device_id is not None:
                    if row.get("device") == device_id and not r["quiet"]:
                        result["rows"].append(dict(id=r["id"], title=row["title"], level=r["level"]))
                    continue
                vm = guests.get(row["name"].lower(), set()) | guests.get(row["ip"].lower(), set())
                result["rows"].append(dict(row, id=r["id"], guest=next(iter(vm)) if len(vm) == 1 else None, quiet=bool(r["quiet"]), ack=r["ack"], current=bool(r["current"]),
                                           muted=r["muted"], device=row.get("device")))
            if device_id is not None:
                return result
            result["extra"] = {r["kind"]: json.loads(r["payload"]) for r in db.all("SELECT * FROM wazuh_extra") if self.set[r["kind"]]}
            for agent in result["extra"].get("agents", {}).get("rows", []):
                match(agent)
            return result
