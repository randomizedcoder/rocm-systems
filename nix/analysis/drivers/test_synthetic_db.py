"""Table-driven tests for synthetic_db.py."""

import os
import tempfile
import unittest

import synthetic_db as sd


class NearestFirst(unittest.TestCase):
    DIRS = ["/p/a/inc", "/p/a/src", "/p/b/inc", "/p/b/src/x", "/p/inc"]
    CASES = [
        {"description": "the TU's own dir comes first",
         "filedir": "/p/b/src/x",
         "expected": ["/p/b/src/x", "/p/b/inc", "/p/a/inc", "/p/a/src", "/p/inc"]},
        {"description": "sibling dirs of the same component before other components",
         "filedir": "/p/a/src",
         "expected": ["/p/a/src", "/p/a/inc", "/p/b/inc", "/p/b/src/x", "/p/inc"]},
        {"description": "a TU at the root keeps path order",
         "filedir": "/p",
         "expected": ["/p/a/inc", "/p/a/src", "/p/b/inc", "/p/b/src/x", "/p/inc"]},
        {"description": "a dir that only shares a name prefix is not nearer",
         "filedir": "/p/a/src2",
         "expected": ["/p/a/inc", "/p/a/src", "/p/b/inc", "/p/b/src/x", "/p/inc"]},
        {"description": "no header dirs",
         "filedir": "/p/a", "dirs": [], "expected": []},
    ]

    def test_table(self):
        for c in self.CASES:
            with self.subTest(c["description"]):
                self.assertEqual(
                    sd.nearest_first(c.get("dirs", self.DIRS), c["filedir"]),
                    c["expected"])


class Entries(unittest.TestCase):
    """entries() over a small tree; {r} in a row is the tree's root."""

    TREE = ["format", "top.h", "inc/api.h", "core/signal.h", "core/q.cpp",
            "util/u.h", "util/u.c", "build/gen.h", "build/gen.cpp",
            "kern/k.hip", "doc/readme"]
    CASES = [
        {"description": "an extensionless C++ header name puts its dir on -iquote",
         "file": "core/q.cpp", "has": ["-iquote {r} "], "lacks": ["-I{r} "]},
        {"description": "a C standard header name puts its dir on -iquote",
         "file": "core/q.cpp", "has": ["-iquote {r}/core "], "lacks": ["-I{r}/core "]},
        {"description": "an ordinary header dir stays on -I",
         "file": "core/q.cpp", "has": ["-I{r}/util ", "-I{r}/inc "], "lacks": []},
        {"description": "the TU's own dir precedes other dirs",
         "file": "util/u.c", "order": ["-I{r}/util ", "-I{r}/inc "]},
        {"description": "C++ gets the requested standard",
         "file": "core/q.cpp", "has": ["-x c++ -std=c++20 "], "lacks": []},
        {"description": "C gets c11 whatever the C++ standard",
         "file": "util/u.c", "has": ["-x c -std=c11 "], "lacks": ["c++20"]},
        {"description": ".hip is driven as hip",
         "file": "kern/k.hip", "has": ["-x hip -std=c++20 "], "lacks": []},
        {"description": "extra flags are passed through",
         "file": "util/u.c", "has": [" -DX=1 -c {r}/util/u.c"], "lacks": []},
        {"description": "a dir with no header is not on the path",
         "file": "util/u.c", "has": [], "lacks": ["{r}/doc", "{r}/kern"]},
        {"description": "build/ is skipped: no entry",
         "file": "build/gen.cpp", "expected": None},
        {"description": "build/ is skipped: not on the include path",
         "file": "util/u.c", "has": [], "lacks": ["{r}/build"]},
    ]

    def test_table(self):
        with tempfile.TemporaryDirectory() as r:
            for rel in self.TREE:
                os.makedirs(os.path.dirname(os.path.join(r, rel)), exist_ok=True)
                open(os.path.join(r, rel), "w").close()
            db, _ = sd.entries(r, "c++20", "-DX=1")
            by_file = {os.path.relpath(e["file"], r): e["command"] for e in db}
            for c in self.CASES:
                with self.subTest(c["description"]):
                    cmd = by_file.get(c["file"])
                    if "expected" in c:
                        self.assertEqual(cmd, c["expected"])
                        continue
                    for want in c.get("has", []):
                        self.assertIn(want.format(r=r), cmd)
                    for bad in c.get("lacks", []):
                        self.assertNotIn(bad.format(r=r), cmd)
                    pos = [cmd.index(x.format(r=r)) for x in c.get("order", [])]
                    self.assertEqual(pos, sorted(pos))


if __name__ == "__main__":
    unittest.main()
