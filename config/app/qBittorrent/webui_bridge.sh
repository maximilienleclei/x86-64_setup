#!/bin/bash
# qBittorrent's web interface at 127.0.0.1:8085 here as well, where qBittorrent runs in its own
# tunnel's network namespace (tunnel.sh): for the programs that use it (doc/RECIPES.md). Each
# connection joins the namespace the tunnel has then.
set -euo pipefail

exec socat TCP-LISTEN:8085,bind=127.0.0.1,reuseaddr,fork \
    "EXEC:/usr/local/bin/x86-64-setup-qbittorrent-netns socat STDIO TCP\:127.0.0.1\:8085"
