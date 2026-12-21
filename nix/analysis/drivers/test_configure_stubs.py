"""Table-driven tests for configure_stubs.py."""

import unittest

import configure_stubs as cs


class Render(unittest.TestCase):
    CASES = [
        {"description": "@VAR@ becomes 0",
         "input": "#define V @PROJECT_VERSION_MAJOR@\n",
         "expected": "#define V 0\n"},
        {"description": "${VAR} becomes 0",
         "input": "#define V ${NCCL_MAJOR}\n",
         "expected": "#define V 0\n"},
        {"description": "@VAR@ inside a string literal",
         "input": '#define S "@VERSION_STRING@"\n',
         "expected": '#define S "0"\n'},
        {"description": "#cmakedefine01 defines 0",
         "input": "#cmakedefine01 HAVE_X\n",
         "expected": "#define HAVE_X 0\n"},
        {"description": "#cmakedefine with a value stays undefined",
         "input": "#cmakedefine HAVE_Y @HAVE_Y@\n",
         "expected": "/* #undef HAVE_Y */\n"},
        {"description": "indented #cmakedefine keeps its indent",
         "input": "  #  cmakedefine Z\n",
         "expected": "  /* #undef Z */\n"},
        {"description": "plain text is unchanged",
         "input": "#pragma once\nint x;\n",
         "expected": "#pragma once\nint x;\n"},
        {"description": "lone @ and $ are not variables",
         "input": "// a@b.c $x {y}\n",
         "expected": "// a@b.c $x {y}\n"},
        {"description": "empty input",
         "input": "",
         "expected": ""},
    ]

    def test_table(self):
        for c in self.CASES:
            with self.subTest(c["description"]):
                self.assertEqual(cs.render(c["input"]), c["expected"])


class Plan(unittest.TestCase):
    T = [
        "rocshmem/cmake/rocshmem_config.h.in",
        "sdk/include/rocprofiler-sdk/version.h.in",
        "sdk/lib/aqlprofile/version.h.in",
        "aql/include/aqlprofile-sdk/version.h.in",
        "dbgapi/include/amd-dbgapi.h.in",
        "reg/lib/details/library_config.hpp.in",
    ]
    CASES = [
        {"description": "lone template, bare spelling",
         "spellings": ["rocshmem_config.h"],
         "expected": {"rocshmem_config.h": "rocshmem/cmake/rocshmem_config.h.in"}},
        {"description": "lone template, prefixed spelling that does not match its path",
         "spellings": ["rocshmem/rocshmem_config.h"],
         "expected": {"rocshmem/rocshmem_config.h": "rocshmem/cmake/rocshmem_config.h.in"}},
        {"description": "ambiguous name resolved by path suffix",
         "spellings": ["rocprofiler-sdk/version.h", "lib/aqlprofile/version.h",
                       "aqlprofile-sdk/version.h"],
         "expected": {
             "rocprofiler-sdk/version.h": "sdk/include/rocprofiler-sdk/version.h.in",
             "lib/aqlprofile/version.h": "sdk/lib/aqlprofile/version.h.in",
             "aqlprofile-sdk/version.h": "aql/include/aqlprofile-sdk/version.h.in"}},
        {"description": "ambiguous bare name is not stubbed",
         "spellings": ["version.h"],
         "expected": {}},
        {"description": "ambiguous name with an unknown prefix is not stubbed",
         "spellings": ["other/version.h"],
         "expected": {}},
        {"description": ".hpp.in template",
         "spellings": ["details/library_config.hpp"],
         "expected": {"details/library_config.hpp": "reg/lib/details/library_config.hpp.in"}},
        {"description": "spelling with no template",
         "spellings": ["stdio.h", "hip/hip_runtime.h"],
         "expected": {}},
        {"description": "absolute and parent-relative spellings are skipped",
         "spellings": ["/usr/include/amd-dbgapi.h", "../amd-dbgapi.h"],
         "expected": {}},
        {"description": "no spellings",
         "spellings": [],
         "expected": {}},
        {"description": "a real header with the same spelling wins over a lone template",
         "spellings": ["rocshmem/rocshmem_config.h"],
         "headers": ["other/include/rocshmem/rocshmem_config.h"],
         "expected": {}},
        {"description": "a real header with another spelling does not block the stub",
         "spellings": ["rocshmem_config.h"],
         "headers": ["other/include/rocshmem/rocshmem_config.hpp"],
         "expected": {"rocshmem_config.h": "rocshmem/cmake/rocshmem_config.h.in"}},
    ]

    def test_table(self):
        for c in self.CASES:
            with self.subTest(c["description"]):
                self.assertEqual(cs.plan(self.T, c["spellings"], c.get("headers", ())),
                                 c["expected"])


if __name__ == "__main__":
    unittest.main()
