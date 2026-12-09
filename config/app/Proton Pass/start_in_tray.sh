#!/bin/bash
# Proton Pass at login (its autostart entry): after Proton VPN, in the tray.
#
# Proton VPN starts at login too. Proton Pass started with it resumes its
# session while the VPN connects and its kill switch swaps the routes, and
# then often says "An error occurred while resuming your session". So it
# waits for the VPN (proton0 up), up to 90 s, and a few seconds more.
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

for _ in $(seq 90); do
    vpn_connected && break
    sleep 1
done
sleep 3

kwin unloadScript "$name" >/dev/null 2>&1
if id=$(kwin loadScript "$script" "$name" 2>/dev/null); then
    qdbus6 org.kde.KWin "/Scripting/Script$id" org.kde.kwin.Script.run >/dev/null 2>&1
fi

/usr/local/bin/x86-64-setup-proton-pass &

sleep 60
kwin unloadScript "$name" >/dev/null 2>&1
wait
