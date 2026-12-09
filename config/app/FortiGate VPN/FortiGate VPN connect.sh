#!/bin/bash

set -euo pipefail

# Runs as root (sudo, from app/FortiGate VPN.sh): connects to the FortiGate
# gateway $1 with the session cookie read from standard input, until Ctrl+C
# or the terminal closes.
#
# openfortivpn ignores SIGHUP, so closing the terminal would leave it
# running, out of the user's reach. This script stays in between: on SIGHUP
# (and SIGINT, SIGTERM) it asks openfortivpn to stop with SIGINT, which
# removes the routes and restores /etc/resolv.conf before it exits.

gateway="${1:-}"
if [[ ! "$gateway" =~ ^[A-Za-z0-9][A-Za-z0-9.-]*(:[0-9]+)?$ ]]; then
    echo "Usage: $0 <gateway host[:port]>, cookie on standard input" >&2
    exit 2
fi

# DNS: openfortivpn writes the VPN's name servers into /etc/resolv.conf
# itself and restores the file when it stops. Without resolvconf, which only
# NetworkManager's own mode would know about.
# A background command gets /dev/null as its input unless told otherwise.
exec 3<&0
/usr/bin/openfortivpn "$gateway" --cookie-on-stdin --use-resolvconf=0 <&3 &
vpn=$!
exec 3<&-

stop() {
    kill -INT "$vpn" 2>/dev/null || true
}
trap stop HUP INT TERM

# wait returns early when a trapped signal arrives: wait again until
# openfortivpn has exited.
status=0
while :; do
    wait "$vpn" && status=0 || status=$?
    kill -0 "$vpn" 2>/dev/null || break
done
exit "$status"
