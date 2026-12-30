"""Fills GE-Proton's cache of upscaler files with the newest ones of this machine's graphics card:

    upscalers.py <~/app/Proton> <dlss|fsr4>

GE-Proton puts a newer upscaler into a game's prefix when it is asked to (PROTON_DLSS_UPGRADE, PROTON_FSR4_UPGRADE,
PROTON_USE_OPTISCALER: the Digital Play Interface's play/upscalers.py asks), from the files of its list
(MANIFEST_URL), which it downloads into its cache (protonfixes' cache folder in the sandbox's home, CACHE). Without
network, as most games start, it takes the list and the files from that cache, and finds nothing new there unless
something filled it: this script, run by the build (build/ne_setup_app_data.py, setup_proton_upscalers).

What it takes is what GE-Proton would take: in its list, the newest of each file (or the version GE-Proton itself
defaults to, read from its newest build's protonfixes/upscalers.py), for the machine's upgrade (config/hosts.py
UPSCALER_UPGRADES):
  dlss  DLSS's upscaler, ray reconstruction and frame generation;
  fsr4  FSR 4's driver file (FSR 3.1 games), and OptiScaler with the FSR files it runs FSR 4 through (others).
Each file is checked against the list's checksum. The new list is written only once all of them are there; files
no longer named are removed. Can't download: the cache stays as it was (a warning; the build goes on)."""

import hashlib
import json
import re
import sys
import tempfile
import urllib.request
from pathlib import Path
from urllib.parse import unquote, urlparse

MANIFEST_URL = "https://loathingkernel.github.io/proton-upscalers/manifest.json"
CACHE = ".cache/protonfixes/upscalers"  # In the sandbox's home (XDG_CACHE_HOME there: config/app/Proton/Proton.sh)
MANIFEST = "manifest.json"

# Each upscaler GE-Proton sets up: the variable giving its version, and the list's sections it takes files from
# (protonfixes/upscalers.py, setup_upscalers() and the __get_*_dlls() it calls)
UPSCALERS = {
    "dlss": ("PROTON_DLSS_UPGRADE", ("dlss", "dlss_d", "dlss_g")),
    "fsr4": ("PROTON_FSR4_UPGRADE", ("fsr_40_drv",)),
    "ffx3": ("PROTON_FFX3_UPGRADE", ("fsr_31_vk", "fsr_31_dx12")),
    # (With OptiScaler and FSR 4, at FSR 4's version)
    "ffx4": ("PROTON_FSR4_UPGRADE", ("fsr_40_fg_dx12", "fsr_40_ldr_dx12", "fsr_40_up_dx12")),
    "optiscaler": ("PROTON_USE_OPTISCALER", ("optiscaler",)),
}
# What each upgrade of config/hosts.py makes GE-Proton set up
UPGRADES = {
    "dlss": ("dlss",),
    "fsr4": ("fsr4", "optiscaler", "ffx3", "ffx4"),
}


def defaults(proton_home: Path) -> dict[str, str]:
    """The version GE-Proton takes when told only to upgrade (its variable at "1"), per variable: "default" (the
    newest), or the one its newest build names (FFX 3's)."""
    builds = sorted((proton_home / "version").glob("*/protonfixes/upscalers.py"),
                    key=lambda p: [int(s) if s.isdigit() else s for s in re.split(r"(\d+)", p.parts[-3])])
    if not builds:
        return {}
    text = builds[-1].read_text(encoding="utf-8", errors="replace")
    return dict(re.findall(r"get_version\(env, '(PROTON_\w+)', '([^']+)'\)", text))


def entry(manifest: dict, section: str, version: str) -> dict:
    """The file GE-Proton takes from a section of its list for that version: the newest one (not a development
    file) whose version contains it, else the newest (protonfixes/upscalers.py, __get_dll_manifest)."""
    files = [f for f in manifest[section] if not f.get("is_dev_file")]
    return next((f for f in reversed(files) if version in f["version"]), files[-1])


def wanted(manifest: dict, upgrade: str, versions: dict[str, str]) -> list[dict]:
    """The list's files the upgrade needs."""
    chosen = []
    for upscaler in UPGRADES[upgrade]:
        variable, sections = UPSCALERS[upscaler]
        chosen += [entry(manifest, section, versions.get(variable, "default")) for section in sections]
    return chosen


def file_name(item: dict) -> str:
    """Its name in the cache, as GE-Proton names it: its URL's last part."""
    return Path(unquote(urlparse(item["download_url"]).path)).name


def md5(path: Path) -> str:
    digest = hashlib.md5()
    with path.open("rb") as file:
        while chunk := file.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest().lower()


def _fetch(url: str) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Proton"}), timeout=60) as reply:
        return reply.read()


def download(item: dict, cache: Path, fetch=None) -> None:
    """The file into the cache, unless it is there already; checked against its checksum (OSError if wrong)."""
    fetch = fetch or _fetch
    target = cache / file_name(item)
    checksum = (item.get("zip_md5_hash") or "").lower()
    if target.is_file() and (not checksum or md5(target) == checksum):
        return
    with tempfile.NamedTemporaryFile(dir=cache, prefix=".download.", delete=False) as temporary:
        partial = Path(temporary.name)
        temporary.write(fetch(item["download_url"]))
    if (checksum and md5(partial) != checksum) or partial.stat().st_size < 1024:
        partial.unlink()
        raise OSError(f"{target.name}: not the file the list names")
    partial.chmod(0o644)
    partial.replace(target)
    print(f"Upscaler file: {target.name}")


def fill(proton_home: Path, upgrade: str, fetch=None) -> bool:
    """The cache filled for the upgrade: True, or False with the cache as it was."""
    fetch = fetch or _fetch
    cache = proton_home / CACHE
    cache.mkdir(parents=True, exist_ok=True)
    try:
        manifest = json.loads(fetch(MANIFEST_URL))
        items = wanted(manifest, upgrade, defaults(proton_home))
        for item in items:
            download(item, cache, fetch)
    except (OSError, ValueError, KeyError, IndexError) as error:
        print(f"Warning: the upscaler files stay as they were ({error})", file=sys.stderr)
        return False
    (cache / f".{MANIFEST}").write_text(json.dumps(manifest), encoding="utf-8")
    (cache / f".{MANIFEST}").replace(cache / MANIFEST)
    keep = {MANIFEST, *map(file_name, items)}
    for old in cache.iterdir():
        if old.is_file() and old.name not in keep:
            old.unlink()
    return True


def main() -> int:
    if len(sys.argv) != 3 or sys.argv[2] not in UPGRADES:
        print(f"Usage: {Path(sys.argv[0]).name} <~/app/Proton> <{'|'.join(UPGRADES)}>", file=sys.stderr)
        return 2
    fill(Path(sys.argv[1]), sys.argv[2])
    return 0


if __name__ == "__main__":
    sys.exit(main())
