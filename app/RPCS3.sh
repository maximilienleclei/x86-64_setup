#!/bin/bash
mkdir -p /home/max/app/RPCS3
exec bwrap \
  --bind / / \
  --bind /home/max/app/RPCS3 /home/max \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/rpcs3 "$@"
