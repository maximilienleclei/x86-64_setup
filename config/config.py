from dataclasses import dataclass, field
from config.utils import detect_hostname


@dataclass
class SandboxedPackage:
    name: str | None = None
    title: str | None = None

@dataclass
class PackagesConfig:
    core: list[str]
    extra: list[str]

@dataclass
class VolumeStorageConfig:
    label: str
    path: str
    filesystem: str
    mount_options: str | None = None
    mount_point: str = field(init=False)

    def __post_init__(self):
        self.mount_point = f"~/local/storage/{self.label}"


@dataclass
class Config:
    username: str
    password_hash: str
    main_disk: str
    persisting_dirs: list[str]
    packages: PackagesConfig
    volume_storage: list[VolumeStorageConfig] = field(default_factory=list)
    storage_letter: str | None = None
    hostname: str = field(init=False)

    # Extracts kernel package name from core packages for bootloader config
    @property
    def kernel(self) -> str:
        return next(pkg for pkg in self.packages.core if pkg.startswith("linux-cachyos"))

    def __post_init__(self):
        self.hostname = detect_hostname()
        self.packages = PackagesConfig(**self.packages)
        # Filter out documentation fields that aren't part of the dataclass
        doc_fields = {'type', 'disk_name', 'disk_nickname', 'purpose'}
        self.volume_storage = [
            VolumeStorageConfig(**{k: v for k, v in s.items() if k not in doc_fields})
            for s in self.volume_storage
        ]
