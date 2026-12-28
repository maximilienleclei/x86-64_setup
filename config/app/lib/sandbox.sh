# shellcheck shell=bash
# The arrays set here are read by the launchers that source this file.
# shellcheck disable=SC2034
# Shared building blocks for the sandboxed app launchers in app/*.sh.
#
# Installed as /usr/local/lib/x86-64-setup/sandbox.sh and loaded by launchers
# with:   source /usr/local/lib/x86-64-setup/sandbox.sh
#
# Each function fills one bash array with bubblewrap arguments. A launcher
# gets a capability only if it calls the function AND passes the array to
# bwrap, so a launcher that never mentions audio has no audio access. The
# final `exec bwrap ...` list stays in each launcher: read top to bottom, it
# is the statement of what that app can see.
#
# Changing a function here changes every launcher that calls it. To give one
# app something extra, add it in that app's launcher, not here.
#
# Tests: test/test_sandbox_library.py. After a change, check a launcher by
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

# sandbox_wait_for_proton_drive
# For an app started with the session: wait for Proton Drive to be ready, as
# long as it is getting ready (it applies this machine's selection first, which
# can take minutes after a reboot), and 90 s for it to start doing so.
sandbox_wait_for_proton_drive() {
    local state second=0
    while :; do
        state=$(systemctl --user is-active x86-64-setup-proton-drive-ready.service || true)
        case "$state" in
            active) return 0 ;;
            activating | reloading) ;;
            *) ((second < 90)) || return 0 ;;
        esac
        sleep 1
        second=$((second + 1))
    done
}

