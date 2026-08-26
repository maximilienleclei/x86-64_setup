#!/bin/bash
mkdir -p ~/cloud/Dropbox/video_game/emulator/ShadPS4
exec bwrap \
  --bind / / \
  --bind ~/cloud/Dropbox/video_game/emulator/ShadPS4 /home/max \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/shadps4-qtlauncher "$@"
