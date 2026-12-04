#!/bin/bash

set -euo pipefail

# FortiGate SSL VPN with a SAML (single sign-on) login, through openfortivpn.
# Runs in a terminal (fortivpn.desktop): the login opens in a window, then the
# connection runs here until Ctrl+C or the window is closed.
#
#   1. x86-64-setup-fortivpn-login (app/FortiGate VPN login.py), sandboxed
#      below, shows the gateway's login page and prints the session cookie
#      the gateway sets once you are signed in;
#   2. x86-64-setup-fortivpn-connect (app/FortiGate VPN connect.sh), started
#      as root through sudo (no password: the wheel group's NOPASSWD, set in
#      step/g_setup_user.py), connects with that cookie.
#
# The gateway's address is asked once and kept in the app's home.

# Shared sandbox building blocks (app/lib/sandbox.sh in the repository).
# shellcheck source=app/lib/sandbox.sh
source /usr/local/lib/x86-64-setup/sandbox.sh

vpn_home="/home/max/app/FortiGate VPN"
gateway_file="$vpn_home/gateway"
sandbox_home="/home/max"

sandbox_require_session "FortiGate VPN"
mkdir -p "$vpn_home"

valid_gateway() {
    [[ "$1" =~ ^[A-Za-z0-9.-]+(:[0-9]+)?$ ]]
}

gateway=""
[ -r "$gateway_file" ] && gateway=$(<"$gateway_file")
if ! valid_gateway "$gateway"; then
    read -r -p "VPN gateway (host or host:port, as in FortiClient): " gateway
    if ! valid_gateway "$gateway"; then
        echo "Not a host name: $gateway" >&2
        read -r -p "Press Enter to close." _
        exit 1
    fi
    printf '%s\n' "$gateway" > "$gateway_file"
fi
echo "Gateway: $gateway (to change it, delete $gateway_file)"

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

echo "Sign in in the login window..."
if ! cookie=$(bwrap \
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
    -- /usr/bin/python3 /usr/local/bin/x86-64-setup-fortivpn-login "$gateway"); then
    echo "No login." >&2
    read -r -p "Press Enter to close." _
    exit 1
fi

echo "Signed in. Connecting..."
echo "Ctrl+C or closing this window disconnects."
status=0
printf '%s\n' "$cookie" | sudo -n /usr/local/bin/x86-64-setup-fortivpn-connect "$gateway" || status=$?
unset cookie
echo
echo "Disconnected (status $status)."
read -r -p "Press Enter to close." _ || true
