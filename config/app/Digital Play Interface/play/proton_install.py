"""Installs a GE-Proton build a game was given and that isn't here (one players suggest): with x86-64_setup's own
setup.sh, as each build of the system installs the newest one, from the project's release, its checksum checked."""

import json
import logging
import subprocess
import urllib.request
from pathlib import Path

from play import proton

log = logging.getLogger("play.proton_install")

RELEASE = "https://api.github.com/repos/GloriousEggroll/proton-ge-custom/releases/tags/{tag}"
SETUP = Path(__file__).resolve().parents[2] / "Proton/setup.sh"


def _open(url: str):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=30)


def release_files(tag: str) -> tuple[str, str]:
    """(URL, checksum) of a release's archive: its SHA-256, else, for the older ones, the SHA-512 it comes with."""
    with _open(RELEASE.format(tag=tag)) as response:
        assets = {a["name"]: a for a in json.load(response)["assets"]}
    name = next((n for n in (f"{tag}-x86_64", tag) if f"{n}.tar.gz" in assets), None)
    if name is None:
        raise LookupError(f"{tag}: no archive for this machine")
    archive = assets[f"{name}.tar.gz"]
    digest = archive.get("digest") or ""
    if digest.startswith("sha256:"):
        return archive["browser_download_url"], digest.removeprefix("sha256:")
    with _open(assets[f"{name}.sha512sum"]["browser_download_url"]) as response:
        return archive["browser_download_url"], response.read().decode().split()[0]


def install(tag: str) -> bool:
    """Whether the build is here once done (it takes a minute or more: never on the UI thread)."""
    try:
        if proton.find(tag) is None:
            subprocess.run(["bash", str(SETUP), *release_files(tag)], check=True, stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL)
    except (OSError, LookupError, ValueError, subprocess.CalledProcessError) as e:
        log.warning(f"Installing {tag} failed: {e}")
    return proton.find(tag) is not None
