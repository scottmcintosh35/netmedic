#!/usr/bin/env python3
"""Adds a simulated Cisco Meraki to the made-up data of seed_history.py, for looking at the pages: two organizations, a pair of appliances, a stack,
access points, phones with a computer behind them. A printer has moved, and an access point has failed. Used by   node tests/browser.mjs --meraki

    python3 tests/seed_meraki.py FOLDER [SECONDS]

It stays running, because NetMedic really talks to what is simulated here."""
import os
import random
import sys
import time
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netmedic import depends, devices, meraki_api, settings, web  # noqa: E402
from sim_meraki import AP1, AP2, KEY, LAPTOP, PC, PHONE, PRINTER, SW1, SW2, SW3, iso, sample  # noqa: E402

FOLDER, DAY, SW4, SW5 = sys.argv[1], 86400, "Q2AA-0001-0004", "Q2AA-0001-0005"


def office():
    """The sample, and more of it: a switch with 48 ports, a small one, and enough devices to fill a list."""
    g, rnd = sample(), random.Random(7)
    g.switch(SW4, "N_1", "Floor 2", "MS225-48FP", "00:00:5e:00:53:14", "192.0.2.14", ports=48)
    g.switch(SW5, "N_1", "Meeting room", "MS120-8LP", "00:00:5e:00:53:15", "192.0.2.15", ports=8, sfp=2)
    g.plug(SW1, 2, "10 Gbps", name="Floor 2")
    g.plug(SW4, 49, "10 Gbps", isUplink=True, name="Core")
    g.cable("N_1", SW1, 2, SW4, 49)
    for n in range(1, 39):
        phone, pc = "00:00:5e:00:60:%02x" % n, "00:00:5e:00:61:%02x" % n
        if n % 9 == 0:
            continue
        g.plug(SW4, n, "1 Gbps" if n % 7 else "100 Mbps", poe=n % 5 != 0, watts=round(rnd.uniform(1.8, 5.5), 1) if n % 5 else 0.0, name="Desk 2%02d" % n, vlan=10, voiceVlan=20, kbps=rnd.uniform(5, 4000), lldp=[("System name", "Desk phone %d" % n), ("Chassis ID", phone), ("System capabilities", "Telephone, Bridge")] if n % 5 else [])
        if n % 5:
            g.client("N_1", phone, "Desk phone %d" % n, "198.51.100.%d" % (60 + n), SW4, str(n), "20")
        g.client("N_1", pc, "PC-2%02d" % n, "192.0.2.%d" % (130 + n), SW4, str(n), "10")
    g.devices[SW4]["ports"]["40"].update(enabled=False, status="Disabled", errors=["Port disabled"])
    g.plug(SW4, 41, "100 Mbps", duplex="half", warnings=["Port is running at half duplex"], name="Old machine", crc=211)
    g.devices[SW4]["ports"]["42"].update(status="Connected", speed="1 Gbps", duplex="full", errors=["High proportion of CRC errors"])
    g.fails = {}
    g.fail("N_1", "00:00:5e:00:63:01", AP1, 840)          # one device with an old password
    g.fail("N_1", "00:00:5e:00:63:01", AP1, 9, "assoc", "Association fail", every=3000)
    for n in range(5):
        g.fail("N_1", "00:00:5e:00:62:%02x" % (2 * n + 2), AP1, 1, "dhcp", "DHCP timeout", last=4000 + 600 * n, ssid=1)
    g.devices[AP1]["tries"] = {"assoc": 9, "auth": 840, "dhcp": 5, "dns": 0, "success": 310}
    ap = g.devices[SW2]["ports"]["23"]
    ap.update(speed="100 Mbps", errors=["1 Gigabit link failed, speed downshifted"], kbps=91000.0, out=86000.0)          # its cable is damaged; the access point still says 1000
    for n in range(1, 24):
        g.client("N_1", "00:00:5e:00:62:%02x" % n, "Tablet %d" % n, "192.0.2.%d" % (200 + n), AP2 if n % 2 else AP1, "", "40", "Staff" if n % 3 else "Guests")
    return g


