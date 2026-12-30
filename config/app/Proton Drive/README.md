# Proton Drive

Two-way sync of Proton Drive to a plain folder on Linux, made for KDE and working like Dropbox: a sync daemon and
CLI (`proton_drive`), a tray icon and a Choose files window to pick what is kept on this computer.

On top of what it was built from, it adds:

- per-item remote sync: a single change in Proton Drive is applied on its own, without a full pass, a move or rename
  included (the local copy follows it, with everything in it);
- rare full passes: the timer walks everything only when the events may have missed something, or once a night (4:00);
- nothing waits for a full pass: between two folders of its walk, the changes in Proton Drive that came meanwhile are
  synced, and the renames and moves made here are sent;
- a file deleted here that was changed elsewhere since is not moved to the Proton Drive trash: it comes back, changed
  (in a folder deleted here, it stays in Proton Drive, online only);
- starts without a full pass: a shutdown or reboot stops a pass at its next item, and the next start catches up from
  Proton Drive's events, unless something was left half done;
- event polling every 30 s (as Proton asks of third-party apps), varied a little so machines drift apart;
- peer "look now" pings: your computers tell each other over a tailnet to fetch Proton Drive's events at once
  (`PROTONDRIVE_PEERS`, `PROTONDRIVE_PEER_PORT`);
- a sync scope: the sync folder can be a home folder, only the top-level folders named in `PROTONDRIVE_SYNC_ONLY`
  syncing (a home folder is refused without it), and in the folders named in `PROTONDRIVE_FROZEN` only the entries
  the cloud has sync, those made on a computer staying on it; in those of them also named in `PROTONDRIVE_PUBLISHABLE`
  (none when unset), `proton_drive publish <path>` uploads one such entry, with all it holds; a folder named in
  `PROTONDRIVE_MOUNTED` is another disk's, mounted there, and while nothing is mounted there it is left out, both ways,
  until the disk is back (all comma-separated; `src/sync/syncScope.ts`);
- a file made on this computer in a folder hidden from it (a download saved there, say) shows the folder again, as
  ticking it in Choose files would, and uploads; what the folder holds in Proton Drive stays online only;
- guards against stale answers, so an older listing never undoes a newer change;
- parallel downloads and listing prefetch;
- read-only routes that list a remote folder and give an item's size (`/remote/children`, `/remote/size` on the
  control socket), which the Choose files window uses.

It is a third-party app, not made or supported by Proton, and identifies itself to Proton as one.

## Credits

Built from kosidhar/proton-drive (MIT) by Gautam Chauhan, https://github.com/kosidhar/proton-drive, and Proton's
Drive SDK (MIT), https://github.com/ProtonDriveApps/sdk. See [LICENSE](LICENSE) and
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Layout

- `src/`: the daemon and CLI (Bun/TypeScript); `vendor/sdk/`: Proton's Drive SDK.
- `linux/tray/`: the tray (Python, AppIndicator).
- `linux/chooser/`: the Choose files window (Python, PyQt6).
- `assets/app-icon/`: the icons the tray and notifications use.

## Build

```bash
bun install --frozen-lockfile && bun ./scripts/build.ts
```

This writes the standalone executable `release/proton_drive`. Run `proton_drive help` for the commands;
`proton_drive daemon` runs the sync daemon (as the `proton_drive.service` user unit, once installed).

The files are always in the sync folder: there is no virtual (FUSE) drive. A state database from a version that kept
them in the virtual drive's store (`files/` beside the database) syncs as it is when that store is empty; when it holds
anything, the daemon doesn't start and `proton_drive sync` refuses, both saying to move its contents into the sync
folder first.

## Test

```bash
bun test tests
bunx tsc --noEmit
python3 linux/tray/test_proton_drive_tray.py
python3 linux/chooser/test_choose_files.py
```

The chooser's tests need PyQt6. Working rules are in [AGENTS.md](AGENTS.md).
