#!/bin/bash
# Turn this machine's screens on if they are asleep, then wait for them to
# settle. Another machine's "Remote control <host>" runs it here over SSH
# (config/app/KRdp/remote_screen.sh) before it connects to KRDP.
#
# Waking the screens changes KWin's outputs (desktop's HDR monitor is
# reprogrammed and drops out for a moment), and KWin then ends any screen
# share running: KRDP drops its client about half a second in, and FreeRDP's
# window stays open, frozen. Woken first, the screens are stable when the
# share starts.
set -u

runtime_dir="/run/user/$(id -u)"
for socket in "$runtime_dir"/wayland-*; do
    [ -S "$socket" ] || continue
    export XDG_RUNTIME_DIR="$runtime_dir" WAYLAND_DISPLAY="${socket##*/}" QT_QPA_PLATFORM=wayland
    if kscreen-doctor --dpms show 2>/dev/null | grep -q ': off$'; then
        kscreen-doctor --dpms on >/dev/null 2>&1
        sleep 2
    fi
    exit 0
done
