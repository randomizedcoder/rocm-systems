# escape-clang — lifetime / escape ("borrow checker") analysis.
#
# Ported from ClickHouse's nix/analysis (branch `nix`), adapted to this
# repo's DB-driven pattern (see clang-analyzer.nix):
#
#   lifetime  ../drivers/escape-lifetime.py: every first-party TU re-driven
#             as clang 22 -fsyntax-only with only the dangling diagnostics
#             (-Wdangling*, -Wreturn-stack-address) and the experimental
#             intra-procedural lifetime-safety analysis, which follows a
#             pointer/view to a local through assignments to a `return`.
#   thread    ../drivers/thread-escape.py (libclang): lambdas handed to a
#             local pool that joins in its destructor (TaskGroup, ThreadPool,
#             std::jthread) that capture by reference a local declared after
#             the pool, so it is destroyed first if the scope unwinds.
#
# Outputs: report.txt, unique.txt, count.txt, by-check.txt, coverage.txt and
# lifetime/ + thread/ with each part's own files. Findings never fail a build.
#
# Also exports `selftest`: both parts over ../escape-fixtures, checked
# against ../escape-fixtures/expected.json; that build fails on a mismatch.
#
{ pkgs, lib, src, analysisLib, compileDb }:

let
  llvm = pkgs.llvmPackages_22;
  pythonClang = pkgs.python3.withPackages (p: [ p.libclang ]);
  libclangSo = "${lib.getLib llvm.libclang}/lib/libclang.so";
  drivers = ../drivers;

  escapeFlags = [
    "-Wno-everything"
    "-Wdangling"
    "-Wdangling-gsl"
    "-Wdangling-field"
    "-Wdangling-initializer-list"
    "-Wdangling-assignment"
    "-Wdangling-assignment-gsl"
    "-Wdangling-capture"
    "-Wreturn-stack-address"
    "-Wreturn-local-addr"
    "-Xclang"
    "-fexperimental-lifetime-safety"
    "-Wexperimental-lifetime-safety"
  ];

  runner = pkgs.writeShellApplication {
    name = "run-escape-clang";
    runtimeInputs = [ llvm.clang pythonClang pkgs.coreutils ];
    text = ''
      db="$1"
      output_dir="$3"
      mkdir -p "$output_dir/lifetime" "$output_dir/thread"

      echo "=== escape-clang: lifetime / dangling diagnostics ==="
      python3 ${drivers}/escape-lifetime.py "$db" "$output_dir/lifetime" \
        ${lib.escapeShellArgs escapeFlags}
      echo "=== escape-clang: thread-job escape ==="
      python3 ${drivers}/thread-escape.py "$db" "$output_dir/thread" ${libclangSo}

      cat "$output_dir/lifetime/unique.txt" "$output_dir/thread/unique.txt" \
        > "$output_dir/unique.txt"
      {
        echo "=== clang lifetime / dangling diagnostics ($(head -1 "$output_dir/lifetime/coverage.txt")) ==="
        cat "$output_dir/lifetime/unique.txt"
        echo ""
        echo "=== thread-job escape ($(head -1 "$output_dir/thread/coverage.txt")) ==="
        cat "$output_dir/thread/unique.txt"
      } > "$output_dir/report.txt"
      {
        echo "lifetime: $(head -1 "$output_dir/lifetime/coverage.txt")"
        echo "thread:   $(head -1 "$output_dir/thread/coverage.txt")"
      } > "$output_dir/coverage.txt"
      cat "$output_dir/lifetime/by-check.txt" "$output_dir/thread/by-check.txt" \
        | sort -rn > "$output_dir/by-check.txt"
      wc -l < "$output_dir/unique.txt" | tr -d ' ' > "$output_dir/count.txt"
      echo "escape-clang: $(cat "$output_dir/count.txt") findings"
    '';
  };

  fixtures = ../escape-fixtures;

  selftest = pkgs.runCommand "analysis-escape-clang-selftest" {
    nativeBuildInputs = [ runner pkgs.python3 ];
  } ''
    mkdir -p fx db $out
    cp ${fixtures}/*.c ${fixtures}/*.cpp fx/
    fx="$PWD/fx"
    python3 - "$fx" db/compile_commands.json <<'EOF'
    import json, os, sys
    fx, out = sys.argv[1], sys.argv[2]
    entries = []
    for f in sorted(os.listdir(fx)):
        std = "-std=c17" if f.endswith(".c") else "-std=c++20"
        entries.append({"directory": fx, "file": os.path.join(fx, f),
                        "command": f"cc {std} -c {f}"})
    json.dump(entries, open(out, "w"), indent=1)
    EOF
    FIRSTPARTY_PREFIXES="$fx" run-escape-clang db unused $out/run

    status=0
    python3 - ${fixtures}/expected.json $out/run/unique.txt > $out/result.txt <<'EOF' || status=1
    import json, sys
    rows = json.load(open(sys.argv[1]))
    found = open(sys.argv[2]).read().splitlines()
    bad = 0
    for r in rows:
        hits = [l for l in found if l.split(":")[0].endswith("/" + r["file"])]
        if r["expected"] is None:
            ok = not hits
        else:
            ok = any(r["expected"] in l for l in hits)
        bad += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {r['description']}  "
              f"(expected {r['expected']!r}, got {len(hits)} finding(s))")
        for l in hits:
            print(f"        {l}")
    print(f"{len(rows) - bad}/{len(rows)} rows pass")
    sys.exit(1 if bad else 0)
    EOF
    cat $out/result.txt
    exit $status
  '';
in
{
  escape-clang = analysisLib.mkCompileDbReport "escape-clang" runner compileDb;
  inherit selftest;
}
