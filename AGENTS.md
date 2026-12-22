If `$HOSTNAME` returns one of `desktop`, `legion`, `macbook` & `deck`, then the Arch GNU/Linux system you are one is described by the contents of this repository.
Commit your changes upon every new bugfix/feature.
Other agents may be working on the same branch as you, be careful not to mix git commands.
Use a separate Git worktree for each concurrent agent; never share this working directory.
Put worktrees outside `~/consume`, `~/exist` and `~/produce` (`/tmp`, say): Proton Drive syncs those to every machine.
This checkout's files sync between the machines through Proton Drive, its `.git` doesn't:
on a machine whose git is behind, `git fetch origin && git reset origin/main` (it keeps the files).
Never write this checkout's files on any other machine (no `git checkout`, no copying): Proton Drive brings
them. Two machines writing the same file at once each upload it, and a later change of one then meets the
other's upload as a conflict, which keeps the older version in place. After a big change (many files moved),
wait until `proton_drive status --pending` lists nothing here before another machine's checkout is touched.
Make sure to merge your changes into main at the end, then finish the job:
`git push origin main` (the remote is the only copy outside this machine),
`git worktree remove <your worktree>` and `git branch -d <your branch>`.
Then bring this checkout's files up to main, or they stay old here and on every machine
(they run from here: the Digital Play Interface, for one): in this checkout,
`git fetch origin && git reset origin/main`, then `git checkout -- <file>` for each file
`git status` shows, but only the ones that are an earlier commit's copy
(`git hash-object <file>` is a blob of `git log --all --format=%H -- <file>`'s commits) or deleted here
while git added them. Any other is someone's work in progress: leave it and tell the user.
Once you understand what the user is working on, name the Konsole tab you run in
after it, in a few words, and rename it again when the topic changes:
`qdbus6 "$KONSOLE_DBUS_SERVICE" "$KONSOLE_DBUS_SESSION" setTabTitleFormat 0 "<summary>"`
(skip it when `$KONSOLE_DBUS_SESSION` is unset: you are not in Konsole).
A name the tab already has comes from an earlier session in it: replace it.

# Working in this repository

This repository builds the complete operating system of four machines
(`desktop`, `legion`, `macbook`, `deck`) from scratch: packages, system
configuration, sandboxed applications and the KDE Plasma desktop.
`sudo python build.py update` rebuilds the system image; the new image is used
from the next boot.

Read these two files before changing anything non-trivial:

- `doc/RECIPES.md`: step-by-step instructions for the common changes (add a
  package, add an app, add a service, host-specific settings, ...). **Start
  here; most tasks are a recipe.**
- `doc/ARCHITECTURE.md`: how the build and the installed system work.

## Where things are

| Path | What it holds |
| --- | --- |
| `config/base.toml`, `config/host/<host>/<host>.toml` | Packages, persistent directories, disks. Host files are merged over the base file. |
| `config/apps.py` | The app registry: launcher commands, app homes, replaced `.desktop` files. |
| `config/hosts.py` | Host names and host groups used by several steps. |
| `build.py` | Entry point. Calls the steps in `build/` in alphabetical order. |
| `build/` | One module per build step (`a_` ... `z_`). Longer prefixes are sub-steps of the shorter one (`la_` belongs to `l_`). |
| `util/shell.py` | The only way steps touch the target system: `chroot`, `write_file`, `build_path`, ... |
| `config/app/Digital Play Interface/` | The Digital Play Interface (game library and launcher, PyQt6): runs straight from this checkout, no rebuild for its changes; its own `AGENTS.md` describes it. Its game list is public (`library/games.tsv`); its personal data, where the games come from included (`sources.tsv`), is in its `data/`, gitignored and left off the install USB. |
| `config/app/<App>/` | Everything of one app: its sandbox launcher (`<App>.sh`, copied to `/usr/local/bin`) and what the build installs for it, its background services included (`config/app/Syncthing/`); named like the app in `config/apps.py`. `config/app/lib/` holds what several launchers share (`sandbox.sh`). |
| `config/service/<name>/` | Background jobs of this setup's own, nameless, with no home of their own (`media_ranking`, `git_checkouts`). A product-named one with its own `~/app` home is an app (`config/app/LLM Serve/`). |
| `config/system/<topic>/` | The operating system's: boot, packages, hardware, network, the desktop (`mkinitcpio`, `battery`, `Plasma`). |
| `config/setup/<topic>/` | How this setup keeps itself: persistence, renamed homes, backups, checks (`home_layout`, `backup`). |
| | A name that is a product's or a project's is spelled as it spells itself (`Proton Drive`, `qBittorrent`, `mkinitcpio`, `media_ranking`); any other is lowercase, words joined by `_` (`home_layout`). |
| `config/host/<host>/` | One machine's own: its `<host>.toml`, the files only its hardware needs (legion's NVIDIA power rules, ...), its `home/` files and its `package/` recipes. |
| `config/home/`, `config/host/<host>/home/` | Files copied verbatim into the user's home (host directory wins). |
| `config/<group>/<owner>/package/<name>/` | A package's recipe, next to the app, part of the system or machine it is for (`config/app/Oversteer/package/oversteer/`, `config/host/legion/package/...`): a locally patched package, or one the repositories lack (nothing comes from the AUR; `upstream.toml` ones follow their project's newest release). The build finds a recipe by its name. |
| `build/install/` | The live USB used for a fresh installation (`build/install/install`: its one command). |
| `.claude/skills/clean-torrents/` | A skill: tidying the downloads into the library. Public, so only general rules and made-up examples; what it knows of this library is in `private/clean_torrents/`. |
| `doc/llm-trials/` | Measurement reports of the local LLM setup (records, not code). |
| `doc/rom_hack/` | How the hacked ROMs are built (public): recipes with checksums, and the user's own patches. Never put a game or someone else's patch here; the rest of it is in `private/rom_hack/`. |
| `test/` | Unit tests. `python test.py` runs them. |
| `private/secrets/` | Git-ignored, synced by Proton Drive: the login password hash and the per-machine encrypted disk password (`change_password.py`). Never commit it, never print it. |

