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

  # Synthetic compile_commands.json for projects where cmake configure
  # fails (missing ROCm deps, etc.). See ./drivers/synthetic_db.py.
  syntheticDbScript = ./drivers/synthetic_db.py;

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
