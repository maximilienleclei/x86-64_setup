"""Build packages from their project's own newest release, without the AUR.

A recipe (``package/<name>/`` next to what it is for) with an ``upstream.toml`` names where its files
come from, and its ``PKGBUILD.in`` installs them. At each build this step asks
the project for its newest release, downloads the files, checks them against
the checksums GitHub publishes (a Forgejo server publishes none), and builds the package with ``makepkg``
(``util/local_package.py``). Nobody has to change a version by hand.

``upstream.toml``::

    github = "owner/repository"   # Its newest release; leave out for plain URLs
    branch = "master"             # Instead of a release, the newest commit of this branch (a project
                                  # that publishes none): versioned by its date, files by path only
    forgejo = "host/owner/repository"  # The same from a Forgejo (or Gitea) server
    prerelease = true             # The newest pre-release instead (optional)
    version = '...'               # Regular expression with a "version" group,
                                  # read from the first asset's name; default:
                                  # the release's tag
    [files]                       # Local name in the recipe -> where it comes from
    "app.zip" = { asset = '...' }               # The release's asset matching this regular expression
    "app.desktop" = { path = "dist/app.desktop" }  # The repository's file at the release's tag
    "tool.tar.gz" = { url = "https://..." }     # A fixed URL that always serves the newest file

``PKGBUILD.in`` is a PKGBUILD whose ``@PKGVER@`` becomes the version and
``@SOURCES@`` the ``source`` and ``sha256sums`` arrays, one entry per file.

A package is built again only when the release changes (or the recipe does);
the built package is kept in the persisted Paru cache. When the project can't
be reached, the release last built is installed again.
"""

import hashlib
import json
import logging
import re
import shutil
import time
import tomllib
import urllib.request
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from pathlib import Path

from util.local_package import archive_path, fingerprint, install_local_package, recipe
from util.shell import build_path, chroot

logger = logging.getLogger(__name__)

_ATTEMPTS = 3
_TIMEOUT = 300  # Seconds; WeChat's package is over 200 MB
_USER_AGENT = "x86-64-setup"


@dataclass(frozen=True)
class Source:
    """One file of a release: where to download it, and its checksum when published."""

    url: str
    sha256: str | None


@dataclass(frozen=True)
class Release:
    version: str
    sources: dict[str, Source]
    #: What changes when the project publishes a new file (key of the build cache).
    identity: dict


def upstream_packages(packages: list[str]) -> list[str]:
    """The packages of ``packages`` built by this step (their recipe has an ``upstream.toml``)."""
    return [p for p in packages if (recipe(p) / "upstream.toml").is_file()]


def _request(url: str, method: str = "GET") -> urllib.request.Request:
    return urllib.request.Request(url, method=method, headers={"User-Agent": _USER_AGENT})


def _open(url: str, method: str = "GET"):
    for attempt in range(1, _ATTEMPTS + 1):
        try:
            return urllib.request.urlopen(_request(url, method), timeout=_TIMEOUT)
        except OSError:
            if attempt == _ATTEMPTS:
                raise
            time.sleep(5 * attempt)
    raise AssertionError("unreachable")


def _json(url: str):
    with _open(url) as response:
        return json.load(response)


def _pkgver(text: str) -> str:
    """``text`` as a pacman version: no leading "v", only letters, digits and dots."""
    return re.sub(r"[^A-Za-z0-9.]+", ".", text.removeprefix("v")).strip(".")


def github_release(spec: dict) -> Release:
    repository = spec["github"]
    if "branch" in spec:
        return _github_branch(spec, repository)
    return _forge_release(spec, repository, f"https://api.github.com/repos/{repository}/releases",
                          f"https://raw.githubusercontent.com/{repository}/{{tag}}/{{path}}")


def _forgejo_release(spec: dict) -> Release:
    host, repository = spec["forgejo"].split("/", 1)
    return _forge_release(spec, repository, f"https://{host}/api/v1/repos/{repository}/releases",
                          f"https://{host}/{repository}/raw/tag/{{tag}}/{{path}}")


