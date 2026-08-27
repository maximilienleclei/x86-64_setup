#!/bin/bash
mkdir -p /home/max/cloud/Dropbox/video_game/self/RPCS3
exec bwrap \
  --bind / / \
  --bind /home/max/cloud/Dropbox/video_game/self/RPCS3 /home/max \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/rpcs3 "$@"
