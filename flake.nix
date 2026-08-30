{
  description = "Music Assistant 'hitster' plugin: scan QR codes to play songs once";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs = { self, nixpkgs }:
    let
      forAllSystems = nixpkgs.lib.genAttrs nixpkgs.lib.systems.flakeExposed;
    in
    {
      packages = forAllSystems (system:
        let
          pkgs = nixpkgs.legacyPackages.${system};
          mass-hitster = pkgs.music-assistant.overrideAttrs (old: {
            postInstall = (old.postInstall or "") + ''
              echo "Injecting hitster provider into the music-assistant providers directory"
              for d in "$out"/lib/python*/site-packages; do
                mkdir -p "$d/music_assistant/providers/hitster"
                cp -r ${./hitster}/. "$d/music_assistant/providers/hitster/"
              done
            '';
          });
        in
        {
          inherit mass-hitster;
          default = mass-hitster;
        });

      apps = forAllSystems (system: {
        default = {
          type = "app";
          program = "${self.packages.${system}.mass-hitster}/bin/mass";
        };
      });

      devShells = forAllSystems (system: { default = self.packages.${system}.mass-hitster; });
    };
}
