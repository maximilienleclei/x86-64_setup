#!/bin/bash
exec bwrap \
  --bind / / \
  --bind ~/local/app/PCSX2 /home/maximilienleclei \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/pcsx2-qt "$@"
