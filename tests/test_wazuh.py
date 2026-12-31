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
            with patch.object(wazuh, "documents", return_value=docs):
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

    def test_partial(self):
        self.x.publish(wazuh.grouped([alert()]), {}, NOW)
        with patch.object(wazuh.connections, "request", return_value=(200, {}, {"_shards": {"failed": 1}})):
            with self.assertRaises(UserError):
                self.x.round(NOW + 86401)
        self.assertFalse(self.x.page(NOW, False)["rows"][0]["quiet"])

    def test_scroll(self):
        hit = lambda i: {"_index": "example", "_id": str(i), "_source": alert()}
        page = lambda hits: (200, {}, {"_scroll_id": "cursor", "hits": {"total": {"value": 2, "relation": "eq"}, "hits": hits}})
        with patch.object(wazuh.connections, "request", side_effect=[page([hit(1)]), page([hit(1), hit(2)]), (200, {}, {})]) as request:
            self.assertEqual(self.x.round(NOW), {"events": 2, "problems": 1})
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
                             ("POST", "/api/connections/wazuh/now"), ("GET", "/api/wazuh"), ("POST", "/api/wazuh/1"), ("GET", "/api/connections/wazuh")):
            self.assertEqual(self.call(method, path, {} if method == "POST" else None, cookie)[0], 403)

    def test_api(self):
        self.assertEqual(self.call("GET", "/api/wazuh")[0], 401)
        status, body, _ = self.call("GET", "/api/wazuh", cookie=self.cookie)
        self.assertEqual(status, 200, body)
        self.assertFalse(json.loads(body)["state"]["on"])
        self.assertEqual(self.call("GET", "/api/connections/wazuh", cookie=self.cookie)[0], 200)


if __name__ == "__main__":
    unittest.main()
