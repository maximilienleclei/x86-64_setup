import tomllib
from config.config import Config


def load_config(hostname: str) -> Config:
    with open("base.toml", "rb") as f:
        base_data = tomllib.load(f)

    with open(f"hosts/{hostname}.toml", "rb") as f:
        host_data = tomllib.load(f)

    profiles_data = []
    for profile in host_data.pop("profiles", []):
        with open(f"profiles/{profile}.toml", "rb") as f:
            profile_i_data = tomllib.load(f)
        profiles_data.append(profile_i_data)

    data = {}
    for config in [base_data, host_data] + profiles_data:
        data.update(config)

    return Config(**data)
