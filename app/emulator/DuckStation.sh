#!/bin/bash
exec bwrap \
  --bind / / \
  --bind ~/local/app/DuckStation /home/maximilienleclei \
  --unshare-net \
  --die-with-parent \
  -- /usr/bin/duckstation-qt "$@"
