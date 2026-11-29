#!/bin/bash
# Runs before the KRDP server starts (ExecStartPre). It does what System
# Settings' Remote Desktop page would do, since its changes in the home
# directory are gone after a reboot:
# - a TLS certificate in ~/.local/share/krdpserver (persisted), made once, so
#   RDP clients see the same one at every boot;
# - the portal's pre-authorization, so a connection needs no "Allow remote
#   control?" answer on this screen.
set -euo pipefail

dir="$HOME/.local/share/krdpserver"
if [ ! -s "$dir/krdp.crt" ] || [ ! -s "$dir/krdp.key" ]; then
    umask 077
    mkdir -p "$dir"
    openssl req -nodes -new -x509 -days 3650 -batch \
        -subj "/CN=$(uname -n)" \
        -keyout "$dir/krdp.key" -out "$dir/krdp.crt" 2>/dev/null
fi

busctl --user call \
    org.freedesktop.impl.portal.PermissionStore \
    /org/freedesktop/impl/portal/PermissionStore \
    org.freedesktop.impl.portal.PermissionStore \
    SetPermission sbssas kde-authorized true remote-desktop org.kde.krdpserver 1 yes
