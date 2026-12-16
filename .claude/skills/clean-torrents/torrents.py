#!/usr/bin/env python3
"""List and tidy the downloads: qBittorrent's torrents (through its Web API) and Nicotine+'s music.

  list [--all] [--files N]   torrents not yet tagged `clean` (--all: every one), as JSON;
                             `on_disk` false: its files are not where qBittorrent expects them
  music [--all] [--files N]  album folders in the music folders not yet reviewed, as JSON
  apply PLAN.json [--dry-run] carry out a reviewed plan (format below), marking each entry reviewed
  mark HASH...               tag torrents `clean` without changing them
  unmark HASH...             take the tag away: they are listed again
  mark-music FOLDER...       record music folders as reviewed without changing them
  metadata [--apply]         metadata packs: list (--apply: copy) the files of the episodes on disk

A plan is a JSON list. A torrent entry names one torrent and only what changes:

  {"hash": "...",
   "name": "Example Show (Season 5)",                   # name shown in qBittorrent
   "location": "/home/max/Videos/Series",               # moves the files on disk
   "folders": [["Old root", "New root"]],               # renames a folder inside the torrent
   "lift": ["New root/Game"],                           # moves a folder's content up one level
   "files": [["Old root/a.mkv", "New root/Season 05/Example Show S05E01.mkv"]],
   "skip": ["Old root/sample.mkv"],                     # do not download (before download only)
   "mark": true}                                        # tag `clean` (default true)

Paths in "folders", "files" and "skip" are relative to the save location, as `list` shows them.
Folders are renamed first, then lifted folders emptied into their parent, then files renamed;
each step uses the paths the previous ones left. A file's new path may
add folders (`zZzZz/...`). The move comes last.

A music entry names one album folder that no torrent owns (Nicotine+'s downloads):

  {"dir": "/home/max/Music/Example Album (2021-07-22)",
   "files": [["09 - Example Artist - A Track.flac", "09 - A Track.flac"]],
   "remove": ["cover.jpg", "rip.log"],                  # deletes files that aren't audio
   "to": "/home/max/Music/Example Artist/Example Album",
   "mark": true}                                        # record as reviewed (default true)

"files" and "remove" are relative to the folder: the extras are deleted, the files renamed, then
the folder moves to "to" (its new full path). Existing files are never overwritten; an audio file
is never deleted. A folder a torrent owns is refused: plan it
as that torrent.

The folders it works in are in private/clean_torrents/settings.json (gitignored; the format:
settings.example.json beside this file), as is the list of the music folders reviewed.

Only one login per run: qBittorrent bans 127.0.0.1 for a while after repeated bad logins.
"""

import argparse
import json
import re
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

WEBUI = "http://127.0.0.1:8085"
PASSWORD_FILE = Path("/run/user/1000/x86-64-setup-qbittorrent")
TAG = "clean"
# What is this library's own, not the tool's: gitignored, in the main checkout (a worktree has none)
PRIVATE = Path("/home/max/produce/x86-64_setup/private/clean_torrents")
SETTINGS = json.loads((PRIVATE / "settings.json").read_text()) if (PRIVATE / "settings.json").is_file() else {}
MUSIC_ROOTS = [Path(p) for p in SETTINGS.get("music", [])]
REVIEWED_MUSIC = PRIVATE / "reviewed-music.txt"
AUDIO = {".flac", ".mp3", ".m4a", ".ogg", ".opus", ".wav", ".aac", ".wma", ".alac", ".ape", ".wv"}
SETTLE_SECONDS = 600  # A folder changed more recently may still be receiving Nicotine+ files
# Metadata packs, for videos no online database knows (fan edits): one folder per show, named as the
# show's folder in the video library, laid out as it is (season folders, "<Show> S01E01.nfo",
# "-thumb.png"). Only what belongs to an episode on disk is copied in: a pack's files for missing
# episodes made Jellyfin list them as if they were there.
METADATA = Path(SETTINGS["metadata"]) if "metadata" in SETTINGS else None
WATCH = Path(SETTINGS["watch"]) if "watch" in SETTINGS else None
VIDEO = {".mkv", ".mp4", ".avi", ".m4v", ".webm"}


