"""Thread-job escape analysis on the clang AST (libclang).

usage: thread-escape.py COMPILE_DB_DIR OUTPUT_DIR LIBCLANG_SO

Ported from ClickHouse's nix/analysis/drivers/thread-escape.py (branch
`nix`); only the pool/scheduling tables, the TU selection and the search
path setup are ROCm-specific.

The rule for work on another thread: a job must not use by
reference anything that can be destroyed before the job is joined,
including when a later scheduling throws. Locals are destroyed in reverse
order of declaration, so the pattern

    TaskGroup group(n);                 // joined in its destructor
    std::vector<Result> results;        // declared after: destroyed first
    group.exec([&] { results.push_back(...); });

lets the job write to a destroyed vector when the scope unwinds early (an
exception from a later schedule, a return). This checker finds, per
function, every local pool / runner / thread object, every lambda handed to
it, and every local the lambda captures by reference that is declared after
the pool. Locals of reference type are skipped: capturing a reference by
reference refers to the object it is bound to.

Only TUs whose text mentions a scheduling API are parsed. Writes
report.txt, unique.txt, count.txt, by-check.txt and coverage.txt.
"""

import json
import os
import re
import sys
from concurrent.futures import ProcessPoolExecutor

import firstparty as fp

# Objects that join their jobs in the destructor. Plain std::thread is left
# out on purpose: its destructor calls std::terminate instead of joining.
# ROCm local pools: rocprofiler-sdk TaskGroup (exec/async), hipfile
# ThreadPool, PTL ThreadPool/TaskGroup.
POOL_TYPE = re.compile(
    r"\b(ThreadPool|TaskGroup|thread_pool|task_group|std::jthread|"
    r"std::__1::jthread)\b")
SCHEDULE = {"exec", "async", "run", "enqueue", "submit", "add_task",
            "schedule", "operator()", "operator="}
PREFILTER = re.compile(r"ThreadPool|TaskGroup|thread_pool|task_group|jthread")

cindex = None


def init(libclang):
    global cindex
    import clang.cindex as ci
    if not ci.Config.loaded:
        ci.Config.set_library_file(libclang)
    cindex = ci


def compile_args(flags, extra):
    return flags + extra + ["-Wno-everything"]


def capture_info(lam, tu):
    """(default_by_ref, explicit_by_ref_names, explicit_by_value_names)."""
    toks = [t.spelling for t in tu.get_tokens(extent=lam.extent)]
    if not toks or toks[0] != "[":
        return False, set(), set()
    depth, intro = 0, []
    for t in toks:
        if t == "[":
            depth += 1
            if depth == 1:
                continue
        elif t == "]":
            depth -= 1
            if depth == 0:
                break
        intro.append(t)
    items, cur = [], []
    for t in intro:
        if t == "," and cur:
            items.append(cur)
            cur = []
        else:
            cur.append(t)
    if cur:
        items.append(cur)
    default_ref, by_ref, by_val = False, set(), set()
    for it in items:
        if it == ["&"]:
            default_ref = True
        elif it[0] == "&" and len(it) >= 2:
            by_ref.add(it[1])
        elif it[0] not in ("=", "this", "*") and len(it) >= 1:
            by_val.add(it[0])
    return default_ref, by_ref, by_val


def walk(c):
    yield c
    for ch in c.get_children():
        yield from walk(ch)


def offset(c):
    return c.extent.start.offset


def within(c, outer):
    return (c.extent.start.file and outer.extent.start.file
            and c.extent.start.file.name == outer.extent.start.file.name
            and outer.extent.start.offset <= c.extent.start.offset <= outer.extent.end.offset)


def referenced_var(c):
    """The local VarDecl an expression names, looking through casts."""
    K = cindex.CursorKind
    for n in walk(c):
        if n.kind == K.DECL_REF_EXPR and n.referenced is not None \
                and n.referenced.kind == K.VAR_DECL:
            return n.referenced
        if n.kind == K.LAMBDA_EXPR:
            return None
    return None


