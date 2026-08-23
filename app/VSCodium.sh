#!/bin/bash
CODIUM_HOME="$HOME/local/app/VSCodium"
mkdir -p "$CODIUM_HOME"
ln -sf "$HOME/.gitconfig" "$CODIUM_HOME/.gitconfig"
ln -sfn "$HOME/.ssh" "$CODIUM_HOME/.ssh"
exec bwrap \
  --unshare-net \
  --dev-bind / / \
  --setenv HOME "$CODIUM_HOME" \
  --die-with-parent \
  -- /usr/bin/codium "$@"
