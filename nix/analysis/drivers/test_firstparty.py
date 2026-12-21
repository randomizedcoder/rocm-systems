"""Table-driven tests for firstparty.py and the analyzer drivers' filters."""

import importlib.util
import os
import subprocess
import tempfile
import types
import unittest
from unittest import mock

import firstparty as fp

S = "/nix/store/abcdefghijklmnopqrstuvwxyz012345-source/"


def load(name):
    spec = importlib.util.spec_from_file_location(
        name.replace("-", "_"), os.path.join(os.path.dirname(__file__), name))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class IsFirstParty(unittest.TestCase):
    CASES = [
        {"description": "project source", "path": "projects/clr/rocclr/os/os.cpp",
         "expected": True},
        {"description": "outside the prefix list", "path": "experimental/x.cpp",
         "expected": False},
        {"description": "tests dir", "path": "projects/clr/tests/a.cpp",
         "expected": False},
        {"description": "test_ file name", "path": "projects/rdc/src/test_a.cc",
         "expected": False},
        {"description": "exclusion is case-insensitive",
         "path": "projects/rdc/Tests/a.cc", "expected": False},
        {"description": "sandbox path is not first-party",
         "path": "/build/source/src/a.cpp", "expected": False},
        {"description": "empty path", "path": "", "expected": False},
    ]

    def test_table(self):
        for c in self.CASES:
            with self.subTest(c["description"]):
                self.assertEqual(fp.is_first_party(c["path"]), c["expected"])


class ExtractFlags(unittest.TestCase):
    CASES = [
        {"description": "joined include, define and std are kept; the rest dropped",
         "entry": {"file": "a.cpp",
                   "command": "clang++ -x c++ -std=c++20 -I/a -DX=1 -O2 -fPIC -c a.cpp -o a.o"},
         "expected": ["-std=gnu++20", "-I/a", "-DX=1"]},
        {"description": "separate-argument forms keep their argument",
         "entry": {"file": "a.cpp",
                   "command": "g++ -iquote /q -isystem /s -idirafter /d -include p.h -c a.cpp"},
         "expected": ["-iquote", "/q", "-isystem", "/s", "-idirafter", "/d",
                      "-include", "p.h"]},
        {"description": "C gets _GNU_SOURCE and the GNU dialect",
         "entry": {"file": "a.c", "command": "clang -std=c11 -c a.c"},
         "expected": ["-D_GNU_SOURCE", "-std=gnu11"]},
        {"description": "a GNU dialect is left alone",
         "entry": {"file": "a.cpp", "command": "g++ -std=gnu++17 -c a.cpp"},
         "expected": ["-std=gnu++17"]},
        {"description": "arguments list instead of command",
         "entry": {"file": "a.cpp", "arguments": ["g++", "-DA", "-c", "a.cpp"]},
         "expected": ["-DA"]},
        {"description": "quoted define survives",
         "entry": {"file": "a.cpp", "command": "g++ '-DS=\"a b\"' -c a.cpp"},
         "expected": ['-DS="a b"']},
        {"description": "no flags", "entry": {"file": "a.cpp", "command": "g++ -c a.cpp"},
         "expected": []},
    ]

    def test_table(self):
        for c in self.CASES:
            with self.subTest(c["description"]):
                self.assertEqual(fp.extract_flags(c["entry"]), c["expected"])


