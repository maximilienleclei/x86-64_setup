#!/bin/bash
mkdir -p /home/max/cloud/Dropbox/video_game/self/RetroArch
exec bwrap \
  --bind / / \
  --bind /home/max/cloud/Dropbox/video_game/self/RetroArch /home/max \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/retroarch "$@"
