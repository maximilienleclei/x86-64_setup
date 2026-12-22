#!/bin/bash
# Blizzard's Battle.net app: its Windows build, through the Proton the Digital Play Interface's games
# use (config/app/Proton/Proton.sh, x86-64-setup-umu-apps), with network. It lives in its own prefix,
# ~/app/Proton/prefix/Battle.net (its sign-in too), installed there by its setup on the first start
# (the build fetches the newest one: package/battle-net-setup); it updates itself after that. Of the
# drives (~/mnt) it sees the folders of its games alone, where the drive is plugged in: a game is
# installed into its folder, which the Digital Play Interface's Download makes (and Play starts this).
set -euo pipefail

prefix="/home/max/app/Proton/prefix/Battle.net"
app="$prefix/pfx/drive_c/Program Files (x86)/Battle.net/Battle.net Launcher.exe"
setup=/usr/share/battle-net/Battle.net-Setup.exe

# Its games' folders: the Digital Play Interface's games that come from Battle.net (its sources.tsv),
# as games.tsv names them, on any drive
sources="/home/max/produce/x86-64_setup/config/app/Digital Play Interface/data/sources.tsv"
folders=()
if [ -f "$sources" ]; then
  while IFS=$'\t' read -r game _ source; do
    case "$source" in
      Battle.net*)
        for folder in /home/max/mnt/*/"$game"; do
          [ -d "$folder" ] && folders+=("$folder")
        done
        ;;
    esac
  done < "$sources"
fi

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

# Each game's folder is a drive of its own: the app asks a drive's free space (of Z:, the sandbox's
# root, it says a few GB), and a drive letter's is its folder's drive's. The same letters on every
# machine (a record of the app names its game's letter); the Digital Play Interface's
# play/launchers.py gives them too (Download says where to install). Where the drive with the folder
# is plugged in, else none (only when it changes: a start for a link mustn't pull one from under a
# download).
# (World of Warcraft's folder holds its Classic versions too: Battle.net installs them all in one)
games=("StarCraft" "StarCraft II" "World of Warcraft" "Hearthstone" "Heroes of the Storm" "Diablo Immortal")
letters=(d e f h i j)
if [ -d "$prefix/pfx/dosdevices" ]; then
  for i in "${!games[@]}"; do
    link="$prefix/pfx/dosdevices/${letters[$i]}:"
    target=""
    for folder in /home/max/mnt/*/"${games[$i]}"; do
      if [ -d "$folder" ]; then
        target="$folder"
        break
      fi
    done
    if [ -z "$target" ]; then
      rm -f "$link"
    elif [ "$(readlink "$link" || true)" != "$target" ]; then
      ln -sfn "$target" "$link"
    fi
  done
fi

if [ ! -f "$app" ]; then
  # Its setup installs the app and starts it. It downloads the app next to itself: run from a
  # writable folder, under its own name.
  copy="$prefix/Battle.net-Setup.exe"
  cp "$setup" "$copy"
  exec x86-64-setup-umu-apps "${folders[@]}" -- "$copy" --lang=enUS '--installpath=C:\Program Files (x86)\Battle.net'
fi
exec x86-64-setup-umu-apps "${folders[@]}" -- "$app" "$@"
