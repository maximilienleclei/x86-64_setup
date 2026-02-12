#!/bin/bash
REAL_HOME="$HOME"
export HOME="$HOME/local/app/claude"
mkdir -p "$HOME"
ln -sf "$REAL_HOME/.gitconfig" "$HOME/.gitconfig"
ln -sfn "$REAL_HOME/.ssh" "$HOME/.ssh"
exec /usr/bin/claude "$@"
