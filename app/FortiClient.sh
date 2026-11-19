#!/bin/bash

set -euo pipefail

if [ -z "${DISPLAY:-}" ]; then
    echo "FortiClient requires an X11 display (XWayland is sufficient)." >&2
    exit 1
fi

if [ -z "${XDG_RUNTIME_DIR:-}" ]; then
    echo "FortiClient requires an active desktop session." >&2
    exit 1
fi

forticlient_home="/home/max/app/FortiClientVPN"
legacy_app_home="/home/max/app/FortiClient"
mkdir -p "$forticlient_home"

# The tray supervisor uses this marker to distinguish an intentional Quit
# from an unexpected FortiTray exit.  It lives at the root of the sandboxed
# home, which maps to this directory through the /home/max bind below.
shutdown_marker="$forticlient_home/.forticlient-shutdown-requested"
rm -f "$shutdown_marker"

# Keep state from the original app directory if this wrapper has already
# been launched before the directory was renamed to FortiClientVPN.
if [ -d "$legacy_app_home" ] && [ -z "$(find "$forticlient_home" -mindepth 1 -print -quit 2>/dev/null)" ]; then
    cp -a "$legacy_app_home/." "$forticlient_home/"
fi

mkdir -p "$forticlient_home/.config/FortiClient"

# Preserve state created by the old unsandboxed launcher on the first
# sandboxed launch.  FortiClient keeps its profiles, SAML cookies, and
# Chromium state below ~/.config/FortiClient.
legacy_config="/home/max/.config/FortiClient"
sandbox_config="$forticlient_home/.config/FortiClient"
if [ -d "$legacy_config" ] && [ -z "$(find "$sandbox_config" -mindepth 1 -print -quit 2>/dev/null)" ]; then
    cp -a "$legacy_config/." "$sandbox_config/"
fi

# FortiClient's GUI and its GTK2 tray are X11 applications.  Plasma on
# Wayland supplies XWayland, so pass through only the X11 socket and cookie.
x11_binds=(
    --setenv DISPLAY "$DISPLAY"
)
if [ -d /tmp/.X11-unix ]; then
    x11_binds+=(--ro-bind /tmp/.X11-unix /tmp/.X11-unix)
fi

xauthority="${XAUTHORITY:-}"
if [ -z "$xauthority" ] && command -v xauth >/dev/null 2>&1; then
    xauthority=$(xauth info 2>/dev/null | awk 'NR == 1 { print $3 }')
fi
if [ -n "$xauthority" ] && [ -f "$xauthority" ]; then
    x11_binds+=(--setenv XAUTHORITY "$xauthority" --ro-bind "$xauthority" "$xauthority")
fi

# Electron uses the GPU for the main window; expose only the DRM paths needed
# to enumerate it rather than the entire host sysfs tree.
gpu_binds=()
[ -d /sys/dev ] && gpu_binds+=(--ro-bind /sys/dev /sys/dev)
[ -d /sys/class/drm ] && gpu_binds+=(--ro-bind /sys/class/drm /sys/class/drm)
[ -d /sys/bus/pci ] && gpu_binds+=(--ro-bind /sys/bus/pci /sys/bus/pci)
for card in /sys/class/drm/card[0-9]*; do
    [ -e "$card" ] || continue
    dev_path=$(readlink -f "$card/device")
    [ -d "$dev_path" ] && gpu_binds+=(--ro-bind "$dev_path" "$dev_path")
done

