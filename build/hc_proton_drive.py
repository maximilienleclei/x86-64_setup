"""Build Proton Drive (``config/app/Proton Drive``) with ``config/app/Proton Drive/package/proton_drive``.

The code is this repository's own copy, so the package is built from it, not
downloaded (``util/local_package.py``): a change to the code or the recipe
builds it again, an unchanged one is reused across rebuilds.
"""

from util.local_package import fingerprint as _fingerprint, install_local_package, recipe, version
from util.shell import PROJECT_ROOT

PROTON_DRIVE_PACKAGE = "proton_drive"
_RECIPE = recipe(PROTON_DRIVE_PACKAGE)
_CODE = PROJECT_ROOT / "config/app/Proton Drive"
# Made by building or testing it here, never part of the code; system/ holds what the
# build installs around the client (its services, the ready check), and package/ its
# recipe, not the client
_NOT_CODE = frozenset({"node_modules", "release", "__pycache__", ".pytest_cache", "system", "package"})


def _version() -> str:
    """Return ``pkgver-pkgrel`` of the recipe."""
    return version(_RECIPE)


def fingerprint() -> str:
    """The recipe's and the code's contents, as one short hash."""
    return _fingerprint({"recipe": _RECIPE, "code": _CODE}, _NOT_CODE)


def install_proton_drive(username: str) -> None:
    """Install Proton Drive, building it only when this code isn't built yet."""
    install_local_package(
        PROTON_DRIVE_PACKAGE, username, _RECIPE, fingerprint(), code=_CODE, ignored=_NOT_CODE,
    )
