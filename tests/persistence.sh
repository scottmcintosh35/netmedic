#!/bin/sh
# What is stored must survive a new container, an update from the version before, a step back to it, and a hard stop.
#   sh tests/persistence.sh IMAGE [OLD_IMAGE]
# It uses a container and a volume of its own, and removes both at the end.
set -eu
export MSYS_NO_PATHCONV=1                                  # Git for Windows: leave /data alone
NEW=$1 OLD=${2:-ghcr.io/scottmcintosh35/netmedic:1.13.0} NAME=netmedic-persistence-$$
sh tests/shell-companion.sh "$NEW"
trap 'docker rm -f "$NAME" > /dev/null 2>&1 || true; docker volume rm "$NAME" > /dev/null 2>&1 || true' EXIT INT TERM

replace() {
    docker rm -f "$NAME" > /dev/null 2>&1 || true          # -f kills it: nothing can be saved at the last moment
    docker run -d --name "$NAME" --init --read-only --tmpfs /tmp --tmpfs /run --cap-drop ALL --cap-add NET_RAW --cap-add NET_ADMIN --security-opt no-new-privileges:true \
        -e NETMEDIC_PASSWORD=local-test-only -e NETMEDIC_BIND=127.0.0.1 -v "$NAME:/data" "$1" > /dev/null
}

