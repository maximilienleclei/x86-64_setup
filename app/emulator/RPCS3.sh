#!/bin/bash
mkdir -p ~/cloud/dropbox/video_game/emulator/RPCS3
exec bwrap \
  --bind / / \
  --bind ~/cloud/dropbox/video_game/emulator/RPCS3 /home/max \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/rpcs3 "$@"
