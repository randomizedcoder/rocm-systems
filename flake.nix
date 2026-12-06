{
  description = "Static analysis infrastructure for rocm-systems";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    flake-utils.url = "github:numtide/flake-utils";
    # LLVM-IR borrow checker, used by .#analysis-borrir (pilot). Pinned to
    # upstream main by full rev; the fork refinements are merged there.
    borrir.url = "github:fzakaria/borrir/83aa4a7ea86f4e1be4c52a43e42edc0415217c9f";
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
