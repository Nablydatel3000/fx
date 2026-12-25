#!/bin/bash
# Explicit opt-in on a separate QA host. NOT run on a production VPS by this task.
set -euo pipefail
if [[ $# != 3 ]]; then
  echo 'Usage: probe-cgroup.sh FOREX4_DIR INPUT_ARCHIVE NEW_OUTPUT_DIR' >&2
  exit 2
fi
research_dir=$(realpath "$1")
archive_file=$(realpath "$2")
output_dir=$(realpath -m "$3")
[[ ! -e "$output_dir" ]] || { echo 'Output directory must be new' >&2; exit 2; }
mkdir -p "$output_dir"
# Does not touch existing services, install files or launch a full queue.
sudo systemd-run --unit="forex4-interactions-probe-$(date +%s)" --collect --wait --pipe \
  --working-directory="$research_dir" --property=CPUQuota=30% \
  --property=MemoryMax=350M --property=MemorySwapMax=0 --property=Nice=19 \
  --property=TasksMax=8 --setenv=OPENBLAS_NUM_THREADS=1 --setenv=OMP_NUM_THREADS=1 \
  /usr/bin/python3 -B -m interactions.experiment "$archive_file" "$output_dir" --probe
# memory samples include current/peak of the actual transient cgroup.
