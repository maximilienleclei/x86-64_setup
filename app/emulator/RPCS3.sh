#!/bin/bash
mkdir -p ~/cloud/app/RPCS3
exec bwrap \
  --bind / / \
  --bind ~/cloud/app/RPCS3 /home/maximilienleclei \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/rpcs3 "$@"
