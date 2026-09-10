#!/bin/bash

set -euo pipefail

nicotine_home="/home/max/app/Nicotine+"
sandbox_home="$nicotine_home"
sandbox_user_home="/home/max"
nicotine_dropbox_root="/home/max/cloud/Dropbox/consume/Nicotine+"

if [ ! -r /etc/hostname ]; then
    echo "Nicotine+ cannot determine the host name: /etc/hostname is unavailable." >&2
    exit 1
fi
nicotine_machine="$(< /etc/hostname)"
case "$nicotine_machine" in
    ""|*[!A-Za-z0-9._-]*)
        echo "Nicotine+ cannot use invalid host name: $nicotine_machine" >&2
        exit 1
        ;;
esac
nicotine_dropbox_state="$nicotine_dropbox_root/$nicotine_machine"

if [ -z "${XDG_RUNTIME_DIR:-}" ]; then
    echo "Nicotine+ requires an active desktop session." >&2
    exit 1
fi

if [ ! -S "$XDG_RUNTIME_DIR/bus" ]; then
    echo "Nicotine+ requires the user's session D-Bus." >&2
    exit 1
fi

mkdir -p \
    "$nicotine_home/downloads" \
    "$nicotine_home/incomplete" \
    "$nicotine_home/received"

if [ ! -d "$nicotine_dropbox_state" ]; then
    echo "Nicotine+ Dropbox state is unavailable: $nicotine_dropbox_state" >&2
    exit 1
fi

display_binds=()
if [ -n "${WAYLAND_DISPLAY:-}" ] \
    && [ -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ]; then
    display_binds+=(
        --setenv WAYLAND_DISPLAY "$WAYLAND_DISPLAY"
        --ro-bind "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY"
    )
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
else
    echo "Nicotine+ requires a Wayland or X11 display." >&2
    exit 1
fi

gpu_binds=()
[ -d /sys/dev ] && gpu_binds+=(--ro-bind /sys/dev /sys/dev)
[ -d /sys/class/drm ] && gpu_binds+=(--ro-bind /sys/class/drm /sys/class/drm)
[ -d /sys/bus/pci ] && gpu_binds+=(--ro-bind /sys/bus/pci /sys/bus/pci)
for card in /sys/class/drm/card[0-9]*; do
    [ -e "$card" ] || continue
    dev_path=$(readlink -f "$card/device")
    [ -d "$dev_path" ] && gpu_binds+=(--ro-bind "$dev_path" "$dev_path")
done

device_binds=()
[ -d /dev/dri ] && device_binds+=(--dev-bind /dev/dri /dev/dri)

home_binds=(
    --tmpfs /home
    --dir "$sandbox_user_home"
    --dir "$sandbox_user_home/app"
    --bind "$nicotine_home" "$sandbox_home"
    --dir "$sandbox_user_home/cloud"
    --dir "$sandbox_user_home/cloud/Dropbox"
    --dir "$sandbox_user_home/cloud/Dropbox/consume"
    --dir "$nicotine_dropbox_root"
    --dir "$nicotine_dropbox_state"
    --bind "$nicotine_dropbox_state" "$nicotine_dropbox_state"
)

# Nicotine+ is a peer-to-peer client, so its network namespace remains shared
# for server connectivity and peer transfers. Its application state and local
# transfer folders remain confined to the dedicated app home; recoverable
# configuration/data are exposed through the host-specific Dropbox state bind.
exec bwrap \
    --clearenv \
    --setenv PATH /usr/bin \
    --setenv HOME "$sandbox_home" \
    --setenv USER max \
    --setenv LOGNAME max \
    --setenv XDG_RUNTIME_DIR "$XDG_RUNTIME_DIR" \
    --setenv DBUS_SESSION_BUS_ADDRESS "unix:path=$XDG_RUNTIME_DIR/bus" \
    --setenv XDG_CONFIG_HOME "$sandbox_home/.config" \
    --setenv XDG_DATA_HOME "$sandbox_home/.local/share" \
    --setenv NICOTINE_CONTENT_HOME "$sandbox_home" \
    --setenv XDG_CURRENT_DESKTOP KDE \
    --setenv KDE_FULL_SESSION true \
    --setenv KDE_SESSION_VERSION 6 \
    --setenv LC_ALL en_CA.UTF-8 \
    --setenv TZ UTC \
    --ro-bind / / \
    "${home_binds[@]}" \
    --ro-bind "$XDG_RUNTIME_DIR/bus" "$XDG_RUNTIME_DIR/bus" \
    "${display_binds[@]}" \
    --dev /dev \
    "${device_binds[@]}" \
    --tmpfs /dev/shm \
    --tmpfs /tmp \
    --tmpfs /sys \
    "${gpu_binds[@]}" \
    --proc /proc \
    --unshare-pid \
    --unshare-ipc \
    --unshare-uts \
    --unshare-cgroup \
    --hostname localhost \
    --cap-drop ALL \
    --new-session \
    --die-with-parent \
    -- /usr/bin/nicotine "$@"
