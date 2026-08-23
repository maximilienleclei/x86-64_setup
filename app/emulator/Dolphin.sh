#!/bin/bash
mkdir -p ~/cloud/app/Dolphin
exec bwrap \
  --bind / / \
  --bind ~/cloud/app/Dolphin /home/maximilienleclei \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/dolphin-emu "$@"
