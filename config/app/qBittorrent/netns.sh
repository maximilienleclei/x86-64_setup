#!/bin/bash
# Runs a command in qBittorrent's network namespace (tunnel.sh): its own Proton VPN tunnel and
# nothing else, so nothing gets out without it. Fails while that tunnel is down.
set -euo pipefail

unit=x86-64-setup-qbittorrent-tunnel.service
if [ "$(systemctl show --property=ActiveState --value "$unit")" != active ]; then
    echo "qBittorrent's Proton VPN tunnel is down ($unit)" >&2
    exit 1
fi
pid=$(systemctl show --property=MainPID --value "$unit")
# The namespace's user namespace is the user's own: joined without root, the user staying
# themselves (no capability in it).
exec nsenter --user="/proc/$pid/ns/user" --net="/proc/$pid/ns/net" --preserve-credentials -- "$@"
