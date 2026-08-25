#!/usr/bin/env bash
set -euo pipefail

payload_dir="${1:-/run/archiso/bootmnt/arch_setup}"

if [[ ! -f "$payload_dir/build.py" ]]; then
    echo "Could not find arch_setup at $payload_dir" >&2
    exit 1
fi

cd "$payload_dir"

echo "Connecting the live environment to the internet..."
/usr/bin/python -c 'from util.live_network import connect_live_wifi; connect_live_wifi()'

echo "Installing Codex CLI..."
curl -fsSL https://chatgpt.com/codex/install.sh | sh

# The installer uses this location for a root install in the live environment.
codex_bin="${HOME:-/root}/.local/bin/codex"
if [[ ! -x "$codex_bin" ]]; then
    echo "Codex installation finished, but $codex_bin was not found" >&2
    exit 1
fi

# Keep the live-session command short while retaining the safety flag used by
# the installer workflow. The target system gets its own app-local wrapper
# later in build.py and is intentionally unaffected by this live-only wrapper.
/usr/bin/install -Dm755 "$payload_dir/live_codex.sh" /usr/local/bin/codex
/usr/bin/install -Dm755 "$payload_dir/install" /usr/local/bin/install
export PATH="/usr/local/bin:/root/.local/bin:${HOME:-/root}/.local/bin:$PATH"
hash -r

if ! command -v codex >/dev/null 2>&1; then
    echo "Codex wrapper installation finished, but the codex command was not found" >&2
    exit 1
fi

log_dir="$payload_dir/logs"
if mkdir -p "$log_dir"; then
    export ARCH_SETUP_LOG_DIR="$log_dir"
    echo "Install transcript will be saved to $log_dir"
else
    echo "Could not write to $log_dir; install transcript will use temporary storage" >&2
fi

echo "Codex installed at $codex_bin; live wrapper is $(command -v codex). Starting the Arch setup..."
exec /usr/bin/python build.py install
