# Lifetime / borrow-checker pilot (2026-12-05)

Branch `analysis/borrow-2026-12-05` (local only) = develop `b5d77dc65b` + the analysis tooling. Two checkers were added:
- `escape-clang`, ported from the ClickHouse `nix` branch;
- `borrir`, from github:fzakaria/borrir `5ba6b2f5d7`.

## escape-clang

- Self-test: 8/8 rows pass (`.#analysis-escape-clang-selftest`).
- Full run: lifetime part 367/1544 first-party TUs compiled, 0 findings. Thread part: 9 TUs selected, 0 parsed cleanly, 0 findings.
- Coverage was 155/1544 before the include-root resolver and the GNU-dialect mapping (`c81c598986`).
- What still blocks the rest:
  - CMake-generated headers: `hip/hip_version.h` 202, `common/defines.h` 65, `rocprofiler-sdk/*version.h` 40, `aqlprofile*/version.h` 40.
  - External SDKs: absl 107, CUDA 157, comgr 41, fmt 24, amd-dbgapi 27.
  - Fixing these needs real CMake-configured compile DBs, not the synthetic one.
- 0 findings on 367 TUs is a valid result for those TUs: the same pipeline fires on every positive fixture row. It says nothing about the 1177 TUs that did not compile.

## borrIR (libhsakmt, C only)

- Self-test: 6/6 rows pass (`.#analysis-borrir-selftest`); three of the rows are pinned known false positives.
- Coverage:
  - 26 of 32 TUs checked.
  - 5 virtio TUs don't compile under clang: they call C11 `atomic_*` on non-`_Atomic` objects, which gcc accepts.
  - In `fmm.c`, borrIR's IR parser rejects `define internal { i64, i64 } @rbtree_key(...)` (a struct return type), so the file is unchecked.
- Diagnostics: 352 in total.

| class | count | sampled | verdict |
|---|---|---|---|
| E0004 write through readonly | 235 | class | Noise. String/`__FUNCTION__` constants passed to calls whose parameter has no `readonly`. Was 401 before `inferattrs`/`function-attrs`. |
| E0003 mutable aliasing | 43 | 4 | Noise: two field GEPs into the same array element. |
| E0007 owned heap leak | 43 | 11 | 1 real (`virtio_gpu_init`). The rest are: the NULL path after `malloc`; a store to an out-param or to context memory; a free done in a destroy helper (`hsaKmtDestroyEventCtx`); `fopen`/`opendir` without a known closer. |
| W0001 provenance lost | 25 | class | `inttoptr` from `PORT_UINT64_TO_VPTR` handles. Expected and not a bug. |
| E0008 CFG-merge conflict | 3 | 3 | `hsakmt_convert_queue_ids`: false positive, because the freed branch returns NULL. `virtio_gpu_init`: the same false-positive shape. `vhsakmt_vm_start`: true to the IR but intended, see below. |

### Finding: `virtio_gpu_init()` leaks `reqbuf` when shmem init fails

- **Location:** `projects/rocr-runtime/libhsakmt/src/virtio/virtio_gpu.c:116-126` (develop `b5d77dc65b`).
- `vgdev->reqbuf = calloc(1, SHMEM_SZ)` (320 KiB) succeeds. If `virtio_gpu_shmem_init()` then fails, the error path frees `vgdev` but not `vgdev->reqbuf`.
- `virtio_gpu_close()` frees `reqbuf` on the normal path.
- **Fix:** add `free(vgdev->reqbuf);` before `free(vgdev);` in that branch.
- Found by borrIR (E0007) and confirmed by reading the code. It is not in any upstream PR.
- Nothing has been filed; that needs the user's OK.

### Notes

- **`vhsakmt_vm_start()`** (`hsakmt_virtio_vm.c:28-34`) returns a pointer that it has just freed. It looks deliberate: the value is used as an address hint in `hsakmt_virtio_openclose.c:33`, and it is never dereferenced. The pointer value is still indeterminate after `free()` in ISO C. This is worth a comment, not a fix.
- **`-Wpadded` and gcc:** `hsakmt_virtio_proto.h:40-41` turns `-Wpadded` into an error with a pragma, but `_memory_req_map_to_GPU_nodes_args` (line 396) has 4 bytes of padding before `NumberOfNodes`. gcc 15 rejects the same pattern in a test file. This is not yet checked against the real virtio CMake build.

## borrIR enhancement candidates (from this pilot)

