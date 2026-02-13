#!/bin/bash
mkdir -p ~/local/app/mGBA
exec bwrap \
  --bind / / \
  --bind ~/local/app/mGBA /home/maximilienleclei \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/mgba-qt "$@"
