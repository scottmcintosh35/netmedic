"""Phone address enrichment and review using the local GLPI simulator."""
import time
import unittest
import sim_glpi as sim
from test_glpi_import import Import
from netmedic import glpi_api, glpi_import, inventory
from netmedic.core import UserError


class Phones(Import):
    def test_across_pages(self):
        for i in range(1, 175):
            self.sim.asset("Phone", "Extension %d" % (2000+i), nics=[("", "", ["172.16.64.%d" % i])])
        self.setup_phone(phone_ips=True)
        self.bring()
        for i in range(1, 175):
            self.found("Device 172.16.64.%d" % i, "172.16.64.%d" % i)
        rows = self.static()["rows"]
        self.assertEqual(len(rows), 174)
        result = self.static("apply", marks=[x["mark"] for x in rows])
        self.assertEqual(result["count"], 174)
        self.assertEqual(self.undo(batch=result["batch"])["values"], 174)

    def static(self, action="preview", **more):
        from netmedic import phone_match
        return phone_match.process(self.links, "ada", action, {"subnet": "172.16.64.0/24", **more}, True, time.time())

    def test_static(self):
        for i in range(1, 6):
            self.sim.asset("Phone", "Desk %d" % i, nics=[("", "", ["172.16.64.%d" % i])])
        self.setup_phone(phone_ips=True, associate=True)
        self.bring()
        for i in range(1, 4):
            self.found("Device %d" % i, "172.16.64.%d" % i)
        self.found("Outside", "192.0.2.90")
        self.round()
        rows = self.static()["rows"]
        self.assertEqual(len(rows), 3)
        result = self.static("apply", marks=[x["mark"] for x in rows[:2]], auto=True)
        self.assertEqual(result["count"], 2)
        self.found("Fourth", "172.16.64.4")
        self.round()
        self.assertEqual(self.named("Desk 4")["ip"], "172.16.64.4")
        self.assertIsNone(self.named("Desk 3")["last"], "not joined: it only has the address that GLPI has supplied")
        self.assertEqual(self.undo(batch=result["batch"])["values"], 2)
        self.static("disable")
        self.found("Fifth", "172.16.64.5")
        self.round()
        self.assertIsNone(self.named("Desk 5")["last"], "not joined: it only has the address that GLPI has supplied")
        self.assertIsNone(self.named("Desk 1")["last"], "not joined: it only has the address that GLPI has supplied")
        self.assertEqual(len(self.static()["rows"]), 2)

    def test_static_conflicts(self):
        for i in (1, 2, 2, 3, 4):
            self.sim.asset("Phone", "Desk %d" % i, nics=[("LAN", "00:11:22:33:44:55" if i == 3 else "", ["172.16.64.%d" % i])])
        self.setup_phone(phone_ips=True)
        self.bring()
        for i in range(1, 5):
            self.found("Device %d" % i, "172.16.64.%d" % i, mac="00:11:22:33:44:56" if i == 3 else None,
                       last=time.time()-90000 if i == 4 else None)
        rows = self.static()["rows"]
        self.assertEqual([x["ip"] for x in rows], ["172.16.64.1"])
        self.found("Duplicate", "172.16.64.1")
        result = self.static("apply", marks=[rows[0]["mark"]], auto=True)
        self.assertEqual((result["count"], result["skipped"], result["subnet"]), (0, 1, None))
        with self.assertRaises(UserError):
            self.static(subnet="0.0.0.0/0")

    def setup_phone(self, **options):
        self.sim.graphql = True
        self.key = self.sim.asset("Phone", "EXT 2235", nics=[("", "", ["192.0.2.90"])])
        self.ref = "Phone:%d" % self.key
        self.connect(user_token=sim.TOKEN, **options)
        return self.round()

    def test_ip_only_review(self):
        info = self.setup_phone(phone_ips=True, api="auto")
        self.assertEqual((info["way"], info["network"]["phone_count"]), ("v2", 1))
        self.bring([self.ref])
        old = self.named("EXT 2235")["id"]
        new = self.found("Device 192.0.2.90", "192.0.2.90")
        self.round()
        self.assertEqual(glpi_import.fold(self.links, time.time()), 0)
        self.assertIsNone(self.row(old)["last"])
        result = inventory.search(self.links, "possible", "192.0.2.90", 0, True, time.time())
        self.assertEqual(result["total"], 1)
        pair = inventory.pair(self.links, new, self.ref, True, time.time())
        self.assertTrue(pair["review"])
        body = dict(ref=self.ref, device=new, review=pair["review"])
        with self.assertRaises(UserError):
            inventory.associate(self.links, "ada", dict(body, review=[]), time.time())
        self.assertEqual(inventory.associate(self.links, "ada", body, time.time()), old)
        self.assertIsNone(self.row(new))
        self.assertEqual(self.row(old)["ip"], "192.0.2.90")
        with self.assertRaises(UserError):
            inventory.associate(self.links, "ada", body, time.time())

    def test_manual_without_legacy(self):
        self.setup_phone()
        self.assertFalse(any("apirest" in path for _, path, *_ in self.sim.asked))
        self.bring([self.ref])
        new = self.found("Device 192.0.2.90", "192.0.2.90")
        self.assertTrue(inventory.pair(self.links, new, self.ref, True, time.time())["review"])

    def test_legacy_denied(self):
        self.sim.legacy = False
        info = self.setup_phone(phone_ips=True)
        self.assertIn("phone IP addresses", info["hidden"])
        self.assertIn(self.ref, self.g.assets())

    def test_missing_bulk_ports(self):
        original = self.sim._legacy

        def answer(method, path, query, headers, body):
            if path.startswith("Phone/"):
                row = self.sim.tables["Phone"][int(path.split("/")[1])]
                return 200, self.sim._row("Phone", row, [], True), {}
            if path == "Phone":
                query = dict(query)
                query.pop("with_networkports", None)
            return original(method, path, query, headers, body)

        self.sim._legacy = answer
        self.assertEqual(self.setup_phone(phone_ips=True)["network"]["phone_count"], 1)
        self.assertEqual(self.g.assets()[self.ref]["nics"][0]["ips"], ["192.0.2.90"])

    def test_shared_address_stays_unconfirmed(self):
        self.sim.asset("Phone", "EXT 2345", nics=[("", "", ["192.0.2.90"])])
        self.setup_phone(phone_ips=True)
        self.bring()
        new = self.found("Device 192.0.2.90", "192.0.2.90")
        self.round()
        self.assertIsNotNone(self.row(new))
        results = inventory.search(self.links, "possible", "192.0.2.90", 0, True, time.time())
        self.assertEqual(results["total"], 2)

    def test_network_names(self):
        names = [{"IPAddress": {"name": "192.0.2.90"}}, {"IPAddress": [{"name": "192.0.2.91"}, {"name": "invalid"}]}]
        ports = glpi_api.Legacy._ports({"NetworkPortEthernet": [{"NetworkName": names}]})
        self.assertEqual(ports[0]["ips"], ["192.0.2.90", "192.0.2.91"])


if __name__ == "__main__":
    unittest.main()
