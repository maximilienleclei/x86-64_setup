# Local package recipes

The installer builds the recipes in this directory inside the target system.
They are kept with the setup so package sources, versions, and checksums are
reviewable alongside the configuration. Each recipe fetches directly from the
upstream project or vendor archive; repository packages remain installed with
`pacman`.

When updating a recipe, review the upstream release, refresh its pinned
checksums, and run `makepkg --printsrcinfo` from the recipe directory.
