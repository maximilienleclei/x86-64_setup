#!/bin/bash
mkdir -p /home/max/app/Ryujinx
exec bwrap \
  --bind / / \
  --bind /home/max/app/Ryujinx /home/max \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/ryujinx "$@"
