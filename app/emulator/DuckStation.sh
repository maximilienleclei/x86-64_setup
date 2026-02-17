#!/bin/bash
mkdir -p ~/cloud/app/DuckStation
exec bwrap \
  --bind / / \
  --bind ~/cloud/app/DuckStation /home/maximilienleclei \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/duckstation-qt "$@"