class StatusOf(unittest.TestCase):
    CASES = [
        {"description": "clean parse",
         "returncode": 0, "stderr": "", "expected": "ok"},
        {"description": "warnings only still analysed",
         "returncode": 0, "stderr": "a.c:1:2: warning: x [core.NullDereference]\n",
         "expected": "ok"},
        {"description": "clang missing header",
         "returncode": 1, "stderr": "a.c:3:10: fatal error: 'x.h' file not found\n",
         "expected": "1 compile errors"},
        {"description": "gcc missing header",
         "returncode": 1,
         "stderr": "a.c:3:10: fatal error: x.h: No such file or directory\n",
         "expected": "1 compile errors"},
        {"description": "errors in a header are counted",
         "returncode": 1,
         "stderr": "h.h:1:1: error: unknown type name 'T'\nh.h:2:1: error: unknown type name 'U'\n",
         "expected": "2 compile errors"},
        {"description": "driver error",
         "returncode": 1, "stderr": "clang: error: no such file or directory: 'a.c'\n",
         "expected": "1 compile errors"},
        {"description": "nonzero exit without a diagnostic (crash, signal)",
         "returncode": -11, "stderr": "", "expected": "exit -11"},
        {"description": "an error with exit 0 is still a failure",
         "returncode": 0, "stderr": "a.c:1:1: error: boom\n",
         "expected": "1 compile errors"},
        {"description": "gcc over the memory limit",
         "returncode": 1,
         "stderr": "cc1plus: out of memory allocating 65536 bytes after a total of 6442450944 bytes\n",
         "expected": "out of memory"},
        {"description": "gcc virtual memory exhausted",
         "returncode": 1,
         "stderr": "virtual memory exhausted: Cannot allocate memory\n",
         "expected": "out of memory"},
        {"description": "clang bad_alloc abort",
         "returncode": -6,
         "stderr": "terminate called after throwing an instance of 'std::bad_alloc'\n",
         "expected": "out of memory"},
        {"description": "out-of-memory text in a clean run is not a failure",
         "returncode": 0, "stderr": "a.c:1:2: warning: out of memory path [x]\n",
         "expected": "ok"},
    ]

    def test_table(self):
        for c in self.CASES:
            with self.subTest(c["description"]):
                self.assertEqual(fp.status_of(c["returncode"], c["stderr"]), c["expected"])


class FindingKey(unittest.TestCase):
    TU = S + "projects/x/a.cpp"
    CASES = [
        {"description": "clang finding in the TU",
         "line": S + "projects/x/a.cpp:5:3: warning: Null [core.NullDereference]",
         "expected": ("projects/x/a.cpp:5:3", "core.NullDereference")},
        {"description": "gcc finding keys on the last bracket, not the CWE",
         "line": S + "projects/x/h.h:9:1: warning: leak of 'p' [CWE-401] [-Wanalyzer-malloc-leak]",
         "expected": ("projects/x/h.h:9:1", "-Wanalyzer-malloc-leak")},
        {"description": "gcc finding without a location is keyed by its TU",
         "line": "cc1plus: warning: use of uninitialized value [CWE-457] [-Wanalyzer-use-of-uninitialized-value]",
         "expected": ("projects/x/a.cpp", "-Wanalyzer-use-of-uninitialized-value")},
        {"description": "brackets inside the message are not the check",
         "line": S + "projects/x/a.cpp:1:2: warning: index [i] out of range [security.ArrayBound]",
         "expected": ("projects/x/a.cpp:1:2", "security.ArrayBound")},
        {"description": "a libstdc++ location stays absolute",
         "line": "/nix/store/zzz-gcc-15/include/c++/vector:10:2: warning: x [core.CallAndMessage]",
         "expected": ("/nix/store/zzz-gcc-15/include/c++/vector:10:2", "core.CallAndMessage")},
        {"description": "warning without a check tag", "line": "a.c:1:1: warning: plain",
         "expected": None},
        {"description": "note", "line": "a.c:1:1: note: here [x]", "expected": None},
        {"description": "empty line", "line": "", "expected": None},
    ]

    def test_table(self):
        for c in self.CASES:
            with self.subTest(c["description"]):
                self.assertEqual(fp.finding_key(c["line"], self.TU), c["expected"])

    def test_third_party(self):
        for desc, key, expected in [
                ("source-tree location", ("projects/x/a.cpp:5:3", "c"), False),
                ("location-less, keyed by TU", ("projects/x/a.cpp", "c"), False),
                ("store path outside the tree", ("/nix/store/zzz-gcc/v:1:2", "c"), True)]:
            with self.subTest(desc):
                self.assertEqual(fp.is_third_party(key), expected)


class IsFinding(unittest.TestCase):
    CASES = [
        {"description": "clang: analyzer checker", "driver": "clang-analyzer.py",
         "line": "a.c:5:3: warning: Null pointer [core.NullDereference]", "expected": True},
        {"description": "clang: compiler warning is not a finding",
         "driver": "clang-analyzer.py",
         "line": "a.c:5:3: warning: 'X' macro redefined [-Wmacro-redefined]", "expected": False},
        {"description": "clang: driver warning", "driver": "clang-analyzer.py",
         "line": "clang: warning: argument unused [-Wunused-command-line-argument]",
         "expected": False},
        {"description": "clang: note", "driver": "clang-analyzer.py",
         "line": "a.c:1:1: note: here", "expected": False},
        {"description": "clang: error", "driver": "clang-analyzer.py",
         "line": "a.c:2:2: error: bad", "expected": False},
        {"description": "gcc: analyzer warning", "driver": "gcc-analyzer.py",
         "line": "a.c:1:1: warning: leak [CWE-401] [-Wanalyzer-malloc-leak]", "expected": True},
        {"description": "gcc: ordinary warning", "driver": "gcc-analyzer.py",
         "line": "a.c:1:1: warning: unused variable 'x' [-Wunused-variable]", "expected": False},
        {"description": "gcc: empty line", "driver": "gcc-analyzer.py",
         "line": "", "expected": False},
    ]

    def test_table(self):
        mods = {}
        for c in self.CASES:
            with self.subTest(c["description"]):
                mod = mods.setdefault(c["driver"], load(c["driver"]))
                self.assertEqual(mod.is_finding(c["line"]), c["expected"])