ask() {
    echo "== $1"
    { cat << 'PY'
import json, time, urllib.error, urllib.request
def call(path, body=None, method=None, cookie=[""]):
    q = urllib.request.Request("http://127.0.0.1:8787" + path, None if body is None else json.dumps(body).encode(), {"X-Netmedic": "1", "Cookie": cookie[0]}, method=method)
    try:
        with urllib.request.urlopen(q, timeout=20) as r:
            cookie[0] = (r.headers.get("Set-Cookie") or cookie[0]).split(";")[0]
            text = r.read().decode()
    except urllib.error.HTTPError as e:
        e.msg = "%s %s" % (path, e.read().decode()[:300])  # what the server says about it
        raise
    return json.loads(text) if text[:1] in "[{" else text
def wait(what, seconds=30):
    for _ in range(seconds * 5):
        try:
            got = what()
            if got:
                return got
        except OSError:
            pass
        time.sleep(0.2)
    raise SystemExit("waited %d s for nothing" % seconds)
wait(lambda: call("/healthz") is not None)
call("/api/login", {"password": "local-test-only"})
def refused(name, password):                               # does this account stay outside?
    try:
        call("/api/login", {"name": name, "password": password}, cookie=[""])
    except urllib.error.HTTPError as e:
        return e.code == 401
def before(*more):                                         # what the version before has stored; more: accounts that were added since
    assert [s["name"] for s in call("/api/services")["services"]] == ["Ledger"], call("/api/services")
    assert sorted(a["name"] for a in call("/api/accounts")["accounts"]) == sorted(("Sam",) + more), call("/api/accounts")
    assert call("/api/login", {"name": "Sam", "password": "local-test-sam-1"}, cookie=[""])["ok"]
    assert call("/api/settings")["values"]["latency_warn_ms"] == 150
    assert any(j["command"] == "check" for j in call("/api/jobs")), call("/api/jobs")
def linked():                                              # the connections: their settings, their secrets, and how a device is read
    z, s = (call("/api/connections/" + x) for x in ("zabbix", "snmp"))
    f = {x["key"]: x for x in z["fields"]}
    assert (f["on"]["value"], f["url"]["value"], f["token"].get("set")) == (True, "http://127.0.0.1:9", True) and "local-test-token" not in json.dumps([z, s]), f
    assert [p["name"] for p in s["profiles"]] == ["Switches"], s
    device = next(d["id"] for d in call("/api/devices")["devices"] if d["name"] == "Test switch")
    assert "no answer" in json.dumps(call("/api/ports/%d" % device)).lower() or call("/api/ports/%d" % device).get("setup"), call("/api/ports/%d" % device)
def looks():                                               # branding, dashboards, wallboards, the map, the status page and a note about a device
    assert (call("/api/brand")["values"]["organization"], call("/api/session")["brand"]["name"]) == ("Example Organization", "Example Center"), call("/api/brand")
    d = call("/api/boards")
    assert [b["name"] for b in d["boards"]] == ["Server room"] and d["default"] == str(d["boards"][0]["id"]), d
    assert [w["w"] for w in call("/api/boards/%d" % d["boards"][0]["id"])["data"]["widgets"]] == [6, 12]
    w = call("/api/walls")["walls"]
    assert [(x["name"], [s["name"] for s in x["screens"]]) for x in w] == [("Entrance", ["Left"])], w
    screen = [open("/data/screen").read()]                 # the screen is still connected, without a new code
    assert call("/api/wall/state", cookie=screen)["name"] == "Entrance"
    m = call("/api/map")
    assert [n["name"] for n in m["nodes"] if n["id"].startswith("node:")] == ["Provider box"] and any(e["basis"] == "defined" and e["label"] == "Cable 7" for e in m["edges"]), m["edges"]
    p = call("/api/public/status", cookie=[""])
    assert [o["name"] for o in p["offers"]] == ["Bookkeeping"] and [a["title"] for a in p["news"]] == ["Slow today"], p
    device = next(d["id"] for d in call("/api/devices")["devices"] if d["name"] == "Test switch")
    assert [n["text"] for n in call("/api/device/%d" % device)["remarks"]] == ["Second shelf"], call("/api/device/%d" % device)
def causes():                                              # what 1.11.0 stores: a dependency, a change, a technician, a regular report
    d = call("/api/dependencies?hand=1")
    assert [r["note"] for r in d["rows"]] == ["By hand"], d
    assert any(r["kind"] and r["who"] for r in call("/api/trail?basis=administrative")["rows"]), call("/api/trail")
    assert [r["label"] for r in call("/api/mailings")["rows"]] == ["Outage report"]
    r = next(x for x in call("/api/outages?view=all")["rows"] if x["cause"] == "Ledger")
    assert (r["assignee"], r["severity"]) == ("administrator", "critical"), r
def clusters():                                            # what 1.12.0 stores: a cluster whose token is encrypted, and the policies of backups
    import glob, os, sys
    c = [x for x in call("/api/connections")["connections"] if x["id"].startswith("pve-")]
    assert [(x["id"], x["on"]) for x in c] == [("pve-1", True)], c
    d = call("/api/connections/pve-1")
    f = {x["key"]: x for x in d["fields"]}
    assert (f["urls"]["value"].split(), f["user"]["value"], f["secret"].get("set")) == (["https://127.0.0.1:9"], "netmedic@pve!monitoring", True), f
    assert "local-test-cluster-secret" not in json.dumps(d) and not [p for p in glob.glob("/data/**", recursive=True) if os.path.isfile(p) and b"local-test-cluster-secret" in open(p, "rb").read()], "a token lies readable on the disk"
    sys.path.insert(0, "/usr/local/bin/netmedic")
    from netmedic import termstore
    assert "local-test-cluster-secret" in json.dumps(termstore.Vault("/data").open(json.load(open("/data/pve-1.json"))["secret"]["sealed"]))
    assert call("/api/system")["rows"] and call("/api/virtual")["pve"] == 1
def cloud():                                               # what 1.13.0 stores: Cisco Meraki, whose key is encrypted
    import glob, os
    d = call("/api/connections/meraki")
    f = {x["key"]: x for x in d["fields"]}
    assert (d["on"], f["key"].get("set"), f["every"]["value"]) == (True, True, 7), f
    key = "0123456789abcdef0123456789abcdef01234567"
    assert key not in json.dumps(d) and not [p for p in glob.glob("/data/**", recursive=True) if os.path.isfile(p) and key.encode() in open(p, "rb").read()], "the key lies readable on the disk"
    assert call("/api/meraki")["ready"] in (True, False)
def shown():
    return call("/api/monitor?period=24h")
HTTPS, inside = {"X-Netmedic": "1", "X-Forwarded-For": "127.0.0.2", "X-Forwarded-Proto": "https"}, [""]
def through(path, body):                                   # as a browser behind a trusted proxy: SSH is only for encrypted ways
    q = urllib.request.Request("http://127.0.0.1:8787" + path, json.dumps(body).encode(), dict(HTTPS, Cookie=inside[0]))
    try:
        with urllib.request.urlopen(q, timeout=20) as r:
            inside[0] = (r.headers.get("Set-Cookie") or inside[0]).split(";")[0]
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise SystemExit("%s %s" % (path, e.read().decode()[:300]))
def modern():                                              # the version from which the browser makes SSH connections
    return tuple(map(int, call("/api/session")["version"].split("."))) >= (1, 9, 1)
def store_ssh():
    call("/api/settings", {"terminal": True, "terminal_ssh": True})
    call("/api/access/rules", {"proxies": ["127.0.0.1"]})
    through("/api/login", {"password": "local-test-only"})
    router = call("/api/devices", {"name": "SSH router", "category": "router", "address": "192.168.50.9"}) and next(d["id"] for d in call("/api/devices")["devices"] if d["name"] == "SSH router")
    login = through("/api/terminal", {"action": "login", "name": "Lab login", "kind": "password", "password": "local-test-ssh-login", "people": ["administrator"]})["id"]
    through("/api/terminal", {"action": "connection", "name": "Lab router", "folder": "Lab", "device": router, "port": 2222, "user": "reader", "credential": login, "people": ["administrator"]})
def ssh_kept():                                            # the connection, and the login: encrypted on the disk, and still to be opened
    import glob, os, sys
    through("/api/login", {"password": "local-test-only"})
    d = through("/api/terminal", {"action": "connections"})
    assert [(c["name"], c["folder"], c["port"], c["user"]) for c in d["connections"]] == [("Lab router", "Lab", 2222, "reader")] and [x["name"] for x in d["logins"]] == ["Lab login"] and not d["problem"], d
    sys.path.insert(0, "/usr/local/bin/netmedic")
    from netmedic import termstore
    t = termstore.TermStore("/data")
    assert ["local-test-ssh-login" in json.dumps(t.vault.open(c["secret"])) for c in t.credentials().values()] == [True]
    assert os.stat("/data/terminal.key").st_mode & 0o77 == 0 and "local-test-ssh-login" not in json.dumps(d)
    assert not [f for f in glob.glob("/data/**", recursive=True) if os.path.isfile(f) and b"local-test-ssh-login" in open(f, "rb").read()], "a password lies readable on the disk"
def history():                                             # the target that is down, and its outage
    d = shown()
    return next(t for t in d["targets"] if t["name"] == "Ledger"), next(i for i in d["incidents"] if i["name"] == "Ledger")
def points():
    return sum(p["tests"] for p in call("/api/monitor/series?target=internet&period=1h")["points"])
PY
    echo "$2"; } | docker exec -i "$NAME" python3 - || { docker logs --tail 20 "$NAME"; exit 1; }
}

