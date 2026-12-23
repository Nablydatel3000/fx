#!/bin/bash
set -euo pipefail
umask 022
cd "$(dirname "$0")"
base=${DESTDIR:-}
root=$base/opt/forex-longterm
unit=$base/etc/systemd/system/forex-longterm.service
bin=$base/usr/local/bin
if [[ -z "$base" ]]; then
 [[ $EUID = 0 ]]
 if systemctl is-active --quiet forex-longterm.service; then echo 'Stop researcher first'; exit 1; fi
fi
/usr/bin/python3 -B -m unittest test_fx
for path in "$unit" "$bin"/forex-longterm-{start,stop,status,report}; do
 if [[ -e "$path" || -L "$path" ]]; then
  [[ ! -L "$path" ]] && grep -q 'Offline EURUSD long-term M1 research' "$path" || exit 2
 fi
done
[[ ! -e "$root/current" || -L "$root/current" ]]
mkdir -p "$root" "$(dirname "$unit")" "$bin"
id=$(sha256sum *.py *.md *.service install.sh | sha256sum | cut -c1-16)
release=$root/$id
if [[ ! -d "$release" ]]; then
 tmp=$(mktemp -d "$root/build.XXXXXX")
 install -m644 *.py *.service *.md "$tmp/"
 install -m755 install.sh "$tmp/"
 chmod 755 "$tmp"
 mv -T "$tmp" "$release"
fi
link=$(mktemp -d "$root/switch.XXXXXX")
ln -s "$id" "$link/current"
mv -Tf "$link/current" "$root/current"
rmdir "$link"
install -m644 forex-longterm.service "$unit"
for cmd in start stop status report; do
 dest=$bin/forex-longterm-$cmd
 { echo '#!/bin/sh'; echo '# Offline EURUSD long-term M1 research'
 if [[ $cmd = report ]]; then echo 'exec cat /var/lib/forex-longterm/report.json'
 else echo "exec systemctl $cmd forex-longterm.service"; fi
 } > "$dest"
 chmod 755 "$dest"
done
if [[ -z "$base" ]]; then systemctl daemon-reload; fi
echo "$release"