def main():
    os.environ["NETMEDIC_DATA"] = FOLDER
    real, end = time.time, time.time() + float(sys.argv[2] if len(sys.argv) > 2 else 3600)
    clock = [real() - 60 * 60 - 5]
    with mock.patch("time.time", lambda: clock[0]), mock.patch.object(meraki_api.Budget, "turn", lambda self: None):          # nobody has to be spared here
        settings.save(os.path.join(FOLDER, "settings.json"), {"monitor": True, "monitor_parts": []})
        g = office()
        app = web.App("local-test-only", FOLDER)
        m, x = app.monitor, app.links.services["meraki"]
        m.side = mock.Mock(submit=lambda f, *a: f(*a))
        app.links.submit = lambda f, *a: f(*a)
        for name, kind, address, mac in (("Core switch", "switch", "192.0.2.11", "00:00:5e:00:53:11"), ("Switch floor 1", "switch", "192.0.2.12", "00:00:5e:00:53:12"), ("Reception phone", "phone", "198.51.100.31", PHONE), ("Reception computer", "workstation", "192.0.2.120", PC), ("Hall printer", "printer", "192.0.2.77", PRINTER), ("Laptop 7", "laptop", "192.0.2.140", LAPTOP)):
            devices.save(m.store, {"name": name, "category": kind, "address": address, "mac": mac, "location": "Main office", "department": "IT"}, now=clock[0])
        phone = m.store.one("SELECT id, created FROM device WHERE mac = ?", PHONE)
        m.store.write(*[("INSERT INTO phone_slot VALUES (?, ?, ?, 6, 6, 0, 18, ?, ?, ?, 7)", (phone["id"], phone["created"], int(time.time() // 1800 - n) * 1800, int(n % 9 == 0), 6 * (4 + n % 5), 9 + n % 7)) for n in range(1, 300)])
        x.save({"on": True, "url": g.url, "key": KEY, "clients": 10, "configs": True, "places": [{"net": "N_1", "place": "Main office"}, {"net": "N_2", "place": "Branch"}]})

        def go(minutes):
            for n in range(minutes):
                if n % 5 == 0:
                    x.run()
                    if x.state()["error"]:
                        raise SystemExit(x.state()["error"])
                x.also(clock[0])
                app.depends.graph, app.depends.due = depends.build(app, clock[0]), 9e18
                with mock.patch.object(m, "_test"):
                    m.sync(settings.current(), clock[0])
                for _ in range(6):
                    clock[0] += 10
                    x.also(clock[0])
                    with m.lock:
                        m.mind.next = 0
                        m.mind.tick(settings.current(), clock[0])
        go(11)
        now, rnd = clock[0], random.Random(5)
        series = x.db.all("SELECT s.part, s.metric, max(p.total / p.n) AS value FROM series s JOIN point p ON p.series = s.id GROUP BY s.id")
        for back in list(range(40 * 24, 14 * 24, -24)) + list(range(14 * 24, 1, -1)):
            x.db.measure({(r["part"], r["metric"]): max(0, r["value"] * rnd.uniform(.6, 1.3)) for r in series}, now - back * 3600)
        rules = g.conf[("N_1", "appliance/firewall/l3FirewallRules")]["rules"]          # somebody changes the firewall and the password of a wireless network
        g.conf[("N_1", "appliance/firewall/l3FirewallRules")] = {"rules": [dict(rules[0], policy="allow"), {"comment": "Cameras", "policy": "deny", "protocol": "tcp", "srcCidr": "192.0.2.192/27", "destCidr": "Any", "destPort": "443"}, rules[1]]}
        g.conf[("N_1", "wireless/ssids")] = [dict(g.conf[("N_1", "wireless/ssids")][0], psk="Example-Wifi-2"), g.conf[("N_1", "wireless/ssids")][1]]
        g.changes.append({"org": "100", "ts": iso(clock[0] - 60), "adminName": "Sam Example", "adminEmail": "sam@example.com", "adminId": "1", "networkId": "N_1", "networkName": "Main office", "ssidName": None, "page": "Firewall", "label": "Outbound rules",
                          "oldValue": '{"comment": "Guests stay outside", "policy": "deny"}', "newValue": '{"comment": "Guests stay outside", "policy": "allow"}'})
        x.db.write(("UPDATE conf_read SET tried = 0", ()), ("UPDATE job SET tried = 0 WHERE name = 'changelog'", ()))
        g.pull(SW2, "24")                                   # the printer moves
        g.plug(SW3, 7, "100 Mbps", name="Printer hall", vlan=30)
        g.client("N_1", PRINTER, "PRN-HALL", "192.0.2.77", SW3, "7", "30")
        g.devices[AP2]["status"] = "offline"
        g.vpn["N_1"]["merakiVpnPeers"][0]["reachability"] = "unreachable"
        go(45)
        app.links.stop()
        app.look.close()
        m.store.close()
    print("ready", flush=True)
    while time.time() < end:
        time.sleep(1)


if __name__ == "__main__":
    main()