replace "$OLD"
ask "version before: store something, and let an outage happen" '
call("/api/services", {"name": "Ledger", "type": "tcp", "address": "127.0.0.1", "port": 1})
call("/api/accounts", {"name": "Sam", "role": "standard", "password": "local-test-sam-1"})
call("/api/settings", {"latency_warn_ms": 150, "monitor": True, "monitor_interval": 30, "monitor_fail_after": 1, "internet_targets": ["127.0.0.1"], "monitor_parts": ["internet", "services"]})
later = time.strftime("%H:%M", time.localtime(time.time() + 43200))        # never now: an outage during maintenance does not count
call("/api/alerts/windows", {"name": "Nightly", "repeat": "daily", "start": later, "minutes": 30})
call("/api/baselines", {"name": "First", "anyway": True})
call("/api/jobs", {"command": "check", "values": {"target": "127.0.0.1:1"}})
wait(lambda: all(j["status"] != "running" for j in call("/api/jobs")))
wait(lambda: shown()["incidents"] and points())
t, i = history()
assert t["status"] == "problem" and i["end"] is None, (t, i)
open("/data/expected", "w").write(repr(i["start"]))
open("/data/setup", "w").write(call("/api/session").get("setup") or "done")          # before 1.5 there was no assistant, and an update must not open it
before()
if modern():
    store_ssh(), ssh_kept()'
replace "$NEW"
ask "update: everything is still there, and the outage is an incident now" '
before()
began = float(open("/data/expected").read())
t, i = history()
assert shown()["on"] and (i["start"], i["end"], t["outages"]) == (began, None, 1), (began, t, i)
assert [b["name"] for b in call("/api/baselines")] == ["First"] and [w["name"] for w in call("/api/alerts")["windows"]] == ["Nightly"]
assert call("/api/session")["setup"] == open("/data/setup").read()
case = next(x for x in call("/api/incidents")["incidents"] if x["name"] == "Ledger")
assert case["start"] == began, case
import os
if not os.path.exists("/data/terminal.db"):
    store_ssh()
