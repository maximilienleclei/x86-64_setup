"""A job another machine's interface runs on this one, over SSH (play.devices.remote()):

    python -m play.remote <action> [args...]

Each line it prints is JSON: {"progress": fraction or null, "text": ...} while it works, then
{"done": ...} or {"error": ..., "login": true when steamcmd has no login of the account}. Then
this machine's status is published again (play.devices.publish()), so every machine's rows of it
say what it has now. Only games in this machine's platform folders are touched (its library,
paths.CLOUD_CONTENT, and its drives' that are plugged in), and only on today's layout (on the one
before, a game put in the library would be uploaded).

Actions:
  download <path>                Keep a game of Proton Drive here (play.proton_sync.download; library only)
  steam <app id> <account> <path>   Install a Steam game there (steamcmd)
  unsync <path>                  Take a game of Proton Drive off this machine (it stays in Proton Drive; library only)
  delete <path>                  Delete a game (never one Proton Drive has)
  prepare <folder>               Make a hidden folder a copy goes in (play.devices.copy_to)
  finish <in the folder> <path>  The copy is complete: it gets its name
  forget-login <account>         Drop steamcmd's saved login of an account (the login terminal then asks the password)
  publish                        Publish this machine's status
"""

import json
import os
import sys
import threading
from pathlib import Path

import paths
from play import devices, proton_sync, scan, storage
from save import proton_drive


def say(**message):
    print(json.dumps(message, ensure_ascii=False), flush=True)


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
    cancel = threading.Event()
    if action == "download":
        game = _game(rest[0], library=True)
        proton_sync.download(game, progress, cancel)
        return str(game)
    if action == "steam":
        app_id, account = int(rest[0]), rest[1]
        dest = _game(rest[2])
        storage.steam_install(app_id, dest, account, progress, cancel)
        return str(dest)
    if action == "unsync":
        game = _game(rest[0], library=True)
        proton_sync.unsync(game, progress, cancel)
        return str(game)
    if action == "delete":
        game = _game(rest[0])
        if game.is_relative_to(paths.CLOUD_CONTENT) and proton_drive.in_cloud(proton_drive.rel(game)):
            raise storage.JobError(f"{game.name} is in Proton Drive: unsync it instead (deleting it would delete it everywhere)")
        storage.delete_game(game, progress)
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
    if action == "forget-login":
        storage.forget_login(rest[0])
        return ""
    if action == "publish":
        return ""
    raise storage.JobError(f"No such action: {action}")


def main(args: list[str]) -> int:
    code = 0
    try:
        say(done=run(args))
    except storage.NotLoggedIn as e:
        say(error=str(e), login=True)
        code = 3
    except (storage.JobError, proton_drive.ProtonDriveError, IndexError, ValueError) as e:
        say(error=str(e) or type(e).__name__)
        code = 1
    device = devices.publish()
    if device is not None:
        say(status=devices._as_dict(device))  # What it has now, for the machine that asked
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
