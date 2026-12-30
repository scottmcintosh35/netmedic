#!/usr/bin/env python3
"""Cisco Meraki, against a simulated Dashboard API. Nothing here talks to a real one."""
import json
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim_meraki as sim  # noqa: E402
from netmedic import connections, meraki, meraki_api, merakiread, settings  # noqa: E402
from netmedic.core import UserError  # noqa: E402
from sim_meraki import AP1, AP2, KEY, LAPTOP, MX1, MX2, PC, PHONE, PRINTER, SW1, SW2, SW3  # noqa: E402
from test_connect import Installation  # noqa: E402
from test_virtual import Box  # noqa: E402


class Base(Installation):
    def setUp(self):
        super().setUp()
        for p in (mock.patch.object(meraki, "Vault", Box), mock.patch.object(meraki_api.Budget, "turn", lambda s: None)):
            p.start()
            self.addCleanup(p.stop)
        self.links.close()
        self.links = connections.installed(self.monitor, self.folder.name)
        self.addCleanup(self.links.close)
        self.x = self.links.services["meraki"]
        self.addCleanup(self.x.close)
        self.g = sim.sample()
        self.addCleanup(self.g.close)
        self.now = time.time()

    def connect(self, **more):
        self.x.save(dict({"on": True, "url": self.g.url, "key": KEY}, **more))
        return self.x

    def read(self, later=0, good=True):
        """One round, so many seconds later."""
        self.now += later
        with mock.patch("time.time", return_value=self.now):
            self.x.run()
        if good:
            self.assertIsNone(self.x.state()["error"])
        return self.x.state()

    def part(self, kind, ref):
        return self.x.db.by_ref(kind)[ref]

    def port(self, serial, n):
        return self.part("port", "%s/%s" % (serial, n))

    def asked(self, words=""):
        return [a for a in self.g.asked if words in a[1]]


class Access(Base):
    def test_the_key_is_kept_encrypted_and_never_shown(self):
        self.connect()
        with open(self.x.path) as f:
            raw = f.read()
        self.assertNotIn(KEY, raw)
        self.assertIn("sealed", raw)
        self.assertNotIn(KEY, json.dumps(self.x.view()))
        self.assertEqual(meraki.Meraki(self.links).set["key"], KEY)
        self.assertNotIn(KEY, json.dumps(self.x.for_backup(False)))
        self.assertEqual(self.x.for_backup(False)["left_out"], ["key"])

    def test_the_key_goes_only_to_meraki(self):
        for bad in ("https://meraki.example.com/api/v1", "https://api.meraki.com.example.net", "http://api.meraki.com/api/v1", "https://example.net/meraki.com"):
            self.assertRaises(UserError, self.x.save, {"url": bad, "key": KEY})
        self.x.save({"url": "https://api.meraki.ca", "key": KEY})
        self.assertEqual(self.x.set["url"], "https://api.meraki.ca/api/v1")
        self.assertRaises(UserError, self.x.save, {"key": "two words here and more of it"})
        for to in ("https://evil.example.net/api/v1/organizations", "http://n1.meraki.com/api/v1/organizations"):
            with mock.patch.object(self.g, "answer", return_value=(302, None, {"Location": to})):
                self.connect()
                self.assertIn("does not belong to Cisco Meraki", self.read(good=False)["error"])

    def test_a_redirect_within_meraki_is_followed(self):
        real = self.g.answer

        def answer(method, path, query, headers, body):
            if path.startswith("/api/v1"):
                return 308, None, {"Location": "http://127.0.0.1:%d%s" % (self.g.port, path.replace("/api/v1", "/shard/api/v1", 1))}
            return real(method, path.replace("/shard", "", 1), query, headers, body)
        with mock.patch.object(self.g, "answer", answer):
            self.assertEqual(meraki_api.Api({"url": self.g.url, "key": KEY}).rows("/organizations")[0]["name"], "Example Company")

    def test_a_wrong_key(self):
        self.g.key = "f" * 40
        self.assertEqual([s["ok"] for s in self.x.try_settings({"url": self.g.url, "key": KEY})], [False])
        self.connect()
        s = self.read(good=False)
        self.assertIn("does not accept the API key", s["error"])
        self.assertNotIn(KEY, s["error"])

    def test_the_test_names_what_is_missing(self):
        steps = self.x.try_settings({"url": self.g.url, "key": KEY})
        self.assertEqual([s["ok"] for s in steps], [True, True, True], steps)
        self.assertEqual(self.x.picks("orgs"), [["200", "Example Branches"], ["100", "Example Company"]])
        self.assertEqual(self.x.picks("nets"), [["N_2", "Branch North"], ["N_1", "Main office"]])
        self.g.hidden, self.g.admins = ["/appliance/", "/licenses/"], [{"email": "reader@example.com", "orgAccess": "full"}]
        text = " ".join(s["text"] for s in self.x.try_settings({"url": self.g.url, "key": KEY}))
        self.assertIn("may not read the internet uplinks, the VPN connections. Those", text)
        self.assertIn("the licenses could not be read (not permitted)", text)
        self.assertNotIn("licenses", text.partition("the licenses could not be read")[0], "they are no reason to doubt the rest")
        self.assertIn("could also change settings", text)
        self.g.orgs["200"]["api"] = {"enabled": False}
        self.assertIn("Example Branches: the API is turned off", " ".join(s["text"] for s in self.x.try_settings({"url": self.g.url, "key": KEY})))

    def test_it_only_reads(self):
        self.x.try_settings({"url": self.g.url, "key": KEY})
        self.connect()
        self.read()
        self.assertEqual({a[0] for a in self.g.asked}, {"GET"})


