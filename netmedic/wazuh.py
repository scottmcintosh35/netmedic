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
FIELDS = [
    ("access", "on", "flag", False, "Enable Wazuh", "Read only. Start with Test Connection.", None),
    ("access", "url", "address", "", "Indexer URL", "HTTPS, usually https://indexer.example.org:9200. Use the name on the certificate.", None),
    ("access", "user", "text", "", "Read-only user", "Grant search access to wazuh-alerts-* and any optional indices below.", None),
    ("access", "password", "secret", "", "Password", "Encrypted with the NetMedic vault. Re-enter when changing the server, CA or user.", None),
    ("access", "ca", "pem", "", "Trusted CA certificate", "Paste the issuing CA in PEM format for a private certificate.", None),
    ("access", "dashboard", "address", "", "Dashboard URL", "Optional HTTPS link for investigation.", None),
    ("scope", "minimum", "choice", 7, "Minimum rule level", "Start at medium to reduce load.", [(0, "All"), (7, "Medium and above"), (12, "High and above"), (15, "Critical")]),
    ("scope", "every", "choice", 15, "Refresh interval", "Each refresh searches the last 24 hours.", [(5, "5 minutes"), (15, "15 minutes"), (30, "30 minutes"), (60, "1 hour")]),
    ("scope", "quiet", "choice", 6, "Mark quiet after", "Only after a successful refresh. Quiet does not confirm recovery.", [(1, "1 hour"), (6, "6 hours"), (12, "12 hours"), (24, "24 hours")]),
    ("scope", "agents", "flag", False, "Read agent status", "Requires wazuh-monitoring-*.", None),
    ("scope", "vulns", "flag", False, "Read current vulnerabilities", "Requires wazuh-states-vulnerabilities-*.", None),
    ("scope", "notify", "flag", False, "Notify technicians of new or escalating high and critical problems", "One local notice per problem on opening or escalation. No automatic ticket creation.", None),
]
SOURCES = {"alerts": "wazuh-alerts-*", "agents": "wazuh-monitoring-*", "vulns": "wazuh-states-vulnerabilities-*"}
COLUMNS = {
    "alerts": ["timestamp", "agent.id", "agent.name", "agent.ip", "rule.id", "rule.level", "rule.description", "rule.groups",
               "data.win.system.providerName", "data.win.system.eventID", "data.win.system.channel", "data.win.eventdata.data",
               "data.win.eventdata.targetUserName", "data.win.eventdata.ipAddress", "data.win.eventdata.serviceName",
               "data.srcip", "data.dstuser", "data.srcuser", "data.vulnerability.cve", "syscheck.path", "data.status", "data.url", "location"],
    "agents": ["timestamp", "id", "name", "ip", "status", "version", "agent.id", "agent.name", "agent.ip", "agent.status"],
    "vulns": ["agent.id", "agent.name", "agent.ip", "vulnerability.id", "vulnerability.severity", "package.name", "package.version"],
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
    return key, stamp(get("timestamp")), event, {
        "agent": agent, "name": get("agent.name") or agent, "ip": get("agent.ip"), "rule": rule,
        "level": int(level), "title": title, "provider": provider, "account": account, "source": source,
        "detail": " · ".join(filter(None, (service, cve, path))), "advice": advice,
        "category": "Authentication" if auth else "Vulnerability" if cve else "Other"}


def grouped(docs):
    rows = {}
    for doc in docs:
        key, at, event, fields = finding(doc)
        if key not in rows:
            rows[key] = dict(fields, first=at, last=at, count=0, events=[])
        if len(rows) > 25000:
            raise UserError("More than 25,000 distinct problems. Raise the minimum Wazuh level.")
        row = rows[key]
        row["count"] += 1
        row["level"] = max(row["level"], fields["level"])
        row["first"], row["last"] = min(row["first"], at), max(row["last"], at)
        if event and event not in row["events"]:
            row["events"].append(event)
    return rows


def optional(kind, docs):
    rows = {}
    for doc in docs:
        get = lambda path: val(doc, path)
        agent = get("agent.id") or get("id")
        name = get("agent.name") or get("name") or agent
        if kind == "agents":
            at, status = stamp(get("timestamp")), get("status") or get("agent.status")
            if not agent or not status:
                raise UserError("Agent status fields are unavailable in the monitoring index.")
            if agent != "000" and (agent not in rows or rows[agent]["at"] < at):
                rows[agent] = dict(agent=agent, name=name, status=status, at=at, version=get("version"))
        else:
            cve = get("vulnerability.id")
            if not cve or not agent:
                raise UserError("Missing vulnerability or agent ID.")
            row = rows.setdefault(cve, dict(cve=cve, severity=get("vulnerability.severity"), hosts={}))
            row["hosts"][agent] = name
    return list(rows.values())


def ask(s, path, data, method="POST"):
    token = base64.b64encode((s["user"] + ":" + s["password"]).encode()).decode()
    status, _, result = connections.request(s["url"] + path, ca=s["ca"], method=method, data=data,
                                           headers={"Authorization": "Basic " + token})
    if status != 200 or not isinstance(result, dict):
        reason = {401: "login rejected", 403: "read permission denied", 404: "index or API unavailable"}.get(status, "check the indexer URL and index permissions")
        raise UserError("Wazuh HTTP %s — %s" % (status, reason))
    if result.get("terminated_early") or result.get("timed_out") or result.get("_shards", {}).get("failed") or result.get("error"):
        raise UserError("Incomplete Wazuh response. The previous snapshot was kept.")
    return result


def documents(s, kind, now, probe=False):
    filters = []
    if kind != "vulns":
        filters.append({"range": {"timestamp": {"gte": int((now - DAY)*1000), "lt": int(now*1000), "format": "epoch_millis"}}})
    if kind == "alerts":
        filters.append({"range": {"rule.level": {"gte": s["minimum"]}}})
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
                if not all(ident) or not isinstance(hit.get("_source"), dict):
                    raise UserError("Wazuh search returned an invalid document.")
                if ident not in seen:
                    seen.add(ident)
                    yield hit["_source"]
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
        self.links.db.write(("DELETE FROM wazuh_issue", ()), ("DELETE FROM wazuh_extra", ()))

    def round(self, now):
        s = self.set
        if not self.on:
            raise UserError("Wazuh is disabled.")
        rows = grouped(documents(s, "alerts", now))
        extra = {}
        for kind in ("agents", "vulns"):
            if s[kind]:
                try:
                    extra[kind] = {"rows": optional(kind, documents(s, kind, now))}
                except UserError as e:
                    extra[kind] = {"error": str(e), "rows": []}
        with self.lock:
            if self.set is not s or not self.on:
                raise UserError("Wazuh settings changed during refresh. Retry with the current settings.")
            self.publish(rows, extra, now)
        return {"events": sum(r["count"] for r in rows.values()), "problems": len(rows)}

    def publish(self, rows, extra, now):
        db, s = self.links.db, self.set
        old = {r["signature"]: r for r in db.all("SELECT * FROM wazuh_issue")}
        steps = [("DELETE FROM wazuh_extra", ()), ("UPDATE wazuh_issue SET quiet=1, current=0", ())]
        steps.extend(("INSERT INTO wazuh_extra VALUES (?,?)", (k, json.dumps(v))) for k, v in extra.items())
        tell = []
        for key, row in rows.items():
            prior = old.get(key)
            quiet = row["last"] <= now - s["quiet"] * 3600
            escalation = prior and row["level"] > prior["level"]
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
            for key, row in tell:
                notices.add(store, now, "warning", "problem", "Wazuh · level %d" % row["level"],
                            "Agent %s · rule %s. Review the problem in Wazuh." % (row["agent"], row["rule"]),
                            link="#/wazuh", tag="wazuh:" + key, technical=True)

    def change(self, key, action, who, now):
        with self.lock:
            db = self.links.db
            if not self.on or not db.one("SELECT id FROM wazuh_issue WHERE id=?", key):
                raise UserError("This Wazuh problem is unavailable.")
            if action in ("ack", "undo"):
                db.write(("UPDATE wazuh_issue SET ack=? WHERE id=?", (who if action == "ack" else "", key)))
            elif action in ("mute", "resume"):
                db.write(("UPDATE wazuh_issue SET muted=? WHERE id=?", (now + DAY if action == "mute" else 0, key)))
            else:
                raise UserError("Unknown Wazuh action.")

    def page(self, now, devices):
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
            for r in db.all("SELECT * FROM wazuh_issue ORDER BY quiet,level DESC,last DESC"):
                row = json.loads(r["payload"])
                ids = matches.get(row["name"].lower(), set()) | matches.get(row["ip"].lower(), set())
                vm = guests.get(row["name"].lower(), set()) | guests.get(row["ip"].lower(), set())
                result["rows"].append(dict(row, id=r["id"], guest=next(iter(vm)) if len(vm) == 1 else None, quiet=bool(r["quiet"]), ack=r["ack"], current=bool(r["current"]),
                                           muted=r["muted"], device=next(iter(ids)) if len(ids) == 1 else None))
            result["extra"] = {r["kind"]: json.loads(r["payload"]) for r in db.all("SELECT * FROM wazuh_extra") if self.set[r["kind"]]}
            return result