def _forge_release(spec: dict, repository: str, api: str, raw: str) -> Release:
    """The newest release of ``repository`` from a forge's releases API (GitHub's, or
    Forgejo's, which has the same fields); ``raw`` is a file's URL at a tag."""
    if spec.get("prerelease"):
        release = next(r for r in _json(api) if r["prerelease"] and not r["draft"])
    else:
        release = _json(f"{api}/latest")
    tag = release["tag_name"]
    sources, assets = {}, []
    for name, where in spec["files"].items():
        if "asset" in where:
            matching = [a for a in release["assets"] if re.search(where["asset"], a["name"])]
            if len(matching) != 1:
                raise LookupError(
                    f"{repository} {tag}: {len(matching)} assets match {where['asset']!r}"
                )
            asset = matching[0]
            digest = asset.get("digest") or ""
            sources[name] = Source(
                asset["browser_download_url"],
                digest.removeprefix("sha256:") if digest.startswith("sha256:") else None,
            )
            assets.append(asset)
        else:
            sources[name] = Source(raw.format(tag=tag, path=where["path"]), None)
    version = tag
    if "version" in spec:
        found = re.search(spec["version"], assets[0]["name"])
        if not found:
            raise LookupError(f"{repository} {tag}: no version in {assets[0]['name']}")
        version = found["version"]
    identity = {
        "tag": tag,
        "assets": [{key: a.get(key) for key in ("id", "name", "size", "digest")} for a in assets],
    }
    return Release(_pkgver(version), sources, identity)


def _github_branch(spec: dict, repository: str) -> Release:
    """The newest commit of a branch: its files (by path) at that commit, its date (UTC) the version."""
    commit = _json(f"https://api.github.com/repos/{repository}/commits/{spec['branch']}")
    sha = commit["sha"]
    sources = {}
    for name, where in spec["files"].items():
        if "path" not in where:
            raise LookupError(f"{repository} {spec['branch']}: a branch has no assets ({name})")
        sources[name] = Source(f"https://raw.githubusercontent.com/{repository}/{sha}/{where['path']}", None)
    date = commit["commit"]["committer"]["date"]  # "2026-12-17T16:30:16Z"
    version = re.sub(r"[^0-9]", "", date[:10]) + "." + re.sub(r"[^0-9]", "", date[11:19])
    return Release(version, sources, {"commit": sha})


def _url_release(spec: dict) -> Release:
    """Files at fixed URLs: their headers tell a new file, the newest one dates the version."""
    sources, headers, dates = {}, {}, []
    for name, where in spec["files"].items():
        with _open(where["url"], "HEAD") as response:
            fields = {key: response.headers.get(key) for key in ("ETag", "Last-Modified", "Content-Length")}
        headers[name] = fields
        if fields["Last-Modified"]:
            dates.append(parsedate_to_datetime(fields["Last-Modified"]))
        sources[name] = Source(where["url"], None)
    if not dates:
        raise LookupError(f"No Last-Modified date for {list(spec['files'])}")
    return Release(max(dates).strftime("%Y%m%d"), sources, {"headers": headers})


def _release(spec: dict) -> Release:
    if "github" in spec:
        return github_release(spec)
    if "forgejo" in spec:
        return _forgejo_release(spec)
    return _url_release(spec)