GIB = fp.GIB


class JobCount(unittest.TestCase):
    CASES = [
        {"description": "memory is the limit",
         "cores": 24, "available": 110 * GIB, "per_job": 6 * GIB, "expected": 18},
        {"description": "cores are the limit",
         "cores": 8, "available": 512 * GIB, "per_job": 6 * GIB, "expected": 8},
        {"description": "less than one job's worth still runs one",
         "cores": 24, "available": 2 * GIB, "per_job": 6 * GIB, "expected": 1},
        {"description": "no /proc/meminfo: one per core",
         "cores": 24, "available": None, "per_job": 6 * GIB, "expected": 24},
        {"description": "exactly one job's worth",
         "cores": 4, "available": 6 * GIB, "per_job": 6 * GIB, "expected": 1},
        {"description": "zero cores reported",
         "cores": 0, "available": 64 * GIB, "per_job": 6 * GIB, "expected": 1},
        {"description": "zero per-job budget disables the memory cap",
         "cores": 12, "available": 1 * GIB, "per_job": 0, "expected": 12},
    ]

    def test_table(self):
        for c in self.CASES:
            with self.subTest(c["description"]):
                self.assertEqual(
                    fp.job_count(c["cores"], c["available"], c["per_job"]),
                    c["expected"])


class MemBudget(unittest.TestCase):
    CASES = [
        {"description": "default share is half",
         "share": None, "available": 110 * GIB, "expected": 55 * GIB},
        {"description": "share set by the environment",
         "share": "0.25", "available": 100 * GIB, "expected": 25 * GIB},
        {"description": "unknown memory stays unknown",
         "share": None, "available": None, "expected": None},
        {"description": "no memory available",
         "share": None, "available": 0, "expected": 0},
    ]

    def test_table(self):
        for c in self.CASES:
            with self.subTest(c["description"]):
                env = {k: v for k, v in os.environ.items()
                       if k != "ANALYZER_MEM_SHARE"}
                if c["share"] is not None:
                    env["ANALYZER_MEM_SHARE"] = c["share"]
                with mock.patch.dict(os.environ, env, clear=True):
                    self.assertEqual(fp.mem_budget(c["available"]), c["expected"])


class Limited(unittest.TestCase):
    CASES = [
        {"description": "command runs and exits normally under the cap",
         "cmd": ["sh", "-c", "exit 3"], "limit": 1 * GIB,
         "expected_rc": 3, "expected_out": ""},
        {"description": "the cap is applied in KiB",
         "cmd": ["sh", "-c", "ulimit -v"], "limit": 1 * GIB,
         "expected_rc": 0, "expected_out": "1048576"},
        {"description": "arguments with spaces pass through unchanged",
         "cmd": ["printf", "%s|", "a b", "c"], "limit": 1 * GIB,
         "expected_rc": 0, "expected_out": "a b|c|"},
    ]

    def test_table(self):
        for c in self.CASES:
            with self.subTest(c["description"]):
                p = subprocess.run(fp.limited(c["cmd"], c["limit"]),
                                   capture_output=True, text=True)
                self.assertEqual(p.returncode, c["expected_rc"])
                self.assertEqual(p.stdout.strip(), c["expected_out"])


