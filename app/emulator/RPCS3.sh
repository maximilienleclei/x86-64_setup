#!/bin/bash
mkdir -p ~/local/app/RPCS3
exec bwrap \
  --bind / / \
  --bind ~/local/app/RPCS3 /home/maximilienleclei \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/rpcs3 "$@"
