#!/bin/bash

set -euo pipefail

app_home="/home/max/app/RetroArch"
retroarch_data="/home/max/cloud/Dropbox/consume/play/digital/self/RetroArch"
content_path="/home/max/cloud/Dropbox/consume/play/digital/content"
retroarch_launch_config="$retroarch_data/retroarch-launch.cfg"
mkdir -p "$app_home"

if [ ! -d "$retroarch_data" ]; then
  echo "RetroArch shared data is unavailable: $retroarch_data" >&2
  exit 1
fi

content_binds=()
if [ -d "$content_path" ]; then
  content_binds+=(--ro-bind "$content_path" "$content_path")
fi

display_binds=()
# RetroArch 1.22 currently multiplies the physical Wayland output size by
# KDE's output scale. Prefer XWayland when it is available so fullscreen uses
# the actual mode rather than (for example) 11520x6480 on a 3840x2160 display.
if [ -n "${DISPLAY:-}" ] && [ -d /tmp/.X11-unix ]; then
  display_binds+=(--ro-bind /tmp/.X11-unix /tmp/.X11-unix)
  xauthority="${XAUTHORITY:-/home/max/.Xauthority}"
  if [ -f "$xauthority" ]; then
    display_binds+=(--setenv XAUTHORITY "$xauthority" --ro-bind "$xauthority" "$xauthority")
  fi
  display_binds+=(--setenv WAYLAND_DISPLAY "__retroarch_x11_only__")
  display_binds+=(--setenv XDG_SESSION_TYPE "x11")
  display_binds+=(--setenv QT_QPA_PLATFORM "xcb")
elif [ -n "${WAYLAND_DISPLAY:-}" ] \
    && [ -n "${XDG_RUNTIME_DIR:-}" ] \
    && [ -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ]; then
  display_binds+=(--ro-bind "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY")
fi

device_binds=()
for device_dir in /dev/dri /dev/input /dev/snd; do
  [ -d "$device_dir" ] && device_binds+=(--dev-bind "$device_dir" "$device_dir")
done
for nvidia_device in /dev/nvidia*; do
  [ -e "$nvidia_device" ] && device_binds+=(--dev-bind "$nvidia_device" "$nvidia_device")
done

vulkan_env=()
if [ -e /dev/nvidia0 ] && [ -f /usr/share/vulkan/icd.d/nvidia_icd.json ]; then
  vulkan_env+=(--setenv VK_ICD_FILENAMES /usr/share/vulkan/icd.d/nvidia_icd.json)
fi

retroarch_args=()
if [ -f "$retroarch_launch_config" ]; then
  retroarch_args+=(--appendconfig="$retroarch_launch_config")
fi

exec bwrap \
  --ro-bind / / \
  --tmpfs /home \
  --bind "$app_home" /home/max \
  --bind "$retroarch_data" "$retroarch_data" \
  "${content_binds[@]}" \
  --dev /dev \
  "${device_binds[@]}" \
  "${vulkan_env[@]}" \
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
  -- /usr/bin/retroarch "${retroarch_args[@]}" "$@"
