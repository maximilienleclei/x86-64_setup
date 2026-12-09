#!/bin/bash

set -euo pipefail

# x86-64-setup-fortivpn-signin <gateway host[:port]>: the FortiGate VPN's
# SAML sign-in, for the tray (config/app/FortiGate VPN/FortiGate VPN tray.py). Opens the gateway's
# login page in x86-64-setup-fortivpn-login (config/app/FortiGate VPN/FortiGate VPN login.py),
# sandboxed here, and prints the session cookie it gets on standard output;
# exits 1 when the window is closed first.

# Shared sandbox building blocks (config/app/lib/sandbox.sh in the repository).
# shellcheck source=config/app/lib/sandbox.sh
source /usr/local/lib/x86-64-setup/sandbox.sh

vpn_home="/home/max/app/FortiGate VPN"
sandbox_home="/home/max"

gateway="${1:-}"
if [[ ! "$gateway" =~ ^[A-Za-z0-9][A-Za-z0-9.-]*(:[0-9]+)?$ ]]; then
    echo "Usage: $0 <gateway host[:port]>" >&2
    exit 2
fi

sandbox_require_session "FortiGate VPN"
mkdir -p "$vpn_home"

# The login window: a Qt WebEngine browser that sees only its own home (it
# keeps the identity provider's cookies, so a later login can be quicker),
# the display and the network. No session bus.
display_binds=()
if [ -n "${WAYLAND_DISPLAY:-}" ] && [ -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ]; then
    display_binds+=(
        --setenv WAYLAND_DISPLAY "$WAYLAND_DISPLAY"
        --setenv QT_QPA_PLATFORM wayland
        --ro-bind "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY"
    )
elif [ -n "${DISPLAY:-}" ]; then
    display_binds+=(--setenv DISPLAY "$DISPLAY" --setenv QT_QPA_PLATFORM xcb)
    [ -d /tmp/.X11-unix ] && display_binds+=(--ro-bind /tmp/.X11-unix /tmp/.X11-unix)
    xauthority="${XAUTHORITY:-}"
    if [ -n "$xauthority" ] && [ -f "$xauthority" ]; then
        display_binds+=(--setenv XAUTHORITY "$xauthority" --ro-bind "$xauthority" "$xauthority")
    fi
else
    echo "The login window needs a Wayland or X11 display." >&2
    exit 1
fi

sandbox_gpu_binds
sandbox_usr_binds python3
sandbox_share_binds \
    /usr/share/fonts /usr/share/icons /usr/share/fontconfig /usr/share/X11/xkb \
    /usr/share/zoneinfo /usr/share/qt6 /usr/share/mime
sandbox_environment_args
sandbox_etc_binds
sandbox_namespace_args

exec bwrap \
    "${environment_args[@]}" \
    --unsetenv DBUS_SESSION_BUS_ADDRESS \
    --setenv QTWEBENGINE_DISABLE_SANDBOX 1 \
    "${usr_binds[@]}" \
    --ro-bind /usr/local/bin/x86-64-setup-fortivpn-login /usr/local/bin/x86-64-setup-fortivpn-login \
    "${share_binds[@]}" \
    "${etc_binds[@]}" \
    --bind "$vpn_home" "$sandbox_home" \
    --perms 0700 --dir "$XDG_RUNTIME_DIR" \
    "${display_binds[@]}" \
    --tmpfs /tmp \
    --dev /dev \
    --dev-bind /dev/dri /dev/dri \
    --tmpfs /dev/shm \
    --tmpfs /sys \
    "${gpu_binds[@]}" \
    --proc /proc \
    "${namespace_args[@]}" \
    -- /usr/bin/python3 /usr/local/bin/x86-64-setup-fortivpn-login "$gateway"
