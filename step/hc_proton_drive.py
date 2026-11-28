"""Build Proton Drive (``app/Proton Drive``) with ``package/proton_drive``.

The code is this repository's own copy, so the package is built from it, not
downloaded. A built package is kept in the persisted Paru cache under a
fingerprint of the recipe and the code: a change to either builds it again,
and an unchanged one is reused across rebuilds.
"""

import hashlib
import re
import shutil
from pathlib import Path

from util.shell import PROJECT_ROOT, build_path, chroot, chroot_user

PROTON_DRIVE_PACKAGE = "proton_drive"
_RECIPE = PROJECT_ROOT / "package" / PROTON_DRIVE_PACKAGE
_CODE = PROJECT_ROOT / "app" / "Proton Drive"
_TARGET = f"/var/tmp/x86-64-setup-{PROTON_DRIVE_PACKAGE}"
# Made by building or testing it here, never part of the code
_NOT_CODE = {"node_modules", "release", "__pycache__", ".pytest_cache"}


def _version() -> str:
    """Return ``pkgver-pkgrel`` of the recipe."""
    recipe = (_RECIPE / "PKGBUILD").read_text()
    fields = dict(re.findall(r"^(pkgver|pkgrel)=(\S+)$", recipe, re.MULTILINE))
    return f"{fields['pkgver']}-{fields['pkgrel']}"


def _code_files(root: Path) -> list[Path]:
    return sorted(
        path
        for path in root.rglob("*")
        if path.is_file() and not _NOT_CODE.intersection(path.relative_to(root).parts)
    )


def fingerprint() -> str:
    """The recipe's and the code's contents, as one short hash."""
    digest = hashlib.sha256()
    for root, label in ((_RECIPE, "recipe"), (_CODE, "code")):
        for path in _code_files(root):
            digest.update(f"{label}/{path.relative_to(root)}\0".encode())
            digest.update(path.read_bytes())
            digest.update(b"\0")
    return digest.hexdigest()[:16]


def install_proton_drive(username: str) -> None:
    """Install Proton Drive, building it only when this code isn't built yet."""
    # Inside the persisted Paru cache, so a rebuild does not build it again.
    cache = f"/home/{username}/.cache/paru/clone/x86-64-setup-{PROTON_DRIVE_PACKAGE}/{fingerprint()}"
    archive = f"{cache}/{PROTON_DRIVE_PACKAGE}-{_version()}-x86_64.pkg.tar.zst"
    if not build_path(archive).is_file():
        target = build_path(_TARGET)
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(_RECIPE, target)
        shutil.copytree(
            _CODE,
            target / "proton_drive",
            ignore=lambda _dir, names: [n for n in names if n in _NOT_CODE],
        )
        try:
            chroot(f"chown -R {username}:{username} {_TARGET}")
            chroot_user(
                f"mkdir -p {cache} && cd {_TARGET} && PKGDEST={cache} "
                "PKGEXT=.pkg.tar.zst makepkg --force --cleanbuild --syncdeps "
                "--noconfirm",
                username,
            )
        finally:
            shutil.rmtree(target, ignore_errors=True)
    chroot(f"pacman -U --noconfirm {archive}")