## Rules

1. **Never run `build.py install`:** it erases a disk. `sudo python build.py
   update` may be run to validate a change: it builds a new system image
   without touching the running system. Do not reboot and do not ask the user
   to; inspect the new image instead ("Check a rebuild without rebooting" in
   `doc/RECIPES.md`). Run it from a committed, clean worktree and never run
   two builds at once on the same machine (`build.py` takes
   `/run/x86-64-setup-build.lock` and refuses a second one). Builds on
   different machines may run in parallel: each one uses only its own disk.
   The lock can't protect a build's checkout: never remove, reset or
   recreate a worktree while a build runs from it (check
   `pgrep -f "[b]uild.py update"` first), or the build fails halfway.
2. **Run `python test.py` before every commit.** It needs no root and
   changes nothing on the machine. All test must pass. The run includes
   `ruff` and `shellcheck` (`test/test_lint.py`).
3. **Do not edit files outside this repository to change the system** (for
   example under `/etc` or `~/.config`). The home directory and `/` are
   rebuilt from this repository; manual edits disappear at the next boot.
4. **Paths:** inside a step, files of the new system are written with
   `write_file(build_path("/etc/..."), ...)`. Commands run inside the new
   system use `chroot("...")` and take normal absolute paths (`/etc/...`,
   never `/mnt/build/etc/...`).
5. **A change for one host must not affect the others.** Put host-only
   packages in `config/host/<host>/<host>.toml`, host-only files in
   `config/host/<host>/home/`, and host-only code behind a host check in the
   orchestrator (`build/l_configure_hardware.py`, `build/n_setup_apps.py`,
   `build/o_configure_session.py`).
