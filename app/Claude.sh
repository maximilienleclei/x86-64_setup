#!/bin/bash
export CLAUDE_CONFIG_DIR="$HOME/local/app/Claude/.claude"
exec /usr/bin/claude "$@"