class Limits(Base):
    def test_it_waits_as_long_as_it_is_told(self):
        self.connect()
        self.g.limit, self.g.wait = 2, "7"
        with mock.patch.object(self.x.budget, "hold") as hold:
            self.read()
        self.assertEqual([c[0][0] for c in hold.call_args_list], [7, 7])
        u = self.x.usage(self.now)
        self.assertEqual((u["limited"], u["bad"] >= 2, u["day"] > 20), (2, True, True))

    def test_without_a_time_the_pauses_grow(self):
        api = meraki_api.Api({"url": self.g.url, "key": KEY})
        self.g.limit, self.g.wait = 4, ""
        with mock.patch.object(api.budget, "hold") as hold:
            api.rows("/organizations")
        self.assertEqual([c[0][0] for c in hold.call_args_list], [1, 2, 4, 8])

    def test_a_long_wait_ends_the_round(self):
        self.connect()
        self.g.limit, self.g.wait = 99, "900"
        self.read(good=False)
        r = self.links.db.one("SELECT * FROM service WHERE name = 'meraki'")
        self.assertEqual((round(r["next"] - r["tried"]), len(self.g.asked)), (900, 1))

    def test_a_distance_between_requests(self):
        b = meraki_api.Budget()
        mock.patch.stopall()
        b.rate = 50
        t = time.monotonic()
        for _ in range(6):
            meraki_api.Budget.turn(b)
        self.assertGreaterEqual(time.monotonic() - t, 0.09)

    def test_all_pages_are_read(self):
        self.g.page = 3
        for n in range(20):
            self.g.client("N_1", "02:00:00:00:00:%02x" % n, "PC-%d" % n, "192.0.2.%d" % (150 + n), SW2, "3")
        self.connect()
        self.read()
        self.assertEqual(self.x.db.one("SELECT count(*) AS n FROM client")["n"], 24)
        self.assertEqual(len(self.x.db.parts("dev")), 8)

    def test_a_page_somewhere_else_is_not_asked(self):
        with mock.patch.object(self.g, "answer", return_value=(200, [{"id": "1"}], {"Link": "<https://example.net/x>; rel=next"})):
            self.assertRaises(UserError, meraki_api.Api({"url": self.g.url, "key": KEY}).rows, "/organizations")


