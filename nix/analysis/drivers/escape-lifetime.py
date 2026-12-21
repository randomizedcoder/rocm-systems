"""clang lifetime / dangling diagnostics per first-party TU.

usage: escape-lifetime.py COMPILE_DB_DIR OUTPUT_DIR CLANG_FLAG...

Each TU is re-driven as `clang -fsyntax-only` (`clang++` for C++, so the nix
wrapper adds the C++ standard library) with the entry's include/define/std
flags plus the given diagnostic flags. Writes report.txt (grouped by TU),
unique.txt (deduplicated: header findings repeat per TU), count.txt,
by-check.txt and coverage.txt.
"""

import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import firstparty as fp

FINDING = re.compile(r"^[^:\s][^:]*:\d+:\d+: (warning|error): ")
TIMEOUT = int(os.environ.get("TU_TIMEOUT", "300"))


def main():
    db_dir, output_dir = sys.argv[1:3]
    diag_flags = sys.argv[3:]
    units = fp.load_units(db_dir, fp.C_EXTS + fp.CXX_EXTS)

    def run(unit):
        f, flags = unit
        cxx = os.path.splitext(f)[1] in fp.CXX_EXTS
        base = ["clang++" if cxx else "clang", "-fsyntax-only",
                "-fno-color-diagnostics", "-ferror-limit=0"]

        def compile_with(fl):
            return subprocess.run(base + fl + diag_flags + [f], capture_output=True,
                                  text=True, timeout=TIMEOUT)
        try:
            _, p = fp.resolve(f, flags, compile_with)
        except subprocess.TimeoutExpired:
            return f, "timeout", []
        lines = [fp.rel(ln) for ln in (p.stderr + p.stdout).splitlines()
                 if FINDING.match(ln)]
        warnings = [ln for ln in lines if ": warning: " in ln]
        status = "ok" if p.returncode == 0 else "compile error"
        return f, status, warnings

    jobs = int(os.environ.get("NIX_BUILD_CORES") or 0) or os.cpu_count() or 4
    unique, failed, ok = set(), [], 0
    with open(os.path.join(output_dir, "report.txt"), "w") as report, \
            ThreadPoolExecutor(max_workers=jobs) as pool:
        for f, status, warnings in pool.map(run, units):
            if status == "ok":
                ok += 1
            else:
                failed.append(f"{fp.rel(f)}: {status}")
            if warnings:
                report.write(f"== {fp.rel(f)} ({status}) ==\n" + "\n".join(warnings) + "\n\n")
                unique.update(warnings)

    fp.write_outputs(output_dir, "escape-lifetime", unique,
                     f"units={len(units)} ok={ok} failed={len(failed)} "
                     f"findings={len(unique)}", failed)


if __name__ == "__main__":
    main()
