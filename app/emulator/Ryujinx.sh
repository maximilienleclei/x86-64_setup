#!/bin/bash
exec bwrap \
  --bind / / \
  --bind ~/local/app/Ryujinx /home/maximilienleclei \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/ryujinx "$@"
