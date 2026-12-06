#!/bin/bash

set -euo pipefail

# Shared sandbox building blocks (app/lib/sandbox.sh in the repository).
# shellcheck source=app/lib/sandbox.sh
source /usr/local/lib/x86-64-setup/sandbox.sh

# One sandbox for the standalone emulators. This file is installed under
# several command names (config/apps.py); the name it is started as selects
# the emulator. To add one: add a line here and a registry entry.
case "$(basename "$0")" in
  x86-64-setup-cemu)    app_name="Cemu";    emulator="/usr/bin/cemu" ;;
  x86-64-setup-rpcs3)   app_name="RPCS3";   emulator="/usr/bin/rpcs3" ;;
  x86-64-setup-ryujinx) app_name="Ryujinx"; emulator="/usr/bin/ryujinx" ;;
  x86-64-setup-shadps4) app_name="ShadPS4"; emulator="/usr/bin/shadps4-qtlauncher" ;;
  *)
    echo "Emulator.sh must be started through one of its installed names," >&2
    echo "for example /usr/local/bin/x86-64-setup-cemu." >&2
    exit 1
    ;;
esac

# The emulator sees this directory as its home directory.
app_home="/home/max/app/$app_name"
mkdir -p "$app_home"

display_binds=()
if [ -n "${WAYLAND_DISPLAY:-}" ] \
    && [ -n "${XDG_RUNTIME_DIR:-}" ] \
    && [ -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ]; then
  display_binds+=(--ro-bind "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY")
elif [ -n "${DISPLAY:-}" ]; then
  [ -d /tmp/.X11-unix ] && display_binds+=(--ro-bind /tmp/.X11-unix /tmp/.X11-unix)
  xauthority="${XAUTHORITY:-/home/max/.Xauthority}"
  [ -f "$xauthority" ] && display_binds+=(--setenv XAUTHORITY "$xauthority" --ro-bind "$xauthority" "$xauthority")
fi

device_binds=()
for device_dir in /dev/dri /dev/input /dev/snd; do
  [ -d "$device_dir" ] && device_binds+=(--dev-bind "$device_dir" "$device_dir")
done

# ROM folders are exposed read-only (as for RetroArch), so games can be
# launched with a content path (e.g. by the Digital Play Interface).
content_paths=(
  "/home/max/cloud/Proton Drive/consume/play/digital/content"
  "/home/max/mnt/SD_512GB"
  "/home/max/consume#play#digital#content"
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

exec bwrap \
  --ro-bind / / \
  --tmpfs /home \
  --bind "$app_home" /home/max \
  "${content_binds[@]}" \
  --dev /dev \
  "${device_binds[@]}" \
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
  -- "$emulator" "$@"
