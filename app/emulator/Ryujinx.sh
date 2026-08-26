#!/bin/bash
mkdir -p ~/cloud/Dropbox/video_game/emulator/Ryujinx
exec bwrap \
  --bind / / \
  --bind ~/cloud/Dropbox/video_game/emulator/Ryujinx /home/max \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/ryujinx "$@"
