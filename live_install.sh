#!/usr/bin/env bash
set -euo pipefail

payload_dir="${1:-/usr/local/share/arch_setup}"

if [[ ! -f "$payload_dir/build.py" && -f /run/archiso/bootmnt/arch_setup/build.py ]]; then
    payload_dir=/run/archiso/bootmnt/arch_setup
fi

if [[ ! -f "$payload_dir/build.py" ]]; then
    echo "Could not find arch_setup at $payload_dir" >&2
    exit 1
fi

cd "$payload_dir"

echo "Connecting the live environment to the internet..."
/usr/bin/python -c 'from util.live_network import connect_live_wifi; connect_live_wifi()'

echo "Installing Codex CLI..."
curl -fsSL https://chatgpt.com/codex/install.sh | sh

# The installer normally uses one of these locations for a root install.
export PATH="/root/.local/bin:${HOME:-/root}/.local/bin:/usr/local/bin:$PATH"
hash -r

if ! command -v codex >/dev/null 2>&1; then
    echo "Codex installation finished, but the codex command was not found" >&2
    exit 1
fi

echo "Codex installed at $(command -v codex). Starting the Arch setup..."
exec /usr/bin/python build.py install
