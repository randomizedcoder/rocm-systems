# gcc-analyzer — GCC -fanalyzer interprocedural static analysis.
#
# Performs deep path-sensitive analysis at compile time: null derefs,
# use-after-free, double-free, buffer overflows, leaks, and infinite loops
# across function boundaries.
#
# DB-driven: ../drivers/gcc-analyzer.py re-drives gcc -fanalyzer per
# first-party TU of the merged compile_commands.json, with the same units,
# flags and include resolver as clang-analyzer (firstparty.py). A TU that
# does not compile is counted as failed, not analysed.
#
{ pkgs, lib, src, analysisLib, compileDb }:

let
  drivers = ../drivers;

  runner = pkgs.writeShellApplication {
    name = "run-gcc-analyzer";
    runtimeInputs = with pkgs; [ gcc python3 coreutils gnugrep ];
    text = ''
      compile_db="$1"
      output_dir="$3"

      echo "=== GCC -fanalyzer Analysis (DB-driven) ==="

      python3 ${drivers}/gcc-analyzer.py "$compile_db" "$output_dir"

      echo "gcc-analyzer: $(cat "$output_dir/count.txt") findings"
    '';
  };
in
analysisLib.mkCompileDbReport "gcc-analyzer" runner compileDb
