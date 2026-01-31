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
# To stop the loop, press Ctrl+C while in the launcher.
#
# To enable exit_after_launch mode, set it in the launcher config or run:
#   python -c "from launcher.core.config import Config; Config().exit_after_launch = True"

cd "$(dirname "$0")"

# Activate venv if it exists
if [ -f ~/video_games_venv/bin/activate ]; then
    source ~/video_games_venv/bin/activate
fi

while true; do
    python -m launcher.main
    echo "Restarting launcher..."
    sleep 0.5  # Brief pause before restart
done
