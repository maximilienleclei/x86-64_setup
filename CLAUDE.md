# Arch Linux Immutable Installation Framework

## Project Overview

This is an automated Arch Linux installation system designed for **immutable/reproducible deployments** across multiple machines. It uses btrfs snapshots to maintain a "golden image" that gets restored on every boot.

## Architecture

```
arch/
├── build.py          # Fresh install orchestrator (wipes disk)
├── rebuild.py        # System rebuild (preserves data, rebuilds OS)
├── config/           # TOML-based configuration system
│   ├── base.toml     # Shared config (username, packages)
│   ├── extra/        # Extra configs
│   └── host/         # Host-specific overrides (desktop.toml, laptop13.toml, deck.toml)
├── util/             # Infrastructure helpers
│   ├── shell.py      # Command execution, file I/O helpers
│   └── misc.py       # Partition path helper
├── step/             # Installation steps (a-z ordering)
├── home_file/        # Pre-configured dotfiles per host
├── initcpio_impermanence/  # Custom initramfs hooks
└── script/           # Standalone scripts
```

## Key Concepts

### Immutability via Btrfs Snapshots
- `@` - Active root (restored from @clean on boot)
- `@clean` - Golden image (promoted from @build after successful install)
- `@build` - Working build environment (deleted after install)
- `@persist` - Persistent user data (survives reboots)
- `@storage` - Large file storage

### Host-Specific Configuration
Host-specific data lives in TOML config files (`config/host/*.toml`). Host-specific logic lives directly in the step files that need it:
```python
# Data from TOML (gpu_env_vars, default_session, packages, etc.)
write_file(env_path, config.gpu_env_vars)

# Logic in steps uses simple hostname checks
if hostname == "laptop13":
    setup_tlp()
```

### Shell Helpers (`util/shell.py`)
```python
from util.shell import run_cmd, chroot, chroot_user, write_file, build_path, BUILD_ROOT

run_cmd("command")                    # Run on host
chroot("command")                     # Run in arch-chroot /mnt/build
chroot_user("command", username)      # Run as user in chroot
write_file(path, content, mode=0o755) # Python file I/O with logging
build_path("/etc/foo")                # Returns Path("/mnt/build/etc/foo")
BUILD_ROOT                            # Path("/mnt/build")
```

## Conventions

### Step Naming
Steps are alphabetically ordered (a-z) to indicate execution sequence:
- `a_` through `g_` - Core setup (disk, subvolumes, pacstrap, bootloader, user)
- `h_` through `q_` - Configuration (packages, services, apps, storage)
- `z_` - Cleanup (always runs last via finally block)

### Adding New Steps
1. Choose appropriate letter based on dependencies
2. Create `step/{letter}_{name}.py`
3. Export from `step/__init__.py`
4. Add call in `build.py` and/or `rebuild.py`

### Host-Specific Logic
**DO**: Put host-specific data in `config/host/*.toml`, host-specific logic in the relevant step
**DON'T**: Create shared abstraction layers for host differences

### File Operations
**DO**: Use `write_file()` for creating files (logs, creates parents)
**DON'T**: Use shell heredocs (`cat << EOF`)

### Chroot Commands
**DO**: Use `chroot("systemctl enable foo")`
**DON'T**: Use `run_cmd("arch-chroot /mnt/build systemctl enable foo")`

## Hosts

| Host | CPU | GPU | Special |
|------|-----|-----|---------|
| desktop | Ryzen 7 7700X | AMD RX 7700/7800 XT | CachyOS znver4 repos |
| laptop13 | Intel i5-7360U | Intel iGPU | TLP power management, CS8409 audio driver |
| deck | Ryzen 5 5500U | AMD APU | Gamescope session |

## Important Notes

- **Build root**: Always `/mnt/build` during installation
- **Persistence**: Directories in `config.persisting_dirs` survive reboots
- **Config merging**: Lists concatenate, dicts merge, scalars replace
- When adding bash commands, check if it should run in chroot or on host

---

## Maintaining This Documentation

These `CLAUDE.md` files exist to help AI agents understand the codebase without loading every file. Keep them updated!

### When to Update Documentation

| Change Type | Update Required |
|-------------|-----------------|
| New step file | Update `step/CLAUDE.md` table |
| New helper function | Update `util/CLAUDE.md` |
| New host config | Update hosts table above, add `config/host/*.toml` |
| New convention | Add to Conventions section |
| Architecture change | Update Architecture diagram |
| Renamed/moved files | Update all path references |

### Documentation Files

| File | Purpose | Update When |
|------|---------|-------------|
| `CLAUDE.md` | Project overview, architecture, conventions | Major changes, new concepts |
| `step/CLAUDE.md` | Step reference, patterns, how to add steps | New steps, changed signatures |
| `util/CLAUDE.md` | Helper reference | New helpers |

### Quality Checklist

Before finishing work on this codebase, verify:

- [ ] All public functions have type hints
- [ ] No hardcoded `/mnt/build` paths (use `build_path()` or `BUILD_ROOT`)
- [ ] Host-specific data in TOML, host-specific logic in the relevant step
- [ ] New files follow naming conventions (`{letter}_{name}.py` for steps)
- [ ] `__init__.py` exports are updated for new modules
- [ ] CLAUDE.md files reflect current state

### Keeping Docs in Sync

After significant refactoring:
1. Run `ls step/*.py` and verify `step/CLAUDE.md` table matches
2. Run `ls util/*.py` and verify `util/CLAUDE.md` files section matches
3. Check that code examples in docs still work
4. Verify import paths are correct (step/, util/)
