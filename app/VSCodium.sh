#!/bin/bash

set -euo pipefail

real_home="/home/max"
codium_home="$real_home/app/VSCodium"
mkdir -p "$codium_home"
ln -sf "$real_home/.gitconfig" "$codium_home/.gitconfig"
ln -sfn "$real_home/.ssh" "$codium_home/.ssh"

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

exec bwrap \
  --unshare-net \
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
  --setenv HOME "$codium_home" \
  "${display_binds[@]}" \
  --die-with-parent \
  -- /usr/bin/codium "$@"
