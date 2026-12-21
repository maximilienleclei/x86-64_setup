#!/bin/bash
# Fills ~/app/Proton, the home of the Proton sandbox (config/app/Proton/Proton.sh), with what
# the Digital Play Interface needs to play Windows games without Steam:
#   version/<build>/                 the Proton builds (GE-Proton): the newest, and those games go back to
#   .local/share/umu/                umu's Steam Linux Runtime (umu fetches and updates it)
#   prefix/                          one Wine prefix per game (the games make them)
#   games.json                       which build each game plays with (the interface's play/proton.py)
#
#   setup.sh <archive URL> <its SHA-256>     the newest build, as its project publishes it
#   setup.sh                                 it couldn't be asked: with the builds already here
#
# Run as the user during the build (build/ne_setup_app_data.py, setup_proton).
# What's already there is kept: only a missing build is downloaded. A download that
# fails stops the build only when there is no Proton build at all.

set -euo pipefail

proton_home="/home/max/app/Proton"
url="${1:-}"
sha256="${2:-}"

mkdir -p "$proton_home/version" "$proton_home/prefix"
work="$(mktemp -d "$proton_home/.setup.XXXXXX")"
trap 'rm -rf "$work"' EXIT

# install_build <folder> (the one the archive holds, named after it)
install_build() {
  echo "Installing $1"
  curl -fsSL --retry 3 -o "$work/proton.tar.gz" "$url" || return 1
  echo "$sha256  $work/proton.tar.gz" | sha256sum --check --quiet || return 1
  mkdir "$work/ge" || return 1
  tar -xzf "$work/proton.tar.gz" -C "$work/ge" || return 1
  [ -x "$work/ge/$1/proton" ] || return 1
  rm -rf "${proton_home:?}/version/$1"
  mv "$work/ge/$1" "$proton_home/version/$1"
}

if [ -n "$url" ]; then
  build="$(basename "$url" .tar.gz)"
  if [ ! -x "$proton_home/version/$build/proton" ]; then
    install_build "$build" || echo "Could not install $build: Proton stays as it is" >&2
  fi
fi

newest="$(find "$proton_home/version" -mindepth 2 -maxdepth 2 -name proton -printf '%h\n' | sort -V | tail -n 1)"
if [ -z "$newest" ]; then
  echo "No Proton build in $proton_home/version" >&2
  exit 1
fi

# The builds no game needs any more
python3 -I "$(dirname "$0")/drop_old_versions.py" "$proton_home"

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
    UMU_NO_PROTON=1 GAMEID=0 PROTONPATH="$newest" \
    umu-run /usr/bin/true
) || echo "umu-run did not finish (the runtime may still be in place)" >&2
if [ ! -d "$proton_home/.local/share/umu/steamrt4" ]; then
  echo "umu's runtime is missing: $proton_home/.local/share/umu/steamrt4" >&2
  exit 1
fi
