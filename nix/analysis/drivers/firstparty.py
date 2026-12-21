"""Shared helpers for the DB-driven drivers.

Only include/define/std flags are carried over from each compile-DB entry,
and the TU is re-driven with the nix-wrapped clang the tool chooses.
"""

import json
import os
import re
import shlex
import subprocess
from concurrent.futures import ThreadPoolExecutor

SRC_RE = re.compile(r"/nix/store/[a-z0-9]+-source/")

FIRST = ("projects/clr", "projects/rocr-runtime", "projects/rccl",
         "projects/amdsmi", "projects/rocm-smi-lib", "projects/rocprofiler",
         "projects/rocprofiler-sdk", "projects/rocprofiler-systems",
         "projects/rocprofiler-compute", "projects/rocdecode",
         "projects/rocjpeg", "projects/rocdbgapi", "projects/rocshmem",
         "projects/roctracer", "projects/rocr-debug-agent", "projects/rdc",
         "projects/aqlprofile", "projects/hip", "projects/rocm-core",
         "projects/rocprof-trace-decoder", "shared/kpack", "shared/")
EXCL = ("/test/", "/tests/", "/samples/", "/example", "/external/",
        "/third-party/", "/third_party/", "/googletest/", "hip-tests/",
        "/addrlib/", "/gtest", "/benchmark", "/prebuilt", "/tools/",
        "_test.", "test_", ".spec.", "/vendor/", "/deps/")

C_EXTS = (".c",)
CXX_EXTS = (".cc", ".cpp", ".cxx")

KEEP_PREFIX = ("-I", "-iquote", "-isystem", "-idirafter", "-D", "-std", "-include")
TAKES_ARG = ("-I", "-iquote", "-isystem", "-idirafter", "-D", "-include")


def rel(p):
    return SRC_RE.sub("", p) if p else p


def is_first_party(p, first=FIRST):
    if not p or not any(p.startswith(f) for f in first):
        return False
    low = p.lower()
    return not any(e in low for e in EXCL)


def extract_flags(entry):
    """Include/define/std flags of a DB entry. Strict -std=cNN / c++NN from
    the synthetic DB become the GNU dialects the real builds use (strict C
    hides O_CLOEXEC, NAME_MAX and typeof); C also gets -D_GNU_SOURCE, which
    g++ always defines."""
    cmd = entry.get("command") or " ".join(entry.get("arguments", []))
    toks = shlex.split(cmd)
    flags, i = [], 0
    if entry.get("file", "").endswith(C_EXTS):
        flags.append("-D_GNU_SOURCE")
    while i < len(toks):
        t = toks[i]
        if t.startswith("-std=c"):
            t = "-std=gnu" + t[len("-std=c"):]
        if t.startswith(KEEP_PREFIX):
            flags.append(t)
            if t in TAKES_ARG and i + 1 < len(toks):
                flags.append(toks[i + 1])
                i += 1
        i += 1
    return flags


def load_units(db_dir, exts, first=None):
    """First-party (file, flags) pairs, one per file, sorted by path.

    FIRSTPARTY_PREFIXES (colon-separated) overrides the prefix list; the
    self-test uses it to point the drivers at its fixtures.
    """
    env = os.environ.get("FIRSTPARTY_PREFIXES")
    first = first or (tuple(env.split(":")) if env else FIRST)
    with open(os.path.join(db_dir, "compile_commands.json")) as fh:
        db = json.load(fh)
    units, seen = [], set()
    for e in db:
        f = e.get("file")
        if not f or f in seen or os.path.splitext(f)[1] not in exts:
            continue
        if not is_first_party(rel(f), first):
            continue
        seen.add(f)
        units.append((f, extract_flags(e)))
    units.sort()
    return units


