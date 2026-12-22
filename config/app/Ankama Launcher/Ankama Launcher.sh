#!/bin/bash
# Ankama's launcher (Dofus, Dofus Retro, Wakfu...): its Windows build, through the Proton the
# Digital Play Interface's games use (config/app/Proton/Proton.sh, x86-64-setup-umu-apps), with
# network. It lives in its own prefix, ~/app/Proton/prefix/Ankama Launcher (its sign-in too),
# installed there by its setup on the first start (the build fetches the newest one:
# package/ankama-launcher-setup); it updates itself after that. Of the drives (~/mnt) it sees
# the folders of its games alone, where the drive is plugged in: a game is installed into
# its folder, which the Digital Play Interface's Download makes (and Play starts this).
set -euo pipefail

prefix="/home/max/app/Proton/prefix/Ankama Launcher"
launcher="$prefix/pfx/drive_c/Ankama Launcher/Ankama Launcher.exe"
setup=/usr/share/ankama-launcher/setup.exe

# Its games' folders, as the Digital Play Interface names them (games.tsv), each the drive of
# its letter, in this order (the Digital Play Interface's play/launchers.py names them too)
games=("Dofus 3.0" "Dofus Retro")
letters=(d e)
folders=()
for game in "${games[@]}"; do
  for folder in /home/max/mnt/*/"$game"; do
    [ -d "$folder" ] && folders+=("$folder")
  done
done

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
if pgrep -f 'Ankama Launcher\.exe' >/dev/null; then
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
# Plasma's scale for X11 apps (Xft.dpi: the largest screen's, which it scales down on the others):
# the launcher (Electron) draws at it. Under Proton it would draw at 100%, a third as large on a 300% screen.
scale_args=()
dpi=$(xrdb -query 2>/dev/null | sed -n 's/^Xft\.dpi:[[:space:]]*\([0-9]*\).*/\1/p')
if [ -n "$dpi" ] && [ "$dpi" -gt 96 ]; then
  scale_args=("--force-device-scale-factor=$(awk -v dpi="$dpi" 'BEGIN { printf "%g", dpi / 96 }')")
fi
exec x86-64-setup-umu-apps "${folders[@]}" -- "$launcher" "${scale_args[@]}" "$@"
