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
from netmedic import alerts, profiles, settings, store, summaries  # noqa: E402

FOLDER, DAYS = sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 90
SERVICES = [("Company Email", "website", "https://mail.example.com/", "mail"), ("Accounting System", "tcp", "192.0.2.20", "calculator"), ("Front Office Printer", "printer", "192.0.2.30", "printer")]
# target: (usual milliseconds, spread, has loss and jitter)
SPEED = {"gateway": (1.2, 0.4, True), "internet": (18.0, 3.0, True), "dns": (24.0, 8.0, False), "Company Email": (95.0, 20.0, False), "Accounting System": (3.0, 0.8, True), "Front Office Printer": (6.0, 2.0, True)}


def main():
    if os.path.exists(os.path.join(FOLDER, store.FILE)):
        sys.exit("%s has a history already; this script only fills an empty folder" % FOLDER)
    os.makedirs(FOLDER, exist_ok=True)
    os.environ["NETMEDIC_DATA"] = FOLDER
    settings.save(os.path.join(FOLDER, "settings.json"), {"monitor_days": max(DAYS, 7)})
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
                ms = [max(0.2, usual * busy + rnd.gauss(0, spread)) for _ in range(3)]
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
    a.save_window({"name": "Backup night", "repeat": "weekly", "days": [6], "start": "02:00", "minutes": 120})
    db.write(("INSERT INTO message (created, channel, kind, title, body, tries, next, sent) VALUES (?, 'email', 'problem', 'NetMedic: The internet cannot be reached', ?, 1, NULL, ?)", (now - 9.4 * H, json.dumps({"body": "", "facts": []}), now - 9.4 * H)))
    print("%d days, %d KB" % (DAYS, db.size() // 1024))
    db.close()


if __name__ == "__main__":
    main()
