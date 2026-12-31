#!/bin/bash

set -euo pipefail

# Shared sandbox building blocks (config/app/lib/sandbox.sh in the repository).
# shellcheck source=config/app/lib/sandbox.sh
source /usr/local/lib/x86-64-setup/sandbox.sh

# Lavender (config/app/Lavender/package/lavender, the desktop and legion): synced lyrics for
# the whole music library, written inside each track, which Jellyfin reads (for the albums
# Waves didn't save, or saved without them). Waves also runs it, inside its
# own sandbox, for each track it saves (config/app/Waves/Waves.sh). It sees ~/app/Lavender as
# its home directory: its settings, library and local copy of LRCLIB are in
# ~/app/Lavender/.local/share/io.github.iamprivacy.lrclocalget.
app_home="/home/max/app/Lavender"
sandbox_home="/home/max"
# The music library in Proton Drive, writable at its real path (on the desktop: the HDD's
# folder, mounted there): the lyrics are written into its tracks.
music="/home/max/consume/listen/content"

sandbox_require_session "Lavender"
# What it writes goes into Proton Drive's folder: not before Proton Drive is there
sandbox_require_proton_drive "Lavender"

mkdir -p "$app_home" "$music"

# The settings this repository keeps (config/app/Lavender/settings/): lyrics inside the tracks,
# no files beside them. Written before the app starts, which reads them then.
/usr/local/lib/x86-64-setup/lavender/apply_settings.py ||
    printf 'Lavender: the repository settings were not applied\n' >&2

# GTK takes Wayland when WAYLAND_DISPLAY is set, X11 otherwise.
display_binds=()
if [ -n "${WAYLAND_DISPLAY:-}" ] && [ -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ]; then
    display_binds+=(
        --setenv WAYLAND_DISPLAY "$WAYLAND_DISPLAY"
        --setenv GDK_BACKEND wayland
        --ro-bind "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY"
    )
elif [ -n "${DISPLAY:-}" ]; then
    display_binds+=(--setenv DISPLAY "$DISPLAY" --setenv GDK_BACKEND x11)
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
    echo "Lavender requires a Wayland or X11 display." >&2
    exit 1
fi

sandbox_gpu_binds

# legion's screens hang off the NVIDIA GPU: its driver draws through /dev/nvidia*, and
# WebKitGTK's DMA-BUF renderer shows a blank window with it.
nvidia_binds=()
for nvidia_device in /dev/nvidia*; do
    [ -e "$nvidia_device" ] && nvidia_binds+=(--dev-bind "$nvidia_device" "$nvidia_device")
done
if [ ${#nvidia_binds[@]} -gt 0 ]; then
    nvidia_binds+=(--setenv WEBKIT_DISABLE_DMABUF_RENDERER 1)
fi

# Its player (a track's lyrics played along) goes through GStreamer to PipeWire.
sandbox_audio_binds

# /usr/lib with WebKitGTK and its helper processes (/usr/lib/webkit2gtk-4.1); from /usr/bin,
# Lavender and what opening links needs, and bwrap: GTK loads its icons through glycin
# (/usr/share/glycin-loaders), which runs each image loader in a bwrap sandbox of its own;
# without them Lavender crashes at its first icon.
sandbox_usr_binds \
    basename bash bwrap cut dbus-send dirname env gdbus gio grep head \
    Lavender readlink realpath sed tail tr xdg-mime

sandbox_url_opener_binds

sandbox_share_binds \
    /usr/share/fonts /usr/share/icons /usr/share/pixmaps /usr/share/fontconfig \
    /usr/share/X11/xkb /usr/share/zoneinfo /usr/share/alsa /usr/share/pipewire \
    /usr/share/mime /usr/share/glib-2.0 /usr/share/glycin-loaders /usr/share/gtk-3.0 /usr/share/themes \
    /usr/share/gstreamer-1.0 /usr/share/drirc.d /usr/share/locale

# Filtered session bus: the portal (the music folder chosen, links), notifications, the
# accessibility bus WebKitGTK asks for.
sandbox_session_bus "Lavender" \
    "${sandbox_bus_desktop_rules[@]}"

sandbox_environment_args
sandbox_etc_binds
sandbox_namespace_args

# The network is the host's (LRCLIB and the other lyrics sources). WebKitGTK's own sandbox
# (bubblewrap again, around its web processes) is off: this one is the sandbox, and the page
# is Lavender's own interface.
exec bwrap \
    "${environment_args[@]}" \
    --setenv WEBKIT_DISABLE_SANDBOX_THIS_IS_DANGEROUS 1 \
    "${usr_binds[@]}" \
    "${url_opener_binds[@]}" \
    "${share_binds[@]}" \
    "${etc_binds[@]}" \
    --ro-bind /etc/alsa /etc/alsa \
    --bind "$app_home" "$sandbox_home" \
    --bind "$music" "$music" \
    "${display_binds[@]}" \
    "${audio_binds[@]}" \
    --tmpfs /tmp \
    "${session_bus_binds[@]}" \
    --dev /dev \
    --dev-bind-try /dev/dri /dev/dri \
    "${nvidia_binds[@]}" \
    --tmpfs /dev/shm \
    --tmpfs /sys \
    "${gpu_binds[@]}" \
    --proc /proc \
    "${namespace_args[@]}" \
    -- /usr/bin/Lavender "$@"
