#!/bin/bash
mkdir -p ~/local/app/Cemu
exec bwrap \
  --bind / / \
  --bind ~/local/app/Cemu /home/maximilienleclei \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/Cemu "$@"
