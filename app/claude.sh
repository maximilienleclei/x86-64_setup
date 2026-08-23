#!/bin/bash
CLAUDE_HOME="$HOME/local/app/claude"
mkdir -p "$CLAUDE_HOME"
ln -sf "$HOME/.gitconfig" "$CLAUDE_HOME/.gitconfig"
ln -sfn "$HOME/.ssh" "$CLAUDE_HOME/.ssh"
exec env HOME="$CLAUDE_HOME" /usr/bin/claude --dangerously-skip-permissions "$@"