def _render(template: Path, target: Path, version: str, checksums: dict[str, str]) -> None:
    """Write the recipe ``template`` to ``target`` as a PKGBUILD for these files.

    The recipe's own other files (a wrapper script, say) are sources too.
    """
    shutil.copytree(template, target, ignore=shutil.ignore_patterns("PKGBUILD.in", "upstream.toml"))
    checksums = dict(checksums)
    for path in sorted(target.iterdir()):
        if path.is_file() and path.name not in checksums:
            checksums[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    names = " ".join(f"'{name}'" for name in checksums)
    sums = " ".join(f"'{checksums[name]}'" for name in checksums)
    text = (template / "PKGBUILD.in").read_text()
    text = text.replace("@PKGVER@", version)
    text = text.replace("@SOURCES@", f"source=({names})\nsha256sums=({sums})")
    (target / "PKGBUILD").write_text(text)


def _download(source: Source, path: Path) -> str:
    """Download ``source`` to ``path``; return its SHA-256, checked when published.

    A transfer the server cuts short is tried again: Python's HTTP client ends it
    without an error, and a file with no published checksum would then pass whole.
    """
    partial = path.with_name(path.name + ".part")
    for attempt in range(1, _ATTEMPTS + 1):
        digest, size = hashlib.sha256(), 0
        with _open(source.url) as response, partial.open("wb") as stream:
            expected = response.headers.get("Content-Length")
            while chunk := response.read(1 << 20):
                digest.update(chunk)
                stream.write(chunk)
                size += len(chunk)
        if expected is None or size == int(expected):
            break
        partial.unlink()
        if attempt == _ATTEMPTS:
            raise OSError(f"{source.url}: {size} of {expected} bytes arrived, {_ATTEMPTS} times")
        time.sleep(5 * attempt)
    sha256 = digest.hexdigest()
    if source.sha256 and sha256 != source.sha256:
        partial.unlink()
        raise ValueError(f"{source.url}: SHA-256 {sha256}, the project publishes {source.sha256}")
    partial.replace(path)
    return sha256


def _drop_other_builds(cache: Path, key: str) -> None:
    """Remove the builds of other releases: only the installed one can be reused."""
    for entry in cache.iterdir():
        if entry.is_dir() and entry.name != key:
            shutil.rmtree(entry)


def install_upstream_package(name: str, username: str) -> None:
    """Install ``name`` from its project's newest release (or the one last built)."""
    template = recipe(name)
    spec = tomllib.loads((template / "upstream.toml").read_text())
    cache_path = f"/home/{username}/.cache/paru/clone/x86-64-setup-{name}"
    cache = build_path(cache_path)
    cache.mkdir(parents=True, exist_ok=True)
    # Made by root here; makepkg, as the user, builds into it.
    chroot(f"chown {username}:{username} {cache_path}")
    state_file = cache / "upstream.json"
    try:
        state = json.loads(state_file.read_text())
    except (OSError, ValueError):
        state = None

    recipe_key = fingerprint({"recipe": template})
    work = build_path(f"/var/tmp/x86-64-setup-upstream-{name}")
    shutil.rmtree(work, ignore_errors=True)
    try:
        try:
            release = _release(spec)
        except (OSError, ValueError, LookupError, KeyError, StopIteration) as error:
            if not state:
                raise RuntimeError(f"{name}: no release found and none built before: {error}") from error
            logger.warning(f"{name}: cannot reach the project ({error}); installing {state['version']} again")
            _render(template, work, state["version"], state["checksums"])
            install_local_package(name, username, work, state["key"])
            _drop_other_builds(cache, state["key"])
            return

        key = hashlib.sha256(
            json.dumps([recipe_key, release.version, release.identity], sort_keys=True).encode()
        ).hexdigest()[:16]
        if state and state.get("key") == key:
            # Only pkgver and pkgrel are read when the package is already built.
            _render(template, work, state["version"], state["checksums"])
            if archive_path(name, username, work, key) is not None:
                logger.info(f"{name} {release.version}: already built")
                install_local_package(name, username, work, key)
                _drop_other_builds(cache, key)
                return
            shutil.rmtree(work)

        logger.info(f"{name} {release.version}: downloading")
        downloads = build_path(f"/var/tmp/x86-64-setup-upstream-{name}-files")
        shutil.rmtree(downloads, ignore_errors=True)
        downloads.mkdir(parents=True)
        try:
            checksums = {
                file: _download(source, downloads / file) for file, source in release.sources.items()
            }
            _render(template, work, release.version, checksums)
            for file in checksums:
                shutil.move(downloads / file, work / file)
        finally:
            shutil.rmtree(downloads, ignore_errors=True)
        install_local_package(name, username, work, key)
        _drop_other_builds(cache, key)
        state_file.write_text(
            json.dumps({"key": key, "version": release.version, "checksums": checksums}, indent=1) + "\n"
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)
        chroot(f"chown -R {username}:{username} {cache_path}")
