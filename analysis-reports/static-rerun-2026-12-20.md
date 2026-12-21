# Static-analysis re-run, 2026-12-20

The analysis flake (`nix/static-analysis` → `nix/borrir-fork-pin` →
`nix/borrir-coverage`), cherry-picked unchanged onto develop `7f4b45a800`
(1024 commits after the previous base `b5d77dc65b`). The same five targets
ran on both trees and the findings were diffed by file, check, function and
message, ignoring line numbers and LLVM register names.

```
nix build .#analysis-borrir .#analysis-borrir-c .#analysis-escape-clang \
          .#analysis-clang-analyzer .#analysis-gcc-analyzer
```

| Tool | Units | b5d77dc65b → 7f4b45a800 | Net new |
|---|---|---|---|
| borrIR, libhsakmt | 32/32 | 110 → 110 | 0 (3 differ only by IR register name) |
| borrIR, other C | 35/39 | 62 → 62 | 0 |
| clang-analyzer | 1544 → 1552 | 209 → 198 | 0 |
| gcc-analyzer | 1540/1544 → 1547/1552 | 43 → 41 | 1 located, 3 without a location |
| escape-clang | 367 → 380 of ~1550 parse | 0 → 0 | 0 |

## The new findings

- `projects/rccl/plugins/profiler/inspector/json.cc:78`, gcc
  `-Wanalyzer-fd-leak` on `open(outfile, flags)`: false positive. Every
  path after the open either closes the fd (`jsonAbandon`) or hands it to
  `fdopen`, whose failure also closes it.
- Three `use of uninitialized value '<unknown>'` from gcc with no source
  location, in `rdc/rdci/src/RdciFieldGroupSubSystem.cc` (2) and
  `rdc/rdc_libs/rdc/src/RdcRocrLib.cc` (1). Fourteen of the same kind are in
  the baseline; not investigated.

No new defects.

## Why so little

Most of the 1024 commits are C++, and the tools barely see it:

- borrIR checks C only (about 70 files).
- escape-clang requires a TU to compile cleanly; 1172 of 1552 do not
  (missing third-party and generated headers, C++17 forced on C++20 code,
  include-root collisions, un-hipified rccl sources).
- clang-analyzer counts a TU as analysed even when it fails to parse, so its
  `failed=0` overstates coverage; the same parse failures apply to it.

Raising that parse rate is the follow-up (`nix/analysis-coverage`).

## Coverage pass (`nix/analysis-coverage`)

Changes to the compile DB and drivers:

- More provisioned headers (abseil, fmt, rdma-core, sqlite, libcap, yaml-cpp,
  zlib, ffmpeg, X11/GL, comgr, libnl3).
- Stubs for `configure_file()` headers (`drivers/configure_stubs.py`),
  searched last so they never shadow a real header.
- Synthetic TUs default to C++20; `-I` roots ordered nearest-first; a dir
  holding an extensionless std-header name (rocr-runtime's `format` script)
  goes on `-iquote`.
- CMake-configured projects (now rocdbgapi) have their sandbox paths mapped
  to the store, so their entries are no longer dropped.
- clang-analyzer driver moved to `drivers/clang-analyzer.py`: a TU that fails
  to parse is counted as failed and listed in `coverage.txt`.
- `.#analysis-drivers-test` runs the drivers' table-driven unit tests.

| Tool | Before | After |
|---|---|---|
| first-party TUs | 1552 | 1594 |
| escape-clang / clang-analyzer, TUs parsed | 380 | 731 |
| clang-analyzer findings | 198 | 6176 |
| gcc-analyzer findings | 41 | 439 |
| borrIR / borrIR-C | unchanged | unchanged |

Most of the new volume is two classes in rocdbgapi headers, repeated per TU:
`optin.core.EnumCastOutOfRange` in `utils.h` (flag enums, about 4150) and
gcc's `use of uninitialized value '<unknown>'` in `logging.h` templates
(about 380). The remaining newly reported findings are being triaged
separately.

Still failing to parse: mostly un-hipified rccl sources (cuda.h), HIP-syntax
`.cpp` files that need `-x hip`, and generated headers that have no `.in`
template.
