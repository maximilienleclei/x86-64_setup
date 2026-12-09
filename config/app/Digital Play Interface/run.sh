#!/bin/bash
# Starts the Digital Play Interface. Games run as child processes: the
# interface stays open while they're played.
#
# Its venv is /home/max/app/Digital Play Interface/venv (outside the repository
# and Proton Drive), made from requirements.txt here when it's missing or when
# requirements.txt changed since, so a new machine sets itself up on first run
# (half a minute or so: a notification says so, the window comes after it).
#
# Usage:
#   Desktop:    ./run.sh
#   Gamescope:  gamescope -- ./run.sh

set -euo pipefail

cd "$(dirname "$(readlink -f "$0")")"

venv="/home/max/app/Digital Play Interface/venv"
stamp="$venv/.requirements.sha256"
wanted="$(sha256sum requirements.txt | cut -d' ' -f1)"

# Started from the menu, nothing shows its output: what matters goes to a notification.
notify() {
    notify-send --app-name="Digital Play Interface" --icon="$PWD/icon.webp" "$@" \
        >/dev/null 2>&1 || true
}

if [ ! -x "$venv/bin/python" ] || [ "$(cat "$stamp" 2>/dev/null || true)" != "$wanted" ]; then
    echo "Setting up the interface's venv in $venv"
    notify --expire-time=30000 "Digital Play Interface" \
        "Installing its Python packages (first start, or they changed): about half a minute. The window opens by itself once done."
    if ! { python3 -m venv "$venv" &&
           "$venv/bin/python" -m pip install --quiet --upgrade -r requirements.txt; }; then
        notify --urgency=critical "Digital Play Interface" \
            "Installing its Python packages failed: the user journal (journalctl --user -b) says why"
        exit 1
    fi
    echo "$wanted" > "$stamp"
fi

exec "$venv/bin/python" main.py "$@"
