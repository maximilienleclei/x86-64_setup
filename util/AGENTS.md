# Util Module

Infrastructure helpers. These are imported by `step/` modules.

## Files

| File | Purpose |
|------|---------|
| `shell.py` | Command execution and file I/O helpers |
| `build_logging.py` | Automatic journald and persisted build transcript support |
| `misc.py` | Partition path helper |

## shell.py - Command Helpers

### Constants
```python
BUILD_ROOT = Path("/mnt/build")  # Where the new system is built
```

### Types
```python
HostName = Literal["desktop", "macbook", "deck"]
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
1. Create `config/host/server.toml`
2. Update `HostName` type alias in `shell.py`

### Don't
- Don't add step logic to util (keep in `step/`)
- Don't import from `step/` in util (circular dependency)
- Don't hardcode paths - use `BUILD_ROOT`, `build_path()`, `user_home()`

---

## Maintaining This Documentation

**Update this file when:**
- Adding new helper functions to `shell.py`
- Changing function signatures

**After adding a new helper:**
1. Add to the Functions table in shell.py section
2. Add usage example to "When to Use What" if non-obvious
3. Update `util/__init__.py` to export the new function

**Verification:**
```bash
# Check exports match actual functions
python3 -c "from util import *; print([x for x in dir() if not x.startswith('_')])"
```
