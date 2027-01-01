#!/bin/bash

set -euo pipefail

# Shared sandbox building blocks (config/app/lib/sandbox.sh in the repository).
# shellcheck source=config/app/lib/sandbox.sh
source /usr/local/lib/x86-64-setup/sandbox.sh

# Waves (config/app/Waves/package/waves, the desktop and legion): saves music from the
# user's own TIDAL account into the music library, each album with its cover and each track
# with its lyrics inside it (config/app/Waves/settings/). It sees ~/app/Waves as its home
# directory: its sign-in and settings are in ~/app/Waves/.config/Waves.
app_home="/home/max/app/Waves"
sandbox_home="/home/max"
# The music library in Proton Drive, writable at its real path (on the desktop: the HDD's
# folder, mounted there), so that the folder its file dialog returns exists inside too.
music="/home/max/consume/listen/content"
# Lavender's data (its settings, its local copy of LRCLIB): Waves asks Lavender for lyrics by
# running it, inside this sandbox, as a worker with no window (/usr/bin/Lavender).
lavender_data="/home/max/app/Lavender/.local/share/io.github.iamprivacy.lrclocalget"

sandbox_require_session "Waves"
# What it saves goes into Proton Drive's folder: not before Proton Drive is there
sandbox_require_proton_drive "Waves"

mkdir -p "$app_home" "$music" "$lavender_data"

# The settings this repository keeps (config/app/Waves/settings/): where it saves, the lyrics,
# the cover files and the names. Written before the app starts, which reads them then.
/usr/local/lib/x86-64-setup/waves/apply_settings.py ||
    printf 'Waves: the repository settings were not applied\n' >&2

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
    echo "Waves requires a Wayland or X11 display." >&2
    exit 1
fi

sandbox_gpu_binds

# legion's screens hang off the NVIDIA GPU: its driver draws through
# /dev/nvidia*, not /dev/dri (without them the window stays black).
nvidia_binds=()
for nvidia_device in /dev/nvidia*; do
    [ -e "$nvidia_device" ] && nvidia_binds+=(--dev-bind "$nvidia_device" "$nvidia_device")
done

# Its player plays through PipeWire (or PulseAudio's socket).
sandbox_audio_binds

# /usr/lib for the GPU drivers and the system libraries its build leaves out; from /usr/bin,
# ffmpeg and ffprobe (its "system" ffmpeg: FLAC and Dolby Atmos files are remuxed with them),
# Lavender (its lyrics worker), and what opening links needs (the TIDAL sign-in page opens in
# the browser, outside the sandbox).
sandbox_usr_binds \
    basename bash cut dbus-send dirname env ffmpeg ffprobe gdbus gio grep head \
    Lavender readlink realpath sed tail tr xdg-mime

sandbox_url_opener_binds

sandbox_share_binds \
    /usr/share/fonts /usr/share/icons /usr/share/pixmaps /usr/share/fontconfig \
    /usr/share/X11/xkb /usr/share/zoneinfo /usr/share/alsa /usr/share/pipewire \
    /usr/share/mime /usr/share/glib-2.0 /usr/share/drirc.d /usr/share/vulkan \
    /usr/share/locale

# Filtered session bus: the portal, notifications (a download done, failed), the tray.
sandbox_session_bus "Waves" \
    "${sandbox_bus_desktop_rules[@]}"

sandbox_environment_args
sandbox_etc_binds
sandbox_namespace_args

# The network is the host's (TIDAL, LRCLIB, MusicBrainz).
#
# C.UTF-8: the library's en_US.UTF-8 is not generated on these machines, and in the C locale
# it falls back to, its Python fails on the first file name that isn't ASCII ("·").
status=0
bwrap \
    "${environment_args[@]}" \
    --setenv LC_ALL C.UTF-8 \
    "${usr_binds[@]}" \
    "${url_opener_binds[@]}" \
    --ro-bind /opt/waves /opt/waves \
    "${share_binds[@]}" \
    "${etc_binds[@]}" \
    --ro-bind /etc/alsa /etc/alsa \
    --bind "$app_home" "$sandbox_home" \
    --bind "$lavender_data" "$sandbox_home/.local/share/io.github.iamprivacy.lrclocalget" \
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
    -- /opt/waves/Waves "$@" || status=$?

# Once it has quit: the edition labels ("Dolby Atmos", "Explicit Version", "Deluxe", ...) out
# of the albums' and tracks' titles and names, which it has no setting for
# (config/app/Waves/tidy_titles.py)
/usr/local/lib/x86-64-setup/waves/tidy_titles.py ||
    printf 'Waves: the titles were not tidied\n' >&2
# Then the Dolby Atmos versions of the tracks saved in stereo too, left out of Jellyfin
# (a .ignore in their album's folder, config/app/Waves/atmos_twins.py)
/usr/local/lib/x86-64-setup/waves/atmos_twins.py ||
    printf 'Waves: the Atmos versions were not left out of Jellyfin\n' >&2
exit "$status"
