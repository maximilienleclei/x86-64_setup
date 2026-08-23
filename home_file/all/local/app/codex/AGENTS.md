# Codex Environment

Codex is launched via a wrapper script that sets `CODEX_HOME` to `~/local/app/codex` to keep Codex's files out of the real home directory. This means **`CODEX_HOME` resolves to `/home/max/local/app/codex`**, while `~` and `$HOME` remain `/home/max`.

When writing shell commands or scripts that reference the user's actual home directory, always use the full absolute path `/home/max` instead of `~` or `$HOME`.
