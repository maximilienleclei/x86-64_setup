#!/bin/bash

set -euo pipefail

# Shared sandbox building blocks (app/lib/sandbox.sh in the repository).
# shellcheck source=app/lib/sandbox.sh
source /usr/local/lib/x86-64-setup/sandbox.sh

kdeconnect_home="/home/max/app/KDEConnect"
sandbox_home="/home/max"

sandbox_require_session "KDE Connect"

mkdir -p \
    "$kdeconnect_home/.config/kdeconnect" \
    "$kdeconnect_home/.local/share/kdeconnect"

# The daemon remains host-native so it can own the KDE session D-Bus service,
# discover devices on the LAN, and integrate with Plasma. Both the daemon and
# this GUI use the persistent KDEConnect home instead of the user's home.

display_binds=()
if [ -n "${WAYLAND_DISPLAY:-}" ] && [ -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ]; then
    display_binds+=(
        --setenv WAYLAND_DISPLAY "$WAYLAND_DISPLAY"
        --ro-bind "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY"
    )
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
else
    echo "KDE Connect requires a Wayland or X11 display." >&2
    exit 1
fi

sandbox_gpu_binds

# /usr/lib without unrelated application runtimes, and from /usr/bin only
# these helpers.
sandbox_usr_binds \
    basename bash dbus-send dirname env gio gdbus grep head readlink \
    realpath sed tail tr xdg-mime

# Links and files open in the user's default application, outside the
# sandbox, through the desktop portal.
sandbox_url_opener_binds

sandbox_share_binds \
    /usr/share/applications /usr/share/fonts /usr/share/icons \
    /usr/share/pixmaps /usr/share/mime /usr/share/glib-2.0 \
    /usr/share/gtk-3.0 /usr/share/themes /usr/share/fontconfig \
    /usr/share/X11/xkb /usr/share/zoneinfo /usr/share/dbus-1 \
    /usr/share/kf6 /usr/share/kservices6 /usr/share/qt6 \
    /usr/share/kdeconnect

sandbox_audio_binds

sandbox_system_bus_binds

home_binds=(
    --tmpfs /home
    --bind "$kdeconnect_home" "$sandbox_home"
)
if [ -d /home/max/Downloads ]; then
    home_binds+=(--bind /home/max/Downloads "$sandbox_home/Downloads")
fi

# Filtered session bus: the desktop services, the KDE Connect daemon, and
# the name the application registers for itself.
sandbox_session_bus "KDE Connect" \
    "${sandbox_bus_desktop_rules[@]}" \
    '--talk=org.kde.kdeconnect.*' \
    --own=org.kde.kdeconnect.app

sandbox_environment_args
sandbox_etc_binds
sandbox_namespace_args

exec bwrap \
    "${environment_args[@]}" \
    --setenv QT_QPA_PLATFORMTHEME kde \
    "${usr_binds[@]}" \
    "${url_opener_binds[@]}" \
    --ro-bind /usr/bin/kdeconnect-app /usr/bin/kdeconnect-app \
    "${share_binds[@]}" \
    "${etc_binds[@]}" \
    --ro-bind /etc/machine-id /etc/machine-id \
    "${home_binds[@]}" \
    "${display_binds[@]}" \
    "${audio_binds[@]}" \
    --tmpfs /tmp \
    "${session_bus_binds[@]}" \
    "${system_bus_binds[@]}" \
    --dev /dev \
    --dev-bind /dev/dri /dev/dri \
    --tmpfs /dev/shm \
    --tmpfs /sys \
    "${gpu_binds[@]}" \
    --proc /proc \
    "${namespace_args[@]}" \
    -- /usr/bin/kdeconnect-app "$@"
