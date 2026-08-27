#!/bin/bash
mkdir -p /home/max/cloud/Dropbox/video_game/self/Ryujinx
exec bwrap \
  --bind / / \
  --bind /home/max/cloud/Dropbox/video_game/self/Ryujinx /home/max \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/ryujinx "$@"
