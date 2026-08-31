# Local package recipes

The installer builds the recipes in this directory inside the target system.
They are kept with the setup so package sources, versions, and checksums are
reviewable alongside the configuration. Each recipe fetches directly from the
upstream project or vendor archive; repository packages remain installed with
`pacman`.

When updating a recipe, review the upstream release, refresh its pinned
checksums, and run `makepkg --printsrcinfo` from the recipe directory.

Build source downloads and generated package archives are persisted under
`/var/cache/arch-setup/local-packages`. Temporary recipe worktrees remain in
`/var/tmp` and are removed after each package is built. Static recipes are
reused when their checked-in recipe files have not changed; recipes that track
rolling upstream releases are rebuilt on each update.
