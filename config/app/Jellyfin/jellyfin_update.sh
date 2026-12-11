#!/usr/bin/bash
set -euo pipefail

# Jellyfin's updates: the container (config/app/Jellyfin/Jellyfin.sh) runs the image's latest
# tag, which nothing else pulls. Run daily by x86-64-setup-jellyfin-update.timer
# (a user unit, as jellyfin.service): pulls that tag, and restarts Jellyfin only
# when the image it runs is no longer the newest one.

readonly container=jellyfin
readonly service=jellyfin.service

# The image name and version the running container uses; not running: its
# next start takes whatever the next pull brings.
if ! running=$(podman container inspect --format '{{.ImageName}} {{.Image}}' "$container" 2>/dev/null); then
    printf 'Jellyfin is not running: nothing to update\n'
    exit 0
fi
read -r image current <<<"$running"

newest=$(podman pull --quiet "$image")
if [[ "$newest" == "$current"* || "$current" == "$newest"* ]]; then
    exit 0
fi
printf 'Jellyfin: %s %.12s -> %.12s, restarting it\n' "$image" "$current" "$newest"
systemctl --user restart "$service"
# The replaced version, now untagged and unused
podman image prune --force >/dev/null
