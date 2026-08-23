#!/bin/bash
mkdir -p ~/cloud/app/PCSX2
exec bwrap \
  --bind / / \
  --bind ~/cloud/app/PCSX2 /home/maximilienleclei \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/pcsx2-qt "$@"
