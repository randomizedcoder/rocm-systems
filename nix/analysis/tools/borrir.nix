# borrir — borrIR (github:fzakaria/borrir) LLVM-IR borrow checker, pilot.
#
# Affine ownership + NLL over textual LLVM IR, one function at a time:
# E0001 use after move, E0002 use after free / double free, E0003 mutable
# aliasing, E0004 write through readonly, E0005 dangling stack escape, E0006
# mutate while borrowed, E0007 owned heap leak, E0008 CFG-merge conflict.
# ../drivers/borrir-check.py lowers first-party C TUs with clang 22 and
# checks them with --escape-on-call and --assume-external-reads.
# `borrir` covers libhsakmt, `borrir-c` the other C code.
#
# The input is the randomizedcoder/borrir fork, which adds struct-return
# parsing, NULL-path refinement, escape/containment and the C++ allocators.
# Not in any composite: E0004/E0003 are still mostly noise; see the report
# (analysis-reports/escape-borrir-2026-12-05.md).
# `selftest` checks ../borrir-fixtures: each function's codes must match exactly.
#
{ pkgs, lib, src, analysisLib, compileDb, borrir }:

let
  llvm = pkgs.llvmPackages_22;
  drivers = ../drivers;

  # The C code outside libhsakmt (about 35 files); the rest of the tree is C++.
  otherC = [
    "projects/amdsmi/"
    "projects/clr/"
    "projects/rccl/"
    "projects/rocprofiler-register/"
    "projects/rocprofiler-sdk/"
    "projects/rocprofiler-systems/"
  ];

  # A report over the C TUs under `scope`, a list of path prefixes.
  mkReport = name: scope: analysisLib.mkCompileDbReport name (runner scope) compileDb;

  runner = scope: pkgs.writeShellApplication {
    name = "run-borrir";
    runtimeInputs = [ llvm.clang llvm.llvm pkgs.python3 pkgs.coreutils ];
    text = ''
      # ualoe_lib (amdsmi) includes the libnl headers.
      export C_INCLUDE_PATH=${lib.getDev pkgs.libnl}/include/libnl3
      export BORRIR_SCOPE=${lib.escapeShellArg (lib.concatStringsSep ":" scope)}
      python3 ${drivers}/borrir-check.py "$1" "$3" ${lib.getExe borrir}
    '';
  };

  fixtures = ../borrir-fixtures;

  selftest = pkgs.runCommand "analysis-borrir-selftest" {
    nativeBuildInputs = [ llvm.clang llvm.llvm pkgs.python3 ];
  } ''
    mkdir -p $out
    cp ${fixtures}/ownership_cases.c .
    clang -S -emit-llvm -O0 -Xclang -disable-O0-optnone -g0 ownership_cases.c -o o0.ll
    opt '-passes=inferattrs,function(sroa,mem2reg),cgscc(function-attrs)' -S o0.ll -o cases.ll
    ${lib.getExe borrir} check --no-color --escape-on-call --assume-external-reads cases.ll > $out/borrir.txt 2>&1 || true
    status=0
    python3 - ${fixtures}/expected.json $out/borrir.txt > $out/result.txt <<'EOF' || status=1
    import json, re, sys
    rows = json.load(open(sys.argv[1]))
    text = open(sys.argv[2]).read().splitlines()
    got, cur = {}, None
    for l in text:
        m = re.match(r"^(error|warning)\[([EW]\d+)\]", l)
        if m:
            cur = m.group(2)
            continue
        w = re.search(r"\(in (@\w+)\)", l)
        if w and cur:
            got.setdefault(w.group(1), set()).add(cur)
            cur = None
    bad = 0
    for r in rows:
        g = sorted(got.get(r["function"], set()))
        ok = g == sorted(r["expected"])
        bad += not ok
        note = f"  [{r['note']}]" if "note" in r else ""
        print(f"{'PASS' if ok else 'FAIL'}  {r['description']}: expected {r['expected']}, got {g}{note}")
    print(f"{len(rows) - bad}/{len(rows)} rows pass")
    sys.exit(1 if bad else 0)
    EOF
    cat $out/result.txt
    exit $status
  '';
in
{
  borrir = mkReport "borrir" [ "projects/rocr-runtime/libhsakmt/src/" ];
  borrir-c = mkReport "borrir-c" otherC;
  inherit selftest;
}
