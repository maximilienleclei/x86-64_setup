#!/bin/bash

set -euo pipefail

# Shared sandbox building blocks (config/app/lib/sandbox.sh in the repository).
# shellcheck source=config/app/lib/sandbox.sh
source /usr/local/lib/x86-64-setup/sandbox.sh

# One sandbox for the standalone emulators. This file is installed under
# several command names (config/apps.py); the name it is started as selects
# the emulator. To add one: add a line here and a registry entry.
# synced: folders in its home kept in Proton Drive (below), each under its own
# name: saves, and what the console needs on every machine. Eden's nand/ holds its
# saves, the users they belong to (a user's ID is random: the machines must share it)
# and the firmware; keys/ its keys. Syncthing shares the same folders with the Android
# devices' Eden (config/app/Syncthing). ShadPS4's home/ is the console's users, their
# saves inside. Lichii's nand/ holds its saves, the users they belong to (a user's
# ID is random: the machines must share it) and the firmware; keys/ its keys.
# Eden's and Lichii's input/: their controller profiles (made in their settings, kept for every
# PC). Every controller connected is bound anyway at each start, a player in the players' order
# with Switch A on the bottom button (controllers: switch-controllers, in the sandbox, writes
# their qt-config.ini, then starts the emulator).
# SharpEmu's savedata/ is per game.
controllers=()
app_binds=()
case "$(basename "$0")" in
  x86-64-setup-eden)    app_name="Eden";    emulator="/usr/bin/eden"
                        synced=(".local/share/eden/nand" ".local/share/eden/keys" ".config/eden/input")
                        controllers=(eden /home/max/.config/eden/qt-config.ini) ;;
  x86-64-setup-shadps4) app_name="ShadPS4"; emulator="/usr/bin/shadps4"
                        synced=(".local/share/shadPS4/home") ;;
  x86-64-setup-lichii)  app_name="Lichii";  emulator="/usr/bin/lichii"
                        synced=(".local/share/lichii/nand" ".local/share/lichii/keys" ".config/lichii/input")
                        controllers=(lichii /home/max/.config/lichii/qt-config.ini) ;;
  x86-64-setup-sharpemu) app_name="SharpEmu"; emulator="/usr/bin/sharpemu"
                        synced=(".local/share/SharpEmu/user/savedata")
                        # Its data in its home, as named (an existing /opt/sharpemu/user would otherwise make
                        # it keep everything there); there, a packaged game's cache, which it always unpacks
                        # beside its executable, in a folder of its home (its package's empty folder)
                        mkdir -p "/home/max/app/SharpEmu/.cache/SharpEmu/packages"
                        app_binds=(--setenv SHARPEMU_USER_DIR /home/max/.local/share/SharpEmu
                                   --bind /home/max/app/SharpEmu/.cache/SharpEmu/packages /opt/sharpemu/user) ;;
  *)
    echo "standalone_emulator.sh must be started through one of its installed names," >&2
    echo "for example /usr/local/bin/x86-64-setup-eden." >&2
    exit 1
    ;;
esac

# The emulator sees this directory as its home directory.
app_home="/home/max/app/$app_name"
mkdir -p "$app_home"

# Its saves (and keys...) live in Proton Drive, as RetroArch's do, so every
# machine plays on from the same ones: each synced folder is bound over its
# place in the home. What a folder held here before is moved into Proton Drive
# the first time (a file Proton Drive already has is kept as it is there; the
# old folder stays as <folder>.before-proton-drive).
sandbox_require_proton_drive "$app_name"
synced_binds=()
for dir in "${synced[@]}"; do
  cloud_dir="/home/max/consume/play/digital/app/$app_name/$(basename "$dir")"
  local_dir="$app_home/$dir"
  mkdir -p "$cloud_dir" "$local_dir"
  if [ -n "$(ls -A "$local_dir")" ]; then
    cp -a --update=none "$local_dir/." "$cloud_dir/"
    kept="$local_dir.before-proton-drive"
    [ -e "$kept" ] && kept="$kept.$(date +%Y%m%d%H%M%S)"
    mv "$local_dir" "$kept"
    mkdir -p "$local_dir"
  fi
  synced_binds+=(--bind "$cloud_dir" "/home/max/$dir")