class Reading(Base):
    def test_everything_of_two_organizations(self):
        self.connect()
        s = self.read()
        self.assertEqual({k: s["info"][k] for k in ("organizations", "networks", "devices", "ports", "clients", "notes")}, {"organizations": 2, "networks": 2, "devices": 8, "ports": 16 + 28 + 28, "clients": 4, "notes": []})
        d = self.part("dev", SW2)
        self.assertEqual((d["name"], d["data"]["mac"], d["data"]["ip"], d["data"]["model"], d["data"]["firmware"], d["data"]["public"], d["live"]["status"]), ("Floor 1", "00:00:5e:00:53:12", "192.0.2.12", "MS225-24P", "switch-17-1-4", "198.51.100.7", "online"))
        p = self.port(SW2, 12)
        self.assertEqual((p["name"], p["data"]["vlan"], p["data"]["voice"], p["live"]["status"], p["live"]["speed"], p["live"]["power"], p["live"]["watts"], p["live"]["kbps"], p["live"]["near"]["name"]), ("Desk 12", 10, 20, "connected", "1 Gbps", True, 3.2, [20.0, 5.0, 15.0], "SIP-T54W"))
        self.assertEqual([p["data"]["port"] for p in self.x.db.ports_of(SW2)][:3] + [len(self.x.db.ports_of(SW2))], ["1", "2", "3", 28])
        u = self.part("dev", MX1)["live"]
        self.assertEqual((u["role"], u["ha"], [(x["port"], x["status"], x["loss"], x["delay"]) for x in u["uplinks"]], u["use"]["wan1"]), ("primary", True, [("wan1", "active", 0.0, 12.0), ("wan2", "ready", 0.0, 12.0)], [1000.0, 100.0]))
        self.assertEqual([p["state"] for p in self.part("vpn", "N_1")["live"]["peers"]], ["reachable", "reachable"])
        a = self.part("dev", AP1)["live"]
        self.assertEqual((a["clients"], a["busy"]["2.4"]["total"], a["tries"]["auth"], [r["ssid"] for r in a["radio"]], a["delay"], self.part("dev", AP2)["live"]["clients"]), (1, 62.0, 12, ["Staff", "Guests"], 14.2, 0))
        self.assertEqual((self.part("stack", "7001")["data"]["members"], self.part("vlan", "N_1/20")["name"], self.part("upgrade", "900")["data"]["to"], self.part("org", "100")["data"]["licence"]["status"]), ([SW2, SW3], "Voice", "MS 17.2.1", "OK"))
        self.assertEqual(len(self.x.db.all("SELECT * FROM wire")), 8, "each cable from both sides")

    def test_two_clients_at_one_port_stay_two(self):
        self.connect()
        self.read()
        rows = self.x.db.all("SELECT mac, vlan FROM client WHERE serial = ? AND port = '12' ORDER BY mac", SW2)
        self.assertEqual([(r["mac"], r["vlan"]) for r in rows], [(PHONE, "20"), (PC, "10")])

    def test_only_what_was_chosen(self):
        self.connect(orgs=["100"])
        self.read()
        self.assertEqual(([p["ref"] for p in self.x.db.parts("net")], self.asked("/organizations/200/")), (["N_1"], []))
        self.x.save({"nets": ["N_1"], "orgs": []})
        self.read(7200)
        self.assertEqual({p["data"]["net"] for p in self.x.db.parts("dev")}, {"N_1"})

    def test_whole_organizations_are_asked_at_once(self):
        self.connect()
        self.read()
        self.assertEqual([a[1] for a in self.g.asked if "/devices/Q2" in a[1] and not a[1].endswith("/ports/statuses/packets")], [], "no request for a single device")
        first = len(self.g.asked)
        self.read(300)
        self.assertLess(len(self.g.asked) - first, 20)
        again = [a[1] for a in self.g.asked[first:]]
        self.assertFalse([p for p in again if p.endswith(("/devices", "/networks", "/licenses/overview", "/ports/bySwitch"))], "these are read once an hour or less")
        self.assertTrue([p for p in again if p.endswith("/switch/ports/statuses/bySwitch")])

    def test_later_only_changed_switches(self):
        self.connect()
        self.read()
        self.g.devices[SW2]["edited"] = True
        self.g.devices[SW2]["ports"]["12"]["voiceVlan"] = 21
        first = len(self.g.asked)
        self.read(3700)
        q = next(a for a in self.g.asked[first:] if a[1].endswith("/switch/ports/bySwitch"))[2]
        self.assertIn("configurationUpdatedAfter", q)
        self.assertEqual((self.port(SW2, 12)["data"]["voice"], len(self.x.db.parts("port"))), (21, 72), "the others are still there")

    def test_what_fails_leaves_the_rest_alone(self):
        self.connect()
        self.read()
        self.g.broken = {"/vpn/": 500}
        self.g.devices[SW2]["status"] = "alerting"
        s = self.read(300)
        self.assertEqual((len(s["info"]["notes"]), self.part("dev", SW2)["live"]["status"], len(self.x.db.parts("vpn"))), (1 + 1, "alerting", 2), "two organizations, one note each")
        self.g.broken = {"/devices/availabilities": 500}
        self.assertIn("500", self.read(300, good=False)["error"])
        self.assertEqual(len(self.x.db.parts("dev")), 8, "what was read before stays")

    def test_what_may_not_be_read_is_not_asked_all_the_time(self):
        self.g.hidden = ["/appliance/vpn"]
        self.connect()
        self.read()
        n = len(self.asked("/appliance/vpn"))
        self.read(300)
        self.assertEqual(len(self.asked("/appliance/vpn")), n)
        self.read(6 * 3600)
        self.assertGreater(len(self.asked("/appliance/vpn")), n)
        self.assertTrue(next(j for j in self.x.jobs() if j["name"] == "vpn")["refused"])

    def test_a_removed_device(self):
        self.connect()
        self.read()
        del self.g.devices[AP2]
        self.g.links["N_1"] = self.g.links["N_1"][:3]
        self.read(3700)
        self.assertIn(AP2, self.x.db.by_ref("dev"), "once is not enough")
        self.read(3700)
        self.assertNotIn(AP2, self.x.db.by_ref("dev"))
        self.assertIn(AP2, self.x.db.by_ref("dev", gone=True))

    def test_another_address_forgets(self):
        self.connect()
        self.read()
        self.assertRaises(UserError, self.x.save, {"url": "https://api.meraki.ca/api/v1"})
        self.x.save({"on": False, "url": "https://api.meraki.ca/api/v1"})
        self.assertEqual((self.x.set["key"], self.x.db.parts("dev"), self.x.db.all("SELECT * FROM client")), ("", [], []))