def write_outputs(output_dir, name, unique, coverage_line, failed):
    unique = sorted(unique)
    with open(os.path.join(output_dir, "unique.txt"), "w") as fh:
        fh.writelines(u + "\n" for u in unique)
    with open(os.path.join(output_dir, "count.txt"), "w") as fh:
        fh.write(f"{len(unique)}\n")
    with open(os.path.join(output_dir, "coverage.txt"), "w") as fh:
        fh.write(coverage_line + "\n")
        fh.writelines(f + "\n" for f in failed)
    counts = {}
    for u in unique:
        m = re.search(r"\[([A-Za-z0-9_.,=+-]+)\]$", u)
        if m:
            counts[m.group(1)] = counts.get(m.group(1), 0) + 1
    with open(os.path.join(output_dir, "by-check.txt"), "w") as fh:
        for k, v in sorted(counts.items(), key=lambda kv: -kv[1]):
            fh.write(f"{v:7d} {k}\n")
    print(f"{name}: {coverage_line}")


# ── Include resolver ────────────────────────────────────────────────────
#
# The synthetic compile DB adds every directory that holds headers, but not
# the include *roots* the code uses (`<rocm_smi/rocm_smi.h>` needs
# `rocm_smi/include`, not `rocm_smi/include/rocm_smi`). So most TUs stop at
# the first `#include`. resolve() re-runs a TU, and for each
# "'a/b.h' file not found" that names a header present in the source tree,
# adds the matching root with -I (preferring the root closest to the TU)
# and tries again. Headers outside the tree (cuda.h, verbs.h) stay missing.

# clang: fatal error: 'a/b.h' file not found
# gcc:   fatal error: a/b.h: No such file or directory
MISSING = re.compile(r"fatal error: (?:'([^']+)' file not found"
                     r"|(\S+): No such file or directory)")
_index = {}


def _header_index(root):
    if root not in _index:
        idx = {}
        for d, dirs, files in os.walk(root):
            dirs[:] = [x for x in dirs if x != ".git"]
            for f in files:
                if f.endswith((".h", ".hpp", ".hh", ".hxx", ".inc", ".def", ".inl")):
                    idx.setdefault(f, []).append(os.path.join(d, f))
        _index[root] = idx
    return _index[root]


def _source_root(path):
    m = re.match(r"(/nix/store/[a-z0-9]+-source)/", path)
    return m.group(1) if m else os.environ.get("FIRSTPARTY_ROOT")


def _common(a, b):
    return len(os.path.commonpath([a, b])) if a and b else 0


def resolve(path, flags, run, max_rounds=40):
    """Return (flags, result) where result = run(flags) after adding the
    include roots needed for `path`. `run` must return an object with a
    `.stderr` (a CompletedProcess)."""
    root = _source_root(path)
    flags = list(flags)
    tried = set()
    for _ in range(max_rounds):
        res = run(flags)
        m = MISSING.search(res.stderr or "")
        if not m or not root:
            return flags, res
        want = m.group(1) or m.group(2)
        if want in tried:
            return flags, res
        tried.add(want)
        cands = [p[: -len(want)].rstrip("/")
                 for p in _header_index(root).get(os.path.basename(want), [])
                 if p.endswith("/" + want)]
        if not cands:
            return flags, res
        best = max(cands, key=lambda c: _common(c, os.path.dirname(path)))
        flags += ["-I", best]
    return flags, res


# ── Path-sensitive analyzers (clang-analyzer.py, gcc-analyzer.py) ───────
#
# Neither analyzer runs on a TU that does not compile, so a TU with a
# compile error is failed, not analysed. A finding in a header is reported
# once per including TU; count.txt counts each location and check once.

ERROR = re.compile(r": (fatal )?error: ")
OOM = re.compile(r"out of memory|virtual memory exhausted|std::bad_alloc")
FINDING = re.compile(r"^(?:(.+?):(\d+):(\d+): )?.*?warning: .* \[([^\]\s]+)\]$")


