#!/bin/bash
CLAUDE_HOME="$HOME/local/app/claude"
CLAUDE_BIN="$CLAUDE_HOME/.local/bin/claude"
mkdir -p "$CLAUDE_HOME"
ln -sf "$HOME/.gitconfig" "$CLAUDE_HOME/.gitconfig"
ln -sfn "$HOME/.ssh" "$CLAUDE_HOME/.ssh"
if [ ! -x "$CLAUDE_BIN" ]; then
    echo "Claude Code is not installed at $CLAUDE_BIN" >&2
    exit 127
fi
exec env HOME="$CLAUDE_HOME" "$CLAUDE_BIN" --dangerously-skip-permissions "$@"
