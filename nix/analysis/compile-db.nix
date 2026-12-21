# Generate compile_commands.json for the rocm-systems repo.
#
# Strategy:
#   1. For each project, attempt cmake -DCMAKE_EXPORT_COMPILE_COMMANDS=ON
#   2. Projects that fail cmake configure get a synthetic fallback
#   3. All per-project databases are merged into one
#
# The synthetic fallback generates minimal compile_commands.json entries
# that are sufficient for clang-tidy, cppcheck, and iwyu to parse most code
# without full dependency resolution.
#
{ pkgs, lib, src, projects }:

let
  # Common third-party dev headers many ROCm subprojects need. Provisioning
  # these (a) lets dep-light projects actually cmake-configure and (b) raises
  # synthetic-DB parse coverage so the path-sensitive analyzers see real code
  # instead of dying on a missing include.
  commonDeps = with pkgs; [
    libmnl msgpack-cxx zstd numactl libdrm boost gtest
    elfutils pciutils ncurses openssl
    # Headers the synthetic TUs stopped at most often (2026-12 coverage pass).
    abseil-cpp fmt rdma-core sqlite libcap yaml-cpp zlib ffmpeg
    xorg.libX11 xorgproto libGL rocmPackages.rocm-comgr
  ];

  # -isystem flags for the provisioned deps, injected into every synthetic
  # entry so clang/gcc resolve their headers without a full SDK.
  depIncludeFlags =
    lib.concatMapStringsSep " " (d: "-isystem ${lib.getDev d}/include") commonDeps;

  # In-tree HIP platform includes + libdrm subdirs (best-effort; nonexistent
  # -I dirs are harmless).
  hipIncludeFlags = lib.concatStringsSep " " [
    "-I${src}/projects/clr/hipamd/include"
    "-I${src}/projects/clr/rocclr/include"
    "-I${src}/projects/clr/hipamd/include/hip"
    "-isystem ${lib.getDev pkgs.libdrm}/include/libdrm"
    "-isystem ${lib.getDev pkgs.libdrm}/include/drm"
    "-isystem ${lib.getDev pkgs.libnl}/include/libnl3"
  ];

  # Stubs for the headers CMake's configure_file() would generate (version.h,
  # *_config.h, amd-dbgapi.h, ...), searched last so they never shadow a real
  # header. See ./drivers/configure_stubs.py.
  configureStubs = pkgs.runCommand "configure-stubs" {
    nativeBuildInputs = [ pkgs.python3 ];
  } ''
    python3 ${./drivers/configure_stubs.py} ${src} $out
  '';

  # HIP compiles behind the AMD platform macros; -ferror-limit=0 lets clang keep
  # analysing past still-unresolved *external* headers instead of bailing at the
  # first fatal. (gcc-analyzer strips clang-only -f flags when it re-drives.)
  extraSyntheticFlags =
    "-D__HIP_PLATFORM_AMD__=1 -D__HIP_PLATFORM_HCC__=1 -ferror-limit=0 "
    + "${depIncludeFlags} ${hipIncludeFlags} -idirafter ${configureStubs}";

  # Python script to generate a synthetic compile_commands.json
  # for projects where cmake configure fails (missing ROCm deps, etc.).
  syntheticDbScript = pkgs.writeText "synthetic-compile-db.py" ''
    """Generate synthetic compile_commands.json from source file discovery."""
    import json
    import os
    import sys

    source_dir = sys.argv[1]
    output_file = sys.argv[2]
    cpp_standard = sys.argv[3] if len(sys.argv) > 3 else "c++20"
    extra_flags = sys.argv[4] if len(sys.argv) > 4 else ""

    extensions = {
        '.c': 'c',
        '.cc': 'c++',
        '.cpp': 'c++',
        '.cxx': 'c++',
        '.hip': 'hip',
        '.cu': 'cuda',
    }
    header_exts = ('.h', '.hh', '.hpp', '.hxx', '.inc', '.cuh', '.ipp', '.tcc')

    # Directories to skip
    skip_dirs = {'build', '_build', 'third_party', '.git', '__pycache__'}

    # Single walk: collect every directory that holds a header (for -I
    # resolution of the file's own siblings/project headers) and every source
    # file to emit an entry for.
    # An extensionless file named like a standard header (rocr-runtime's
    # `format` script) would hijack `#include <format>` from any dir on the
    # -I path; such dirs go on -iquote instead, which only "" includes search.
    std_header_names = {
        'algorithm', 'any', 'array', 'atomic', 'barrier', 'bit', 'bitset',
        'charconv', 'chrono', 'compare', 'complex', 'concepts',
        'condition_variable', 'coroutine', 'deque', 'exception', 'execution',
        'expected', 'filesystem', 'format', 'forward_list', 'fstream',
        'functional', 'future', 'generator', 'initializer_list', 'iomanip',
        'ios', 'iosfwd', 'iostream', 'istream', 'iterator', 'latch', 'limits',
        'list', 'locale', 'map', 'mdspan', 'memory', 'memory_resource',
        'mutex', 'new', 'numbers', 'numeric', 'optional', 'ostream', 'print',
        'queue', 'random', 'ranges', 'ratio', 'regex', 'scoped_allocator',
        'semaphore', 'set', 'shared_mutex', 'source_location', 'span',
        'sstream', 'stack', 'stacktrace', 'stdexcept', 'stop_token',
        'streambuf', 'string', 'string_view', 'syncstream', 'system_error',
        'thread', 'tuple', 'type_traits', 'typeindex', 'typeinfo',
        'unordered_map', 'unordered_set', 'utility', 'valarray', 'variant',
        'vector', 'version',
    }
    shadow_dirs = set()
    header_dirs = set()
    source_files = []
    for root, dirs, files in os.walk(source_dir):
        # Prune excluded directories
        dirs[:] = [d for d in dirs if d not in skip_dirs]

        for f in files:
            _, ext = os.path.splitext(f)
            if not ext and f in std_header_names:
                shadow_dirs.add(root)
            if ext in header_exts:
                header_dirs.add(root)
            if ext in extensions:
                source_files.append((root, f, ext))

    header_dirs = sorted(header_dirs)

    def nearest_first(filedir):
        # Every header dir is on the path, so a name used in two places
        # (core.h, utils.h) resolves to whichever dir comes first. Put the
        # dirs closest to the TU first, as its own build would; the stable
        # sort keeps path order among equals.
        return sorted(header_dirs,
                      key=lambda d: -len(os.path.commonpath([d, filedir])))

    def inc(d):
        return f'-iquote {d}' if d in shadow_dirs else f'-I{d}'

    base_includes = ' '.join(inc(d) for d in (
        source_dir, f'{source_dir}/include', f'{source_dir}/src'))

    entries = []
    for root, f, ext in source_files:
        filepath = os.path.join(root, f)
        lang = extensions[ext]
        proj_includes = ' '.join(inc(d) for d in nearest_first(root))

        if lang == 'c':
            std_flag = '-std=c11'
            lang_flag = '-x c'
        elif lang == 'hip':
            std_flag = f'-std={cpp_standard}'
            lang_flag = '-x hip'
        elif lang == 'cuda':
            std_flag = f'-std={cpp_standard}'
            lang_flag = '-x cuda'
        else:
            std_flag = f'-std={cpp_standard}'
            lang_flag = '-x c++'

        command = (
            f'clang++ {lang_flag} {std_flag} '
            f'{base_includes} {proj_includes} {extra_flags} -c {filepath}'
        )
        entries.append({
            'directory': source_dir,
            'file': filepath,
            'command': command,
        })

    with open(output_file, 'w') as fh:
        json.dump(entries, fh, indent=2)

    print(
        f"Generated synthetic compile_commands.json with {len(entries)} entries "
        f"({len(header_dirs)} include dirs)"
    )
  '';

  # Python script to merge multiple compile_commands.json files.
  mergeDbScript = pkgs.writeText "merge-compile-dbs.py" ''
    """Merge multiple compile_commands.json files, deduplicating by file path."""
    import json
    import os
    import sys

    output_file = sys.argv[1]
    input_files = sys.argv[2:]

    seen_files = set()
    merged = []

    for input_file in input_files:
        if not os.path.exists(input_file):
            continue
        with open(input_file) as f:
            try:
                db = json.load(f)
            except json.JSONDecodeError:
                print(f"WARNING: Skipping malformed {input_file}")
                continue

        for entry in db:
            fpath = entry.get('file', ''')
            if fpath not in seen_files:
                seen_files.add(fpath)
                merged.append(entry)

    with open(output_file, 'w') as f:
        json.dump(merged, f, indent=2)

    print(f"Merged {len(merged)} entries from {len(input_files)} databases")
  '';

  # Generate compile_commands.json for a single project.
  # Falls back to synthetic generation if cmake configure fails.
  mkProjectCompileDb = project:
    pkgs.runCommand "compile-db-${project.name}" {
      nativeBuildInputs = (with pkgs; [ cmake python3 gnumake pkg-config ]) ++ commonDeps;
    } ''
      mkdir -p $out

      echo "=== Generating compile_commands.json for ${project.name} ==="

      # Copy source to writable directory (cmake needs to write)
      cp -r ${project.path} source
      chmod -R u+w source

      # Attempt cmake configure
      if cmake -B source/build \
        -DCMAKE_EXPORT_COMPILE_COMMANDS=ON \
        -DCMAKE_C_COMPILER=${pkgs.gcc}/bin/gcc \
        -DCMAKE_CXX_COMPILER=${pkgs.gcc}/bin/g++ \
        -S source 2>&1 | tee configure.log; then

        if [ -f source/build/compile_commands.json ]; then
          # The DB points into this sandbox ($PWD/source). Keep the headers
          # CMake generated under $out/build and point the paths at the store
          # copies, or the drivers' first-party filter drops every entry.
          mkdir -p $out/build
          (cd source/build && find . -type f \( -name '*.h' -o -name '*.hpp' \
            -o -name '*.hh' -o -name '*.inc' -o -name '*.def' \) \
            -exec cp --parents {} $out/build/ \;)
          sed -e "s|$PWD/source/build|$out/build|g" \
              -e "s|$PWD/source|${project.path}|g" \
            source/build/compile_commands.json > $out/compile_commands.json
          echo "cmake" > $out/method.txt
          echo "Generated compile_commands.json via cmake for ${project.name}"
        else
          echo "cmake configured but no compile_commands.json found, using synthetic"
          ${pkgs.python3}/bin/python3 ${syntheticDbScript} \
            ${project.path} $out/compile_commands.json c++20 "${extraSyntheticFlags}"
          echo "synthetic" > $out/method.txt
        fi
      else
        echo "cmake configure failed, using synthetic compile_commands.json"
        ${pkgs.python3}/bin/python3 ${syntheticDbScript} \
          ${project.path} $out/compile_commands.json c++20 "${extraSyntheticFlags}"
        echo "synthetic" > $out/method.txt
      fi
    '';

  # Per-project compile databases.
  projectDbs = builtins.listToAttrs (
    map (p: {
      name = p.name;
      value = mkProjectCompileDb p;
    }) projects.all
  );

  # Merged compile database covering all projects.
  mergedDb = pkgs.runCommand "compile-db-merged" {
    nativeBuildInputs = [ pkgs.python3 ];
  } ''
    mkdir -p $out

    ${pkgs.python3}/bin/python3 ${mergeDbScript} \
      $out/compile_commands.json \
      ${lib.concatMapStringsSep " \\\n      "
        (p: "${projectDbs.${p.name}}/compile_commands.json")
        projects.all}
  '';

in
{
  # Individual project compile databases.
  inherit projectDbs;

  # Merged compile database for whole-repo analysis.
  inherit mergedDb;

  # For use in tool derivations.
  inherit mkProjectCompileDb;
}
