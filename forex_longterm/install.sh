#!/bin/bash
set -euo pipefail
umask 022
archive=""
if [[ $# -gt 0 ]]; then
 archive=$(realpath "$1")
 [[ $(sha256sum "$archive" | cut -d' ' -f1) = 0871ee9decd05917ec1abca7bf7e592995d5fb180944f1f0221425b5aaab711c ]] || { echo "Archive hash mismatch"; exit 2; }
fi
cd "$(dirname "$0")"
base=${DESTDIR:-}
root=$base/opt/forex-longterm
unit=$base/etc/systemd/system/forex-longterm.service
bin=$base/usr/local/bin
if [[ -z "$base" ]]; then
 [[ $EUID = 0 ]]
 if systemctl is-active --quiet forex-longterm.service; then echo 'Stop researcher first'; exit 1; fi
fi

for path in "$unit" "$bin"/forex-longterm-{start,stop,status,report,mail-test}; do
 if [[ -e "$path" || -L "$path" ]]; then
  [[ ! -L "$path" ]] && grep -q 'Offline EURUSD long-term M1 research' "$path" || exit 2
 fi
done
[[ ! -e "$root/current" || -L "$root/current" ]]
mkdir -p "$root" "$(dirname "$unit")" "$bin"
group=$(id -gn)
if [[ -z "$base" ]]; then
 group=forex-longterm-data
 getent group "$group" >/dev/null || groupadd --system "$group"
fi
if [[ -n "$archive" ]]; then
 data=$root/data/FxPro_EURUSD_M1.zip
 install -d -m750 -g "$group" "$root/data"
 if [[ -e "$data" ]]; then
  cmp -s "$archive" "$data" || { echo "Existing archive differs"; exit 2; }
 else
  install -m640 -g "$group" "$archive" "$data"
 fi
fi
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
for cmd in start stop status report mail-test; do
 dest=$bin/forex-longterm-$cmd
 { echo '#!/bin/sh'; echo '# Offline EURUSD long-term M1 research'
 if [[ $cmd = report ]]; then echo 'exec cat /var/lib/forex-longterm/report.json'
 elif [[ $cmd = mail-test ]]; then echo "exec systemd-run --unit=forex-longterm-mail-test --collect --wait --pipe -p DynamicUser=yes -p EnvironmentFile=/etc/forex-mail.env -p CPUQuota=30% -p Nice=19 -p MemoryMax=350M -p MemorySwapMax=0 -p RuntimeMaxSec=90s /usr/bin/python3 -B /opt/forex-longterm/current/mailer.py"
 else echo "exec systemctl $cmd forex-longterm.service"; fi
 } > "$dest"
 chmod 755 "$dest"
done
if [[ -z "$base" ]]; then systemctl daemon-reload; fi
echo "$release"
