#!/bin/bash
# Starts the Digital Play Interface. Games run as child processes: the
# interface stays open while they're played.
#
# Its venv is /home/max/app/Digital Play Interface/venv (outside the repository
# and Proton Drive), made from requirements.txt here when it's missing or when
# requirements.txt changed since, so a new machine sets itself up on first run.
#
# Usage:
#   Desktop:    ./run.sh
#   Gamescope:  gamescope -- ./run.sh

set -euo pipefail

cd "$(dirname "$(readlink -f "$0")")"

venv="/home/max/app/Digital Play Interface/venv"
stamp="$venv/.requirements.sha256"
wanted="$(sha256sum requirements.txt | cut -d' ' -f1)"
if [ ! -x "$venv/bin/python" ] || [ "$(cat "$stamp" 2>/dev/null || true)" != "$wanted" ]; then
    echo "Setting up the interface's venv in $venv"
    python3 -m venv "$venv"
    "$venv/bin/python" -m pip install --quiet --upgrade -r requirements.txt
    echo "$wanted" > "$stamp"
fi

exec "$venv/bin/python" main.py "$@"
