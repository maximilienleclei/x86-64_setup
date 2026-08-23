#!/bin/bash
# Temporarily deprioritize IO for Steam and qBittorrent processes.
# Sets idle class (-c3) so they only get IO time when no other process
# needs the disk, then restores default priority after the duration.
# Requires BFQ scheduler (CachyOS default for HDDs).
#
# Usage: io-deprioritize.sh [duration_minutes]  (default: 60)

set -euo pipefail

duration_min=${1:-60}
duration_sec=$((duration_min * 60))
deprioritized_pids=()

deprioritize() {
    local name="$1"
    local pids
    pids=$(pgrep -f "$name" 2>/dev/null || true)

    if [[ -z "$pids" ]]; then
        echo "No $name processes found"
        return
    fi

    local count=0
    for pid in $pids; do
        ionice -c3 -p "$pid" 2>/dev/null && { ((count++)); deprioritized_pids+=("$pid"); } || true
    done
    echo "Set $count $name process(es) to idle"
}

deprioritize steam

# qBittorrent runs in a podman container (separate PID namespace),
# so pgrep can't see its processes. Use podman top to get host PIDs.
if podman container exists qbittorrent 2>/dev/null; then
    pids=$(podman top qbittorrent hpid 2>/dev/null | tail -n +2 || true)
    if [[ -z "$pids" ]]; then
        echo "No qbittorrent container processes found"
    else
        count=0
        for pid in $pids; do
            ionice -c3 -p "$pid" 2>/dev/null && { ((count++)); deprioritized_pids+=("$pid"); } || true
        done
        echo "Set $count qbittorrent container process(es) to idle"
    fi
else
    echo "No qbittorrent container found"
fi

if [[ ${#deprioritized_pids[@]} -gt 0 ]]; then
    echo "Restoring default IO priority in ${duration_min}m"
    (
        sleep "$duration_sec"
        for pid in "${deprioritized_pids[@]}"; do
            ionice -c0 -p "$pid" 2>/dev/null || true
        done
    ) &
    disown
fi
