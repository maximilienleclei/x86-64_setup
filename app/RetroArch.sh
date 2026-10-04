#!/bin/bash

set -euo pipefail

app_home="/home/max/app/RetroArch"
retroarch_data="/home/max/cloud/Dropbox/consume/play/digital/self/RetroArch"
mkdir -p "$app_home"

if [ ! -d "$retroarch_data" ]; then
  echo "RetroArch shared data is unavailable: $retroarch_data" >&2
  exit 1
fi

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

exec bwrap \
  --ro-bind / / \
  --tmpfs /home \
  --bind "$app_home" /home/max \
  --bind "$retroarch_data" "$retroarch_data" \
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
  "${display_binds[@]}" \
  --die-with-parent \
  -- /usr/bin/retroarch "$@"
