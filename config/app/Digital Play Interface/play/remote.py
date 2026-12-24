"""A job another machine's interface runs on this one, over SSH (play.devices.remote()):

    python -m play.remote <action> [args...]

Each line it prints is JSON: {"progress": fraction or null, "text": ...} while it works, then
{"done": ...} or {"error": ..., "login": true when steamcmd has no login of the account}. Then
{"status": ...}: what this machine has now (play.devices.status()), for the machine that asked. Only games in this machine's platform folders are touched (its library,
paths.CLOUD_CONTENT, and its drives' that are plugged in), and only on today's layout (on the one
before, a game put in the library would be uploaded).

Actions:
  download <path>                Keep a game of Proton Drive here (play.proton_sync.download; library only)
  steam <app id> <account> <path>   Install a Steam game there (steamcmd)
  steam-update <app id> <account> <path> <build>   Bring a copy steamcmd installed to Steam's version (build): only
                                 what changed; nothing done if it has that version or no appmanifest
  unsync <path>                  Take a game of Proton Drive off this machine (it stays in Proton Drive; library only)
  delete <path>                  Delete a game (never one Proton Drive has)
  prepare <folder>               Make a hidden folder a copy goes in (play.devices.copy_to)
  finish <in the folder> <path>  The copy is complete: it gets its name
  torrent <platform folder> <hash>...   Download torrents there with this machine's qBittorrent (play/qbittorrent.py)
  pull <host> <path there> <bytes> <platform folder>   Copy a game of another machine here (rsync over SSH);
                                 <host> this one: a copy between two of its own drives, as play.storage.copy
  pending <path>                 Refused if something of it still waits to reach Proton Drive
  adopt <platform folder> <hash>...   This machine's qBittorrent takes a copied torrent game, checks and seeds it
  forget-login <account>         Drop steamcmd's saved login of an account (the login terminal then asks the password)
  status                         Nothing but the status: what this machine has (play.devices.refresh_online())
"""

import json
import os
import signal
import sys
import threading
from pathlib import Path

import paths
from play import devices, proton_sync, qbittorrent, scan, storage
from save import proton_drive


def say(**message):
    try:
        print(json.dumps(message, ensure_ascii=False), flush=True)
    except OSError:  # The machine that asked is gone (its ssh closed): the job still undoes what it did
        pass


def _place(folder: Path) -> bool:
    """One of this machine's platform folders: its library's, or a plugged-in drive's."""
    platform = scan._platform_of(folder.name)
    if platform and folder.parent == paths.CLOUD_CONTENT:
        return True
    if not folder.is_relative_to(scan.MNT):
        return False
    # A drive's platform folder, or a drive root that is itself one (its marker file names the platform)
    for p in [platform] if platform else (storage.platforms() if folder in scan.ROOTS else []):
        if any(loc.usable and loc.path == folder and loc.root.is_relative_to(scan.MNT) for loc in storage.locations(p)):
            return True
    return False


def _game(path: str, partial: bool = False, library: bool = False) -> Path:
    """A game's path in one of this machine's platform folders (library: in its library only), else refused.
    partial: a hidden folder a copy goes in, or what is in it."""
    resolved = Path(os.path.abspath(path))
    folders = [resolved.parent, resolved.parent.parent] if partial else [resolved.parent]
    if not any(_place(f) and (not library or f.parent == paths.CLOUD_CONTENT) for f in folders):
        raise storage.JobError(f"Not a game of this machine's {'library' if library else 'platform folders'}: {path}")
    if not partial and resolved.name.startswith("."):
        raise storage.JobError(f"Not a game: {path}")
    return resolved


