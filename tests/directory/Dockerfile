# Real directory servers with invented people, only for tests: Samba as an Active Directory domain controller, and OpenLDAP.
FROM debian:13-slim
RUN export DEBIAN_FRONTEND=noninteractive; apt-get update -qq && apt-get install -y -qq --no-install-recommends samba samba-ad-dc samba-ad-provision samba-dsdb-modules samba-vfs-modules winbind krb5-config ldb-tools slapd ldap-utils openssl python3 > /dev/null && rm -rf /var/lib/apt/lists/* /etc/samba/smb.conf /var/lib/ldap/* /etc/ldap/slapd.d/*
COPY ad.sh openldap.sh certificates.sh /
