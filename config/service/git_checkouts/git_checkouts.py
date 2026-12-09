#!/usr/bin/env python3
"""Git checkouts in Proton Drive get their .git back on every machine.

Proton Drive never syncs a .git folder (its ignore list), never keeps an
executable bit and does not sync symbolic links (an older client uploaded what
a link pointed to instead). A checkout in Proton Drive's folders therefore
arrives without .git after a reinstall, or when its folder is ticked in the
selection on another machine. As soon as Choose files or the selection brings a folder here, and once Proton Drive
is ready (at login), as the user (their git, their
SSH keys), this script:

1. restores: for each checkout some machine recorded (all of
   private/secrets/git_remotes/*.json) whose folder is here without .git, clones its
   remote with no files into ~/.cache, moves that .git in and sets the index to
   the branch's commit, the files untouched. Then it repairs what Proton Drive
   did, nothing else:
   - a file whose only difference is the executable bit is checked out again;
   - a symbolic link git has that is missing here, or is a regular file here
     with the content of the link's target in the checkout (what an older
     client uploaded), becomes the link again.
   Any other difference is a change made here (one not pushed, say): it stays,
   logged as "local changes kept". A folder that has a .git is never touched.
   A remote that can't be reached is tried again at the next run.
2. records: this machine's checkouts (a folder with a .git directory and a
   remote) go into private/secrets/git_remotes/<host>.json: {path in Proton Drive:
   {"url", "remote", "branch"}}, the remote being the current branch's
   upstream remote, else "origin". One file per machine: no two machines write
   the same file. An entry stays when its folder leaves this machine (unticked
   in the selection), so that ticking it again anywhere brings .git back; it
   goes when the path is gone from Proton Drive itself (the client's
   remote_nodes table no longer lists it, its parent still listed).

Restoring comes first: a fresh install records nothing it has not restored.
A checkout inside another one (a .git directory in a folder of a checkout) is
a checkout of its own, restored after the outer one, and only when the outer
one tracks no file in it. A submodule (a .git file) is not recorded.
"""

import fcntl
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

CONFIG = Path("/etc/x86-64-setup/git-checkouts")
HOME = Path.home()
FOLDER = HOME  # Proton Drive's folder, of which only SYNC_ONLY's folders sync
# Its top-level folders that sync (the session's environment: environment.d)
SYNC_ONLY = [name for name in os.environ.get("PROTONDRIVE_SYNC_ONLY", "").split(",") if name.strip()]
INDEX = HOME / "app/Proton Drive/data/sync-state.sqlite"  # The Proton Drive client's own
CACHE = HOME / ".cache/x86-64-setup-git-checkouts"
SKIPPED = {".git", "node_modules"}  # Neither is in Proton Drive
INCOMPLETE = "x86-64-setup-restoring"  # In a .git this script is still putting in place
SYMLINK = "120000"
NETWORK_TIMEOUT_S = 1800


def log(message: str) -> None:
    print(message, flush=True)


def git(directory: Path, *args: str, check: bool = True, timeout: float | None = None) -> str:
    environment = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "SSH_ASKPASS_REQUIRE": "never"}
    result = subprocess.run(
        ["git", "-C", str(directory), "--literal-pathspecs", *args],
        capture_output=True, text=True, env=environment, timeout=timeout,
    )
    if check and result.returncode != 0:
        raise subprocess.CalledProcessError(result.returncode, result.args, result.stdout, result.stderr)
    return result.stdout


# Record

def checkouts(folder: Path, only: list[str] | None = None) -> list[Path]:
    """Folders under `folder` (in its top-level folders `only`, when given) with a .git
    directory, links never followed."""
    found = []
    tops = [folder / name.strip() for name in only] if only else [folder]
    for directory, names, _files in (step for top in tops if top.is_dir() for step in os.walk(top)):
        here = Path(directory)
        if here != folder and (here / ".git").is_dir() and not (here / ".git").is_symlink():
            found.append(here)
        names[:] = sorted(n for n in names if n not in SKIPPED and not (here / n).is_symlink())
    return found


