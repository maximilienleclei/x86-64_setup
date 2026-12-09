#!/bin/bash

set -euo pipefail

# Shared sandbox building blocks (config/app/lib/sandbox.sh in the repository).
# shellcheck source=config/app/lib/sandbox.sh
source /usr/local/lib/x86-64-setup/sandbox.sh

wechat_home="/home/max/app/WeChat"
sandbox_home="/home/max"

sandbox_require_session "WeChat"

mkdir -p "$wechat_home"

# The Tencent Linux client is packaged as an X11/Qt application. Prefer
# XWayland when Plasma exports DISPLAY, but retain a native Wayland fallback.
display_binds=()
qt_platform=""
if [ -n "${DISPLAY:-}" ]; then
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
    qt_platform=xcb
elif [ -n "${WAYLAND_DISPLAY:-}" ] && [ -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ]; then
    display_binds+=(
        --setenv WAYLAND_DISPLAY "$WAYLAND_DISPLAY"
        --ro-bind "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY"
    )
    qt_platform=wayland
else
    echo "WeChat requires a Wayland or X11 display." >&2
    exit 1
fi

# Expose only the graphics device metadata and DRM nodes needed by Qt.
sandbox_gpu_binds

# /usr/lib without unrelated application runtimes (WeChat's own runtime is
# mounted separately from /opt), and from /usr/bin only these helpers.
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
    /usr/share/X11/xkb /usr/share/zoneinfo /usr/share/dbus-1

sandbox_audio_binds

sandbox_camera_binds

sandbox_system_bus_binds

home_binds=(--bind "$wechat_home" "$sandbox_home")
if [ -d /home/max/Downloads ]; then
    home_binds+=(--bind /home/max/Downloads "$sandbox_home/Downloads")
fi

# Filtered session bus, plus the input-method services for Chinese input.
sandbox_session_bus "WeChat" \
    "${sandbox_bus_desktop_rules[@]}" \
    --talk=org.freedesktop.portal.IBus \
    --talk=org.freedesktop.portal.Fcitx \
    --talk=org.fcitx.Fcitx5

sandbox_environment_args
sandbox_etc_binds
sandbox_namespace_args

exec bwrap \
    "${environment_args[@]}" \
    --setenv QT_QPA_PLATFORM "$qt_platform" \
    --setenv QT_AUTO_SCREEN_SCALE_FACTOR 1 \
    --setenv IBUS_USE_PORTAL 1 \
    "${usr_binds[@]}" \
    "${url_opener_binds[@]}" \
    --ro-bind /opt/wechat /opt/wechat \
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
    "${camera_binds[@]}" \
    --tmpfs /dev/shm \
    --tmpfs /sys \
    "${gpu_binds[@]}" \
    --proc /proc \
    "${namespace_args[@]}" \
    -- "/opt/wechat/wechat" \
    "$@"
