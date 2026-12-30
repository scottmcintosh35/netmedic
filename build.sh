#!/bin/sh
# Build dist/netmedic: the whole toolkit as one executable file.
set -eu
cd "$(dirname "$0")"
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
mkdir -p "$stage/netmedic" dist
cp -r netmedic/*.py netmedic/*.json netmedic/*.yaml netmedic/*.gz netmedic/webui "$stage/netmedic/"
cp netmedic/__main__.py "$stage/__main__.py"
python3 -m zipapp "$stage" -c -p '/usr/bin/env python3' -o dist/netmedic
chmod 755 dist/netmedic
echo "built dist/netmedic ($(wc -c < dist/netmedic) bytes)"
