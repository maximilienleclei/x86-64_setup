#!/bin/bash

set -euo pipefail

apollo_home="/home/max/app/Apollo"
apollo_config="$apollo_home/.config/sunshine"
steam_home="/home/max/app/Steam"
sandbox_home="/home/max"

if [ -z "${XDG_RUNTIME_DIR:-}" ]; then
    echo "Apollo requires an active desktop session." >&2
    exit 1
fi

if [ ! -S "$XDG_RUNTIME_DIR/bus" ]; then
    echo "Apollo requires the user's session D-Bus." >&2
    exit 1
fi

mkdir -p "$apollo_config" "$steam_home"

apollo_binary="$(readlink -f /usr/bin/apollo 2>/dev/null || true)"
if [ -z "$apollo_binary" ] || [ ! -x "$apollo_binary" ]; then
    echo "Apollo executable is not installed at /usr/bin/apollo." >&2
    exit 1
fi

display_binds=()
capture_args=()
wayland_socket=""
if [ -n "${WAYLAND_DISPLAY:-}" ] && [ -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ]; then
    wayland_socket="$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY"
fi
if [ -n "${DISPLAY:-}" ]; then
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
    # An unprivileged bubblewrap user namespace cannot provide the host-level
    # CAP_SYS_ADMIN required by KMS capture. Xwayland remains available on
    # this desktop, so use the working X11 capture path when both protocols
    # are present; explicit command-line options can still override this.
    if [ -n "$wayland_socket" ]; then
        capture_args+=(capture=x11)
    fi
elif [ -n "$wayland_socket" ]; then
    display_binds+=(
        --setenv WAYLAND_DISPLAY "$WAYLAND_DISPLAY"
        --ro-bind "$wayland_socket" "$wayland_socket"
    )
fi
if [ ${#display_binds[@]} -eq 0 ]; then
    echo "Apollo requires a Wayland or X11 display." >&2
    exit 1
fi

# Apollo's KMS/VAAPI paths need the graphics metadata as well as the DRM
# device nodes. Keep sysfs read-only and expose only the device tree needed to
# resolve DRM cards and their PCI devices.
gpu_binds=()
for path in /sys/dev /sys/class/drm /sys/bus/pci /sys/devices; do
    [ -e "$path" ] && gpu_binds+=(--ro-bind "$path" "$path")
done

device_binds=()
for path in /dev/dri /dev/uinput /dev/uhid; do
    [ -e "$path" ] && device_binds+=(--dev-bind "$path" "$path")
done

# Apollo launches the configured games and desktop helpers itself. Expose the
# normal system command surface read-only, but replace its default `steam`
# command with this setup's own sandboxed Steam launcher. Its tray's "Open
# Apollo" action calls xdg-open, so route that call through the desktop portal;
# the host session can then resolve the user's custom Brave desktop entry.
command_binds=(
    --ro-bind /usr/local/bin/arch-setup-steam /usr/local/bin/arch-setup-steam
    --ro-bind /usr/local/bin/arch-setup-steam /usr/bin/steam
    --ro-bind /usr/local/bin/arch-setup-open-url /usr/bin/xdg-open
)

etc_binds=()
for path in \
    /etc/ca-certificates /etc/fonts /etc/hosts /etc/ld.so.cache \
    /etc/locale.conf /etc/localtime /etc/machine-id /etc/nsswitch.conf \
    /etc/protocols /etc/resolv.conf /etc/services /etc/ssl /etc/xdg
do
    [ -e "$path" ] && etc_binds+=(--ro-bind "$path" "$path")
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

system_bus_binds=()
if [ -S /run/dbus/system_bus_socket ]; then
    system_bus_binds+=(--ro-bind /run/dbus/system_bus_socket /run/dbus/system_bus_socket)
fi

# Keep Apollo state in its persistent application home. Steam's existing
# wrapper expects its own app home and storage paths to remain at these names,
# so bind only those writable trees into the otherwise empty HOME.
home_binds=(
    --tmpfs "$sandbox_home"
    --dir "$sandbox_home/.cache"
    --dir "$sandbox_home/.config"
    --dir "$sandbox_home/app"
    --dir "$sandbox_home/app/Steam"
    --dir "$sandbox_home/mnt"
    --bind "$apollo_config" "$sandbox_home/.config/sunshine"
    --bind "$steam_home" "$sandbox_home/app/Steam"
)

storage_binds=()
storage_root="/home/max/mnt"
for library in "$storage_root"/*/play/steam; do
    [ -d "$library" ] || continue
    volume_root="${library%/play/steam}"
    storage_binds+=(
        --dir "$volume_root"
        --dir "$library"
        --bind "$library" "$library"
    )
done

proton_prefixes="/home/max/app/proton_prefixes"
if [ -d "$proton_prefixes" ]; then
    home_binds+=(--bind "$proton_prefixes" "$proton_prefixes")
fi

runtime_binds=(
    --dir /run/user
    --dir "$XDG_RUNTIME_DIR"
    --ro-bind "$XDG_RUNTIME_DIR/bus" "$XDG_RUNTIME_DIR/bus"
)

# Keep the host IPC namespace. Apollo's X11 MIT-SHM capture exchanges SysV
# shared-memory IDs with the host X server; separating IPC namespaces makes
# every image request fail and Apollo's capture reinitialization path can
# segfault.
exec /usr/bin/bwrap \
    --clearenv \
    --setenv PATH /usr/bin:/usr/local/bin \
    --setenv HOME "$sandbox_home" \
    --setenv USER max \
    --setenv LOGNAME max \
    --setenv XDG_RUNTIME_DIR "$XDG_RUNTIME_DIR" \
    --setenv DBUS_SESSION_BUS_ADDRESS "unix:path=$XDG_RUNTIME_DIR/bus" \
    --setenv XDG_CURRENT_DESKTOP KDE \
    --setenv KDE_FULL_SESSION true \
    --setenv KDE_SESSION_VERSION 6 \
    --setenv LC_ALL en_CA.UTF-8 \
    --setenv TZ UTC \
    "${display_binds[@]}" \
    --ro-bind /usr/bin /usr/bin \
    --ro-bind /usr/lib /usr/lib \
    --ro-bind /usr/share /usr/share \
    "${command_binds[@]}" \
    --symlink /usr/lib /lib \
    --symlink /usr/lib /lib64 \
    --symlink /usr/bin /bin \
    --ro-bind /usr/lib/ld-linux-x86-64.so.2 /usr/lib/ld-linux-x86-64.so.2 \
    --ro-bind /usr/share/fonts /usr/share/fonts \
    --ro-bind /usr/share/glvnd /usr/share/glvnd \
    --ro-bind /usr/share/libdrm /usr/share/libdrm \
    "${etc_binds[@]}" \
    "${runtime_binds[@]}" \
    "${audio_binds[@]}" \
    "${system_bus_binds[@]}" \
    "${home_binds[@]}" \
    "${storage_binds[@]}" \
    --dev /dev \
    "${device_binds[@]}" \
    --tmpfs /dev/shm \
    --tmpfs /sys \
    "${gpu_binds[@]}" \
    --proc /proc \
    --unshare-pid \
    --unshare-uts \
    --unshare-cgroup \
    --hostname localhost \
    --cap-drop ALL \
    --cap-add CAP_SYS_ADMIN \
    --new-session \
    --die-with-parent \
    -- /usr/bin/apollo "${capture_args[@]}" "$@"
