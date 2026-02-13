#!/bin/bash
mkdir -p ~/local/app/Ryujinx
exec bwrap \
  --bind / / \
  --bind ~/local/app/Ryujinx /home/maximilienleclei \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/ryujinx "$@"
