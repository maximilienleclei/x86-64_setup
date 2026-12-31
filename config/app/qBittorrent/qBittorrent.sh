#!/bin/bash

set -euo pipefail

# Shared sandbox building blocks (config/app/lib/sandbox.sh in the repository).
# shellcheck source=config/app/lib/sandbox.sh
source /usr/local/lib/x86-64-setup/sandbox.sh

qbit_home="/home/max/app/qBittorrent"
qbit_config="$qbit_home/.config/qBittorrent"
qbit_data="$qbit_home/.local/share/qBittorrent"
qbit_downloads="$qbit_home/downloads"
qbit_lockfile="$qbit_config/lockfile"
qbit_synced_root="/home/max/consume/app/qBittorrent"
if [ ! -r /etc/hostname ]; then
    echo "qBittorrent cannot determine the host name: /etc/hostname is unavailable." >&2
    exit 1
fi
qbit_machine="$(< /etc/hostname)"
case "$qbit_machine" in
    ""|*[!A-Za-z0-9._-]*)
        echo "qBittorrent cannot use invalid host name: $qbit_machine" >&2
        exit 1
        ;;
esac
qbit_synced_state="$qbit_synced_root/$qbit_machine"
qbit_rw_mounts=(
    "/home/max/consume/play/digital/content"
    "/home/max/mnt/SATA_HDD_8000GB"
    "/home/max/mnt/NVMe_SSD_1000GB"
    "/home/max/mnt/SATA_SSD_240GB"
    "/home/max/mnt/SATA_SSD_480GB"
    "/home/max/mnt/USB_HDD_2000GB"
)
# Dolphin can copy the persistence-side spelling of these paths. Expose only
# the corresponding allowlisted trees under /persist; do not expose /persist
# wholesale to the network-facing client.
qbit_persist_rw_mounts=()
for path in "${qbit_rw_mounts[@]}"; do
    qbit_persist_rw_mounts+=("/persist$path")
done
sandbox_home="/home/max"

if [ -z "${XDG_RUNTIME_DIR:-}" ]; then
    echo "qBittorrent requires an active desktop session." >&2
    exit 1
fi


mkdir -p "$qbit_home" "$qbit_config" "$qbit_data" "$qbit_downloads"

# qBittorrent records its isolated PID namespace as PID 2. Remove only a
# lockfile that is no longer held so a clean restart is not mistaken for a
# second qBittorrent instance. An active instance keeps this file open.
if [ -e "$qbit_lockfile" ] && ! fuser -s "$qbit_lockfile" 2>/dev/null; then
    rm -f "$qbit_lockfile"
fi

# Started with the session, before Proton Drive is ready.
sandbox_wait_for_proton_drive
sandbox_require_proton_drive "qBittorrent"
# The build cannot make this folder (Proton Drive is not synced then).
mkdir -p "$qbit_synced_state"

# Where qBittorrent has a Proton VPN tunnel of its own (the desktop:
# config/app/qBittorrent/tunnel.sh), it runs in that tunnel's network
# namespace, which has nothing else: no connection without the tunnel. It is
# not started while the tunnel is down.
own_tunnel=/usr/local/bin/x86-64-setup-qbittorrent-netns
in_tunnel=()
resolv_conf=/etc/resolv.conf
if [ -x "$own_tunnel" ]; then
    if ! "$own_tunnel" true; then
        notify-send qBittorrent "Its Proton VPN tunnel is down: qBittorrent does not start." || true
        exit 0  # Not started again every few seconds (its service's Restart=on-failure)
    fi
    in_tunnel=("$own_tunnel")
    # The tunnel's DNS server: the machine's (127.0.0.53) is out of its reach.
    resolv_conf=/etc/x86-64-setup/qbittorrent-resolv.conf
fi

# Listen on the port Proton VPN forwards, if it does and Nicotine+ has not got
# it (or its own tunnel's: asked from inside it).
"${in_tunnel[@]}" /usr/local/bin/x86-64-setup-forwarded-port qbittorrent "$qbit_config/qBittorrent.conf" || true

# qBittorrent is a network client, so the network namespace remains shared
# with the host (or is its own tunnel's, above). Filesystem, process, IPC,
# UTS, and cgroup namespaces are isolated below; only qBittorrent's state and
# explicit content trees are writable.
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
    echo "qBittorrent requires a Wayland or X11 display." >&2
    exit 1
fi

# Expose only the graphics metadata and device nodes Qt may use.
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

# qBittorrent can hand links and torrent files to the desktop. Keep the
# helper command surface explicit rather than exposing the host's /usr/bin.
command_binds=()
for command in \
    basename bash dbus-send dirname env gio gdbus python3 \
    readlink realpath sed sh tr xdg-mime
do
    command_path="/usr/bin/$command"
    [ -x "$command_path" ] && command_binds+=(--ro-bind "$command_path" "$command_path")
done

etc_binds=()
for path in \
    /etc/ca-certificates /etc/fonts /etc/hosts /etc/ld.so.cache \
    /etc/locale.conf /etc/localtime /etc/machine-id /etc/nsswitch.conf \
    /etc/ssl /etc/xdg
do
    [ -e "$path" ] && etc_binds+=(--ro-bind "$path" "$path")
done
[ -e "$resolv_conf" ] && etc_binds+=(--ro-bind "$resolv_conf" /etc/resolv.conf)

