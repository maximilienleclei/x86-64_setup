"""Build and install a package from its recipe in this repository: ``package/<name>/`` next to
what the package is for (``config/app/Oversteer/package/oversteer/``, ``config/host/legion/package/...``).

A built package is kept in the persisted Paru cache under a fingerprint of the
recipe (and of the code it is built from, when that code is in this
repository): a change to either builds it again, an unchanged one is reused
across rebuilds.
"""

import hashlib
import re
import shutil
from pathlib import Path

from util.shell import PROJECT_ROOT, build_path, chroot, chroot_user



def _find_recipes(root: Path) -> dict[str, Path]:
    """Every ``<group>/<owner>/package/<name>/`` folder under ``root`` (``config/``), by name;
    a name found twice is an error."""
    found: dict[str, Path] = {}
    for folder in sorted(root.glob("*/*/package")):
        if not folder.is_dir():
            continue
        for recipe in sorted(path for path in folder.iterdir() if path.is_dir()):
            if recipe.name in found:
                raise RuntimeError(f"Two recipes for {recipe.name}: {found[recipe.name]} and {recipe}")
            found[recipe.name] = recipe
    return found


#: The recipes of this repository, by package name: each in a ``package/`` folder
#: next to the app, part of the system or machine it is for.
RECIPES: dict[str, Path] = _find_recipes(PROJECT_ROOT / "config")


def recipe(name: str) -> Path:
    """The folder of ``name``'s recipe; for a package without one, a path that does not exist."""
    return RECIPES.get(name, PROJECT_ROOT / "config/no-recipe" / name)


def version(recipe: Path) -> str:
    """Return ``pkgver-pkgrel`` of the recipe in ``recipe``."""
    text = (recipe / "PKGBUILD").read_text()
    # A comment may follow the value, as makepkg allows (pkgver=1.0 # why)
    fields = dict(re.findall(r"^(pkgver|pkgrel)=([^\s#]+)\s*(?:#.*)?$", text, re.MULTILINE))
    return f"{fields['pkgver']}-{fields['pkgrel']}"


def _files(root: Path, ignored: frozenset[str]) -> list[Path]:
    return sorted(
        path
        for path in root.rglob("*")
        if path.is_file() and not ignored.intersection(path.relative_to(root).parts)
    )


def fingerprint(roots: dict[str, Path], ignored: frozenset[str] = frozenset()) -> str:
    """The contents of every folder of ``roots`` (label -> folder), as one short hash.

    Files under a directory named in ``ignored`` don't count.
    """
    digest = hashlib.sha256()
    for label, root in roots.items():
        for path in _files(root, ignored):
            digest.update(f"{label}/{path.relative_to(root)}\0".encode())
            digest.update(path.read_bytes())
            digest.update(b"\0")
    return digest.hexdigest()[:16]


def _archive(name: str, username: str, recipe: Path, key: str) -> str:
    """Where the package built from ``recipe`` under ``key`` is kept (a path of the new system)."""
    # Inside the persisted Paru cache, so a rebuild does not build it again.
    cache = f"/home/{username}/.cache/paru/clone/x86-64-setup-{name}/{key}"
    return f"{cache}/{name}-{version(recipe)}-x86_64.pkg.tar.zst"


def archive_path(name: str, username: str, recipe: Path, key: str) -> Path | None:
    """The package built from ``recipe`` under ``key``, on disk; None when not built yet."""
    path = build_path(_archive(name, username, recipe, key))
    return path if path.is_file() else None


def install_local_package(
    name: str,
    username: str,
    recipe: Path,
    key: str,
    code: Path | None = None,
    ignored: frozenset[str] = frozenset(),
) -> None:
    """Install package ``name``, building it from ``recipe`` only when ``key`` isn't built yet.

    ``code``, when given, is put next to the recipe as ``<name>/`` (without
    the directories named in ``ignored``), for a recipe that builds this
    repository's own code instead of downloading its source.
    """
    archive = _archive(name, username, recipe, key)
    cache = str(Path(archive).parent)
    if archive_path(name, username, recipe, key) is None:
        target_path = f"/var/tmp/x86-64-setup-{name}"
        target = build_path(target_path)
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(recipe, target)
        if code is not None:
            shutil.copytree(
                code,
                target / name,
                ignore=lambda _dir, names: [n for n in names if n in ignored],
            )
        try:
            chroot(f"chown -R {username}:{username} {target_path}")
            chroot_user(
                f"mkdir -p {cache} && cd {target_path} && PKGDEST={cache} "
                "PKGEXT=.pkg.tar.zst makepkg --force --cleanbuild --syncdeps "
                "--noconfirm",
                username,
            )
        finally:
            shutil.rmtree(target, ignore_errors=True)
    chroot(f"pacman -U --noconfirm {archive}")
