#!/bin/bash

set -euo pipefail

# Shared sandbox building blocks (config/app/lib/sandbox.sh in the repository).
# shellcheck source=config/app/lib/sandbox.sh
source /usr/local/lib/x86-64-setup/sandbox.sh

discord_home="/home/max/app/Discord"
sandbox_home="/home/max"

sandbox_require_session "Discord"

mkdir -p "$discord_home"

# Arch's package holds only Discord's launcher (/usr/share/discord). At its
# first start the launcher downloads Discord itself into ~/.config/discord,
# which is $discord_home/.config/discord here, and keeps it up to date there:
# the downloaded program runs inside this sandbox like the launcher.

# Prefer native Wayland on Plasma (screen sharing then goes through the
# desktop portal), with an X11 fallback.
display_binds=()
electron_display_args=()
if [ -n "${WAYLAND_DISPLAY:-}" ] && [ -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ]; then
    display_binds+=(
        --setenv WAYLAND_DISPLAY "$WAYLAND_DISPLAY"
        --ro-bind "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY"
    )
    electron_display_args+=(--ozone-platform=wayland "--enable-features=UseOzonePlatform,WebRTCPipeWireCapturer")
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
    electron_display_args+=(--ozone-platform=x11)
else
    echo "Discord requires a Wayland or X11 display." >&2
    exit 1
fi

sandbox_gpu_binds

# /usr/lib without unrelated application runtimes, and from /usr/bin only
# the helpers Electron starts through xdg-open and the session's D-Bus.
sandbox_usr_binds \
    basename bash cut dbus-send dirname env gio gdbus grep head readlink \
    realpath sed tail tr uname xdg-mime

# Links and files open in the user's default application, outside the
# sandbox, through the desktop portal.
sandbox_url_opener_binds

sandbox_share_binds \
    /usr/share/applications /usr/share/fonts /usr/share/icons \
    /usr/share/pixmaps /usr/share/mime /usr/share/glib-2.0 \
    /usr/share/gtk-3.0 /usr/share/themes /usr/share/fontconfig \
    /usr/share/X11/xkb /usr/share/zoneinfo /usr/share/dbus-1

# Voice and video calls: microphone, speakers, camera.
sandbox_audio_binds
sandbox_camera_binds

home_binds=(--bind "$discord_home" "$sandbox_home")
if [ -d /home/max/Downloads ]; then
    home_binds+=(--bind /home/max/Downloads "$sandbox_home/Downloads")
fi

# Filtered session bus: notifications, tray icon, portals (links, file
# dialogs, screen sharing). No wallet: Discord does not need one.
#
# A tray icon's bus name holds its process id ("-<pid>-<n>"), and the names
# are shared by the whole session: Proton Pass's and Signal's main processes
# are process 2 of their sandboxes too and own the "-2-" names. Discord runs
# as process 3 (a shell, process 2, starts it below) and owns the "-3-" ones.
sandbox_session_bus "Discord" \
    "${sandbox_bus_desktop_rules[@]}" \
    --own=org.freedesktop.StatusNotifierItem-3-1 \
    --own=org.freedesktop.StatusNotifierItem-3-2 \
    --own=org.kde.StatusNotifierItem-3-1 \
    --own=org.kde.StatusNotifierItem-3-2

sandbox_environment_args
sandbox_etc_binds
# Discord's games list (rich presence, "Playing ...") sees no other process:
# the sandbox has its own process namespace, and its IPC socket stays in the
# sandbox's private runtime directory.
sandbox_namespace_args

exec bwrap \
    "${environment_args[@]}" \
    "${usr_binds[@]}" \
    "${url_opener_binds[@]}" \
    --ro-bind /usr/share/discord /usr/share/discord \
    "${share_binds[@]}" \
    "${etc_binds[@]}" \
    --ro-bind /etc/machine-id /etc/machine-id \
    "${home_binds[@]}" \
    --tmpfs /tmp \
    "${display_binds[@]}" \
    "${audio_binds[@]}" \
    "${session_bus_binds[@]}" \
    --dev /dev \
    --dev-bind /dev/dri /dev/dri \
    "${camera_binds[@]}" \
    --tmpfs /dev/shm \
    --tmpfs /sys \
    "${gpu_binds[@]}" \
    --proc /proc \
    "${namespace_args[@]}" \
    -- /usr/bin/bash -c '/usr/share/discord/discord "$@"; exit "$?"' discord \
    "${electron_display_args[@]}" \
    "$@"