# sandbox_require_proton_drive "<App name>"
# Stop unless Proton Drive is ready (signed in, set up on this machine, its
# folder there): before, the app's synced folder may not be there yet, and
# what it saved would meet the folder's first download.
sandbox_require_proton_drive() {
    if ! systemctl --user --quiet is-active x86-64-setup-proton-drive-ready.service; then
        echo "$1 needs Proton Drive, which is not ready yet (sign in, or see: proton_drive status)." >&2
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

# Sets nvidia_binds: what makes a game render on the NVIDIA GPU (legion's), as
# prime-run would: its own device files, beside /dev/dri (without them, the game
# silently runs on the integrated GPU), and the variables that choose it (Vulkan
# lists the NVIDIA GPU first, OpenGL takes NVIDIA's library). Empty on a machine
# without one. Goes after --dev /dev and --clearenv.
sandbox_nvidia_binds() {
    local device
    nvidia_binds=()
    [ -e /dev/nvidia0 ] || return 0
    for device in /dev/nvidia*; do
        nvidia_binds+=(--dev-bind "$device" "$device")
    done
    nvidia_binds+=(
        --setenv __NV_PRIME_RENDER_OFFLOAD 1
        --setenv __VK_LAYER_NV_optimus NVIDIA_only
        --setenv __GLX_VENDOR_LIBRARY_NAME nvidia
    )
}

# Sets input_binds: the input devices (/dev/input), the controllers numbered in the players' order. A game reads
# controllers through SDL (the emulators, and Wine's driver under Proton), which, scanning /dev/input itself, takes
# them in the order of their numbers: with two controllers or more in X86_64_SETUP_CONTROLLERS (their devices, P1's
# first: the Digital Play Interface's play/controller_order.py), the sandbox gets its own /dev/input, those first
# (event0, event1, ...), every other device after them, and SDL is told to scan it itself. Fewer: the real one,
# where a controller turned on during the game appears (the renumbered one shows only those there at the start).
# The Joy-Cons paired into one controller (config/system/controllers/joycon_pairs.py, its list in
# SANDBOX_JOYCON_PAIRS) are hidden: the game sees their pair's controller, not them (in the real /dev/input, /dev/null
# stands in for them). Goes after --dev /dev.
SANDBOX_JOYCON_PAIRS=${SANDBOX_JOYCON_PAIRS:-/run/x86-64-setup/joycon-pairs}  # (Tests give their own)
sandbox_input_binds() {
    local wanted=() device n=0 listed hidden=() _combined left right js
    input_binds=()
    [ -d /dev/input ] || return 0
    if [ -r "$SANDBOX_JOYCON_PAIRS" ]; then
        while read -r _combined left right; do
            for device in "$left" "$right"; do
                [ -c "$device" ] || continue
                hidden+=("$device")
                for js in /sys/class/input/"${device##*/}"/device/js*; do
                    [ -e "$js" ] && hidden+=("/dev/input/${js##*/}")
                done
            done
        done <"$SANDBOX_JOYCON_PAIRS"
    fi
    local unseen=" ${hidden[*]} "
    IFS=: read -r -a wanted <<<"${X86_64_SETUP_CONTROLLERS:-}"
    local ordered=()
    for device in "${wanted[@]}"; do
        [[ "$device" == /dev/input/event* && -c "$device" ]] && ordered+=("$device")
    done
    if [ "${#ordered[@]}" -lt 2 ]; then
        input_binds=(--dev-bind /dev/input /dev/input)
        for device in "${hidden[@]}"; do
            input_binds+=(--dev-bind /dev/null "$device")
        done
        return 0
    fi
    input_binds=(--tmpfs /dev/input --setenv SDL_JOYSTICK_DISABLE_UDEV 1)
    for device in "${ordered[@]}"; do
        input_binds+=(--dev-bind "$device" "/dev/input/event$n")
        n=$((n + 1))
    done
    for device in /dev/input/event*; do
        listed=" ${ordered[*]} "
        [[ "$listed" == *" $device "* || "$unseen" == *" $device "* ]] && continue
        input_binds+=(--dev-bind "$device" "/dev/input/event$n")
        n=$((n + 1))
    done
    for device in /dev/input/js* /dev/input/mouse* /dev/input/mice; do
        [[ "$unseen" == *" $device "* ]] && continue
        [ -c "$device" ] && input_binds+=(--dev-bind "$device" "$device")
    done
    return 0
}

# Sets input_binds for a Windows game whose controllers are the players' pads (config/app/Proton/player_pads.py;
# their event devices as arguments): its own /dev/input, every device at its own name
# (Wine finds them through udev, which names them so), but the controllers: only the pads are, no other device udev
# takes for a joystick (ID_INPUT_JOYSTICK; its database in SANDBOX_UDEV_DATA). Goes after --dev /dev.
SANDBOX_UDEV_DATA=${SANDBOX_UDEV_DATA:-/run/udev/data}  # (Tests give their own)
sandbox_pad_binds() {
    local device number pads=" $* "
    input_binds=()
    [ -d /dev/input ] || return 0
    input_binds=(--tmpfs /dev/input)
    for device in /dev/input/event* /dev/input/mouse* /dev/input/mice; do
        [ -c "$device" ] || continue
        if [[ "$pads" != *" $device "* && "$device" == /dev/input/event* ]]; then
            number=$(cat "/sys/class/input/${device##*/}/dev" 2>/dev/null) || number=""
            grep -qs '^E:ID_INPUT_JOYSTICK=1$' "$SANDBOX_UDEV_DATA/c$number" && continue
        fi
        input_binds+=(--dev-bind "$device" "$device")
    done
    return 0
}

# Sets hide_binds: empty directories mounted over unrelated host runtimes so
# they are not visible through the read-only /usr/lib view.
sandbox_hide_binds() {
    local dir
    hide_binds=()
    for dir in \
        /usr/lib/pcsx2 /usr/lib/wine /usr/lib/steam \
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

# --- The parts every launcher repeats ----------------------------------------
#
# The four functions below hold the blocks that were identical in every
# launcher using this library. A launcher's `exec bwrap` list is then: these
# arrays, plus the lines that are specific to that app.

# Sets environment_args: an empty environment with the user's identity, the
# session's runtime directory and bus address, and a KDE desktop. The sandbox
# reports UTC and en_US so the app learns nothing about the host's locale.
# App-specific variables are added by the launcher after this array.
sandbox_environment_args() {
    environment_args=(
        --clearenv
        --setenv PATH /usr/bin
        --setenv HOME /home/max
        --setenv USER max
        --setenv LOGNAME max
        --setenv XDG_RUNTIME_DIR "$XDG_RUNTIME_DIR"
        --setenv DBUS_SESSION_BUS_ADDRESS "unix:path=$XDG_RUNTIME_DIR/bus"
        --setenv XDG_CURRENT_DESKTOP KDE
        --setenv KDE_FULL_SESSION true
        --setenv KDE_SESSION_VERSION 6
        --setenv LC_ALL en_US.UTF-8
        --setenv TZ UTC
    )
}

# sandbox_usr_binds <command>...
# Sets usr_binds: /usr/lib read-only without the unrelated runtimes
# (sandbox_hide_binds), the graphics drivers' data, the usual /lib, /lib64
# and /bin symlinks, and from /usr/bin only the listed commands
# (sandbox_command_binds) with bash as sh.
sandbox_usr_binds() {
    sandbox_hide_binds
    sandbox_command_binds "$@"
    usr_binds=(
        --ro-bind /usr/lib /usr/lib
        "${hide_binds[@]}"
        --ro-bind /usr/lib/dri /usr/lib/dri
        --ro-bind /usr/lib/gbm /usr/lib/gbm
        --ro-bind /usr/lib/locale /usr/lib/locale
        --ro-bind /usr/share/glvnd /usr/share/glvnd
        --ro-bind /usr/share/libdrm /usr/share/libdrm
        --ro-bind /usr/lib/ld-linux-x86-64.so.2 /usr/lib/ld-linux-x86-64.so.2
        --symlink /usr/lib /lib
        --symlink /usr/lib /lib64
        --symlink /usr/bin /bin
        --symlink /usr/bin/bash /usr/bin/sh
        "${command_binds[@]}"
    )
}

# Sets etc_binds: the few /etc files needed for name resolution, TLS, fonts,
# locale and user names. /etc/machine-id is not included; a launcher whose
# app needs it adds that line itself.
sandbox_etc_binds() {
    etc_binds=(
        --ro-bind /etc/ld.so.cache /etc/ld.so.cache
        --ro-bind /etc/hosts /etc/hosts
        --ro-bind /etc/nsswitch.conf /etc/nsswitch.conf
        --ro-bind /etc/resolv.conf /etc/resolv.conf
        --ro-bind /etc/ssl /etc/ssl
        --ro-bind /etc/ca-certificates /etc/ca-certificates
        --ro-bind /etc/fonts /etc/fonts
        --ro-bind /etc/locale.conf /etc/locale.conf
        --ro-bind /etc/localtime /etc/localtime
        --ro-bind /etc/passwd /etc/passwd
        --ro-bind /etc/group /etc/group
    )
}

# Sets namespace_args: private PID, IPC, UTS and cgroup namespaces, no
# capabilities, no access to the launching terminal, and the sandbox ends
# when the launcher's parent does.
sandbox_namespace_args() {
    namespace_args=(
        --unshare-pid
        --unshare-ipc
        --unshare-uts
        --unshare-cgroup
        --hostname localhost
        --cap-drop ALL
        --new-session
        --die-with-parent
    )
}

# --- Session D-Bus -----------------------------------------------------------
#
# A sandboxed app never gets the real session bus socket. On the real bus any
# client can ask systemd (org.freedesktop.systemd1) to start a transient unit,
# or ask KWin or Plasma to run a script: both run code outside the sandbox.
# Instead the launcher starts xdg-dbus-proxy and binds the proxy's socket at
# $XDG_RUNTIME_DIR/bus. The proxy forwards only what its rules allow; every
# other name looks as if it did not exist. Calls *to* the app (the panel
# asking a tray icon for its menu, for example) and the replies always pass.
#
# Rules (xdg-dbus-proxy(1)):
#
#   --talk=NAME          everything the process that owns NAME offers
#   --own=NAME           own NAME on the bus ("NAME.*" also covers sub-names)
#   --see=NAME --call=NAME=*@/PATH --broadcast=NAME=*@/PATH
#                        only the object at /PATH of that process
#
# IMPORTANT: --talk is per *process*, not per name. KWin owns
# org.freedesktop.ScreenSaver, kded6 owns org.kde.StatusNotifierWatcher and
# plasmashell owns org.freedesktop.Notifications; --talk on any of those names
# would also allow KWin scripting, kded's modules and Plasma's script console.
# Use --talk only for a name whose owner does nothing else (the portal, the
# wallet, an app's own daemon); use sandbox_bus_object_rules for the rest.
# Never grant org.freedesktop.systemd1, org.kde.KWin, org.kde.plasmashell,
# org.kde.krunner, org.kde.klauncher*, org.kde.kded6 or org.freedesktop.Flatpak.
#
# To see what an app is being refused, start it from a terminal with
#   X86_64_SETUP_BUS_LOG=/tmp/bus.log <launcher command>
# and search that file for "HIDDEN" and "Filtering"
# (doc/RECIPES.md, "Give a sandboxed app access to a D-Bus service").

# sandbox_bus_object_rules <name> <object path>...
# Prints the proxy rules that allow calls to, and signals from, only the
# listed objects of the process that owns <name>.
sandbox_bus_object_rules() {
    local name="$1" path
    shift
    printf '%s\n' "--see=$name"
    for path in "$@"; do
        printf '%s\n' "--call=$name=*@$path" "--broadcast=$name=*@$path"
    done
}

# Desktop services that are safe for any graphical app.
sandbox_bus_desktop_rules=(
    # Portals: open a link or file with the user's default application, file
    # dialogs, screen sharing with the user's consent. Dedicated processes.
    --talk=org.freedesktop.portal.Desktop
    --talk=org.freedesktop.portal.Documents
    # Accessibility bus lookup. Dedicated process.
    --talk=org.a11y.Bus
    # Names an app may own: media-key (MPRIS) integration and tray icons.
    # Tray names end in "-<process id>-<number>" and cannot be matched with a
    # pattern; the app's main process is always process 2 of its sandbox.
    # The names are shared by the whole session, so only the first app to
    # start gets them: config/app/Discord/Discord.sh shows how a launcher avoids that.
    '--own=org.mpris.MediaPlayer2.*'
    '--own=org.chromium.*'
    --own=org.freedesktop.StatusNotifierItem-2-1
    --own=org.freedesktop.StatusNotifierItem-2-2
    --own=org.kde.StatusNotifierItem-2-1
    --own=org.kde.StatusNotifierItem-2-2
)
mapfile -t -O "${#sandbox_bus_desktop_rules[@]}" sandbox_bus_desktop_rules < <(
    # Notifications (owner: plasmashell).
    sandbox_bus_object_rules org.freedesktop.Notifications \
        /org/freedesktop/Notifications
    # Tray icons and the GTK font/theme settings (owner: kded6).
    sandbox_bus_object_rules org.kde.StatusNotifierWatcher /StatusNotifierWatcher
    sandbox_bus_object_rules org.gtk.Settings /org/gtk/Settings
    # Keep the screen awake during playback, calls and games (owners: KWin
    # and PowerDevil).
    sandbox_bus_object_rules org.freedesktop.ScreenSaver \
        /ScreenSaver /org/freedesktop/ScreenSaver
    sandbox_bus_object_rules org.freedesktop.PowerManagement \
        /org/freedesktop/PowerManagement/Inhibit
    sandbox_bus_object_rules org.freedesktop.PowerManagement.Inhibit \
        /org/freedesktop/PowerManagement/Inhibit
    # "Show in folder" (owner: Dolphin).
    sandbox_bus_object_rules org.freedesktop.FileManager1 \
        /org/freedesktop/FileManager1
)

# The password wallet (KWallet, also reachable as the Secret Service). Only
# for apps that store their credentials there: an app with these rules can
# ask the wallet for other entries as well. Dedicated processes.
sandbox_bus_secret_rules=(
    --talk=org.freedesktop.secrets
    --talk=org.kde.kwalletd6
    --talk=org.kde.kwalletd5
    --talk=org.kde.kwalletd
)

# sandbox_session_bus "<App name>" <proxy rule>...
# Starts the filtering proxy and sets session_bus_binds: the proxy socket
# bound at $XDG_RUNTIME_DIR/bus, plus the descriptor that ties the proxy's
# lifetime to the sandbox. Pass the array to bwrap in place of the bus socket.
# The proxy exits, and its socket directory is removed, when the last sandbox
# that received the array has exited. Stops the launcher if the proxy cannot
# be started: the app must not fall back to the real bus.
sandbox_session_bus() {
    local app_name="$1"
    shift
    local proxy_dir stale proxy_pid log_file="${X86_64_SETUP_BUS_LOG:-}"
    local -a log_args=()

    session_bus_binds=()
    if [ ! -S "${XDG_RUNTIME_DIR:-}/bus" ]; then
        echo "$app_name requires the user's session D-Bus." >&2
        exit 1
    fi

    # Remove directories left by proxies that were killed together with
    # their cleanup (SIGKILL, or the whole session stopping).
    for stale in "$XDG_RUNTIME_DIR"/x86-64-setup-bus.*; do
        [ -d "$stale" ] || continue
        [ -n "$(find "$stale" -maxdepth 0 -mmin +1 2>/dev/null)" ] || continue
        proxy_pid=$(cat "$stale/pid" 2>/dev/null || true)
        if [ -z "$proxy_pid" ] || ! kill -0 "$proxy_pid" 2>/dev/null; then
            rm -rf "$stale"
        fi
    done

    if ! proxy_dir=$(mktemp -d "$XDG_RUNTIME_DIR/x86-64-setup-bus.XXXXXX"); then
        echo "$app_name: cannot create the D-Bus proxy directory." >&2
        exit 1
    fi
    mkfifo "$proxy_dir/ready" || exit 1
    if [ -n "$log_file" ]; then
        log_args=(--log)
    else
        log_file=/dev/null
    fi

    # xdg-dbus-proxy writes one byte to descriptor 3 when its socket accepts
    # connections and exits when the other end of that pipe is closed. The
    # other end is $session_bus_sync_fd, which bwrap keeps open (--sync-fd).
    # The surrounding subshell only waits for the proxy and removes the
    # directory; it ignores the signals a terminal or `timeout` sends to the
    # whole process group so that it can still do that.
    (
        trap '' HUP INT TERM
        (
            trap - HUP INT TERM
            exec /usr/bin/xdg-dbus-proxy --fd=3 \
                "unix:path=$XDG_RUNTIME_DIR/bus" "$proxy_dir/bus" \
                --filter "${log_args[@]}" "$@" \
                3>"$proxy_dir/ready" >>"$log_file" 2>&1 </dev/null
        ) &
        echo "$!" > "$proxy_dir/pid"
        wait
        rm -rf "$proxy_dir"
    ) &
    exec {session_bus_sync_fd}<"$proxy_dir/ready"
    if ! read -r -N 1 -t 10 -u "$session_bus_sync_fd" \
        || [ ! -S "$proxy_dir/bus" ]; then
        echo "$app_name: the session D-Bus proxy (xdg-dbus-proxy) did not start." >&2
        exit 1
    fi
    session_bus_binds=(
        --ro-bind "$proxy_dir/bus" "$XDG_RUNTIME_DIR/bus"
        --sync-fd "$session_bus_sync_fd"
    )
}

# sandbox_private_runtime_dir "<App name>" <proxy rule>...
# For launchers that start from `--ro-bind / /`. Sets runtime_dir_binds: an
# empty private directory over $XDG_RUNTIME_DIR, then the sound sockets and
# a filtered session bus (sandbox_session_bus) inside it. Pass the array to
# bwrap before the display socket binds. Without a desktop session the array
# is empty.
sandbox_private_runtime_dir() {
    local app_name="$1"
    shift
    runtime_dir_binds=()
    if [ -z "${XDG_RUNTIME_DIR:-}" ] || [ ! -d "$XDG_RUNTIME_DIR" ]; then
        return 0
    fi
    sandbox_audio_binds
    runtime_dir_binds=(
        --perms 0700 --tmpfs "$XDG_RUNTIME_DIR"
        "${audio_binds[@]}"
    )
    if [ -S "$XDG_RUNTIME_DIR/bus" ]; then
        sandbox_session_bus "$app_name" "$@"
        runtime_dir_binds+=("${session_bus_binds[@]}")
    fi
}

# Sets url_opener_binds: inside the sandbox, xdg-open and kde-open become the
# portal opener (config/app/lib/open_url.sh), so links and files open in the user's
# default application outside the sandbox. Needs /usr/bin/gdbus and a shell
# inside the sandbox, and --talk=org.freedesktop.portal.Desktop (part of
# sandbox_bus_desktop_rules).
sandbox_url_opener_binds() {
    local opener=/usr/local/bin/x86-64-setup-open-url
    url_opener_binds=()
    if [ -x "$opener" ]; then
        url_opener_binds+=(
            --ro-bind "$opener" /usr/bin/xdg-open
            --ro-bind "$opener" /usr/bin/kde-open
        )
    fi
    return 0
}
