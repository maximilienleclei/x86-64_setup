#!/bin/bash

set -euo pipefail

# Shared sandbox building blocks (config/app/lib/sandbox.sh in the repository).
# shellcheck source=config/app/lib/sandbox.sh
source /usr/local/lib/x86-64-setup/sandbox.sh

# Jellyfin Desktop (config/app/Jellyfin Desktop/package/jellyfin-desktop, legion only): plays the
# desktop's Jellyfin over the tailnet, and hands Dolby audio (Atmos) to the
# HDMI output untouched, which a browser can't: its own passthrough setting,
# and the HDMI output's (config/host/legion/home/.config/wireplumber/). It sees
# ~/app/Jellyfin Desktop as its home directory: its server, sign-in and
# settings are in ~/app/Jellyfin Desktop/.local/share/jellyfin-desktop.
app_home="/home/max/app/Jellyfin Desktop"
sandbox_home="/home/max"

sandbox_require_session "Jellyfin Desktop"

mkdir -p "$app_home"

# Jellyfin through a proxy of legion's (config/app/Jellyfin Desktop/atmos_proxy.py), which plays a
# track's Dolby Atmos version while the soundbar's rear speakers are on. Started before the app,
# stopped with it. It prints "ready" once it listens; if it doesn't within proxy_seconds, the app
# goes straight to Jellyfin instead (its address then in the settings, below).
proxy=/usr/local/lib/x86-64-setup/jellyfin-desktop/atmos_proxy.py
proxy_seconds=10
web_client_args=()
coproc atmos_proxy { exec "$proxy"; }
proxy_ready=
if [ -n "${atmos_proxy[0]:-}" ]; then
    read -r -t "$proxy_seconds" -u "${atmos_proxy[0]}" proxy_ready || true
fi
if [ "$proxy_ready" != ready ]; then
    printf 'Jellyfin Desktop: its Atmos proxy did not start, Jellyfin is reached directly\n' >&2
    web_client_args=(--web-client "$("$proxy" --upstream)")
fi
stop_proxy() {
    if [ -n "${atmos_proxy_PID:-}" ]; then
        kill "$atmos_proxy_PID" 2>/dev/null || true
    fi
}
trap stop_proxy EXIT

# The settings this repository keeps (config/app/Jellyfin Desktop/settings/): passthrough,
# the classic layout, the proxy's address. Written before the app starts, which reads them then.
/usr/local/lib/x86-64-setup/jellyfin-desktop/apply_settings.py "${web_client_args[@]}" ||
    printf 'Jellyfin Desktop: the repository settings were not applied\n' >&2

# Qt takes Wayland when WAYLAND_DISPLAY is set, X11 otherwise.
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
    echo "Jellyfin Desktop requires a Wayland or X11 display." >&2
    exit 1
fi

sandbox_gpu_binds

# legion's screens hang off the NVIDIA GPU: its driver draws through
# /dev/nvidia*, not /dev/dri (without them the window stays black).
nvidia_binds=()
for nvidia_device in /dev/nvidia*; do
    [ -e "$nvidia_device" ] && nvidia_binds+=(--dev-bind "$nvidia_device" "$nvidia_device")
done

# mpv plays through PipeWire (its passthrough too: PipeWire hands the Dolby
# stream to the HDMI output untouched), with the AppImage's own client
# library, which reads /usr/share/pipewire, and ALSA's (/etc/alsa,
# /usr/share/alsa) for its device list. No /dev/snd.
sandbox_audio_binds

# /usr/lib for the GPU drivers only: everything else is in the AppImage, under
# /opt/jellyfin-desktop. Its AppRun is a bash script using dirname and readlink.
sandbox_usr_binds bash dirname readlink

sandbox_share_binds \
    /usr/share/fonts /usr/share/icons /usr/share/fontconfig \
    /usr/share/X11/xkb /usr/share/zoneinfo /usr/share/alsa /usr/share/pipewire \
    /usr/share/vulkan /usr/share/drirc.d /usr/share/mime

# Filtered session bus: the portal and keeping the screen awake while playing.
sandbox_session_bus "Jellyfin Desktop" \
    "${sandbox_bus_desktop_rules[@]}"

sandbox_environment_args
sandbox_etc_binds
sandbox_namespace_args

# The network is the host's: the desktop's Jellyfin is reached on the tailnet
# (http://desktop:8096), through the proxy on 127.0.0.1. Chromium's own sandbox is off (AppRun sets
# QTWEBENGINE_DISABLE_SANDBOX): bwrap is the sandbox.
#
# XDG_DATA_DIRS: AppRun puts its own folder in front of it; left unset, the
# system's /usr/share is missing behind it, Chromium can't tell the web
# client's page is HTML (/usr/share/mime), and the window stays black.
status=0
bwrap \
    "${environment_args[@]}" \
    --setenv XDG_DATA_DIRS /usr/share \
    "${usr_binds[@]}" \
    --ro-bind /opt/jellyfin-desktop /opt/jellyfin-desktop \
    "${share_binds[@]}" \
    "${etc_binds[@]}" \
    --ro-bind /etc/alsa /etc/alsa \
    --bind "$app_home" "$sandbox_home" \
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
    -- /opt/jellyfin-desktop/AppRun "$@" || status=$?
exit "$status"