class Api:
    def __init__(self, required=True):
        self.ok = False
        if not PASSWORD_FILE.exists():
            if required:
                sys.exit("qBittorrent is not running on this machine (no web interface password file).")
            return
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())
        try:
            self.call("auth/login", username="admin", password=PASSWORD_FILE.read_text())
        except urllib.error.HTTPError as error:
            sys.exit(f"Login refused ({error.code}); do not retry: see the qBittorrent log.")
        except urllib.error.URLError as error:
            if required:
                sys.exit(f"qBittorrent's web interface does not answer: {error.reason}")
            return
        self.ok = True

    def call(self, path, **fields):
        data = urllib.parse.urlencode(fields).encode() if fields else None
        request = urllib.request.Request(f"{WEBUI}/api/v2/{path}", data, {"Referer": WEBUI})
        with self.opener.open(request, timeout=60) as response:
            return response.read().decode()

    def json(self, path, **fields):
        return json.loads(self.call(path, **fields))


def canonical(path):
    """The /persist spelling of a path is the same folder: use the usual one."""
    text = str(path)
    if text.startswith("/persist/home/max/"):
        text = text[len("/persist"):]
    return Path(text)


def describe(api, torrent, max_files):
    files = api.json("torrents/files", hash=torrent["hash"])
    shown = [{"index": f["index"], "path": f["name"], "size_mb": round(f["size"] / 2**20, 1)}
             for f in files[:max_files]]
    return {
        "hash": torrent["hash"],
        "name": torrent["name"],
        "save_path": torrent["save_path"],
        "content_path": torrent["content_path"],
        "on_disk": Path(torrent["content_path"]).exists(),
        "state": torrent["state"],
        "progress": round(torrent["progress"], 3),
        "size_gb": round(torrent["size"] / 2**30, 2),
        "added_on": torrent["added_on"],
        "tags": torrent["tags"],
        "file_count": len(files),
        "files": shown,
    }


def list_torrents(api, show_all, max_files):
    torrents = api.json("torrents/info")
    torrents.sort(key=lambda t: t["added_on"])
    if not show_all:
        torrents = [t for t in torrents if TAG not in [x.strip() for x in t["tags"].split(",")]]
    print(json.dumps([describe(api, t, max_files) for t in torrents], ensure_ascii=False, indent=1))


# Music


def torrent_paths(api):
    """Where torrents keep their files, or None when qBittorrent can't be asked."""
    if not api.ok:
        return None
    return [canonical(t["content_path"]) for t in api.json("torrents/info")]


def owner(path, owned):
    """The torrent folder that contains `path` or lies inside it, if any."""
    for content in owned:
        if path == content or content in path.parents or path in content.parents:
            return content
    return None


def reviewed():
    if not REVIEWED_MUSIC.exists():
        return set()
    return {Path(line) for line in REVIEWED_MUSIC.read_text().splitlines() if line.strip()}


def record_reviewed(paths):
    PRIVATE.mkdir(parents=True, exist_ok=True)
    known = reviewed()
    new = [str(canonical(p)) for p in paths if canonical(p) not in known]
    if new:
        with REVIEWED_MUSIC.open("a") as file:
            file.write("".join(line + "\n" for line in new))


def album_folders(root):
    """Folders that hold audio files themselves (an album, or loose tracks at the root)."""
    found = set()
    for path in root.rglob("*"):
        if path.is_file() and path.suffix.lower() in AUDIO:
            found.add(path.parent)
    return sorted(found)


