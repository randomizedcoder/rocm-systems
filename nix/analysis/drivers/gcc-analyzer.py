"""GCC -fanalyzer over the first-party TUs of a compile DB.

usage: gcc-analyzer.py COMPILE_DB_DIR OUTPUT_DIR

Same units, flags and include resolver as clang-analyzer.py; only the
include/define/std flags of each entry are carried over, so clang-only
flags never reach gcc. See firstparty.run_analyzer for the outputs.
"""

import os
import subprocess
import sys

import firstparty as fp

TIMEOUT = int(os.environ.get("TU_TIMEOUT", "180"))

ANALYZER = ["-c", "-o", "/dev/null", "-fanalyzer",
            "-fdiagnostics-plain-output", "-fmax-errors=0"]


def is_finding(line):
    return "[-Wanalyzer-" in line


def analyze(f, flags):
    cc = "g++" if os.path.splitext(f)[1] in fp.CXX_EXTS else "gcc"
    _, p = fp.resolve(f, flags, lambda fl: subprocess.run(
        fp.limited([cc] + ANALYZER + fl + [f], fp.mem_per_job()),
        capture_output=True, text=True,
        timeout=TIMEOUT))
    lines = [ln for ln in (p.stderr + p.stdout).splitlines() if is_finding(ln)]
    return fp.status_of(p.returncode, p.stderr), lines


def main():
    db_dir, output_dir = sys.argv[1:3]
    units = fp.load_units(db_dir, fp.C_EXTS + fp.CXX_EXTS)
    fp.run_analyzer("gcc-analyzer", units, analyze, output_dir)


if __name__ == "__main__":
    main()
