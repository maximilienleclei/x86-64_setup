#!/bin/bash
# Proton Drive's first request hangs for half a minute when the VPN connects
# while it is under way: it starts once the VPN is up. Without a VPN, or
# without a network, it starts after a few seconds all the same.
for ((second = 0; second < 20; second++)); do
    if { [ -e /sys/class/net/proton0 ] || [ "$second" -ge 8 ]; } &&
        curl --silent --max-time 2 --output /dev/null https://drive-api.proton.me/; then
        break
    fi
    sleep 1
done
exit 0