6. **Keep one source of truth.** App lists live in `config/apps.py`, host
   groups in `config/hosts.py`, packages in the TOML files. Do not copy such a
   list into a step or a test.
7. **Scripts are files.** Do not write shell or JavaScript inside Python
   strings; put the script under `config/<group>/<topic>/` and install it with
   `copy_project_file`.
8. **Tests use `fake_build()`** from `util/testing.py` (example in
   `doc/RECIPES.md`, "Write a test"). Do not add `*_fn` parameters to
   functions to make them testable.
9. The paths `/home/max` and the user name `max` are hard-coded in `config/app/*/*.sh`
   and several `config/home/` entries. That is intentional; do not parameterize
   them as part of another change.
10. `doc/BOOT_SAFETY.md` describes the boot-file transaction
   (`util/boot_transaction.py`, `build/z_cleanup.py`), the two boot menu
   entries and how to recover from a build that does not work. Changes to
   steps `a`-`f` and `z`, to `util/boot_transaction.py` and to
   `config/system/mkinitcpio/` can make a machine unbootable: keep them minimal and
   say so explicitly when you make one.
11. **A sandbox never gets the session D-Bus socket.** Launchers use
   `sandbox_session_bus` from `config/app/lib/sandbox.sh`; what to do when an app
   needs one more service is in `doc/RECIPES.md`, "Give a sandboxed app
   access to a D-Bus service".
12. **This repository is public.** `private/` (gitignored, synced by Proton Drive,
   left off the install USB) is for private use: read its `README.md` before
   touching it. Never commit anything from it, Windows binaries, or a file,
   comment or commit message that names or describes what it holds.
   **How things work is public; what the user has and where it came from is not.**
   What may be said of `private/` is what `README.md` ("What isn't here"), this file and the
   clean-torrents skill say already: don't add to it. No site known for unlicensed
   copies is named, or hinted at, anywhere; examples are made up or freely shared works.
   `test/test_private_files.py` fails if such a file is tracked; a local
   pre-push hook refuses a push that names it. Never push with `--no-verify`.
13. **Keep `README.md` and `FEATURES.md` up to date**, in the same commit as the change.
   `FEATURES.md` lists what a user of the machines would notice: add, reword or remove its line
   when a feature comes, changes or goes (not for a fix or a refactor). One short line each, in
   its group, with the machines in bold when not all have it. `README.md` changes only when what it says
   does: the machines' hardware, how the system works, the paths it points to, what a fork must replace.
   Both are public and read first: no bank, employer or account names.

## Pending

Check these whenever you run `build.py update`, then delete an item once it
is done.

- **The USB SSD's old name.** Its Linux partition was `USB_SSD_1000GB` until 2026-12-22, now
  `USB_SSD_900GB` (mounted under that name from each machine's next build). Once all four machines
  are rebuilt, delete `MNT / "USB_SSD_1000GB"` from the Digital Play Interface's `play/scan.py`
  (`ROOTS` and `STORAGES`). On desktop, after its rebuild, point the Epic Games Launcher's Fortnite at
  `/home/max/mnt/USB_SSD_900GB/Fortnite` (its install record still names the old path).

- **legion: the kernel's own MT7927 driver.** Run `pacman -Si linux-cachyos`.
  If its version is 7.4 or newer, run `git revert a86bdf3` and delete
  `config/host/legion/package/mediatek-mt7927-dkms/` (the AUR recipe, kept here). That brings back
  `b07ee52`: legion drops `mediatek-mt7927-dkms` for the kernel's own driver
  plus `package/mediatek-mt7927-bt-firmware` (put it in `config/host/legion/package/`). Commit the revert and tell the
  user. The DKMS package stays until then only because the kernel's 7.3
  driver lacks the 4-way handshake timeout fix, and legion uses 6 GHz.
  After legion rebuilds, check that Wi-Fi connects on 6 GHz and reconnects
  after sleep, that Bluetooth works, and that `modinfo -n mt7925e` is under
  `kernel/`, not `updates/dkms/`.
