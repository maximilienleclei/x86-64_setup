#!/bin/bash
# The KRDP server (ExecStart of app-org.kde.krdpserver.service), set up as
# System Settings' Remote Desktop page would, since its changes in the home
# directory are gone after a reboot:
# - it listens on the tailnet address only, never on the home network or a
#   public Wi-Fi;
# - it accepts one login: the user with the password shared by the machines
#   (private/secrets/krdp_password), which their "Remote control <host>" entries send;
# - its TLS certificate, made once in ~/.local/share/krdpserver (persisted),
#   is the same at every boot, so a client trusts it once;
# - the portal's pre-authorization: a connection needs no "Allow remote
#   control?" answer on this screen;
# - it streams the main screen alone, not all of them side by side: --monitor
#   asks the portal for one stream per screen, and the patched KRDP
#   (package/krdp/krdp.patch) picks the main one's at each connection (the
#   index, the first screen, only if KWin named none).
set -euo pipefail

password_file=/etc/x86-64-setup/krdp_password

dir="$HOME/.local/share/krdpserver"
if [ ! -s "$dir/krdp.crt" ] || [ ! -s "$dir/krdp.key" ]; then
    (
        umask 077
        mkdir -p "$dir"
        openssl req -nodes -new -x509 -days 3650 -batch \
            -subj "/CN=$(uname -n)" \
            -keyout "$dir/krdp.key" -out "$dir/krdp.crt" 2>/dev/null
    )
fi

busctl --user call \
    org.freedesktop.impl.portal.PermissionStore \
    /org/freedesktop/impl/portal/PermissionStore \
    org.freedesktop.impl.portal.PermissionStore \
    SetPermission sbssas kde-authorized true remote-desktop org.kde.krdpserver 1 yes

# Tailscale may come up after the session: wait a minute for its address,
# then fail (the unit tries again).
address=""
for _ in $(seq 60); do
    address=$(ip -o -4 addr show dev tailscale0 2>/dev/null | awk '{ split($4, a, "/"); print a[1]; exit }')
    [ -n "$address" ] && break
    sleep 1
done
if [ -z "$address" ]; then
    echo "No tailnet address (tailscale0): KRDP not started" >&2
    exit 1
fi

exec /usr/bin/krdpserver --address "$address" --monitor 0 \
    --username "$USER" --password "$(cat "$password_file")"
