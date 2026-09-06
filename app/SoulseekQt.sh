#!/bin/bash

set -euo pipefail

soulseek_home="/home/max/app/SoulseekQt"
sandbox_home="/home/max"

if [ -z "${DISPLAY:-}" ]; then
    echo "SoulseekQt requires an X11 display (including XWayland)." >&2
    exit 1
fi

mkdir -p "$soulseek_home"

display_binds=(
    --setenv DISPLAY "$DISPLAY"
)
if [ -d /tmp/.X11-unix ]; then
    display_binds+=(--ro-bind /tmp/.X11-unix /tmp/.X11-unix)
else
    echo "SoulseekQt cannot access the X11 socket directory." >&2
    exit 1
fi

xauthority="${XAUTHORITY:-/home/max/.Xauthority}"
if [ -f "$xauthority" ]; then
    display_binds+=(
        --setenv XAUTHORITY "$xauthority"
        --ro-bind "$xauthority" "$xauthority"
    )
fi

runtime_args=()
audio_binds=()
if [ -n "${XDG_RUNTIME_DIR:-}" ]; then
    runtime_args+=(--setenv XDG_RUNTIME_DIR "$XDG_RUNTIME_DIR")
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
fi

# SoulseekQt is a peer-to-peer client, so it keeps the host network namespace
# for server connectivity and peer transfers. Its persistent state and files
# remain confined to the dedicated app home below.
exec bwrap \
    --clearenv \
    --setenv PATH /usr/bin:/usr/local/bin \
    --setenv HOME "$sandbox_home" \
    --setenv USER max \
    --setenv LOGNAME max \
    --setenv QT_QPA_PLATFORM xcb \
    --setenv LANG en_CA.UTF-8 \
    --setenv LC_ALL en_CA.UTF-8 \
    --setenv TZ UTC \
    "${runtime_args[@]}" \
    --ro-bind / / \
    --tmpfs /home \
    --bind "$soulseek_home" "$sandbox_home" \
    --dev /dev \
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
    "${display_binds[@]}" \
    "${audio_binds[@]}" \
    --die-with-parent \
    -- /opt/soulseekqt/SoulseekQt "$@"