content_rw_binds=()
persist_content_dirs=()
for path in "${qbit_rw_mounts[@]}" "${qbit_persist_rw_mounts[@]}"; do
    [ -d "$path" ] && content_rw_binds+=(--bind "$path" "$path")
done
for path in "${qbit_persist_rw_mounts[@]}"; do
    persist_content_dirs+=(--dir "$path")
done

# Rebuild only the home paths qBittorrent needs inside the sandbox. The
# profile/data directories remain writable so qBittorrent can save state;
# ordinary home files are not visible.
home_binds=(
    --tmpfs "$sandbox_home"
    --dir "$sandbox_home/.config"
    --dir "$sandbox_home/.local"
    --dir "$sandbox_home/.local/share"
    --dir "$sandbox_home/app"
    --dir "$sandbox_home/app/qBittorrent"
    --bind "$qbit_home" "$qbit_home"
    --dir "$sandbox_home/consume"
    --dir "$sandbox_home/consume/app"
    --dir "$qbit_synced_root"
    --dir "$qbit_synced_state"
    --dir "$sandbox_home/mnt"
    --dir "$sandbox_home/mnt/SATA_HDD_8000GB"
    --dir "$sandbox_home/mnt/NVMe_SSD_1000GB"
    --dir "$sandbox_home/mnt/SATA_SSD_240GB"
    --dir "$sandbox_home/mnt/SATA_SSD_480GB"
    --dir "$sandbox_home/mnt/USB_HDD_2000GB"
    --dir "$sandbox_home/consume/play"
    --dir "$sandbox_home/consume/play/digital"
    --dir "$sandbox_home/consume/play/digital/content"
    --dir /persist
    --dir /persist/home
    --dir /persist/home/max
    --dir /persist/home/max/mnt
    "${persist_content_dirs[@]}"
    --dir "$sandbox_home/Downloads"
)
home_binds+=(
    --bind "$qbit_synced_state" "$qbit_synced_state"
    "${content_rw_binds[@]}"
)
if [ -d /home/max/Downloads ]; then
    home_binds+=(--ro-bind /home/max/Downloads /home/max/Downloads)
fi

system_bus_binds=()
if [ -S /run/dbus/system_bus_socket ]; then
    system_bus_binds+=(--ro-bind /run/dbus/system_bus_socket /run/dbus/system_bus_socket)
fi

# Filtered session bus (config/app/lib/sandbox.sh): desktop services only. "Open"
# and "Open containing folder" go through the desktop portal.
sandbox_session_bus "qBittorrent" "${sandbox_bus_desktop_rules[@]}"
sandbox_url_opener_binds

# Keep the hard cgroup limit so an unbounded libtorrent cache cannot take down
# the desktop. Do not set MemoryHigh: throttling above a soft limit leaves
# qBittorrent alive but unable to make progress; the hard-limit OOM is handled
# by the parent autostart service's Restart=on-failure policy.
exec /usr/bin/systemd-run \
    --user \
    --scope \
    --collect \
    --property=MemoryMax=24G \
    --property=MemorySwapMax=4G \
    --property=OOMPolicy=stop \
    -- \
    "${in_tunnel[@]}" \
    bwrap \
    --clearenv \
    --setenv PATH /usr/bin \
    --setenv HOME "$qbit_home" \
    --setenv USER max \
    --setenv LOGNAME max \
    --setenv XDG_CONFIG_HOME "$qbit_home/.config" \
    --setenv XDG_DATA_HOME "$qbit_home/.local/share" \
    --setenv XDG_CACHE_HOME "$qbit_home/.cache" \
    --setenv XDG_RUNTIME_DIR "$XDG_RUNTIME_DIR" \
    --setenv DBUS_SESSION_BUS_ADDRESS "unix:path=$XDG_RUNTIME_DIR/bus" \
    --setenv XDG_CURRENT_DESKTOP KDE \
    --setenv KDE_FULL_SESSION true \
    --setenv KDE_SESSION_VERSION 6 \
    --setenv QT_QPA_PLATFORM "$qt_platform" \
    --setenv QT_QPA_PLATFORMTHEME kde \
    --setenv LC_ALL en_US.UTF-8 \
    --setenv TZ UTC \
    --ro-bind /usr/lib /usr/lib \
    --ro-bind /usr/share /usr/share \
    --dir /usr/bin \
    --ro-bind /usr/bin/qbittorrent /usr/bin/qbittorrent \
    --symlink /usr/lib /lib \
    --symlink /usr/lib /lib64 \
    --symlink /usr/bin /bin \
    --ro-bind /usr/lib/ld-linux-x86-64.so.2 /usr/lib/ld-linux-x86-64.so.2 \
    "${command_binds[@]}" \
    "${url_opener_binds[@]}" \
    "${etc_binds[@]}" \
    "${session_bus_binds[@]}" \
    "${system_bus_binds[@]}" \
    "${home_binds[@]}" \
    "${display_binds[@]}" \
    --dev /dev \
    "${device_binds[@]}" \
    --tmpfs /dev/shm \
    --tmpfs /sys \
    "${gpu_binds[@]}" \
    --tmpfs /tmp \
    --proc /proc \
    --unshare-pid \
    --unshare-ipc \
    --unshare-uts \
    --unshare-cgroup \
    --hostname localhost \
    --cap-drop ALL \
    --new-session \
    --die-with-parent \
    -- /usr/bin/qbittorrent "$@"
