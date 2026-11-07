#!/usr/bin/env bash
set -euo pipefail
socat TCP4-LISTEN:18080,bind=127.0.0.1,reuseaddr,fork UNIX-CONNECT:"$PI_RUNTIME_DIR/run/gateway.sock" &
bridge_pid=$!
trap 'kill "$bridge_pid" 2>/dev/null || true' EXIT
export PATH="$PI_RUNTIME_DIR/node/bin:/usr/bin"
export PI_CODING_AGENT_DIR="$PI_RUNTIME_DIR/home/.pi-agent"
mkdir -p "$PI_CODING_AGENT_DIR"
cp "$PI_RUNTIME_DIR/config/models.json" "$PI_CODING_AGENT_DIR/models.json"
if [[ ! -f "$PI_CODING_AGENT_DIR/settings.json" ]]; then cp "$PI_RUNTIME_DIR/config/settings.json" "$PI_CODING_AGENT_DIR/settings.json"; fi
export PI_CODING_AGENT_SESSION_DIR="$PI_RUNTIME_DIR/home/.pi-sessions"
export PI_OFFLINE=1 PI_TELEMETRY=0 PI_SKIP_VERSION_CHECK=1
if [[ "${1:-}" == --sandbox-check ]]; then
 shift
 "$@"
else
 "$PI_RUNTIME_DIR/runtime/bin/pi" \
 --offline --no-extensions --no-skills --no-prompt-templates --no-themes --no-context-files --no-approve \
 -e "$PI_RUNTIME_DIR/config/web.ts" -e "$PI_RUNTIME_DIR/config/llm.ts" --provider "${PI_SELECTED_PROVIDER:-local}" \
 --model "${PI_SELECTED_MODEL:-legtop-flash-q4-100k}" --api-key "${PI_GATEWAY_TOKEN:-local-only}" "$@"
fi
