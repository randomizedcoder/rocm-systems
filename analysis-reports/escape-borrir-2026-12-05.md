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