ssh_kept()
call("/api/incidents/%d" % case["id"], {"note": "Seen after the update"})
call("/api/devices", {"name": "Test switch", "category": "switch", "address": "192.0.2.2"})
assert not any(c["on"] for c in call("/api/connections")["connections"]), "a connection is on after the update"
assert not os.path.exists("/data/connect.db") and not os.path.exists("/data/virt.db") and not os.path.exists("/data/meraki.db"), "there is a file that nobody needs yet"
call("/api/connections/new/pve", {"label": "Lab", "on": True, "urls": "https://127.0.0.1:9", "user": "netmedic@pve!monitoring", "secret": "local-test-cluster-secret"})
clusters()
call("/api/connections/meraki", {"on": True, "url": "https://127.0.0.1:9/api/v1", "key": "0123456789abcdef0123456789abcdef01234567", "every": 7})
cloud()
call("/api/connections/zabbix", {"on": True, "url": "http://127.0.0.1:9", "plain": True, "token": "local-test-token"})
key = call("/api/connections/snmp/profiles", {"name": "Switches", "version": "3", "user": "reader", "auth": "sha256", "auth_password": "local-test-token-1", "priv": "aes", "priv_password": "local-test-token-2"})["saved"]
call("/api/connections/snmp", {"on": True, "timeout": 1, "tries": 1})
call("/api/ports/%d" % next(d["id"] for d in call("/api/devices")["devices"] if d["name"] == "Test switch"), {"profile": key, "address": "192.0.2.2"})
linked()
b = call("/api/backup", {"history": True, "private": True, "password": "local-test-backup"})
assert b["encryption"] and b["files"][0]["encrypted"], b
d = call("/api/backup/check", {"name": b["made"], "password": "local-test-backup"})
assert d["private"] and len(d["parts"]) >= 9, d
assert {r["key"]: r["status"] for r in call("/api/system")["rows"]}["database"] == "healthy"
role = call("/api/access/roles", {"name": "Help desk", "text": "", "can": ["incidents", "wallboards"]})["id"]
call("/api/accounts", {"name": "Hanna", "role": role, "password": "local-test-hanna-1"})
call("/api/accounts", {"name": "Bert", "role": "administrator", "password": "local-test-bert-1", "blocked": True})
call("/api/accounts", {"name": "Lea", "role": "technician", "password": "local-test-lea-1", "sites": [0]})
call("/api/access/rules", {"idle_hours": 8})
assert refused("Bert", "local-test-bert-1") and call("/api/access/log")["total"] > 3
call("/api/brand", {"organization": "Example Organization", "app_name": "Example Center", "accent": "#106e5a"})
board = call("/api/boards", {"name": "Server room"})["id"]
call("/api/boards/%d" % board, {"name": "Server room", "version": call("/api/boards/%d" % board)["version"], "data": {"refresh": 60, "filter": {}, "widgets": [{"id": "w1", "kind": "health", "w": 6, "h": 4}, {"id": "w2", "kind": "incidents", "w": 12, "h": 4}]}})
call("/api/boards/default", {"id": str(board)})
wall = call("/api/walls", {"name": "Entrance", "data": {"boards": [str(board)], "seconds": 30}})["walls"][0]["id"]
screen = [""]
code = call("/api/wall/code", {}, cookie=screen)["code"]
call("/api/walls/%d/screens" % wall, {"code": code, "name": "Left"})
open("/data/screen", "w").write(screen[0])
device = next(d["id"] for d in call("/api/devices")["devices"] if d["name"] == "Test switch")
call("/api/device/%d/notes" % device, {"text": "Second shelf"})
call("/api/map/nodes", {"name": "Provider box", "kind": "router"})
box = next(n["id"] for n in call("/api/map")["nodes"] if n["name"] == "Provider box")
call("/api/map/edges", {"a": "device:%d" % device, "b": box, "label": "Cable 7"})
offer = call("/api/page/offers", {"name": "Bookkeeping", "text": "", "icon": "app", "slow": True, "parts": [], "state": "slow", "hours": 0})["offers"][0]["id"]
call("/api/page/news", {"kind": "incident", "impact": "slow", "title": "Slow today", "text": "", "offers": [offer], "start": int(time.time()), "end": None, "expected": None, "incident": None})
call("/api/page", {"audience": "everyone", "title": "Service status", "intro": "", "days": 30, "uptime": True, "history": True, "planned": True})
looks()
call("/api/dependencies", {"child": "device:%d" % device, "parent": box, "way": "power", "need": "all", "off": False, "note": "By hand"})
call("/api/mailings", {"kind": "outages", "every": "month", "at": "07:00", "forms": ["html"], "to": "", "site": None, "on": True})
wait(lambda: any(x["severity"] for x in call("/api/outages?view=all")["rows"]))
call("/api/incidents/%d" % case["id"], {"assign": "administrator"})
call("/api/incidents/%d" % case["id"], {"severity": "critical"})
causes()
b = call("/api/backup", {"history": True, "private": True, "password": "local-test-backup"})
assert {"branding", "boards", "map", "statuspage"} <= {p["part"] for p in call("/api/backup/check", {"name": b["made"], "password": "local-test-backup"})["parts"]}, "parts of the look are missing in the backup"'
replace "$NEW"
ask "a killed and replaced container: the history goes on" '
before("Hanna", "Bert", "Lea")
linked(), looks(), ssh_kept(), causes(), clusters(), cloud()
assert refused("Bert", "local-test-bert-1") and call("/api/access")["rules"]["idle_hours"] == 8 and any(e["text"] == "Role saved" for e in call("/api/access/log")["events"])
began, had = float(open("/data/expected").read()), points()
wait(lambda: points() > had, 45)
t, i = history()
assert (i["start"], i["end"], t["outages"]) == (began, None, 1), (began, t, i)
case = next(x for x in call("/api/incidents")["incidents"] if x["name"] == "Ledger")
assert [n["text"] for n in call("/api/incidents/%d" % case["id"])["note_list"]] == ["Seen after the update"]
device = next(d for d in call("/api/devices")["devices"] if d["name"] == "Test switch")
call("/api/devices/%d" % device["id"], method="DELETE")
made = call("/api/backup")["files"][0]["name"]             # and back from the encrypted backup, which is in the volume as well
r = call("/api/backup/restore", {"name": made, "parts": ["devices", "map"], "password": "local-test-backup"})
assert r["restored"]["parts"] and [d["name"] for d in call("/api/devices")["devices"] if d["name"] != "SSH router"] == ["Test switch"], r
looks(), causes()                                          # the note and the line on the map belong to the device again
call("/api/connections/zabbix", method="DELETE")
r = call("/api/backup/restore", {"name": made, "parts": ["connections"], "password": "local-test-backup"})
linked(), clusters(), cloud()'
replace "$OLD"
ask "back to the version before: it works, and lets nobody in whom it would not limit" '
version = tuple(map(int, call("/api/session")["version"].split(".")))
assert refused("Bert", "local-test-bert-1")
if version >= (1, 6):
    before("Hanna", "Bert", "Lea")
    assert [d["name"] for d in call("/api/devices")["devices"] if d["name"] != "SSH router"] == ["Test switch"] and call("/api/backup", {})["files"]
    assert call("/api/login", {"name": "Hanna", "password": "local-test-hanna-1"}, cookie=[""])["ok"], "an own role with a new permission is lost"
