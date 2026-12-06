#!/usr/bin/env bash
# Run as `bash mksysfs.sh <root>` (the nix sandbox has no /usr/bin/env).
# Fake /sys trees for test_cpu_cache_list.c: node0 with cpu0..cpu2, one cache
# each, at <root>; the same at <root>/nocache except cpu1 has no cache entries.
set -euo pipefail
mk() {
local root=$1 nocache=$2
for c in 0 1 2; do
  d=$root/sys/devices/system/node/node0/cpu$c/cache/index0
  if [ "$c" = "$nocache" ]; then
    mkdir -p "$root/sys/devices/system/node/node0/cpu$c/cache"; continue
  fi
  mkdir -p "$d"
  echo $c > "$d/shared_cpu_list"; echo 1 > "$d/level"; echo Data > "$d/type"
  echo 32K > "$d/size"; echo 64 > "$d/coherency_line_size"
  echo 8 > "$d/ways_of_associativity"; echo 1 > "$d/physical_line_partition"
  printf '%x\n' $((1 << c)) > "$d/shared_cpu_map"
done
echo 0-2 > "$root/sys/devices/system/node/node0/cpulist"
}
mk "$1" none
mk "$1/nocache" 1
