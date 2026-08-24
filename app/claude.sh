#!/bin/bash
CLAUDE_HOME="/home/max/local/app/claude"
HOST_XDG_CONFIG_HOME="/home/max/.config"
HOST_XDG_DATA_HOME="/home/max/.local/share"
CLAUDE_BIN="$CLAUDE_HOME/.local/bin/claude"
mkdir -p "$CLAUDE_HOME"
ln -sf /home/max/.gitconfig "$CLAUDE_HOME/.gitconfig"
ln -sfn /home/max/.ssh "$CLAUDE_HOME/.ssh"
if [ ! -x "$CLAUDE_BIN" ]; then
    echo "Claude Code is not installed at $CLAUDE_BIN" >&2
    exit 127
fi

# Claude keeps its own settings and credentials in its private HOME. Its login
# flow launches xdg-open directly, so expose the desktop user's XDG paths for
# the browser association without moving Claude's private state.
exec env \
    HOME="$CLAUDE_HOME" \
    XDG_CONFIG_HOME="$HOST_XDG_CONFIG_HOME" \
    XDG_DATA_HOME="$HOST_XDG_DATA_HOME" \
    "$CLAUDE_BIN" --dangerously-skip-permissions "$@"
