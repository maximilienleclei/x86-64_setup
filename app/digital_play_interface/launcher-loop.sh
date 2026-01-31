#!/bin/bash
# Launcher loop script for exit_after_launch mode.
#
# When exit_after_launch is enabled, the launcher exec's into the game,
# freeing its memory. This script restarts the launcher when the game exits.
#
# Usage:
#   Desktop:    ./launcher-loop.sh
#   Gamescope:  gamescope -- ./launcher-loop.sh
#
# The launcher creates a marker file before exec'ing into a game.
# If no marker exists when the launcher exits, the loop stops (manual close).
#
# To enable exit_after_launch mode, set it in the launcher config or run:
#   python -c "from launcher.core.config import Config; Config().exit_after_launch = True"

cd "$(dirname "$0")"

MARKER="/tmp/game_launcher_restart"

# Activate venv if it exists
if [ -f ~/video_games_venv/bin/activate ]; then
    source ~/video_games_venv/bin/activate
fi

while true; do
    python -m launcher.main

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
