"""Table-driven tests for clang-analyzer.py's TU status and finding filter."""

import importlib.util
import os
import unittest

_spec = importlib.util.spec_from_file_location(
    "clang_analyzer", os.path.join(os.path.dirname(__file__), "clang-analyzer.py"))
ca = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ca)


class StatusOf(unittest.TestCase):
    CASES = [
        {"description": "clean parse",
         "returncode": 0, "stderr": "", "expected": "ok"},
        {"description": "warnings only still analysed",
         "returncode": 0, "stderr": "a.c:1:2: warning: x [core.NullDereference]\n",
         "expected": "ok"},
        {"description": "one compile error, previously counted as analysed",
         "returncode": 1, "stderr": "a.c:3:10: fatal error: 'x.h' file not found\n",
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
    ]

    def test_table(self):
        for c in self.CASES:
            with self.subTest(c["description"]):
                self.assertEqual(ca.status_of(c["returncode"], c["stderr"]), c["expected"])


class FindingsOf(unittest.TestCase):
    CASES = [
        {"description": "analyzer warning kept",
         "output": "a.c:5:3: warning: Null pointer [core.NullDereference]\n",
         "expected": ["a.c:5:3: warning: Null pointer [core.NullDereference]"]},
        {"description": "driver warning dropped",
         "output": "clang: warning: argument unused during compilation: '-c'\n",
         "expected": []},
        {"description": "unused-command-line-argument dropped",
         "output": "x: warning: foo [-Wunused-command-line-argument]\n",
         "expected": []},
        {"description": "notes and errors are not findings",
         "output": "a.c:1:1: note: here\na.c:2:2: error: bad\n",
         "expected": []},
        {"description": "empty output",
         "output": "", "expected": []},
    ]

    def test_table(self):
        for c in self.CASES:
            with self.subTest(c["description"]):
                self.assertEqual(ca.findings_of(c["output"]), c["expected"])


if __name__ == "__main__":
    unittest.main()
