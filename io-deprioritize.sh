#!/bin/bash
# Deprioritize IO for Steam and qBittorrent processes.
# Sets idle class (-c3) so they only get IO time when no other process
# needs the disk. Requires BFQ scheduler (CachyOS default for HDDs).
# Previously used best-effort/7 (-c2 -n7) with kyber scheduler, but
# kyber ignores ionice priorities entirely — had no effect.

set -euo pipefail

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
        ionice -c3 -p "$pid" 2>/dev/null && ((count++)) || true
    done
    echo "Set $count $name process(es) to idle"
}

deprioritize steam
deprioritize qbittorrent
