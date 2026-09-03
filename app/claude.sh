#!/bin/bash
CLAUDE_HOME="/home/max/app/claude"
CLAUDE_XDG_CONFIG_HOME="$CLAUDE_HOME/.config"
CLAUDE_XDG_DATA_HOME="$CLAUDE_HOME/.local/share"
CLAUDE_XDG_STATE_HOME="$CLAUDE_HOME/.local/state"
CLAUDE_XDG_CACHE_HOME="$CLAUDE_HOME/.cache"
CLAUDE_BIN="$CLAUDE_HOME/.local/bin/claude"
mkdir -p \
    "$CLAUDE_HOME" \
    "$CLAUDE_XDG_CONFIG_HOME" \
    "$CLAUDE_XDG_DATA_HOME" \
    "$CLAUDE_XDG_STATE_HOME" \
    "$CLAUDE_XDG_CACHE_HOME"
ln -sf /home/max/.gitconfig "$CLAUDE_HOME/.gitconfig"
ln -sfn /home/max/.ssh "$CLAUDE_HOME/.ssh"
if [ ! -x "$CLAUDE_BIN" ]; then
    echo "Claude Code is not installed at $CLAUDE_BIN" >&2
    exit 127
fi

# Claude keeps its settings, credentials, cache, and state in its private
# application home. Desktop URL handling uses the normal system directories
# through xdg-open rather than sharing the user's writable XDG directories.
exec env \
    HOME="$CLAUDE_HOME" \
    XDG_CONFIG_HOME="$CLAUDE_XDG_CONFIG_HOME" \
    XDG_DATA_HOME="$CLAUDE_XDG_DATA_HOME" \
    XDG_STATE_HOME="$CLAUDE_XDG_STATE_HOME" \
    XDG_CACHE_HOME="$CLAUDE_XDG_CACHE_HOME" \
    "$CLAUDE_BIN" --dangerously-skip-permissions "$@"
