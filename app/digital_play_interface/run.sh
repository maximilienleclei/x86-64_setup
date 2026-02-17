#!/bin/bash
# Launcher loop script for exit_after_launch mode.
#
# When exit_after_launch is enabled, the launcher exec's into the game,
# freeing its memory. This script restarts the launcher when the game exits.
#
# Usage:
#   Desktop:    ./run.sh
#   Gamescope:  gamescope -- ./run.sh
#
# The launcher creates a marker file before exec'ing into a game.
# If no marker exists when the launcher exits, the loop stops (manual close).

cd "$(dirname "$0")"

MARKER="/tmp/game_launcher_restart"

# Activate venv if it exists
if [ -f venv/bin/activate ]; then
    # Nextcloud doesn't sync symlinks — recreate python symlinks if missing
    if [ ! -e venv/bin/python ]; then
        py_version=$(grep -oP 'version = \K.*' venv/pyvenv.cfg)
        ln -sf "/usr/bin/python${py_version}" "venv/bin/python${py_version}"
        ln -sf "python${py_version}" venv/bin/python3
        ln -sf python3 venv/bin/python
    fi
    source venv/bin/activate
elif [ -f ~/video_games_venv/bin/activate ]; then
    source ~/video_games_venv/bin/activate
fi

# In gamescope sessions, start kwallet and manage Nextcloud lifecycle
if [ "$XDG_CURRENT_DESKTOP" = "gamescope" ]; then
    start_nextcloud() {
        rm -f ~/local/app/Nextcloud/.socket/socket
        /usr/local/bin/nextcloud &>/dev/null &
        export NEXTCLOUD_PID=$!
    }
    stop_nextcloud() {
        if [ -n "$NEXTCLOUD_PID" ]; then
            kill "$NEXTCLOUD_PID" 2>/dev/null
            wait "$NEXTCLOUD_PID" 2>/dev/null
            unset NEXTCLOUD_PID
        fi
    }
else
    start_nextcloud() { :; }
    stop_nextcloud() { :; }
fi

# Ensure all games have Proton compat mode set
python play/setup_compat.py

while true; do
    start_nextcloud

    python main.py

    stop_nextcloud

    # Check if launcher wants to restart (marker file exists)
    if [ -f "$MARKER" ]; then
        rm -f "$MARKER"
        echo "Game exited, restarting launcher..."
        sleep 0.5
    else
        echo "Launcher closed."
        break
    fi
done
