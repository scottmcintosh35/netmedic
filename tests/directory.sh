#!/bin/sh
# Sign in with real directory servers in containers: Samba as an Active Directory domain controller, and OpenLDAP.
#   sh tests/directory.sh [PYTHON_IMAGE]
# Everybody in them is invented. The network, the volumes and the containers belong to this test and are removed at the end.
set -eu
export MSYS_NO_PATHCONV=1
ID=netmedic-directory-$$ PYTHON=${1:-python:3.13-slim}
ROOT=$(cd "$(dirname "$0")/.." && { pwd -W 2> /dev/null || pwd; })
trap 'docker rm -f "$ID-ad" "$ID-ldap" > /dev/null 2>&1 || true; docker volume rm "$ID-ad" "$ID-ldap" > /dev/null 2>&1 || true; docker network rm "$ID" > /dev/null 2>&1 || true' EXIT INT TERM
docker build -q -t netmedic-directory "$ROOT/tests/directory" > /dev/null
docker network create "$ID" > /dev/null
docker run -d --name "$ID-ldap" --network "$ID" --network-alias ldap1.example.test --hostname ldap1 -v "$ID-ldap:/tls" netmedic-directory sh /openldap.sh > /dev/null
docker run -d --name "$ID-ad" --network "$ID" --network-alias dc1.corp.example.test --hostname dc1 --cap-add SYS_ADMIN -v "$ID-ad:/tls" netmedic-directory sh /ad.sh > /dev/null          # Samba stores Windows permissions in the files, which needs SYS_ADMIN
for c in ldap ad; do
    n=0
    until docker exec "$ID-$c" test -f /tmp/ready 2> /dev/null; do
        n=$((n + 1)); [ $n -lt 90 ] || { docker logs "$ID-$c" 2>&1 | tail -20; exit 1; }
        sleep 1
    done
done
docker run --rm --network "$ID" -v "$ROOT:/src:ro" -v "$ID-ad:/tls-ad:ro" -v "$ID-ldap:/tls-ldap:ro" -e PYTHONDONTWRITEBYTECODE=1 "$PYTHON" python -c "
import socket, time
for host in ('ldap1.example.test', 'dc1.corp.example.test'):
    for _ in range(300):
        try:
            socket.create_connection((host, 636), 2).close()
            break
        except OSError:
            time.sleep(0.2)
import runpy, sys
sys.argv = ['check.py'] + sys.argv[1:]
runpy.run_path('/src/tests/directory/check.py', run_name='__main__')"
