import tomllib
from pathlib import Path
from config.config import Config

CONFIG_DIR = Path(__file__).parent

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

def load_config(hostname: str) -> Config:
    with open(CONFIG_DIR / "base.toml", "rb") as f:
        base_data = tomllib.load(f)

    with open(CONFIG_DIR / f"host/{hostname}.toml", "rb") as f:
        host_data = tomllib.load(f)

    with open(CONFIG_DIR / "emulator.toml", "rb") as f:
        emulator_data = tomllib.load(f)
        retroarch = emulator_data["retroarch"]
        emulators = emulator_data["packages"]

    data = deep_merge(base_data, host_data)

    retroarch_level = data.pop("retroarch_level", len(retroarch))
    emulator_level = data.pop("emulator_level", 0)
    data["packages"]["extra"] += retroarch[:retroarch_level]
    data["packages"]["extra"] += emulators[:emulator_level]

    return Config(**data)
