#!/bin/bash
exec bwrap \
  --bind / / \
  --bind ~/local/app/RPCS3 /home/maximilienleclei \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/rpcs3 "$@"
