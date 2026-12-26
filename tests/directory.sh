#!/bin/sh
# Sign in with real servers in containers: Samba as an Active Directory domain controller, OpenLDAP, and Keycloak for single sign-on.
#   sh tests/directory.sh [PYTHON_IMAGE]
# Everybody in them is invented. The network, the volumes and the containers belong to this test and are removed at the end.
set -eu
export MSYS_NO_PATHCONV=1
ID=netmedic-directory-$$ PYTHON=${1:-python:3.13-slim}
ROOT=$(cd "$(dirname "$0")/.." && { pwd -W 2> /dev/null || pwd; })
trap 'docker rm -f "$ID-ad" "$ID-ldap" "$ID-sso" > /dev/null 2>&1 || true; docker volume rm "$ID-ad" "$ID-ldap" "$ID-sso" > /dev/null 2>&1 || true; docker network rm "$ID" > /dev/null 2>&1 || true' EXIT INT TERM
docker build -q -t netmedic-directory "$ROOT/tests/directory" > /dev/null
docker network create "$ID" > /dev/null
docker run -d --name "$ID-ldap" --network "$ID" --network-alias ldap1.example.test --hostname ldap1 -v "$ID-ldap:/tls" netmedic-directory sh /openldap.sh > /dev/null
docker run -d --name "$ID-ad" --network "$ID" --network-alias dc1.corp.example.test --hostname dc1 --cap-add SYS_ADMIN -v "$ID-ad:/tls" netmedic-directory sh /ad.sh > /dev/null          # Samba stores Windows permissions in the files, which needs SYS_ADMIN
docker run --rm -v "$ID-sso:/tls" netmedic-directory sh /certificates.sh /tls sso.example.test netmedic.example.test
docker run -d --name "$ID-sso" --network "$ID" --network-alias sso.example.test --user 0 -v "$ID-sso:/tls:ro" -v "$ROOT/tests/directory/keycloak.json:/opt/keycloak/data/import/office.json:ro" ${KEYCLOAK:-quay.io/keycloak/keycloak:26.4} \
    start-dev --import-realm --hostname=https://sso.example.test:8443 --https-certificate-file=/tls/sso.example.test.pem --https-certificate-key-file=/tls/sso.example.test.key > /dev/null
for c in ldap ad; do
    n=0
    until docker exec "$ID-$c" test -f /tmp/ready 2> /dev/null; do
        n=$((n + 1)); [ $n -lt 90 ] || { docker logs "$ID-$c" 2>&1 | tail -20; exit 1; }
        sleep 1
    done
done
run() { docker run --rm --network "$ID" -v "$ROOT:/src:ro" -v "$ID-ad:/tls-ad:ro" -v "$ID-ldap:/tls-ldap:ro" -v "$ID-sso:/tls-sso:ro" -e PYTHONDONTWRITEBYTECODE=1 "$@"; }
run "$PYTHON" python -c "
import socket, sys, time
for host, port in (('ldap1.example.test', 636), ('dc1.corp.example.test', 636), ('sso.example.test', 8443)):
    for _ in range(400):
        try:
            socket.create_connection((host, port), 2).close()
            break
        except OSError:
            time.sleep(0.25)
    else:
        sys.exit(host + ' does not answer')"
result=0
run "$PYTHON" python /src/tests/directory/check.py || result=1
run --network-alias netmedic.example.test "$PYTHON" python /src/tests/directory/check_sso.py || { result=1; docker logs "$ID-sso" 2>&1 | grep -vi " INFO " | tail -20; }
exit $result
