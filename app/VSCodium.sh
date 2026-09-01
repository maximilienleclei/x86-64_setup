#!/bin/bash

set -euo pipefail

real_home="/home/max"
codium_home="$real_home/app/VSCodium"
codium_runtime_dir="$codium_home/.runtime"
mkdir -p "$codium_home"
mkdir -p "$codium_runtime_dir"
chmod 700 "$codium_runtime_dir"
ln -sf "$real_home/.gitconfig" "$codium_home/.gitconfig"
ln -sfn "$real_home/.ssh" "$codium_home/.ssh"

# VSCodium creates its singleton IPC socket and dconf state below
# XDG_RUNTIME_DIR. Keep the desktop session sockets read-only while giving
# the application a private writable runtime directory for its own files.
display_binds=()
if [ -n "${WAYLAND_DISPLAY:-}" ] \
    && [ -n "${XDG_RUNTIME_DIR:-}" ] \
    && [ -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ]; then
  display_binds+=(
    --setenv WAYLAND_DISPLAY "$WAYLAND_DISPLAY"
    --ro-bind "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" "$codium_runtime_dir/$WAYLAND_DISPLAY"
  )
elif [ -n "${DISPLAY:-}" ]; then
  [ -d /tmp/.X11-unix ] && display_binds+=(--ro-bind /tmp/.X11-unix /tmp/.X11-unix)
  xauthority="${XAUTHORITY:-$real_home/.Xauthority}"
  [ -f "$xauthority" ] && display_binds+=(--setenv XAUTHORITY "$xauthority" --ro-bind "$xauthority" "$xauthority")
fi

runtime_binds=(
  --setenv XDG_RUNTIME_DIR "$codium_runtime_dir"
)
if [ -n "${XDG_RUNTIME_DIR:-}" ] && [ -S "$XDG_RUNTIME_DIR/bus" ]; then
  runtime_binds+=(
    --ro-bind "$XDG_RUNTIME_DIR/bus" "$codium_runtime_dir/bus"
    --setenv DBUS_SESSION_BUS_ADDRESS "unix:path=$codium_runtime_dir/bus"
  )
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
  "${runtime_binds[@]}" \
  "${display_binds[@]}" \
  --die-with-parent \
  -- /usr/bin/codium "$@"
