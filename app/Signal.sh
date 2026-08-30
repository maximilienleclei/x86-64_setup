#!/bin/bash

set -euo pipefail

signal_home="/home/max/app/Signal"
sandbox_home="/home/max"
signal_config="$signal_home/.config/Signal/config.json"
native_signal_config="/home/max/.config/Signal/config.json"

if [ -z "${XDG_RUNTIME_DIR:-}" ]; then
    echo "Signal requires an active desktop session." >&2
    exit 1
fi

if [ ! -S "$XDG_RUNTIME_DIR/bus" ]; then
    echo "Signal requires the user's session D-Bus." >&2
    exit 1
fi

mkdir -p "$signal_home"

# Signal's first-run safe-storage bootstrap can produce a database key that
# SQLCipher cannot reopen from inside this restricted bubblewrap environment.
# Reuse only the encrypted key metadata from the native profile when it is
# available; the native database and attachments remain outside this profile.
if [ ! -e "$signal_config" ] && [ -f "$native_signal_config" ]; then
    mkdir -p "$(dirname "$signal_config")"
    install -m 600 "$native_signal_config" "$signal_config"
fi

# Prefer native Wayland on Plasma, but retain an X11 fallback for sessions
# where Wayland is unavailable or Signal is launched through XWayland.
display_binds=()
electron_display_args=()
if [ -n "${WAYLAND_DISPLAY:-}" ] && [ -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ]; then
    display_binds+=(
        --setenv WAYLAND_DISPLAY "$WAYLAND_DISPLAY"
        --ro-bind "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY"
    )
    electron_display_args+=(--ozone-platform=wayland --enable-features=UseOzonePlatform)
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
    echo "Signal requires a Wayland or X11 display." >&2
    exit 1
fi

# Electron loads the GPU stack dynamically. Expose only the DRM paths needed
# to enumerate the graphics device rather than the host's complete sysfs tree.
gpu_binds=()
[ -d /sys/dev ] && gpu_binds+=(--ro-bind /sys/dev /sys/dev)
[ -d /sys/class/drm ] && gpu_binds+=(--ro-bind /sys/class/drm /sys/class/drm)
[ -d /sys/bus/pci ] && gpu_binds+=(--ro-bind /sys/bus/pci /sys/bus/pci)
for card in /sys/class/drm/card[0-9]*; do
    [ -e "$card" ] || continue
    dev_path=$(readlink -f "$card/device")
    [ -d "$dev_path" ] && gpu_binds+=(--ro-bind "$dev_path" "$dev_path")
done

# Keep unrelated host libraries and application runtimes out of the package's
# read-only /usr/lib view.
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
    /usr/lib/systemd /usr/lib/udev /usr/lib/sddm /usr/lib/polkit-1 \
    /usr/lib/firewalld /usr/lib/NetworkManager /usr/lib/ModemManager \
    /usr/lib/bluetooth /usr/lib/pppd /usr/lib/cryptsetup \
    /usr/lib/ntfs-3g /usr/lib/e2fsprogs /usr/lib/ostree /usr/lib/libostree \
    /usr/lib/ssh /usr/lib/sudo /usr/lib/pcsc \
    /usr/lib/xorg /usr/lib/plasma-discover \
; do
    [ -d "$dir" ] && hide_binds+=(--tmpfs "$dir")
done

# Signal launches helpers through xdg-open and the session's D-Bus services.
command_binds=()
for command in \
    basename bash cut dbus-send dirname env gio gdbus grep head kde-open \
    readlink realpath sed tail tr xdg-mime xdg-open \
; do
    command_path="/usr/bin/$command"
    [ -x "$command_path" ] && command_binds+=(--ro-bind "$command_path" "$command_path")
done

share_binds=()
for dir in \
    /usr/share/applications /usr/share/fonts /usr/share/icons \
    /usr/share/pixmaps /usr/share/mime /usr/share/glib-2.0 \
    /usr/share/gtk-3.0 /usr/share/themes /usr/share/fontconfig \
    /usr/share/X11/xkb /usr/share/zoneinfo /usr/share/dbus-1 \
    /usr/share/kf6 /usr/share/kservices6 \
; do
    [ -e "$dir" ] && share_binds+=(--ro-bind "$dir" "$dir")
done