class Resolve(unittest.TestCase):
    """resolve() over a small tree; the fake compiler misses each header in
    `missing` until its root is on the path."""

    TREE = ["near/include/lib/a.h", "far/include/lib/a.h", "one/inc/b.h",
            "near/src/t.cpp"]
    CASES = [
        {"description": "nothing missing: flags unchanged, one run",
         "missing": [], "style": "clang", "expected": [], "runs": 1},
        {"description": "clang message: the root nearest the TU is added",
         "missing": ["lib/a.h"], "style": "clang",
         "expected": ["-I", "{r}/near/include"], "runs": 2},
        {"description": "gcc message is understood too",
         "missing": ["lib/a.h"], "style": "gcc",
         "expected": ["-I", "{r}/near/include"], "runs": 2},
        {"description": "several headers are resolved one per round",
         "missing": ["lib/a.h", "b.h"], "style": "clang",
         "expected": ["-I", "{r}/near/include", "-I", "{r}/one/inc"], "runs": 3},
        {"description": "a header outside the tree stays missing",
         "missing": ["cuda.h"], "style": "clang", "expected": [], "runs": 1},
        {"description": "a matching basename under another spelling is not used",
         "missing": ["other/a.h"], "style": "clang", "expected": [], "runs": 1},
    ]

    def test_table(self):
        with tempfile.TemporaryDirectory() as r:
            for rel in self.TREE:
                os.makedirs(os.path.dirname(os.path.join(r, rel)), exist_ok=True)
                open(os.path.join(r, rel), "w").close()
            os.environ["FIRSTPARTY_ROOT"] = r
            self.addCleanup(os.environ.pop, "FIRSTPARTY_ROOT")
            for c in self.CASES:
                with self.subTest(c["description"]):
                    runs = []

                    def run(flags, c=c):
                        runs.append(1)
                        for h in c["missing"]:
                            if not any(os.path.exists(os.path.join(f, h)) for f in flags):
                                msg = (f"fatal error: '{h}' file not found"
                                       if c["style"] == "clang" else
                                       f"fatal error: {h}: No such file or directory")
                                return types.SimpleNamespace(stderr=f"t.cpp:1:10: {msg}\n")
                        return types.SimpleNamespace(stderr="")

                    flags, _ = fp.resolve(os.path.join(r, "near/src/t.cpp"), [], run)
                    self.assertEqual(flags, [x.format(r=r) for x in c["expected"]])
                    self.assertEqual(len(runs), c["runs"])


class RunAnalyzer(unittest.TestCase):
    """One fake analysis per TU; `expected` is coverage.txt's first line."""

    H = S + "projects/x/h.h:1:1: warning: w [core.A]"
    CASES = [
        {"description": "no units",
         "results": {}, "expected": "units=0 analyzed=0 failed=0 findings=0 reported=0 third_party=0",
         "failed": []},
        {"description": "a header finding seen from two TUs counts once",
         "results": {"a.cpp": ("ok", [H]), "b.cpp": ("ok", [H])},
         "expected": "units=2 analyzed=2 failed=0 findings=1 reported=2 third_party=0",
         "failed": []},
        {"description": "same location, different checks are two findings",
         "results": {"a.cpp": ("ok", [H, H.replace("core.A", "core.B")])},
         "expected": "units=1 analyzed=1 failed=0 findings=2 reported=2 third_party=0",
         "failed": []},
        {"description": "a TU that does not compile is failed, not analysed",
         "results": {"a.cpp": ("2 compile errors", []), "b.cpp": ("ok", [])},
         "expected": "units=2 analyzed=1 failed=1 findings=0 reported=0 third_party=0",
         "failed": ["projects/x/a.cpp: 2 compile errors"]},
        {"description": "a finding in a dependency's header is not counted",
         "results": {"a.cpp": ("ok", ["/nix/store/zzz-gcc/v:1:2: warning: w [core.A]"])},
         "expected": "units=1 analyzed=1 failed=0 findings=0 reported=1 third_party=1",
         "failed": []},
        {"description": "a timeout is a failure",
         "results": {"a.cpp": "timeout"},
         "expected": "units=1 analyzed=0 failed=1 findings=0 reported=0 third_party=0",
         "failed": ["projects/x/a.cpp: timeout"]},
    ]

    def test_table(self):
        for c in self.CASES:
            with self.subTest(c["description"]), tempfile.TemporaryDirectory() as out:
                def analyze(f, flags, c=c):
                    res = c["results"][os.path.basename(f)]
                    if res == "timeout":
                        raise subprocess.TimeoutExpired("cc", 1)
                    return res

                units = [(S + "projects/x/" + n, []) for n in sorted(c["results"])]
                fp.run_analyzer("t", units, analyze, out)
                with open(os.path.join(out, "coverage.txt")) as fh:
                    cov = fh.read().splitlines()
                with open(os.path.join(out, "count.txt")) as fh:
                    count = fh.read().strip()
                self.assertEqual(cov[0], c["expected"])
                self.assertEqual(cov[1:], c["failed"])
                self.assertIn(f" findings={count} ", cov[0])

if __name__ == "__main__":
    unittest.main()
