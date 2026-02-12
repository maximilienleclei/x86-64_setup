#!/bin/bash
exec bwrap \
  --bind / / \
  --bind ~/local/app/Dolphin /home/maximilienleclei \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/dolphin-emu "$@"
