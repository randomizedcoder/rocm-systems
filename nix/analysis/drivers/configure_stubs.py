"""Stub the headers that CMake's configure_file() would generate.

usage: configure_stubs.py SOURCE_ROOT OUTPUT_DIR

The synthetic compile DB never runs CMake, so every TU that includes a
generated header (`rocprofiler-sdk/version.h`, `rocshmem_config.h`,
`amd-dbgapi.h`, ...) stops at that #include and is never analysed. This
writes a stub for each `*.h.in` / `*.hpp.in` template under OUTPUT_DIR, at
every spelling the tree uses to include it, so the drivers can add
`-idirafter OUTPUT_DIR`. Being searched last, the stubs never shadow a real
header.

Values are unknown without CMake, so substitutions are neutral: `@VAR@` and
`${VAR}` become 0, `#cmakedefine01 VAR` becomes 0 and `#cmakedefine VAR`
is left undefined.
"""

import os
import re
import sys

TEMPLATE_EXTS = (".h.in", ".hpp.in")
SKIP_DIRS = {".git", "build", "_build"}
INCLUDE_RE = re.compile(r'^\s*#\s*include\s*[<"]([^>"]+)[>"]', re.M)
CMAKEDEFINE01_RE = re.compile(r"^(\s*)#\s*cmakedefine01\s+(\w+).*$", re.M)
CMAKEDEFINE_RE = re.compile(r"^(\s*)#\s*cmakedefine\s+(\w+).*$", re.M)
VAR_RE = re.compile(r"@\w+@|\$\{\w+\}")


def render(text):
    """configure_file() with every variable unknown."""
    text = CMAKEDEFINE01_RE.sub(r"\1#define \2 0", text)
    text = CMAKEDEFINE_RE.sub(r"\1/* #undef \2 */", text)
    return VAR_RE.sub("0", text)


def output_name(template):
    """`a/b/version.h.in` -> `version.h`."""
    return os.path.basename(template)[: -len(".in")]


def pick_template(spelling, templates):
    """The template an include spelling refers to, or None if ambiguous.

    `templates` are repo-relative template paths with the same output name
    as the spelling. A template whose output path ends with the spelling
    wins; otherwise a lone template is used as is (`rocshmem/x.h` for
    `cmake/x.h.in`). Several candidates and no path match: no stub, rather
    than a guess.
    """
    ends = [t for t in templates
            if (t[: -len(".in")]).endswith("/" + spelling)
            or t[: -len(".in")] == spelling]
    if len(ends) == 1:
        return ends[0]
    if not ends and len(templates) == 1:
        return templates[0]
    return None


def plan(templates, spellings, headers=()):
    """{spelling: template} for every include spelling that names a template.

    A spelling that a real header in the tree already provides (`headers`,
    repo-relative) gets no stub: the include resolver only adds a root when
    clang reports "file not found", so a stub there would hide the header.
    """
    real = set()
    for h in headers:
        parts = h.split("/")
        real.update("/".join(parts[i:]) for i in range(len(parts)))
    by_name = {}
    for t in templates:
        by_name.setdefault(output_name(t), []).append(t)
    out = {}
    for s in sorted(spellings):
        if s.startswith("/") or ".." in s.split("/") or s in real:
            continue
        cands = by_name.get(os.path.basename(s))
        if cands:
            t = pick_template(s, sorted(cands))
            if t:
                out[s] = t
    return out


def scan(root):
    templates, headers, spellings = [], [], set()
    for d, dirs, files in os.walk(root):
        dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
        for f in files:
            p = os.path.join(d, f)
            if f.endswith(TEMPLATE_EXTS):
                templates.append(os.path.relpath(p, root))
                continue
            if f.endswith((".h", ".hh", ".hpp", ".hxx", ".inc")):
                headers.append(os.path.relpath(p, root))
            if f.endswith((".h", ".hh", ".hpp", ".c", ".cc", ".cpp", ".cxx", ".hip")):
                try:
                    with open(p, errors="replace") as fh:
                        spellings.update(INCLUDE_RE.findall(fh.read()))
                except OSError:
                    pass
    return templates, headers, spellings


def main():
    root, out = sys.argv[1:3]
    templates, headers, spellings = scan(root)
    mapping = plan(templates, spellings, headers)
    for spelling, template in mapping.items():
        dst = os.path.join(out, spelling)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(os.path.join(root, template), errors="replace") as fh:
            text = render(fh.read())
        with open(dst, "w") as fh:
            fh.write(f"/* stub of {template} for static analysis */\n" + text)
    print(f"configure-stubs: {len(templates)} templates, {len(mapping)} stubbed spellings")


if __name__ == "__main__":
    main()
