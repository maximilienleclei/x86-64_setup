#!/bin/bash
CODEX_HOME="$HOME/local/app/codex"
CODEX_BIN="$CODEX_HOME/bin/codex"
if [ ! -x "$CODEX_BIN" ]; then
    echo "Codex CLI is not installed at $CODEX_BIN" >&2
    exit 127
fi
exec env CODEX_HOME="$CODEX_HOME" "$CODEX_BIN" --dangerously-bypass-approvals-and-sandbox "$@"
