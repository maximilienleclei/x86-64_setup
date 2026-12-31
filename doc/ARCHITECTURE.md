# Architecture

How the installed system works, how `build.py` produces it, and the code
conventions that keep the two manageable. For task instructions see
[RECIPES.md](RECIPES.md).

## 1. The installed system

Every machine has one LUKS-encrypted Btrfs partition with these subvolumes:

| Subvolume | Role |
| --- | --- |
| `@clean` | The system image produced by `build.py`. Never booted directly. |
| `@clean.previous` | The image before the last update, behind the boot menu entry "Arch (previous build)" ([doc/BOOT_SAFETY.md](BOOT_SAFETY.md)). |
| `@failed` | Root left by a boot that failed, kept when the previous build is started instead. |
| `@` | The running root. **Recreated from `@clean` at every boot** (initramfs hook `config/system/mkinitcpio/impermanence/hook`). |
| `@persist` | Data that survives reboots. Mounted at `/persist`. |
| `@persist.snapshots/` | Read-only snapshots of `@persist`, one an hour, kept 48 hours, the oldest deleted sooner while the disk has less than 50 GiB free (`x86-64-setup-persist-snapshot.timer`). Mounted nowhere, so nothing that deletes through `/persist` reaches them. |
| `@build` | Exists only while `build.py` runs; becomes the next `@clean`. |

Consequences that every change must respect:

- **Anything written outside a persisted directory is gone after a reboot.**
  This includes `/etc`, `/usr`, and most of the home directory (`~/.config`,
  `~/.local`, ...).
- **Persisted directories** are listed in `persisting_dirs` in
  `config/base.toml`. At boot, `mount-persisting-dirs.service` bind-mounts
  each one from `/persist`. Notable entries: `~/app` (application state),
  `~/Downloads`, `~/.ssh`, NetworkManager connections, and Proton Drive's
  folders (`~/consume`, `~/exist`, `~/produce`: `persisting_moved` mounts them
  from where they are kept, `/persist/home/max/cloud`).
