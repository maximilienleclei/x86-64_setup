#!/bin/bash
# Show and control an Android device's screen: x86-64-setup-scrcpy <device>
# (a key of DEVICES in app/AndroidScreen.py; one menu entry per device).

set -euo pipefail

# Shared sandbox building blocks (app/lib/sandbox.sh in the repository).
# shellcheck source=app/lib/sandbox.sh
source /usr/local/lib/x86-64-setup/sandbox.sh

scrcpy_home="/home/max/app/Scrcpy"
sandbox_home="/home/max"
adb_server="x86-64-setup-adb-server.service"

sandbox_require_session "scrcpy"

mkdir -p "$scrcpy_home"

# The devices are reached through the adb server, a separate sandboxed user
# service that alone holds the key they have authorised (~/app/adb). An adb
# command in here would otherwise start its own server, with a new key.
if ! systemctl --user start "$adb_server"; then
    notify-send --app-name=scrcpy --icon=scrcpy scrcpy "The adb server ($adb_server) does not start."
    exit 1
fi

# The tailnet addresses, read here: the sandbox gets no access to Tailscale.
tailnet_status=$(tailscale status --json 2>/dev/null || echo '{}')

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
    xauthority="${XAUTHORITY:-}"
    if [ -n "$xauthority" ] && [ -f "$xauthority" ]; then
        display_binds+=(
            --setenv XAUTHORITY "$xauthority"
            --ro-bind "$xauthority" "$xauthority"
        )
    fi
else
    echo "scrcpy requires a Wayland or X11 display." >&2
    exit 1
fi

# Hardware video decoding (VA-API).
sandbox_gpu_binds

# The device's sound, when scrcpy forwards it.
sandbox_audio_binds

# adb here is only a client of the server; scrcpy pushes its device-side
# server (/usr/share/scrcpy) through it.
sandbox_usr_binds adb notify-send python scrcpy

sandbox_share_binds \
    /usr/share/scrcpy /usr/share/icons /usr/share/fonts /usr/share/fontconfig \
    /usr/share/X11/xkb /usr/share/zoneinfo

# Filtered session bus: notifications (why a device was not found).
sandbox_session_bus "scrcpy" "${sandbox_bus_desktop_rules[@]}"

sandbox_environment_args
sandbox_etc_binds
sandbox_namespace_args

# The host network: the adb server on localhost and the devices themselves.
exec bwrap \
    "${environment_args[@]}" \
    --setenv X86_64_SETUP_TAILNET_STATUS "$tailnet_status" \
    "${usr_binds[@]}" \
    --ro-bind /usr/local/bin/x86-64-setup-android-screen /usr/local/bin/x86-64-setup-android-screen \
    "${share_binds[@]}" \
    "${etc_binds[@]}" \
    --bind "$scrcpy_home" "$sandbox_home" \
    "${display_binds[@]}" \
    "${audio_binds[@]}" \
    --tmpfs /tmp \
    "${session_bus_binds[@]}" \
    --dev /dev \
    --dev-bind /dev/dri /dev/dri \
    --tmpfs /dev/shm \
    --tmpfs /sys \
    "${gpu_binds[@]}" \
    --proc /proc \
    "${namespace_args[@]}" \
    -- /usr/bin/python /usr/local/bin/x86-64-setup-android-screen "$@"
