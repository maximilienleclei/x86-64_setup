#!/usr/bin/bash
set -euo pipefail

# Headscale's Let's Encrypt certificate through the DNS challenge: lego adds a
# temporary TXT record with Porkbun's API key, so no port 80 or 443 has to be
# reachable. Run after boot and weekly by x86-64-setup-headscale-cert.timer; renews 30 days
# before expiry and then restarts Headscale and Jellyfin's proxy, which read the
# certificate at start.

# One certificate for both names: Headscale's, and Jellyfin's proxy (its own
# name, the same home address; config/app/Jellyfin/jellyfin_proxy.Caddyfile)
readonly domain=headscale.maximilien.leclei.net
readonly also=jellyfin.maximilien.leclei.net
readonly dir=/var/lib/x86-64-setup-headscale-cert
readonly key_file=/etc/x86-64-setup/porkbun_api.json

PORKBUN_API_KEY=$(jq -r .apikey "$key_file")
PORKBUN_SECRET_API_KEY=$(jq -r .secretapikey "$key_file")
export PORKBUN_API_KEY PORKBUN_SECRET_API_KEY

# lego 5: "run" obtains the certificate, or renews it once 30 days or fewer
# are left; the deploy hook runs only when a certificate was obtained or renewed
# (--no-block: both are ordered after this job, so waiting would deadlock). The
# proxy's unit exists even without its secret path, which it then skips.
mkdir -p "$dir"
# P-384, not lego's default P-256 (256-bit curves are likely weakened: the
# NSA's post-quantum advisory, December 2026). Browsers and Tailscale do not
# take ML-DSA certificates yet. A certificate with another key is replaced at
# once, not when due.
key=$dir/certificates/$domain.key
renew=()
if [[ -f $key ]] && ! grep -q 'NIST CURVE: P-384' <<<"$(openssl pkey -in "$key" -text_pub -noout)"; then
    renew=(--renew-force)
fi
lego run --accept-tos --dns porkbun --domains "$domain" --domains "$also" --path "$dir" \
    --key-type EC384 --renew-days 30 --force-cert-domains "${renew[@]}" \
    --deploy-hook "systemctl restart --no-block x86-64-setup-headscale.service x86-64-setup-jellyfin-proxy.service"
