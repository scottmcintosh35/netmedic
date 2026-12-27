#!/usr/bin/env python3
"""Fill an empty data folder with made-up monitoring history, for looking at the pages.   python3 tests/seed_history.py DATA [DAYS]

Every address is from the ranges reserved for documentation. The same numbers come out each time.
"""
import json
import os
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from netmedic import alerts, daybook, devices, incidents, journal, localtime, monitoring, notices, profiles, settings, sites, store, summaries  # noqa: E402
from netmedic.parts import plain  # noqa: E402

FOLDER, DAYS = sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 90
SERVICES = [("Company Email", "website", "https://mail.example.com/", "mail"), ("Accounting System", "tcp", "192.0.2.20", "calculator"), ("Front Office Printer", "printer", "192.0.2.30", "printer")]
# target: (usual milliseconds, spread, has loss and jitter)
SPEED = {"gateway": (1.2, 0.4, True), "internet": (18.0, 3.0, True), "dns": (24.0, 8.0, False), "Company Email": (95.0, 20.0, False), "Accounting System": (3.0, 0.8, True), "Front Office Printer": (6.0, 2.0, True)}


def main():
    if os.path.exists(os.path.join(FOLDER, store.FILE)):
        sys.exit("%s has a history already; this script only fills an empty folder" % FOLDER)
    os.makedirs(FOLDER, exist_ok=True)
    os.environ["NETMEDIC_DATA"] = FOLDER
    settings.save(os.path.join(FOLDER, "settings.json"), {"monitor_days": max(DAYS, 7), "site_name": "Main office", "site_text": "12 Example Street", "site_department": "Administration"})
    rnd, now = random.Random(7), time.time()
    db, start = store.Store(FOLDER), now - DAYS * 86400
    ids = {key: db.target(key, name, key, key, start) for key, name in (("gateway", "Router"), ("internet", "Internet"), ("dns", "Name lookup (DNS)"))}
    for name, kind, address, icon in SERVICES:
        s = profiles.save(FOLDER, dict({"name": name, "type": kind, "address": address, "icon": icon, "category": "Work"}, **({"port": 5432} if kind == "tcp" else {})))
        ids[name] = db.target("service:" + s["id"], name, "service", icon, start)
    H = 3600.0
    # (hours ago, hours long, targets that failed, the cause first)
    downs = [(9.5, 0.75, ["internet", "dns", "Company Email"]), (30, 0.2, ["Front Office Printer"]), (75, 2.5, ["Accounting System"]), (200, 0.4, ["gateway", "internet", "dns", "Company Email"]), (420, 11, ["Front Office Printer"]), (700, 1.2, ["internet", "dns", "Company Email"]), (1500, 0.3, ["dns"])]
    slow = [(4, 1.5, "internet"), (100, 6, "internet"), (900, 20, "Company Email")]
    away, planned = (260, 9), (52, 2)                      # nobody watched; planned maintenance
    down = {t: [(now - a * H, now - a * H + b * H) for a, b, who in downs if t in who] for t in ids}
    poor = {t: [(now - a * H, now - a * H + b * H) for a, b, who in slow if t == who] for t in ids}
    gap, rest, steps = (now - away[0] * H, now - (away[0] - away[1]) * H), (now - planned[0] * H, now - (planned[0] - planned[1]) * H), []
    within = lambda t, spans: any(a <= t < b for a, b in spans)
    for name, i in ids.items():
        steps += [("INSERT INTO span (target, planned, start, end) VALUES (?, ?, ?, ?)", (i, p, a, b)) for p, a, b in ((0, start, gap[0]), (0, gap[1], rest[0]), (1, rest[0], rest[1]), (0, rest[1], now)) if b > a >= start]
        usual, spread, packets = SPEED[name]
        at = int(start // store.SLOT + 1) * store.SLOT
        while at < now:
            if not within(at, [gap]):
                busy = 1 + 0.35 * max(0, 1 - abs((at / H - 15) % 24 - 6) / 6) + (12 if within(at, poor[name]) else 0)
                bad = sum(within(at + m * 60, down[name]) for m in range(15))
                growing = max(0, 13 - (now - at) / 86400) * 7 if name == "Company Email" else 0          # slower day by day for two weeks
                ms = [max(0.2, usual * busy + growing + rnd.gauss(0, spread)) for _ in range(3)]
                good, n = 15 - bad, min(15, max(1, int((now - at) // 60)))
                lost = 100.0 * bad + (rnd.choice([0] * 30 + [10]) if packets else 0) + (90 if within(at, poor[name]) else 0)
                steps.append(("INSERT INTO slot VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (i, at, n, min(n, bad), good if good else 0, sum(ms) / 3 * good, min(ms) if good else None, max(ms) if good else None, *((15, lost, good, abs(rnd.gauss(0, 1)) * spread * good) if packets else (0, 0, 0, 0)))))
            at += store.SLOT
        at = max(start, now - store.RAW_SECONDS)
        while at < now:
            ok = not within(at, down[name])
            ms = max(0.2, usual * (13 if within(at, poor[name]) else 1.1) + rnd.gauss(0, spread))
            steps.append(("INSERT INTO sample VALUES (?, ?, ?, ?, ?, ?)", (i, at, int(ok), ms if ok else None, (0.0 if ok else 100.0) if packets else None, abs(rnd.gauss(0, 1)) * spread if packets and ok else None)))
            at += 60
    words = {"gateway": "192.0.2.1 does not answer", "internet": "no answer from 198.51.100.1, 198.51.100.2", "dns": "192.0.2.1: no answer"}
    key_of = {n: db.one("SELECT key FROM target WHERE id = ?", i)["key"] for n, i in ids.items()}
    for a, b, who in downs:
        for n, name in enumerate(who):
            if now - a * H > start:
                steps.append(("INSERT INTO incident (target, kind, start, end, seen, detail, cause, alerted, recovered) VALUES (?, 'down', ?, ?, ?, ?, ?, ?, ?)", (ids[name], now - a * H, now - a * H + b * H, now, words.get(name, "no answer"), key_of[who[0]] if n else None, None if n else now, None if n else now)))
    for a, b, name in slow:
        if now - a * H > start:
            steps.append(("INSERT INTO incident (target, kind, start, end, seen, detail) VALUES (?, 'slow', ?, ?, ?, '240 ms on average, more than 200 ms')", (ids[name], now - a * H, now - a * H + b * H, now)))
    db.write(*steps)
    a = alerts.Alerts(FOLDER)
    a.store = db
    summaries.make_due(db, a, now)
    a.save_window({"name": "Backup night", "repeat": "weekly", "days": [(time.localtime(now).tm_wday + 3) % 7], "start": "02:00", "minutes": 120})          # never while the tests run: during a maintenance much is shown differently
    db.write(("INSERT INTO message (created, channel, kind, title, body, tries, next, sent) VALUES (?, 'email', 'problem', 'NetMedic: The internet cannot be reached', ?, 1, NULL, ?)", (now - 9.4 * H, json.dumps({"body": "", "facts": []}), now - 9.4 * H)))
    db._old_incidents()                                    # one incident for each outage with what it caused, as an update from an older version makes them
    db.db.commit()
    daybook.make_due(db, now)
    db.close()
    people_and_places(rnd, now)
    print("%d days, %d KB" % (DAYS, os.path.getsize(os.path.join(FOLDER, store.FILE)) // 1024))


DEVICES = [("Server room switch", "switch", "192.0.2.2", "Server room", "IT", True), ("File server", "server", "192.0.2.21", "Server room", "IT", True), ("Front office PC 1", "workstation", "192.0.2.61", "Front office", "Sales", False), ("Front office PC 2", "workstation", "192.0.2.62", "Front office", "Sales", False),
           ("Label printer", "printer", "192.0.2.31", "Warehouse", "Logistics", False), ("Access point 1st floor", "access_point", "192.0.2.41", "1st floor", "IT", False), ("Reception phone", "phone", "192.0.2.71", "Reception", "Administration", False), ("UPS server room", "ups", "192.0.2.9", "Server room", "IT", False)]


def people_and_places(rnd, now):
    """Devices, other locations, warnings, notifications and notes: made by the same code as in real use, from made-up values."""
    H, D = 3600.0, 86400
    m = monitoring.Monitor(FOLDER)
    db, s = m.store, settings.current()
    for n, (name, category, address, location, department, important) in enumerate(DEVICES):
        d = devices.save(db, {"name": name, "category": category, "address": address, "mac": "00:00:5e:00:53:%02x" % (n + 1), "location": location, "department": department, "important": important, "schedule": {"days": [0, 1, 2, 3, 4], "from": "08:00", "to": "18:00"} if category == "workstation" else None}, now=now - 60 * D)
        db.write(("UPDATE device SET first = ?, last = ?, checked = ? WHERE id = ?", (now - 60 * D, now - (30 * H if name == "Label printer" else 240), now - 240, d)))
    db.write(("INSERT INTO device (name, category, address, mac, ip, state, source, created, first, last, checked) VALUES ('192.0.2.88', 'other', '', '00:00:5e:00:53:88', '192.0.2.88', 'new', 'found', ?, ?, ?, ?)", (now - 5 * H, now - 5 * H, now - 600, now - 600)))
    devices.add_log(db, 2, "Toni", {"text": "Replaced the second disk. The rebuild took 4 hours."}, now - 12 * D)
    devices.add_log(db, 2, "Ada", {"text": "Installed updates and restarted."}, now - 2 * D)
    for k, (name, text, department, wrong, seen) in enumerate((("Berlin", "3rd floor, call Kim", "Sales", None, D), ("Lisbon", "Warehouse at the harbour", "Logistics", None, -2 * H), ("Vienna", "Shared office", "Support", "internet", D))):
        key, days = m.sites.add({"name": name, "text": text, "department": department}, now - 40 * D), []
        for back in range(40, -1, -1):
            lost = 5400 if back == 3 + 9 * k or back == 20 + k else 0
            days.append({"date": localtime.parts(now - back * D).strftime("%Y-%m-%d"), "status": "problem" if lost else "attention" if (back + k) % 11 == 5 else "healthy", "watched": 86400, "down": lost, "outages": int(bool(lost)), "slow": int((back + k) % 11 == 5), "warnings": 0, "uptime": 100 - lost / 864.0, "parts": []})
        parts = [{"key": kind, "name": label, "part": kind, "status": "problem" if kind == wrong else "healthy", "since": now - 0.6 * H if kind == wrong else None, "day": 97.5 if kind == wrong else 100.0, "week": 99.6 if kind == wrong else 99.95, "ms": usual + k * 6, "loss": 0.1} for kind, label, usual in (("gateway", "Router", 1.0), ("internet", "Internet", 21.0), ("dns", "Name lookup (DNS)", 19.0))]
        old = [{"id": 1, "root": "internet", "name": "Internet", "part": "internet", "start": now - (3 + 9 * k) * D, "end": now - (3 + 9 * k) * D + 5400, "planned": False, "cut": False, "parts": [{"name": "Internet", "part": "internet", "kind": "down", "start": now - (3 + 9 * k) * D, "end": now - (3 + 9 * k) * D + 5400}]}]
        if wrong:
            old.append({"id": 2, "root": "internet", "name": "Internet", "part": "internet", "start": now - 0.6 * H, "end": None, "planned": False, "cut": False, "parts": [{"name": "Internet", "part": "internet", "kind": "down", "start": now - 0.6 * H, "end": None}]})
        report = {"format": 1, "version": "1.5.0", "time": now, "watching": True, "status": "problem" if wrong else "healthy", "headline": "The internet cannot be reached" if wrong else "Everything that is watched works", "text": "", "parts": parts, "devices": {"online": 14 - 3 * k, "offline": k, "resting": 2, "unknown": 0}, "warnings": [], "incidents": old, "days": days}
        m.sites._keep(db.one("SELECT * FROM site WHERE id = ?", key), sites.clean_report(report, now), int(now), s, now)
        db.write(("UPDATE site SET seen = ? WHERE id = ?", (now + seen, key)))
    mail = next(i for i, x in profiles.load(FOLDER).items() if x["name"] == "Company Email")
    db.write(("INSERT INTO certificate VALUES (?, 'Company Email', ?, 'Example Trust CA', ?, NULL)", ("service:" + mail, now + 12.4 * D, now)))
    db.write(*[("INSERT INTO speed VALUES (?, ?, ?, ?, NULL)", (now - n * D - 7 * H, 94 + rnd.gauss(0, 2.5) - (30 if n in (17, 18) else 0), 18.0, 50 << 20)) for n in range(45)])
    m.early._history(s, now)
    for c in db.all("SELECT * FROM cases WHERE site = 0 AND start > ? ORDER BY start", now - 10 * D):
        title, text = plain("down", c["part"], c["name"])
        for t, kind, severity, words in ((c["start"] + 150, "outage", "problem", title), (c["end"] + 90, "recovered", "healthy", "%s: works again" % c["name"])):
            notices.add(db, t, kind, severity, words, text if kind == "outage" else "It lasted %s." % localtime.lasting(c["end"] - c["start"]), link="#/incidents/%d" % c["id"], tag="%s:%s" % ("down" if kind == "outage" else "end:down", c["root"]))
    first = db.one("SELECT id FROM cases WHERE site = 0 AND part = 'service' AND end < ? ORDER BY start DESC LIMIT 1", now - 48 * H)["id"]
    incidents.change(db, first, "Toni", {"acknowledge": True}, now - 74 * H)
    incidents.change(db, first, "Toni", {"note": "The program had stopped on the server. The log says that the disk was full."}, now - 73.5 * H)
    incidents.change(db, first, "Ada", {"resolution": "Deleted old exports and moved the log files to the second disk."}, now - 72 * H)
    db.write(("INSERT INTO log (time, last, count, level, source, text) VALUES (?, ?, 1, 'info', 'backup', 'Ada restored netmedic-manual-20261201-101500.zip (devices)')", (now - 20 * D, now - 20 * D)))
    journal.use(None)
    db.close()


if __name__ == "__main__":
    main()
