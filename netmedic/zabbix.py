"""The connection to Zabbix: its problems, its hosts, and the measurements that NetMedic can send to it.

It only reads until an administrator allows more. Then a technician can acknowledge a problem with a click, and NetMedic can
send what it measures. It never acknowledges anything by itself, and it cannot close a problem at all.
"""
import json
import pkgutil
import re
import socket
import struct
import time
import zlib

from . import devices, journal, ldap, unify, zabbix_words
from .connections import MISSING, Refused, Service, Unsure, host_of, patience, reachable, request, without
from .core import VERSION, UserError
from .privacy import safe_note
from .settings import host_name

LEVELS = [(0, "Not classified"), (1, "Information"), (2, "Warning"), (3, "Average"), (4, "High"), (5, "Disaster")]
LOOK = ["untested", "untested", "attention", "attention", "problem", "problem"]
EVERY = [(1, "1 minute"), (2, "2 minutes"), (5, "5 minutes"), (10, "10 minutes"), (15, "15 minutes"), (30, "30 minutes"), (60, "1 hour")]
FIELDS = [
    ("read", "on", "flag", False, "Use Zabbix", "NetMedic shows the problems of Zabbix. It only reads.", None),
    ("read", "url", "address", "", "Address of Zabbix", "As in the browser, for example https://zabbix.example.com or https://example.com/zabbix.", None),
    ("read", "token", "secret", "", "API token", "Made in Zabbix at Users > API tokens. Its user only needs to read the host groups that you want to see here.", None),
    ("read", "every", "choice", 2, "Synchronize every", "", EVERY),
    ("read", "least", "choice", 2, "Show problems from", "", LEVELS),
    ("read", "groups", "text", "", "Only these host groups", "One in each line, written as in Zabbix. Empty: all that the token may see.", None),
    ("read", "days", "choice", 7, "Read old problems of the last", "At the first synchronization. After that, NetMedic keeps them as long as its own history.", [(1, "day"), (7, "7 days"), (30, "30 days"), (90, "90 days")]),
    ("read", "widget", "flag", True, "Show the problems on the start page", "", None),
    ("read", "ca", "pem", "", "Certificate of your own certificate authority", "Only if the certificate of Zabbix was issued inside your company. Paste it as text (PEM).", None),
    ("read", "plain", "flag", False, "Allow an address without encryption (http://)", "The token can then be read on the way. Use it only in a protected network.", None),
    ("ack", "ack", "flag", False, "Technicians may acknowledge problems", "They write a text, and Zabbix shows it with their name. NetMedic never does this by itself, and it cannot close a problem.", None),
    ("ack", "write_token", "secret", "", "Separate API token for acknowledging", "Its user needs to read the hosts, and a role that may acknowledge problems. Empty: the token above.", None),
    ("send", "send", "flag", False, "Send the measurements of NetMedic to Zabbix", "Once a minute: whether each watched part works, its response time and its packet loss.", None),
    ("send", "host", "line", "NetMedic", "Name of the host in Zabbix", "The technical name of a host that you make in Zabbix and to which you link the template. Its problems are not shown here, because NetMedic knows them already.", None),
    ("send", "way", "choice", "api", "How they are sent", "The second way is for Zabbix before 7.0. It needs no token and is not encrypted.", [("api", "Over the API, encrypted (Zabbix 7.0 and newer)"), ("trapper", "To the trapper port of the Zabbix server")]),
    ("send", "server", "line", "", "Zabbix server or proxy", "Only for the trapper port. Empty: the same computer as the address above.", None),
    ("send", "port", "number", 10051, "Trapper port", "", (1, 65535)),
]
GROUPS = [("read", "Reading", "Works with Zabbix 6.0 and newer."), ("ack", "Acknowledging", "Writes to Zabbix. It is off until you allow it, and whoever does it needs the permission \"Acknowledge problems in Zabbix\"."),
          ("send", "Sending measurements", "Writes to Zabbix. Import the template first, make a host with it, and enter the name of that host here.")]
MANY, HOSTS_EVERY, KEEP_SENDING, PAGE = 2000, 3600, 86400, 50
EVENT = ["eventid", "objectid", "clock", "name", "severity", "acknowledged", "r_eventid", "suppressed", "opdata"]
TEMPLATE = "zabbix_template.yaml"
SPOKEN = [(r"not authori[sz]ed|session terminated|re-login", "Zabbix does not accept the API token"), (r"token expired", "the API token has expired; make a new one in Zabbix"), (r"api access.*(denied|disabled)|no permissions to call", "the role of this user does not allow this in the API of Zabbix"),
          (r"no permissions to|does not have permission", "the role of the user behind this token does not allow that in Zabbix"), (r"incorrect method|method not found", "this version of Zabbix does not know that function")]


