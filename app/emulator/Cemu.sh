#!/bin/bash
mkdir -p ~/cloud/app/Cemu
exec bwrap \
  --bind / / \
  --bind ~/cloud/app/Cemu /home/max \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/Cemu "$@"
