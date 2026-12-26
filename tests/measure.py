#!/usr/bin/env python3
"""How fast is NetMedic with a large installation?   python3 tests/measure.py [--devices 500] [--watched 50] [--days 30] [--sites 5] [--plans] [--json FILE]

It makes a data folder with made-up history in a temporary place, starts NetMedic with it, asks for every page several times and
prints the milliseconds. Nothing is tested in the network: every address is from the ranges reserved for documentation, and the
loop of the monitoring does not run. --plans lists the queries that read a whole large table.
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
        if n % 5 == 0:
            c.execute("INSERT INTO warning (key, kind, severity, basis, title, text, first, last, ended) VALUES (?, 'trend', 'attention', 'trend', 'Slower than usual', 'x', ?, ?, ?)", ("w%d" % n, at, end, end if n % 50 else None))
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


def memory():
    with open("/proc/self/status") as f:
        return int(re.search(r"VmRSS:\s+(\d+)", f.read()).group(1)) / 1024.0


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    for name, value in (("devices", 500), ("watched", 50), ("days", 30), ("sites", 5), ("cases", 400), ("times", 5)):
        p.add_argument("--" + name, type=int, default=value)
    p.add_argument("--plans", action="store_true")
    p.add_argument("--json")
    a = p.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        measure(a, folder)


def measure(a, folder):
    out, began = {}, time.perf_counter()
    out.update(fill(folder, a.devices, a.watched, a.days, a.sites, a.cases))
    from netmedic import settings, web
    size = os.path.getsize(os.path.join(folder, "monitor.db")) / float(1 << 20)
    print("%d devices, %d of them watched, %d days, %d locations: %.0f MB, made in %.0f s" % (a.devices, a.watched, a.days, a.sites, size, time.perf_counter() - began), flush=True)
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
    from netmedic import daybook
    began = time.perf_counter()
    daybook.make_due(m.store, now)
    m.store.clean_up(now, s["monitor_days"], s["monitor_max_mb"], s["report_months"])
    out["Tidying up, once an hour"] = (time.perf_counter() - began) * 1000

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
    for name, path in pages:
        times, sql, n = [], [], 0
        for _ in range(a.times):
            queries.count, queries.spent, began = 0, 0.0, time.perf_counter()
            con.request("GET", path, headers={"Cookie": cookie})
            r = con.getresponse()
            data = r.read()
            times.append((time.perf_counter() - began) * 1000)
            sql.append(queries.spent * 1000)
            n = queries.count
        out[name] = statistics.median(times)
        print("%-34s %9.1f %9.1f %8d %8.1f %8.0f%s" % (name, out[name], max(times), n, statistics.median(sql), len(data) / 1024.0, "" if r.status == 200 else "   status %d: %s" % (r.status, data[:80])), flush=True)
    for name in ("The days of the calendar, once", "Start of the program", "Begin to watch", "One result is stored", "Look what is to be watched", "Early warnings, one round", "Tidying up, once an hour"):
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


if __name__ == "__main__":
    main()
