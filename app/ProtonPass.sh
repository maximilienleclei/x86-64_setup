#!/bin/bash

set -euo pipefail

# Shared sandbox building blocks (app/lib/sandbox.sh in the repository).
# shellcheck source=app/lib/sandbox.sh
source /usr/local/lib/arch-setup/sandbox.sh

proton_pass_home="/home/max/app/ProtonPass"
sandbox_home="/home/max"

sandbox_require_session "Proton Pass"

mkdir -p "$proton_pass_home"

# Prefer native Wayland on Plasma, but retain an X11 fallback for sessions
# where Wayland is unavailable or the app is launched through XWayland.
display_binds=()
electron_display_args=()
if [ -n "${WAYLAND_DISPLAY:-}" ] && [ -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ]; then
    display_binds+=(
        --setenv WAYLAND_DISPLAY "$WAYLAND_DISPLAY"
        --ro-bind "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY"
    )
    electron_display_args+=(--ozone-platform=wayland)
elif [ -n "${DISPLAY:-}" ]; then
    display_binds+=(--setenv DISPLAY "$DISPLAY")
    if [ -d /tmp/.X11-unix ]; then
        display_binds+=(--ro-bind /tmp/.X11-unix /tmp/.X11-unix)
    fi

    xauthority="${XAUTHORITY:-}"
    if [ -n "$xauthority" ] && [ -f "$xauthority" ]; then
        display_binds+=(
            --setenv XAUTHORITY "$xauthority"
            --ro-bind "$xauthority" "$xauthority"
        )
    fi
    electron_display_args+=(--ozone-platform=x11)
else
    echo "Proton Pass requires a Wayland or X11 display." >&2
    exit 1
fi

# Electron loads the GPU stack dynamically. Expose only the DRM paths needed
# to enumerate the graphics device rather than the host's complete sysfs tree.
sandbox_gpu_binds

# /usr/lib without unrelated application runtimes; Proton Pass uses its
# bundled Electron resources and the system graphics, font and network
# libraries. It can open login URLs and import/export files through the
# desktop, so the helper commands are listed explicitly.
sandbox_usr_binds \
    basename bash cut dbus-send dirname env gio gdbus grep head kde-open \
    readlink realpath sed tail tr xdg-open

sandbox_share_binds \
    /usr/share/fonts /usr/share/icons /usr/share/pixmaps /usr/share/mime \
    /usr/share/glib-2.0 /usr/share/gtk-3.0 /usr/share/themes \
    /usr/share/fontconfig /usr/share/X11/xkb /usr/share/zoneinfo \
    /usr/share/dbus-1 /usr/share/kf6 /usr/share/kservices6

home_binds=(--bind "$proton_pass_home" "$sandbox_home")
if [ -d /home/max/Downloads ]; then
    home_binds+=(--bind /home/max/Downloads "$sandbox_home/Downloads")
fi

sandbox_environment_args
sandbox_etc_binds
sandbox_namespace_args

exec bwrap \
    "${environment_args[@]}" \
    "${usr_binds[@]}" \
    --ro-bind /opt/proton-pass /opt/proton-pass \
    "${share_binds[@]}" \
    "${etc_binds[@]}" \
    "${home_binds[@]}" \
    "${display_binds[@]}" \
    --tmpfs /tmp \
    --ro-bind "$XDG_RUNTIME_DIR/bus" "$XDG_RUNTIME_DIR/bus" \
    --dev /dev \
    --dev-bind /dev/dri /dev/dri \
    --tmpfs /dev/shm \
    --tmpfs /sys \
    "${gpu_binds[@]}" \
    --proc /proc \
    "${namespace_args[@]}" \
    -- "/opt/proton-pass/Proton Pass" \
    --no-sandbox \
    --password-store=basic \
    "${electron_display_args[@]}" \
    "$@"
