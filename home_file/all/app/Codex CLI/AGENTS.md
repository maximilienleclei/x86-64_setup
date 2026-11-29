# Codex Environment

Codex is launched via a wrapper script that sets `CODEX_HOME` to `~/app/Codex CLI` to keep Codex's files out of the real home directory. This means **`CODEX_HOME` resolves to `/home/max/app/Codex CLI`**, while `~` and `$HOME` remain `/home/max`.

When writing shell commands or scripts that reference the user's actual home directory, always use the full absolute path `/home/max` instead of `~` or `$HOME`.