def describe(checkout: Path) -> dict | None:
    """Its remote and branch, or None without a remote."""
    branch = git(checkout, "symbolic-ref", "--quiet", "--short", "HEAD", check=False).strip() or None
    remote = ""
    if branch:
        remote = git(checkout, "config", "--get", f"branch.{branch}.remote", check=False).strip()
    if not remote or remote == ".":
        remote = "origin"
    url = git(checkout, "config", "--get", f"remote.{remote}.url", check=False).strip()
    if not url:
        return None
    return {"url": url, "remote": remote, "branch": branch}


def in_proton_drive(index: Path) -> set[str] | None:
    """Every path in Proton Drive, from the client's database; None when it can't be read."""
    try:
        db = sqlite3.connect(f"{index.as_uri()}?mode=ro", uri=True, timeout=30)
        try:
            paths = {row[0] for row in db.execute("SELECT relPath FROM remote_nodes")}
        finally:
            db.close()
    except (sqlite3.Error, OSError, ValueError):
        return None
    return paths or None  # An empty table is a client that has not listed anything yet


def gone(path: str, listed: set[str] | None) -> bool:
    """The path is no longer in Proton Drive: its parent is listed, it isn't."""
    if listed is None or path in listed:
        return False
    parent = path.rpartition("/")[0]
    return parent in listed


def write_json(path: Path, data: dict) -> bool:
    """Write `data` when it differs from what `path` holds; True if written."""
    text = json.dumps(data, indent=1, sort_keys=True) + "\n"
    try:
        if path.read_text() == text:
            return False
    except (OSError, UnicodeDecodeError):
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, prefix=f".{path.name}.", delete=False) as handle:
        handle.write(text)
        temporary = Path(handle.name)
    os.replace(temporary, path)
    return True


def read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def links_as_links(checkout: Path, path: str) -> None:
    """A checkout whose git writes symbolic links as text files of their targets (core.symlinks false: what a clone
    onto a filesystem without links sets, and Proton Drive then syncs them so) writes them as links again: the setting
    goes, and each link that is a text file of exactly its target here becomes the link. Any other file at a link's
    place is someone's, and stays."""
    if git(checkout, "config", "--local", "--get", "core.symlinks", check=False).strip() != "false":
        return
    git(checkout, "config", "--local", "--unset-all", "core.symlinks")
    fixed = []
    for name, (mode, target) in head_entries(checkout).items():
        on_disk = checkout / name
        if mode != SYMLINK or on_disk.is_symlink():
            continue
        if not os.path.lexists(on_disk) or (on_disk.is_file() and on_disk.read_bytes() == blob(checkout, target)):
            if os.path.lexists(on_disk):
                on_disk.unlink()
            fixed.append(name)
    if fixed:
        subprocess.run(
            ["git", "-C", str(checkout), "--literal-pathspecs", "checkout", "--pathspec-from-file=-",
             "--pathspec-file-nul"],
            input="\0".join(fixed), text=True, capture_output=True, check=True,
        )
        log(f"{path}: links written as text files are links again: {', '.join(fixed)}")


def record(folder: Path, records: Path, host: str, index: Path) -> None:
    own = records / f"{host}.json"
    entries = {path: entry for path, entry in read_json(own).items() if isinstance(entry, dict)}
    listed = in_proton_drive(index)
    here = {}
    for checkout in checkouts(folder, SYNC_ONLY):
        path = checkout.relative_to(folder).as_posix()
        try:
            links_as_links(checkout, path)
        except (subprocess.CalledProcessError, OSError) as error:
            log(f"{path}: its links not made links again: {error}")
        if listed is None or path in listed:  # Not one Proton Drive syncs (an ignored folder's): not its to restore
            here[path] = describe(checkout)
    result = {}
    for path in sorted(set(entries) | set(here)):
        if path in here:
            if here[path] is not None:
                result[path] = here[path]
        elif not gone(path, listed):
            result[path] = entries[path]
    if write_json(own, result):
        log(f"Recorded {len(result)} checkouts in {own}")


# Restore

