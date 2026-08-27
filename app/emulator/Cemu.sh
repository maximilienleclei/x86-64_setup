#!/bin/bash
mkdir -p /home/max/cloud/Dropbox/video_game/self/Cemu
exec bwrap \
  --bind / / \
  --bind /home/max/cloud/Dropbox/video_game/self/Cemu /home/max \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/Cemu "$@"
