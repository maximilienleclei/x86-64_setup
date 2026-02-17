#!/bin/bash
mkdir -p ~/cloud/app/ShadPS4
exec bwrap \
  --bind / / \
  --bind ~/cloud/app/ShadPS4 /home/maximilienleclei \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/shadps4-qtlauncher "$@"
