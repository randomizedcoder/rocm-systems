"""borrIR (github:fzakaria/borrir) over first-party C TUs.

usage: borrir-check.py COMPILE_DB_DIR OUTPUT_DIR BORRIR_BIN

borrIR is an affine-ownership / NLL borrow checker for textual LLVM IR. The
pinned fork (randomizedcoder/borrir) also knows C++ new/delete, but the
driver only checks C TUs so far. BORRIR_SCOPE (colon-separated path prefixes, default libhsakmt)
limits the TUs. Per TU:

  clang -S -emit-llvm -O0 -Xclang -disable-O0-optnone -g0 -w
  opt -passes=inferattrs,function(sroa,mem2reg),cgscc(function-attrs)
  borrir check --no-color --escape-on-call

SSA without allocas (sroa/mem2reg) and no inlining, so findings map back to
one function. inferattrs/function-attrs add readonly/nocapture to libc and
local declarations; without them every string literal passed to printf is
reported as a write through a constant (E0004).

--escape-on-call: an owned pointer passed to a parameter that may capture
it (no nocapture/readonly) is taken as handed off, not leaked (E0007).
--assume-external-reads: a pointer passed to a function only declared in
the TU (libc, other TUs) is read, unless the parameter is writeonly.

`-include assert.h`: the virtio headers use C11 static_assert without it.
A TU clang rejects for C11 atomics on plain objects (gcc accepts them) is
retried with `-include gnu-atomics.h`.
Writes report.txt, unique.txt (one line per diagnostic: file:line: code
message (in @fn)), count.txt, by-check.txt, coverage.txt and ll/ (the IR).
"""

import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import firstparty as fp

PASSES = "-passes=inferattrs,function(sroa,mem2reg),cgscc(function-attrs)"
DIAG = re.compile(r"^(error|warning)\[([EW]\d+)\]: (.*)$")
PLAIN_ATOMIC = "address argument to atomic operation must be a pointer to _Atomic"
GNU_ATOMICS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gnu-atomics.h")
# Defines the projects' CMake files set and the synthetic compile DB lacks.
CMAKE_DEFINES = {
    "projects/amdsmi/goamdsmi_shim/": ["-DENABLE_DEBUG_LEVEL=0"],
    "projects/clr/opencl/khronos/icd/": ["-DCL_TARGET_OPENCL_VERSION=220"],
    "projects/rocprofiler-systems/source/lib/rocprof-sys-rt/":
        ["-Darch_x86_64", "-Darch_64bit", "-Dos_linux"],
}
WHERE = re.compile(r"^\s*--> .*?:(\d+):\d+ \(in ([^)]+)\)")


def main():
    db_dir, output_dir, borrir = sys.argv[1:4]
    scope = tuple(os.environ.get("BORRIR_SCOPE",
                                 "projects/rocr-runtime/libhsakmt/src/").split(":"))
    units = [u for u in fp.load_units(db_dir, fp.C_EXTS)
             if fp.rel(u[0]).startswith(scope) and "/windows/" not in u[0]]
    lldir = os.path.join(output_dir, "ll")
    os.makedirs(lldir, exist_ok=True)
    extra = ["-include", "assert.h", "-w"]

    def run(unit):
        f, flags = unit
        name = fp.rel(f).replace("/", "_")
        for prefix, defines in CMAKE_DEFINES.items():
            if fp.rel(f).startswith(prefix):
                flags = flags + defines

        def compile_tu(fl):
            return subprocess.run(["clang", "-fsyntax-only"] + fl + [f],
                                  capture_output=True, text=True, timeout=300)

        flags, r = fp.resolve(f, flags + extra, compile_tu)
        if r.returncode and PLAIN_ATOMIC in r.stderr:
            flags, r = fp.resolve(f, flags + ["-include", GNU_ATOMICS], compile_tu)
        if r.returncode:
            first = next((l for l in r.stderr.splitlines() if " error: " in l), "")
            return f, "compile error", fp.rel(first), []
        ll0 = os.path.join(lldir, name + ".O0.ll")
        ll = os.path.join(lldir, name + ".ll")
        subprocess.run(["clang", "-S", "-emit-llvm", "-O0", "-Xclang",
                        "-disable-O0-optnone", "-g0"] + flags + [f, "-o", ll0],
                       check=True, capture_output=True)
        subprocess.run(["opt", PASSES, "-S", ll0, "-o", ll], check=True,
                       capture_output=True)
        os.unlink(ll0)
        c = subprocess.run([borrir, "check", "--no-color", "--escape-on-call", "--assume-external-reads", ll],
                           capture_output=True, text=True, timeout=300)
        out = (c.stdout + c.stderr).splitlines()
        diags, cur = [], None
        for line in out:
            m = DIAG.match(line)
            if m:
                cur = [m.group(2), m.group(3)]
                continue
            w = WHERE.match(line)
            if w and cur:
                diags.append(f"{fp.rel(f)}: ll:{w.group(1)} {w.group(2)}: "
                             f"{cur[1]} [{cur[0]}]")
                cur = None
        status = "parse error" if any("[E0000]" in d for d in diags) else "ok"
        return f, status, "\n".join(out), diags

    jobs = int(os.environ.get("NIX_BUILD_CORES") or 0) or os.cpu_count() or 4
    unique, failed, ok = set(), [], 0
    with open(os.path.join(output_dir, "report.txt"), "w") as report, \
            ThreadPoolExecutor(max_workers=jobs) as pool:
        for f, status, text, diags in pool.map(run, units):
            if status == "ok":
                ok += 1
            else:
                failed.append(f"{fp.rel(f)}: {status}" +
                              (f": {text}" if status == "compile error" else ""))
            if diags:
                report.write(f"== {fp.rel(f)} ({status}) ==\n{text}\n\n")
                unique.update(diags)

    fp.write_outputs(output_dir, "borrir", unique,
                     f"units={len(units)} ok={ok} failed={len(failed)} "
                     f"findings={len(unique)}", failed)


if __name__ == "__main__":
    main()
