from dataclasses import dataclass, field
from pathlib import Path
from config.util import detect_hostname

STORAGE_MOUNT_ROOT = "mnt"
# Free-text notes allowed in a ``[[volume_storage]]`` entry; not used by code.
VOLUME_STORAGE_NOTE_KEYS = {"type", "disk_name", "disk_nickname", "purpose"}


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


LIBRARY = "consume/play/digital/content"  # The game library in Proton Drive: one folder per platform


@dataclass(frozen=True)
class ProtonDriveSetup:
    """config/base.toml's proton_drive_* (build/nb_setup_app_services.py setup_proton_drive)."""

    include: list[str]
    listed: list[str]
    always: list[str] = field(default_factory=list)
    sync_only: list[str] = field(default_factory=list)
    frozen: list[str] = field(default_factory=list)
    android_platforms: list[str] = field(default_factory=list)  # Kept whole (in always) and sent by Syncthing
    android_platforms_chosen: list[str] = field(default_factory=list)  # Sent as far as kept here
    publishable: list[str] = field(default_factory=list)  # Frozen folders whose entries proton_drive publish sends
    unsnapshotted: list[str] = field(default_factory=list)  # Subvolumes of their own: out of the hourly snapshots
    mounted: list[str] = field(default_factory=list)  # Folders another disk is mounted at (proton_drive_on_drive)


@dataclass
class Config:
    username: str
    main_disk: str
    persisting_dirs: list[str]
    packages: PackagesConfig
    gpu_env_vars: str
    default_session: str
    main_partition_name: str | None = None
    # Persisted folders shown in the home elsewhere than they are kept: path -> its folder in
    # /persist ("~" spelling; build/c_mount_persisting_dirs.py)
    persisting_moved: dict[str, str] = field(default_factory=dict)
    dolphin_show_nextcloud: bool = True
    # What this machine has of Proton Drive (config/base.toml and the host's file, which the
    # loader concatenates; build/nb_setup_app_services.py)
    proton_drive_include: list[str] = field(default_factory=list)
    proton_drive_listed: list[str] = field(default_factory=list)
    # Included at every run, not only the first (a host's role needs them; "folder/*": each entry)
    proton_drive_always: list[str] = field(default_factory=list)
    # Proton Drive's folder is the home: only these top-level folders of it sync
    proton_drive_sync_only: list[str] = field(default_factory=list)
    # Folders whose entries sync only if the cloud has them: one made on a machine stays on it
    proton_drive_frozen: list[str] = field(default_factory=list)
    # Those of them whose entries `proton_drive publish <path>` may send to the cloud all the same
    proton_drive_publishable: list[str] = field(default_factory=list)
    # Folders kept out of the hourly snapshots of /persist, each a btrfs subvolume of its own
    proton_drive_unsnapshotted: list[str] = field(default_factory=list)
    # Proton Drive folders kept on another drive of this machine: Proton Drive path -> the drive's folder
    # ("~" spelling), mounted there (build/p_setup_storage.py); the client leaves one out while it isn't
    proton_drive_on_drive: dict[str, str] = field(default_factory=dict)
    # The game library's platform folders the Android devices emulate: this machine keeps them
    # whole and Syncthing sends them to the devices (the desktop's; build/nb_setup_app_services.py)
    android_platforms: list[str] = field(default_factory=list)
    # Platforms Syncthing sends too, but only the games this machine keeps (chosen in the Digital
    # Play Interface: installed on its Home): too big to keep whole. A device that doesn't want
    # them ignores them on its side.
    android_platforms_chosen: list[str] = field(default_factory=list)
    volume_storage: list[VolumeStorageConfig] = field(default_factory=list)
    # Files kept in private/secrets/state/<host>/ and put back after a reinstall (base and host
    # lists together; build/j_configure_system.py)
    machine_state: list[str] = field(default_factory=list)
    # {interface, address}: the Ethernet cable between the desktop and the legion
    legtop_link: dict[str, str] | None = None
    # RetroArch cores to download (config/emulator.toml's ``cores``, the first
    # retroarch_level of them; build/hd_retroarch_cores.py). Set by the loader.
    retroarch_cores: list[str] = field(default_factory=list)
    legacy_username: str | None = None
    hostname: str = field(init=False)

    # Extracts kernel package name from core packages for bootloader config
    @property
    def kernel(self) -> str:
        return next(pkg for pkg in self.packages.core if pkg.startswith("linux-cachyos"))

    @property
    def proton_drive(self) -> "ProtonDriveSetup":
        """What this machine has of Proton Drive (base lists and host lists together)."""
        always = [*self.proton_drive_always, *(f"{LIBRARY}/{platform}/*" for platform in self.android_platforms)]
        return ProtonDriveSetup(
            list(self.proton_drive_include), list(self.proton_drive_listed), always,
            list(self.proton_drive_sync_only), list(self.proton_drive_frozen), list(self.android_platforms),
            list(self.android_platforms_chosen), publishable=list(self.proton_drive_publishable),
            # A folder another drive is mounted at is in no snapshot of /persist: never made a subvolume
            unsnapshotted=[path for path in self.proton_drive_unsnapshotted if path not in self.proton_drive_on_drive],
            mounted=list(self.proton_drive_on_drive),
        )

    def __post_init__(self):
        self.hostname = detect_hostname()
        self.packages = PackagesConfig(**self.packages)
        # Ignore optional documentation fields when constructing volume entries.
        doc_fields = VOLUME_STORAGE_NOTE_KEYS
        self.volume_storage = [
            VolumeStorageConfig(**{k: v for k, v in storage.items() if k not in doc_fields})
            for storage in self.volume_storage
        ]