audio_binds=()
if [ -S "$XDG_RUNTIME_DIR/pipewire-0" ]; then
    audio_binds+=(
        --ro-bind "$XDG_RUNTIME_DIR/pipewire-0" "$XDG_RUNTIME_DIR/pipewire-0"
        --setenv PIPEWIRE_REMOTE pipewire-0
    )
fi
if [ -d "$XDG_RUNTIME_DIR/pulse" ]; then
    audio_binds+=(
        --ro-bind "$XDG_RUNTIME_DIR/pulse" "$XDG_RUNTIME_DIR/pulse"
        --setenv PULSE_SERVER "unix:$XDG_RUNTIME_DIR/pulse/native"
    )
fi

camera_binds=()
for camera in /dev/video*; do
    [ -e "$camera" ] || continue
    camera_binds+=(--dev-bind "$camera" "$camera")
done

system_bus_binds=()
if [ -S /run/dbus/system_bus_socket ]; then
    system_bus_binds+=(--ro-bind /run/dbus/system_bus_socket /run/dbus/system_bus_socket)
fi

home_binds=(--bind "$signal_home" "$sandbox_home")
if [ -d /home/max/Downloads ]; then
    home_binds+=(--bind /home/max/Downloads "$sandbox_home/Downloads")
fi

exec bwrap \
    --clearenv \
    --setenv PATH /usr/bin \
    --setenv HOME "$sandbox_home" \
    --setenv USER max \
    --setenv LOGNAME max \
    --setenv XDG_RUNTIME_DIR "$XDG_RUNTIME_DIR" \
    --setenv DBUS_SESSION_BUS_ADDRESS "unix:path=$XDG_RUNTIME_DIR/bus" \
    --setenv XDG_CURRENT_DESKTOP KDE \
    --setenv KDE_FULL_SESSION true \
    --setenv KDE_SESSION_VERSION 6 \
    --setenv LC_ALL en_US.UTF-8 \
    --setenv TZ UTC \
    --ro-bind /usr/lib /usr/lib \
    "${hide_binds[@]}" \
    --ro-bind /usr/lib/dri /usr/lib/dri \
    --ro-bind /usr/lib/gbm /usr/lib/gbm \
    --ro-bind /usr/lib/locale /usr/lib/locale \
    --ro-bind /usr/share/glvnd /usr/share/glvnd \
    --ro-bind /usr/share/libdrm /usr/share/libdrm \
    --ro-bind /usr/lib/ld-linux-x86-64.so.2 /usr/lib/ld-linux-x86-64.so.2 \
    --symlink /usr/lib /lib \
    --symlink /usr/lib /lib64 \
    --symlink /usr/bin /bin \
    --symlink /usr/bin/bash /usr/bin/sh \
    "${command_binds[@]}" \
    --ro-bind /usr/lib/signal-desktop /usr/lib/signal-desktop \
    "${share_binds[@]}" \
    --ro-bind /etc/ld.so.cache /etc/ld.so.cache \
    --ro-bind /etc/hosts /etc/hosts \
    --ro-bind /etc/nsswitch.conf /etc/nsswitch.conf \
    --ro-bind /etc/resolv.conf /etc/resolv.conf \
    --ro-bind /etc/ssl /etc/ssl \
    --ro-bind /etc/ca-certificates /etc/ca-certificates \
    --ro-bind /etc/fonts /etc/fonts \
    --ro-bind /etc/locale.conf /etc/locale.conf \
    --ro-bind /etc/localtime /etc/localtime \
    --ro-bind /etc/passwd /etc/passwd \
    --ro-bind /etc/group /etc/group \
    --ro-bind /etc/machine-id /etc/machine-id \
    "${home_binds[@]}" \
    "${display_binds[@]}" \
    "${audio_binds[@]}" \
    --tmpfs /tmp \
    --ro-bind "$XDG_RUNTIME_DIR/bus" "$XDG_RUNTIME_DIR/bus" \
    "${system_bus_binds[@]}" \
    --dev /dev \
    --dev-bind /dev/dri /dev/dri \
    "${camera_binds[@]}" \
    --tmpfs /dev/shm \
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
    -- "/usr/lib/signal-desktop/signal-desktop" \
    --no-sandbox \
    "${electron_display_args[@]}" \
    "$@"
