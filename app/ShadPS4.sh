#!/bin/bash
mkdir -p /home/max/app/ShadPS4
exec bwrap \
  --bind / / \
  --bind /home/max/app/ShadPS4 /home/max \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/shadps4-qtlauncher "$@"
