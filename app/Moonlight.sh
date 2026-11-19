#!/bin/bash

set -euo pipefail

# Shared sandbox building blocks (app/lib/sandbox.sh in the repository).
# shellcheck source=app/lib/sandbox.sh
source /usr/local/lib/x86-64-setup/sandbox.sh

moonlight_home="/home/max/app/Moonlight"
sandbox_home="/home/max"

if [ -z "${XDG_RUNTIME_DIR:-}" ]; then
    echo "Moonlight requires an active desktop session." >&2
    exit 1
fi


mkdir -p "$moonlight_home"

# Qt and SDL need one of the session display protocols. Keep the display
# socket and X11 authentication file read-only inside the sandbox.
display_binds=()
qt_platform=""
if [ -n "${WAYLAND_DISPLAY:-}" ] && [ -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ]; then
    display_binds+=(
        --setenv WAYLAND_DISPLAY "$WAYLAND_DISPLAY"
        --ro-bind "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY"
    )
    qt_platform=wayland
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
    qt_platform=xcb
else
    echo "Moonlight requires a Wayland or X11 display." >&2
    exit 1
fi

# Moonlight uses VA-API/DRM for hardware video decoding. Expose only the GPU
# metadata needed to resolve the DRM cards and their PCI devices.
gpu_binds=()
for path in /sys/dev /sys/class/drm /sys/bus/pci; do
    [ -e "$path" ] && gpu_binds+=(--ro-bind "$path" "$path")
done
for card in /sys/class/drm/card[0-9]*; do
    [ -e "$card" ] || continue
    dev_path=$(readlink -f "$card/device")
    [ -d "$dev_path" ] && gpu_binds+=(--ro-bind "$dev_path" "$dev_path")
done

device_binds=()
for path in /dev/dri /dev/input /dev/snd; do
    [ -e "$path" ] && device_binds+=(--dev-bind "$path" "$path")
done

# SDL audio normally uses PipeWire, with PulseAudio and direct ALSA device
# access as fallbacks. Bind the session endpoints without exposing the rest
# of the user's runtime directory: `--ro-bind / /` below would show all of
# it (the real D-Bus socket, systemd's private socket), so the directory is
# covered with an empty one first and only these endpoints are put back.
audio_binds=()
if [ -S "$XDG_RUNTIME_DIR/pipewire-0" ]; then
    audio_binds+=(
        --ro-bind "$XDG_RUNTIME_DIR/pipewire-0" "$XDG_RUNTIME_DIR/pipewire-0"
        --setenv PIPEWIRE_REMOTE pipewire-0
    )
fi
if [ -d "$XDG_RUNTIME_DIR/pulse" ]; then
    audio_binds+=(
        --ro-bind "$XDG_RUNTIME_DIR/pulse" "$XDG_RUNTIME_DIR/pulse"
        --setenv PULSE_SERVER "unix:$XDG_RUNTIME_DIR/pulse/native"
    )
fi

system_bus_binds=()
if [ -S /run/dbus/system_bus_socket ]; then
    system_bus_binds+=(--ro-bind /run/dbus/system_bus_socket /run/dbus/system_bus_socket)
fi

# Filtered session bus (app/lib/sandbox.sh): desktop services only.
sandbox_session_bus "Moonlight" "${sandbox_bus_desktop_rules[@]}"

# Moonlight is a network client, so keep the host network namespace for
# pairing, discovery, and streaming. Its application state remains the only
# writable part of the user's home visible below.
exec bwrap \
    --clearenv \
    --setenv PATH /usr/bin \
    --setenv HOME "$sandbox_home" \
    --setenv USER max \
    --setenv LOGNAME max \
    --setenv XDG_RUNTIME_DIR "$XDG_RUNTIME_DIR" \
    --setenv DBUS_SESSION_BUS_ADDRESS "unix:path=$XDG_RUNTIME_DIR/bus" \
    --setenv QT_QPA_PLATFORM "$qt_platform" \
    --setenv QT_QPA_PLATFORMTHEME kde \
    --setenv LC_ALL en_US.UTF-8 \
    --setenv TZ UTC \
    --ro-bind / / \
    --tmpfs /home \
    --bind "$moonlight_home" "$sandbox_home" \
    --tmpfs /tmp \
    --tmpfs /dev/shm \
    --proc /proc \
    --dev /dev \
    "${device_binds[@]}" \
    --tmpfs /sys \
    "${gpu_binds[@]}" \
    --perms 0700 --tmpfs "$XDG_RUNTIME_DIR" \
    "${display_binds[@]}" \
    "${audio_binds[@]}" \
    "${session_bus_binds[@]}" \
    "${system_bus_binds[@]}" \
    --unshare-pid \
    --unshare-ipc \
    --unshare-uts \
    --unshare-cgroup \
    --hostname localhost \
    --cap-drop ALL \
    --new-session \
    --die-with-parent \
    -- /usr/bin/moonlight "$@"