def wanted(records: Path) -> dict[str, dict]:
    """Every machine's records merged; a path two machines give different remotes is left out."""
    merged: dict[str, dict] = {}
    conflicting: set[str] = set()
    for file in sorted(records.glob("*.json")):
        for path, entry in read_json(file).items():
            if not isinstance(entry, dict) or not isinstance(entry.get("url"), str):
                continue
            if path not in merged:
                merged[path] = dict(entry)
            elif merged[path]["url"] != entry["url"]:
                conflicting.add(path)
            else:
                if merged[path].get("branch") != entry.get("branch"):
                    merged[path]["branch"] = None  # The remote's default branch
                if merged[path].get("remote") != entry.get("remote"):
                    merged[path]["remote"] = "origin"
    for path in sorted(conflicting):
        log(f"{path}: the machines record different remotes, skipped")
        del merged[path]
    return merged


def safe(path: str) -> bool:
    parts = path.split("/")
    return bool(path) and not path.startswith("/") and all(p not in ("", ".", "..", ".git") for p in parts)


def tracked_by_outer(folder: Path, path: str) -> bool:
    """A checkout around `path` (with a .git) tracks a file in it."""
    parts = path.split("/")
    for depth in range(len(parts) - 1, 0, -1):
        outer = folder.joinpath(*parts[:depth])
        if (outer / ".git").exists():
            inner = "/".join(parts[depth:])
            return bool(git(outer, "ls-files", "--", inner, check=False).strip())
    return False


def clone(entry: dict, stage: Path) -> Path:
    """A clone without files in `stage`, on the recorded branch when the remote has it; its .git."""
    git(stage, "clone", "--quiet", "--no-checkout", "--origin", entry.get("remote") or "origin",
        entry["url"], "clone", timeout=NETWORK_TIMEOUT_S)
    repository = stage / "clone"
    branch, remote = entry.get("branch"), entry.get("remote") or "origin"
    if branch and git(repository, "rev-parse", "--abbrev-ref", "HEAD").strip() != branch:
        if git(repository, "rev-parse", "--verify", "--quiet", f"refs/remotes/{remote}/{branch}", check=False):
            git(repository, "branch", "--quiet", "--track", branch, f"{remote}/{branch}")
            git(repository, "symbolic-ref", "HEAD", f"refs/heads/{branch}")
        else:
            log(f"{entry['url']}: no branch {branch}, the default branch is used")
    return repository / ".git"


def put_in_place(source: Path, checkout: Path) -> None:
    """Move .git in, marked as incomplete until repaired (a rename when on one filesystem)."""
    (source / INCOMPLETE).touch()
    target = checkout / ".git"
    if source.stat().st_dev == checkout.stat().st_dev:
        os.rename(source, target)
    else:
        target.mkdir()
        (target / INCOMPLETE).touch()
        shutil.copytree(source, target, symlinks=True, dirs_exist_ok=True)


def head_entries(checkout: Path, path: str | None = None) -> dict[str, tuple[str, str]]:
    """{path: (mode, blob)} of the files in HEAD, or of `path` alone."""
    output = git(checkout, "ls-tree", "-r", "-z", "HEAD", *(["--", path] if path else []))
    entries = {}
    for line in output.split("\0"):
        if line:
            meta, _, path = line.partition("\t")
            mode, _kind, blob = meta.split()
            entries[path] = (mode, blob)
    return entries


def blob(checkout: Path, name: str) -> bytes:
    return subprocess.run(["git", "-C", str(checkout), "cat-file", "blob", name],
                          capture_output=True, check=True).stdout


def link_target_content(checkout: Path, path: str) -> list[bytes]:
    """What the link at `path` points to in the checkout, links in HEAD followed: the file here and in HEAD."""
    for _hop in range(40):
        entry = head_entries(checkout, path).get(path)
        if entry is None:
            break
        mode, name = entry
        if mode != SYMLINK:
            contents = [blob(checkout, name)]
            if (checkout / path).is_file() and not (checkout / path).is_symlink():
                contents.append((checkout / path).read_bytes())
            return contents
        target = blob(checkout, name).decode(errors="surrogateescape")
        if target.startswith("/"):
            return []
        resolved = os.path.normpath(os.path.join(os.path.dirname(path), target))
        if resolved == ".." or resolved.startswith("../"):
            return []
        path = resolved
    if (checkout / path).is_file() and not (checkout / path).is_symlink():
        return [(checkout / path).read_bytes()]
    return []


