#!/usr/bin/python
"""Every Dolby Atmos album Nicotine+ shares, shared once more under a name that says so.

Soulseek searches match the words of a shared file's path, nothing in the file: an Atmos album
whose folders don't say "Dolby Atmos" is never found by a search for it. Nicotine+ gives each
shared folder a name of its own, the first part of the paths others see, and lets a folder
inside a share be shared too: each Atmos album found in the folders shared publicly is added
as a share named "<Artist> - <Album> [Dolby Atmos]", the folders on disk left as they are.
(Searched for by its name, such an album then shows twice: inside the library's share and as
its own.)

Run by the launcher (config/app/Nicotine+/Nicotine+.sh) before Nicotine+ starts, with its
config file: the shares named so are this script's, made again from what is on disk each time
(an album gone, its share goes); the others are the user's, kept as they are. Nothing is
written while Nicotine+ runs: it writes its own shares back when it quits. An album is Atmos
when its first track's audio says so (ffprobe: E-AC-3 or TrueHD "+ Dolby Atmos"), looked at
once and remembered by the file's size and time (CACHE). An album saved in both Atmos and lossless
shares one folder (`01. Title.flac` beside `01. Title.m4a`): the first track of each file type is
looked at, and one Atmos is enough.
"""

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

SUFFIX = " [Dolby Atmos]"
AUDIO = {".flac", ".m4a", ".mka", ".mp4", ".ec3", ".eac3", ".ac3", ".thd", ".mlp", ".wav", ".mp3", ".ogg", ".opus"}
CACHE = Path("/home/max/app/Nicotine+/atmos-shares.json")  # Track path -> [size, mtime ns, Atmos?]
NICOTINE = ["/usr/bin/python", "/usr/bin/nicotine"]


def profile(track: Path) -> str:
    """Its first audio stream's codec and profile, as ffprobe gives them ("" when it can't)."""
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=codec_name,profile",
             "-of", "default=noprint_wrappers=1:nokey=1", str(track)],
            capture_output=True, text=True, timeout=30, check=False).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return " ".join(out.split())


def is_atmos(track: Path, cache: dict) -> bool:
    st = track.stat()
    seen = cache.get(str(track))
    if seen and seen[:2] == [st.st_size, st.st_mtime_ns]:
        return seen[2]
    atmos = "dolby atmos" in profile(track).lower()
    cache[str(track)] = [st.st_size, st.st_mtime_ns, atmos]
    return atmos


def atmos_albums(root: Path, cache: dict) -> list[Path]:
    """The folders under root holding audio tracks, the first of one file type at least Atmos."""
    found = []
    for folder, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        tracks = sorted(f for f in files if Path(f).suffix.lower() in AUDIO and not f.startswith("."))
        firsts = {}
        for track in tracks:
            firsts.setdefault(Path(track).suffix.lower(), track)
        if any(is_atmos(Path(folder) / track, cache) for track in firsts.values()):
            found.append(Path(folder))
    return found


def share_name(root: Path, album: Path) -> str:
    """"<Artist> - <Album> [Dolby Atmos]" (an album at the top of the share: "<Album> [...]")."""
    parts = album.relative_to(root).parts[-2:]
    return " - ".join(parts).replace("/", "_").replace("\\", "_") + SUFFIX


def atmos_shares(shared: list, cache: dict) -> list:
    """The shares: the user's as they are, then one for each Atmos album in them."""
    own = [s for s in shared if not s[0].endswith(SUFFIX)]
    names = {s[0] for s in own}
    added = []
    for root_name, root_path, *_ in own:
        root = Path(root_path)
        if not root.is_dir():
            continue
        for album in atmos_albums(root, cache):
            if album == root:
                continue  # The share itself
            name, counter = share_name(root, album), 1
            while name in names:
                counter += 1
                name = f"{share_name(root, album).removesuffix(SUFFIX)} {counter}{SUFFIX}"
            names.add(name)
            added.append((name, str(album)))
    return own + sorted(added)


def nicotine_running(proc: Path = Path("/proc")) -> bool:
    for cmdline in proc.glob("[0-9]*/cmdline"):
        try:
            if cmdline.read_bytes().split(b"\0")[:2] == [part.encode() for part in NICOTINE]:
                return True
        except OSError:
            continue
    return False


def update(config: Path, cache_path: Path = CACHE) -> bool:
    """Put the Atmos shares in Nicotine+'s config file; True when it changed."""
    lines = config.read_text(encoding="utf-8").splitlines(keepends=True)
    section, at = None, None
    for index, line in enumerate(lines):
        if line.startswith("["):
            section = line.strip()
        elif section == "[transfers]" and line.split("=", 1)[0].strip() == "shared":
            at = index
            break
    if at is None:
        return False  # Nothing shared yet
    shared = [tuple(s) for s in ast.literal_eval(lines[at].split("=", 1)[1].strip())]
    try:
        cache = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cache = {}
    wanted = atmos_shares(shared, cache)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(cache, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    if wanted == shared:
        return False
    lines[at] = f"shared = {wanted!r}\n"
    tmp = config.with_name(f".{config.name}.tmp")
    tmp.write_text("".join(lines), encoding="utf-8")
    os.replace(tmp, config)
    return True


def main(argv: list[str]) -> int:
    config = Path(argv[1])
    if not config.is_file() or nicotine_running():
        return 0
    if update(config):
        print("Nicotine+: the Dolby Atmos albums' shares were updated")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
