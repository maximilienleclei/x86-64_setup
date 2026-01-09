from dataclasses import dataclass, field
from config.utils import detect_hostname


@dataclass
class PersistConfig:
    dirs: list[str]
    files: list[str]

@dataclass
class SandboxedPackage:
    name: str | None = None
    title: str | None = None

@dataclass
class PackagesConfig:
    core: list[str]
    extra: list[str]
    sandboxed: dict[str, SandboxedPackage] | None = None

    def __post_init__(self):
        if self.sandboxed:
            self.sandboxed = {
                key: SandboxedPackage(
                    name=value.get('name') or key.lower(),
                    title=value.get('title') or key
                )
                for key, value in self.sandboxed.items()
            }


@dataclass
class Config:
    username: str
    main_disk: str
    persist: PersistConfig
    packages: PackagesConfig
    hostname: str = field(init=False)

    def __post_init__(self):
        self.hostname = detect_hostname()
        self.persist = PersistConfig(**self.persist)
        self.packages = PackagesConfig(**self.packages)