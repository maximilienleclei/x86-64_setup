import logging
from pathlib import Path

from util.shell import build_path

log = logging.getLogger(__name__)


def _read_pacman_desc(path: Path) -> dict[str, str]:
    """Read the scalar fields from a pacman local-database desc file."""
    values: dict[str, str] = {}
    field = ""
    for line in path.read_text().splitlines():
        if line.startswith("%") and line.endswith("%"):
            field = line.strip("%")
        elif line and field:
            values[field] = line
            field = ""
    return values


def _installed_package_metadata(
    package_name: str,
    *,
    build_path_fn=build_path,
    read_desc_fn=_read_pacman_desc,
) -> dict[str, str]:
    """Return the unique installed pacman record for a package."""
    local_db = build_path_fn("/var/lib/pacman/local")
    matches = []
    for desc in local_db.glob(f"{package_name}-*/desc"):
        metadata = read_desc_fn(desc)
        if metadata.get("NAME") == package_name:
            matches.append(metadata)
    if len(matches) != 1:
        raise RuntimeError(
            f"Expected one installed pacman record for {package_name}, found {len(matches)}"
        )
    return matches[0]


def _verify_kernel_package_pair(
    kernel: str,
    *,
    installed_package_metadata_fn=_installed_package_metadata,
) -> None:
    """Reject kernel/header rebuilds that only share a version string."""
    kernel_metadata = installed_package_metadata_fn(kernel)
    headers_metadata = installed_package_metadata_fn(f"{kernel}-headers")
    for field in ("VERSION", "BUILDDATE"):
        if kernel_metadata.get(field) != headers_metadata.get(field):
            raise RuntimeError(
                f"Kernel {kernel} and its headers are not the same package build: "
                f"{field}={kernel_metadata.get(field)!r} versus "
                f"{headers_metadata.get(field)!r}"
            )
    log.info(
        "Kernel and headers match: %s %s (build %s)",
        kernel,
        kernel_metadata["VERSION"],
        kernel_metadata["BUILDDATE"],
    )


def _installed_kernel_releases(
    kernel: str,
    *,
    build_path_fn=build_path,
) -> list[str]:
    """Return module releases for the configured target kernel package."""
    modules_root = build_path_fn("/usr/lib/modules")
    kernel_suffix = kernel.removeprefix("linux")
    releases = sorted(
        path.name
        for path in modules_root.iterdir()
        if path.is_dir() and path.name.endswith(kernel_suffix)
    )
    if not releases:
        raise RuntimeError(
            f"Could not find installed module release for {kernel} in {modules_root}"
        )
    return releases
