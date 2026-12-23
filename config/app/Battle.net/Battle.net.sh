#!/bin/bash
# Blizzard's Battle.net app: its Windows build, through the Proton the Digital Play Interface's games
# use (config/app/Proton/Proton.sh, x86-64-setup-umu-apps), with network. It lives in its own prefix,
# ~/app/Proton/prefix/Battle.net (its sign-in too), installed there by its setup on the first start
# (the build fetches the newest one: package/battle-net-setup); it updates itself after that. Of the
# drives (~/mnt) it sees the folders of its games alone, where the drive is plugged in: a game is
# installed into its folder, which this makes at start (as the Digital Play Interface's Download does;
# its Play starts this) and removes at close if it is still empty.
set -euo pipefail

prefix="/home/max/app/Proton/prefix/Battle.net"
app="$prefix/pfx/drive_c/Program Files (x86)/Battle.net/Battle.net Launcher.exe"
setup=/usr/share/battle-net/Battle.net-Setup.exe

# Its games' folders on the USB SSD: made at start, those still empty removed once it has closed
# (config/app/lib/launcher_folders.sh in the repository)
# shellcheck source=config/app/lib/launcher_folders.sh
source /usr/local/lib/x86-64-setup/launcher_folders.sh

# Its games' folders: the Digital Play Interface's games that come from Battle.net (its sources.tsv),
# as games.tsv names them, on the USB SSD: the only drive they may be on
sources="/home/max/produce/x86-64_setup/config/app/Digital Play Interface/data/sources.tsv"
games=()
if [ -f "$sources" ]; then
  while IFS=$'\t' read -r game _ source; do
    case "$source" in
      Battle.net*) games+=("$game") ;;
    esac
  done < "$sources"
fi
folders=()
launcher_folders_make folders "${games[@]}"

# The newest Proton build (config/app/Proton/setup.sh puts them there)
proton=$(find /home/max/app/Proton/version -mindepth 2 -maxdepth 2 -name proton -printf '%h\n' | sort -V | tail -n 1)
if [ -z "$proton" ]; then
  echo "No Proton build in /home/max/app/Proton/version." >&2
  exit 1
fi
export PROTONPATH="$proton" WINEPREFIX="$prefix" GAMEID=umu-0
mkdir -p "$prefix"

# Started again for a battlenet:// link (the menu entry handles them), it hands the link to the one
# running and ends: Proton mustn't wait for that one
running=0
if pgrep -f 'Battle\.net\.exe' >/dev/null; then
  running=1
  export PROTON_VERB=run
fi

# Windows' DPI is Plasma's scale for X11 apps (Xft.dpi: the largest screen's, which it scales down
# on the others): the app draws at it. Under Proton it would be 96, a third as large on a 300%
# screen. Set when it differs, not while the app runs.
dpi=$(xrdb -query 2>/dev/null | sed -n 's/^Xft\.dpi:[[:space:]]*\([0-9]*\).*/\1/p')
if [ "$running" = 0 ] && [ -n "$dpi" ]; then
  current=$(sed -n 's/^"LogPixels"=dword:\([0-9a-f]*\)$/\1/p' "$prefix/pfx/user.reg" 2>/dev/null | head -n 1)
  if [ "$((16#${current:-0}))" != "$dpi" ]; then
    x86-64-setup-umu-apps -- 'C:\windows\system32\reg.exe' add 'HKCU\Control Panel\Desktop' \
      /v LogPixels /t REG_DWORD /d "$dpi" /f || true
  fi
fi

# Each drive with its games' folders is a drive letter of its own, and the app sees its top (read-only,
# all of it but those folders hidden: config/app/Proton/Proton.sh drive:): a game installed in a drive
# goes in the folder named after it there, the one made above, and
# the drive's free space is the real one (Z:'s is the sandbox's root, a few GB). The same letters on
# every machine (a record of the app names its game's); the Digital Play Interface's play/launchers.py
# gives them too (Download says where to install). Only when one changes: a start for a link mustn't
# pull a drive from under a download.
drives=("USB_SSD_900GB")
letters=(d)
rm -f "$prefix"/pfx/dosdevices/[e-h]:  # The other drives', from when they could hold games
drive_args=()
for i in "${!drives[@]}"; do
  root="/home/max/mnt/${drives[$i]}"
  link="$prefix/pfx/dosdevices/${letters[$i]}:"
  holds=0
  for folder in "${folders[@]}"; do
    [ "$(dirname "$folder")" = "$root" ] && holds=1
  done
  if [ "$holds" = 1 ]; then
    drive_args+=("drive:$root")
    if [ -d "$prefix/pfx/dosdevices" ] && [ "$(readlink "$link" || true)" != "$root" ]; then
      ln -sfn "$root" "$link"
    fi
  else
    rm -f "$link"
  fi
done

if [ ! -f "$app" ]; then
  # Its setup installs the app and starts it. It downloads the app next to itself: run from a
  # writable folder, under its own name.
  copy="$prefix/Battle.net-Setup.exe"
  cp "$setup" "$copy"
  launcher_folders_run "${folders[@]}" -- \
    x86-64-setup-umu-apps "${drive_args[@]}" "${folders[@]}" -- "$copy" --lang=enUS '--installpath=C:\Program Files (x86)\Battle.net'
  exit
fi
# A start for a link ends at once, the app still open: its folders stay
if [ "$running" = 1 ]; then
  exec x86-64-setup-umu-apps "${drive_args[@]}" "${folders[@]}" -- "$app" "$@"
fi
# Proton waits for everything in the prefix, the games too, before the folders are looked at
launcher_folders_run "${folders[@]}" -- x86-64-setup-umu-apps "${drive_args[@]}" "${folders[@]}" -- "$app" "$@"
