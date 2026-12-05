{
  description = "Static analysis infrastructure for rocm-systems";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    flake-utils.url = "github:numtide/flake-utils";
    # LLVM-IR borrow checker, used by .#analysis-borrir (pilot). Pinned to
    # the fork branch feat/c-ownership-refinements by full rev.
    borrir.url = "github:randomizedcoder/borrir/9ffa2f138fbf2d9c177445e9ec06abf35bae7e14";
  };

  outputs = { self, nixpkgs, flake-utils, borrir }:
    flake-utils.lib.eachDefaultSystem (system:
      let
        pkgs = import nixpkgs {
          inherit system;
          # Allow unfree for some analysis tools if needed
          config.allowUnfree = true;
        };

        analysisTargets = import ./nix/analysis {
          inherit pkgs;
          inherit (pkgs) lib;
          src = self;
          borrir = borrir.packages.${system}.borrir;
        };
      in
      {
        # All analysis targets: nix build .#analysis-<tool>
        # Individual tools, per-project, and composites
        packages = analysisTargets;

        # Dev shell with all analysis tools on PATH
        devShells.default = import ./nix/dev-shell.nix {
          inherit pkgs;
        };
      }
    );
}
