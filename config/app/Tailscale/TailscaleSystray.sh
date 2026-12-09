#!/bin/bash

set -euo pipefail

# Shared sandbox building blocks (config/app/lib/sandbox.sh in the repository).
# shellcheck source=config/app/lib/sandbox.sh
source /usr/local/lib/x86-64-setup/sandbox.sh

tray_home="/home/max/app/TailscaleSystray"
sandbox_home="/home/max"
tailscale_socket="/run/tailscale/tailscaled.sock"

if [ -z "${XDG_RUNTIME_DIR:-}" ]; then
    echo "Tailscale systray requires an active desktop session." >&2
    exit 1
fi


if [ ! -S "$tailscale_socket" ]; then
    echo "Tailscale systray requires $tailscale_socket." >&2
    exit 1
fi

mkdir -p "$tray_home" "$XDG_RUNTIME_DIR/tailscale-systray"

# Tailscale uses the desktop browser for login and admin links. Keep the
# display endpoint available, but do not expose the user's real home.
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

    xauthority="${XAUTHORITY:-/home/max/.Xauthority}"
    if [ -f "$xauthority" ]; then
        display_binds+=(
            --setenv XAUTHORITY "$xauthority"
            --ro-bind "$xauthority" "$xauthority"
        )
    fi
else
    echo "Tailscale systray requires a Wayland or X11 display." >&2
    exit 1
fi

# The notification icon is written to a temporary file and the path is sent
# over the session bus to the host notification daemon. Use an app-private
# directory in the user's runtime tree so that daemon can read the file while
# the rest of /tmp remains private to the sandbox.
tray_runtime_dir="$XDG_RUNTIME_DIR/tailscale-systray"

# Login and admin links open in the user's browser through the desktop
# portal (sandbox_url_opener_binds). Keep the helper surface explicit
# instead of exposing the host's complete /usr/bin. Clipboard utilities are
# optional, so bind them only when the host provides one.
sandbox_url_opener_binds
command_binds=()
for command in \
    basename bash dbus-send dirname env gio gdbus grep head \
    readlink realpath sed sh tail tr xdg-mime \
    wl-copy xclip xsel
do
    command_path="/usr/bin/$command"
    [ -x "$command_path" ] && command_binds+=(--ro-bind "$command_path" "$command_path")
done

etc_binds=()
for path in \
    /etc/ca-certificates /etc/fonts /etc/hosts /etc/ld.so.cache \
    /etc/locale.conf /etc/localtime /etc/machine-id /etc/nsswitch.conf \
    /etc/os-release /etc/passwd /etc/group /etc/protocols \
    /etc/resolv.conf /etc/services /etc/ssl /etc/tailscale /etc/xdg
do
    [ -e "$path" ] && etc_binds+=(--ro-bind "$path" "$path")
done

share_binds=()
for path in \
    /usr/share/applications /usr/share/dbus-1 /usr/share/fontconfig \
    /usr/share/fonts /usr/share/glib-2.0 /usr/share/gtk-3.0 \
    /usr/share/icons /usr/share/kf6 /usr/share/kservices6 \
    /usr/share/locale /usr/share/mime /usr/share/pixmaps \
    /usr/share/qt6 /usr/share/themes /usr/share/X11/xkb \
    /usr/share/zoneinfo
do
    [ -e "$path" ] && share_binds+=(--ro-bind "$path" "$path")
done

# Keep the system library tree available for the statically linked Tailscale
# binary and the dynamically linked KDE URL helper, while hiding unrelated
# application runtimes from the sandbox.
hide_binds=()
for path in \
    /usr/lib/NetworkManager /usr/lib/ModemManager /usr/lib/bluetooth \
    /usr/lib/clang /usr/lib/cmake /usr/lib/cups /usr/lib/dracut \
    /usr/lib/firewalld /usr/lib/freerdp /usr/lib/gcc /usr/lib/git-core \
    /usr/lib/jellyfin /usr/lib/jellyfin-ffmpeg /usr/lib/librewolf \
    /usr/lib/mozilla /usr/lib/node_modules /usr/lib/openvpn \
    /usr/lib/podman /usr/lib/pppd /usr/lib/ryujinx /usr/lib/samba \
    /usr/lib/steam /usr/lib/systemd /usr/lib/udev /usr/lib/wine
do
    [ -d "$path" ] && hide_binds+=(--tmpfs "$path")
done

home_binds=(
    --tmpfs /home
    --bind "$tray_home" "$sandbox_home"
)

# Filtered session bus (config/app/lib/sandbox.sh): the desktop services, which
# include the name of the tray icon (org.kde.StatusNotifierItem-2-1).
sandbox_session_bus "Tailscale systray" "${sandbox_bus_desktop_rules[@]}"

runtime_binds=(
    "${session_bus_binds[@]}"
    --bind "$tray_runtime_dir" "$tray_runtime_dir"
    --ro-bind /run/tailscale /run/tailscale
)

exec bwrap \
    --clearenv \
    --setenv PATH /usr/bin \
    --setenv HOME "$sandbox_home" \
    --setenv USER max \
    --setenv LOGNAME max \
    --setenv XDG_RUNTIME_DIR "$XDG_RUNTIME_DIR" \
    --setenv DBUS_SESSION_BUS_ADDRESS "unix:path=$XDG_RUNTIME_DIR/bus" \
    --setenv XDG_CONFIG_DIRS /etc/xdg \
    --setenv XDG_DATA_DIRS /usr/local/share:/usr/share \
    --setenv XDG_CURRENT_DESKTOP KDE \
    --setenv KDE_FULL_SESSION true \
    --setenv KDE_SESSION_VERSION 6 \
    --setenv QT_QPA_PLATFORMTHEME kde \
    --setenv TMPDIR "$tray_runtime_dir" \
    --setenv LC_ALL en_CA.UTF-8 \
    --ro-bind /usr/lib /usr/lib \
    "${hide_binds[@]}" \
    --symlink /usr/lib /lib \
    --symlink /usr/lib /lib64 \
    --dir /usr/bin \
    --symlink /usr/bin /bin \
    --symlink /usr/bin /usr/sbin \
    --symlink /usr/bin /sbin \
    --ro-bind /usr/bin/tailscale /usr/bin/tailscale \
    "${command_binds[@]}" \
    "${url_opener_binds[@]}" \
    "${etc_binds[@]}" \
    "${share_binds[@]}" \
    --dir /run \
    --symlink /run /var/run \
    --dir /run/user \
    --dir "$XDG_RUNTIME_DIR" \
    "${runtime_binds[@]}" \
    "${home_binds[@]}" \
    --tmpfs /tmp \
    "${display_binds[@]}" \
    --dev /dev \
    --tmpfs /dev/shm \
    --tmpfs /sys \
    --proc /proc \
    --unshare-pid \
    --unshare-ipc \
    --unshare-uts \
    --unshare-cgroup \
    --hostname localhost \
    --cap-drop ALL \
    --new-session \
    --die-with-parent \
    -- /usr/bin/tailscale systray "$@"
