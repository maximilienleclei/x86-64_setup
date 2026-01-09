from dataclasses import dataclass


@dataclass
class PersistConfig:
    dirs: list[str]
    files: list[str]


@dataclass
class Config:
    username: str
    persist: PersistConfig


base_config = Config(
    username="maximilienleclei",
    persist=PersistConfig(
        dirs=[],
        files=[
            "/etc/machine-id"
        ]
    )
)