def list_music(api, show_all, max_files):
    if not MUSIC_ROOTS:
        sys.exit(f'No "music" folders in {PRIVATE / "settings.json"} (format: settings.example.json).')
    owned = torrent_paths(api)
    done = reviewed()
    result = []
    for root in MUSIC_ROOTS:
        if not root.is_dir():
            continue
        for folder in album_folders(root):
            is_reviewed = folder in done or any(p in done for p in folder.parents)
            torrent = owner(folder, owned) if owned is not None else None
            if not show_all and (is_reviewed or torrent):
                continue
            files = sorted(p for p in folder.rglob("*") if p.is_file())
            newest = max((p.stat().st_mtime for p in files), default=folder.stat().st_mtime)
            result.append({
                "dir": str(folder),
                "root": str(root),
                "torrent": str(torrent) if torrent else (None if owned is not None else "unknown: qBittorrent not running"),
                "reviewed": is_reviewed,
                "minutes_since_last_change": round((time.time() - newest) / 60),
                "file_count": len(files),
                "files": [str(p.relative_to(folder)) for p in files[:max_files]],
            })
    print(json.dumps(result, ensure_ascii=False, indent=1))


def apply_music(entry, owned, dry_run):
    folder = canonical(Path(entry["dir"]))
    target = canonical(Path(entry.get("to", folder)))
    print(f"== {folder}")
    if not folder.is_dir():
        sys.exit("  No such folder. Stopped here.")
    if not any(folder == r or r in folder.parents for r in MUSIC_ROOTS):
        sys.exit("  Not in a music folder. Stopped here.")
    if owned is None and str(folder).startswith("/home/max/mnt/"):
        sys.exit("  qBittorrent isn't running, so it can't be told whether a torrent owns this. Stopped here.")
    torrent = owner(folder, owned or []) or owner(target, owned or [])
    if torrent:
        sys.exit(f"  The torrent at {torrent} owns this: plan it as that torrent. Stopped here.")
    files = [p for p in folder.rglob("*") if p.is_file()]
    newest = max((p.stat().st_mtime for p in files), default=0)
    if time.time() - newest < SETTLE_SECONDS:
        sys.exit("  Changed in the last 10 minutes: Nicotine+ may still be downloading into it. Stopped here.")
    removals = []
    for name in entry.get("remove", []):
        path = folder / name
        if not path.is_file() or path.suffix.lower() in AUDIO:
            sys.exit(f"  {name!r} is not a non-audio file of this folder: tracks are never deleted. Stopped here.")
        removals.append(path)
    renames = []
    for old, new in entry.get("files", []):
        source, destination = folder / old, folder / new
        if not source.is_file():
            sys.exit(f"  {old!r} is not a file of this folder. Stopped here.")
        if destination.exists():
            sys.exit(f"  {new!r} already exists. Stopped here.")
        renames.append((source, destination))
    if target != folder and target.exists():
        sys.exit(f"  {target} already exists. Stopped here.")
    for path in removals:
        print(f"  delete  {path.relative_to(folder)}")
        if not dry_run:
            path.unlink()
    for source, destination in renames:
        print(f"  file    {source.relative_to(folder)}  ->  {destination.relative_to(folder)}")
        if not dry_run:
            destination.parent.mkdir(parents=True, exist_ok=True)
            source.rename(destination)
    if target != folder:
        print(f"  move to {target}")
        if not dry_run:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(folder, target)
    if entry.get("mark", True):
        print("  recorded as reviewed")
        if not dry_run:
            record_reviewed([target])


