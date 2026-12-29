#!/usr/bin/env python3
"""Adds two simulated Proxmox VE clusters and a simulated backup server to the made-up data of seed_history.py, for looking at the pages.
One node has failed a while ago: High Availability has started one of its guests again, the others are still off. Used by   node tests/browser.mjs --virtual

    python3 tests/seed_virtual.py FOLDER [SECONDS]

It stays running, because NetMedic really talks to what is simulated here."""
import os
import random
import sys
import time
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netmedic import depends, devices, settings, web  # noqa: E402
from sim_virtual import GB, SECRET, USER, Backup, Cluster  # noqa: E402

FOLDER, DAY = sys.argv[1], 86400
ROLES = ("web", "mail", "files", "books", "wiki", "print", "phones", "backup-proxy", "directory", "tickets", "monitoring", "archive")


def clusters():
    """What there is: a cluster of five nodes with Ceph, one of three nodes for trying things out, and a server for the backups."""
    rnd = random.Random(12)
    main, lab, save = Cluster("main", nodes=5, ends=2, osds=15), Cluster("lab", nodes=3, version="8.4.1"), Backup()
    main.storage("ceph-vm", "", 1900, 4600, "rbd", "images,rootdir", 1)
    main.storage("backup", "", 700, 1000, "pbs", "backup", 1)
    lab.storage("local-lvm", "node1", 88, 100, "lvmthin")
    for i in range(36):
        kind = "lxc" if i % 4 == 3 else "qemu"
        g = main.guest(100 + i, "%s-%d" % (ROLES[i % len(ROLES)], 1 + i // len(ROLES)), "node%d" % (1 + i % 5), kind, cpu=rnd.uniform(.01, .4), tags="production;web" if i % 12 == 0 else "production", vlan=(20, 30, 40)[i % 3])
        g["mem"] = int(g["maxmem"] * rnd.uniform(.1, .9))
    main.guests[107]["status"] = "stopped"
    main.guests[107]["onboot"] = 0
    for i in (100, 101, 104, 105):
        main.ha(i)
    for i in range(8):
        lab.guest(100 + i, "test-%d" % (i + 1), "node%d" % (1 + i % 3), "lxc" if i % 2 else "qemu", tags="test")
    lab.nodes["node1"].update(cpu=.93, wait=.31)
    main.osd[3].update(used=83.0)
    save.store("main", 720, 1000)
    save.store("offsite", 300, 1000)
    for i in range(30):
        for n in range(3):
            save.snap("main", "ct" if i % 4 == 3 else "vm", 100 + i, (n * DAY + 9 * 3600) if i != 5 else (n + 4) * DAY, size=(20 + i) * GB, ok=None if i == 9 else i != 8, text=main.guests[100 + i]["name"], checked=2 * DAY)
    save.snap("offsite", "vm", 180, 40 * DAY, text="old-shop")
    save.task("backup", "main:vm/106", ago=8 * 3600, status="job failed: connection lost")
    save.task("garbage_collection", "main", ago=3600, status=None)
    main.task("vzdump", 106, ago=8 * 3600, status="backup of VM 106 failed: connection lost")
    main.task("qmigrate", 110, ago=5 * 3600, node="node1")
    return main, lab, save


def main():
    os.environ["NETMEDIC_DATA"] = FOLDER
    real, end = time.time, time.time() + float(sys.argv[2] if len(sys.argv) > 2 else 3600)
    clock = [real() - 23 * 60 - 5]
    with mock.patch("time.time", lambda: clock[0]):
        settings.save(os.path.join(FOLDER, "settings.json"), {"monitor": True, "monitor_parts": []})
        one, lab, save = clusters()
        app = web.App("local-test-only", FOLDER)
        m, v = app.monitor, app.links.virtual
        m.side = mock.Mock(submit=lambda f, *a: f(*a))
        app.links.submit = lambda f, *a: f(*a)
        for name, address in (("Virtualization host 1", "192.0.2.11"), ("Books", "192.0.2.103")):
            devices.save(m.store, {"name": name, "category": "server", "address": address, "location": "Server room", "department": "IT"}, now=clock[0])
        made = [v.add("pve", {"label": "Main cluster", "on": True, "urls": one.urls, "user": USER, "secret": SECRET, "place": "Server room"}),
                v.add("pve", {"label": "Lab", "on": True, "urls": lab.urls, "user": USER, "secret": SECRET, "place": "Warehouse"}), v.add("pbs", {"label": "Backup server", "on": True, "urls": save.urls, "user": save.user, "secret": SECRET})]

        def go(minutes):
            for _ in range(minutes):
                for x in made:
                    x.run()
                v.watch.tick(settings.current(), clock[0])
                app.depends.graph, app.depends.due = depends.build(app, clock[0]), 9e18
                with mock.patch.object(m, "_test"):
                    m.sync(settings.current(), clock[0])
                for _ in range(6):
                    clock[0] += 10
                    v.watch.tick(settings.current(), clock[0])
                    with m.lock:
                        m.mind.next = 0
                        m.mind.tick(settings.current(), clock[0])
        go(3)
        for x in made:
            if x.state()["error"]:
                raise SystemExit("%s: %s" % (x.name, x.state()["error"]))
        now, rnd = clock[0], random.Random(5)
        series = v.db.all("SELECT s.part, s.metric, p.total / p.n AS value FROM series s JOIN point p ON p.series = s.id WHERE p.span = 86400 GROUP BY s.id")
        for day in range(100, 0, -1):
            v.db.measure({(r["part"], r["metric"]): max(0, r["value"] * ((1 - day * .004) if r["metric"] in ("used", "disk") else rnd.uniform(.7, 1.2))) for r in series}, now - day * DAY)
        for hour in range(160, 0, -1):
            v.db.measure({(r["part"], r["metric"]): max(0, r["value"] * rnd.uniform(.8, 1.15)) for r in series if r["metric"] in ("cpu", "memory", "used")}, now - hour * 3600)
        one.fail("node5")
        one.health, one.checks, one.states = "HEALTH_WARN", {"OSD_DOWN": {"severity": "HEALTH_WARN", "summary": {"message": "3 osds down"}, "muted": False}}, {"active+clean": 100, "active+undersized+degraded": 28}
        for o in one.osd.values():
            if o["host"] == "node5":
                o["up"] = False
        go(4)
        one.move(104, "node1")
        go(16)
        app.links.stop()
        app.look.close()
        m.store.close()
    print("ready", flush=True)
    while time.time() < end:
        time.sleep(1)


if __name__ == "__main__":
    main()
