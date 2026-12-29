#!/usr/bin/env python3
"""Adds an outage to the made-up data of seed_history.py: a switch that nobody watches takes phones and an access point with it.
It is made by the same code as in real use, with a clock and answers of its own. Used by   node tests/browser.mjs --outage

    python3 tests/seed_outage.py FOLDER"""
import os
import sys
import time
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from netmedic import depends, devices, outagebook, outages, permissions, settings, topology, web  # noqa: E402

FOLDER = sys.argv[1]
ADA = permissions.person("Ada", "administrator")
NEW = [("Access switch 2nd floor", "switch", 130, False), ("Access point hallway", "access_point", 131, True)] + [("Phone %d" % n, "phone", n - 60, n < 206) for n in range(201, 209)]


def main():
    os.environ["NETMEDIC_DATA"] = FOLDER
    real, clock, down = time.time, [time.time() - 4 * 3600], set()
    file = os.path.join(FOLDER, "settings.json")
    with mock.patch("time.time", lambda: clock[0]), mock.patch.object(outages.devices, "look", lambda d, n=None, pings=3: (d["name"] not in down, "", None, d["address"])):
        app = web.App("local-test-only", FOLDER)
        m, ids = app.monitor, {}
        settings.save(file, {"monitor": True, "monitor_parts": ["devices"]})
        core = m.store.one("SELECT id FROM device WHERE name = 'Server room switch'")["id"]
        m.store.write(("UPDATE device SET important = 0", ()))
        for name, category, n, important in NEW:
            ids[name] = devices.save(m.store, {"name": name, "category": category, "address": "192.0.2.%d" % n, "location": "2nd floor", "department": "Sales", "important": important, "tell": important}, now=clock[0])
        key = lambda n: "device:%d" % n
        switch = ids["Access switch 2nd floor"]
        topology.connect(app, ADA, {"a": "here", "b": key(core), "label": ""}, clock[0])
        for a, b in [(core, switch)] + [(switch, i) for i in ids.values() if i != switch]:
            topology.connect(app, ADA, {"a": key(a), "b": key(b), "label": ""}, clock[0])
        app.look.shelf.clear()
        app.depends.renew(clock[0])
        app.trail.devices(clock[0])
        m.side = mock.Mock(submit=lambda f, *a: f(*a))
        with mock.patch.object(m, "_test"):
            m.sync(settings.current(), clock[0])
        parts = [t for t in m.targets.values() if t.kind == "device"]

        def run(minutes):
            for _ in range(int(minutes)):
                for t in parts:
                    bad = t.name in down
                    m.finished(t, {"ok": not bad, "ms": None if bad else 2.0, "loss": 100.0 if bad else 0.0, "jitter": None if bad else 0.2, "words": "no answer" if bad else "it answers", "ip": None, "skip": False}, clock[0], clock[0])
                for _ in range(6):
                    clock[0] += 10
                    with m.lock:
                        m.mind.next = 0
                        m.mind.tick(settings.current(), clock[0])
        run(6)
        app.trail.add(clock[0], "firmware", "Firmware", "15.2(4)", "15.2(7)", "snmp", switch, severity="attention")
        run(12)
        down.update(n for n, _, _, _ in NEW)
        run(22)
        first = m.store.one("SELECT max(id) AS n FROM cases WHERE site = 0")["n"]
        outagebook.act(app, first, ADA, {"assign": permissions.MAIN}, clock[0])
        down.clear()
        run(110)
        outagebook.act(app, first, ADA, {"resolution": "The power supply was loose."}, clock[0])
        app.trail.add(clock[0], "vlan", "VLAN of port Gi1/0/24", 10, 20, "snmp", core, severity="attention")
        app.trail.add(clock[0], "place", "Location", "Hall", "2nd floor", "person", switch, who="Ada")
        run(10)
        down.update(n for n, _, _, _ in NEW)
        run((real() - clock[0]) / 60)                      # nothing has an address that exists: when NetMedic is started after this, they stay silent
        app.links.stop()
        app.look.close()
        m.store.close()
    print("ready", flush=True)


if __name__ == "__main__":
    main()
