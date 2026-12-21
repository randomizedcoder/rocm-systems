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
- clang-analyzer and gcc-analyzer count a TU as analysed even when it fails
  to parse (gcc excludes only timeouts), so their `failed=0` overstates
  coverage; the same parse failures apply to both.

Raising that parse rate is the follow-up (`nix/analysis-coverage`).

## Coverage pass (`nix/analysis-coverage`)

Changes to the compile DB and drivers:

- More provisioned headers (abseil, fmt, rdma-core, sqlite, libcap, yaml-cpp,
  zlib, ffmpeg, X11/GL, comgr, libnl3).
- Stubs for `configure_file()` headers (`drivers/configure_stubs.py`),
  searched last so they never shadow a real header.
- Synthetic DB generator moved out of nix into `drivers/synthetic_db.py`.
  TUs default to C++20 (C to C11); `-I` roots are ordered nearest-first; a
  dir holding a header named like a standard one goes on `-iquote`, so it
  cannot shadow the system header. Two cases: rocr-runtime's extensionless
  `format` script (`<format>`) and hsa-runtime's `core/inc/signal.h`
  (`<signal.h>`, via gtest's `<sys/wait.h>`; 59 rocr TUs).
- CMake-configured projects (now rocdbgapi) have their sandbox paths mapped
  to the store, so their entries are no longer dropped.
- clang-analyzer and gcc-analyzer share one driver core
  (`drivers/firstparty.py`):
  - a TU that does not compile is counted as failed, with its reason in
    `coverage.txt`;
  - both use the missing-header resolver;
  - findings are counted once per (location, check), not once per including
    TU, and findings located outside the tree (libstdc++) are left out;
  - jobs are capped by available memory and each runs under `ulimit -v`
    (`ANALYZER_MEM_GB`, default 6; `ANALYZER_MEM_SHARE`, default 0.5). gcc
    `-fanalyzer` needs several GB on a large C++ TU, and one job per core
    exhausted a 125 GB host.
- `.#analysis-drivers-test` runs the drivers' table-driven unit tests.

| | Before | After |
|---|---|---|
| first-party TUs | 1552 | 1594 |
| escape-clang / clang-analyzer, TUs analysed | 380 | 784 |
| gcc-analyzer, TUs analysed | not measured | 704 |
| clang-analyzer findings (unique location + check) | 198 lines | 1752 |
| gcc-analyzer findings (unique location + check) | 41 lines | 288 |
| borrIR / borrIR-C | unchanged | unchanged |

"Before" counts are raw diagnostic lines; a header finding was counted once
per including TU. Raw lines in this run: clang 6258 (139 in libstdc++), gcc
1679 (260 outside the tree).

gcc-analyzer failures: 816 compile errors, 41 over the per-job memory limit,
33 timeouts. Largest classes: clang `security.insecureAPI` (544),
`alpha.deadcode.UnreachableCode` (307), `alpha.cplusplus.IteratorRange` (295);
gcc `use-of-uninitialized-value` (204, mostly rocdbgapi `logging.h`
templates). 68 clang findings are in rocr's `rocrtst` test suites, which
the first-party filter does not exclude. The remaining findings are being
triaged separately.

Still failing to compile: mostly un-hipified rccl sources (cuda.h), HIP-syntax
`.cpp` files that need `-x hip`, Windows-only sources (rocr `dxg/`), and
generated headers that have no `.in` template.
