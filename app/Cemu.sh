#!/bin/bash
mkdir -p /home/max/app/Cemu
exec bwrap \
  --bind / / \
  --bind /home/max/app/Cemu /home/max \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/Cemu "$@"
