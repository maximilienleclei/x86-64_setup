#!/bin/bash

set -euo pipefail

app_home="/home/max/app/ShadPS4"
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
# launched with a content path (e.g. by the video game interface).
content_paths=(
  "/home/max/cloud/Dropbox/consume/play/digital/content"
  "/home/max/mnt/SD_512GB"
)
content_binds=()
for content_path in "${content_paths[@]}"; do
  if [ -d "$content_path" ]; then
    content_binds+=(--ro-bind "$content_path" "$content_path")
  fi
done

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
  "${display_binds[@]}" \
  --die-with-parent \
  -- /usr/bin/shadps4-qtlauncher "$@"