1. **C++ `new`/`delete`:** add `@_Znwm`, `@_Znam` and the nothrow/align variants to the allocator table in `build_callee_table()` (`crates/borrir-core/src/checker.rs`), and `@_ZdlPv`, `@_ZdlPvm`, `@_ZdaPv`, `@_ZdaPvm` and the align variants to the free table. Optionally add a `new[]`/`delete` mismatch class. The parser already accepts `invoke`/`landingpad`/`resume`.
2. **Escape as ownership transfer:** a store into non-local memory, or passing the pointer to a call that isn't `readonly`, should end ownership tracking instead of reporting E0007. Without this, C++ RAII (handing the pointer to a `unique_ptr` constructor) would be all noise, and it is already the largest E0007 class in C.
3. **NULL-path refinement:** after `icmp eq ptr %p, null` + `br`, the root is dead on the null edge. This removes the commonest C false positive in E0007 and E0008.
4. **Parser:** accept literal struct return types (`define ... { i64, i64 } @f`).

## borrIR refinements (pinned)

The candidates above, plus fixes for what the first re-runs showed, were developed on `randomizedcoder/borrir` branch `feat/c-ownership-refinements`. They are now merged upstream: fzakaria/borrir#2 (rebased onto #1 by the maintainer, with review fixes) and #3 (phi liveness). The flake pins upstream `main` by full rev `83aa4a7ea86f`; the `flake.lock` narHash matches `nix flake prefetch`. Each commit is test-first (a failing table row, then the fix). `nix flake check` passes in the borrir repo.

| borrir commit | change |
|---|---|
| `1cdeb58` | parse `define ... { i64, i64 } @f(...)`; `fmm.c` is now checked |
| `f363335` | allocator table: `new`/`delete` (sized, aligned, nothrow), `strdup`/`strndup`, `realloc` (frees arg 0, returns a new allocation), `fclose`, `closedir` |
| `efcfed1` | NULL paths: heap roots start as "nothing owned"; the NULL edge of `icmp eq/ne ptr %p, null` sets it back; a failed `realloc` returns ownership of the old pointer |
| `cfaa75c` | a store into caller/global/unknown memory hands ownership off; `--escape-on-call` does the same for a call parameter that may capture |
| `741b476` | a heap object stored inside an owned heap object follows it: escapes with it, is fine if it is returned, leaks if it is freed |
| `62d4599` | a `ret` block with only phis before it is checked once per incoming edge |
| `267ed1b` | the NULL test of `phi [alloc], [null]` refines that allocation |
| `2bfa6ad` | `free(p); p = calloc(...)` then `free(p)` after the merge is not a double free (dropped upstream; it also hid a real double free through a `select`) |
| `9ffa2f1` | a field GEP does not conflict with the borrow it derives from (E0003); `--assume-external-reads`: a pointer passed to a function only declared in the TU is a read, unless the parameter is `writeonly` (E0004) |

libhsakmt, `.#analysis-borrir` (27 of 32 TUs; the 5 virtio TUs that fail are the clang `atomic_*` issue above):

