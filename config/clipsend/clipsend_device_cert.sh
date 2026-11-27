#!/bin/bash
# Prints the client certificate of one Clip Send device, for the app's
# ConfigReceiver (--es client ...): its key (PKCS#8) and certificate, both DER
# in base64, joined by ":". With a second argument (a directory), also writes
# <name>.key and <name>.crt there as PEM (to test with curl). Run from the
# checkout; the certificate authority is secrets/clipsend_ca.*.
# The name must be the device's Headscale node name: the hub accepts the
# certificate only while that node exists (deleting the node revokes it).
#   config/clipsend/clipsend_device_cert.sh phone-26
set -euo pipefail
name=${1:?device name (its Headscale node)}
[[ $name =~ ^[a-z0-9-]+$ ]] || { echo "bad name: $name" >&2; exit 1; }
cd "$(dirname "$0")/../.."
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
openssl req -new -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes \
    -subj "/CN=$name" -keyout "$work/key" -out "$work/csr" 2>/dev/null
openssl x509 -req -in "$work/csr" -CA secrets/clipsend_ca.crt -CAkey secrets/clipsend_ca.key \
    -CAcreateserial -CAserial "$work/serial" -days 36500 -out "$work/crt" 2>/dev/null
if [ -n "${2:-}" ]; then
    openssl pkcs8 -topk8 -nocrypt -in "$work/key" -out "$2/$name.key"
    cp "$work/crt" "$2/$name.crt"
fi
key=$(openssl pkcs8 -topk8 -nocrypt -in "$work/key" -outform DER | base64 -w0)
crt=$(openssl x509 -in "$work/crt" -outform DER | base64 -w0)
printf '%s:%s\n' "$key" "$crt"