# Keep the application from seeing unrelated host libraries while retaining
# the GTK, polkit, and system libraries FortiClient may load.
hide_binds=()
for dir in \
    /usr/lib/ryujinx /usr/lib/pcsx2 /usr/lib/wine /usr/lib/steam \
    /usr/lib/jellyfin /usr/lib/jellyfin-ffmpeg \
    /usr/lib/librewolf /usr/lib/mozilla \
    /usr/lib/emacs /usr/lib/git-core /usr/lib/node_modules \
    /usr/lib/podman /usr/lib/samba /usr/lib/cups \
    /usr/lib/freerdp /usr/lib/openvpn /usr/lib/criu /usr/lib/compel \
    /usr/lib/clang /usr/lib/gcc /usr/lib/cmake /usr/lib/ldscripts \
    /usr/lib/perl5 /usr/lib/lua /usr/lib/guile /usr/lib/tcl8.6 \
    /usr/lib/dracut /usr/lib/initcpio /usr/lib/firmware /usr/lib/modules \
    /usr/lib/udev /usr/lib/sddm \
    /usr/lib/firewalld /usr/lib/NetworkManager /usr/lib/ModemManager \
    /usr/lib/bluetooth /usr/lib/pppd /usr/lib/cryptsetup \
    /usr/lib/ntfs-3g /usr/lib/e2fsprogs /usr/lib/ostree /usr/lib/libostree \
    /usr/lib/ssh /usr/lib/sudo /usr/lib/pcsc \
    /usr/lib/xorg /usr/lib/plasma-discover \
; do
    [ -d "$dir" ] && hide_binds+=(--tmpfs "$dir")
done

# GTK and Electron load several resources at runtime rather than through
# ELF dependencies.  Bind only the shared resource trees they use.
share_binds=()
for dir in \
    /usr/share/fonts /usr/share/icons /usr/share/pixmaps /usr/share/mime \
    /usr/share/glib-2.0 /usr/share/gtk-2.0 /usr/share/gtk-3.0 \
    /usr/share/themes /usr/share/fontconfig /usr/share/X11/xkb \
    /usr/share/zoneinfo /usr/share/polkit-1 /usr/share/dbus-1 \
; do
    [ -e "$dir" ] && share_binds+=(--ro-bind "$dir" "$dir")
done

# FortiClient invokes these host tools for its tray actions, certificate
# setup, and optional external protocol handlers.  Keep the command surface
# explicit instead of exposing the host's entire /usr/bin.  systemd-run is
# used by the pkexec bridge because bubblewrap disables setuid escalation.
command_binds=()
for command in \
    bash busctl certutil gio gdbus killall modutil sleep systemctl systemd-run xdg-open \
; do
    command_path="/usr/bin/$command"
    [ -x "$command_path" ] && command_binds+=(--ro-bind "$command_path" "$command_path")
done

pkexec_bridge="/usr/local/bin/x86-64-setup-forticlient-pkexec"
if [ -x "$pkexec_bridge" ]; then
    command_binds+=(--ro-bind "$pkexec_bridge" /usr/bin/pkexec)
elif [ -x /usr/bin/pkexec ]; then
    # Keep the wrapper usable during upgrades before the setup step has
    # installed the bridge.  The unbridged copy cannot elevate in the sandbox,
    # but it is preferable to hiding the vendor command entirely.
    command_binds+=(--ro-bind /usr/bin/pkexec /usr/bin/pkexec)
fi

# Runtime sockets are owned by the root FortiClient scheduler.  The GUI and
# tray need to connect to them, but should not be able to replace the files.
forticlient_runtime_binds=()
for path in /run/forticlient /run/fctc.s /var/lib/forticlient /var/log/forticlient /etc/forticlient; do
    if [ -d "$path" ]; then
        forticlient_runtime_binds+=(--ro-bind "$path" "$path")
    elif [ -e "$path" ]; then
        forticlient_runtime_binds+=(--ro-bind "$path" "$path")
    fi
done

# The scheduler may use NetworkManager's local runtime directory while
# applying DNS and route changes.  Keep the socket tree available when it is
# present on the host.
if [ -d /run/NetworkManager ]; then
    forticlient_runtime_binds+=(--bind /run/NetworkManager /run/NetworkManager)
fi

forticlient_tmp_binds=()
if [ -d /tmp/.forticlient ]; then
    forticlient_tmp_binds+=(--bind /tmp/.forticlient /tmp/.forticlient)
fi

