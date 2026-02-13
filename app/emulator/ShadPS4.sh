#!/bin/bash
mkdir -p ~/local/app/ShadPS4
exec bwrap \
  --bind / / \
  --bind ~/local/app/ShadPS4 /home/maximilienleclei \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/shadps4-qtlauncher "$@"
