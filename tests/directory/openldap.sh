#!/bin/sh
# OpenLDAP as ldap1.example.test: LDAPS on 636 and StartTLS on 389
set -eu
P=Test-only-7531 B=dc=example,dc=test
mkdir -p /tls /run/slapd /var/lib/ldap; sh /certificates.sh /tls ldap1.example.test
cat > /tmp/slapd.conf << C
include /etc/ldap/schema/core.schema
include /etc/ldap/schema/cosine.schema
include /etc/ldap/schema/nis.schema
include /etc/ldap/schema/inetorgperson.schema
modulepath /usr/lib/ldap
moduleload back_mdb
TLSCACertificateFile /tls/ca.pem
TLSCertificateFile /tls/ldap1.example.test.pem
TLSCertificateKeyFile /tls/ldap1.example.test.key
database mdb
directory /var/lib/ldap
suffix "$B"
rootdn "cn=admin,$B"
rootpw $P
access to attrs=userPassword by anonymous auth by * none
access to * by dn.exact="cn=reader,$B" read by * none
C
person() { printf 'dn: uid=%s,ou=people,%s\nobjectClass: inetOrgPerson\nobjectClass: posixAccount\nobjectClass: shadowAccount\nuid: %s\ncn: %s\nsn: x\nuidNumber: %s\ngidNumber: %s\nhomeDirectory: /none\nmail: %s@mail.example.test\nuserPassword: %s\n%s\n\n' "$1" "$B" "$1" "$2" "$3" "$4" "$1" "$P" "${5:-shadowMin: 0}"; }
group() { printf 'dn: cn=%s,ou=groups,%s\nobjectClass: groupOfNames\ncn: %s\nmember: %s\n\n' "$1" "$B" "$1" "$2"; }
{
    printf 'dn: %s\nobjectClass: dcObject\nobjectClass: organization\ndc: example\no: Example\n\n' "$B"
    for o in people groups; do printf 'dn: ou=%s,%s\nobjectClass: organizationalUnit\nou: %s\n\n' "$o" "$B" "$o"; done
    printf 'dn: cn=reader,%s\nobjectClass: organizationalRole\nobjectClass: simpleSecurityObject\ncn: reader\nuserPassword: %s\n\n' "$B" "$P"
    person sam "Sam Miller" 2001 3001; person tess "Tess Tester" 2002 3002; person olga "Olga Outside" 2003 3003; person emil "Emil Ended" 2004 3001 "shadowExpire: 100"; person 'star*' "Star" 2005 3001
    group inner "uid=sam,ou=people,$B"; group middle "cn=inner,ou=groups,$B"; group support "cn=middle,ou=groups,$B"; group loop-a "cn=loop-b,ou=groups,$B"; group loop-b "cn=loop-a,ou=groups,$B"
    printf 'dn: cn=unix-admins,ou=groups,%s\nobjectClass: posixGroup\ncn: unix-admins\ngidNumber: 4000\nmemberUid: tess\n\n' "$B"
    printf 'dn: cn=staff,ou=groups,%s\nobjectClass: posixGroup\ncn: staff\ngidNumber: 3002\n\n' "$B"
    printf 'dn: cn=ring,ou=groups,%s\nobjectClass: groupOfNames\ncn: ring\nmember: cn=ring,ou=groups,%s\nmember: uid=olga,ou=people,%s\nmember: cn=loop-a,ou=groups,%s\n\n' "$B" "$B" "$B" "$B"
} > /tmp/people.ldif
slapadd -f /tmp/slapd.conf -l /tmp/people.ldif
echo ready > /tmp/ready
exec slapd -f /tmp/slapd.conf -h "ldap:/// ldaps:///" -d 0
