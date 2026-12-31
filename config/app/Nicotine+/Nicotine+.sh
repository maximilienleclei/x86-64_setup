#!/bin/bash

set -euo pipefail

# Shared sandbox building blocks (config/app/lib/sandbox.sh in the repository).
# shellcheck source=config/app/lib/sandbox.sh
source /usr/local/lib/x86-64-setup/sandbox.sh

nicotine_home="/home/max/app/Nicotine+"
sandbox_home="/home/max"
synced_state="/home/max/consume/app/Nicotine+/$(< /etc/hostname)"
# Downloads go to the music folder in Proton Drive, writable at its real path,
# so the folder the desktop's file dialog returns exists inside the sandbox too.
music="/home/max/consume/listen/content"
# The shared library, read-only, on the machines that have it. Dolphin can
# copy the /persist spelling of its path: bind that one too.
library="/home/max/mnt/SATA_HDD_8000GB/listen#content"
shared_binds=()
for path in "$library" "/persist$library"; do
    if [ -d "$path" ]; then
        shared_binds+=(--ro-bind "$path" "$path")
    fi
done

sandbox_require_session "Nicotine+"

# --at-login: in the system tray, disconnected, once Proton Drive is ready.
at_login=()
hidden=()
if [ "${1:-}" = --at-login ]; then
    shift
    at_login=(--at-login)
    hidden=(--hidden)
    sandbox_wait_for_proton_drive
fi
sandbox_require_proton_drive "Nicotine+"

# Settings and data are in Proton Drive, one folder per machine; downloads are
# local. The build cannot make these folders (Proton Drive is not synced then).
mkdir -p "$synced_state/config" "$synced_state/data" \
    "$nicotine_home/downloads" "$nicotine_home/incomplete" "$nicotine_home/received" \
    "$music"
for state in .config/nicotine .local/share/nicotine; do
    mkdir -p "$nicotine_home/$state"
done
if [ ! -e "$synced_state/config/config" ]; then
    cat > "$synced_state/config/config" <<EOF
[transfers]
incompletedir = $sandbox_home/incomplete
downloaddir = $music
uploaddir = $sandbox_home/received
EOF
fi

# Its settings name its folders: those in Proton Drive's folder of before
# (~/cloud/Proton Drive) are where Proton Drive's folder is now, the home.
if grep -q "/home/max/cloud/Proton Drive/" "$synced_state/config/config" 2>/dev/null; then
    sed -i 's#/home/max/cloud/Proton Drive/#/home/max/#g' "$synced_state/config/config"
fi

# Each Dolby Atmos album it shares, shared once more as "<Artist> - <Album> [Dolby Atmos]", so
# that a search for Atmos finds it (config/app/Nicotine+/atmos_shares.py)
/usr/local/lib/x86-64-setup/nicotine/atmos_shares.py "$synced_state/config/config" \
    || printf 'Nicotine+: the Dolby Atmos shares were not updated\n' >&2

# Where Nicotine+ has a Proton VPN tunnel of its own (the desktop:
# config/app/Nicotine+/tunnel.sh), it runs in that tunnel's network namespace,
# which has nothing else: no connection without the tunnel. It is not started
# while the tunnel is down.
own_tunnel=/usr/local/bin/x86-64-setup-nicotine-netns
in_tunnel=()
if [ -x "$own_tunnel" ]; then
    if ! "$own_tunnel" true; then
        notify-send Nicotine+ "Its Proton VPN tunnel is down: Nicotine+ does not start." || true
        exit 1
    fi
    in_tunnel=("$own_tunnel")
fi

# Listen on the port Proton VPN forwards, if it does (its own tunnel's: asked
# from inside it).
"${in_tunnel[@]}" /usr/local/bin/x86-64-setup-forwarded-port nicotine "$synced_state/config/config" "${at_login[@]}" || true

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
if [ ${#in_tunnel[@]} -gt 0 ]; then
    # The tunnel's DNS server: the machine's (127.0.0.53) is out of its reach.
    etc_binds+=(--ro-bind /etc/x86-64-setup/nicotine-resolv.conf /etc/resolv.conf)
fi
sandbox_namespace_args

# Peer-to-peer: the network stays shared with the host (or is its own
# tunnel's, above).
exec "${in_tunnel[@]}" bwrap \
    "${environment_args[@]}" \
    --setenv PYTHONUNBUFFERED 1 \
    "${usr_binds[@]}" \
    "${url_opener_binds[@]}" \
    "${share_binds[@]}" \
    "${etc_binds[@]}" \
    --bind "$nicotine_home" "$sandbox_home" \
    --bind "$synced_state/config" "$sandbox_home/.config/nicotine" \
    --bind "$synced_state/data" "$sandbox_home/.local/share/nicotine" \
    --bind "$music" "$music" \
    "${shared_binds[@]}" \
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
