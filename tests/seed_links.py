#!/usr/bin/env python3
"""Connect a data folder that seed_history.py has filled with simulated devices and services, for looking at the pages.

    python3 tests/seed_links.py DATA [SECONDS]

It stays running, because NetMedic really talks to what is simulated here. "ready" means that NetMedic can be started with
the folder, and with the lines before it in the environment. A line in the file DATA/sim-commands changes something: "plug 3 0", "errors 5 400", "battery", "power", "wait 60", "asset Computer NB-1 EX1".
"""
import json
import os
import random
import re
import socket
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim_devices as sim  # noqa: E402
import sim_glpi  # noqa: E402
import sim_services  # noqa: E402
from netmedic import connections, desk, devices, monitoring, ports, unify  # noqa: E402

FOLDER, H, D = sys.argv[1], 3600.0, 86400


def snmp_devices(links, now):
    """A switch, a UPS and a storage server, with a past."""
    store, p, rnd = links.monitor.store, links.ports, random.Random(3)
    switch, ups, nas = sim.Switch(ports=24), sim.Ups(), sim.Storage()
    printer = sim.Printer()
    switch.rows[7]["in_errors"], switch.rows[9]["alias"], switch.rows[12]["admin"], switch.rows[12]["oper"], switch.rows[25]["rate_in"], switch.rows[25]["rate_out"] = 0, "Warehouse", 2, 2, 90 * 10 ** 6, 41 * 10 ** 6
    macs = {d["name"]: (d["mac"] or "").replace(":", "") for d in store.all("SELECT name, mac FROM device")}
    switch.neighbour(7, "Access point 1st floor", "eth0", b"\x10\x00", "Wi-Fi 6")
    for port, names in ((3, ("Front office PC 1",)), (4, ("Reception phone",)), (6, ("Front office PC 2", "Label printer")), (7, ("Camera entrance",))):
        for one in names:
            if macs.get(one):
                switch.learned(macs[one], port)
    access = p.save_profile(None, dict(sim.USERS["signed"], name="Switches and UPS", version="3"))
    p.save_profile(None, {"name": "Old printers", "version": "2c", "community": "test-community"})
    p.save({"on": True, "every": 30, "timeout": 1, "tries": 2})
    name = {d["name"]: d["id"] for d in store.all("SELECT id, name FROM device")}
    name["Backup storage"] = devices.save(store, {"name": "Backup storage", "category": "storage", "address": "192.0.2.22", "location": "Server room", "department": "IT"})
    for n, x in (("Server room switch", switch), ("UPS server room", ups), ("Backup storage", nas), ("Label printer", printer)):
        p.configure(name[n], {"profile": access, "address": "127.0.0.1", "port": x.agent.port})
        p.read(name[n], True)
    db, sw = links.db, name["Server room switch"]
    nics, steps = {r["name"]: r["id"] for r in db.all("SELECT * FROM nic WHERE device = ?", sw)}, []
    for port, speed, top in (("Te1/1/1", 1e10, 2.4e9), ("Gi1/0/1", 1e9, 6e7), ("Gi1/0/2", 1e9, 4e6), ("Gi1/0/3", 1e9, 3.5e8), ("Gi1/0/7", 1e9, 9e7)):
        at = (now - 30 * D) // ports.SLOT * ports.SLOT
        while at < now - ports.SLOT:
            day = max(0.0, 1 - abs((at / H - 13) % 24 - (12 if (at / H - 13) % 24 > 12 else 0)) / 7.0) if (at // D + 4) % 7 < 5 else .1
            a, b = (top * f * (.05 + day) * rnd.uniform(.6, 1.2) for f in (.5, .22))
            bad = rnd.choice([0] * 40 + [rnd.randint(1, 9)]) if port == "Gi1/0/7" else 0
            gone = port == "Gi1/0/3" and 50 * H < now - at < 57 * H
            steps.append(("INSERT INTO traffic_slot VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (nics[port], at, 900, *((0, 0, 0, 0) if gone else (a / 8 * 900, b / 8 * 900, min(speed, a * 1.8), min(speed, b * 1.7))), bad, rnd.choice([0, 0, 0, 12]) if port == "Te1/1/1" else 0, speed, 900 if gone else 0)))
            at += ports.SLOT
    for back, port, kind, text in ((57, "Gi1/0/3", "down", "Gi1/0/3: link down"), (50, "Gi1/0/3", "up", "Gi1/0/3: link up, 1 Gbit/s"), (212, "Gi1/0/7", "speed", "Gi1/0/7: 1 Gbit/s instead of 100 Mbit/s")):
        steps.append(("INSERT INTO nic_event (device, nic, time, kind, text) VALUES (?, ?, ?, ?, ?)", (sw, nics[port], now - back * H, kind, text)))
    db.write(*steps)
    p.setup_port(nics["Gi1/0/7"], {"note": "Access point 1st floor", "watch": True})
    return switch, ups, nas


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def old_traps(links, now, devices_):
    """Two messages that arrived before, as if the receiver had been on."""
    t = links.traps
    t.save({"on": True, "listen": "127.0.0.1", "port": free_port(), "known": False})
    links.db.write(*[("INSERT INTO trap (time, last, count, source, device, oid, title, text, category, severity, version, detail, mark) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '2c', ?, ?)",
                      (now - a * H, now - b * H, n, "192.0.2.9", devices_["UPS server room"], oid, title, text, "power", severity, json.dumps({"values": [["1.3.6.1.4.1.318.2.3.3.0", "UPS: " + title]], "uptime": 77}), "seed%d" % a))
                     for a, b, n, oid, title, text, severity in ((30, 29.9, 3, "1.3.6.1.4.1.318.0.5", "Runs on its battery", "There is a power failure. The battery lasts for a limited time.", "problem"), (29.8, 29.8, 1, "1.3.6.1.4.1.318.0.9", "Mains power is back", "The UPS charges its battery again.", "healthy"))])


def old_logs(links, now, devices_):
    """Messages in the logs, as if the receiver had been on. The devices and the texts are invented."""
    x = links.logs
    x.save({"on": True, "listen": "127.0.0.1", "port": free_port(), "known": False})
    for n in range(130):
        x.waiting.append((now - 7200 + n * 30, "192.0.2.11", devices_["UPS server room"], None, 6, "", "events", "Self-test step %d finished" % n))
    for ago, level, app, text in ((900, 3, "LINK-3-UPDOWN", "Interface Gi1/0/3, changed state to down"), (840, 4, "power", "Input voltage is low"), (600, 5, "sshd", "Failed password for ada from 192.0.2.77 port 5022")):
        x.waiting.append((now - ago, "192.0.2.9", devices_["UPS server room"], None, level, "", app, text))
    born = links.born()
    x.waiting = [r[:3] + (born[r[2]],) + r[4:] for r in x.waiting]
    x.waiting.append((now - 300, "192.0.2.200", None, None, 5, "gate", "", "Hello from a device that is not in the list"))
    x.flush()


def old_traffic(links, now):
    """Three days of traffic, as a firewall and a switch would report it. The devices, the addresses and the amounts are invented."""
    x, rnd = links.traffic, random.Random(3)
    x.save({"on": True, "listen": "127.0.0.1", "port": free_port(), "known": False})
    people = ["192.168.50.%d" % n for n in range(20, 60)]
    devices.save(links.monitor.store, {"name": "Access point lobby", "category": "access_point", "address": "192.168.50.20", "location": "Lobby"})
    for slot in range(3 * 288, 0, -1):
        t = now - slot * 300
        busy = .15 + max(0, 1 - abs((t % 86400) / 3600 - 17) / 7)
        found = [("203.0.113.80", ip, 6, 443, 51000, int(rnd.expovariate(1) * 4e6 * busy) + 1, 9) for ip in rnd.sample(people, 9)] + [(ip, "198.51.100.25", 6, 51000, 993, int(rnd.expovariate(1) * 3e5 * busy) + 1, 9) for ip in rnd.sample(people, 3)]
        found += [("192.168.50.2", ip, 6, 445, 50000, int(rnd.expovariate(1) * 9e6 * busy) + 1, 9) for ip in rnd.sample(people, 3)] + [("192.168.50.21", "192.0.2.53", 17, 50000, 53, 900, 9), ("203.0.113.9", "192.168.50.10", 6, 443, 50000, int(8e6 * busy), 9)]
        x.vias["192.0.2.1"] = ("NetFlow 9", 0, t)
        x.count(found, "192.0.2.1", t)
        x.flush() if slot % 50 == 0 else None
    x.vias["192.0.2.2"] = ("sFlow 5", 1, now - 60)
    x.count([("192.168.50.2", "192.168.50.20", 6, 445, 50000, 5 * 10 ** 7, 9)], "192.0.2.2", now - 60)
    x.flush()


def zabbix(links, now):
    """Hosts of which some are in the list of devices, with problems now and before."""
    z = sim_services.Zabbix()
    devices.save(links.monitor.store, {"name": "Accounting server", "category": "server", "address": "192.0.2.20", "location": "Server room", "department": "Accounting"})
    books = z.host("srv-books-1", "192.0.2.20", "Servers", "Accounting server", template="Linux by Zabbix agent")
    web, core, ups, old = z.host("srv-files-1", "192.0.2.21", "Servers", "File server", template="Linux by Zabbix agent"), z.host("sw-core-1", "192.0.2.2", "Network", type="Switch"), z.host("ups-1", "192.0.2.9", "Power"), z.host("srv-app-2", "192.0.2.120", "Servers", location="Server room", template="Linux by Zabbix agent")
    z.host("prn-label", "192.0.2.31", "Printers", template="Printer by SNMP")
    z.host("ap-warehouse", "192.0.2.143", "Network", type="Access point", location="Warehouse")
    z.host_for_netmedic()
    z.problem(web, "Linux: FS [/srv]: Space is low (used > 80%)", 2, ago=26 * H)
    z.problem(old, "Nginx: Service is down", 4, ago=0.4 * H)
    z.problem(core, "Interface Gi1/0/12(): Link down", 1, ago=3 * H)
    for host, name, severity, ago, lasted in ((web, "Linux: High CPU utilization (over 90% for 5m)", 2, 40 * H, 1500), (books, "Unavailable by ICMP ping", 4, 75.1 * H, 9000), (ups, "APC: UPS is on battery", 4, 30 * H, 700), (core, "Interface Gi1/0/3(): Link down", 3, 57 * H, 7 * H), (old, "Linux: srv-app-2 has been restarted (uptime < 10m)", 2, 110 * H, 600)):
        z.problem(host, name, severity, ago=ago, lasted=lasted)
    x = links.services["zabbix"]
    x.save({"on": True, "url": z.url, "token": z.TOKEN, "write_token": z.WRITER, "ack": True, "least": 1, "every": 1})
    x.run()
    return z


def netbox(links, now):
    """An inventory that agrees with the network in most places."""
    n, store = sim_services.NetBox(), links.monitor.store
    n.named("dcim/regions", "North")
    n.named("dcim/sites", "Main office", region={"id": 1, "name": "North"}, physical_address="1 Example Road")
    n.named("dcim/sites", "Warehouse", region={"id": 1, "name": "North"}, physical_address="12 Harbour Street")
    room, rack = {"id": 1, "name": "Server room"}, {"id": 1, "name": "R1"}
    n.device("sw-core-1", "192.0.2.2/24", tenant="IT", role="Access switch", model="EX-24P", serial="SN-SW-0001", asset_tag="A-0107", location=room, rack=rack, position=20.0, face={"value": "front", "label": "Front"}, tags=("network",))
    n.device("srv-files-1", "192.0.2.21/24", tenant="IT", model="SRV-2U", serial="SN-SRV-0021", asset_tag="A-0121", location=room, rack=rack, position=8.0, tags=("backup",))
    n.device("srv-books-1", "192.0.2.20/24", tenant="Accounting", model="SRV-1U", serial="SN-SRV-0020", asset_tag="A-0120", location=room, rack=rack, position=11.0)
    n.device("ups-1", "192.0.2.9/24", tenant="IT", role="UPS", model="UPS 1500", serial="SN-UPS-1", location=room)
    n.device("srv-app-2", "192.0.2.120/24", tenant="Sales", vm=True)
    n.device("ap-warehouse", "192.0.2.143/24", site="Warehouse", role="Access point", model="AP-6")
    n.device("srv-old", "192.0.2.240/24", site="Warehouse", tenant="Shipping", status="decommissioning")
    n.device("srv-lab-7", "192.0.2.31/24", role="Server", model="SRV-1", site="Warehouse")
    n.device("Label printer", "192.0.2.131/24", role="Printer", model="PRN-3", tenant="Shipping", site="Warehouse")
    n.mac("00:00:5e:00:53:03", n.nic(n.device("pc-front-1", "192.0.2.61/24", role="Workstation", model="PC-5", tenant="Accounting"), "nic1"))
    pc = n.device("Front office PC 2", "192.0.2.162/24", role="Workstation", model="PC-5", tenant="Sales")
    n.device("pc-visitors", "192.0.2.62/24", role="Workstation", model="PC-5", status="offline")
    sw = next(x for x in n.tables["dcim/devices"].values() if x["name"] == "sw-core-1")
    by = {x["name"]: x for x in n.tables["dcim/devices"].values()}
    n.cable(n.nic(sw, "GigabitEthernet1/0/2"), n.nic(by["srv-books-1"], "eth1"), "C-0101")
    printer = n.device("Copier 2nd floor", "192.0.2.163/24", role="Printer", model="PRN-9", tenant="Sales")
    n.cable(n.nic(sw, "GigabitEthernet1/0/9"), n.nic(by["Label printer"], "lan"), "C-0144")
    n.cable(n.nic(sw, "GigabitEthernet1/0/11"), n.nic(pc, "nic1"))
    n.cable(n.nic(by["ap-warehouse"], "eth1"), n.nic(printer, "lan"))
    for port, text, far, vlan in (("GigabitEthernet1/0/1", "File server", ("srv-files-1", "eth0"), (20, "Servers")), ("GigabitEthernet1/0/7", "Access point 1st floor", None, (30, "Wireless")), ("TenGigabitEthernet1/1/1", "Uplink", ("rt-main", "sfp1"), None)):
        n.nic(sw, port, description=text, connected_endpoints=[{"id": 1, "name": far[1], "device": {"id": 99, "name": far[0]}}] if far else None, untagged_vlan={"id": 1, "vid": vlan[0], "name": vlan[1]} if vlan else None)
    x = links.services["netbox"]
    x.save({"on": True, "url": n.url, "token": n.READER, "write": True, "write_token": n.WRITER, "every": 15})
    unify.choose(links, "netbox", "device:%d" % pc["id"], store.one("SELECT id FROM device WHERE name = 'Front office PC 2'")["id"], now)
    x.run()
    if x.state()["error"]:
        raise SystemExit("NetBox: " + x.state()["error"])
    return n


def zoho(links, now):
    """A help desk with tickets in every state. NetMedic has to be started with its address in the environment."""
    z, store = sim_services.Desk(), links.monitor.store
    os.environ[desk.SERVER] = z.url
    x = links.services["desk"]
    links.hurry = lambda name: None
    x.save({"on": True, "client_id": z.CLIENT, "client_secret": z.SECRET, "code": z.CODE, "email": "network@example.com", "agent": z.ADA, "category": "Network", "widget": True,
            "rules": [{"by": "place", "is": "Warehouse", "agent": z.BOB, "priority": "", "category": ""}, {"by": "kind", "is": "server", "agent": "", "priority": "High", "category": "Hardware"}]})
    x.run()

    def make(kind, ref, **more):
        d = x.draft(kind, str(ref), now)
        return x.create("Ada Example", dict({k: d[k] for k in ("kind", "ref", "mark", "subject", "text", "agent", "priority", "category", "email", "attach")}, **more), now)
    cases = store.all("SELECT id, end FROM cases WHERE planned = 0 AND site = 0 ORDER BY end IS NOT NULL, start DESC LIMIT 4")
    done = [make("case", c["id"]) for c in cases[:3]]
    make("device", store.one("SELECT id FROM device WHERE name = 'UPS server room'")["id"], subject="Replace the battery of the UPS", priority="Low")
    x.note("Ada Example", done[0], "The provider was called. A technician is on the way.", now)
    x.note("Bob", done[1], "Looked at the cable, it was loose.", now)
    z.change(1002, status="Closed", statusType="Closed", closedTime=time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime()))
    x.run()
    if x.state()["error"]:
        raise SystemExit("Zoho Desk: " + x.state()["error"])
    return z


class Anywhere:
    """The redirect addresses of the OAuth client: NetMedic on this computer, whatever its port is."""
    def __contains__(self, address):
        return re.match(r"^http://(127\.0\.0\.1|localhost):\d+/api/connections/glpi/callback$", str(address)) is not None


def glpi(links, now):
    """The assets of the same company: most of them clearly belong to a device, some do not. Reading them needs a token; the OAuth client is ready for somebody who presses Connect to GLPI."""
    g = sim_glpi.Glpi(version="11.0.2")
    g.redirects = Anywhere()
    dana, sam, kim = g.user("dreed", "Dana", "Reed"), g.user("sfox", "Sam", "Fox"), g.user("klane", "Kim", "Lane")
    pc = dict(group="Sales", maker="Example Computers", os="Windows 11 Pro", version="23H2", cpus=["Example CPU i5-12500T"], memory=[8192, 8192], disks=[("C:", 487424)], entity="Example Company > North")
    g.asset("Computer", "PC-FRONT-1 (Dana Reed)", user=dana, model="Micro 7010", type="Mini PC", serial="EXC7010A", tag="A-0110", location="Main office > Front office", nics=[("Ethernet", "00:00:5e:00:53:03", ["192.0.2.61"]), ("Wifi", "Wi-Fi", "00:00:5e:00:53:13", []), ("ExampleVPN Virtual Adapter", "00:00:5e:00:53:fe", ["198.51.100.7"])], contact="dreed", **pc)
    g.asset("Computer", "PC-FRONT-2 (Sam Fox)", user=sam, model="Micro 7010", type="Mini PC", serial="EXC7010B", tag="A-0111", location="Main office > 1st floor", nics=[("Ethernet", "00:00:5e:00:53:04", ["192.0.2.62"])], **dict(pc, group="Marketing"))
    g.asset("Computer", "NB-SALES-04 (Kim Lane)", user=kim, model="Latitude 5440", type="Laptop", serial="EXL5440C", tag="A-0204", location="Main office", nics=[("Wifi", "Wi-Fi", "00:00:5e:00:53:88", ["192.0.2.88"])], **pc)
    g.asset("Computer", "NB-SALES-05", model="Latitude 5440", type="Laptop", serial="EXL5440D", tag="A-0205", location="Main office", nics=[("Wifi", "Wi-Fi", "00:00:5e:00:53:89", [])], seen="2026-09-03 07:40:00", **pc)
    g.asset("Computer", "srv-files-1.example.com", group="IT", maker="Example Computers", model="PowerRack 750", type="Rack Mount Chassis", location="Main office > Server room", os="Windows Server 2022 Standard", cpus=["Example Xeon 4314"] * 2, memory=[32768] * 4, disks=[("C:", 204800), ("D:", 7864320)], nics=[("LAN 1", "00:00:5e:00:53:02", ["192.0.2.21"])])
    g.asset("Printer", "PRN-WAREHOUSE", group="Shipping", maker="Example Print", model="LabelPro 400", serial="EXP400D", location="Warehouse", nics=[("Management", "", ["192.0.2.31"])])
    g.asset("Phone", "TEL-101", user=kim, group="Administration", maker="Example Voice", model="V45", serial="EXV45F", location="Main office > Reception", nics=[("LAN", "00:00:5e:00:53:07", ["192.0.2.71"])])
    g.asset("NetworkEquipment", "SW-WAREHOUSE", group="IT", maker="Example Networks", model="ES-8", serial="EXS8G", type="Switch", location="Warehouse")
    day = lambda n: time.strftime("%Y-%m-%d", time.localtime(now + n * D))          # noqa: E731
    for (kind, name), got in {("Computer", "PC-FRONT-1 (Dana Reed)"): (day(-1070), day(-1070), 36, "Example Supplies"), ("Computer", "PC-FRONT-2 (Sam Fox)"): (day(-1500), day(-1500), 36, "Example Supplies"), ("Phone", "TEL-101"): (day(-2400), None, -1, ""),
                              ("Printer", "PRN-WAREHOUSE"): (day(-2300), day(-2300), 24, "Example Print")}.items():
        g.bought(kind, next(i for i, x in g.tables[kind].items() if x["name"] == name), *got)
    x = links.services["glpi"]
    x.save({"on": True, "url": "http://localhost:%d" % g.port, "user_token": sim_glpi.TOKEN, "net_on": True})          # another name than that of NetMedic, so that for a browser it is another website
    x.run()
    if x.state()["error"]:
        raise SystemExit("GLPI: " + x.state()["error"])
    return g


def main():
    now, end = time.time(), time.time() + float(sys.argv[2] if len(sys.argv) > 2 else 3600)
    os.environ["NETMEDIC_DATA"] = FOLDER
    monitor = monitoring.Monitor(FOLDER)
    links = connections.installed(monitor, FOLDER)
    switch, ups, _ = snmp_devices(links, now)
    old_traps(links, now, {d["name"]: d["id"] for d in monitor.store.all("SELECT id, name FROM device")})
    old_traffic(links, now)
    old_logs(links, now, {d["name"]: d["id"] for d in monitor.store.all("SELECT id, name FROM device")})
    z = zabbix(links, now)
    netbox(links, now)
    d = zoho(links, now)
    g = glpi(links, now)
    links.stop()
    monitor.store.close()
    print("%s=%s\nready" % (desk.SERVER, d.url), flush=True)
    path = os.path.join(FOLDER, "sim-commands")
    while time.time() < end:
        time.sleep(0.3)
        if not os.path.exists(path):
            continue
        with open(path) as f:
            lines = [x.split() for x in f.read().split("\n") if x.strip()]
        os.unlink(path)
        for words in lines:
            if words[0] == "plug":
                switch.plug(int(words[1]), words[2] == "1")
            elif words[0] == "errors":
                switch.rows[int(words[1])]["in_errors"] += int(words[2])
            elif words[0] in ("battery", "power"):
                ups.output, ups.charge, ups.minutes = (3, 64, 17) if words[0] == "battery" else (2, 100, 42)
            elif words[0] == "wait":                       # Zoho Desk asks to wait this long, or not any more
                d.wait = int(words[1]) or None
            elif words[0] == "glpi":                       # the access of an hour is over
                g.expire()
            elif words[0] == "asset":                      # GLPI has a new one: the kind, the name, the serial number, and the addresses at its port
                g.asset(words[1], words[2], maker="Example Networks", serial=words[3], location="Warehouse", type={"NetworkEquipment": "Switch", "Computer": "Laptop"}.get(words[1], ""), nics=[("LAN", words[5], [words[4]])] if len(words) > 5 else [])
            elif words[0] == "over":                       # every problem in Zabbix is over
                for k in [k for k, e in z.events.items() if e.get("r_eventid") == "0"]:
                    z.recover(k)
            elif words[0] == "trap":
                switch.agent.trap(links.traps.set["port"], "1.3.6.1.6.3.1.1.5.3", [(sim.IF + "1.10103", "i", 10103)])


if __name__ == "__main__":
    main()
