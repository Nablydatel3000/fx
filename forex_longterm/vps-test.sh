#!/bin/bash
# Non-root SSH account. No installation, approval, SMTP access or research service.
set -euo pipefail
[[ $EUID != 0 ]] || { echo 'Run as the SSH user, without sudo. Only systemd-run needs sudo.' >&2; exit 1; }
file=$(realpath "${1:?archive required}")
[[ -r "$file" && -f "$file" && -f /sys/fs/cgroup/cgroup.controllers ]]
[[ $(awk '/^MemAvailable:/{print $2}' /proc/meminfo) -ge 524288 ]]
[[ $(df -Pk /tmp | awk 'END{print $4}') -ge 409600 ]]
cd "$(dirname "$0")"
if systemctl is-active --quiet forex-longterm.service; then echo 'Research already active'; exit 1; fi
# Use a unique unit name within systemd to reject concurrent probes.
exec sudo systemd-run --unit=forex-longterm-benchmark --collect --wait --pipe \
  --uid="$(id -u)" --gid="$(id -g)" --working-directory="$PWD" \
  -p CPUQuota=30% -p Nice=19 -p MemoryMax=350M -p MemorySwapMax=0 \
  -p TasksMax=4 -p IOSchedulingClass=idle -p NoNewPrivileges=yes \
  -p PrivateNetwork=yes -p ProtectSystem=strict -p ReadWritePaths=/tmp \
  -p RuntimeMaxSec=45min -p TimeoutStopSec=45s -p UMask=0077 \
  /usr/bin/python3 -B benchmark.py "$file" --strict
