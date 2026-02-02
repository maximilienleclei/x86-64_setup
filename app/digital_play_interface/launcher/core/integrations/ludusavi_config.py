"""Ludusavi configuration file generation."""

import logging
from pathlib import Path

import yaml

log = logging.getLogger("launcher.ludusavi_config")

LUDUSAVI_CONFIG_PATH = Path.home() / ".config" / "ludusavi" / "config.yaml"


def find_proton_prefix_roots(prefixes_dir: Path) -> list[dict]:
    """Find all proton prefixes and return them as Ludusavi root entries.

    Proton creates prefixes with a 'pfx' subdirectory, so we need to
    add each game's pfx directory as a separate root.
    """
    roots = []

    if not prefixes_dir.exists():
        return roots

    for item in prefixes_dir.iterdir():
        if item.is_dir():
            # Proton-style prefix: game_name/pfx/drive_c/...
            pfx_dir = item / "pfx"
            if pfx_dir.exists() and (pfx_dir / "drive_c").exists():
                roots.append({
                    "path": str(pfx_dir),
                    "store": "otherWine",
                })
            # Standard Wine prefix: game_name/drive_c/...
            elif (item / "drive_c").exists():
                roots.append({
                    "path": str(item),
                    "store": "otherWine",
                })

    return roots


def generate_config(backup_path: Path, proton_roots: list[dict]) -> dict:
    """Generate a Ludusavi config dictionary."""
    return {
        "runtime": {"threads": 0},  # Auto-detect
        "manifest": {"enable": True},
        "language": "en-US",
        "theme": "dark",
        "roots": proton_roots,
        "backup": {
            "path": str(backup_path),
            "ignoredGames": [],
            "filter": {
                "excludeStoreScreenshots": False,
                "cloud": {"exclude": False, "epic": False, "gog": False, "origin": False, "steam": False, "uplay": False},
                # Ignore standard Linux paths - only backup from proton prefixes
                "ignoredPaths": ["~/.config", "~/.local/share", "~/.local/state"],
            },
            "toggledPaths": {},
            "toggledRegistry": {},
            "sort": {"key": "status", "reversed": False},
            "retention": {"full": 1, "differential": 0},
            "format": {
                "chosen": "simple",
                "zip": {"compression": "deflate"},
                "compression": {"deflate": {"level": 6}},
            },
        },
        "restore": {
            "path": str(backup_path),
            "ignoredGames": [],
            "toggledPaths": {},
            "toggledRegistry": {},
            "sort": {"key": "status", "reversed": False},
        },
        "scan": {
            "showDeselectedGames": True,
            "showUnchangedGames": True,
            "showUnscannedGames": True,
        },
        "cloud": {"remote": None, "path": "", "synchronize": False},
        "apps": {"rclone": {"path": "", "arguments": ""}},
        "customGames": [],
    }


def ensure_config(backup_path: Path, proton_prefixes_path: Path) -> bool:
    """Generate/update Ludusavi config if needed.

    Returns True if config was created/updated, False if unchanged.
    """
    proton_roots = find_proton_prefix_roots(proton_prefixes_path)
    desired_config = generate_config(backup_path, proton_roots)

    # Ensure config directory exists
    LUDUSAVI_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)

    # Check if config exists and compare
    if LUDUSAVI_CONFIG_PATH.exists():
        try:
            with open(LUDUSAVI_CONFIG_PATH) as f:
                existing = yaml.safe_load(f) or {}

            # Check if backup path matches
            existing_backup_path = existing.get("backup", {}).get("path", "")
            existing_restore_path = existing.get("restore", {}).get("path", "")
            existing_roots = existing.get("roots", [])

            # Extract existing root paths for comparison
            existing_root_paths = {r.get("path") for r in existing_roots}
            new_root_paths = {r.get("path") for r in proton_roots}

            if (existing_backup_path == str(backup_path) and
                existing_restore_path == str(backup_path) and
                new_root_paths <= existing_root_paths):  # All new roots are already present
                log.debug("Ludusavi config is up to date")
                return False

            # Update existing config with new paths
            existing.setdefault("backup", {})["path"] = str(backup_path)
            existing.setdefault("restore", {})["path"] = str(backup_path)

            # Add any missing proton roots
            for root in proton_roots:
                if root["path"] not in existing_root_paths:
                    existing.setdefault("roots", []).append(root)

            desired_config = existing

        except (yaml.YAMLError, OSError) as e:
            log.warning(f"Could not read existing Ludusavi config: {e}")

    # Ensure backup directory exists
    backup_path.mkdir(parents=True, exist_ok=True)

    # Write config
    with open(LUDUSAVI_CONFIG_PATH, "w") as f:
        yaml.dump(desired_config, f, default_flow_style=False, sort_keys=False)

    log.info(f"Updated Ludusavi config: backup_path={backup_path}, {len(proton_roots)} prefix roots")
    return True
