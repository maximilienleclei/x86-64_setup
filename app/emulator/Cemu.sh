#!/bin/bash
mkdir -p ~/cloud/Dropbox/video_game/emulator/Cemu
exec bwrap \
  --bind / / \
  --bind ~/cloud/Dropbox/video_game/emulator/Cemu /home/max \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/Cemu "$@"
