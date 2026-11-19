#!/bin/bash

set -euo pipefail

# Shared sandbox building blocks (app/lib/sandbox.sh in the repository).
# shellcheck source=app/lib/sandbox.sh
source /usr/local/lib/x86-64-setup/sandbox.sh

# Windows games through Proton, without the Steam client: umu-launcher runs
# Proton inside the Steam Linux Runtime (it downloads the runtime itself).
#
#   x86-64-setup-umu        <game folder> <program> [args...]   no network
#   x86-64-setup-umu-online <game folder> <program> [args...]   with network
#
# The game folder is the only part of the real home the game sees, read-write
# (games write settings and saves next to themselves). Everything else of
# Proton lives in /home/max/app/Proton, at its real path, so the paths the
# caller passes (PROTONPATH, WINEPREFIX, ...) mean the same inside:
#   /home/max/app/Proton/version/<build>   Proton builds
#   /home/max/app/Proton/prefix/<game>     one prefix per game
#   /home/max/app/Proton/.local/share/umu  the runtime (umu's own)
# The Digital Play Interface starts games this way (play/config.py).
case "$(basename "$0")" in
  x86-64-setup-umu)        network_args=(--unshare-net) ;;
  x86-64-setup-umu-online) network_args=() ;;
  *)
    echo "Proton.sh must be started through one of its installed names," >&2
    echo "for example /usr/local/bin/x86-64-setup-umu." >&2
    exit 1
    ;;
esac

if [ "$#" -lt 2 ]; then
  echo "Usage: $(basename "$0") <game folder> <program> [args...]" >&2
  exit 1
fi
game_dir="$(realpath -e -- "$1")"
shift
if [ ! -d "$game_dir" ]; then
  echo "Not a folder: $game_dir" >&2
  exit 1
fi
case "$game_dir" in
  / | /home | /home/max | /home/max/app | /home/max/app/*)
    echo "Refusing to expose $game_dir as a game folder." >&2
    exit 1
    ;;
esac

app_home="/home/max/app/Proton"
mkdir -p "$app_home"

# HOME and the XDG folders all point into app_home: a caller's own XDG_*_HOME
# (outside it, hence invisible here) would make umu download its runtime into
# a folder that vanishes with the sandbox.
# No --unshare-ipc: X11's MIT-SHM shares the game's frames with the X server
# through System V shared memory, which a private IPC namespace hides from it
# (Wine games then die on "X Error ... MIT-SHM X_ShmPutImage").

# Without network, umu must not look for a newer runtime (it would fail).
umu_env=()
if [ "${#network_args[@]}" -gt 0 ]; then
  umu_env+=(--setenv UMU_RUNTIME_UPDATE 0)
fi

# Wine draws through X11 (XWayland under Wayland): both sockets when present.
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
for device_dir in /dev/dri /dev/input /dev/snd; do
  [ -d "$device_dir" ] && device_binds+=(--dev-bind "$device_dir" "$device_dir")
done

# `--ro-bind / /` below would also show the session's whole runtime directory:
# the real D-Bus socket, systemd's private socket, other applications'
# sockets. Cover it and put back only sound and a filtered bus; the display
# socket is added by display_binds.
sandbox_private_runtime_dir "Proton" "${sandbox_bus_desktop_rules[@]}"

exec bwrap \
  --ro-bind / / \
  --tmpfs /home \
  --bind "$app_home" "$app_home" \
  --setenv HOME "$app_home" \
  --setenv XDG_DATA_HOME "$app_home/.local/share" \
  --setenv XDG_CONFIG_HOME "$app_home/.config" \
  --setenv XDG_CACHE_HOME "$app_home/.cache" \
  --setenv XDG_STATE_HOME "$app_home/.local/state" \
  --dev /dev \
  "${device_binds[@]}" \
  --tmpfs /tmp \
  --tmpfs /dev/shm \
  --bind "$game_dir" "$game_dir" \
  --proc /proc \
  "${network_args[@]}" \
  --unshare-pid \
  --unshare-uts \
  --unshare-cgroup \
  --hostname localhost \
  --cap-drop ALL \
  --new-session \
  "${runtime_dir_binds[@]}" \
  "${display_binds[@]}" \
  "${umu_env[@]}" \
  --die-with-parent \
  -- /usr/bin/umu-run "$@"