| run | E0004 | E0003 | E0007 | W0001 | E0008 | E0002 | E0006 | E0000 | total |
|---|---|---|---|---|---|---|---|---|---|
| upstream `5ba6b2f` (26 TUs) | 235 | 43 | 43 | 25 | 3 | – | – | 3 | 352 |
| + struct return (27 TUs) | 265 | 70 | 57 | 58 | 3 | 1 | 1 | – | 455 |
| + NULL paths | 265 | 70 | 32 | 58 | 2 | 2 | 1 | – | 430 |
| + escape, containment, per-edge return | 265 | 70 | 5 | 58 | – | 2 | 1 | – | 401 |
| + phi NULL test, merged free | 265 | 70 | 4 | 58 | – | 1 | 1 | – | 399 |
| + reborrow, external reads (fork `9ffa2f1`) | 2 | 4 | 4 | 58 | – | 1 | 1 | – | 70 |
| upstream `7948c8a` (#1 + #2 merged) | 2 | 13 | 5 | 58 | 1 | 2 | 19 | – | 100 |
| + phi operands live on their edge (#3, `83aa4a7`, pinned) | 2 | 4 | 5 | 58 | 1 | 2 | 1 | – | 73 |

Every E0007 that a step removed was checked against the source. The `virtio_gpu_init` reqbuf leak is still reported at every step.

- `7948c8a` adds 27 E0003/E0006 against the fork. A loan created inside a loop was live before the loop, because liveness counted a phi operand at the phi's block. #3 fixes that.
- The 3 extra findings at `83aa4a7` come from dropping `2bfa6ad`. In `hsakmt_fmm_register_graphics_handle`, `free(buf); buf = calloc(...)` on one path, then `free(buf)` after the merge, gives an E0002, an E0008 and an E0007 for the new buffer. The selftest pins this as a known false positive (`@regrow`) until upstream checks a freed phi per incoming edge.

### What is left at `9ffa2f1` (12 errors, 58 warnings; `83aa4a7` adds the 3 `@regrow`-pattern findings above)

- **E0007 (4):**
  - 3 real leaks:
    - `virtio_gpu_init` reqbuf (above);
    - `topology_create_temp_cpu_cache_list` (`topology.c:1196`);
    - `hsakmt_fmm_init_process_apertures` (`fmm.c:3976-4065`).
    The last two are described below.
  - 1 false positive: `hsakmt_fmm_register_graphics_handle` tests `obj` for NULL twice. borrIR does not correlate the two branches, so it follows the infeasible "NULL, then non-NULL" path, on which `metadata` was never stored.
- **E0002 (1):** `vhsakmt_vm_start` returns a freed pointer as an address hint (see Notes).
- **E0003 (4), E0006 (1), E0004 (2):** pointers used as address values (`start` and `start + size - 1` passed to `vm_create_and_init_area`); a readonly parameter passed on to a local function that does not have `readonly`; array loops in `hsakmt_fmm_init_process_apertures`. Not triaged further.
- **W0001 (58):** `inttoptr` from `PORT_UINT64_TO_VPTR`. Expected and informational.

### Finding: `topology_create_temp_cpu_cache_list()` OOM path

- **Location:** `projects/rocr-runtime/libhsakmt/src/topology.c:1194-1199` (develop `f9ba3e03d5`).
- **What happens:**
  - When `this_cpu->cache_prop = calloc(...)` fails, the function jumps to `exit`.
  - `*temp_cpu_ci_list` stays NULL. Neither the list nor the `cache_prop` arrays of the CPUs already read are freed.
  - The function returns those CPUs' cache count.
  - When that count is non-zero, `topology_get_cpu_cache_props()` reads `cpu_ci_list->len` (`topology.c:1249`) with `cpu_ci_list == NULL`.
- **Fix:** call `topology_destroy_temp_cpu_cache_list()` and return 0.
- Found by borrIR (E0007) and confirmed by reading the code.

### Finding: `hsakmt_fmm_init_process_apertures()` early-exit leak

- **Location:** `projects/rocr-runtime/libhsakmt/src/fmm.c:3976-4065` (develop `f9ba3e03d5`).
- **What happens:**
  - The function only stores `gpu_mem` in `fmm_ctx->gpu_mem` after the node loop.
  - The loop's three `goto gpu_mem_init_failed` exits (node props lookup, DRM render device open, peer-array calloc) reach `hsakmt_fmm_destroy_process_apertures()` with it unset.
  - So `gpu_mem` and the `usable_peer_id_array`s already allocated are not freed.
  - The DRM fds are cached in `fmm_ctx->drm_render_fds` and are not part of this leak.
- **Fix:** store `gpu_mem` in fmm_ctx right after the calloc, and keep `gpu_mem_count` in step.
- Found by borrIR (E0007) and confirmed by reading the code.

### Next for borrIR

- Correlate repeated NULL tests of the same SSA pointer.
- Treat pointer-sized address arithmetic passed by value as a non-borrow.
- Extend the driver to C++ TUs, now that `new`/`delete` and escape-on-call exist.

## Wider C coverage (2026-12-06)

- **libhsakmt: 32 of 32 TUs** (was 27). The 5 virtio TUs call C11 `atomic_*` on plain objects, which gcc accepts and clang rejects. The driver retries such a TU with `drivers/gnu-atomics.h`.
- **Other C code: 35 of 39 TUs**, new target `.#analysis-borrir-c` (amdsmi, the OpenCL ICD loader, rccl, rocprofiler-register, rocprofiler-sdk, rocprofiler-systems). The 4 that fail:
  - `icd_linux_envvars.c`, `rocprofiler_register.c` and rccl `api_trace.c` need CMake-generated or installed headers;
  - `icd_dispatch.c` does not match the OpenCL headers the include resolver finds.

| target (borrIR `83aa4a7`) | E0002 | E0003 | E0004 | E0006 | E0007 | E0008 | W0001 | total |
|---|---|---|---|---|---|---|---|---|
| `analysis-borrir` | 3 | 4 | 2 | 1 | 7 | 1 | 92 | 110 |

Two borrIR changes not yet upstream (heap field reloads, and merged pointers per incoming edge) take the total from 110 to 107. All 3 are false positives.

None of the findings in the 5 newly checked libhsakmt TUs is a new bug:

- **E0007, libhsakmt:**
  - `vhsaKmtRegisterGraphicsHandleToNodesExt`: real. Two early returns skip `free(req)`. ROCm/rocm-systems#14965 already fixes both.
  - `vhsakmt_deregister_userptr_non_svm`: false positive. The array is freed if it is non-NULL.
- **E0002, `vhsakmt_device_init`:** false positive. `free(dev); dev = NULL; return dev;`.
