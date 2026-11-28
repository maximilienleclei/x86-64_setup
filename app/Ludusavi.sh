#!/bin/bash

set -euo pipefail

# Shared sandbox building blocks (app/lib/sandbox.sh in the repository).
# shellcheck source=app/lib/sandbox.sh
source /usr/local/lib/x86-64-setup/sandbox.sh

ludusavi_home="/home/max/app/Ludusavi"
backup_path="/home/max/cloud/Proton Drive/consume/play/digital/self/Ludusavi"
sandbox_home="/home/max"
sandbox_require_proton_drive "Ludusavi"
mkdir -p \
  "$ludusavi_home/.config" \
  "$ludusavi_home/.local" \
  "$ludusavi_home/.cache" \
  "$backup_path"

# Ludusavi's configuration and cache live in its private application home.
# Restore access is limited to the explicit game application homes and the
# Proton Drive backup directory below.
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
[ -d /dev/dri ] && device_binds+=(--dev-bind /dev/dri /dev/dri)

# Ludusavi needs write access to the application homes where this setup keeps
# game data. Keep the list explicit so its restore operation cannot write to
# unrelated application state or the user's general home.
save_binds=()
for path in \
  /home/max/app/Cemu \
  /home/max/app/RPCS3 \
  /home/max/app/Ryujinx \
  /home/max/app/ShadPS4 \
  /home/max/app/Steam
do
  [ -d "$path" ] && save_binds+=(--bind "$path" "$path")
done

home_binds=(
  --tmpfs /home
  --dir "$sandbox_home"
  --dir "$sandbox_home/.config"
  --bind "$ludusavi_home/.config" "$sandbox_home/.config"
  --dir "$sandbox_home/.local"
  --bind "$ludusavi_home/.local" "$sandbox_home/.local"
  --dir "$sandbox_home/.cache"
  --bind "$ludusavi_home/.cache" "$sandbox_home/.cache"
  --dir "$sandbox_home/app"
  --dir "$sandbox_home/cloud"
  --dir "$sandbox_home/cloud/Proton Drive"
  --dir "$sandbox_home/cloud/Proton Drive/consume"
  --dir "$sandbox_home/cloud/Proton Drive/consume/play"
  --dir "$sandbox_home/cloud/Proton Drive/consume/play/digital"
  --dir "$sandbox_home/cloud/Proton Drive/consume/play/digital/self"
  --bind "$backup_path" "$backup_path"
)
home_binds+=("${save_binds[@]}")

# Manifest updates and optional cloud synchronization require the host
# network namespace, so network isolation is intentionally not enabled here.
# `--ro-bind / /` below would also show the session's whole runtime directory:
# the real D-Bus socket, systemd's private socket, other applications'
# sockets. Cover it and put back only sound and a filtered bus; the display
# socket is added by display_binds.
sandbox_private_runtime_dir "Ludusavi" "${sandbox_bus_desktop_rules[@]}"

exec bwrap \
  --ro-bind / / \
  --dev /dev \
  "${device_binds[@]}" \
  --tmpfs /tmp \
  --tmpfs /dev/shm \
  --proc /proc \
  --unshare-pid \
  --unshare-ipc \
  --unshare-uts \
  --unshare-cgroup \
  --hostname localhost \
  --cap-drop ALL \
  --new-session \
  --setenv HOME "$sandbox_home" \
  --setenv XDG_CONFIG_HOME "$sandbox_home/.config" \
  --setenv XDG_CACHE_HOME "$sandbox_home/.cache" \
  --setenv XDG_DATA_HOME "$sandbox_home/.local/share" \
  --setenv XDG_STATE_HOME "$sandbox_home/.local/state" \
  --setenv TMPDIR /tmp \
  "${home_binds[@]}" \
  "${runtime_dir_binds[@]}" \
  "${display_binds[@]}" \
  --die-with-parent \
  -- /usr/bin/ludusavi "$@"
