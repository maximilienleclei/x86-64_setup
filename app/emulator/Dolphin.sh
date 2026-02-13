#!/bin/bash
mkdir -p ~/local/app/Dolphin
exec bwrap \
  --bind / / \
  --bind ~/local/app/Dolphin /home/maximilienleclei \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/dolphin-emu "$@"
