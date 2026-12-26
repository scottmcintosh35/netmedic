#!/bin/sh
# The domain controller dc1.corp.example.test. Passwords are only for this test.
set -eu
P=Test-only-7531
mkdir -p /tls; sh /certificates.sh /tls dc1.corp.example.test
samba-tool domain provision --realm=CORP.EXAMPLE.TEST --domain=CORP --server-role=dc --dns-backend=SAMBA_INTERNAL --adminpass="$P" --option="tls enabled = yes" \
    --option="tls keyfile = /tls/dc1.corp.example.test.key" --option="tls certfile = /tls/dc1.corp.example.test.pem" --option="tls cafile = /tls/ca.pem" > /tmp/provision.txt 2>&1 || { tail -20 /tmp/provision.txt; exit 1; }
samba-tool domain passwordsettings set --complexity=off --min-pwd-age=0 --account-lockout-threshold=0 > /dev/null
user() { samba-tool user create "$@" > /dev/null; }
user netmedic-reader "$P" --description="reads the directory for NetMedic"
user sam "$P" --given-name=Sam --surname=Miller
user tess "$P" --given-name=Tess --surname=Tester
user olga "$P" --given-name=Olga --surname=Outside
user dora "$P"; samba-tool user disable dora
user emil "$P"; samba-tool user setexpiry emil --days=0 > /dev/null
user mara "$P" --must-change-at-next-login
user "o'neil" "$P"
for g in IT-Support Tier1 Tier0 Loop-A Loop-B Network-Admins; do samba-tool group add "$g" > /dev/null; done
samba-tool group add Newsletter --group-type=Distribution > /dev/null
samba-tool group addmembers Tier0 "sam,dora,emil,mara,o'neil" > /dev/null
samba-tool group addmembers Tier1 Tier0 > /dev/null                                  # sam -> Tier0 -> Tier1 -> IT-Support
samba-tool group addmembers IT-Support Tier1 > /dev/null
samba-tool group addmembers Network-Admins tess > /dev/null
samba-tool group addmembers IT-Support tess > /dev/null
samba-tool group addmembers Newsletter olga > /dev/null
echo ready > /tmp/ready
exec samba --foreground --no-process-group
