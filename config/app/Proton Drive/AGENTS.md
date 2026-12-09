# Working on Proton Drive

These rules apply to every person and every AI agent working on this project.

## Where things are

- Daemon and CLI (Bun/TypeScript): `src/`, tests in `tests/`. Proton's Drive SDK: `vendor/sdk/`.
- Tray: `linux/tray/`. Choose files window (PyQt6): `linux/chooser/`.

## How to work

- **Test first.** Write a failing test that reproduces the issue, watch it fail, then fix it. Run every check under
  "Checks" before you call the work done.
- **Review before you finish.** Review your own diff as if someone else wrote it, looking hardest for the data-safety
  rules below.
- **Data safety, above everything else:**
  - never trash or overwrite a cloud item except for a genuine user delete;
  - records go before files: never leave a record without its file, or a file whose record says it's synced when it isn't;
  - a missing local file is never proof of a delete when the folder holding it may be gone;
  - when unsure, keep both copies.
- **Names machines already set up depend on** (the state folder, the keyring identifiers, the client UID, the control
  socket path, the HTTP port, the env var names) change only together with code that carries the old one over, as
  `APP_ID` does for the keyring (`LEGACY_APP_ID`) and `DEFAULT_CLIENT_UID_PREFIX` for the client UID: otherwise a
  rename forces a full re-sync or a new sign-in. The identity sent to Proton (`DEFAULT_APP_VERSION`) is
  `external-drive-` and a name without hyphens, which Proton refuses.
- **No AI attribution in commits or files.**
- **Never commit** `__pycache__/`, build output (`release/`, `dist/`), `node_modules`, local state, or local paths and
  usernames (`tests/noLocalPaths.test.ts` checks).

## Checks

- `bun test tests`. Run it as a normal user: a few read-only-folder tests fail as root, because root ignores file
  permissions.
- `bunx tsc --noEmit`.
- `python3 linux/tray/test_proton_drive_tray.py`.
- `python3 linux/chooser/test_choose_files.py`.