runtime_binds=(
    --ro-bind "$XDG_RUNTIME_DIR/bus" "$XDG_RUNTIME_DIR/bus"
    --ro-bind /run/dbus/system_bus_socket /run/dbus/system_bus_socket
)
if [ -e "$XDG_RUNTIME_DIR/pipewire-0" ]; then
    runtime_binds+=(--ro-bind "$XDG_RUNTIME_DIR/pipewire-0" "$XDG_RUNTIME_DIR/pipewire-0")
fi

device_binds=(--dev /dev)
[ -d /dev/dri ] && device_binds+=(--dev-bind /dev/dri /dev/dri)
[ -e /dev/net/tun ] && device_binds+=(--dev-bind /dev/net/tun /dev/net/tun)

sandbox_args=(
    --clearenv
    --setenv PATH /usr/bin
    --setenv HOME /home/max
    --setenv USER max
    --setenv LOGNAME max
    --setenv XDG_RUNTIME_DIR "$XDG_RUNTIME_DIR"
    --setenv DBUS_SESSION_BUS_ADDRESS "unix:path=$XDG_RUNTIME_DIR/bus"
    --setenv LC_ALL en_US.UTF-8
    --setenv GDK_BACKEND x11
    --setenv ELECTRON_OZONE_PLATFORM_HINT x11
    "${x11_binds[@]}"
    --ro-bind /usr/lib /usr/lib
    "${hide_binds[@]}"
    --symlink /usr/lib /lib
    --symlink /usr/lib /lib64
    --symlink /usr/bin /bin
    --symlink /usr/bin/bash /usr/bin/sh
    "${command_binds[@]}"
    --ro-bind /opt/forticlient /opt/forticlient
    "${share_binds[@]}"
    --ro-bind /etc/ld.so.cache /etc/ld.so.cache
    --ro-bind /etc/hosts /etc/hosts
    --ro-bind /etc/nsswitch.conf /etc/nsswitch.conf
    --ro-bind /etc/resolv.conf /etc/resolv.conf
    --ro-bind /etc/ssl /etc/ssl
    --ro-bind /etc/ca-certificates /etc/ca-certificates
    --ro-bind /etc/passwd /etc/passwd
    --ro-bind /etc/group /etc/group
    --ro-bind /etc/machine-id /etc/machine-id
    --bind "$forticlient_home" /home/max
    --tmpfs /tmp
    "${forticlient_tmp_binds[@]}"
    "${runtime_binds[@]}"
    --symlink /run /var/run
    "${forticlient_runtime_binds[@]}"
    "${device_binds[@]}"
    --tmpfs /dev/shm
    --tmpfs /sys
    "${gpu_binds[@]}"
    --ro-bind /sys/class/net /sys/class/net
    --proc /proc
    --unshare-pid
    --unshare-ipc
    --unshare-uts
    --unshare-cgroup
    --hostname localhost
    --cap-drop ALL
)

# The tray is a separate long-lived process.  Run it in the same restricted
# environment, but without --die-with-parent so closing the GUI leaves the
# tray available for status and disconnect actions.
if ! pgrep -u "$(id -u)" -x fortitray >/dev/null 2>&1; then
    setsid bwrap \
        "${sandbox_args[@]}" \
        -- \
        /usr/bin/bash \
        -c \
        'ulimit -c 0
while [[ "$(/usr/bin/busctl --system --no-pager get-property org.freedesktop.systemd1 /org/freedesktop/systemd1/unit/forticlient_2eservice org.freedesktop.systemd1.Unit ActiveState 2>/dev/null)" != '\''s "active"'\'' ]]; do
    /usr/bin/sleep 1
done
/usr/bin/sleep 1
while :; do
    if [ -e /home/max/.forticlient-shutdown-requested ]; then
        exit 0
    fi
    /opt/forticlient/fortitray
    if [ -e /home/max/.forticlient-shutdown-requested ]; then
        exit 0
    fi
    /usr/bin/sleep 1
done' \
        >/dev/null 2>&1 &
fi

exec bwrap \
    "${sandbox_args[@]}" \
    --die-with-parent \
    -- /opt/forticlient/gui/FortiClient "$@"
