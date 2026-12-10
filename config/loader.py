"""Read ``base.toml`` + ``host/<host>/<host>.toml`` + ``emulator.toml`` into a Config."""

import dataclasses
import difflib
import tomllib
from pathlib import Path

from config.config import (
    VOLUME_STORAGE_NOTE_KEYS,
    Config,
    PackagesConfig,
    VolumeStorageConfig,
)

CONFIG_DIR = Path(__file__).parent

# Keys the loader consumes itself; they are not fields of ``Config``.
_LOADER_KEYS = {"retroarch_level", "emulator_level", "retroarch_exclude"}
# ``packages.exclude`` is applied here and never reaches ``PackagesConfig``.
_PACKAGE_KEYS = {"core", "extra", "exclude"}


class ConfigError(ValueError):
    """A TOML configuration file has a wrong, missing or misspelled entry."""


def deep_merge(dict1: dict, dict2: dict) -> dict:
    for key, value in dict2.items():
        if key in dict1 and isinstance(dict1[key], dict) and isinstance(value, dict):
            deep_merge(dict1[key], value)
        # Concatenate lists instead of replacing them
        elif key in dict1 and isinstance(dict1[key], list) and isinstance(value, list):
            dict1[key] = dict1[key] + value
        else:
            dict1[key] = value
    return dict1


def _init_fields(cls: type) -> tuple[set[str], set[str]]:
    """Return (all, required) constructor field names of a dataclass."""
    fields = [f for f in dataclasses.fields(cls) if f.init]
    required = {
        f.name
        for f in fields
        if f.default is dataclasses.MISSING
        and f.default_factory is dataclasses.MISSING
    }
    return {f.name for f in fields}, required


def _check_keys(
    where: str, present: set[str], allowed: set[str], required: set[str]
) -> None:
    """Raise ConfigError for unknown or missing keys, naming the file(s)."""
    for key in sorted(present - allowed):
        close = difflib.get_close_matches(key, sorted(allowed), n=1)
        hint = f' Did you mean "{close[0]}"?' if close else ""
        raise ConfigError(
            f'{where}: unknown key "{key}".{hint} '
            f"Known keys: {', '.join(sorted(allowed))}."
        )
    missing = sorted(required - present)
    if missing:
        raise ConfigError(f"{where}: missing required key(s): {', '.join(missing)}.")


def _validate(data: dict, where: str) -> None:
    allowed, required = _init_fields(Config)
    _check_keys(where, set(data), allowed | _LOADER_KEYS, required)

    packages = data["packages"]
    if not isinstance(packages, dict):
        raise ConfigError(f"{where}: [packages] must be a table.")
    package_fields, package_required = _init_fields(PackagesConfig)
    assert package_fields | {"exclude"} == _PACKAGE_KEYS
    _check_keys(f"{where}, [packages]", set(packages), _PACKAGE_KEYS, package_required)
    for key, value in packages.items():
        if not isinstance(value, list) or not all(isinstance(p, str) for p in value):
            raise ConfigError(f"{where}: packages.{key} must be a list of strings.")

    storage_fields, storage_required = _init_fields(VolumeStorageConfig)
    for index, storage in enumerate(data.get("volume_storage", []), start=1):
        _check_keys(
            f"{where}, [[volume_storage]] entry {index}",
            set(storage),
            storage_fields | VOLUME_STORAGE_NOTE_KEYS,
            storage_required,
        )


def _apply_package_excludes(packages: dict, where: str) -> None:
    """Drop ``packages.exclude`` names from the merged core and extra lists.

    Lists from the base and host files are concatenated, so this is the only
    way for a host to *not* install a package that ``base.toml`` lists.
    """
    excluded = packages.pop("exclude", [])
    installed = set(packages["core"]) | set(packages["extra"])
    unknown = sorted(set(excluded) - installed)
    if unknown:
        raise ConfigError(
            f"{where}: packages.exclude names package(s) that are not in "
            f"packages.core or packages.extra: {', '.join(unknown)}."
        )
    for key in ("core", "extra"):
        packages[key] = [p for p in packages[key] if p not in excluded]


def load_config(hostname: str) -> Config:
    with open(CONFIG_DIR / "base.toml", "rb") as f:
        base_data = tomllib.load(f)

    with open(CONFIG_DIR / f"host/{hostname}/{hostname}.toml", "rb") as f:
        host_data = tomllib.load(f)

    with open(CONFIG_DIR / "emulator.toml", "rb") as f:
        emulator_data = tomllib.load(f)
        retroarch = emulator_data["retroarch"]
        cores = emulator_data.get("cores", [])
        emulators = emulator_data["packages"]

    data = deep_merge(base_data, host_data)
    where = f"config/base.toml + config/host/{hostname}/{hostname}.toml"
    _validate(data, where)

    retroarch_level = data.pop("retroarch_level", len(cores))
    emulator_level = data.pop("emulator_level", 0)
    retroarch_exclude = data.pop("retroarch_exclude", [])
    unknown = [core for core in retroarch_exclude if core not in cores[:retroarch_level]]
    if unknown:
        raise ConfigError(f"{where}: retroarch_exclude names core(s) this host doesn't take: {', '.join(unknown)}.")
    data["packages"]["extra"] += retroarch
    data["retroarch_cores"] = [core for core in cores[:retroarch_level] if core not in retroarch_exclude]
    data["packages"]["extra"] += emulators[:emulator_level]
    _apply_package_excludes(data["packages"], where)

    return Config(**data)
