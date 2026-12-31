#!/bin/bash
# qBittorrent's own Proton VPN tunnel (the desktop): its WireGuard interface, alone in the
# network namespace x86-64-setup-qbittorrent-tunnel.service holds, so the port that tunnel
# forwards is qBittorrent's while Nicotine+ keeps the main connection's. Run as root, with the
# holder's PID, once it started.
#
# The namespace is the user's (the holder made it), so qBittorrent's launcher joins it without
# root (netns.sh). The interface's own socket stays out here: the tunnel's packets go through
# the main Proton VPN connection, like everything else (its kill switch is permanent).
set -euo pipefail

pid=$1
conf=/etc/x86-64-setup/wg-qbittorrent.conf
link=wg-qbittorrent
# The main tunnel's MTU (1420) less WireGuard's 60 bytes over IPv4.
mtu=1360

# The holder makes its namespaces as it starts: a moment at most.
for _ in $(seq 50); do
    [ "$(readlink "/proc/$pid/ns/net")" != "$(readlink /proc/self/ns/net)" ] && break
    sleep 0.1
done
if [ "$(readlink "/proc/$pid/ns/net")" = "$(readlink /proc/self/ns/net)" ]; then
    # Its address and route set out here would take over the machine's.
    echo "Process $pid has no network namespace of its own: no tunnel" >&2
    exit 1
fi
in_tunnel() { nsenter --net="/proc/$pid/ns/net" -- "$@"; }

# IPv4 only: the port forwarding is (NAT-PMP), and Proton's IPv6 address is everyone's.
address=$(awk -F '[=,[:space:]]+' '$1 == "Address" {
    for (i = 2; i <= NF; i++) if ($i ~ /^[0-9.]+\/[0-9]+$/) { print $i; exit }
}' "$conf")
if [ -z "$address" ]; then
    echo "$conf has no IPv4 address" >&2
    exit 1
fi

ip link delete "$link" 2>/dev/null || true  # An earlier start's, left behind
ip link add "$link" type wireguard
wg setconf "$link" <(wg-quick strip "$conf")
ip link set "$link" mtu "$mtu" netns "$pid"
in_tunnel ip link set lo up
in_tunnel ip address add "$address" dev "$link"
in_tunnel ip link set "$link" up
in_tunnel ip route add default dev "$link"
