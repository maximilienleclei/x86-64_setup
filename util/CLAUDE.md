# Utils Module

Infrastructure helpers and host configuration. These are imported by `steps/` modules.

## Files

| File | Purpose |
|------|---------|
| `shell.py` | Command execution and file I/O helpers |
| `hosts.py` | Host strategy pattern for machine-specific config |
| `misc.py` | Partition path helper |

## shell.py - Command Helpers

### Constants
```python
BUILD_ROOT = Path("/mnt/build")  # Where the new system is built
```

### Types
```python
HostName = Literal["desktop", "laptop13", "deck"]
```

### Functions

| Function | Purpose | Example |
|----------|---------|---------|
| `run_cmd(cmd)` | Run shell command on host | `run_cmd("wipefs -af /dev/sda")` |
| `chroot(cmd)` | Run in arch-chroot | `chroot("systemctl enable sddm")` |
| `chroot_user(cmd, user)` | Run as user in chroot | `chroot_user("paru -S pkg", "max")` |
| `write_file(path, content, mode)` | Write file with logging | `write_file(path, text, 0o755)` |
| `build_path(path)` | Convert to build root path | `build_path("/etc/foo")` → `/mnt/build/etc/foo` |
| `user_home(user)` | Get user's home in build | `user_home("max")` → `/mnt/build/home/max` |

### When to Use What

```python
# Host system operations (disk, mount, unmount)
run_cmd("mount /dev/sda1 /mnt/build/boot")

# Operations inside the new system
chroot("pacman -S package")
chroot("systemctl enable service")

# Operations as the target user
chroot_user("paru -S aur-package", username)

# Creating config files (preferred over heredocs)
write_file(build_path("/etc/foo.conf"), "content")
```

## hosts.py - Host Strategy Pattern

Centralizes all machine-specific configuration to avoid scattered `if hostname == "x"` checks.

### Classes

```python
@dataclass(frozen=True)
class DesktopConfig:
    name: str = "desktop"
    needs_tlp: bool = False
    needs_audio_driver: bool = False
    gpu_env_vars: str  # AMD RADV + 100GB shader cache
    gpu_env_vars: str  # AMD RADV / Intel + shader cache size

@dataclass(frozen=True)
class Laptop13Config:
    name: str = "laptop13"
    needs_tlp: bool = True
    needs_audio_driver: bool = True  # CS8409 MacBook driver
    gpu_env_vars: str  # Intel + 25GB shader cache
    tlp_config: str  # Battery sag prevention

@dataclass(frozen=True)
class DeckConfig:
    name: str = "deck"
    needs_tlp: bool = False
    needs_audio_driver: bool = False
    gpu_env_vars: str  # AMD RADV + 25GB shader cache
```

### Usage

```python
from utils.hosts import get_host_config, DesktopConfig, Laptop13Config

host = get_host_config(hostname)

# Check capabilities
if host.needs_tlp:
    setup_tlp()

# Check specific host type
if isinstance(host, DesktopConfig):
    setup_desktop_specific()

# Access config values
write_file(path, host.gpu_env_vars)
```

### Adding New Host Properties

1. Add property to base `HostConfig` protocol (if all hosts need it)
2. Implement in each config class (`DesktopConfig`, `Laptop13Config`, `DeckConfig`)
3. Use in steps via `host.property_name`

Example:
```python
# In hosts.py
@dataclass(frozen=True)
class DesktopConfig:
    # ... existing ...
    new_feature_enabled: bool = True

# In steps/x_new_feature.py
host = get_host_config(hostname)
if host.new_feature_enabled:
    ...
```

## misc.py - Partition Helper

```python
def get_partition(disk: str, num: int) -> str:
    """Get partition path for different disk types."""
    # /dev/nvme0n1 + 2 → /dev/nvme0n1p2
    # /dev/sda + 2 → /dev/sda2
    # /dev/disk/by-id/nvme-X + 2 → /dev/disk/by-id/nvme-X-part2
```

## Maintenance Guidelines

### Adding New Helpers to shell.py
- Keep functions focused and single-purpose
- Always add logging for visibility
- Handle errors gracefully with `exit_on_non_zero_returncode` parameter

### Adding New Host Config
If adding a new machine (e.g., "server"):
1. Create `config/hosts/server.toml`
2. Add `ServerConfig` class to `hosts.py`
3. Register in `_HOST_CONFIGS` dict
4. Update `HostName` type alias

### Don't
- Don't add step logic to utils (keep in `steps/`)
- Don't import from `steps/` in utils (circular dependency)
- Don't hardcode paths - use `BUILD_ROOT`, `build_path()`, `user_home()`

---

## Maintaining This Documentation

**Update this file when:**
- Adding new helper functions to `shell.py`
- Adding new host properties to `hosts.py`
- Adding new host configurations
- Changing function signatures

**After adding a new helper:**
1. Add to the Functions table in shell.py section
2. Add usage example to "When to Use What" if non-obvious
3. Update `utils/__init__.py` to export the new function

**After adding a new host property:**
1. Update the Classes section to show new property
2. Add usage example if the property has special handling
3. Update `HostConfig` protocol if property is required for all hosts

**Verification:**
```bash
# Check exports match actual functions
python3 -c "from utils import *; print([x for x in dir() if not x.startswith('_')])"
```
