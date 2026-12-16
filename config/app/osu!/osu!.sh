#!/bin/bash

set -euo pipefail

# Shared sandbox building blocks (config/app/lib/sandbox.sh in the repository).
# shellcheck source=config/app/lib/sandbox.sh
source /usr/local/lib/x86-64-setup/sandbox.sh

# osu! (config/app/osu!/package/osu-lazer). It sees ~/app/osu! as its home directory: its
# beatmaps, skins, scores and settings are in ~/app/osu!/.local/share/osu.
osu_home="/home/max/app/osu!"
sandbox_home="/home/max"

sandbox_require_session "osu!"

mkdir -p "$osu_home"

# SDL takes Wayland when WAYLAND_DISPLAY is set, X11 otherwise.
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
    echo "osu! requires a Wayland or X11 display." >&2
    exit 1
fi

sandbox_gpu_binds
sandbox_nvidia_binds

# Its sound library (BASS) plays through ALSA, whose PipeWire plugin
# (pipewire-alsa, configured in /etc/alsa and /usr/share/alsa) sends it to the
# PipeWire socket. No /dev/snd: it never reaches the sound card directly.
sandbox_audio_binds

# /usr/lib without unrelated application runtimes. osu! is self-contained
# .NET under /opt/osu-lazer; from /usr/bin it needs only the shell and gdbus,
# for the link opener below.
sandbox_usr_binds bash gdbus

# Links (the website, signing in, a beatmap's page) open in the user's
# default browser, outside the sandbox, through the desktop portal.
sandbox_url_opener_binds

sandbox_share_binds \
    /usr/share/fonts /usr/share/icons /usr/share/fontconfig \
    /usr/share/X11/xkb /usr/share/zoneinfo /usr/share/alsa \
    /usr/share/vulkan /usr/share/egl /usr/share/drirc.d

# Beatmaps (.osz), skins (.osk) and replays downloaded with the browser can be
# imported from Downloads.
home_binds=(--bind "$osu_home" "$sandbox_home")
if [ -d /home/max/Downloads ]; then
    home_binds+=(--bind /home/max/Downloads "$sandbox_home/Downloads")
fi

# Filtered session bus: the portal (links) and keeping the screen awake
# while playing.
sandbox_session_bus "osu!" \
    "${sandbox_bus_desktop_rules[@]}"

sandbox_environment_args
sandbox_etc_binds
sandbox_namespace_args

# OSU_EXTERNAL_UPDATE_PROVIDER: the package is updated by the build
# (build/he_upstream_packages.py), so osu! doesn't try to update itself.
exec bwrap \
    "${environment_args[@]}" \
    --setenv OSU_EXTERNAL_UPDATE_PROVIDER 1 \
    "${usr_binds[@]}" \
    "${url_opener_binds[@]}" \
    --ro-bind /opt/osu-lazer /opt/osu-lazer \
    "${share_binds[@]}" \
    "${etc_binds[@]}" \
    --ro-bind /etc/alsa /etc/alsa \
    "${home_binds[@]}" \
    "${display_binds[@]}" \
    "${audio_binds[@]}" \
    --tmpfs /tmp \
    "${session_bus_binds[@]}" \
    --dev /dev \
    --dev-bind /dev/dri /dev/dri \
    "${nvidia_binds[@]}" \
    --tmpfs /dev/shm \
    --tmpfs /sys \
    "${gpu_binds[@]}" \
    --proc /proc \
    "${namespace_args[@]}" \
    -- "/opt/osu-lazer/osu!" "$@"
