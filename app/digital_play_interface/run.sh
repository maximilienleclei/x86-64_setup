#!/bin/bash
# Starts the interface (with its venv). Games run as child processes: the
# interface stays open while they're played.
#
# Usage:
#   Desktop:    ./run.sh
#   Gamescope:  gamescope -- ./run.sh

cd "$(dirname "$0")"

# Activate venv if it exists
if [ -f venv/bin/activate ]; then
    # Cloud sync doesn't preserve symlinks — recreate python symlinks if missing
    if [ ! -e venv/bin/python ]; then
        py_version=$(grep -oP 'version = \K.*' venv/pyvenv.cfg)
        ln -sf "/usr/bin/python${py_version}" "venv/bin/python${py_version}"
        ln -sf "python${py_version}" venv/bin/python3
        ln -sf python3 venv/bin/python
    fi
    source venv/bin/activate
elif [ -f ~/digital_play_venv/bin/activate ]; then
    source ~/digital_play_venv/bin/activate
fi

exec python main.py
