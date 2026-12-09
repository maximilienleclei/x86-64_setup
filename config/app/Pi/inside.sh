#!/usr/bin/env bash
set -euo pipefail
if [[ "${PI_FREE:-0}" != 1 ]]; then
 # Its messages (a client that hung up mid-request: "Connection reset by peer") go to a log, not over Pi's screen.
 socat TCP4-LISTEN:18080,bind=127.0.0.1,reuseaddr,fork UNIX-CONNECT:"$PI_RUNTIME_DIR/run/gateway.sock" \
  2>>/tmp/gateway-bridge.log &
 bridge_pid=$!
 trap 'kill "$bridge_pid" 2>/dev/null || true' EXIT
 export PATH="$PI_RUNTIME_DIR/node/bin:/usr/bin"
else
 export PATH="$PI_RUNTIME_DIR/node/bin:$PATH"
fi
export PI_CODING_AGENT_DIR="$PI_RUNTIME_DIR/home/.pi-agent"
mkdir -p "$PI_CODING_AGENT_DIR"
cp "$PI_RUNTIME_DIR/config/models.json" "$PI_CODING_AGENT_DIR/models.json"
if [[ ! -f "$PI_CODING_AGENT_DIR/settings.json" ]]; then cp "$PI_RUNTIME_DIR/config/settings.json" "$PI_CODING_AGENT_DIR/settings.json"; fi
export PI_CODING_AGENT_SESSION_DIR="$PI_RUNTIME_DIR/home/.pi-sessions"
if [[ "${PI_FREE:-0}" != 1 ]]; then
 export PI_OFFLINE=1 PI_SKIP_VERSION_CHECK=1
else
 unset PI_OFFLINE PI_SKIP_VERSION_CHECK
fi
if [[ "${1:-}" == --sandbox-check ]]; then
 shift
 "$@"
elif [[ "${PI_FREE:-0}" == 1 ]]; then
 # Project-local Pi files load only in projects trusted with /trust (settings: defaultProjectTrust never).
 "$PI_RUNTIME_DIR/runtime/bin/pi" \
 -e "$PI_RUNTIME_DIR/config/web.ts" -e "$PI_RUNTIME_DIR/config/llm.ts" -e "$PI_RUNTIME_DIR/config/remote.ts" --provider "${PI_SELECTED_PROVIDER:-anthropic}" \
 --model "${PI_SELECTED_MODEL:-claude-opus-5-5}" --api-key "$PI_GATEWAY_TOKEN" "$@"
else
 "$PI_RUNTIME_DIR/runtime/bin/pi" \
 --offline --no-extensions --no-skills --no-prompt-templates --no-themes --no-context-files --no-approve \
 -e "$PI_RUNTIME_DIR/config/web.ts" -e "$PI_RUNTIME_DIR/config/llm.ts" -e "$PI_RUNTIME_DIR/config/remote.ts" --provider "${PI_SELECTED_PROVIDER:-anthropic}" \
 --model "${PI_SELECTED_MODEL:-claude-opus-5-5}" --api-key "${PI_GATEWAY_TOKEN:-local-only}" "$@"
fi