def number(text):
    """7.0.3 -> (7, 0)"""
    m = re.match(r"^(\d+)\.(\d+)", str(text or ""))
    return (int(m.group(1)), int(m.group(2))) if m else (0, 0)


def template():
    return pkgutil.get_data("netmedic", TEMPLATE).decode("utf-8")


class Zabbix(Service):
    name, title, fields, groups, writes, where = "zabbix", "Zabbix", FIELDS, GROUPS, True, ("url",)

    def __init__(self, links):
        self.version, self.sending, self.send_due, self.known = None, False, 0.0, None          # known: the targets that Zabbix was told about, and when
        super().__init__(links)

    def check(self, s):
        if s["on"] and not (s["url"] and s["token"]):
            raise UserError("Zabbix needs its address and an API token")
        if s["send"] and not s["host"]:
            raise UserError("enter the name of the host in Zabbix that gets the measurements")
        return s

    def save(self, data):
        self.version, self.known, self.send_due = None, None, 0.0
        super().save(data)

    def moved(self):
        self.links.db.write(("DELETE FROM problem", ()), ("DELETE FROM service WHERE name = 'zabbix:send'", ()))
        super().moved()

    # --- talking to it

    def call(self, method, params, s=None, token=None):
        """One call of the API. Raises Refused with an explanation when Zabbix says no."""
        s = s or self.set
        head, body = {}, {"jsonrpc": "2.0", "method": method, "params": params, "id": 1}
        if method != "apiinfo.version":
            token = token or s["token"]
            if number(self.version or self.ask_version(s)) >= (6, 4):
                head["Authorization"] = "Bearer " + token
            else:
                body["auth"] = token
        status, headers, answer = request(s["url"] + "/api_jsonrpc.php", s["ca"], s["plain"], data=body, headers=head)
        if status != 200:
            raise Refused("%s answers with status %d%s" % (host_of(s["url"]), status, "; is the address right?" if status in (403, 404) else ""), status, patience(headers))
        if not isinstance(answer, dict) or not ("result" in answer or "error" in answer):
            raise Refused("%s does not answer like Zabbix; is the address right?" % host_of(s["url"]), status)
        if "error" in answer:
            e = answer["error"] if isinstance(answer["error"], dict) else {}
            said = without("%s %s" % (e.get("message", ""), e.get("data", "")), token, s["token"], s["write_token"])
            raise Refused(next((words for p, words in SPOKEN if re.search(p, said, re.I)), "Zabbix says: " + said), status)
        return answer["result"]

    def ask_version(self, s):
        v = self.call("apiinfo.version", [], s)
        if s is self.set:
            self.version = v
        if number(v) < (5, 4):
            raise UserError("this is Zabbix %s; NetMedic needs 6.0 or newer" % safe_note(str(v))[:20])
        return v

    def _in_groups(self, s=None):
        """{"groupids": [...]} of the chosen host groups, or {} for all."""
        s = s or self.set
        wanted = list(dict.fromkeys(x.strip() for x in s["groups"].split("\n") if x.strip()))
        if not wanted:
            return {}
        found = self.call("hostgroup.get", {"output": ["groupid", "name"], "filter": {"name": wanted}}, s)
        missing = set(wanted) - {g["name"] for g in found}
        if missing:
            raise UserError("Zabbix has no host group called %s, or the token may not see it" % ", ".join(sorted(missing))[:200])
        return {"groupids": [g["groupid"] for g in found]}

    # --- reading

    def round(self, now):
        db, s = self.links.db, self.set
        old = db.one("SELECT * FROM service WHERE name = 'zabbix'") or {}
        info = unify.stored_json(old.get("info"))
        self.version = None                                # it may have been updated
        version, only = self.ask_version(s), self._in_groups()
        levels = {"severities": list(range(s["least"], 6))}
        about = dict({"output": EVENT, "selectHosts": ["hostid", "host", "name"], "selectAcknowledges": "extend", "source": 0, "object": 0}, **levels)
        if number(version) < (7, 0):
            about["select_acknowledges"] = "extend"         # its old name; the other one is ignored there
        active = {p["eventid"]: p for p in self.call("problem.get", dict({"output": ["eventid"], "source": 0, "object": 0, "sortfield": ["eventid"], "sortorder": "DESC", "limit": MANY}, **dict(levels, **only)))}
        since = old["worked"] - 900 if old.get("worked") and info.get("least") == s["least"] and info.get("groups") == s["groups"] else now - s["days"] * 86400
        events = {e["eventid"]: e for e in self.call("event.get", dict(about, value=1, time_from=int(since), sortfield=["clock", "eventid"], sortorder="DESC", limit=MANY, **only))}
        ours = {r["event"]: r for r in db.all("SELECT event, end FROM problem")}
        more = [i for i in set(active) | {k for k, r in ours.items() if r["end"] is None} if i not in events]
        for i in range(0, len(more), 500):
            events.update({e["eventid"]: e for e in self.call("event.get", dict(about, eventids=more[i:i + 500]))})
        ends, ids = {}, sorted({e["r_eventid"] for e in events.values() if e.get("r_eventid") not in (None, "", "0")})
        for i in range(0, len(ids), 500):
            ends.update({e["eventid"]: float(e["clock"]) for e in self.call("event.get", {"output": ["eventid", "clock"], "eventids": ids[i:i + 500]})})
        steps, own = [], s["host"] if s["send"] else None
        for k, e in events.items():
            hosts = [{"id": h["hostid"], "host": h["host"], "name": h["name"]} for h in e.get("hosts") or []]
            if own and any(h["host"] == own for h in hosts):
                continue
            over = e.get("r_eventid") not in (None, "", "0")
            end = ends.get(e["r_eventid"], now) if over else None if k in active else now          # its trigger was turned off or deleted
            said = [{"time": float(a["clock"]), "who": " ".join(x for x in (a.get("name"), a.get("surname")) if x) or a.get("username") or "", "text": safe_note(a.get("message") or "")[:2000], "did": int(a.get("action") or 0)} for a in e.get("acknowledges") or []]
            steps.append(("INSERT OR REPLACE INTO problem (event, trigger, host, name, severity, start, end, acked, suppressed, data, seen) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                          (k, e.get("objectid"), hosts[0]["id"] if hosts else None, safe_note(e["name"])[:500], int(e["severity"]), float(e["clock"]), end, int(e.get("acknowledged") == "1"), int(e.get("suppressed") == "1"), json.dumps({"hosts": hosts, "values": safe_note(e.get("opdata") or "")[:500], "said": said, "cut": not over and end is not None}), now)))
        lost = [k for k, r in ours.items() if r["end"] is None and k not in events]
        steps += [("UPDATE problem SET end = ? WHERE event = ?", (now, k)) for k in lost]          # Zabbix has deleted them
        if steps:
            db.write(*steps)
        if not info.get("hosts_at") or not 0 <= now - info["hosts_at"] < HOSTS_EVERY or not old.get("next"):
            info["hosts"], info["hosts_at"] = self.read_hosts(only, now), now
        self.pair(now)
        return dict(info, version=version, least=s["least"], groups=s["groups"], active=db.one("SELECT count(*) AS n FROM problem WHERE end IS NULL")["n"], linked=len(unify.linked(self.links, "zabbix")[0]))

    def hosts(self, only, **more):
        """The hosts as NetMedic keeps them: [(number, name, {...})]."""
        named = "selectHostGroups" if number(self.version or self.ask_version(self.set)) >= (6, 2) else "selectGroups"
        found = self.call("host.get", dict({"output": ["hostid", "host", "name", "status", "maintenance_status", "description"], "selectInterfaces": ["ip", "dns", "useip", "main", "type", "available"], "selectParentTemplates": ["name"], named: ["groupid", "name"],
                                            "selectInventory": ["type", "vendor", "model", "serialno_a", "asset_tag", "location", "macaddress_a", "macaddress_b", "os"]}, **dict(only, **more)))
        out = []
        for h in found:
            inv = h["inventory"] if isinstance(h.get("inventory"), dict) else {}
            faces = sorted(h.get("interfaces") or [], key=lambda i: (i["main"] != "1", int(i["type"])))
            out.append((h["hostid"], h["name"], {"host": h["host"], "address": next((i["ip"] if i["useip"] == "1" else i["dns"] for i in faces if (i["ip"] if i["useip"] == "1" else i["dns"])), ""), "addresses": sorted({i["ip"] for i in faces if i["ip"]}), "names": sorted({i["dns"] for i in faces if i["dns"]}),
                                                 "macs": [m for m in (_mac(inv.get("macaddress_a")), _mac(inv.get("macaddress_b"))) if m], "groups": [g["name"] for g in h.get("hostgroups") or h.get("groups") or []], "templates": [t["name"] for t in h.get("parentTemplates") or []],
                                                 "off": h["status"] == "1", "maintenance": h["maintenance_status"] == "1", "silent": any(i.get("available") == "2" for i in faces), "text": safe_note(h.get("description") or "")[:500], **{k: safe_note(inv.get(v) or "")[:200] for k, v in (("type", "type"), ("maker", "vendor"), ("model", "model"), ("serial", "serialno_a"), ("asset", "asset_tag"), ("location", "location"), ("os", "os"))}}))
        return out

    def read_hosts(self, only, now):
        found, own = self.hosts(only), self.set["host"] if self.set["send"] else None
        found = [h for h in found if h[2]["host"] != own]
        self.links.db.write(("DELETE FROM remote WHERE service = 'zabbix' AND kind = 'host'", ()), *[("INSERT INTO remote VALUES ('zabbix', 'host', ?, ?, ?, ?)", (ref, name[:300], json.dumps(data), now)) for ref, name, data in found])
        gone = [r["ref"] for r in self.links.db.all("SELECT ref FROM link WHERE service = 'zabbix' AND ref NOT IN (SELECT ref FROM remote WHERE service = 'zabbix' AND kind = 'host')")]
        if gone and not only:
            self.links.db.write(*[("DELETE FROM link WHERE service = 'zabbix' AND ref = ?", (r,)) for r in gone])
        return len(found)

    def things(self):
        """The hosts as unify.match() wants them."""
        out = []
        for r in self.links.db.all("SELECT ref, name, data FROM remote WHERE service = 'zabbix' AND kind = 'host' ORDER BY name COLLATE NOCASE"):
            d = unify.stored_json(r["data"])
            out.append({"ref": r["ref"], "name": r["name"], "names": [r["name"], d.get("host")] + d.get("names", []), "addresses": d.get("addresses", []), "macs": d.get("macs", []), "data": d})
        return out

    def pair(self, now):
        return unify.join(self.links, "zabbix", self.things(), now)

    # --- the import of hosts

    def host_groups(self):
        return [{"id": g["groupid"], "name": g["name"]} for g in sorted(self.call("hostgroup.get", {"output": ["groupid", "name"], "with_hosts": True}), key=lambda g: g["name"].lower())]

    def preview(self, groups):
        """What an import of these host groups would do. Nothing is changed."""
        if not isinstance(groups, list) or not groups or any(not isinstance(g, str) or not re.match(r"^\d{1,20}$", g) for g in groups):
            raise UserError("choose at least one host group")
        store, now = self.links.monitor.store, time.time()
        found = [h for h in self.hosts({"groupids": groups}) if not (self.set["send"] and h[2]["host"] == self.set["host"])]
        there = {d["id"]: d for d in store.all("SELECT id, name, address, ip, mac FROM device WHERE state = 'known'")}
        joined, by_device = unify.linked(self.links, "zabbix")
        things = [{"ref": ref, "names": [name, d["host"]] + d["names"], "addresses": d["addresses"], "macs": d["macs"]} for ref, name, d in found if ref not in joined]
        fits, unclear = unify.match(things, [d for k, d in there.items() if k not in by_device])
        rows = []
        for ref, name, d in sorted(found, key=lambda h: h[1].lower()):
            row = {"ref": ref, "name": name[:60], "address": d["address"], "groups": d["groups"], "off": d["off"], "location": d["location"][:60], "category": unify.category(d["type"], *(d["groups"] + d["templates"] + [name]))}
            if ref in joined:
                row.update(do="known", device=joined[ref], device_name=there.get(joined[ref], {}).get("name", ""))
            elif ref in fits:
                row.update(do="join", device=fits[ref][0], device_name=there[fits[ref][0]]["name"], why=unify.HOW[fits[ref][1]])
            elif ref in unclear:
                row.update(do="ask", choices=[[i, there[i]["name"]] for i in unclear[ref]])
            else:
                row.update(do="new")
            rows.append(row)
        return {"now": now, "rows": rows, "categories": devices.CATEGORIES}

    def bring(self, who, data):
        """Carry out an import: {"groups", "rows": [{"ref", "device": number to join it with, or None for a new one}], "location", "department"}."""
        if not isinstance(data, dict) or set(data) - {"groups", "rows", "location", "department"} or not isinstance(data.get("rows"), list) or not data["rows"] or len(data["rows"]) > devices.MAX_DEVICES:
            raise UserError("choose at least one host")
        store, now, plan = self.links.monitor.store, time.time(), {r["ref"]: r for r in self.preview(data.get("groups"))["rows"]}
        out = {"added": 0, "joined": 0, "skipped": []}
        for r in data["rows"]:
            if not isinstance(r, dict) or set(r) - {"ref", "device"} or r.get("ref") not in plan or not (r.get("device") is None or isinstance(r["device"], int) and not isinstance(r["device"], bool)):
                raise UserError("the hosts have changed in the meantime; look at the preview again")
            p, device = plan[r["ref"]], r.get("device")
            if p["do"] == "known":
                continue
            try:
                if device is None:
                    if p["do"] == "join":
                        raise UserError("it is already in the list as %s" % p["device_name"])
                    device = devices.save(store, {"name": p["name"], "text": "", "category": p["category"], "address": _address(p["address"]), "location": data.get("location") or p["location"], "department": data.get("department") or ""}, source="zabbix", now=now)
                    out["added"] += 1
                else:
                    if device not in [p.get("device")] + [c[0] for c in p.get("choices", [])]:
                        raise UserError("the hosts have changed in the meantime; look at the preview again")
                    out["joined"] += 1
                unify.choose(self.links, "zabbix", p["ref"], device, now, "import")
            except UserError as e:
                out["skipped"].append("%s: %s" % (p["name"], e))
        self.links.audit("data", "Hosts imported from Zabbix", who, "%d added, %d joined with devices, %d left out" % (out["added"], out["joined"], len(out["skipped"])))
        self.links.hurry(self)
        return out

    # --- what the pages show

    def host_link(self, ref):
        return "%s/zabbix.php?action=latest.view&hostids%%5B%%5D=%s&filter_set=1" % (self.set["url"], ref)

    def problem_link(self, r):
        return "%s/tr_events.php?triggerid=%s&eventid=%s" % (self.set["url"], r["trigger"], r["event"]) if r["trigger"] else ""

    def shown(self, r, joined, names):
        """One problem for the pages. joined: {host: device}, names: {device: name}."""
        d = unify.stored_json(r["data"])
        w = zabbix_words.explain(r["name"])
        device = joined.get(r["host"])
        return {"event": r["event"], "name": r["name"], "severity": r["severity"], "level": dict(LEVELS).get(r["severity"], ""), "status": "healthy" if r["end"] else LOOK[min(5, max(0, r["severity"]))], "start": r["start"], "end": r["end"], "cut": bool(d.get("cut")), "acked": bool(r["acked"]), "suppressed": bool(r["suppressed"]),
                "values": d.get("values", ""), "host": (d.get("hosts") or [{}])[0].get("name", ""), "host_ref": r["host"], "device": device if device in names else None, "device_name": names.get(device), "link": self.problem_link(r), "host_link": self.host_link(r["host"]) if r["host"] else "", "said": d.get("said", []), "means": w["means"], "todo": w["todo"], "test": w["test"], "known": w["known"]}

    def _people(self):
        joined = unify.linked(self.links, "zabbix")[0]
        return joined, {d["id"]: d["name"] for d in self.links.monitor.store.all("SELECT id, name FROM device")}

    def search(self, q="", least=0, state="active", device=None, days=None, page=0, now=None):
        now, db = now or time.time(), self.links.db
        joined, names = self._people()
        where, values = ["severity >= ?"], [least]
        if state in ("active", "past"):
            where.append("end IS %sNULL" % ("NOT " if state == "past" else ""))
        if device is not None:
            refs = [r for r, d in joined.items() if d == device]
            where.append("host IN (%s)" % ",".join("?" * len(refs)) if refs else "0")
            values += refs
        if days:
            where.append("ifnull(end, 9e15) > ?")
            values.append(now - days * 86400)
        if q:
            like = "%" + re.sub(r"([\\%_])", r"\\\1", q[:200]) + "%"
            devices_ = [r for r, d in joined.items() if q.lower() in names.get(d, "").lower()]
            where.append("(name LIKE ? ESCAPE '\\' OR data LIKE ? ESCAPE '\\'%s)" % (" OR host IN (%s)" % ",".join("?" * len(devices_)) if devices_ else ""))
            values += [like, like] + devices_
        cond = " AND ".join(where)
        total = db.one("SELECT count(*) AS n FROM problem WHERE " + cond, *values)["n"]
        rows = [self.shown(r, joined, names) for r in db.all("SELECT * FROM problem WHERE %s ORDER BY %s LIMIT ? OFFSET ?" % (cond, "start DESC" if state != "active" else "severity DESC, start DESC"), *(values + [PAGE, page * PAGE]))]
        cases = unify.cases_near(self.links, min([r["start"] for r in rows if r["device"]] or [now]), now) if any(r["device"] for r in rows) else []
        for r in rows:
            r["cases"] = unify.cases_for(cases, r["device"], r["start"], r["end"]) if r["device"] else []
        return {"now": now, "problems": rows, "total": total, "page": page, "pages": (total + PAGE - 1) // PAGE, "levels": LEVELS, "state": self.state(), "may": self.set["ack"]}

    def one(self, event):
        r = self.links.db.one("SELECT * FROM problem WHERE event = ?", event) if self.links.used() else None
        if not r:
            raise UserError("that problem no longer exists")
        return r

    def detail(self, event):
        r = self.one(event)
        out = self.shown(r, *self._people())
        d = self.links.db.one("SELECT data FROM remote WHERE service = 'zabbix' AND kind = 'host' AND ref = ?", r["host"] or "")
        out.update(cases=unify.cases_for(unify.cases_near(self.links, r["start"], r["end"] or time.time()), out["device"], r["start"], r["end"]) if out["device"] else [], host_data=unify.stored_json(d["data"]) if d else {},
                   before=self.links.db.one("SELECT count(*) AS n FROM problem WHERE trigger = ? AND start > ? AND event != ?", r["trigger"], time.time() - 30 * 86400, event)["n"])
        return {"now": time.time(), "problem": out, "may": self.set["ack"], "state": self.state()}

    def widget(self):
        """The active problems in numbers, for the start page."""
        db = self.links.db
        rows = db.all("SELECT * FROM problem WHERE end IS NULL AND suppressed = 0 ORDER BY severity DESC, start DESC LIMIT 5")
        joined, names = self._people()
        return {"state": self.state(), "counts": {str(r["severity"]): r["n"] for r in db.all("SELECT severity, count(*) AS n FROM problem WHERE end IS NULL AND suppressed = 0 GROUP BY severity")}, "problems": [self.shown(r, joined, names) for r in rows], "levels": LEVELS}

    # --- acknowledging

    def acknowledge(self, who, event, text, now=None):
        """Somebody has seen a problem and says so in Zabbix. Never called by NetMedic itself."""
        now = now or time.time()
        if not self.on or not self.set["ack"]:
            raise UserError("acknowledging is turned off in the settings of the connection to Zabbix")
        r = self.one(event)
        if not isinstance(text, str) or not text.strip() or len(text) > 1500:
            raise UserError("write a text of at most 1500 characters")
        if r["end"]:
            raise UserError("this problem is over already")
        text = safe_note("".join(c for c in text if c >= " " or c == "\n").strip())
        action, target = 4 if r["acked"] else 6, "%s: %s" % ((unify.stored_json(r["data"]).get("hosts") or [{"name": "?"}])[0]["name"], r["name"])          # 2: acknowledge, 4: a message. Nothing else is ever sent, so nothing can be closed
        words = "Message added" if r["acked"] else "Problem acknowledged"
        try:
            self.call("event.acknowledge", {"eventids": [event], "action": action, "message": "%s (%s, NetMedic)" % (text, who)}, token=self.set["write_token"] or None)
        except UserError as e:
            self.links.db.note(now, "zabbix", who, words, target, None, text, False, ("It is not known whether this arrived. " if isinstance(e, Unsure) else "") + str(e))
            raise
        d = unify.stored_json(r["data"])
        d["said"] = [{"time": now, "who": who, "text": text, "did": action}] + d.get("said", [])
        self.links.db.write(("UPDATE problem SET acked = 1, data = ? WHERE event = ?", (json.dumps(d), event)))
        self.links.db.note(now, "zabbix", who, words, target, None, text)
        self.links.audit("data", words + " in Zabbix", who, target)

    # --- sending

    def also(self, now):
        """The measurements go out once a minute, apart from the reading."""
        if self.set["send"] and not self.sending and self.send_due <= time.monotonic() and self.links.monitor.on:
            self.sending, self.send_due = True, time.monotonic() + 60
            self.links.submit(self.send_round)

    def send_state(self):
        r = (self.links.used() and self.links.db.one("SELECT * FROM service WHERE name = 'zabbix:send'")) or {}
        return {"on": self.on and self.set["send"], "worked": r.get("worked"), "error": r.get("error"), "info": unify.stored_json(r.get("info"))}

    def send_round(self):
        """Send what was measured since the last time. Never raises."""
        now, db = time.time(), self.links.db
        old = db.one("SELECT * FROM service WHERE name = 'zabbix:send'") or {"worked": None, "fails": 0, "info": None}
        info = unify.stored_json(old["info"])
        try:
            info = self.send_values(info, now)
            db.write(("INSERT OR REPLACE INTO service (name, tried, worked, error, fails, next, info) VALUES ('zabbix:send', ?, ?, NULL, 0, NULL, ?)", (now, time.time(), json.dumps(info))))
        except Exception as e:
            if not isinstance(e, UserError):
                journal.trouble("Zabbix")
            fails = old["fails"] + 1
            self.send_due = time.monotonic() + min(1800, 60 * fails)
            text = without(e if isinstance(e, UserError) else "internal error: %s" % type(e).__name__, self.set["token"], self.set["write_token"])
            db.write(("INSERT OR REPLACE INTO service (name, tried, worked, error, fails, next, info) VALUES ('zabbix:send', ?, ?, ?, ?, NULL, ?)", (now, old["worked"], text, fails, json.dumps(info))))
            if fails == 3:
                journal.note("Zabbix", "the measurements could not be sent: %s" % text, "warning")
        finally:
            self.sending = False

    def send_values(self, info, now):
        store, host = self.links.monitor.store, self.set["host"]
        targets = {t["id"]: t for t in store.all("SELECT id, key, name, kind FROM target WHERE removed IS NULL ORDER BY id")}
        told = [[t["key"], t["name"], t["kind"]] for t in targets.values()]
        value = lambda key, v, at: {"host": host, "key": key, "value": str(v), "clock": int(at), "ns": int(at % 1 * 1e9)}
        first = [value("netmedic.version", VERSION, now)]
        fresh, mark = not self.known or self.known[0] != told or not 0 <= now - self.known[1] < 3600, zlib.crc32(json.dumps(told).encode())
        if fresh:
            first.append(value("netmedic.targets", json.dumps([{"{#KEY}": k, "{#NAME}": n, "{#KIND}": kind} for k, n, kind in told]), now))
        refused = self.push(first)
        if refused:
            raise UserError("Zabbix does not take the values for the host \"%s\". Is there a host with this technical name, is the template linked to it, and may the token see it? Zabbix says: %s" % (host, refused[0]))
        if fresh:
            self.known = (told, now)
            if info.get("set") != mark:
                info.update(set=mark, told=now)
        since = max(info.get("mark") or now - 300, now - KEEP_SENDING)
        rows, sent, bad = store.all("SELECT * FROM sample WHERE time > ? AND time <= ? ORDER BY time LIMIT 20000", since, now), 0, []
        values = []
        for r in rows:
            t = targets.get(r["target"])
            if t:
                values.append(value("netmedic.up[%s]" % t["key"], r["ok"], r["time"]))
                values += [value("netmedic.%s[%s]" % (k, t["key"]), "%.3f" % r[k], r["time"]) for k in ("ms", "loss") if r[k] is not None]
        for i in range(0, len(values), 500):
            part = values[i:i + 500]
            bad += self.push(part)
            sent += len(part)
        if bad and len(bad) >= sent and now - info.get("told", now) < 600:
            return dict(info, mark=since, waiting=True, refused=len(bad), n=len(told))          # Zabbix is still making the items; the values are sent again
        if bad and len(bad) >= sent:
            raise UserError("Zabbix refuses all values: %s" % bad[0])
        return dict(info, mark=rows[-1]["time"] if rows else since, sent=sent - len(bad), refused=len(bad), waiting=False, n=len(told), day=self._count(info, sent - len(bad), now))

    def _count(self, info, n, now):
        """One entry a day in the list of what was written, with the number of values."""
        day = time.strftime("%Y-%m-%d", time.localtime(now))
        d = info.get("day") or {}
        if d.get("date") == day and self.links.db.one("SELECT 1 AS x FROM change WHERE id = ?", d["id"]):
            d = dict(d, n=d["n"] + n)
            self.links.db.write(("UPDATE change SET detail = ? WHERE id = ?", ("%d values" % d["n"], d["id"])))
            return d
        return {"date": day, "n": n, "id": self.links.db.note(now, "zabbix", "NetMedic", "Measurements sent", self.set["host"], None, None, True, "%d values" % n)}

    def push(self, values):
        """Send values. Returns the reasons of those that were refused."""
        if self.set["way"] == "trapper":
            return self.trap(values)
        if number(self.version or self.ask_version(self.set)) < (7, 0):
            raise UserError("Zabbix %s cannot take values over its API; choose the trapper port in the settings" % self.version)
        answer = self.call("history.push", values, token=self.set["write_token"] or None)
        rows = answer.get("data") if isinstance(answer, dict) else None
        if not isinstance(rows, list):
            raise Refused("Zabbix did not say whether it took the values")
        return [without(r["error"], self.set["token"]) for r in rows if isinstance(r, dict) and r.get("error")]

    def trap(self, values, s=None):
        """The protocol of zabbix_sender. It says only how many values were refused."""
        s = s or self.set
        host = s["server"] or host_of(s["url"])
        body, bad = json.dumps({"request": "sender data", "data": values, "clock": int(time.time())}).encode(), 0
        try:
            with socket.create_connection((host, s["port"]), 10) as c:
                c.settimeout(20)
                c.sendall(b"ZBXD\x01" + struct.pack("<II", len(body), 0) + body)
                got = b""
                while len(got) < 1 << 16:
                    part = c.recv(4096)
                    if not part:
                        break
                    got += part
                    if len(got) >= 13 and len(got) >= 13 + struct.unpack("<I", got[5:9])[0]:
                        break
        except OSError as e:
            raise UserError("%s, port %d: %s" % (host, s["port"], ldap.why_not(e)))
        try:
            answer = json.loads(got[13:].decode("utf-8")) if got.startswith(b"ZBXD\x01") else {}
        except ValueError:
            answer = {}
        if answer.get("response") != "success":
            raise Refused("%s, port %d does not take values%s" % (host, s["port"], ": " + safe_note(str(answer["info"]))[:200] if answer.get("info") else "; is it the trapper port of a Zabbix server?"))
        m = re.search(r"failed: (\d+)", str(answer.get("info", "")))
        bad = int(m.group(1)) if m else 0
        return ["the host, the item or its type does not fit"] * bad

    # --- the button "Test Connection"

    def try_settings(self, data):
        s, steps = self.cleaned(dict(data, on=False)), []
        say = lambda ok, text: steps.append({"ok": ok, "text": text})
        if not s["url"]:
            raise UserError("enter the address of Zabbix")
        keep, self.version = self.version, None
        try:
            v = self.ask_version(s)
            self.version = v
            say(True, "Zabbix %s answers at %s." % (v, host_of(s["url"])))
            if number(v) < (6, 0):
                say(None, "This version is older than those that NetMedic was made for (6.0 and newer).")
            if not s["token"]:
                say(False, "The API token is missing.")
                return steps
            n = int(self.call("host.get", {"countOutput": True}, s))
            say(True if n else None, "The token works. It may see %d host%s." % (n, "" if n == 1 else "s") if n else "The token works, but it may not see any host. Give its user group the right to read the host groups.")
            only = self._in_groups(s)
            say(True, "It may read problems. There are %s now from \"%s\"." % (int(self.call("problem.get", dict({"countOutput": True, "source": 0, "object": 0, "severities": list(range(s["least"], 6))}, **only), s)), dict(LEVELS)[s["least"]]))
            if s["ack"]:
                if s["write_token"]:
                    self.call("host.get", {"countOutput": True}, s, s["write_token"])
                    say(True, "The separate token for acknowledging works.")
                say(None, "Whether it may acknowledge shows only when somebody does it. Nothing was changed for this test.")
            if s["send"]:
                self._try_sending(s, v, say)
        except UserError as e:
            say(False, without(e, s["token"], s["write_token"]))
        finally:
            self.version = keep
        return steps

    def _try_sending(self, s, v, say):
        found = self.call("host.get", {"output": ["hostid", "status"], "filter": {"host": [s["host"]]}}, s)
        if not found:
            say(False, "Zabbix has no host with the technical name \"%s\", or the token may not see it." % s["host"])
        else:
            rule = self.call("discoveryrule.get", {"output": ["key_"], "hostids": [found[0]["hostid"]], "filter": {"key_": "netmedic.targets"}}, s)
            say(bool(rule), "The host \"%s\" has the template of NetMedic." % s["host"] if rule else "The host \"%s\" does not have the template of NetMedic yet. Import it and link it to the host." % s["host"])
        if s["way"] == "trapper":
            host = s["server"] or host_of(s["url"])
            reachable(host, s["port"])
            self.trap([], s)
            say(True, "The trapper port %d of %s takes values. This way is not encrypted." % (s["port"], host))
        elif number(v) < (7, 0):
            say(False, "Zabbix %s cannot take values over its API; that needs 7.0. Choose the trapper port." % v)
        else:
            say(None, "Whether the token may send values shows with the first ones. Nothing was sent for this test.")

    def state(self):
        out = super().state()
        if self.on and self.set["send"]:
            out["send"] = self.send_state()
        return out

    # --- /api/connections/zabbix/...

    def route(self, c, what, key):
        if key or what not in ("groups", "preview", "import", "template", "hosts", "link"):
            return MISSING
        if what == "template" and c.method == "GET":
            return c.handler.send_file("netmedic-zabbix-template.yaml", "application/yaml; charset=utf-8", template().encode())
        c.store()
        if not self.on:
            raise UserError("turn the connection to Zabbix on first")
        if what == "groups" and c.method == "GET":
            return {"now": c.now, "groups": self.host_groups()}
        if what == "preview" and c.method == "POST":
            body = c.body()
            return self.preview(body.get("groups") if isinstance(body, dict) else None)
        if what == "import" and c.method == "POST":
            return self.bring(c.who["name"], c.body(1 << 20))
        if what == "hosts" and c.method == "GET":
            joined, names = self._people()
            how = {r["ref"]: r["how"] for r in self.links.db.all("SELECT ref, how FROM link WHERE service = 'zabbix'")}
            return {"now": c.now, "hosts": [{"ref": t["ref"], "name": t["name"], "address": t["data"].get("address", ""), "groups": t["data"].get("groups", []), "off": t["data"].get("off", False), "link": self.host_link(t["ref"]), "device": joined.get(t["ref"]), "device_name": names.get(joined.get(t["ref"])), "how": unify.HOW.get(how.get(t["ref"]), "") if t["ref"] in joined else "", "apart": t["ref"] in how and t["ref"] not in joined} for t in self.things()]}
        if what == "link" and c.method == "POST":
            body = c.body()
            if not isinstance(body, dict) or set(body) != {"ref", "device"} or not isinstance(body["ref"], str) or not (body["device"] is None or isinstance(body["device"], int) and not isinstance(body["device"], bool)) or not self.links.db.one("SELECT 1 AS x FROM remote WHERE service = 'zabbix' AND kind = 'host' AND ref = ?", body["ref"]):
                raise UserError("that host no longer exists")
            unify.choose(self.links, "zabbix", body["ref"], body["device"], c.now)
            return {"ok": True}
        return MISSING


def _address(text):
    """The address of a host if a device can have it."""
    try:
        return host_name(text) if text and unify.plain_ip(text) or text and not re.match(r"^[\d.:]+$", text) else ""
    except UserError:
        return ""


def _mac(text):
    try:
        return devices.clean_mac(text) if text else None
    except UserError:
        return None