class History(Base):
    def happened(self, *kinds):
        return [(e["kind"], e["serial"], e["port"], e["mac"], e["before"], e["after"]) for e in self.x.db.all("SELECT * FROM happen ORDER BY id") if not kinds or e["kind"] in kinds]

    def setUp(self):
        super().setUp()
        self.connect()
        self.read()

    def test_the_beginning_is_no_change(self):
        self.assertEqual(self.happened(), [])
        self.assertEqual(len(self.x.db.all("SELECT * FROM seat WHERE end IS NULL")), 4)

    def test_a_device_moves_to_another_port(self):
        self.g.pull(SW2, 24)
        self.g.plug(SW3, 7, "100 Mbps", vlan=30)
        self.g.client("N_1", PRINTER, "PRN-HALL", "192.0.2.78", SW3, "7", "30")
        self.read(900)
        self.assertEqual(self.happened("moved", "address"), [("moved", SW3, "7", PRINTER, SW2 + "/24", SW3 + "/7"), ("address", SW3, "7", PRINTER, "192.0.2.77", "192.0.2.78")])
        self.assertIn(("link", SW2, "24", "", "connected", "disconnected"), self.happened("link"))
        for found in (self.x.log.places(macs=[PRINTER]), self.x.log.places(words="prn-h")):
            self.assertEqual([(r["serial"], r["port"], r["end"] is None) for r in found], [(SW3, "7", True), (SW2, "24", False)])
        self.assertEqual([r["port"] for r in self.x.log.places(ips=["192.0.2.77"])], ["24"], "by the address that it had then")
        self.assertEqual(self.x.log.places(words="%"), [])

    def test_a_device_leaves_and_comes_back(self):
        self.g.client("N_1", PC, "PC-RECEPTION", "192.0.2.120", SW2, "12", "10", status="Offline")
        self.read(900)
        self.assertEqual([r["mac"] for r in self.x.db.all("SELECT mac FROM seat WHERE port = '12' AND end IS NULL")], [PHONE])
        self.g.client("N_1", PC, "PC-RECEPTION", "192.0.2.120", SW2, "12", "10")
        self.read(900)
        self.assertEqual(len(self.x.log.places(macs=[PC])), 2)
        self.assertEqual(self.happened("moved"), [])

    def test_settings_speed_power_and_errors(self):
        p = self.g.devices[SW2]["ports"]["12"]
        self.g.devices[SW2]["edited"] = True
        p.update(voiceVlan=99, speed="100 Mbps", poe=False, errors=["Very high proportion of CRC errors"])
        self.read(3700)
        self.assertEqual(set(self.happened()), {("voice", SW2, "12", "", "20", "99"), ("speed", SW2, "12", "", "1 Gbps full", "100 Mbps full"), ("power", SW2, "12", "", "on", "off"), ("errors", SW2, "12", "", "", "Very high proportion of CRC errors")})
        got = self.x.log.of_port(SW2, "12", self.now)
        self.assertEqual((len(got["events"]), len(got["seats"])), (4, 2))

    def test_someone_who_is_not_listed_any_more(self):
        self.g.clients["N_1"] = [c for c in self.g.clients["N_1"] if c["mac"] != LAPTOP]
        self.read(900)
        self.assertEqual((self.x.db.one("SELECT online FROM client WHERE mac = ?", LAPTOP)["online"], self.x.db.one("SELECT end FROM seat WHERE mac = ?", LAPTOP)["end"] is not None), (0, True))

    def test_old_history_is_deleted(self):
        self.g.pull(SW2, 24)
        self.g.client("N_1", PRINTER, "PRN-HALL", "", SW2, "24", "30", status="Offline")
        self.read(900)
        self.x.clean_up(self.links.db, settings.current(), self.now + 31 * 86400, {})
        self.assertEqual((self.happened("link"), len(self.x.log.places(macs=[PRINTER]))), ([], 1))
        self.x.clean_up(self.links.db, settings.current(), self.now + 91 * 86400, {})
        self.assertEqual(self.x.log.places(macs=[PRINTER]), [])


