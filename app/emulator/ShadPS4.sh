#!/bin/bash
mkdir -p /home/max/cloud/Dropbox/video_game/self/ShadPS4
exec bwrap \
  --bind / / \
  --bind /home/max/cloud/Dropbox/video_game/self/ShadPS4 /home/max \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/shadps4-qtlauncher "$@"
