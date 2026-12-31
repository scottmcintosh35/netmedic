#!/bin/sh
# Exercise the actual image across two containers without any network access.
set -eu
name=netmedic-shell-test-$$
trap 'docker rm -fv "$name" >/dev/null 2>&1 || true; docker volume rm "$name" >/dev/null 2>&1 || true' EXIT
docker run -d --name "$name" --init --read-only --network none --ipc none \
    --tmpfs /home:mode=0755,size=64m,nosuid,nodev --security-opt no-new-privileges:true \
    --cap-drop ALL --cap-add CHOWN --cap-add SETUID --cap-add SETGID --cap-add KILL \
    -v "$name:/netmedic-shell" --entrypoint python3 "$1" -I /usr/local/lib/netmedic-shell.py >/dev/null
docker run --rm -i --network none --cap-drop ALL -v "$name:/netmedic-shell:ro" --entrypoint python3 "$1" - <<'PY' || { docker logs "$name"; exit 1; }
import sys, time, re
sys.path.insert(0, "/usr/local/bin/netmedic")
from netmedic import shellbridge, sshclient

for _ in range(100):
    if shellbridge.available():
        break
    time.sleep(.05)
clients = []
try:
    users = set()
    for _ in range(2):
        c = sshclient.Client(None, {})
        clients.append(c)
        c.resize(37, 109)
        c.write("test ! -r /netmedic-shell && test ! -w /data && command -v ssh && command -v dig && printf 'user=%s size=%s\\n' \"$(id -u)\" \"$(stty size)\"\n")
        for _ in range(100):
            output = c.since(0)[1]
            match = re.search(rb'user=(220[0-9]{2}) size=37 109', output)
            if match:
                break
            time.sleep(.05)
        assert match, output
        users.add(match[1])
    assert len(users) == 2
    clients[0].write("exit\n")
    clients[1].close("signout")
    for _ in range(100):
        if all(c.ended is not None for c in clients):
            break
        time.sleep(.05)
    assert all(c.ended is not None for c in clients)
finally:
    for c in clients:
        c.close("closed")
PY
