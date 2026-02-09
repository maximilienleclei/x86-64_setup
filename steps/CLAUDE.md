# Steps Module

Installation steps executed in alphabetical order. Each step is a single-responsibility module.

## Execution Order

### Core Setup (a-g)
| Step | Purpose | Key Operations |
|------|---------|----------------|
| `a_wipe_partition_format` | Disk initialization | Wipe, GPT partition, LUKS2 encryption, btrfs format |
| `b_create_mount_subvolumes` | Btrfs setup | Create @, @clean, @build, @persist, @storage; mount build env |
| `c_mount_persistence_dirs` | Persistence phase 1 | Bind mount persist dirs, generate mount script |
| `d_setup_os_core` | Base system | Copy pacman configs, pacstrap, fix fstab |
| `e_enable_persistence_service` | Persistence phase 2 | Create/enable systemd service for persist mounts |
| `f_setup_bootloader` | Boot setup | systemd-boot, LUKS boot entry, impermanence hooks, mkinitcpio |
| `g_setup_user` | User creation | useradd, passwordless sudo for wheel |

### Configuration (h-q)
| Step | Purpose | Key Operations |
|------|---------|----------------|
| `h_install_packages` | AUR packages | Mount cache dirs, paru install |
| `i_enable_services` | Systemd services | sddm, NetworkManager, bluetooth, TLP (laptop13) |
| `j_configure_locale` | Localization | hostname, locale (en_CA.UTF-8), timezone (America/Toronto) |
| `k_configure_gpu` | GPU config | Environment vars (RADV, shader cache size) |
| `l_configure_power` | Power management | TLP config (laptop13), IO scheduler udev rules (desktop) |
| `m_copy_home_files` | Dotfiles | Copy from home_files/{all,hostname}/ |
| `n_setup_apps` | App setup | ShadPS4 AppImage, Jellyfin service, qBittorrent categories/watched folders |
| `o_configure_desktop` | Desktop env | KDE dark mode, gamescope session |
| `p_setup_storage` | Storage mounts | fstab entries, ownership service, USB udev rules |
| `q_setup_audio_driver` | Audio (laptop13) | Build CS8409 MacBook audio driver |

### Cleanup (z)
| Step | Purpose | Key Operations |
|------|---------|----------------|
| `z_cleanup` | Finalization | Unmount, promote @build→@clean (atomic), close LUKS |

## Imports

All steps import helpers from `utils`:
```python
from utils.shell import run_cmd, chroot, chroot_user, write_file, build_path, BUILD_ROOT, HostName
from utils.hosts import get_host_config, DesktopConfig, Laptop13Config
from utils.misc import get_partition
```

## Adding a New Step

1. **Choose the right letter** based on what the step depends on:
   - Needs packages installed? → After `h_`
   - Needs user created? → After `g_`
   - Needs chroot working? → After `d_`

2. **Create the file** `steps/{letter}_{descriptive_name}.py`:
```python
from utils.shell import chroot, write_file, build_path, HostName
from utils.hosts import get_host_config

def {letter}_{name}(hostname: HostName) -> None:
    """One-line description."""
    host = get_host_config(hostname)

    # Implementation using helpers
    chroot("some command")
    write_file(build_path("/etc/foo"), "content")
```

3. **Export from `__init__.py`**:
```python
from steps.{letter}_{name} import {letter}_{name}
# Add to __all__ list
```

4. **Add to orchestrators** (`build.py` and/or `rebuild.py`)

## Conventions

### Function Naming
- Public function: `{letter}_{name}()` - matches filename
- Private helpers: `_helper_name()` - prefixed with underscore

### Type Hints
All public functions must have type hints:
```python
def k_configure_gpu(hostname: HostName) -> None:
```

### Host-Specific Logic
Use the host strategy pattern:
```python
# GOOD
host = get_host_config(hostname)
if host.needs_tlp:
    ...

# BAD - don't do this
if hostname == "laptop13":
    ...
```

If adding new host-specific behavior, add it to `utils/hosts.py` first.

### File Writing
```python
# GOOD - uses Python I/O, logs, creates parents
write_file(build_path("/etc/foo.conf"), content)

# BAD - shell heredoc
run_cmd("cat > /mnt/build/etc/foo.conf << 'EOF'\n...\nEOF")
```

### Chroot Commands
```python
# GOOD
chroot("systemctl enable foo")
chroot_user("paru -S package", username)

# BAD
run_cmd("arch-chroot /mnt/build systemctl enable foo")
```

### Keep Functions and Files Small
Split large functions into smaller, focused helpers. If a function exceeds ~40 lines or does multiple distinct things, break it up:
```python
# GOOD - split into focused helpers
def _generate_cleanup_section(paths: list[str]) -> str:
    """Generate cleanup bash code."""
    ...

def _generate_mount_commands(paths: list[str]) -> str:
    """Generate mount commands."""
    ...

def _generate_script(paths: list[str], username: str) -> None:
    """Assemble and write the full script."""
    script = f"""#!/bin/bash
{_generate_cleanup_section(paths)}
{_generate_mount_commands(paths)}
"""
    write_file(build_path("/usr/local/bin/script.sh"), script)

# BAD - one massive function doing everything
def _generate_script(paths: list[str], username: str) -> None:
    # 100+ lines of mixed concerns...
```

Similarly, if a step file grows beyond ~200 lines, consider splitting into multiple steps or extracting shared logic to `utils/`.

When splitting a step file, rename subsequent files to maintain alphabetical order. For example, if `d_setup_os_core.py` needs to split:
1. Keep first half as `d_setup_os_core.py`
2. Create `e_setup_os_extras.py` for second half
3. Rename `e_enable_persistence_service.py` → `f_enable_persistence_service.py`
4. Continue renaming: `f_` → `g_`, `g_` → `h_`, etc.
5. Update `__init__.py` exports and orchestrator calls

Don't be afraid to do this - maintaining clear, focused steps is worth the rename churn.

## Testing Changes

After modifying steps:
```bash
python3 -c "from steps import *; print('OK')"
python3 -m py_compile build.py rebuild.py
```

## Common Patterns

### Conditional host behavior
```python
host = get_host_config(hostname)
if isinstance(host, DesktopConfig):
    # desktop-only code
```

### Writing config files
```python
config_content = """[Section]
Key=Value
"""
write_file(build_path("/etc/app/config.conf"), config_content)
```

### Creating systemd services
```python
service = """[Unit]
Description=My Service

[Service]
ExecStart=/usr/bin/foo

[Install]
WantedBy=multi-user.target
"""
write_file(build_path("/etc/systemd/system/my.service"), service)
chroot("systemctl enable my.service")
```

### User home paths
```python
from utils.shell import user_home
home = user_home(username)  # Path("/mnt/build/home/{username}")
write_file(home / ".config/app/config", content)
chroot(f"chown -R {username}:{username} /home/{username}/.config")
```

---

## Maintaining This Documentation

**Update this file when:**
- Adding a new step (add to execution order table)
- Changing a step's signature or purpose
- Adding new common patterns
- Changing import conventions

**After adding a new step:**
1. Add row to appropriate table (Core Setup, Configuration, or Cleanup)
2. Ensure the example in "Adding a New Step" is still accurate
3. Add any new patterns to "Common Patterns" section

**Verification:**
```bash
# Verify table matches actual files
ls steps/[a-z]_*.py | wc -l  # Should match table row count (18)
```
