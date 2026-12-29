#!/usr/bin/env python3
"""How fast is NetMedic with a large installation?   python3 tests/measure.py [--devices 500] [--watched 50] [--days 30] [--sites 5] [--switches 18] [--virtual] [--plans] [--json FILE]

It makes a data folder with made-up history in a temporary place, starts NetMedic with it, asks for every page several times and
prints the milliseconds. Nothing is tested in the network: every address is from the ranges reserved for documentation, and the
loop of the monitoring does not run. --plans lists the queries that read a whole large table.
--virtual adds 3 simulated clusters with 20 nodes, 500 guests and 150 disks of Ceph, and 2 backup servers with 5 datastores.
"""
import argparse
import http.client
import json
import os
import random
import re
import statistics
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
PASSWORD = "a password for measuring"
KINDS = ["switch", "server", "workstation", "printer", "access_point", "phone", "ups", "other"]


def fill(folder, devices, watched, days, places, cases):
    """The files as a long use would have made them. The same numbers come out each time."""
    os.environ["NETMEDIC_DATA"] = folder
    from netmedic import settings, store
    settings.save(os.path.join(folder, "settings.json"), {"monitor": True, "monitor_days": max(7, days), "monitor_max_mb": 5000, "site_name": "Main office"})
    db, rnd, now, H = store.Store(folder), random.Random(7), time.time(), 3600.0
    start, c = now - days * 86400, db.db
    c.execute("PRAGMA synchronous = OFF")                  # only while it is filled
    c.execute("BEGIN")
    c.executemany("INSERT INTO device (id, name, text, category, address, mac, ip, location, department, important, state, source, created, first, last, checked) VALUES (?, ?, '', ?, ?, ?, ?, ?, ?, ?, 'known', 'manual', ?, ?, ?, ?)",
                  ((n + 1, "Device %05d" % n, KINDS[n % len(KINDS)], address(n), "02:00:%02x:%02x:%02x:%02x" % (n >> 24, n >> 16 & 255, n >> 8 & 255, n & 255), address(n), "Room %d" % (n // 25), "Department %d" % (n % 9), int(n < watched), start, start, now - rnd.randrange(300), now - 60) for n in range(devices)))
    targets = [("gateway", "Router", "gateway"), ("internet", "Internet", "internet"), ("dns", "Name lookup (DNS)", "dns")] + [("device:%d" % (n + 1), "Device %05d" % n, "device") for n in range(watched)]
    c.executemany("INSERT INTO target (id, key, name, kind, icon, created) VALUES (?, ?, ?, ?, 'other', ?)", ((n + 1, k, name, kind, start) for n, (k, name, kind) in enumerate(targets)))
    ids = range(1, len(targets) + 1)
    first = int(start // store.SLOT + 1) * store.SLOT
    c.executemany("INSERT INTO slot VALUES (?, ?, 15, 0, 15, ?, 1, 40, 15, 0, 15, 9)", ((i, at, 15 * rnd.uniform(1, 30)) for i in ids for at in range(first, int(now), store.SLOT)))
    c.executemany("INSERT INTO sample VALUES (?, ?, 1, ?, 0, 0.5)", ((i, now - n * 60 - i % 60, rnd.uniform(1, 30)) for i in ids for n in range(2879, -1, -1)))
    c.executemany("INSERT INTO span (target, planned, start, end) VALUES (?, 0, ?, ?)", ((i, start + d * 86400, start + (d + 1) * 86400 - (600 if d < days - 1 else 0)) for i in ids for d in range(days)))
    for n in range(cases):
        i, at = rnd.choice(ids), rnd.uniform(start, now - 2 * H)
        end, (key, name, kind) = at + rnd.uniform(120, 7000), targets[i - 1]
        cid = c.execute("INSERT INTO cases (root, name, part, start, end) VALUES (?, ?, ?, ?, ?)", (key, name, kind, at, end)).lastrowid
        c.execute("INSERT INTO incident (target, kind, start, end, seen, detail, cid, alerted, recovered, noticed, cleared) VALUES (?, 'down', ?, ?, ?, 'no answer', ?, ?, ?, ?, ?)", (i, at, end, end, cid, at, end, at, end))
        c.execute("INSERT INTO notice (time, last, kind, severity, title, body, device, link, tag) VALUES (?, ?, 'outage', 'problem', ?, 'It does not answer.', ?, ?, ?)", (at, at, name + " does not answer", i, "#/incidents/%d" % cid, "outage:%d" % cid))
        c.execute("INSERT INTO outage (cid, detected, updated, suspect, root_name, root_kind, confirmed, confidence, severity, total, places, departments, kinds) VALUES (?, ?, ?, ?, ?, 'device', 1, 90, 'high', 3, ?, 'Department 1', 'phone')", (cid, at + 120, end, key, name, "Room %d" % (n % 200)))
        if n % 5 == 0:
            c.execute("INSERT INTO warning (key, kind, severity, basis, title, text, first, last, ended) VALUES (?, 'trend', 'attention', 'trend', 'Slower than usual', 'x', ?, ?, ?)", ("w%d" % n, at, end, end if n % 50 else None))
    c.executemany("INSERT INTO trail (time, kind, basis, source, device, name, part, before, after, location) VALUES (?, 'ip', 'observed', 'snmp', ?, ?, 'IP address', 'a', 'b', ?)", ((rnd.uniform(start, now), n % devices + 1, "Device %05d" % (n % devices), "Room %d" % (n % devices // 25)) for n in range(devices * 10)))
    c.execute("COMMIT")
    c.execute("PRAGMA synchronous = FULL")
    from netmedic import daybook, localtime, monitoring, sites
    began = time.perf_counter()
    daybook.make_due(db, now)
    took = {"The days of the calendar, once": (time.perf_counter() - began) * 1000}
    db.close()
    m = monitoring.Monitor(folder)
    for n in range(places):
        m.sites.add({"name": "Location %02d" % n, "text": "", "department": ""}, start)
        old = [{"date": localtime.parts(now - back * 86400).strftime("%Y-%m-%d"), "status": "healthy", "watched": 86400, "down": 0, "outages": 0, "slow": 0, "warnings": 0, "uptime": 100.0, "parts": []} for back in range(min(days, 40), -1, -1)]
        report = {"format": 1, "version": "1.7.1", "time": now, "watching": True, "status": "healthy", "headline": "Everything that is watched works", "text": "", "parts": [{"key": k, "name": k, "part": k, "status": "healthy", "since": None, "day": 100.0, "week": 100.0, "ms": 9, "loss": 0} for k in ("gateway", "internet", "dns")], "devices": {"online": 9, "offline": 0, "resting": 0, "unknown": 0}, "warnings": [], "incidents": [], "days": old}
        site = m.store.one("SELECT * FROM site ORDER BY id DESC LIMIT 1")
        m.sites._keep(site, sites.clean_report(report, now), int(now), settings.current(), now)
    m.store.close()
    return took


def cables(folder, devices, switches, now):
    """Switches that are read with SNMP, with 24 ports each: at each port one device, and a day of traffic. This is what the map and the port pages are made of."""
    from netmedic import connections, monitoring, ports
    m = monitoring.Monitor(folder)
    links = connections.installed(m, folder)
    links.ports.save({"on": True, "every": 300, "timeout": 1, "tries": 1})
    born, others, nic = {r["id"]: r["created"] for r in m.store.all("SELECT id, created FROM device")}, [n for n in range(devices) if KINDS[n % len(KINDS)] != "switch"], 0
    c = links.db.db
    c.execute("PRAGMA synchronous = OFF")
    c.execute("BEGIN")
    last = int(now // ports.SLOT) * ports.SLOT
    for s in range(switches):
        key = s * len(KINDS) + 1
        if key > devices:
            break
        c.execute("INSERT INTO agent (device, born, setup, tried, worked, kind, up, state) VALUES (?, ?, ?, ?, ?, 'switch', 8640000, ?)", (key, born[key], json.dumps({"on": True}), now, now, json.dumps({"hardware": {"maker": "Example Networks", "model": "EX-24", "serial": "SN-%05d" % key}, "sensors": []})))
        for p in range(24):
            nic, at = nic + 1, s * 24 + p
            other = others[at] if at < len(others) else None
            up = other is not None
            state = {"port": True, "oper": 1 if up else 2, "admin": 1, "look": "connected" if up else "empty", "speed": 1e9, "words": [], "in": 4e6 * (p + 1), "out": 2e6 * (p + 1)}
            if up:
                state.update(macs=["02:00:%02x:%02x:%02x:%02x" % (other >> 24, other >> 16 & 255, other >> 8 & 255, other & 255)], behind=1)
            c.execute("INSERT INTO nic (id, device, name, ifindex, state, seen) VALUES (?, ?, ?, ?, ?, ?)", (nic, key, "Gi1/0/%d" % (p + 1), p + 1, json.dumps(state), now))
            if up:
                c.executemany("INSERT INTO traffic_slot VALUES (?, ?, 900, ?, ?, ?, ?, 0, 0, 1e9, 0)", ((nic, last - b * ports.SLOT, 4.5e8 * (p + 1), 2.2e8 * (p + 1), 9e6 * (p + 1), 5e6 * (p + 1)) for b in range(1, 97)))
    c.execute("COMMIT")
    links.stop()
    m.store.close()


def address(n):
    return "198.%d.%d.%d" % (18 + n // 65000, n // 250 % 256, n % 250 + 1)          # the range for measurements, RFC 2544


class Queries:
    """Every statement that runs, and how long the ones of a request take together."""

    def __init__(self, store):
        self.store, self.seen, self.count, self.spent = store, {}, 0, 0.0
        plain = store.all

        def counted(sql, *values):
            began = time.perf_counter()
            rows = plain(sql, *values)
            took = time.perf_counter() - began
            self.count, self.spent = self.count + 1, self.spent + took
            n, total, _ = self.seen.get(sql, (0, 0.0, None))
            self.seen[sql] = (n + 1, total + took, values)
            return rows
        store.all = counted

    def plans(self):
        """[(ms, times, table, sql)] of the queries that read a whole table which grows with the use."""
        out = []
        for sql, (n, total, values) in self.seen.items():
            if sql.startswith("PRAGMA"):
                continue
            for r in self.store.db.execute("EXPLAIN QUERY PLAN " + sql, values):
                m = re.match(r"SCAN (?:TABLE )?(\w+)", r["detail"])
                if m and "USING" not in r["detail"]:
                    out.append((total * 1000 / n, n, r["detail"], re.sub(r"\s+", " ", sql)[:180]))
        return sorted(out, reverse=True)


def machines(app, now, days):
    """Clusters as large as NetMedic is made for. They are simulated in this same process, so reading them takes longer here than with real ones."""
    from sim_virtual import GB, SECRET, USER, Backup, Cluster
    rnd, out, v = random.Random(3), {}, app.links.virtual
    app.links.submit = lambda f, *a: f(*a)
    sims = [Cluster("production", nodes=12, osds=100), Cluster("second", nodes=5, osds=50), Cluster("lab", nodes=3)]
    for sim, guests in zip(sims, (330, 120, 50)):
        sim.storage("shared", "", 60 * 1024, 100 * 1024, "rbd", "images,rootdir", 1)
        for i in range(guests):
            g = sim.guest(100 + i, "%s-%03d" % (sim.name, i), "node%d" % (1 + i % len(sim.nodes)), "lxc" if i % 4 == 3 else "qemu", tags="production" if i % 3 else "test", cpu=rnd.uniform(0, .6))
            g["mem"] = int(g["maxmem"] * rnd.uniform(.1, .95))
            if i % 3 == 0:
                sim.ha(100 + i)
        for i in range(200):
            sim.task("vzdump", 100 + i % guests, ago=60.0 * i + 30, status="OK" if i % 20 else "it was interrupted")
    saves = [Backup(), Backup()]
    for save, stores in zip(saves, (("main", "archive", "lab"), ("offsite", "tapes"))):
        for name in stores:
            save.store(name, 7000, 10000)
    for sim, save, store in ((sims[0], saves[0], "main"), (sims[1], saves[0], "archive"), (sims[2], saves[0], "lab"), (sims[0], saves[1], "offsite")):
        for vmid, g in sim.guests.items():
            for n in range(7):
                save.snap(store, "ct" if g["kind"] == "lxc" else "vm", vmid, n * 86400 + 7200, size=30 * GB, text=g["name"])
    made = [v.add("pve", {"label": x.name, "on": True, "urls": x.urls, "user": USER, "secret": SECRET}) for x in sims] + [v.add("pbs", {"label": "Backup %d" % n, "on": True, "urls": x.urls, "user": x.user, "secret": SECRET}) for n, x in enumerate(saves)]
    for words in ("first", "every further"):
        for x in made:
            began = time.perf_counter()
            x.run()
            out["Read %s, %s time" % (x.set["label"], words)] = (time.perf_counter() - began) * 1000
            if x.state()["error"]:
                raise SystemExit("%s: %s" % (x.name, x.state()["error"]))
    for name, what in (("Clusters: what is watched", lambda: v.watch.gather(now)), ("Clusters: early warnings", lambda: v.watch.found(app_settings(), now)), ("Clusters: dependencies", lambda: app.depends.renew(time.time()))):
        began = time.perf_counter()
        what()
        out[name] = (time.perf_counter() - began) * 1000
    c = v.db.db
    c.execute("BEGIN")
    rows = [(r["id"], rnd.uniform(5, 80)) for r in v.db.all("SELECT id FROM series")]
    for span, many in ((3600, 14 * 24), (86400, days)):
        first = int(now // span) - many
        c.executemany("INSERT OR IGNORE INTO point VALUES (?, ?, ?, 12, ?, ?)", ((i, span, (first + n) * span, 12 * (at + n * .01), at + 5) for i, at in rows for n in range(many)))
    c.execute("COMMIT")
    out["Clusters: database (MB)"] = v.db.size() / float(1 << 20)
    print("Clusters: %s" % ", ".join("%d %s" % (len(v.db.parts(k)), k) for k in ("cluster", "node", "guest", "osd", "ds", "bgroup")), flush=True)
    for k in out:
        print("%-34s %9.1f" % (k, out[k]))
    first = lambda kind: next(p["id"] for p in v.db.parts(kind))          # noqa: E731
    pages = [("Virtualization: " + n, "/api/virtual" + p) for n, p in (("overview", ""), ("clusters", "/clusters"), ("a cluster", "/clusters/%d" % first("cluster")), ("nodes", "/nodes"), ("a node", "/nodes/%d" % first("node")), ("guests", "/guests"), ("guests, search", "/guests?q=250&sort=-cpu"), ("a guest", "/guests/%d" % first("guest")),
                                                                    ("High Availability", "/ha"), ("storage", "/storage"), ("Ceph", "/ceph"), ("backups", "/backups"), ("protection", "/protection"), ("tasks", "/tasks"), ("capacity, 90 days", "/capacity?range=90d"), ("alerts", "/alerts"))]
    return out, pages, sims + saves


def app_settings():
    from netmedic import settings
    return settings.current()


def memory():
    with open("/proc/self/status") as f:
        return int(re.search(r"VmRSS:\s+(\d+)", f.read()).group(1)) / 1024.0


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    for name, value in (("devices", 500), ("watched", 50), ("days", 30), ("sites", 5), ("cases", 400), ("times", 5)):
        p.add_argument("--" + name, type=int, default=value)
    p.add_argument("--switches", type=int, help="how many are read with SNMP; without this, enough for every device to have a port")
    p.add_argument("--virtual", action="store_true")
    p.add_argument("--plans", action="store_true")
    p.add_argument("--json")
    a = p.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        measure(a, folder)


def measure(a, folder):
    out, began = {}, time.perf_counter()
    out.update(fill(folder, a.devices, a.watched, a.days, a.sites, a.cases))
    switches = (a.devices * 7 // 8 + 23) // 24 if a.switches is None else a.switches
    if switches:
        cables(folder, a.devices, switches, time.time())
    from netmedic import boardplans, reporting, settings, web, widgets
    size = os.path.getsize(os.path.join(folder, "monitor.db")) / float(1 << 20)
    print("%d devices, %d of them watched, %d switches with %d ports, %d days, %d locations: %.0f MB, made in %.0f s" % (a.devices, a.watched, switches, switches * 24, a.days, a.sites, size, time.perf_counter() - began), flush=True)
    began = time.perf_counter()
    app = web.App(PASSWORD, folder)
    out["Start of the program"] = (time.perf_counter() - began) * 1000
    m, now, s = app.monitor, time.time(), settings.current()
    m.start = lambda *_: None
    began = time.perf_counter()
    with m.lock:
        m.sync(s, now)
    out["Begin to watch"] = (time.perf_counter() - began) * 1000
    for t in m.targets.values():                           # as if each had just been tested
        t.last, t.time, t.worked, t.begun = {"ok": True, "words": "answers", "ms": 3.0, "loss": 0.0, "jitter": 0.1, "ip": None, "skip": False}, now, True, now
    queries = Queries(m.store)
    for name, what in (("One result is stored", lambda n: m.store.add(4 + n % max(1, a.watched), time.time(), True, 3.0, 0.0, 0.1)), ("Look what is to be watched", lambda n: m.sync(s, time.time())), ("Early warnings, one round", lambda n: m.early._history(s, time.time()) if hasattr(m.early, "_history") else None)):
        times = []
        for n in range(a.times if name != "One result is stored" else 40):
            began = time.perf_counter()
            what(n)
            times.append((time.perf_counter() - began) * 1000)
        out[name] = statistics.median(times)
    more, clusters, sims = machines(app, now, max(a.days, 90)) if a.virtual else ({}, [], [])
    out.update(more)
    from netmedic import daybook
    began = time.perf_counter()
    daybook.make_due(m.store, now)
    m.store.clean_up(now, s["monitor_days"], s["monitor_max_mb"], s["report_months"])
    out["Tidying up, once an hour"] = (time.perf_counter() - began) * 1000

    for name, what in (("What depends on what is read", lambda: app.depends.renew(time.time())), ("Changes of all devices", lambda: app.trail.devices(time.time())), ("The same again", lambda: app.trail.devices(time.time()))):
        began = time.perf_counter()
        what()
        out[name] = (time.perf_counter() - began) * 1000
    # Everything that is watched fails at the same moment: how long does one look at it take, while the monitoring waits?
    m.side, worst = type("Side", (), {"submit": lambda self, f, *a: None})(), []
    bad = {"ok": False, "words": "no answer", "ms": None, "loss": None, "jitter": None, "ip": None, "skip": False, "rest": False}
    for k in range(6):
        for t in [t for t in m.targets.values() if t.kind == "device"]:
            m.finished(t, bad, now + 60 * k)
        with m.lock:
            began = time.perf_counter()
            m.mind.next, m.mind.looked = 0, {}
            m.mind.tick(s, now + 60 * k + 10)
            worst.append((time.perf_counter() - began) * 1000)
    out["All of them fail: one look"] = max(worst)
    print("All fail: %d interruptions in %d incidents; a look took %s ms" % (m.store.one("SELECT count(*) AS n FROM incident WHERE end IS NULL")["n"], m.store.one("SELECT count(*) AS n FROM cases WHERE end IS NULL")["n"], ", ".join("%.0f" % x for x in worst)))

    handler = type("Handler", (web.Handler,), {"app": app, "log_message": lambda *_: None})
    server = web.Server(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
    con = http.client.HTTPConnection("127.0.0.1", server.server_address[1])
    con.request("POST", "/api/login", json.dumps({"password": PASSWORD}), {"Content-Type": "application/json", "X-Netmedic": "1"})
    r = con.getresponse()
    r.read()
    cookie = r.getheader("Set-Cookie").split(";")[0]
    month = time.strftime("%Y-%m")
    pages = [("Home: state", "/api/status"), ("Session", "/api/session"), ("Bell", "/api/notices/count"), ("Notifications", "/api/notices"), ("Monitoring, 24 hours", "/api/monitor?period=24h"), ("Monitoring, 30 days", "/api/monitor?period=30d"), ("Graph, 24 hours", "/api/monitor/series?target=gateway&period=24h"), ("Graph, 30 days", "/api/monitor/series?target=gateway&period=30d"),
             ("Incidents", "/api/incidents"), ("Calendar", "/api/calendar?month=" + month), ("Devices", "/api/devices"), ("One device", "/api/devices/1"), ("All about one device", "/api/about/1"), ("Locations", "/api/sites"), ("Early warnings", "/api/warnings"), ("System health", "/api/system"), ("Settings", "/api/settings")]
    print("%-34s %9s %9s %8s %8s %8s" % ("", "median ms", "worst ms", "queries", "SQL ms", "KB"))
    pages += [("Devices, first page", "/api/devices?page=0"), ("Notification center", "/api/notices/matters"), ("Page of a device", "/api/device/1"), ("Performance of a device, 7 days", "/api/device/1/performance?period=7d"), ("Network map", "/api/map"), ("Search: a name", "/api/search?q=Device+000"),
              ("Search: an address", "/api/search?q=198.18.1.7"), ("Dashboards, the list", "/api/boards"), ("Ports of a switch", "/api/ports/1"), ("Status page, public", "/api/public/status")]
    pages += [("Outages", "/api/outages?view=all"), ("Outages: search", "/api/outages?view=all&q=device+00007"), ("Changes, history", "/api/trail"), ("Changes, search", "/api/trail?q=device+00007"), ("Dependencies", "/api/dependencies"), ("Dependencies of a switch", "/api/dependencies/device%3A1"), ("Health of the connections", "/api/connections/health")]
    pages += [("Report: " + k["label"], "/api/reports/%s" % k["id"]) for k in reporting.kinds().values() if k["id"] != "tickets" and (a.virtual or not k["id"].startswith("virt-"))]
    pages += clusters
    dashboards = {p["name"]: json.dumps({"widgets": boardplans.widgets_of(p, set(widgets.KINDS), widgets.clean_widget)}) for p in boardplans.PLANS}
    pages += [("Dashboard: " + n, "/api/widgets") for n in dashboards]
    for name, path in pages:
        times, sql, n, body = [], [], 0, dashboards.get(name[11:]) if path == "/api/widgets" else None
        for _ in range(a.times):
            app.look.shelf.clear()                    # nothing is ready from the last time: what several people ask for within some seconds is made only once, and then takes less than this
            queries.count, queries.spent, began = 0, 0.0, time.perf_counter()
            con.request("POST" if body else "GET", path, body, {"Cookie": cookie, "X-Netmedic": "1", "Content-Type": "application/json"})
            r = con.getresponse()
            data = r.read()
            times.append((time.perf_counter() - began) * 1000)
            sql.append(queries.spent * 1000)
            n = queries.count
        out[name] = statistics.median(times)
        print("%-34s %9.1f %9.1f %8d %8.1f %8.0f%s" % (name, out[name], max(times), n, statistics.median(sql), len(data) / 1024.0, "" if r.status == 200 else "   status %d: %s" % (r.status, data[:80])), flush=True)
    for name in ("What depends on what is read", "Changes of all devices", "The same again", "All of them fail: one look", "The days of the calendar, once", "Start of the program", "Begin to watch", "One result is stored", "Look what is to be watched", "Early warnings, one round", "Tidying up, once an hour"):
        print("%-34s %9.1f" % (name, out[name]))
    out["Memory (MB)"], out["Database (MB)"] = memory(), size
    print("%-34s %9.0f MB, %d threads" % ("Memory", out["Memory (MB)"], threading.active_count()))
    if a.plans:
        print("\nQueries that read a whole table:")
        for ms, n, where, sql in queries.plans():
            print("%8.1f ms, %4d times: %s\n            %s" % (ms, n, where, sql))
    if a.json:
        with open(a.json, "w") as f:
            json.dump(out, f, indent=1)
    server.shutdown()
    app.links.stop()
    for x in sims:
        x.close()


if __name__ == "__main__":
    main()
