#!/bin/bash
# A fresh Proton Drive client starts paused: signed in, it would download
# everything not hidden yet, the game library included, which is more than the
# disk. x86-64-setup-proton-drive-ready hides what this machine doesn't include,
# then resumes. The client's own state database is what says it is fresh
# (nothing synced on this machine).
set -euo pipefail

if [ ! -e "$HOME/.local/share/proton-drive-ubuntu/ubuntu-sync-state.sqlite" ]; then
    proton_drive pause
fi