else:                                                      # it knows no blocks, limits and own roles, so it must not know these accounts either
    before()
    assert refused("Lea", "local-test-lea-1") and refused("Hanna", "local-test-hanna-1")
if version >= (1, 5):
    assert shown()["on"] and not shown()["problem"] and history()[1]["start"] == float(open("/data/expected").read()), shown()          # the same format: the history goes on
else:
    assert "newer version" in (shown()["problem"] or ""), shown()
    import sqlite3, glob
    copies = [f for f in glob.glob("/data/monitor*.db") if sqlite3.connect(f).execute("PRAGMA user_version").fetchone()[0] == 1]
    assert len(copies) == 1 and sqlite3.connect(copies[0]).execute("SELECT count(*) FROM incident").fetchone()[0] >= 1, copies          # the history from before the update
if modern():
    ssh_kept()
call("/api/settings", {"latency_warn_ms": 150, "gateway_warn_ms": 40})'
replace "$NEW"
ask "and forward again: nothing was lost" '
before("Hanna", "Bert", "Lea")
assert refused("Bert", "local-test-bert-1") and call("/api/login", {"name": "Lea", "password": "local-test-lea-1"}, cookie=[""])["ok"]
assert shown()["on"] and history()[1]["start"] == float(open("/data/expected").read()) and [b["name"] for b in call("/api/baselines")] == ["First"]
assert [d["name"] for d in call("/api/devices")["devices"] if d["name"] != "SSH router"] == ["Test switch"] and len(call("/api/backup")["files"]) >= 2
linked(), looks(), ssh_kept(), causes(), clusters(), cloud()
role = next(r for r in call("/api/access")["roles"] if r["label"] == "Help desk")
assert "wallboards" in role["chosen"], role
print("the history file has %d KB" % (shown()["size"] / 1024))'
echo "everything survived"
