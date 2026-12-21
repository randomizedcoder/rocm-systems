"""Clang Static Analyzer over the first-party TUs of a compile DB.

usage: clang-analyzer.py COMPILE_DB_DIR OUTPUT_DIR

Each TU is re-driven as `clang --analyze` (`clang++` for C++) with the
entry's include/define/std flags, after the shared include resolver has
added the include roots it needs. See firstparty.run_analyzer for the
outputs.
"""

import os
import subprocess
import sys

import firstparty as fp

TIMEOUT = int(os.environ.get("TU_TIMEOUT", "300"))

ANALYZER = [
    "--analyze", "-ferror-limit=0", "-fno-color-diagnostics",
    "-Xanalyzer", "-analyzer-output=text",
    "-Xanalyzer", "-analyzer-checker=core,deadcode,security,unix,"
    "cplusplus,optin,alpha.core,alpha.deadcode,alpha.security,"
    "alpha.cplusplus,alpha.unix",
    "-Xanalyzer", "-analyzer-config",
    "-Xanalyzer", "aggressive-binary-operation-simplification=true",
    "-Xanalyzer", "-analyzer-config",
    "-Xanalyzer", "widen-loops=true",
    "-o", "/dev/null",
]


def is_finding(line):
    """An analyzer checker, not a compiler or driver warning (`[-W...]`)."""
    return ": warning: " in line and "[-W" not in line


def analyze(f, flags):
    cc = "clang++" if os.path.splitext(f)[1] in fp.CXX_EXTS else "clang"
    _, p = fp.resolve(f, flags, lambda fl: subprocess.run(
        fp.limited([cc] + ANALYZER + fl + [f], fp.mem_per_job()),
        capture_output=True, text=True,
        timeout=TIMEOUT))
    lines = [ln for ln in (p.stderr + p.stdout).splitlines() if is_finding(ln)]
    return fp.status_of(p.returncode, p.stderr), lines


def main():
    db_dir, output_dir = sys.argv[1:3]
    units = fp.load_units(db_dir, fp.C_EXTS + fp.CXX_EXTS)
    fp.run_analyzer("clang-analyzer", units, analyze, output_dir)


if __name__ == "__main__":
    main()
