#!/usr/bin/env python3
"""Offline Wazuh indexer, grouping, workflow and permission regressions."""
import datetime
import json
import unittest
import shutil
import subprocess
from pathlib import Path
from unittest.mock import Mock, patch

from test_connect import Installation
from test_web import Base
from netmedic import wazuh
from test_desk import Desk
from netmedic.core import UserError
from netmedic.termstore import Fernet

NOW = 1800000000
CONFIG = dict(on=True, url="https://indexer.example.org:9200", user="reader", password="example-secret")


def alert(event="257", agent="141", level=9, at=NOW-10):
    return {"timestamp": datetime.datetime.fromtimestamp(at, datetime.timezone.utc).isoformat(),
            "agent": {"id": agent, "name": "Example"},
            "rule": {"id": "60602", "level": level, "description": "Windows application error event"},
            "data": {"win": {"system": {"eventID": event, "providerName": "vmStatsProvider"},
                             "eventdata": {"data": "VMware Guest API is not running in a Virtual Machine, 2"}}}}


class Indexer:
    """Answers like the indexer: counts in pieces of half an hour, searches in ranges, and a scroll of two documents at a time."""
    def __init__(self, docs, counts=True):
        self.docs, self.counts, self.read, self.reads, self.open = list(docs), counts, 0, [], {}

    def __call__(self, url, ca=None, method="GET", data=None, headers=None):
        if method == "DELETE":
            return 200, {}, {}
        if "scroll_id" in data:
            return 200, {}, self.page(data["scroll_id"])
        found = []
        for i, d in enumerate(self.docs):
            at = datetime.datetime.fromisoformat(d["timestamp"]).timestamp() * 1000 if isinstance(d, dict) and "timestamp" in d else NOW * 1000 - 5000
            fits = lambda q: all(f(q) for f in (lambda q: at >= q["gte"], lambda q: at < q["lt"]))          # noqa: E731, B023
            rules = data["query"]["bool"]["filter"]
            if all(fits(f["range"]["timestamp"]) if "timestamp" in f.get("range", {}) else any(fits(o["range"]["timestamp"]) for o in f["bool"]["should"]) if "bool" in f else True for f in rules):
                found.append((i, d, at))
        if "aggs" in data:
            if not self.counts:
                return 400, {}, {"error": "unknown"}
            n = {}
            for _, _, at in found:
                n[at // 1800000] = n.get(at // 1800000, 0) + 1
            return 200, {}, {"hits": {"total": {"value": len(found), "relation": "eq"}}, "aggregations": {"pieces": {"buckets": [{"key": k * 1800000, "doc_count": v} for k, v in n.items()]}}}
        self.read += len(found)
        self.reads.append(len(found))
        self.open["c"] = [{"_index": "x", "_id": str(i), "_source": d} for i, d, _ in found]
        return 200, {}, dict(self.page("c"), hits={"total": {"value": len(found), "relation": "eq"}, "hits": self.last})

    def page(self, cursor):
        self.last, self.open[cursor] = self.open[cursor][:2], self.open[cursor][2:]
        return {"_scroll_id": cursor, "hits": {"hits": self.last}}


class Problems(Installation):
    def setUp(self):
        super().setUp()
        self.x = wazuh.Wazuh(self.links)
        self.links.services["wazuh"] = self.x
        self.x.set.update(CONFIG)

    def test_group_and_split(self):
        other = alert()
        other["data"]["win"]["eventdata"]["data"] = "Different failure"
        rows = wazuh.grouped([alert(), alert("259"), alert(agent="142"), other])
        self.assertEqual(len(rows), 3)
        row = next(r for r in rows.values() if r["count"] == 2)
        self.assertIn("Proxmox", row["advice"])
        self.assertEqual(row["events"], ["257", "259"])

    @unittest.skipUnless(shutil.which("node"), "Node.js required")
    def test_dashboard_groups(self):
        subprocess.run(["node", str(Path(__file__).with_name("wazuh_rows.mjs"))], check=True)

    def test_cross_rule_group(self):
        one, two = alert(), alert("259", level=10)
        two["rule"]["id"] = "61061"
        a, b = wazuh.grouped([one]*1597 + [two]*151).values()
        self.assertTrue(a["rollup"])
        self.assertEqual(a["rollup"], b["rollup"])
        self.assertEqual(a["count"] + b["count"], 1748)
        two["data"]["srcip"] = "192.0.2.1"
        self.assertFalse(wazuh.finding(two)[3]["rollup"])

    def sync(self, server, at=NOW):
        with patch.object(wazuh.connections, "request", side_effect=server):
            return self.x.round(at)

    def test_only_what_changed_is_read_again(self):
        server = Indexer([alert(at=NOW - h * 3600 - 60) for h in range(24)] * 3)
        info = self.sync(server)
        self.assertEqual((info["events"], info["read"]), (72, 72))
        self.assertEqual(self.sync(server)["read"], 0)
        server.docs.append(alert(at=NOW + 30))
        info = self.sync(server, NOW + 60)
        self.assertEqual(info["events"], 73)
        self.assertLess(info["read"], 8)
        server.docs.append(alert("300", at=NOW - 10 * 3600))          # one that has arrived much too late
        info = self.sync(server, NOW + 60)
        self.assertEqual(info["events"], 74)
        self.assertLess(info["read"], 8)
        whole = wazuh.Wazuh(self.links)          # the same as if everything had been read
        whole.set = dict(self.x.set)
        for later in (3 * 3600, 23 * 3600, 25 * 3600):
            a = self.sync(server, NOW + later)
            rows = lambda x: sorted((r["title"], r["count"], r["first"], r["last"], r["events"], r["level"]) for r in x.page(NOW + later, False)["rows"] if r["current"])          # noqa: E731, B023
            mine = rows(self.x)
            whole.kept = None
            with patch.object(wazuh.connections, "request", side_effect=server):
                b = whole.round(NOW + later)
            self.assertEqual((a["events"], mine), (b["events"], rows(whole)))

    def test_other_settings_read_everything(self):
        server = Indexer([alert()] * 5)
        self.sync(server)
        self.x.set = dict(self.x.set, minimum=12)
        self.assertEqual(self.sync(server)["read"], 5)
        self.x.moved()
        self.assertEqual(self.sync(server)["read"], 5)

    def test_server_that_cannot_count(self):
        server = Indexer([alert()] * 5, counts=False)
        self.assertEqual([self.sync(server)["read"], self.sync(server)["events"]], [5, 5])
        self.assertEqual(server.read, 10)

    def test_failed_refresh_keeps_what_is_there(self):
        server = Indexer([alert()] * 5)
        self.sync(server)
        server.docs.append(alert("300"))
        with patch.object(wazuh, "documents", side_effect=UserError("no")), self.assertRaises(UserError):
            self.sync(server)
        self.assertEqual(self.x.page(NOW, False)["rows"][0]["count"], 5)
        self.assertEqual(self.sync(server)["events"], 6)

    def test_bad_alerts_are_left_out_and_counted(self):
        bad = [dict(alert(), agent={}), dict(alert(), rule={"id": "1", "level": "high"}), None, dict(alert(), rule="text")]
        info = self.sync(Indexer([alert()] * 3 + bad))
        self.assertEqual((info["events"], info["skipped"]), (3, 4))
        self.assertIn("no valid agent", info["why"])
        server = Indexer([alert()] * 3 + bad)
        self.assertEqual([self.sync(server)["skipped"], self.sync(server)["skipped"]], [4, 4])
        late = dict(alert(), timestamp="yesterday")
        self.assertEqual(sum(p["count"] for p in wazuh.gather([alert(), late], {NOW // 1800 - 1, NOW // 1800})[0].values()), 2)
        with self.assertRaisesRegex(UserError, "None of the 4 alerts"):
            self.sync(Indexer(bad))
        self.assertFalse(self.x.page(NOW, False)["rows"][0]["quiet"])
        lost = []
        good = dict(id="001", timestamp=alert()["timestamp"], status="active")
        self.assertEqual((len(wazuh.optional("agents", [good, dict(good, id="002", status="")], lost)), len(lost)), (1, 1))
        with self.assertRaises(UserError):
            wazuh.optional("agents", [dict(good, status="")])

    def test_mute(self):
        self.monitor.open_store()
        self.x.set["notify"] = True
        put = lambda n, level=12, at=NOW: self.x.publish(wazuh.grouped([alert(level=level)] * n), {}, at)          # noqa: E731
        row = lambda at=NOW: self.x.page(at, False)["rows"][0]          # noqa: E731
        told = lambda: sum(r["count"] for r in self.monitor.store.all("SELECT count FROM notice"))          # noqa: E731
        put(10)
        for until, days in (("day", 1), ("week", 7), ("month", 30)):
            self.x.change(row()["id"], "mute", "Tech", NOW, until)
            self.assertEqual(row()["muted"], NOW + days * 86400)
        self.x.change(row()["id"], "mute", "Tech", NOW, "worse")
        for n in (10, 25, 29):
            put(n)
            self.assertGreaterEqual(row()["muted"], wazuh.WORSE)
        self.assertEqual(told(), 1)
        put(30)          # three times as many, and 20 more
        self.assertEqual((row()["muted"], told()), (0, 2))
        self.x.change(row()["id"], "mute", "Tech", NOW, "worse")
        put(30, level=15)
        self.assertEqual((row()["muted"], told()), (0, 3))

    def test_several_at_once(self):
        self.x.publish(wazuh.grouped([alert(), alert(agent="142"), alert(agent="143")]), {}, NOW)
        ids = [r["id"] for r in self.x.page(NOW, False)["rows"]]
        self.x.change(ids[:2] + [999], "ack", "Tech", NOW)
        self.assertEqual(sum(r["ack"] == "Tech" for r in self.x.page(NOW, False)["rows"]), 2)
        for keys, action, until in (([], "ack", "day"), ([999], "ack", "day"), ("1", "ack", "day"), ([True], "ack", "day"), (ids, "delete", "day"), (ids, "mute", "ever"), (ids, "mute", [])):
            with self.assertRaises(UserError):
                self.x.change(keys, action, "Tech", NOW, until)

    def test_package_versions(self):
        doc = dict(agent=dict(id="1"), vulnerability=dict(id="CVE-2024-1234", severity="High"),
                   package=dict(name="Example", version="1"))
        row, = wazuh.optional("vulns", [doc, doc, dict(doc, package=dict(name="Example", version="2"))])
        self.assertEqual(len(row["details"]), 2)
        self.assertTrue(row["reference"].endswith("/CVE-2024-1234"))

    def test_authentication(self):
        docs = []
        for user, ip in [("first", "a"), ("first", "a"), ("second", "a"), ("first", "b")]:
            d = alert("4625")
            d["data"]["win"]["eventdata"] = {"targetUserName": user, "ipAddress": ip}
            docs.append(d)
        self.assertEqual(sorted(r["count"] for r in wazuh.grouped(docs).values()), [1, 1, 2])

    def test_snapshot(self):
        def sync(docs, at=NOW):
            with patch.object(wazuh, "documents", return_value=docs), patch.object(wazuh, "tally", return_value=None):
                self.x.round(at)
            return self.x.page(at, False)["rows"][0]
        row = sync([alert()] * 900)
        self.x.change(row["id"], "ack", "Tech", NOW)
        self.x.change(row["id"], "mute", "Tech", NOW)
        again = sync([alert()] * 900)
        self.assertEqual((again["count"], again["ack"], again["id"]), (900, "Tech", row["id"]))
        self.assertGreater(again["muted"], NOW)
        worse = sync([alert(level=15)])
        self.assertEqual((worse["ack"], worse["muted"]), ("", 0))
        self.assertTrue(sync([], NOW + 86401)["quiet"])
        self.assertFalse(sync([alert(at=NOW + 86402)], NOW + 86403)["quiet"])
        self.x.moved()
        self.assertEqual(self.x.page(NOW, False)["rows"], [])

    def test_proxmox_guest(self):
        self.x.publish(wazuh.grouped([alert()]), {}, NOW)
        v = self.links.virtual = Mock()
        cluster = Mock()
        cluster.name = "pve-1"
        v.all.return_value = [cluster]
        g = dict(id=4, name="example", service="pve-1", data={})
        v.db.parts.return_value = [g]
        self.assertEqual(self.x.page(NOW, True)["rows"][0]["guest"], 4)
        self.assertIsNone(self.x.page(NOW, False)["rows"][0]["guest"])
        v.db.parts.return_value.append(dict(g, id=5))
        self.assertIsNone(self.x.page(NOW, True)["rows"][0]["guest"])

    def test_notices(self):
        self.monitor.open_store()
        self.x.set["notify"] = True
        for level in (12, 12, 15):
            self.x.publish(wazuh.grouped([alert(level=level)] * 5), {}, NOW)
        rows = self.monitor.store.all("SELECT count,technical FROM notice")
        self.assertEqual(sum(r["count"] for r in rows), 2)
        self.assertTrue(all(r["technical"] for r in rows))

    def test_one_notice_for_many_computers(self):
        self.monitor.open_store()
        self.x.set["notify"] = True
        put = lambda *agents: self.x.publish(wazuh.grouped([alert("1000", agent=a, level=12) for a in agents] + [alert("2000", agent="1", level=12)]), {}, NOW)          # noqa: E731
        rows = lambda: sorted((r["body"], r["count"]) for r in self.monitor.store.all("SELECT body,count FROM notice"))          # noqa: E731
        put("1", "2", "3")
        self.assertEqual([r[1] for r in rows()], [1, 1])
        self.assertIn("3 computers have the same problem, all of them new or worse", rows()[0][0])
        self.assertIn("Agent 1 ", rows()[1][0])
        put("1", "2", "3")
        self.assertEqual([r[1] for r in rows()], [1, 1])
        put("1", "2", "3", "4")          # the same notice again, not another one
        self.assertEqual([r[1] for r in rows()], [2, 1])
        self.assertIn("4 computers have the same problem, 1 of them new or worse", rows()[0][0])

    def test_partial(self):
        self.x.publish(wazuh.grouped([alert()]), {}, NOW)
        with patch.object(wazuh.connections, "request", return_value=(200, {}, {"_shards": {"failed": 1}})):
            with self.assertRaises(UserError):
                self.x.round(NOW + 86401)
        self.assertFalse(self.x.page(NOW, False)["rows"][0]["quiet"])

    def test_scroll(self):
        hit = lambda i: {"_index": "example", "_id": str(i), "_source": alert()}
        page = lambda hits: (200, {}, {"_scroll_id": "cursor", "hits": {"total": {"value": 2, "relation": "eq"}, "hits": hits}})
        with patch.object(wazuh.connections, "request", side_effect=[(400, {}, {}), page([hit(1)]), page([hit(1), hit(2)]), (200, {}, {})]) as request:
            self.assertEqual(self.x.round(NOW), {"events": 2, "problems": 1, "read": 2, "skipped": 0, "why": ""})
            self.assertEqual(request.call_args.kwargs["method"], "DELETE")
            self.assertIn("wazuh-alerts-", request.call_args_list[0].args[0])

    def test_extras(self):
        d = dict(id="001", timestamp=alert()["timestamp"], status="active")
        self.assertEqual(wazuh.optional("agents", [d, d])[0]["status"], "active")
        rows = wazuh.optional("vulns", [dict(agent={"id": i}, vulnerability={"id": "CVE-example"}) for i in ("1", "2")])
        self.assertEqual(len(rows[0]["hosts"]), 2)

    def test_secret_bound_to_destination(self):
        for data in (dict(url="http://wrong"), dict(url="https://another"), dict(user="other")):
            with self.assertRaises(UserError):
                self.x.cleaned(data)
        self.assertNotIn(CONFIG["password"], json.dumps(self.x.view()))
        self.assertNotIn(CONFIG["password"], json.dumps(self.x.for_backup(False)))

    @unittest.skipUnless(Fernet, "vault requires cryptography")
    def test_encrypted(self):
        self.x.save(CONFIG)
        with open(self.x.path) as f:
            self.assertNotIn(CONFIG["password"], f.read())
        self.assertEqual(wazuh.Wazuh(self.links).set["password"], CONFIG["password"])
        self.assertEqual(self.x.fitting(self.x.for_backup(True, True))[0]["password"], CONFIG["password"])


class Tickets(Desk):
    def test_one_ticket_per_problem(self):
        self.on()
        x = self.links.services["wazuh"]
        x.set.update(CONFIG)
        x.publish(wazuh.grouped([alert(at=self.now)] * 20), {}, self.now)
        key = str(x.page(self.now, False)["rows"][0]["id"])
        self.assertIn("20 occurrences", self.d.draft("wazuh", key, self.now)["text"])
        tid = self.make("wazuh", key)
        self.assertTrue(self.d.related("wazuh", key, self.now)["blocked"])
        self.assertIn("#/wazuh?problem=", json.dumps(self.ticket(tid)))
        self.assertEqual(len(self.sent()), 1)


class Pages(Base):
    def test_standard_user(self):
        body = dict(name="Reader", role="standard", password="Reader long password")
        self.assertEqual(self.call("POST", "/api/accounts", body, self.cookie)[0], 200)
        cookie = self.sign_in(body["name"], body["password"])
        for method, path in (("GET", "/api/wazuh/status"), ("GET", "/api/wazuh/device/1"),
                             ("POST", "/api/connections/wazuh/now"), ("GET", "/api/wazuh"), ("POST", "/api/wazuh/1"), ("POST", "/api/wazuh/many"), ("GET", "/api/connections/wazuh")):
            self.assertEqual(self.call(method, path, {} if method == "POST" else None, cookie)[0], 403)

    def test_api(self):
        self.assertEqual(self.call("GET", "/api/wazuh")[0], 401)
        status, body, _ = self.call("GET", "/api/wazuh", cookie=self.cookie)
        self.assertEqual(status, 200, body)
        self.assertFalse(json.loads(body)["state"]["on"])
        self.assertEqual(self.call("GET", "/api/connections/wazuh", cookie=self.cookie)[0], 200)


if __name__ == "__main__":
    unittest.main()