- **What the three Proton Drive folders hold:** `~/consume` what is read, watched,
  listened to and played (`play/digital/content/` is the game library,
  `play/digital/app/` the emulators' shared saves and settings, `app/` some
  apps' state per machine); `~/produce` what is made, this repository included;
  `~/exist` personal documents, which nothing here reads.
- **A Proton Drive folder on another drive:** `proton_drive_on_drive` in a host's file (the
  desktop's music library, `consume/listen/content`, on its HDD). Step p bind-mounts the drive's
  folder at its place in the home (fstab, `nofail`, after the persisted folders and the drive);
  the client gets it in `PROTONDRIVE_MOUNTED` and leaves it out, both ways, while nothing is
  mounted there, and the nightly hard-drive upkeep never rewrites what is in it (only defragments
  its files in place).
- **Configuration is not persisted; it is rebuilt.** To change a setting
  permanently, change this repository and rebuild.
- **Applications keep their state in `~/app/<Name>`.** Most GUI applications
  run in a bubblewrap sandbox (`config/app/<Name>/<Name>.sh`) whose home directory is
  `~/app/<Name>`; they cannot see the rest of the home directory. Blocks
  shared by several launchers are shell functions in `config/app/lib/sandbox.sh`
  (installed as `/usr/local/lib/x86-64-setup/sandbox.sh`). A sandbox never gets
  the session D-Bus socket itself, only a filtered proxy of it
  (`sandbox_session_bus`); the reason and the rules are at the top of the
  D-Bus section of that file.

## 2. The build

```
sudo python build.py install   # live USB only: ERASES the disk, fresh system
sudo python build.py update    # running system: build a new @clean
```

`update` assembles a complete new system in `@build` (mounted at
`/mnt/build`) while the current system keeps running, then promotes it to
`@clean` and publishes the new kernel/initramfs to the EFI partition. The
running system is unchanged until the next reboot. If any step fails, `@clean`
and the boot files stay as they were. If the build succeeds but the new
system does not work, the boot menu entry "Arch (previous build)" starts the
image from before the update, and `sudo x86-64-setup-failed-boot` shows the
logs of the failed boot ([doc/BOOT_SAFETY.md](BOOT_SAFETY.md)).

`build.py` detects the host (`config/util.py`), loads its configuration
(`config/loader.py`) and calls the steps in order:

| Step | Module | What it does |
| --- | --- | --- |
| a | `a_wipe_partition_format` | (install only) partition, LUKS, Btrfs |
| b | `b_create_mount_subvolumes` | create `@build`, mount it at `/mnt/build` |
| c | `c_mount_persisting_dirs` | bind-mount persisted directories into the build; generate the boot-time mount script |
| d | `d_setup_os_core` (+ `da`-`dd`) | pacman configuration, `pacstrap` of `packages.core` |
| e | `e_enable_persistence_service` | boot-time persistence services |
| f | `f_setup_bootloader` | systemd-boot entry, mkinitcpio hooks |
| g | `g_setup_user` | user account (password hash from the git-ignored `private/secrets/`, see `util/login_password.py`; `build.py update` also syncs the disk password, `util/disk_password.py`), sudo, SSH key |
| h | `h_install_packages` (+ `hc`, `hd`, `he`) | `packages.extra` from the repositories, the recipes in the `package/` folders (`he`: from each project's newest release), locally patched packages; never the AUR |
| i | `i_enable_services` | system services, KWallet |
| j | `j_configure_system` | hostname, locale, timezone, firewall (`config/system/firewall/`), LLMNR off |
| k | `k_configure_gpu` | GPU environment variables |
| l | `l_configure_hardware` (+ `la`-`lf`) | battery, keyboard, logind, per-host hardware fixes, Deck GPU memory ceiling |
| m | `m_copy_home_files` | rename `~/app` homes listed in `RENAMED_APP_HOMES` (`ma_rename_app_homes`); copy `config/home/` into the home directory |
| n | `n_setup_apps` (+ `na`-`ng`) | launcher commands, app services, Brave, app data, `x86-64-setup-check` |
| o | `o_configure_session` (+ `oa`-`of`) | SDDM, Plasma panel/tray/settings, Dolphin |
| p | `p_setup_storage` | extra disks in fstab, USB mount rules |
| q | `q_setup_drivers` | out-of-tree drivers (currently disabled) |
| r | `r_prune_caches` | prune the persistent pacman and patched package caches, remove old AUR checkouts (best effort) |
| s | `s_sign_boot_files` | with the EAC kernel (desktop): sign and check the boot files for Secure Boot, add the Easy Anti-Cheat entry |
| t | `t_link_resolv_conf` | after the last command in the new system: `/etc/resolv.conf` links to systemd-resolved's stub file, so that sandboxed apps find the tailnet's short names |
| z | `z_cleanup` | unmount; on success publish boot files and promote `@build` |

Naming: a module with a longer prefix is part of the step with the shorter
prefix. `build/l_configure_hardware.py` calls functions from `la_`, `lb_`, ...;
`build/la_configure_battery.py` gathers `laa_` ... `laf_`. The files were split
to keep each one small; the *orchestrators* (`l_`, `n_`, `o_`) are the place
to see what runs on which host and in which order.

`sync_home_files.py` is a shortcut that copies only `config/home/` into the
running home and into `@clean`, without a rebuild.

## 3. Configuration

- `config/base.toml`: settings and packages for every host.
- `config/host/<host>/<host>.toml`: merged over the base file
  (`config/loader.py:deep_merge`). **Lists are concatenated**, so a host file
  adds packages to the base lists; scalars are replaced. A host removes a base
  package with `packages.exclude`. Unknown or missing keys are rejected with
  a `ConfigError`.
- `config/emulator.toml`: RetroArch's packages, and ordered lists of its cores
  (downloaded from libretro's buildbot, `build/hd_retroarch_cores.py`) and of
  the standalone emulator packages. A host installs a prefix of each ordered
  list, chosen by `retroarch_level` / `emulator_level`.
- `config/config.py`: the `Config` dataclass. A new top-level TOML key needs a
  field here and must be passed to the step that uses it in `build.py`.
- `config/apps.py`: the **app registry** (see its module docstring). The steps
  `na`, `ne`, `nf` and `util/dot_desktop.py` derive everything per-app from it.
- `config/hosts.py`: `HostName`, `HOSTS`, and host groups used by more than
  one step (`TAILSCALE_HOSTS`, `PLASMA_PANEL_OUTPUT`).
- `config/util.py:detect_hostname`: identifies the machine from its hardware.

Packages are split in two lists: `packages.core` is installed by `pacstrap`
(step d) and must contain what is needed to boot and to build packages;
`packages.extra` is installed by pacman (step h), from the repositories only.
A name in `packages.extra` that has a recipe is built from it instead
(`util/local_package.py`, which finds `package/<name>/` next to what the package is
for): `PKGBUILD` as it is, or `PKGBUILD.in` with `upstream.toml`, filled in from the
project's newest release (`build/he_upstream_packages.py`). Nothing comes from
the AUR.

## 4. Writing step code

Everything a step does to the new system goes through `util/shell.py`:

| Helper | Use |
| --- | --- |
| `build_path("/etc/x")` | Host-side `Path` of a file in the new system (`/mnt/build/etc/x`). |
| `user_home(username)` | Host-side `Path` of the user's home in the new system. |
| `write_file(path, text, mode=None)` | Write a file (creates parent directories). Use `mode=0o755` for executables. |
| `copy_project_file("config/app/X/X.sh", build_path("/usr/local/bin/x"), mode=0o755)` | Copy a file from this repository. |
| `read_project_file("config/x/y.sh")` | Text of a repository file, for payloads with `@NAME@` placeholders. |
| `chroot("command")` | Run a command as root inside the new system. A failure raises `CommandError`, which stops the build (cleanup still runs). Pass `check=False` to handle the return code yourself. |
| `chroot_user("command", username)` | Same, as the user. The command may contain any quotes. |
| `run_cmd("command")` | Run a command on the build host (rarely needed in steps g-q). |
| `remove_path(path, ...)` | Delete files/symlinks if they exist. |
| `enable_unit(unit_dir, target, unit)` | Enable a systemd unit by creating its `.wants` link. |
| `PROJECT_ROOT` | This repository. |

Two kinds of paths appear in a step and must not be mixed up:

- **Host-side paths** (`build_path(...)`, `user_home(...)`) for Python file
  operations: `/mnt/build/home/max/...`.
- **Target paths** in anything executed by `chroot(...)` and in any file
  *content*: `/home/max/...`.

Other conventions:

- `systemctl enable` works in the chroot for *system* units. For *user* units
  use `enable_unit(build_path("/etc/systemd/user"), "graphical-session.target", "x.service")`.
- Files created by root inside the home directory are chowned to the user at
  the end of the build (`build.py`), and by step m.
- A function that another module calls (normally the orchestrator) has a
  plain name: `setup_tlp`. A helper used only inside its own module starts
  with `_`.
- **Scripts and long configuration files are real files, not Python
  strings.** Shell, JavaScript and Python payloads live under `config/<group>/<topic>/`
  (launchers too: `config/app/<App>/`) and are installed with `copy_project_file`. A
  payload that needs one value filled in uses an `@NAME@` placeholder and
  `read_project_file(...).replace("@NAME@", value)`. Only short systemd units
  and config snippets, and text that is generated from data, stay inline.
  Inline text rules: in a normal string write `\\` for a backslash; in an
  f-string write `{{` and `}}` for braces.
- Plasma "update scripts" (`util/plasma.py`) run once per user. To change what
  an existing script does on machines where it already ran, add a script with
  a new file name.

## 5. Tests

`python test.py` runs everything in about 15 seconds without root, network or
side effects: each test class in one of a pool of processes, side by side (the
Digital Play Interface's pytest split in parts, `test/test_digital_play_interface.py`).
A class therefore shares no state with another: a test that needs some sets it up
itself. `python test.py -j1` (or `python -m unittest discover -s test`) runs them
one after the other.

- `util/testing.py:fake_build()` gives a test a temporary build root and
  records every command instead of running it. It works for any step.
- `test/test_build_smoke.py` runs steps e-q for all four hosts in a fake
  build and checks that every launcher points to an installed command.
- `test/test_registry.py` checks `config/apps.py` and `config/hosts.py`
  against the files and package lists.
- `test/test_lint.py` runs `ruff` (rules in `ruff.toml`) over the Python code
  and `shellcheck` over every shell script. A tool that is not installed is
  skipped, not failed.
- The other files test one feature each, mostly by asserting on the content
  of generated files and on recorded commands.

Older test redirect a single module with
`patch.object(module, "build_path", ...)`. That still works for functions
defined in that module; new test should use `fake_build()`.

What the test cannot check: whether a package exists, whether a command
succeeds on a real system, whether a sandboxed app starts. Say so when you
hand over a change that depends on those.

## 6. Other components

- `config/app/Pi/`, `config/app/Pi/Pi.sh`: the Pi coding-agent sandbox and its gateway
  (`config/app/Pi/README.md`).
- `config/app/LLM Serve/`: local LLM controller, profiles and tuning records
  (`config/app/LLM Serve/README.md`). Trial reports and raw measurement results are in
  `doc/llm-trials/`; they are records, not code.
- `config/<group>/<owner>/package/<name>/`: a package's recipe, next to what it is for: a patch plus helper that rebuilds a repo package with the
  patch after each upgrade (installed by step h), or a whole recipe of our own
  (`PKGBUILD` alone, built by `util/local_package.py`: Proton Drive).
- `build/install/`: builds and flashes the live USB (`build/install/README.md`).
- `config/home/.local/share/plasma/plasmoids/org.prosume.plasma.kickoffflat/`:
  a modified copy of KDE's application launcher.
- `config/app/Headscale/` (desktop only, `setup_headscale()` in step n): the
  tailnet's own coordination server, at
  `https://headscale.maximilien.leclei.net:8443`. A 5-minute timer
  (`headscale_ddns.py`) keeps the router's port 8443 forwarded over UPnP and
  the Porkbun DNS record on the home IP; a timer after boot and weekly (`headscale_cert.sh`,
  lego) renews the Let's Encrypt certificate through Porkbun's DNS; the
  NetworkManager dispatcher `90-headscale-return-route` sends replies to
  internet clients back through the router instead of Proton VPN. The Porkbun
  key is `private/secrets/porkbun_api.json`. Only the computers and the Pixel's
  Headscale profile (20, node `phone`) are on the tailnet; the desktop is that
  profile's exit node (`90-tailscale-exit-node.conf`). The other phones,
  tablet and TV are on Proton VPN and reach the desktop's public ports. Devices: `sudo headscale nodes list`; add one with
  `sudo headscale auth register --auth-id … --user max`, then tag it
  (`sudo headscale nodes tag -i <id> -t tag:trusted`); `acl.hujson` lets an
  untagged device reach nothing.
- `config/service/media_ranking/` (desktop only, `setup_media_ranking_export()` in
  step n): a path unit watches Brave's `Bookmarks` file and publishes the
  `consume` folder to the public `media_ranking` repository (its checkout is
  Proton Drive's `produce/media_ranking`) as an importable bookmarks HTML
  file, committed and pushed on each change. Only bookmarks named like a
  ranking (`μ rating`, `# ratings`, `f(...)`, `misc`, `revenue`, `popular`)
  are published; any other name stays private. Brave sync brings every
  machine's bookmarks to the desktop.
- `config/setup/post_install_check/` (every host, `ng_install_post_install_check`):
  `x86-64-setup-check` lists what is still missing or broken on the machine
  after an install or a rebuild, read-only, with what to do for each problem
  (doc/RECIPES.md, "Check a machine after an install or a rebuild"); what the
  host should have is in `/etc/x86-64-setup/post-install-check`, written by the
  build.
- `config/service/git_checkouts/` (every host, `setup_git_checkouts()` in step n):
  Proton Drive never syncs `.git`, so as soon as Choose files or the selection brings a folder here, and once Proton Drive
  is ready (at login), each machine records its checkouts' remotes in
  `private/secrets/git_remotes/<host>.json` and gives a checkout folder that arrives
  without `.git` its `.git` back from the remote (doc/RECIPES.md, "Get a git
  checkout's .git back").
- `config/app/Clipboard Sync/`: Clipboard Sync, one clipboard (text, images, files) for
  every computer and Android device (whose app is AArch64_setup's
  `Clipboard Sync/`). The desktop runs the hub (`setup_clipboard_sync()` in step n),
  reachable from the internet on port 1765 behind per-device client
  certificates that it accepts only while the device is listed in
  `~/app/Clipboard Sync/devices` (`clipboard_sync_device_cert.sh` adds it; deleting its
  line revokes it); the other computers run it as a
  client (`setup_clipboard_sync_client()`), with their certificate from
  `private/secrets/clipboard_sync_devices/<host>.*`. The module's docstring has the rest.
- `config/app/Pi/remote.py` (desktop only): Pi Remote's hub, Pi sessions started and
  used from the phone (AArch64_setup's `Pi Remote/`) through `pi --mode rpc`,
  on the tailnet address only (port 1766), behind Clipboard Sync's certificates and its own device list,
  `~/app/Pi/remote-devices` (`setup_pi_remote()` in step n). `config/app/Pi/README.md`
  has the rest.
- `config/app/Jellyfin/` (desktop only): Jellyfin runs in rootless podman
  (`config/app/Jellyfin/Jellyfin.sh`, user service `jellyfin.service`, port 8096) with no
  capability, `no-new-privileges` and the media mounted read-only (it keeps
  its metadata, art and subtitles in its own folders). For the devices on
  Proton VPN, whose apps can't present a client certificate, Caddy
  (`x86-64-setup-jellyfin-proxy.service`, `setup_jellyfin_proxy()` in step n:
  a throwaway user, no capability, read-only system) answers on port 8920
  (forwarded by `headscale_ddns.py`, replies routed by
  `90-headscale-return-route`) with Headscale's certificate, which also names
  `jellyfin.maximilien.leclei.net`. Only `https://jellyfin.maximilien.leclei.net:8920/<secret>/…`
  reaches Jellyfin, path unchanged (its Base URL is `/<secret>`, and
  127.0.0.1 is its known proxy, so it sees the clients' addresses);
  anything else is an empty 404 that names no software. The administration
  API (settings, restart, logs, plugins, tasks, API keys, devices,
  libraries, user policies, ...) and deleting items are refused even under
  the secret. The secret is `private/secrets/jellyfin_path` (32 or more URL-safe
  characters), installed root-only as `/etc/x86-64-setup/jellyfin_proxy.env`;
  without it the proxy never starts. **A lost device:** write a new secret,
  rebuild, set Jellyfin's Base URL to it, and enter the new address on every
  device. A daily user timer (`jellyfin_update.sh`) pulls the image and
  restarts Jellyfin when it changed. Jellyfin's users (its own settings, not
  this repository): `max`, which the devices log in with, is not an
  administrator and is locked after 3 failed logins; `admin` is the
  administrator, refused from the internet (Jellyfin's *remote access* off), its
  password in `private/secrets/jellyfin_admin_password`.
  The settings this repository decides are in `config/app/Jellyfin/settings/`: its custom
  CSS (`custom.css`, which hides parts of the interface in every client), the plugins, the
  libraries hidden from `max`, some library settings, music's album artists (each
  album's and track's the artist folder it is in) and album names (the album folder's), set
  in Jellyfin's database and locked so that the audio files stay untouched
  (`settings.toml`). Lyrics are inside the tracks and covers files beside them (`cover.jpg`), which
  Waves (and Lavender, for lyrics) writes as it downloads them (`config/app/Waves/`) and Jellyfin reads. The Jellyfin
  mirror (`jellyfin_mirror.py`, the user service `jellyfin-mirror.service`) puts each one back
  in every pass whenever Jellyfin's differs, through Jellyfin's API; everything else Jellyfin
  decides, and the mirror keeps it in Proton Drive. A pass runs when something changed, never
  on a timer but once a day: Jellyfin's Webhook plugin (which the mirror installs and points at
  itself, `127.0.0.1:47128`) posts each item added or deleted, watched state or favourite
  saved and playback stopped; Jellyfin's journal says when a task (a scan) is done or Jellyfin
  has started; inotify, when the mirror's folder or Jellyfin's settings files change. It also
  watches every folder of the music libraries and has Jellyfin scan them 30 s after a file
  arrives, at most every 2 minutes: Jellyfin's own watcher waits for a minute without a change,
  which a download that keeps going (through Proton Drive) never leaves it.
  The plugin's other entry the mirror sets up posts each playback's start, progress and stop to
  qBittorrent's speeds (`config/app/qBittorrent/transfer_speed.py`, `127.0.0.1:47129`), which
  stop torrents while something plays; the upkeep's and Jellyfin's units' `ActiveState`
  (systemd's `PropertiesChanged`) and inotify on qBittorrent's password file and log tell it the rest.
- `config/app/Jellyfin Desktop/` (legion only): the desktop's Jellyfin's player, sandboxed, for
  the Dolby passthrough to the TV. Its launcher first puts `settings/settings.toml` (passthrough,
  the HDMI output, Jellyfin's classic layout) into each of its profiles' `jellyfin-desktop.conf`
  (`settings/apply_settings.py`); the rest of that file, and the sign-in, stay the app's.
