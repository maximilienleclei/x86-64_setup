# Claude Code Environment

Claude Code is launched via a wrapper script that overrides `$HOME` to `~/app/Claude` to keep Claude's files out of the real home directory. This means **`~` and `$HOME` resolve to `/home/max/app/Claude`**, not `/home/max`.

When writing shell commands or scripts that reference the user's actual home directory, always use the full absolute path `/home/max` instead of `~` or `$HOME`.