def repair(checkout: Path) -> tuple[list[str], list[str]]:
    """Undo what Proton Drive changed; (repaired, kept) paths."""
    changes = git(checkout, "diff", "--no-renames", "--name-status", "-z").split("\0")
    statuses = dict(zip(changes[1::2], changes[0::2]))  # NUL-separated: status, path, status, path...
    content = set(filter(None, git(checkout, "-c", "core.fileMode=false", "diff", "--name-only", "-z").split("\0")))
    modes = head_entries(checkout) if statuses else {}
    repaired, kept = [], []
    for path, status in sorted(statuses.items()):
        on_disk = checkout / path
        mode = modes.get(path, ("", ""))[0]
        if status == "M" and path not in content and mode != SYMLINK:
            repaired.append(path)  # The executable bit, nothing else
        elif mode == SYMLINK and status == "D" and not os.path.lexists(on_disk):
            repaired.append(path)
        elif (mode == SYMLINK and status == "T" and on_disk.is_file() and not on_disk.is_symlink()
              and on_disk.read_bytes() in link_target_content(checkout, path)):
            on_disk.unlink()
            repaired.append(path)
        else:
            kept.append(path)
    if repaired:
        subprocess.run(
            ["git", "-C", str(checkout), "--literal-pathspecs", "checkout", "--pathspec-from-file=-",
             "--pathspec-file-nul"],
            input="\0".join(repaired), text=True, capture_output=True, check=True,
        )
    return repaired, kept


def restore_one(folder: Path, path: str, entry: dict, cache: Path) -> None:
    checkout = folder / path
    marker = checkout / ".git" / INCOMPLETE
    if marker.exists():
        log(f"{path}: an interrupted restore is started again")
        shutil.rmtree(checkout / ".git")
    if os.path.lexists(checkout / ".git") or tracked_by_outer(folder, path):
        return
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cache) as temporary:
        try:
            source = clone(entry, Path(temporary))
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
            reason = (getattr(error, "stderr", "") or "").strip().splitlines()
            log(f"{path}: {entry['url']} can't be cloned, tried again next time: {reason[-1] if reason else error}")
            return
        put_in_place(source, checkout)
    git(checkout, "reset", "--quiet")
    repaired, kept = repair(checkout)
    marker.unlink()
    log(f"{path}: .git restored from {entry['url']}, {len(repaired)} files repaired")
    for kept_path in kept:
        log(f"{path}: local changes kept: {kept_path}")


def restore(folder: Path, records: Path, cache: Path) -> None:
    entries = wanted(records)
    # Outer checkouts first: a nested one depends on what the outer one tracks
    for path in sorted(entries, key=lambda p: (p.count("/"), p)):
        if not safe(path):
            log(f"{path!r}: not a path in Proton Drive, skipped")
            continue
        checkout = folder / path
        if checkout.is_symlink() or not checkout.is_dir():
            continue
        if os.path.lexists(checkout / ".git") and not (checkout / ".git" / INCOMPLETE).exists():
            continue
        try:
            restore_one(folder, path, entries[path], cache)
        except (subprocess.CalledProcessError, OSError) as error:
            log(f"{path}: not restored: {error}")


def main() -> int:
    records = Path(json.loads(CONFIG.read_text())["records"])
    if not FOLDER.is_dir() or not records.parent.is_dir():
        log(f"{FOLDER} or {records.parent} isn't there: Proton Drive is not ready")
        return 0
    host = Path("/etc/hostname").read_text().strip()
    CACHE.mkdir(parents=True, exist_ok=True)
    with open(CACHE / "lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        restore(FOLDER, records, CACHE)
        record(FOLDER, records, host, INDEX)
    return 0


if __name__ == "__main__":
    sys.exit(main())
