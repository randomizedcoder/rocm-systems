#!/usr/bin/env bash
# build.sh <libhsakmt dir> <test.c> <out>
# Compiles the test (which #includes a libhsakmt .c) and links it. Symbols the
# test never reaches but the included file references get abort() stubs,
# generated from the linker's undefined-reference list.
set -euo pipefail
lib=$1; test=$2; out=$3
here=$(cd "$(dirname "$0")" && pwd)
drm=$(pkg-config --cflags libdrm libdrm_amdgpu)
inc="-I$here -I$lib/src -I$lib/include -I$lib/include/hsakmt -I$lib/include/hsakmt/linux -I$lib/include/impl $drm"
cflags="-std=gnu11 -g -O0 -fsanitize=address,undefined -fno-omit-frame-pointer -w"
obj=$out.o; stubs=$out.stubs.c
gcc $cflags $inc -c "$test" -o "$obj"
: > "$stubs"
for _ in 1 2 3; do
  if gcc $cflags "$obj" "$stubs" -o "$out" -lpthread 2> "$out.link.log"; then
    exit 0
  fi
  grep -o "undefined reference to \`[^']*'" "$out.link.log" | sed "s/.*\`//; s/'//" | sort -u |
    while read -r s; do echo "void $s(void) { __builtin_trap(); }"; done >> "$stubs"
  sort -u -o "$stubs" "$stubs"
done
cat "$out.link.log" >&2; exit 1
