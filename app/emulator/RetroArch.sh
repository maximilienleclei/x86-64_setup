#!/bin/bash
mkdir -p ~/cloud/app/RetroArch
exec bwrap \
  --bind / / \
  --bind ~/cloud/app/RetroArch /home/maximilienleclei \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/retroarch "$@"