class Events(Base):
    def told(self):
        return [(e["kind"], e["name"], e["severity"]) for e in self.x.db.all("SELECT * FROM event ORDER BY id")]

    def test_what_happens(self):
        self.connect()
        self.read()
        self.assertEqual(self.told(), [])
        self.g.devices[SW3]["status"] = "offline"
        self.g.devices[MX1]["uplinks"][0]["status"] = "failed"
        self.g.devices[MX1]["uplinks"][1]["status"] = "active"
        self.g.vpn["N_1"]["merakiVpnPeers"][0]["reachability"] = "unreachable"
        self.g.vpn["N_1"]["deviceSerial"] = MX2
        self.read(300)
        self.assertEqual(self.told(), [("offline", "Floor 1 B", "problem"), ("uplink down", "Firewall A", "problem"), ("uplink change", "Firewall A", "attention"), ("vpn down", "Main office", "problem"), ("failover", "Main office", "attention")])
        self.g.devices[SW3]["status"] = "online"
        self.g.devices[MX1]["uplinks"][0]["status"] = "ready"
        self.g.vpn["N_1"]["merakiVpnPeers"][0]["reachability"] = "reachable"
        self.read(300)
        self.assertEqual([t[0] for t in self.told()[5:]], ["online", "uplink up", "vpn up"])

    def test_new_firmware(self):
        self.connect()
        self.read()
        self.g.devices[AP1]["firmware"] = "wireless-31-1-6"
        self.read(3700)
        self.assertEqual(self.told(), [("firmware", "AP Lobby", "information")])


class Words(unittest.TestCase):
    def test_times_ports_and_speeds(self):
        self.assertEqual(merakiread.moment("2018-02-11T00:00:00.090210Z"), 1518307200.0)
        self.assertEqual(merakiread.moment("2020-11-05 15:50:05 UTC"), 1604591405.0)
        self.assertEqual([merakiread.moment(v) for v in (None, "", "soon", True, "2020-13-45T00:00:00Z")], [None] * 5)
        self.assertEqual([merakiread.port_of(v) for v in ("Port 20", "20", "20 / Uplink", None, "1_C9300-NM-8X_1")], ["20", "20", "20", "", "1_C9300-NM-8X_1"])
        self.assertEqual([merakiread.speed(v) for v in ("1 Gbps", "2.5 Gbps", "100 Mbps", "")], [10 ** 9, 2500000000, 10 ** 8, None])
        self.assertEqual(merakiread.day_of("Feb 8, 2020 UTC"), 1581120000.0)

    def test_only_links_of_the_dashboard(self):
        self.assertTrue(merakiread.link("https://n1.meraki.com/x/n/y/manage"))
        for bad in ("javascript:alert(1)", "http://n1.meraki.com/", "https://meraki.com.example.net/", "https://example.net/?https://meraki.com/", 'https://n1.meraki.com/"x'):
            self.assertEqual(merakiread.link(bad), "", bad)


if __name__ == "__main__":
    unittest.main(verbosity=2)
