#!/bin/sh
# What is stored must survive a new container, an update from the version before, a step back to it, and a hard stop.
#   sh tests/persistence.sh IMAGE [OLD_IMAGE]
# It uses a container and a volume of its own, and removes both at the end.
set -eu
export MSYS_NO_PATHCONV=1                                  # Git for Windows: leave /data alone
NEW=$1 OLD=${2:-ghcr.io/scottmcintosh35/netmedic:1.3.0} NAME=netmedic-persistence-$$
trap 'docker rm -f "$NAME" > /dev/null 2>&1 || true; docker volume rm "$NAME" > /dev/null 2>&1 || true' EXIT INT TERM

replace() {
    docker rm -f "$NAME" > /dev/null 2>&1 || true          # -f kills it: nothing can be saved at the last moment
    docker run -d --name "$NAME" --init --read-only --tmpfs /tmp --tmpfs /run --cap-drop ALL --cap-add NET_RAW --cap-add NET_ADMIN --security-opt no-new-privileges:true \
        -e NETMEDIC_PASSWORD=local-test-only -e NETMEDIC_BIND=127.0.0.1 -v "$NAME:/data" "$1" > /dev/null
}

ask() {
    echo "== $1"
    { cat << 'PY'
import json, time, urllib.request
def call(path, body=None, method=None, cookie=[""]):
    q = urllib.request.Request("http://127.0.0.1:8787" + path, None if body is None else json.dumps(body).encode(), {"X-Netmedic": "1", "Cookie": cookie[0]}, method=method)
    with urllib.request.urlopen(q, timeout=20) as r:
        cookie[0] = (r.headers.get("Set-Cookie") or cookie[0]).split(";")[0]
        text = r.read().decode()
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
def before():                                              # what version 1.3 has stored
    assert [s["name"] for s in call("/api/services")["services"]] == ["Ledger"], call("/api/services")
    assert [a["name"] for a in call("/api/accounts")["accounts"]] == ["Sam"], call("/api/accounts")
    assert call("/api/settings")["values"]["latency_warn_ms"] == 150
    assert any(j["command"] == "check" for j in call("/api/jobs")), call("/api/jobs")
def shown():
    return call("/api/monitor?period=24h")
def history():                                             # the target that is down, and its outage
    d = shown()
    return next(t for t in d["targets"] if t["name"] == "Ledger"), next(i for i in d["incidents"] if i["name"] == "Ledger")
def points():
    return sum(p["tests"] for p in call("/api/monitor/series?target=internet&period=1h")["points"])
PY
    echo "$2"; } | docker exec -i "$NAME" python3 - || { docker logs --tail 20 "$NAME"; exit 1; }
}

replace "$OLD"
ask "version before: store something" '
call("/api/services", {"name": "Ledger", "type": "tcp", "address": "127.0.0.1", "port": 1})
call("/api/accounts", {"name": "Sam", "role": "standard", "password": "local-test-sam-1"})
call("/api/settings", {"latency_warn_ms": 150})
call("/api/jobs", {"command": "check", "values": {"target": "127.0.0.1:1"}})
wait(lambda: all(j["status"] != "running" for j in call("/api/jobs")))
before()'
replace "$NEW"
ask "update: everything is still there, monitoring is off until it is turned on" '
before()
assert not shown()["on"]
call("/api/settings", {"monitor": True, "monitor_interval": 30, "monitor_fail_after": 1, "internet_targets": ["127.0.0.1"], "monitor_parts": ["internet", "services"]})
call("/api/alerts/windows", {"name": "Nightly", "repeat": "daily", "start": "03:00", "minutes": 30})
call("/api/baselines", {"name": "First", "anyway": True})
wait(lambda: shown()["incidents"] and points())
t, i = history()
assert t["status"] == "problem" and i["end"] is None, (t, i)
open("/data/expected", "w").write(repr(i["start"]))'
replace "$NEW"
ask "a killed and replaced container: the history goes on" '
before()
began, had = float(open("/data/expected").read()), points()
wait(lambda: points() > had)
t, i = history()
assert (i["start"], i["end"], t["outages"]) == (began, None, 1), (began, t, i)
assert [b["name"] for b in call("/api/baselines")] == ["First"] and [w["name"] for w in call("/api/alerts")["windows"]] == ["Nightly"]'
replace "$OLD"
ask "back to the version before: it still works" '
before()
call("/api/settings", {"latency_warn_ms": 150, "gateway_warn_ms": 40})'
replace "$NEW"
ask "and forward again: nothing was lost" '
before()
assert not shown()["on"]                                   # the old version does not know this setting, and dropped it when it saved
assert history()[1]["start"] == float(open("/data/expected").read()) and [b["name"] for b in call("/api/baselines")] == ["First"]
print("the history file has %d KB" % (shown()["size"] / 1024))'
echo "everything survived"
