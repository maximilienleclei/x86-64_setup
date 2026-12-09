#!/bin/bash
codex_home="/home/max/app/Codex CLI"
codex_bin="$codex_home/bin/codex"
if [ ! -x "$codex_bin" ]; then
    echo "Codex CLI is not installed at $codex_bin" >&2
    exit 127
fi

# Trust this invocation's directory; projects."/" does not grant recursive trust.
# Inspect a copy so all original arguments still reach Codex unchanged.
codex_args=("$@")
codex_dir="$PWD"
while (($#)); do
    case "$1" in
        --) break ;;
        -C|--cd)
            if (($# < 2)); then break; fi
            codex_dir="$2"
            shift
            ;;
        --cd=*) codex_dir="${1#--cd=}" ;;
        -C?*) codex_dir="${1#-C}" ;;
        -c|--config|-m|--model|-p|--profile|-s|--sandbox|-a|--ask-for-approval|\
        -i|--image|--enable|--disable|--remote|--remote-auth-token-env|--add-dir|\
        -o|--output-last-message|--output-schema|--local-provider)
            if (($# < 2)); then break; fi
            shift
            ;;
    esac
    shift
done

# JSON string escaping is also valid TOML basic-string escaping, including paths
# containing quotes, backslashes, or control characters.
codex_trust=$(python3 -c '
import json, os, sys
print("projects." + json.dumps(os.path.realpath(sys.argv[1]), ensure_ascii=False)
      + ".trust_level=\"trusted\"")
' "$codex_dir") || exit "$?"
exec env CODEX_HOME="$codex_home" "$codex_bin" \
    --dangerously-bypass-approvals-and-sandbox -c "$codex_trust" "${codex_args[@]}"
