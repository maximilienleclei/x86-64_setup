#!/bin/bash
mkdir -p ~/cloud/app/Ryujinx
exec bwrap \
  --bind / / \
  --bind ~/cloud/app/Ryujinx /home/maximilienleclei \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/ryujinx "$@"
