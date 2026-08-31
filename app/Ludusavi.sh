#!/bin/bash

set -euo pipefail

real_home="/home/max"
ludusavi_home="$real_home/app/Ludusavi"
mkdir -p "$ludusavi_home" "$real_home/ludusavi-backup"

# Ludusavi needs the real HOME so its manifest can find saves in standard
# locations. Keep its own config, cache, and data below the persistent app
# home, while allowing the real home to remain writable for restores.
display_binds=()
if [ -n "${WAYLAND_DISPLAY:-}" ] \
    && [ -n "${XDG_RUNTIME_DIR:-}" ] \
    && [ -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ]; then
  display_binds+=(--ro-bind "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY")
elif [ -n "${DISPLAY:-}" ]; then
  [ -d /tmp/.X11-unix ] && display_binds+=(--ro-bind /tmp/.X11-unix /tmp/.X11-unix)
  xauthority="${XAUTHORITY:-$real_home/.Xauthority}"
  [ -f "$xauthority" ] && display_binds+=(--setenv XAUTHORITY "$xauthority" --ro-bind "$xauthority" "$xauthority")
fi

device_binds=()
[ -d /dev/dri ] && device_binds+=(--dev-bind /dev/dri /dev/dri)

# Manifest updates and optional cloud synchronization require the host
# network namespace, so network isolation is intentionally not enabled here.
exec bwrap \
  --ro-bind / / \
  --bind "$real_home" "$real_home" \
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
  --setenv HOME "$real_home" \
  --setenv XDG_CONFIG_HOME "$ludusavi_home/.config" \
  --setenv XDG_CACHE_HOME "$ludusavi_home/.cache" \
  --setenv XDG_DATA_HOME "$ludusavi_home/.local/share" \
  --setenv TMPDIR /tmp \
  "${display_binds[@]}" \
  --die-with-parent \
  -- /usr/bin/ludusavi "$@"
