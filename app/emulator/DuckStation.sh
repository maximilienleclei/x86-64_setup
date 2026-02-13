#!/bin/bash
mkdir -p ~/local/app/DuckStation
exec bwrap \
  --bind / / \
  --bind ~/local/app/DuckStation /home/maximilienleclei \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/duckstation-qt "$@"
