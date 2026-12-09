"""A job another machine's interface runs on this one, over SSH (play.devices.remote()):

    python -m play.remote <action> [args...]

Each line it prints is JSON: {"progress": fraction or null, "text": ...} while it works, then
{"done": ...} or {"error": ..., "login": true when steamcmd has no login of the account}. Then
this machine's status is published again (play.devices.publish()), so every machine's row of it
says what it has now. Only this machine's library (paths.CLOUD_CONTENT) is touched, and only on
today's layout (on the one before, a game put in the library would be uploaded).

Actions:
  download <path>                Keep a game of Proton Drive here (play.proton_sync.download)
  steam <app id> <account> <platform folder> <folder name>   Install a Steam game (steamcmd)
  unsync <path>                  Take a game of Proton Drive off this machine (it stays in Proton Drive)
  delete <path>                  Delete a game this machine added (never one Proton Drive has)
  prepare <folder>               Make a hidden folder a copy goes in (play.devices.copy_to)
  finish <in the folder> <path>  The copy is complete: it gets its name
  publish                        Publish this machine's status
"""

import json
import os
import sys
import threading
from pathlib import Path

import paths
from play import devices, proton_sync, storage
from save import proton_drive


def say(**message):
    print(json.dumps(message, ensure_ascii=False), flush=True)


def _in_library(path: str, partial: bool = False) -> Path:
    """A game's path in this machine's library (its platform folder's entry), else refused."""
    resolved = Path(os.path.abspath(path))
    library = paths.CLOUD_CONTENT
    if not resolved.is_relative_to(library) or len(resolved.relative_to(library).parts) not in ((2, 3) if partial else (2,)):
        raise storage.JobError(f"Not a game of this machine's library: {path}")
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
        game = _in_library(rest[0])
        proton_sync.download(game, progress, cancel)
        return str(game)
    if action == "steam":
        app_id, account, platform, name = int(rest[0]), rest[1], rest[2], rest[3]
        dest = _in_library(str(paths.CLOUD_CONTENT / platform / name))
        storage.steam_install(app_id, dest, account, progress, cancel)
        return str(dest)
    if action == "unsync":
        game = _in_library(rest[0])
        proton_sync.unsync(game, progress, cancel)
        return str(game)
    if action == "delete":
        game = _in_library(rest[0])
        if proton_drive.in_cloud(proton_drive.rel(game)):
            raise storage.JobError(f"{game.name} is in Proton Drive: unsync it instead (deleting it would delete it everywhere)")
        storage.delete_game(game, progress)
        return str(game)
    if action == "prepare":
        folder = _in_library(rest[0], partial=True)
        if not folder.name.startswith("."):
            raise storage.JobError(f"Not a hidden folder: {folder}")
        storage._remove(folder)  # What an interrupted copy left: it starts again
        folder.mkdir(parents=True)
        return str(folder)
    if action == "finish":
        copy, dest = _in_library(rest[0], partial=True), _in_library(rest[1])
        if dest.exists():
            raise storage.JobError(f"Already there: {dest}")
        os.rename(copy, dest)
        copy.parent.rmdir()
        return str(dest)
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
