"""Synthetic compile_commands.json for a project CMake cannot configure.

usage: synthetic_db.py SOURCE_DIR OUTPUT_FILE [CXX_STANDARD] [EXTRA_FLAGS]

One entry per source file. Every directory that holds a header goes on the
include path, nearest to the TU first; the drivers' include resolver
(firstparty.py) adds the include roots.
"""

import json
import os
import sys

LANGS = {".c": "c", ".cc": "c++", ".cpp": "c++", ".cxx": "c++",
         ".hip": "hip", ".cu": "cuda"}
HEADER_EXTS = (".h", ".hh", ".hpp", ".hxx", ".inc", ".cuh", ".ipp", ".tcc")
SKIP_DIRS = {"build", "_build", "third_party", ".git", "__pycache__"}

# A project file named like a standard header hijacks that header for every
# TU with its directory on -I: rocr-runtime's `format` script is found for
# `#include <format>`, and hsa-runtime's `core/inc/signal.h` for the
# `<signal.h>` that `<sys/wait.h>` includes. Such directories go on -iquote,
# which only "" includes search.
CXX_HEADERS = """
algorithm any array atomic barrier bit bitset charconv chrono compare complex
concepts condition_variable coroutine deque exception execution expected
filesystem format forward_list fstream functional future generator
initializer_list iomanip ios iosfwd iostream istream iterator latch limits
list locale map mdspan memory memory_resource mutex new numbers numeric
optional ostream print queue random ranges ratio regex scoped_allocator
semaphore set shared_mutex source_location span sstream stack stacktrace
stdexcept stop_token streambuf string string_view syncstream system_error
thread tuple type_traits typeindex typeinfo unordered_map unordered_set
utility valarray variant vector version
""".split()
C_HEADERS = """
assert complex ctype dirent errno fcntl fenv float inttypes limits locale
malloc math memory poll pthread regex sched semaphore setjmp signal stdarg
stdatomic stdbool stddef stdint stdio stdlib string strings syslog termios
threads time uchar unistd wchar wctype
""".split()
STD_NAMES = set(CXX_HEADERS) | {h + ".h" for h in C_HEADERS}


def scan(source_dir):
    """(header dirs, shadowing dirs, [(dir, file, ext)]) under source_dir."""
    header_dirs, shadow_dirs, sources = set(), set(), []
    for root, dirs, files in os.walk(source_dir):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for f in sorted(files):
            ext = os.path.splitext(f)[1]
            if f in STD_NAMES:
                shadow_dirs.add(root)
            if ext in HEADER_EXTS:
                header_dirs.add(root)
            if ext in LANGS:
                sources.append((root, f, ext))
    return sorted(header_dirs), shadow_dirs, sources


def nearest_first(header_dirs, filedir):
    """header_dirs ordered by how much path they share with filedir.

    Every header dir is on the path, so a name used in two places (core.h,
    utils.h) resolves to whichever dir comes first. The TU's own build would
    find the nearest one; the stable sort keeps path order among equals.
    """
    return sorted(header_dirs,
                  key=lambda d: -len(os.path.commonpath([d, filedir])))


def include_flag(d, shadow_dirs):
    return f"-iquote {d}" if d in shadow_dirs else f"-I{d}"


def entries(source_dir, cpp_standard="c++20", extra_flags=""):
    header_dirs, shadow_dirs, sources = scan(source_dir)
    base = " ".join(include_flag(d, shadow_dirs) for d in (
        source_dir, f"{source_dir}/include", f"{source_dir}/src"))
    out = []
    for root, f, ext in sources:
        lang = LANGS[ext]
        std = "c11" if lang == "c" else cpp_standard
        includes = " ".join(include_flag(d, shadow_dirs)
                            for d in nearest_first(header_dirs, root))
        path = os.path.join(root, f)
        out.append({
            "directory": source_dir,
            "file": path,
            "command": f"clang++ -x {lang} -std={std} {base} {includes} "
                       f"{extra_flags} -c {path}",
        })
    return out, len(header_dirs)


def main():
    source_dir, output_file = sys.argv[1:3]
    cpp_standard = sys.argv[3] if len(sys.argv) > 3 else "c++20"
    extra_flags = sys.argv[4] if len(sys.argv) > 4 else ""
    db, ndirs = entries(source_dir, cpp_standard, extra_flags)
    with open(output_file, "w") as fh:
        json.dump(db, fh, indent=2)
    print(f"Generated synthetic compile_commands.json with {len(db)} entries "
          f"({ndirs} include dirs)")


if __name__ == "__main__":
    main()
