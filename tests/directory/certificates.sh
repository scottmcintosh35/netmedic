#!/bin/sh
# An authority of our own, and a certificate for each server name: certificates.sh FOLDER NAME...
set -eu
cd "$1"; shift
[ -f ca.pem ] || openssl req -x509 -newkey rsa:2048 -nodes -days 30 -subj "/O=Example/CN=Example Test Authority" -keyout ca.key -out ca.pem 2> /dev/null
for name in "$@"; do
    openssl req -newkey rsa:2048 -nodes -subj "/CN=$name" -keyout "$name.key" -out "$name.csr" 2> /dev/null
    printf 'subjectAltName=DNS:%s\n' "$name" > "$name.ext"
    openssl x509 -req -in "$name.csr" -CA ca.pem -CAkey ca.key -CAcreateserial -days 30 -extfile "$name.ext" -out "$name.pem" 2> /dev/null
done
chmod 600 ./*.key; chmod 644 ./*.pem