def wait_renamed(api, torrent_hash, old_path, new_path, folder, timeout=600):
    """qBittorrent renames on disk in the background, file by file: wait until no file has the
    old path left, so a following rename inside the new one is not refused."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        names = [f["name"] for f in api.json("torrents/files", hash=torrent_hash)]
        if not any(n == old_path or (folder and n.startswith(old_path + "/")) for n in names):
            return
        time.sleep(0.5)
    sys.exit(f"  qBittorrent hasn't finished renaming to {new_path!r} after {timeout} s. Stopped here.")


def wait_stopped(api, torrent_hash, timeout=60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if api.json("torrents/info", hashes=torrent_hash)[0]["state"].startswith("stopped"):
            time.sleep(1)
            return
        time.sleep(0.5)
    sys.exit(f"  The torrent hasn't stopped after {timeout} s. Stopped here.")


def apply_plan(api, plan_path, dry_run):
    plan = json.loads(Path(plan_path).read_text())
    known = {t["hash"]: t for t in api.json("torrents/info")} if api.ok else {}
    for entry in plan:
        if "hash" in entry and entry["hash"] not in known:
            sys.exit(f"Unknown torrent {entry['hash']}" + ("" if api.ok else " (qBittorrent is not running)")
                     + ": nothing was changed.")
    if not dry_run and known:
        api.call("torrents/createTags", tags=TAG)
    owned = torrent_paths(api)
    for entry in plan:
        if "dir" in entry:
            apply_music(entry, owned, dry_run)
            continue
        h = entry["hash"]
        print(f"== {known[h]['name']}")
        files = {f["name"]: f["index"] for f in api.json("torrents/files", hash=h)}
        steps = []
        for old, new in entry.get("folders", []):
            steps.append((f"folder  {old}  ->  {new}", "torrents/renameFolder",
                          {"hash": h, "oldPath": old, "newPath": new}))
            files = {(new + p[len(old):] if p.startswith(old + "/") else p): i for p, i in files.items()}
        for folder in entry.get("lift", []):
            parent = folder.rsplit("/", 1)[0] if "/" in folder else ""
            inside = [p for p in files if p.startswith(folder + "/")]
            if not inside:
                sys.exit(f"  {folder!r} is not a folder of this torrent. Stopped here.")
            children = sorted({p[len(folder) + 1:].split("/")[0] for p in inside})
            for child in children:
                old, new = f"{folder}/{child}", f"{parent}/{child}" if parent else child
                if any(p == new or p.startswith(new + "/") for p in files):
                    sys.exit(f"  Lifting {folder!r}: {new!r} already exists. Stopped here.")
                is_dir = any(p.startswith(old + "/") for p in files)
                steps.append((f"lift    {old}  ->  {new}", "torrents/renameFolder" if is_dir else "torrents/renameFile",
                              {"hash": h, "oldPath": old, "newPath": new}))
                files = {(new + p[len(old):] if p == old or p.startswith(old + "/") else p): i for p, i in files.items()}
        for old, new in entry.get("files", []):
            if old not in files:
                sys.exit(f"  {old!r} is not a file of this torrent (after the folder renames). Stopped here.")
            steps.append((f"file    {old}  ->  {new}", "torrents/renameFile",
                          {"hash": h, "oldPath": old, "newPath": new}))
        skip = [files[p] for p in entry.get("skip", []) if p in files]
        if len(skip) != len(entry.get("skip", [])):
            sys.exit("  A file to skip is not in this torrent. Stopped here.")
        if skip:
            steps.append((f"skip    {len(skip)} file(s)", "torrents/filePrio",
                          {"hash": h, "id": "|".join(map(str, skip)), "priority": "0"}))
        if "name" in entry:
            steps.append((f"name    {entry['name']}", "torrents/rename", {"hash": h, "name": entry["name"]}))
        if "location" in entry:
            steps.append((f"move to {entry['location']}", "torrents/setLocation",
                          {"hashes": h, "location": entry["location"]}))
        if entry.get("mark", True):
            steps.append((f"tag     {TAG}", "torrents/addTags", {"hashes": h, "tags": TAG}))
        # qBittorrent crashed renaming the files of a seeding torrent (2026-12-06): a running
        # torrent is stopped for its renames and started again afterwards.
        renames = any(path in ("torrents/renameFolder", "torrents/renameFile") for _, path, _ in steps)
        if renames and not known[h]["state"].startswith("stopped"):
            steps.insert(0, ("stop    (for the renames)", "torrents/stop", {"hashes": h}))
            steps.append(("start   (it was running)", "torrents/start", {"hashes": h}))
        for label, path, fields in steps:
            print("  " + label)
            if not dry_run:
                try:
                    api.call(path, **fields)
                except urllib.error.HTTPError as error:
                    sys.exit(f"  refused ({error.code}: {error.read().decode()}). Stopped here.")
                if path == "torrents/stop":
                    wait_stopped(api, h)
                if path in ("torrents/renameFolder", "torrents/renameFile"):
                    wait_renamed(api, h, fields["oldPath"], fields["newPath"], folder=path.endswith("Folder"))
    if dry_run:
        print("(dry run: nothing changed)")
    else:
        print("Done. A torrent's move between drives continues in qBittorrent (state `moving`).")


def metadata(apply):
    """Copy each pack's files into its show's folder: the show's own files once the show has an
    episode, a season's once it has one, an episode's (its name up to SxxEyy) once it is there.
    An existing file is never overwritten."""
    if METADATA is None or WATCH is None:
        sys.exit(f'No "metadata" and "watch" folders in {PRIVATE / "settings.json"} (format: settings.example.json).')
    copies = []
    for pack in sorted(p for p in METADATA.iterdir() if p.is_dir()):
        shows = [d for d in WATCH.glob(f"*/{pack.name}") if d.is_dir()]
        if len(shows) != 1:
            print(f"{pack.name}: {'no' if not shows else 'more than one'} show folder of that name: skipped")
            continue
        show = shows[0]
        def videos(folder):
            return {f.stem for f in folder.iterdir() if f.suffix.lower() in VIDEO} if folder.is_dir() else set()
        seasons = {d.name: videos(show / d.name) for d in pack.iterdir() if d.is_dir()}
        if not any(seasons.values()):
            continue
        for item in sorted(pack.iterdir()):
            if item.is_file():
                copies.append((item, show / item.name))
            elif seasons.get(item.name):
                have = seasons[item.name]
                for f in sorted(item.iterdir()):
                    if not f.is_file():
                        continue
                    episode = re.match(r"^(.* S\d+E\d+(?:-E\d+)?)(?=[.-])", f.name)
                    if episode is None or episode[1] in have:
                        copies.append((f, show / item.name / f.name))
    copies = [(a, b) for a, b in copies if not b.exists()]
    for source, dest in copies:
        print(f"  {dest}")
        if apply:
            shutil.copy2(source, dest)
    print(f"{len(copies)} file(s) {'copied' if apply else 'to copy (--apply copies them)'}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("list", "music"):
        p = sub.add_parser(name)
        p.add_argument("--all", action="store_true")
        p.add_argument("--files", type=int, default=40, help="files shown per entry (default 40)")
    p = sub.add_parser("apply")
    p.add_argument("plan")
    p.add_argument("--dry-run", action="store_true")
    for name in ("mark", "unmark"):
        p = sub.add_parser(name)
        p.add_argument("hashes", nargs="+")
    p = sub.add_parser("metadata")
    p.add_argument("--apply", action="store_true")
    p = sub.add_parser("mark-music")
    p.add_argument("folders", nargs="+")
    args = parser.parse_args()

    if args.command == "metadata":
        metadata(args.apply)
        return
    if args.command == "mark-music":
        record_reviewed([Path(f) for f in args.folders])
        return
    api = Api(required=args.command in ("list", "mark", "unmark"))
    if args.command == "list":
        list_torrents(api, args.all, args.files)
    elif args.command == "music":
        list_music(api, args.all, args.files)
    elif args.command == "apply":
        apply_plan(api, args.plan, args.dry_run)
    elif args.command == "mark":
        api.call("torrents/createTags", tags=TAG)
        api.call("torrents/addTags", hashes="|".join(args.hashes), tags=TAG)
    else:
        api.call("torrents/removeTags", hashes="|".join(args.hashes), tags=TAG)


if __name__ == "__main__":
    main()
