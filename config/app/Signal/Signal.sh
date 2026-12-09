#!/bin/bash

set -euo pipefail

# Shared sandbox building blocks (config/app/lib/sandbox.sh in the repository).
# shellcheck source=config/app/lib/sandbox.sh
source /usr/local/lib/x86-64-setup/sandbox.sh

signal_home="/home/max/app/Signal"
sandbox_home="/home/max"

sandbox_require_session "Signal"

mkdir -p "$signal_home"

# Prefer native Wayland on Plasma, but retain an X11 fallback for sessions
# where Wayland is unavailable or Signal is launched through XWayland.
display_binds=()
electron_display_args=()
if [ -n "${WAYLAND_DISPLAY:-}" ] && [ -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ]; then
    display_binds+=(
        --setenv WAYLAND_DISPLAY "$WAYLAND_DISPLAY"
        --ro-bind "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY"
    )
    electron_display_args+=(--ozone-platform=wayland --enable-features=UseOzonePlatform)
elif [ -n "${DISPLAY:-}" ]; then
    display_binds+=(--setenv DISPLAY "$DISPLAY")
    if [ -d /tmp/.X11-unix ]; then
        display_binds+=(--ro-bind /tmp/.X11-unix /tmp/.X11-unix)
    fi

    xauthority="${XAUTHORITY:-/home/max/.Xauthority}"
    if [ -f "$xauthority" ]; then
        display_binds+=(
            --setenv XAUTHORITY "$xauthority"
            --ro-bind "$xauthority" "$xauthority"
        )
    fi
    electron_display_args+=(--ozone-platform=x11)
else
    echo "Signal requires a Wayland or X11 display." >&2
    exit 1
fi

# Electron loads the GPU stack dynamically. Expose only the DRM paths needed
# to enumerate the graphics device rather than the host's complete sysfs tree.
sandbox_gpu_binds

# /usr/lib without unrelated application runtimes, and from /usr/bin only
# the helpers Signal starts through xdg-open and the session's D-Bus services.
sandbox_usr_binds \
    basename bash cut dbus-send dirname env gio gdbus grep head readlink \
    realpath sed tail tr xdg-mime

# Links and files open in the user's default application, outside the
# sandbox, through the desktop portal.
sandbox_url_opener_binds

sandbox_share_binds \
    /usr/share/applications /usr/share/fonts /usr/share/icons \
    /usr/share/pixmaps /usr/share/mime /usr/share/glib-2.0 \
    /usr/share/gtk-3.0 /usr/share/themes /usr/share/fontconfig \
    /usr/share/X11/xkb /usr/share/zoneinfo /usr/share/dbus-1 \
    /usr/share/kf6 /usr/share/kservices6

sandbox_audio_binds

sandbox_camera_binds

sandbox_system_bus_binds

home_binds=(--bind "$signal_home" "$sandbox_home")
if [ -d /home/max/Downloads ]; then
    home_binds+=(--bind /home/max/Downloads "$sandbox_home/Downloads")
fi

# Filtered session bus. Signal keeps the key of its message database in
# KWallet (safeStorageBackend kwallet6), so it also gets the wallet rules.
sandbox_session_bus "Signal" \
    "${sandbox_bus_desktop_rules[@]}" \
    "${sandbox_bus_secret_rules[@]}"

sandbox_environment_args
# Signal reads /etc/os-release (to tell whether it runs as a Flatpak) right
# after it creates the key of its message database. Without the file that
# check throws, Signal opens the database with a placeholder key and stops
# at "Can't Open Signal" on every start.
sandbox_etc_binds
sandbox_namespace_args

exec bwrap \
    "${environment_args[@]}" \
    "${usr_binds[@]}" \
    "${url_opener_binds[@]}" \
    --ro-bind /usr/lib/signal-desktop /usr/lib/signal-desktop \
    "${share_binds[@]}" \
    "${etc_binds[@]}" \
    --ro-bind /etc/machine-id /etc/machine-id \
    --symlink ../usr/lib/os-release /etc/os-release \
    "${home_binds[@]}" \
    "${display_binds[@]}" \
    "${audio_binds[@]}" \
    --tmpfs /tmp \
    "${session_bus_binds[@]}" \
    "${system_bus_binds[@]}" \
    --dev /dev \
    --dev-bind /dev/dri /dev/dri \
    "${camera_binds[@]}" \
    --tmpfs /dev/shm \
    --tmpfs /sys \
    "${gpu_binds[@]}" \
    --proc /proc \
    "${namespace_args[@]}" \
    -- "/usr/lib/signal-desktop/signal-desktop" \
    --no-sandbox \
    "${electron_display_args[@]}" \
    "$@"
