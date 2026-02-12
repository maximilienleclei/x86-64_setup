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

    profiles_data = []
    for profile in host_data.pop("profiles", []):
        with open(CONFIG_DIR / f"extra/{profile}.toml", "rb") as f:
            profile_i_data = tomllib.load(f)
        profiles_data.append(profile_i_data)

    with open(CONFIG_DIR / "extra/emulator.toml", "rb") as f:
        emulators = tomllib.load(f)["packages"]

    data = base_data
    for config in [host_data] + profiles_data:
        data = deep_merge(data, config)

    emulator_level = data.pop("emulator_level", 0)
    data["packages"]["extra"] += emulators[:emulator_level]

    return Config(**data)
