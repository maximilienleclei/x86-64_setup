#!/usr/bin/env bash
set -euo pipefail

codex_bin="${HOME:-/root}/.local/bin/codex"
if [[ ! -x "$codex_bin" ]]; then
    echo "Codex CLI is not installed at $codex_bin" >&2
    exit 127
fi

exec "$codex_bin" --dangerously-bypass-approvals-and-sandbox "$@"