def status_of(returncode, stderr):
    """'ok' when the compiler accepted the TU, else why not."""
    errors = sum(1 for ln in stderr.splitlines() if ERROR.search(ln))
    if returncode == 0 and errors == 0:
        return "ok"
    if OOM.search(stderr):
        return "out of memory"
    return f"{errors} compile errors" if errors else f"exit {returncode}"


def finding_key(line, tu):
    """(location, check) of a diagnostic line, or None if it is not one.

    A diagnostic without a source location (gcc's `cc1plus: warning:`) is
    keyed by its TU.
    """
    m = FINDING.match(line)
    if not m:
        return None
    path, row, col, check = m.groups()
    return (f"{rel(path)}:{row}:{col}" if path else rel(tu)), check


def is_third_party(key):
    """A finding located outside the source tree (libstdc++, a dep)."""
    return key[0].startswith("/")


# gcc -fanalyzer can take several GB on a large C++ TU. Unbounded, one job
# per core exhausts RAM (seen: 24 jobs on a 125 GB host), so each job runs
# under `ulimit -v`, and the job count is capped by a share of the memory
# available at start (most gcc jobs sit near the limit; the host's other
# services grow back while the run goes on).
GIB = 1 << 30


def mem_per_job():
    return int(float(os.environ.get("ANALYZER_MEM_GB") or 6) * GIB)


def mem_budget(available):
    """The part of `available` bytes the analyzer may plan to use."""
    if available is None:
        return None
    return int(available * float(os.environ.get("ANALYZER_MEM_SHARE") or 0.5))


def mem_available():
    """MemAvailable in bytes, or None where /proc/meminfo is missing."""
    try:
        with open("/proc/meminfo") as f:
            for ln in f:
                if ln.startswith("MemAvailable:"):
                    return int(ln.split()[1]) * 1024
    except OSError:
        pass
    return None


def job_count(cores, available, per_job):
    """Parallel jobs: at most one per core and one per `per_job` bytes."""
    jobs = max(1, cores or 1)
    if available is not None and per_job > 0:
        jobs = min(jobs, max(1, available // per_job))
    return jobs


def limited(cmd, limit_bytes):
    """Wrap cmd so it runs with its address space capped at limit_bytes."""
    return ["sh", "-c", 'ulimit -v "$0" && exec "$@"',
            str(limit_bytes // 1024)] + list(cmd)


def run_analyzer(name, units, analyze, output_dir):
    """Run analyze(file, flags) -> (status, [diagnostic lines]) over units.

    report.txt has every diagnostic per TU; unique.txt, count.txt and
    by-check.txt have each first-party (location, check) once.
    """
    def one(unit):
        try:
            return unit[0], *analyze(*unit)
        except subprocess.TimeoutExpired:
            return unit[0], "timeout", []

    cores = int(os.environ.get("NIX_BUILD_CORES") or 0) or os.cpu_count() or 4
    jobs = job_count(cores, mem_budget(mem_available()), mem_per_job())
    print(f"{name}: {jobs} jobs, {mem_per_job() // GIB} GiB each", flush=True)
    failed, unique, raw, third = [], {}, 0, 0
    with open(os.path.join(output_dir, "report.txt"), "w") as report, \
            ThreadPoolExecutor(max_workers=jobs) as pool:
        for f, status, lines in pool.map(one, units):
            if status != "ok":
                failed.append(f"{rel(f)}: {status}")
            keyed = [(finding_key(ln, f), ln) for ln in lines]
            keyed = [(k, ln) for k, ln in keyed if k]
            if not keyed:
                continue
            report.write(f"== {rel(f)} ({status}) ==\n")
            for key, ln in keyed:
                report.write(rel(ln) + "\n")
                raw += 1
                if is_third_party(key):
                    third += 1
                else:
                    unique.setdefault(key, rel(ln))
    line = (f"units={len(units)} analyzed={len(units) - len(failed)} "
            f"failed={len(failed)} findings={len(unique)} "
            f"reported={raw} third_party={third}")
    write_outputs(output_dir, name, unique.values(), line, failed)
