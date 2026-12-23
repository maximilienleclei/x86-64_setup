#!/bin/bash
# Ankama's launcher (Dofus, Dofus Retro, Wakfu...): its Windows build, through the Proton the
# Digital Play Interface's games use (config/app/Proton/Proton.sh, x86-64-setup-umu-apps), with
# network. It lives in its own prefix, ~/app/Proton/prefix/Ankama Launcher (its sign-in too),
# installed there by its setup on the first start (the build fetches the newest one:
# package/ankama-launcher-setup); it updates itself after that. Of the drives (~/mnt) it sees
# the folders of its games alone, where the drive is plugged in: a game is installed into
# its folder, which this makes at start (as the Digital Play Interface's Download does; its Play starts
# this) and removes at close if it is still empty.
set -euo pipefail

prefix="/home/max/app/Proton/prefix/Ankama Launcher"
launcher="$prefix/pfx/drive_c/Ankama Launcher/Ankama Launcher.exe"
setup=/usr/share/ankama-launcher/setup.exe

# Its games' folders on the USB SSD: made at start, those still empty removed once it has closed
# (config/app/lib/launcher_folders.sh in the repository)
# shellcheck source=config/app/lib/launcher_folders.sh
source /usr/local/lib/x86-64-setup/launcher_folders.sh

# Its games' folders, as the Digital Play Interface names them (games.tsv), each the drive of
# its letter, on the USB SSD (the only drive they may be on), in this order (the Digital Play
# Interface's play/launchers.py names them too)
games=("Dofus 3.0" "Dofus Retro")
letters=(d e)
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

if [ ! -f "$launcher" ]; then
  # An NSIS (electron-builder) setup: silent, and /D= last, unquoted. It downloads the launcher
  # next to itself: run from a writable folder, under its own name.
  copy="$prefix/Ankama Launcher-Setup.exe"
  cp "$setup" "$copy"
  x86-64-setup-umu-apps -- "$copy" /S '/D=C:\Ankama Launcher' || true
  rm -f "$copy"
  if [ ! -f "$launcher" ]; then
    echo "The Ankama Launcher's setup ended without installing it." >&2
    exit 1
  fi
fi
# Started again for a zaap:// link (the menu entry handles them: the sign-in's answer comes back
# in one), it hands the link to the one running and ends: Proton mustn't wait for that one
running=0
if pgrep -f 'Ankama Launcher\.exe' >/dev/null; then
  running=1
  export PROTON_VERB=run
fi

# It measures a drive's free space with PowerShell from Windows 8 on, which Proton lacks (an
# install folder is then "Invalid path"), with wmic on Windows 7: Windows 7, for it alone
if ! grep -qiF 'AppDefaults\\Ankama Launcher.exe]' "$prefix/pfx/user.reg"; then
  x86-64-setup-umu-apps -- 'C:\windows\system32\reg.exe' add \
    'HKCU\Software\Wine\AppDefaults\Ankama Launcher.exe' /v Version /d win7 /f || true
fi
# Each game's folder its own drive (on Z:, the whole system, the free space would be the system's):
# where the drive with it is plugged in, else none
# (only when it changes: a start for a link mustn't pull a drive from under a download)
for i in "${!games[@]}"; do
  link="$prefix/pfx/dosdevices/${letters[$i]}:"
  target=/home/max/mnt/USB_SSD_900GB/"${games[$i]}"
  if [ ! -d "$target" ]; then
    rm -f "$link"
  elif [ "$(readlink "$link" || true)" != "$target" ]; then
    ln -sfn "$target" "$link"
  fi
done
# Plasma's scale for X11 apps (Xft.dpi: the largest screen's, which it scales down on the others).
# On Windows the launcher draws at 100% whatever it is told, zoomed by its own interface size
# (INTERFACE_RATIO in its settings; small, medium and large in it: 0.75, 1, 1.51), which Chromium
# keeps for each of its pages too (per_host_zoom_levels in Preferences, as levels: factor 1.2 to the
# level). Both are set to Plasma's scale when the scale changed since the last start (a size chosen
# in the launcher stays until then). Not while it runs: it writes them itself.
zaap="$prefix/pfx/drive_c/users/steamuser/AppData/Roaming/zaap"
applied="$prefix/x86-64-setup-scale"
dpi=$(xrdb -query 2>/dev/null | sed -n 's/^Xft\.dpi:[[:space:]]*\([0-9]*\).*/\1/p')
if [ -z "${PROTON_VERB:-}" ] && [ -n "$dpi" ] && [ -f "$zaap/Settings" ]; then
  scale=$(awk -v dpi="$dpi" 'BEGIN { printf "%g", dpi / 96 }')
  if [ "$(cat "$applied" 2>/dev/null)" != "$scale" ] && grep -q '"INTERFACE_RATIO":' "$zaap/Settings"; then
    level=$(awk -v scale="$scale" 'BEGIN { printf "%.6f", log(scale) / log(1.2) }')
    sed -i -E "s/\"INTERFACE_RATIO\":[0-9.]+/\"INTERFACE_RATIO\":$scale/" "$zaap/Settings"
    if [ -f "$zaap/Preferences" ]; then
      sed -i -E "s|(\"file:///C:/Ankama%20Launcher/[^\"]*\": *)-?[0-9.]+(e-?[0-9]+)?|\\1$level|g" "$zaap/Preferences"
    fi
    echo "$scale" > "$applied"
  fi
fi
# What it installed, shared with the other machines through the drive the games are on (the USB SSD
# goes from one to another): config/app/lib/launcher_records.py
plugged=()
for i in "${!games[@]}"; do
  folder=/home/max/mnt/USB_SSD_900GB/"${games[$i]}"
  [ -d "$folder" ] && plugged+=("$folder=${letters[$i]}")
done
/usr/local/lib/x86-64-setup/launcher-records ankama "$zaap/repositories" "${plugged[@]}" || true
# A start for a link ends at once, the launcher still open: its folders stay
if [ "$running" = 1 ]; then
  exec x86-64-setup-umu-apps "${folders[@]}" -- "$launcher" "$@"
fi
# Proton waits for everything in the prefix, the games too, before the folders are looked at
launcher_folders_run "${folders[@]}" -- x86-64-setup-umu-apps "${folders[@]}" -- "$launcher" "$@"
