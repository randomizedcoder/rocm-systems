"""Clang Static Analyzer over the first-party TUs of a compile DB.

usage: clang-analyzer.py COMPILE_DB_DIR OUTPUT_DIR

Each TU is re-driven as `clang --analyze` (`clang++` for C++) with the
entry's include/define/std flags, after the shared include resolver has
added the include roots it needs (see firstparty.py). The analyzer does not
run on a TU that fails to parse, so such TUs are counted as failed and
listed in coverage.txt instead of as analysed.
"""

import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import firstparty as fp

TIMEOUT = int(os.environ.get("TU_TIMEOUT", "300"))
ERROR = re.compile(r": (fatal )?error: |^clang(\+\+)?: error: ")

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


def status_of(returncode, stderr):
    """'ok' when clang parsed the TU (so the analyzer ran), else why not."""
    errors = sum(1 for ln in stderr.splitlines() if ERROR.search(ln))
    if returncode == 0 and errors == 0:
        return "ok"
    return f"{errors} compile errors" if errors else f"exit {returncode}"


def findings_of(output):
    """Diagnostics at a source location, minus driver noise."""
    return [ln for ln in output.splitlines()
            if ": warning: " in ln and not ln.startswith(("clang:", "clang++:"))
            and "unused-command-line-argument" not in ln]


def main():
    db_dir, output_dir = sys.argv[1:3]
    units = fp.load_units(db_dir, fp.C_EXTS + fp.CXX_EXTS)

    def run(unit):
        f, flags = unit
        cxx = os.path.splitext(f)[1] in fp.CXX_EXTS
        cc = "clang++" if cxx else "clang"

        def analyze(fl):
            return subprocess.run([cc] + ANALYZER + fl + [f], capture_output=True,
                                  text=True, timeout=TIMEOUT)
        try:
            _, p = fp.resolve(f, flags, analyze)
        except subprocess.TimeoutExpired:
            return f, "timeout", []
        return f, status_of(p.returncode, p.stderr), findings_of(p.stderr + p.stdout)

    jobs = int(os.environ.get("NIX_BUILD_CORES") or 0) or os.cpu_count() or 4
    failed, ok, findings = [], 0, 0
    with open(os.path.join(output_dir, "report.txt"), "w") as report, \
            ThreadPoolExecutor(max_workers=jobs) as pool:
        for f, status, hits in pool.map(run, units):
            if status == "ok":
                ok += 1
            else:
                failed.append(f"{fp.rel(f)}: {status}")
            if hits:
                report.write(f"== {fp.rel(f)} ({status}) ==\n")
                report.write("\n".join(fp.rel(h) for h in hits) + "\n")
                findings += len(hits)

    with open(os.path.join(output_dir, "count.txt"), "w") as fh:
        fh.write(f"{findings}\n")
    line = (f"units={len(units)} analyzed={ok} failed={len(failed)} "
            f"findings={findings}")
    with open(os.path.join(output_dir, "coverage.txt"), "w") as fh:
        fh.write(line + "\n")
        fh.writelines(x + "\n" for x in failed)
    print(f"clang-analyzer: {line}")


if __name__ == "__main__":
    main()
