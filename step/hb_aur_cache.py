"""Skip source preparation when an unchanged AUR recipe has a verified binary."""

import hashlib
import json
import logging
import shlex
import urllib.parse
import urllib.request
from pathlib import Path

from util.shell import build_path, chroot

logger = logging.getLogger(__name__)
_RELEASES = {
    "rpcs3-bin": "https://api.github.com/repos/RPCS3/rpcs3-binaries-linux/releases/latest",
    "shadps4-qtlauncher-pre-release-bin": "https://api.github.com/repos/shadps4-emu/shadps4-qtlauncher/releases",
}


def _json(url):
    request = urllib.request.Request(url, headers={"User-Agent": "x86-64-setup-cache"})
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.load(response)


def _fingerprint(info):
    """Track recipe changes, plus upstream releases for dynamic binary recipes."""
    identity = {key: info.get(key) for key in (
        "Name", "PackageBase", "Version", "LastModified", "Depends", "Provides",
    )}
    name = info["Name"]
    if name in _RELEASES:
        release = _json(_RELEASES[name])
        if name == "shadps4-qtlauncher-pre-release-bin":
            release = next(item for item in release if item["prerelease"])
        identity["release"] = {
            key: release[key] for key in ("id", "tag_name", "published_at")
        }
        identity["assets"] = [
            {key: asset.get(key) for key in ("id", "name", "size", "updated_at", "digest")}
            for asset in release["assets"]
        ]
    return hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _renamed_state(cache: Path, name: str) -> Path:
    """The cache's state file x86-64-setup-<name>; one written before the repo's
    rename (arch-setup-<name>) is renamed first, so the cache is still a hit.
    (Remove once every machine has built after the rename.)"""
    state = cache / f"x86-64-setup-{name}"
    old = cache / f"arch-setup-{name}"
    if not state.exists() and old.exists():
        old.replace(state)
    return state


def _hit(cache, fingerprint, name):
    try:
        state = json.loads(_renamed_state(cache, f"{name}.json").read_text())
        filename = state["archive"]
        if Path(filename).name != filename or state["fingerprint"] != fingerprint:
            return None
        archive = cache / filename
        if _digest(archive) != state["sha256"]:
            return None
        return archive
    except (OSError, ValueError, KeyError, TypeError):
        return None


def install_with_cache(packages, username, install):
    candidates = [p for p in packages if p in ("apollo", "cubeb") or p.endswith("-bin")]
    if not candidates:
        install(packages, username)
        return

    # Do not override packages supplied by enabled binary repositories.
    repositories = chroot("pacman -Slq", check=False)
    if repositories.returncode != 0:
        install(packages, username)
        return
    repository_names = set(repositories.output.split())
    candidates = [p for p in candidates if p not in repository_names]
    if not candidates:
        install(packages, username)
        return
    try:
        query = urllib.parse.urlencode([("arg[]", name) for name in candidates])
        response = _json("https://aur.archlinux.org/rpc/v5/info?" + query)
        infos = {info["Name"]: info for info in response["results"]}
    except (OSError, ValueError, KeyError, TypeError):
        logger.warning("AUR metadata unavailable; using normal Paru installation")
        install(packages, username)
        return

    plans = {}
    hits = {}
    for name in candidates:
        try:
            info = infos[name]
            base = info["PackageBase"]
            if not isinstance(base, str) or Path(base).name != base or base in (".", ".."):
                continue
            target = Path(f"/home/{username}/.cache/paru/clone") / base
            cache = build_path(str(target))
            fingerprint = _fingerprint(info)
            plans[name] = (target, cache, fingerprint)
            archive = _hit(cache, fingerprint, name)
            if archive:
                path = str(target / archive.name)
                metadata = chroot(f"pacman -Qp {shlex.quote(path)}", check=False)
                if metadata.returncode == 0 and metadata.output.split()[0] == name:
                    hits[name] = path
        except (OSError, ValueError, KeyError, TypeError, StopIteration, IndexError):
            logger.warning("Cannot validate %s cache; using Paru", name)

    remaining = [name for name in packages if name not in hits]
    if remaining:
        install(remaining, username)
    if hits:
        logger.info("Installing cached AUR binaries without source preparation: %s", ", ".join(hits))
        result = chroot(
            "pacman -U --noconfirm " + " ".join(shlex.quote(path) for path in hits.values()),
            check=False,
        )
        if result.returncode:
            # Missing AUR runtime dependencies or changed ABI requirements need
            # Paru's dependency solver. Never ignore a failed installation.
            logger.warning("Cached transaction failed; falling back to Paru")
            install(list(hits), username)

    for name, (target, cache, fingerprint) in plans.items():
        result = chroot(f"pacman -Q {shlex.quote(name)}", check=False)
        fields = result.output.split()
        if result.returncode or len(fields) != 2 or fields[0] != name:
            continue
        # Package filenames omit the epoch; pacman's metadata does not.
        version = fields[1].split(":", 1)[-1]
        archives = [p for p in cache.glob(f"{name}-{version}-*.pkg.tar.*") if not p.name.endswith(".sig")]
        if len(archives) != 1:
            continue
        archive = archives[0]
        result = chroot(f"pacman -Qp {shlex.quote(str(target / archive.name))}", check=False)
        if result.returncode or result.output.split() != fields:
            continue
        try:
            state = {"fingerprint": fingerprint, "archive": archive.name, "sha256": _digest(archive)}
            temporary = cache / f"x86-64-setup-{name}.json.tmp"
            temporary.write_text(json.dumps(state) + "\n")
            temporary.replace(cache / f"x86-64-setup-{name}.json")
        except OSError:
            logger.warning("Could not record %s cache; installation succeeded", name)
