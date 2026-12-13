#!/bin/bash
# Prints the client certificate of one Clipboard Sync device, for the app's
# ConfigReceiver (--es client ...): its key (PKCS#8) and certificate, both DER
# in base64, joined by ":". With a second argument (a directory), also writes
# <name>.key and <name>.crt there as PEM (to test with curl). Run from the
# checkout; the certificate authority is private/secrets/clipboard_sync_ca.*.
# The device is added to the hub's list, ~/app/Clipboard Sync/devices (run it on
# the desktop): the hub accepts the certificate only while its name is there
# (deleting the line revokes it). DEVICES=<file> adds it to another list instead
# (Pi Remote's: DEVICES=~/app/Pi/remote-devices).
#   "config/app/Clipboard Sync/clipboard_sync_device_cert.sh" phone-26
set -euo pipefail
name=${1:?device name (phone-<profile ID>, s9, legion...)}
[[ $name =~ ^[a-z0-9-]+$ ]] || { echo "bad name: $name" >&2; exit 1; }
cd "$(dirname "$0")/../../.."
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
# RSA-3072: P-256 is likely weakened (256-bit curves, the NSA's post-quantum
# advisory of December 2026), and Android's TLS takes no ML-DSA certificate yet.
openssl req -new -newkey rsa:3072 -nodes \
    -subj "/CN=$name" -keyout "$work/key" -out "$work/csr" 2>/dev/null
openssl x509 -req -in "$work/csr" -CA private/secrets/clipboard_sync_ca.crt -CAkey private/secrets/clipboard_sync_ca.key \
    -CAcreateserial -CAserial "$work/serial" -days 36500 -out "$work/crt" 2>/dev/null
if [ -n "${2:-}" ]; then
    openssl pkcs8 -topk8 -nocrypt -in "$work/key" -out "$2/$name.key"
    cp "$work/crt" "$2/$name.crt"
fi
devices=${DEVICES:-"$HOME/app/Clipboard Sync/devices"}
mkdir -p "$(dirname "$devices")"
grep -qx -- "$name" "$devices" 2>/dev/null || echo "$name" >> "$devices"
key=$(openssl pkcs8 -topk8 -nocrypt -in "$work/key" -outform DER | base64 -w0)
crt=$(openssl x509 -in "$work/crt" -outform DER | base64 -w0)
printf '%s:%s\n' "$key" "$crt"
