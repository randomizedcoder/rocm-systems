# failinject — failure-injection tests for libhsakmt error paths.
#
# Each test in ../failinject #includes a real libhsakmt .c file, makes a chosen
# calloc, topology lookup or DRM open fail, and counts the tracked allocations
# still live afterwards. Rows run in forked children under ASan/UBSan, so a
# crash fails one row. Externs the rows never reach get trapping stubs
# (build.sh), so no GPU, KFD or libdrm is needed.
#
#   test_cpu_cache_list.c  topology_get_cpu_cache_props(), fake sysfs tree
#   test_gpu_mem_init.c    hsakmt_fmm_init_process_apertures(), 3-node topology
#   test_open_secondary_ctx.c  hsaKmtOpenSecondaryKFDCtx(), fd close count
#
# `failinject` runs the tests on this tree and reports; it does not fail.
# `selftest` checks the tests themselves: with patches/ applied every row must
# pass, and without them each test must fail at least one row. Once a fix is
# merged its patch no longer applies; drop it from patches/ then.
#
{ pkgs, lib, src }:

let
  dir = ../failinject;
  libhsakmt = "${src}/projects/rocr-runtime/libhsakmt";

  tools = {
    nativeBuildInputs = [ pkgs.gcc pkgs.pkg-config pkgs.patch ];
    buildInputs = [ pkgs.libdrm pkgs.numactl ];
  };

  # Builds the tests against $1 (a libhsakmt dir) and runs them.
  # Writes <test>.txt per test and returns the number of failing tests.
  runTests = ''
    run_tests() {
      local lib=$1 out=$2 bad=0
      mkdir -p "$out"
      bash ${dir}/mksysfs.sh "$TMPDIR/sysfs"
      for t in test_cpu_cache_list test_gpu_mem_init test_open_secondary_ctx; do
        cp -f --no-preserve=mode ${dir}/failinject.h ${dir}/$t.c .
        bash ${dir}/build.sh "$lib" $t.c "$TMPDIR/$t"
        if FI_SYSFS_ROOT="$TMPDIR/sysfs" ASAN_OPTIONS=detect_leaks=0 "$TMPDIR/$t" > "$out/$t.txt" 2>"$out/$t.stderr"; then
          echo "$t: all rows pass"
        else
          echo "$t: some rows fail"; bad=$((bad + 1))
        fi
        grep -E '^(PASS|FAIL)' "$out/$t.txt"
      done
      return $bad
    }
  '';

  failinject = pkgs.runCommand "analysis-libhsakmt-failinject" tools ''
    ${runTests}
    run_tests ${libhsakmt} $out > $out.summary || true
    mv $out.summary $out/summary.txt
    cat $out/summary.txt
  '';

  selftest = pkgs.runCommand "analysis-libhsakmt-failinject-selftest" tools ''
    ${runTests}
    mkdir -p $out
    echo "== unpatched: each test must fail at least one row" | tee -a $out/result.txt
    run_tests ${libhsakmt} $out/unpatched | tee -a $out/result.txt && unpatched=0 || unpatched=$?

    cp -r ${src}/projects/rocr-runtime/libhsakmt patched
    chmod -R u+w patched
    for p in ${dir}/patches/*.patch; do
      patch -d patched -p4 < "$p"
    done
    echo "== patched: every row must pass" | tee -a $out/result.txt
    run_tests "$PWD/patched" $out/patched | tee -a $out/result.txt && patched=0 || patched=$?

    if [ "$unpatched" -ne 3 ] || [ "$patched" -ne 0 ]; then
      echo "selftest FAILED (unpatched failing tests: $unpatched/3, patched: $patched/3)" | tee -a $out/result.txt
      exit 1
    fi
    echo "selftest passed" | tee -a $out/result.txt
  '';
in
{
  inherit failinject selftest;
}
