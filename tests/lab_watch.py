#!/usr/bin/env python3
"""The real monitoring in the fault lab, only faster: a test every two seconds, and its state as one line of JSON twice a second.

python3 lab_watch.py DATA            watch until killed
python3 lab_watch.py DATA save       save a known good baseline
python3 lab_watch.py DATA changes    compare with it
python3 lab_watch.py DATA scan       scan the network of the lab for devices
python3 lab_watch.py DATA warnings   read the certificates of saved websites
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from netmedic import alerts, baselines, monitoring, settings  # noqa: E402

DATA, MODE = sys.argv[1], (sys.argv[2:] or ["watch"])[0]
os.environ["NETMEDIC_DATA"] = DATA

if MODE in ("scan", "warnings"):
    m, now = monitoring.Monitor(DATA), time.time()
    s = dict(settings.current(), monitor=True, device_networks=["192.168.50.0/24"], cert_days=["100"])
    if MODE == "scan":
        m.devices._scan(s, now)
    else:
        m.early._certificates(s, now)
    print(json.dumps({t: m.store.all("SELECT * FROM %s ORDER BY 1" % t) for t in ("device", "notice", "certificate", "warning")}))
    m.store.close()
    sys.exit()
if MODE != "watch":
    b = baselines.Baselines(DATA)
    made, found = b.save("Lab", "test") if MODE == "save" else (None, None)
    print(json.dumps({"saved": bool(made), "problems": found} if MODE == "save" else b.changes()))
    sys.exit()
stored = settings.current
settings.current = lambda: dict(stored(), monitor=True, monitor_interval=2, monitor_fail_after=2, monitor_recover_after=2, monitor_slow_after=3)
alerts.GROUP = 1
m = monitoring.Monitor(DATA)
m.alerts.webhook = dict(alerts.WEBHOOK, on=True, url="http://127.0.0.1:1/")
m.alerts.send = lambda *_: None                            # delivered at once; how it travels is tested elsewhere
m.start()
while True:
    d = m.view("1h", True)
    print(json.dumps({"status": d["status"], "headline": d["headline"], "text": d["text"], "problem": d["problem"], "parts": {t["name"]: t["status"] for t in d["targets"]}, "ms": {t["name"]: t["ms"] for t in d["targets"]},
                      "incidents": [[i["name"], i["kind"], i["cause"], bool(i["end"])] for i in d["incidents"]], "cases": [[c["name"], len(m.store.parts(c["id"])), bool(c["end"])] for c in m.store.all("SELECT * FROM cases ORDER BY id")], "notices": [n["title"] for n in m.store.all("SELECT title FROM notice ORDER BY id")],
                      "messages": [[x["kind"], x["title"], json.loads(x["body"])["body"]] for x in m.store.all("SELECT * FROM message ORDER BY id")]}), flush=True)
    time.sleep(0.5)
