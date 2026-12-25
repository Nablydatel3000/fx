#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
python3 -B -m unittest test_fx test_ops
tar --sort=name --mtime=@0 --owner=0 --group=0 -czf "${1:-/tmp/forex-longterm.tar.gz}" --transform='s,^,forex_longterm/,' *.py *.md *.service *.sh