done

# shadPS4 asks in a dialog, which would stop a game launched from the Digital Play Interface, whether
# to bring over saves of an earlier layout the first time it finds no folder for its first user:
# its four users' folders (1000-1003: players 1-4, every controller one of them) are made first.
if [ "$app_name" = ShadPS4 ]; then
  for user in 1000 1001 1002 1003; do
    mkdir -p "/home/max/consume/play/digital/app/ShadPS4/home/$user/"{savedata,trophy,inputs}
  done
fi

# Both displays: Wayland, and X11 (XWayland) for the emulators whose interface
# only speaks X11 (Eden's and Lichii's AppImages turn Wayland off)
display_binds=()
if [ -n "${WAYLAND_DISPLAY:-}" ] \
    && [ -n "${XDG_RUNTIME_DIR:-}" ] \
    && [ -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ]; then
  display_binds+=(--ro-bind "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY")
fi
if [ -n "${DISPLAY:-}" ]; then
  [ -d /tmp/.X11-unix ] && display_binds+=(--ro-bind /tmp/.X11-unix /tmp/.X11-unix)
  xauthority="${XAUTHORITY:-/home/max/.Xauthority}"
  [ -f "$xauthority" ] && display_binds+=(--setenv XAUTHORITY "$xauthority" --ro-bind "$xauthority" "$xauthority")
fi

device_binds=()
for device_dir in /dev/dri /dev/snd; do
  [ -d "$device_dir" ] && device_binds+=(--dev-bind "$device_dir" "$device_dir")
done
sandbox_input_binds  # The controllers in the players' order
device_binds+=("${input_binds[@]}")

sandbox_nvidia_binds

# ROM folders are exposed read-only (as for RetroArch), so games can be
# launched with a content path (e.g. by the Digital Play Interface).
content_paths=(
  "/home/max/consume/play/digital/content"
  "/home/max/mnt/SATA_HDD_8000GB/play#digital#content"
)
content_binds=()
for content_path in "${content_paths[@]}"; do
  if [ -d "$content_path" ]; then
    content_binds+=(--ro-bind "$content_path" "$content_path")
  fi
done

# `--ro-bind / /` below would also show the session's whole runtime directory:
# the real D-Bus socket, systemd's private socket, other applications'
# sockets. Cover it and put back only sound and a filtered bus; the display
# socket is added by display_binds.
sandbox_private_runtime_dir "$app_name" "${sandbox_bus_desktop_rules[@]}"

# Eden and Lichii: their players' controllers written in their settings first (config/app/lib/switch_controllers.py)
prelaunch=()
[ "${#controllers[@]}" -gt 0 ] && prelaunch=(/usr/local/lib/x86-64-setup/switch-controllers "${controllers[@]}" --)

exec bwrap \
  --ro-bind / / \
  --tmpfs /home \
  --bind "$app_home" /home/max \
  "${synced_binds[@]}" \
  "${content_binds[@]}" \
  --dev /dev \
  "${device_binds[@]}" \
  "${nvidia_binds[@]}" \
  "${app_binds[@]}" \
  --tmpfs /tmp \
  --tmpfs /dev/shm \
  --proc /proc \
  --unshare-net \
  --unshare-pid \
  --unshare-ipc \
  --unshare-uts \
  --unshare-cgroup \
  --hostname localhost \
  --cap-drop ALL \
  --new-session \
  "${runtime_dir_binds[@]}" \
  "${display_binds[@]}" \
  --die-with-parent \
  -- "${prelaunch[@]}" "$emulator" "$@"
