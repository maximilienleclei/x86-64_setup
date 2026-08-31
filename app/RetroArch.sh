#!/bin/bash
mkdir -p /home/max/app/RetroArch
exec bwrap \
  --bind / / \
  --bind /home/max/app/RetroArch /home/max \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/retroarch "$@"
