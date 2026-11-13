# shellcheck shell=bash
# Shared building blocks for the sandboxed app launchers in app/*.sh.
#
# Installed as /usr/local/lib/arch-setup/sandbox.sh and loaded by launchers
# with:   source /usr/local/lib/arch-setup/sandbox.sh
#
# Each function fills one bash array with bubblewrap arguments. A launcher
# gets a capability only if it calls the function AND passes the array to
# bwrap, so a launcher that never mentions audio has no audio access. The
# final `exec bwrap ...` list stays in each launcher: it is the complete,
# readable statement of what that app can see.
#
# Changing a function here changes every launcher that calls it. To give one
# app something extra, add it in that app's launcher, not here.
#
# Tests: tests/test_sandbox_library.py. After a change, check a launcher by
# hand with:  bash -n app/<Name>.sh

# sandbox_require_session "<App name>"
# Stop with a clear message unless a desktop session and its D-Bus exist.
sandbox_require_session() {
    local app_name="$1"
    if [ -z "${XDG_RUNTIME_DIR:-}" ]; then
        echo "$app_name requires an active desktop session." >&2
        exit 1
    fi

    if [ ! -S "$XDG_RUNTIME_DIR/bus" ]; then
        echo "$app_name requires the user's session D-Bus." >&2
        exit 1
    fi
}

# Sets gpu_binds: only the DRM sysfs paths needed to enumerate the graphics
# device, rather than the host's complete sysfs tree.
sandbox_gpu_binds() {
    local card dev_path
    gpu_binds=()
    [ -d /sys/dev ] && gpu_binds+=(--ro-bind /sys/dev /sys/dev)
    [ -d /sys/class/drm ] && gpu_binds+=(--ro-bind /sys/class/drm /sys/class/drm)
    [ -d /sys/bus/pci ] && gpu_binds+=(--ro-bind /sys/bus/pci /sys/bus/pci)
    for card in /sys/class/drm/card[0-9]*; do
        [ -e "$card" ] || continue
        dev_path=$(readlink -f "$card/device")
        [ -d "$dev_path" ] && gpu_binds+=(--ro-bind "$dev_path" "$dev_path")
    done
    return 0
}

# Sets hide_binds: empty directories mounted over unrelated host runtimes so
# they are not visible through the read-only /usr/lib view.
sandbox_hide_binds() {
    local dir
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
    return 0
}

# sandbox_command_binds <command>...
# Sets command_binds: the listed /usr/bin commands that exist, read-only.
# The launcher sets PATH to /usr/bin and exposes nothing else from it.
sandbox_command_binds() {
    command_binds=()
    local command command_path
    for command in "$@"; do
        command_path="/usr/bin/$command"
        [ -x "$command_path" ] && command_binds+=(--ro-bind "$command_path" "$command_path")
    done
    return 0
}

# sandbox_share_binds <path>...
# Sets share_binds: the listed paths that exist, read-only.
sandbox_share_binds() {
    share_binds=()
    local dir
    for dir in "$@"; do
        [ -e "$dir" ] && share_binds+=(--ro-bind "$dir" "$dir")
    done
    return 0
}

# Sets audio_binds: the PipeWire and PulseAudio sockets, when present.
sandbox_audio_binds() {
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
}

# Sets camera_binds: every /dev/video* device.
sandbox_camera_binds() {
    local camera
    camera_binds=()
    for camera in /dev/video*; do
        [ -e "$camera" ] || continue
        camera_binds+=(--dev-bind "$camera" "$camera")
    done
    return 0
}

# Sets system_bus_binds: the system D-Bus socket, when present.
sandbox_system_bus_binds() {
    system_bus_binds=()
    if [ -S /run/dbus/system_bus_socket ]; then
        system_bus_binds+=(--ro-bind /run/dbus/system_bus_socket /run/dbus/system_bus_socket)
    fi
}
