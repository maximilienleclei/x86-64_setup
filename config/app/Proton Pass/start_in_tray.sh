#!/bin/bash
# Proton Pass at login (its autostart entry): after Proton VPN, in the tray.
#
# Proton VPN and Tailscale start at login too, and each changes the routes and
# the DNS. When Proton Pass can't reach its server while it resumes its session,
# it says "An error occurred while resuming your session" or asks for the
# password (its offline mode), even with no lock set. So it waits, up to 90 s,
# for the VPN (proton0 up), then for its server to answer with the machine's
# addresses unchanged for 10 s (Tailscale comes up some 7 s after the VPN).
#
# Proton Pass has no option to start hidden: a KWin script (to_tray.js)
# closes its first window, which only hides it to the tray. The script is
# unloaded after a minute, so opening Proton Pass later shows its window.
set -u

script=/usr/local/lib/x86-64-setup/proton_pass_to_tray.js
name=x86-64-setup-proton-pass-to-tray

vpn_connected() {
    nmcli -t -f TYPE,DEVICE,STATE connection show --active 2>/dev/null |
        grep -q '^wireguard:proton0:activated$'
}

kwin() {
    qdbus6 org.kde.KWin /Scripting "org.kde.kwin.Scripting.$1" "${@:2}"
}

server_answers() {
    curl --silent --fail --max-time 3 --output /dev/null https://pass.proton.me/api/tests/ping
}

deadline=$((SECONDS + 90))
while [ "$SECONDS" -lt "$deadline" ]; do
    vpn_connected && break
    sleep 1
done

addresses=
steady_since=$SECONDS
while [ "$SECONDS" -lt "$deadline" ]; do
    now=$(ip -brief address 2>/dev/null)
    if [ "$now" != "$addresses" ] || ! server_answers; then
        addresses=$now
        steady_since=$SECONDS
    elif [ $((SECONDS - steady_since)) -ge 10 ]; then
        break
    fi
    sleep 1
done

kwin unloadScript "$name" >/dev/null 2>&1
if id=$(kwin loadScript "$script" "$name" 2>/dev/null); then
    qdbus6 org.kde.KWin "/Scripting/Script$id" org.kde.kwin.Script.run >/dev/null 2>&1
fi

/usr/local/bin/x86-64-setup-proton-pass &

sleep 60
kwin unloadScript "$name" >/dev/null 2>&1
wait