def analyse_function(fn, tu, main_file, findings):
    K = cindex.CursorKind
    locals_ = {}
    pools = {}
    for n in walk(fn):
        if n.kind == K.VAR_DECL and n.location.file \
                and n.location.file.name == main_file \
                and n.storage_class != cindex.StorageClass.STATIC:
            locals_[n.hash] = n
            if POOL_TYPE.search(n.type.get_canonical().spelling) \
                    or POOL_TYPE.search(n.type.spelling):
                pools[n.hash] = n

    if not pools:
        return

    def lambdas_scheduled():
        for n in walk(fn):
            # pool.schedule(lambda) / runner(lambda)
            if n.kind == K.CALL_EXPR and n.spelling in SCHEDULE:
                children = list(n.get_children())
                if not children:
                    continue
                # Member calls put the object first; overloaded operators
                # (`t = std::jthread(...)`) may put the operator's own
                # DeclRefExpr first, so take the first child naming a pool.
                idx, target = None, None
                for i, ch in enumerate(children):
                    v = referenced_var(ch)
                    if v is not None and v.hash in pools:
                        idx, target = i, v
                        break
                if target is None:
                    continue
                for arg in children[idx + 1:]:
                    for m in walk(arg):
                        if m.kind == K.LAMBDA_EXPR:
                            yield pools[target.hash], m, n
                            break
            # ThreadFromGlobalPool t(lambda) / std::thread t(lambda)
            if n.kind == K.VAR_DECL and n.hash in pools:
                for m in walk(n):
                    if m.kind == K.LAMBDA_EXPR:
                        yield n, m, n
                        break

    for pool, lam, site in lambdas_scheduled():
        default_ref, by_ref, by_val = capture_info(lam, tu)
        if not default_ref and not by_ref:
            continue
        reported = set()
        # Only the body runs on the other thread: init-captures
        # (`[x = v[i++]]`) are evaluated when the lambda is created.
        body = [c for c in lam.get_children() if c.kind == K.COMPOUND_STMT]
        if not body:
            continue
        for n in walk(body[-1]):
            if n.kind != K.DECL_REF_EXPR or n.referenced is None:
                continue
            v = n.referenced
            if v.kind != K.VAR_DECL or v.hash not in locals_ or within(v, lam):
                continue
            name = v.spelling
            captured_by_ref = name in by_ref or (default_ref and name not in by_val)
            if not captured_by_ref or v.hash == pool.hash or name in reported:
                continue
            # A reference captured by reference names its referent, whose
            # lifetime is what matters, not the reference variable's
            # (`auto & x = outer[i];`, `for (const auto & p : parts)`).
            # References bound to temporaries are missed by this rule.
            if v.type.kind in (cindex.TypeKind.LVALUEREFERENCE, cindex.TypeKind.RVALUEREFERENCE):
                continue
            if offset(v) > offset(pool):
                reported.add(name)
                loc = site.location
                findings.add(
                    f"{loc.file.name}:{loc.line}:{loc.column}: warning: job on "
                    f"'{pool.spelling}' (declared at line {pool.location.line}) "
                    f"captures '{name}' by reference, declared after it at line "
                    f"{v.location.line}: destroyed first if the scope unwinds "
                    f"[thread-escape-declared-after-pool]")


def analyse(args):
    (path, flags), libclang, extra = args
    import subprocess
    # Find the include roots with the real compiler first (see
    # firstparty.resolve); libclang then parses with the same flags.
    flags, _ = fp.resolve(path, flags, lambda fl: subprocess.run(
        ["clang++", "-x", "c++", "-fsyntax-only", "-Wno-everything"] + fl + [path],
        capture_output=True, text=True, timeout=300))
    init(libclang)
    K = cindex.CursorKind
    index = cindex.Index.create()
    try:
        tu = index.parse(path, args=["-x", "c++"] + compile_args(flags, extra),
                         options=0)
    except cindex.TranslationUnitLoadError as ex:
        return path, f"parse failed: {ex}", []
    errors = [d for d in tu.diagnostics if d.severity >= cindex.Diagnostic.Error]
    findings = set()
    main_file = path
    for c in walk(tu.cursor):
        if c.kind in (K.FUNCTION_DECL, K.CXX_METHOD, K.CONSTRUCTOR, K.DESTRUCTOR,
                      K.FUNCTION_TEMPLATE) and c.is_definition() \
                and c.location.file and c.location.file.name == main_file:
            analyse_function(c, tu, main_file, findings)
    status = "ok" if not errors else f"{len(errors)} compile errors"
    return path, status, sorted(findings)


def wrapper_args():
    """-isystem/-resource-dir flags reproducing the nix clang++ wrapper's
    search path, since libclang does not run the wrapper."""
    import subprocess
    p = subprocess.run(["clang++", "-E", "-x", "c++", "-v", "-", "-o", "/dev/null"],
                       input="", capture_output=True, text=True)
    dirs, inside = [], False
    for line in p.stderr.splitlines():
        if line.startswith("#include <...> search starts here:"):
            inside = True
            continue
        if line.startswith("End of search list."):
            break
        if inside:
            dirs.append(line.strip().split(" (")[0])
    rd = subprocess.run(["clang++", "-print-resource-dir"], capture_output=True,
                        text=True).stdout.strip()
    out = [f"-resource-dir={rd}"] if rd else []
    for d in dirs:
        out += ["-isystem", d]
    return out


def main():
    db_dir, output_dir, libclang = sys.argv[1:4]
    units = []
    for path, flags in fp.load_units(db_dir, fp.CXX_EXTS):
        try:
            with open(path, errors="replace") as fh:
                if not PREFILTER.search(fh.read()):
                    continue
        except OSError:
            continue
        units.append((path, flags))
    extra = wrapper_args()

    jobs = int(os.environ.get("NIX_BUILD_CORES") or 0) or os.cpu_count() or 4
    unique, failed, ok = set(), [], 0
    with open(os.path.join(output_dir, "report.txt"), "w") as report, \
            ProcessPoolExecutor(max_workers=jobs) as pool:
        for path, status, found in pool.map(analyse, [(u, libclang, extra) for u in units]):
            if status == "ok":
                ok += 1
            else:
                failed.append(f"{fp.rel(path)}: {status}")
            found = [fp.rel(f) for f in found]
            if found:
                report.write(f"== {fp.rel(path)} ({status}) ==\n" + "\n".join(found) + "\n\n")
            unique.update(found)

    fp.write_outputs(output_dir, "thread-escape", unique,
                     f"units={len(units)} ok={ok} failed={len(failed)} "
                     f"findings={len(unique)}", failed)


if __name__ == "__main__":
    main()
