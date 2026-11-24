"""Build the pinned Proton Drive client from ``package/proton-drive-for-linux``.

The client is young, holds the Proton session and changes every few days, so
it is not followed through the AUR: a new release is used only once its
version and checksum are changed in the local PKGBUILD.
"""

import re
import shutil

from util.shell import PROJECT_ROOT, build_path, chroot, chroot_user

PROTON_DRIVE_PACKAGE = "proton-drive-for-linux"
_SOURCE = PROJECT_ROOT / "package" / PROTON_DRIVE_PACKAGE
_TARGET = f"/var/tmp/x86-64-setup-{PROTON_DRIVE_PACKAGE}"


def _pinned_version() -> str:
    """Return ``pkgver-pkgrel`` of the local recipe."""
    recipe = (_SOURCE / "PKGBUILD").read_text()
    fields = dict(re.findall(r"^(pkgver|pkgrel)=(\S+)$", recipe, re.MULTILINE))
    return f"{fields['pkgver']}-{fields['pkgrel']}"


def install_proton_drive(username: str) -> None:
    """Install the pinned release, compiling it only when it is not cached."""
    # Inside the persisted Paru cache, so a rebuild does not compile it again.
    cache = f"/home/{username}/.cache/paru/clone/x86-64-setup-{PROTON_DRIVE_PACKAGE}"
    archive = (
        f"{cache}/{PROTON_DRIVE_PACKAGE}-{_pinned_version()}-x86_64.pkg.tar.zst"
    )
    if not build_path(archive).is_file():
        target = build_path(_TARGET)
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(_SOURCE, target)
        try:
            chroot(f"chown -R {username}:{username} {_TARGET}")
            # Its tests need a session bus and FUSE, which the build has not.
            chroot_user(
                f"mkdir -p {cache} && cd {_TARGET} && PKGDEST={cache} "
                "PKGEXT=.pkg.tar.zst makepkg --force --cleanbuild --syncdeps "
                "--nocheck --noconfirm",
                username,
            )
        finally:
            shutil.rmtree(target, ignore_errors=True)
    chroot(f"pacman -U --noconfirm {archive}")
