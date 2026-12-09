#!/bin/bash
# Fills ~/app/Proton, the home of the Proton sandbox (config/app/Proton/Proton.sh), with what
# the Digital Play Interface needs to play Windows games without Steam:
#   version/<build>/                 the Proton build (GE-Proton), pinned below
#   .local/share/umu/                umu's Steam Linux Runtime (umu fetches and updates it)
#   prefix/                          one Wine prefix per game (the games make them)
# Run as the user during the build (build/ne_setup_app_data.py, setup_proton).
# What's already there is kept: only a missing build is downloaded, and checked
# against the checksum pinned here. To update it, change its version and
# checksum; the interface uses the newest build present.

set -euo pipefail

proton_home="/home/max/app/Proton"

# GE-Proton: https://github.com/GloriousEggroll/proton-ge-custom/releases
ge_version="GE-Proton11-12"
ge_archive="$ge_version-x86_64.tar.gz"
ge_folder="$ge_version-x86_64"  # The folder the archive holds
ge_sha512="2e37447902529c9fc39138dc0b3f24aed3513b59a190b825e6b4a668e49e2033bdf6b8a7998e8686e067bbb3f61f3a6633e2408f0cc96f6dad983bd18e2db31e"
ge_url="https://github.com/GloriousEggroll/proton-ge-custom/releases/download/$ge_version/$ge_archive"

mkdir -p "$proton_home/version" "$proton_home/prefix"
work="$(mktemp -d "$proton_home/.setup.XXXXXX")"
trap 'rm -rf "$work"' EXIT

# download <url> <file> <sha512> <checksum>
download() {
  curl -fsSL --retry 3 -o "$2" "$1"
  echo "$4  $2" | "${3}sum" --check --quiet
}

if [ ! -x "$proton_home/version/$ge_folder/proton" ]; then
  echo "Installing $ge_version"
  download "$ge_url" "$work/$ge_archive" sha512 "$ge_sha512"
  mkdir "$work/ge"
  tar -xzf "$work/$ge_archive" -C "$work/ge"
  rm -rf "${proton_home:?}/version/$ge_folder"
  mv "$work/ge/$ge_folder" "$proton_home/version/$ge_folder"
fi

# umu's runtime, fetched (or updated) the way the sandbox would, with the same
# HOME and XDG folders: umu sets it up for the Proton build, then runs `true`
# in it. Games run offline afterwards (config/app/Proton/Proton.sh: no runtime update then).
echo "Setting up umu's runtime"
(
  cd "$work"
  env HOME="$proton_home" \
    XDG_DATA_HOME="$proton_home/.local/share" \
    XDG_CONFIG_HOME="$proton_home/.config" \
    XDG_CACHE_HOME="$proton_home/.cache" \
    XDG_STATE_HOME="$proton_home/.local/state" \
    UMU_NO_PROTON=1 GAMEID=0 PROTONPATH="$proton_home/version/$ge_folder" \
    umu-run /usr/bin/true
) || echo "umu-run did not finish (the runtime may still be in place)" >&2
if [ ! -d "$proton_home/.local/share/umu/steamrt4" ]; then
  echo "umu's runtime is missing: $proton_home/.local/share/umu/steamrt4" >&2
  exit 1
fi