def run(args: list[str]) -> str:
    if not paths.HOME_IS_PROTON_DRIVE:
        raise storage.JobError("This machine is on the layout before (Proton Drive's folder in ~/cloud): rebuild it first")
    action, rest = args[0], args[1:]
    progress = lambda fraction, text: say(progress=fraction, text=text)  # noqa: E731
    cancel = _CANCEL
    if action == "download":
        game = _game(rest[0], library=True)
        proton_sync.download(game, progress, cancel)
        return str(game)
    if action == "steam":
        app_id, account = int(rest[0]), rest[1]
        dest = _game(rest[2])
        storage.steam_install(app_id, dest, account, progress, cancel)
        return str(dest)
    if action == "steam-update":
        app_id, account, build = int(rest[0]), rest[1], int(rest[3])
        game = _game(rest[2])
        have = storage.installed_build(game, app_id) if game.is_dir() else None
        if have is None:
            return f"{game.name}: not installed by steamcmd, left as it is"
        if have != build:
            storage.steam_install(app_id, game, account, progress, cancel, update=True)
        return str(game)
    if action == "unsync":
        game = _game(rest[0], library=True)
        proton_sync.unsync(game, progress, cancel)
        return str(game)
    if action == "delete":
        game = _game(rest[0])
        if game.is_relative_to(paths.CLOUD_CONTENT) and proton_drive.in_cloud(proton_drive.rel(game)):
            raise storage.JobError(f"{game.name} is in Proton Drive: unsync it instead (deleting it would delete it everywhere)")
        storage.delete_game(game, progress)
        platform = scan._platform_of(game.parent.name) or scan.WINDOWS
        others = [loc.path / game.name for loc in storage.locations(platform)
                  if loc.holds and loc.path != game.parent and (loc.path / game.name).exists()]
        if others:
            qbittorrent.record_delete(game, others)  # Its torrent, if it had this copy, takes one that's left
        else:
            qbittorrent.forget(game)  # The last one here: its torrent emptied (the desktop) or removed
        return str(game)
    if action == "prepare":
        folder = _game(rest[0], partial=True)
        if not folder.name.startswith("."):
            raise storage.JobError(f"Not a hidden folder: {folder}")
        storage._remove(folder)  # What an interrupted copy left: it starts again
        folder.mkdir(parents=True)
        return str(folder)
    if action == "finish":
        copy, dest = _game(rest[0], partial=True), _game(rest[1])
        if dest.exists():
            raise storage.JobError(f"Already there: {dest}")
        os.rename(copy, dest)
        copy.parent.rmdir()
        return str(dest)
    if action == "torrent":
        folder = Path(os.path.abspath(rest[0]))
        if not _place(folder) and not _place_to_be(folder):
            raise storage.JobError(f"Not a platform folder of this machine: {folder}")
        qbittorrent.download([h.lower() for h in rest[1:]], folder, progress, cancel)
        return str(folder)
    if action == "pull":
        host, src, size, folder = rest[0], Path(rest[1]), int(rest[2]), Path(os.path.abspath(rest[3]))
        if not _place(folder) and not _place_to_be(folder):
            raise storage.JobError(f"Not a platform folder of this machine: {folder}")
        dest = storage.Location(folder.name, "", folder, folder)
        if host == storage.this_host():  # Both on this machine: copied here, not through SSH to itself
            return str(storage.copy(_game(str(src)), dest, progress, cancel))
        return str(devices.fetch(host, src, size, dest, progress, cancel))
    if action == "pending":
        game = _game(rest[0])
        if game.is_relative_to(paths.CLOUD_CONTENT) and proton_drive.pending(proton_drive.rel(game)):
            raise storage.JobError(f"{game.name} still has changes uploading to Proton Drive: try again in a moment")
        return str(game)
    if action == "adopt":
        folder = Path(os.path.abspath(rest[0]))
        if not _place(folder):
            raise storage.JobError(f"Not a platform folder of this machine: {folder}")
        qbittorrent.adopt([h.lower() for h in rest[1:]], folder, progress, cancel)
        return str(folder)
    if action == "forget-login":
        storage.forget_login(rest[0])
        return ""
    if action == "status":
        return ""
    raise storage.JobError(f"No such action: {action}")


# Set when the machine that asked goes (its ssh closed: SIGHUP) or this is stopped: the job undoes what it did
_CANCEL = threading.Event()


def _place_to_be(folder: Path) -> bool:
    """A platform folder not made yet in this machine's library (a download makes it)."""
    return folder.parent == paths.CLOUD_CONTENT and scan._platform_of(folder.name) is not None


def main(args: list[str]) -> int:
    for sig in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(sig, lambda *_: _CANCEL.set())
    code = 0
    try:
        say(done=run(args))
    except storage.NotLoggedIn as e:
        say(error=str(e), login=True)
        code = 3
    except (storage.JobError, proton_drive.ProtonDriveError, IndexError, ValueError) as e:
        say(error=str(e) or type(e).__name__)
        code = 1
    device = devices.status()
    if device is not None:
        say(status=devices._as_dict(device))  # What it has now, for the machine that asked
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
