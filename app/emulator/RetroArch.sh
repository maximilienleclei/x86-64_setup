#!/bin/bash
mkdir -p ~/cloud/Dropbox/video_game/emulator/RetroArch
exec bwrap \
  --bind / / \
  --bind ~/cloud/Dropbox/video_game/emulator/RetroArch /home/max \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/retroarch "$@"
