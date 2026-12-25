#!/bin/sh
# Install netmedic for every user:      sudo ./install.sh
# Install for yourself, without root:   PREFIX=~/.local ./install.sh
# Remove it again:                      sudo ./install.sh --uninstall
set -eu
cd "$(dirname "$0")"
prefix=${PREFIX:-/usr/local}
bin="$prefix/bin/netmedic"
comp="$prefix/share/bash-completion/completions/netmedic"

if [ "${1:-}" = "--uninstall" ]; then
    rm -f "$bin" "$comp"
    echo "removed $bin"
    exit 0
fi
python3 -c 'import sys; sys.exit(sys.version_info < (3, 8))' 2>/dev/null || {
    echo "netmedic needs Python 3.8 or newer" >&2
    exit 1
}
[ -f dist/netmedic ] || ./build.sh
mkdir -p "$(dirname "$bin")" "$(dirname "$comp")" 2>/dev/null || true
[ -w "$(dirname "$bin")" ] || { echo "cannot write to $prefix/bin: use sudo, or PREFIX=~/.local" >&2; exit 1; }
install -m 755 dist/netmedic "$bin"
"$bin" completion > "$comp"
echo "installed $("$bin" --version) to $bin"
case ":$PATH:" in *":$prefix/bin:"*) ;; *) echo "note: $prefix/bin is not in your PATH" ;; esac
