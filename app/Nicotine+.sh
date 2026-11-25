#!/bin/bash

set -euo pipefail

# Shared sandbox building blocks (app/lib/sandbox.sh in the repository).
# shellcheck source=app/lib/sandbox.sh
source /usr/local/lib/x86-64-setup/sandbox.sh

nicotine_home="/home/max/app/Nicotine+"
sandbox_home="/home/max"
synced_state="/home/max/cloud/Proton Drive/consume/Nicotine+/$(< /etc/hostname)"

sandbox_require_session "Nicotine+"

# --at-login: in the system tray, disconnected, once Proton Drive is mounted.
at_login=()
hidden=()
if [ "${1:-}" = --at-login ]; then
    shift
    at_login=(--at-login)
    hidden=(--hidden)
    for ((second = 0; second < 90; second++)); do
        findmnt --types fuse.protondrive --mountpoint "/home/max/cloud/Proton Drive" >/dev/null && break
        sleep 1
    done
fi
sandbox_require_proton_drive "Nicotine+"

# Settings and data are in Proton Drive, one folder per machine; downloads are
# local. The build cannot make these folders (Proton Drive is not mounted then).
mkdir -p "$synced_state/config" "$synced_state/data" \
    "$nicotine_home/downloads" "$nicotine_home/incomplete" "$nicotine_home/received"
for state in .config/nicotine .local/share/nicotine; do
    # A link into ~/cloud/Dropbox, from an earlier version of this setup.
    if [ -L "$nicotine_home/$state" ]; then
        rm "$nicotine_home/$state"
    fi
    mkdir -p "$nicotine_home/$state"
done
if [ ! -e "$synced_state/config/config" ]; then
    cat > "$synced_state/config/config" <<EOF
[transfers]
incompletedir = $sandbox_home/incomplete
downloaddir = $sandbox_home/downloads
uploaddir = $sandbox_home/received
EOF
fi

# Listen on the port Proton VPN forwards, if it does.
/usr/local/bin/x86-64-setup-forwarded-port nicotine "$synced_state/config/config" "${at_login[@]}" || true

display_binds=()
if [ -n "${WAYLAND_DISPLAY:-}" ] && [ -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ]; then
    display_binds+=(
        --setenv WAYLAND_DISPLAY "$WAYLAND_DISPLAY"
        --ro-bind "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY"
    )
else
    echo "Nicotine+ requires a Wayland display." >&2
    exit 1
fi

sandbox_gpu_binds

# /usr/lib without unrelated application runtimes, and from /usr/bin only
# Python and what opening links needs.
sandbox_usr_binds \
    basename bash cut dbus-send dirname env gio gdbus grep head nicotine \
    python python3 readlink realpath sed tail tr xdg-mime

# Links and folders open outside the sandbox, through the desktop portal.
sandbox_url_opener_binds

sandbox_share_binds \
    /usr/share/fonts /usr/share/icons /usr/share/pixmaps /usr/share/mime \
    /usr/share/glib-2.0 /usr/share/gtk-4.0 /usr/share/themes \
    /usr/share/fontconfig /usr/share/X11/xkb /usr/share/zoneinfo \
    /usr/share/locale

sandbox_audio_binds

# Filtered session bus: desktop services, and its own single-instance name.
sandbox_session_bus "Nicotine+" \
    "${sandbox_bus_desktop_rules[@]}" \
    "--own=org.nicotine_plus.Nicotine"

sandbox_environment_args
sandbox_etc_binds
sandbox_namespace_args

# Peer-to-peer: the network stays shared with the host.
exec bwrap \
    "${environment_args[@]}" \
    --setenv PYTHONUNBUFFERED 1 \
    "${usr_binds[@]}" \
    "${url_opener_binds[@]}" \
    "${share_binds[@]}" \
    "${etc_binds[@]}" \
    --bind "$nicotine_home" "$sandbox_home" \
    --bind "$synced_state/config" "$sandbox_home/.config/nicotine" \
    --bind "$synced_state/data" "$sandbox_home/.local/share/nicotine" \
    "${display_binds[@]}" \
    "${audio_binds[@]}" \
    --tmpfs /tmp \
    "${session_bus_binds[@]}" \
    --dev /dev \
    --dev-bind-try /dev/dri /dev/dri \
    --tmpfs /dev/shm \
    --tmpfs /sys \
    "${gpu_binds[@]}" \
    --proc /proc \
    "${namespace_args[@]}" \
    -- /usr/bin/nicotine "${hidden[@]}" "$@" \
    > >(exec /usr/local/bin/x86-64-setup-forwarded-port watch)
