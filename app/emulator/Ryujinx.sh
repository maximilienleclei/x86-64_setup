#!/bin/bash
mkdir -p ~/cloud/dropbox/video_game/emulator/Ryujinx
exec bwrap \
  --bind / / \
  --bind ~/cloud/dropbox/video_game/emulator/Ryujinx /home/max \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/ryujinx "$@"
