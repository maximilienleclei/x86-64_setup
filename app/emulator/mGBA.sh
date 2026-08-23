#!/bin/bash
mkdir -p ~/cloud/app/mGBA
exec bwrap \
  --bind / / \
  --bind ~/cloud/app/mGBA /home/maximilienleclei \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/mgba-qt "$@"
