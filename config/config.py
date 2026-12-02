from dataclasses import dataclass, field
from pathlib import Path
from config.util import detect_hostname

STORAGE_MOUNT_ROOT = "mnt"
# Free-text notes allowed in a ``[[volume_storage]]`` entry; not used by code.
VOLUME_STORAGE_NOTE_KEYS = {"type", "disk_name", "disk_nickname", "purpose"}


def storage_mount_path(username: str, storage_name: str) -> str:
    """Return the absolute mount path for a storage directory name."""
    return f"/home/{username}/{STORAGE_MOUNT_ROOT}/{storage_name}"


@dataclass
class PackagesConfig:
    core: list[str]
    extra: list[str]


@dataclass
class VolumeStorageConfig:
    path: str
    filesystem: str
    mount_options: str | None = None
    mount_name: str | None = None
    removable: bool = False
    mount_point: str = field(init=False)

    @property
    def raw_name(self) -> str:
        """Return the device name encoded by the configured device path."""
        return Path(self.path).name

    @property
    def directory_name(self) -> str:
        """Return the configured mount directory name or raw device name."""
        return self.mount_name or self.raw_name

    def __post_init__(self) -> None:
        self.mount_point = f"~/{STORAGE_MOUNT_ROOT}/{self.directory_name}"


@dataclass
class Config:
    username: str
    main_disk: str
    persisting_dirs: list[str]
    packages: PackagesConfig
    gpu_env_vars: str
    default_session: str
    main_partition_name: str | None = None
    dolphin_show_nextcloud: bool = True
    # What this machine has of Proton Drive (config/base.toml and the host's file, which the
    # loader concatenates; step/nb_setup_app_services.py)
    proton_drive_include: list[str] = field(default_factory=list)
    proton_drive_listed: list[str] = field(default_factory=list)
    volume_storage: list[VolumeStorageConfig] = field(default_factory=list)
    # Files kept in secrets/state/<host>/ and put back after a reinstall (base and host
    # lists together; step/j_configure_system.py)
    machine_state: list[str] = field(default_factory=list)
    # {interface, address}: the Ethernet cable between the desktop and the legion
    llm_direct_link: dict[str, str] | None = None
    # RetroArch cores to download (config/emulator.toml's ``cores``, the first
    # retroarch_level of them; step/hd_retroarch_cores.py). Set by the loader.
    retroarch_cores: list[str] = field(default_factory=list)
    legacy_username: str | None = None
    hostname: str = field(init=False)

    # Extracts kernel package name from core packages for bootloader config
    @property
    def kernel(self) -> str:
        return next(pkg for pkg in self.packages.core if pkg.startswith("linux-cachyos"))

    @property
    def proton_drive_selection(self) -> tuple[list[str], list[str]]:
        """(included, listed) Proton Drive paths of this machine (base list and host list together)."""
        return list(self.proton_drive_include), list(self.proton_drive_listed)

    @property
    def main_disk_name(self) -> str:
        """Return the raw basename of the configured main disk path."""
        return Path(self.main_disk).name

    def __post_init__(self):
        self.hostname = detect_hostname()
        self.packages = PackagesConfig(**self.packages)
        # Ignore optional documentation fields when constructing volume entries.
        doc_fields = VOLUME_STORAGE_NOTE_KEYS
        self.volume_storage = [
            VolumeStorageConfig(**{k: v for k, v in storage.items() if k not in doc_fields})
            for storage in self.volume_storage
        ]
