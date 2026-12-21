# clang-analyzer — Clang Static Analyzer (scan-build equivalent).
#
# Deep path-sensitive analysis for null derefs, memory leaks, use-after-free,
# uninitialized reads, and other interprocedural issues.
#
# DB-driven (mirrors gcc-analyzer): iterates the merged compile_commands.json
# and re-drives `clang --analyze` per first-party TU with that entry's
# include/define flags. This is deliberate — the `clang` *driver* has no
# compile-DB flag (`-p` is the profiling flag, silently ignored), so the old
# `clang --analyze -p <db>` analysed every file with zero include paths and
# produced only driver noise. Extracting flags from the DB per file (and
# capturing each subprocess separately) fixes both the include resolution and
# the garbled parallel-append output. The analyzer does not run on a TU that
# fails to parse, so those count as failed, not analysed.
#
{ pkgs, lib, src, analysisLib, compileDb }:

let
  # ../drivers/clang-analyzer.py: shared first-party filter, flag extraction
  # and include resolver (firstparty.py); TUs that do not parse are failed.
  drivers = ../drivers;

  runner = pkgs.writeShellApplication {
    name = "run-clang-analyzer";
    runtimeInputs = with pkgs; [ clang python3 coreutils gnugrep ];
    text = ''
      compile_db="$1"
      output_dir="$3"

      echo "=== Clang Static Analyzer (DB-driven) ==="

      python3 ${drivers}/clang-analyzer.py "$compile_db" "$output_dir"

      echo "clang-analyzer: $(cat "$output_dir/count.txt") findings"
    '';
  };
in
analysisLib.mkCompileDbReport "clang-analyzer" runner compileDb
