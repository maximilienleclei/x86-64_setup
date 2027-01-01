# Recipes

Step-by-step instructions for the usual changes. Each recipe lists every file
to touch. Background: [ARCHITECTURE.md](ARCHITECTURE.md).

After any recipe:

```
python test.py        # must pass
git add -A && git commit   # one commit per feature or fix
```

Then apply or validate it as described in [Apply a change](#apply-a-change).

Contents:
[Apply a change](#apply-a-change) ·
[Check a rebuild](#check-a-rebuild-without-rebooting) ·
[Check a machine](#check-a-machine-after-an-install-or-a-rebuild) ·
[Secrets](#make-your-own-secrets) ·
[Package](#add-or-remove-a-package) ·
[Game](#add-a-game-to-the-library) ·
[BIOS and keys](#give-the-emulators-their-bios-firmware-and-keys) ·
[Where to get things](#where-to-get-things) ·
[Sandboxed app](#add-a-sandboxed-app) ·
[Script qBittorrent](#script-the-running-qbittorrent) ·
[Remove an app](#remove-an-app) ·
[Brave web app](#add-a-brave-web-app) ·
[Patched package](#patch-a-repository-package) ·
[Home file](#add-or-change-a-file-in-the-home-directory) ·
[Hide a menu entry](#hide-an-application-menu-entry) ·
[System file](#add-a-system-configuration-file) ·
[Service](#add-a-systemd-service) ·
[Host-specific](#make-something-host-specific) ·
[Plasma setting](#change-a-kde-plasma-setting) ·
[Persist a directory](#persist-a-directory-across-reboots) ·
[Config option](#add-a-configuration-option) ·
[Host](#add-a-host) ·
[Test](#write-a-test)

---

## Apply a change

| What changed | Command | Takes effect |
| --- | --- | --- |
| Only files under `config/home/` | `sudo python sync_home_files.py` | Immediately (apps may need a restart) |
| Anything else | `sudo python build.py update` | After the next reboot |

`build.py update` needs network access and takes about ten minutes when the
package caches are warm (longer when a package recipe must be rebuilt).
The currently running system is not modified by it. Never run
`build.py install`.

## Check a rebuild without rebooting

Run the build from a clean, committed checkout and keep the log:

```
sudo python build.py update > /tmp/x86-64-setup-update.log 2>&1
grep -n "build complete\|✗" /tmp/x86-64-setup-update.log
```

"Arch update build complete" means every step succeeded and the image was
promoted. Two `✗` lines are normal: the `qca-qt6` version probe and
`fuser -km /mnt/build`. Any other `✗` is the command that stopped the build;
a failed build leaves the previous image and boot files in place.

Then look inside the new image, which is the `@clean` subvolume:

```
sudo mkdir -p /mnt/clean-inspect
sudo mount -o ro,subvol=@clean /dev/mapper/root /mnt/clean-inspect
ls /mnt/clean-inspect/usr/local/bin            # installed launcher commands
cat /mnt/clean-inspect/etc/...                 # the file your change writes
pacman --root /mnt/clean-inspect --dbpath /mnt/clean-inspect/var/lib/pacman -Q <package>
sudo umount /mnt/clean-inspect && sudo rmdir /mnt/clean-inspect
```

Always mount it read-only and always unmount it again. Persisted directories
(`~/app`, `~/produce`, ...) appear empty there: they live in `@persist`.

The boot files are on the EFI partition, already mounted at `/boot`:

```
sudo bootctl list --no-pager                   # "Arch" first and default
sudo cat /boot/loader/entries/arch.conf
sudo cat /boot/loader/entries/arch-previous.conf   # exists from the second update on
sudo lsinitcpio /boot/initramfs-*.img | grep hooks/
```

## Recover from a build that does not work

Choose **Arch (previous build)** in the boot menu, then run
`sudo x86-64-setup-failed-boot`. The full procedure, and what each log covers,
is in [doc/BOOT_SAFETY.md](BOOT_SAFETY.md), "When a new build does not work".

To try something on the running system first, the user (or you, when asked)
may edit the live file with sudo, for example
`/usr/local/bin/x86-64-setup-steam`. Such an edit is lost at the next reboot,
so the repository must receive the same change.

## Change the password

One password is both the login password and the disk (LUKS) password of every
machine. Nothing of it is in git (the repository is public): it lives in the
git-ignored `private/secrets/` of the checkout, synced by Proton Drive (never on the live
USB):

| File | What it is |
| --- | --- |
| `private/secrets/login_password_hash` | yescrypt hash, used for the login password |
| `private/secrets/disk_password/<host>.enc` | the password, encrypted for that machine only |
| `private/secrets/machine_keys/<host>.pem` | each machine's public key |
| `private/secrets/password_changed` | when and on which machine it was last changed |

Each machine also keeps, in the root-only persisted
`/var/lib/arch-setup-disk-password`, its private key and a key file that lets
it change its own disk password.

Change it:

1. `sudo python change_password.py` on any machine set up for it. It asks for
   the new password and changes the login password there right away.
2. `sudo python build.py update` on that machine: once the build succeeds,
   the disk gets the new password together with the new image.
3. Each other machine takes it at its next `sudo python build.py update`,
   which first asks `Apply it to this machine? [y/N]`. Answer `y` only if you
   made that change: anyone with access to your Proton Drive could plant one.
   Without an answer (no terminal), the machine keeps its password.

The two passwords never split: an update changes the disk only after the build
succeeded, completes a disk change that was interrupted, and a declined or
failed change keeps the old password for both.

`build.py install` asks for the password once, before erasing anything, and
uses it for the disk and the login. With `private/secrets/` on the live USB it must
match the synced password (typos are caught); without it, it is asked twice.

Once per machine, to let it change its disk password on its own: after a
fresh install, sign in to Proton Drive and run `sudo python change_password.py
setup`; on a machine installed before this existed, run `sudo python build.py
update` and reboot first. It asks for the current disk password, and for the
synced password if the machine cannot read it yet. Then run `sudo python
build.py update` to give the disk the synced password.

Do not use `passwd` or `cryptsetup luksChangeKey` for a lasting change: the
next update replaces both with the synced password. Without `private/secrets/`,
`update` keeps the running system's login hash and leaves the disk alone. If the disk refuses a password, see
`doc/BOOT_SAFETY.md`.

## Make your own secrets

`private/secrets/` is git-ignored: a clone has none. `build.py update` refuses to run without the
folder, so make it (`mkdir -p private/secrets && chmod 700 private/secrets`), then the files of the
features you want. What needs a missing file is skipped, most with a warning in the build's log;
`x86-64-setup-check` lists the files the machine lacks.

| File in `private/secrets/` | For | How to make it |
| --- | --- | --- |
| `login_password_hash`, `disk_password/`, `machine_keys/`, `password_changed` | The shared login and disk password | `sudo python change_password.py` ([above](#change-the-password)) |
| `krdp_password` | Remote control between the machines | Any long random text: `openssl rand -hex 32` |
| `location.json` | Night Light's sunset and sunrise | `{"latitude": 48.9, "longitude": 2.4}`, rough is enough |
| `clipboard_push_key` | Clipboard Sync: the key its devices share | `openssl rand -hex 32` |
| `clipboard_sync_tls.key`, `.crt` | Its hub's HTTPS certificate | The first `openssl req` command in `setup_clipboard_sync()` (`build/nb_setup_app_services.py`) |
| `clipboard_sync_ca.key`, `.crt` | What signs its devices' certificates (Pi Remote's and adb Tunnel's too) | The second one there |
| `clipboard_sync_devices/<host>.key`, `.crt` | Each other computer's certificate | `"config/app/Clipboard Sync/clipboard_sync_device_cert.sh" <host> private/secrets/clipboard_sync_devices`, on the hub |
| `porkbun_api.json` | Headscale's and Jellyfin's DNS record and certificate | `{"apikey": "...", "secretapikey": "..."}`, from Porkbun's API page; another registrar means changing `config/app/Headscale/` |
| `jellyfin_path` | The secret address Jellyfin answers at from the internet | 32 or more of `A-Z a-z 0-9 _ -`: `openssl rand -hex 32` |
| `jellyfin_admin_password` | Only a note of it: nothing reads it | |
| `steamgriddb_key` | The game library's artwork | A free API key from your SteamGridDB account's preferences |
| `nicotine_wireguard.conf` | Nicotine+'s own Proton VPN tunnel and forwarded port (desktop) | On Proton's site, *Downloads → WireGuard configuration*: GNU/Linux, a P2P server, NAT-PMP on |
| `syncthing_devices.json` | The Android devices Syncthing shares with | `{"<name>": "<device ID>"}`, the ID as the device's Syncthing shows it |
| `git_remotes/`, `state/` | What each machine records of itself | Made by the machines |

## Add or remove a package

1. Decide where it belongs:
   - every host: `packages.extra` in `config/base.toml`;
   - one host: `packages.extra` in `config/host/<host>/<host>.toml`;
   - needed to boot or to build packages (kernel, firmware, microcode):
     `packages.core` instead of `extra`.
2. Add the line, with a short comment saying why:
   `"ripgrep", # Pi repository searches`
3. Nothing is installed from the AUR: a name in the list is taken from the
   repositories, unless a recipe folder of that name holds its recipe: a
   `package/<name>/` next to what it is for (`config/app/<App>/`, `config/system/<topic>/`, `config/host/<host>/`); the build finds it by its name, and a name
   found twice stops it (`test/test_recipes.py`). For software
   the repositories don't have:
   - **Its project publishes releases** (GitHub releases, or a fixed URL
     that always serves the newest file): write `package/<name>/upstream.toml`
     (where the files come from) and `package/<name>/PKGBUILD.in` (how they
     are installed; `@PKGVER@` and `@SOURCES@` are filled in). Step h builds
     it from the newest release at every update, checked against the
     checksums GitHub publishes; nobody changes a version by hand. The
     format is in `build/he_upstream_packages.py`'s docstring (examples:
     `config/app/Ludusavi/package/ludusavi/`, `config/app/Steam/package/steamcmd/`).
   - **Otherwise** (a kernel module, say): copy an AUR recipe's files into
     `package/<name>/` after reading them and its sources (no `SKIP`
     checksums). Step h builds it from that recipe, so only a change made
     here reaches the machines; its version is updated here by hand
     (example: `config/host/macbook/package/applesmc-next-dkms/`).

To remove: delete the line, then search for the package name in the whole
repository (`rg -n '<package>'`). If `config/apps.py` has an `App` with that
`package`, follow [Remove an app](#remove-an-app).

To leave out, on one host, a package that `config/base.toml` installs
everywhere, name it in that host's file (host lists are appended to the base
lists, so deleting is not possible any other way):

```toml
[packages]
exclude = ["kate"]
```

A name in `exclude` that no list contains stops the build with an error.

Emulators are different: they live in the ordered lists in
`config/emulator.toml`, and each host installs the first N entries
(`retroarch_level` / `emulator_level` in the host file). Append new entries
where their hardware requirement fits; inserting in the middle shifts what
weaker hosts install. A host leaves cores of its prefix out with
`retroarch_exclude` (the desktop's and the legion's: the DS and 3DS, played on
the Deck and the phones).

RetroArch's cores are not packages: `cores` lists their file names
(`<name>_libretro.so`), and `build/hd_retroarch_cores.py` downloads them from
libretro's buildbot at every build, as the Android devices do, so a game plays
the same on both. A core is added by its name on the buildbot
(`https://buildbot.libretro.com/nightly/linux/x86_64/latest/`); the Digital
Play Interface finds it through `RETROARCH_CORES` in its `play/emulator.py`.

Proton Drive is this repository's own client, in `config/app/Proton Drive/` (MIT: it
grew from kosidhar/proton-drive and Proton's Drive SDK; its `AGENTS.md` has its
rules and checks). `config/app/Proton Drive/package/proton_drive/PKGBUILD` builds it from that folder
(`build/hc_proton_drive.py`), again whenever the code or the recipe changes. It
installs the sync daemon (`proton_drive`), its tray icon and the Choose files
window (no Dolphin right-click menu). Its folder is the home, of which only `~/consume`,
`~/exist` and `~/produce` sync (`proton_drive_sync_only`; kept in `/persist/home/max/cloud/Proton Drive`,
`persisting_moved`): plain folders synced both
ways. A machine has of it what it includes, nothing else: its selection,
`~/app/Proton Drive/selection` (one Proton Drive path a line, each with
everything in it; a folder's path ending in `/` is the folder alone, here and
empty: in Choose files, a folder with all it holds unticked, or right-clicked). A new machine's selection is made from its configuration:
`proton_drive_include` in `config/base.toml` (every machine) plus the one in its
`config/host/<host>/<host>.toml`. From then on the configuration is no longer read: Choose
files and Digital Play Interface (the games it keeps) add and remove what they
choose in it. In the game library (`proton_drive_listed`), each platform folder
lists its games, and a game is downloaded only when it is in the selection. When
the client starts (`x86-64-setup-proton-drive-ready.service`), it is made to keep
the selection and nothing else, the drive itself included: what another machine
makes outside it stays online-only, as it comes, and what this machine makes stays
here. Nothing is hidden or removed then; Choose files and Digital Play Interface
hide what they leave out. `x86-64-setup-proton-drive-ready --apply` does it again
by hand.
`proton_drive status` says what it is doing.

## Choose a platform's look in RetroArch

Each platform's look is a shader preset in RetroArch's config folder: `global.slangp` (the
Philips 27PS55 CRT, every home console and arcade without a preset of its own) and
`<Core>/<Core>.slangp` or `<Core>/<platform folder>.slangp` (Game Boy, Game Boy Color, ...). The goal
is the most authentic picture each machine holds at full speed.

- **The PCs** share one config folder through Proton Drive: their presets are
  `config/app/RetroArch/shared/`, which the desktop writes into it at each login
  (`config/app/RetroArch/shared_settings.py`; a preset there is a `#reference` to libretro's,
  plus its settings, or its passes one by one). The launcher appends
  `config/app/RetroArch/pc-settings.cfg` at every start: shaders on, and the shared `system`
  folder for the BIOS files.
- **Each Android device** keeps its own presets (`config/app/Syncthing/RetroArch.stignore`
  leaves every `*.slangp` out of Syncthing), the best ones its GPU holds full speed with:
  AArch64_setup records them per device, with how to measure (`retroarch-fps.sh`).

The PCs' `global.slangp` is also the look of the Windows games drawn for a CRT: each is a row of
the Digital Play Interface's `library/crt.tsv` (its name and date as in `games.tsv`, and the
resolution it draws at), and plays in gamescope at that resolution with the preset run over it by
vkSlang (`config/app/vkSlang/package/vkslang`; `play/crt.py`). A game that looks wrong (scanlines
not on its lines, the picture cut) mostly has the wrong resolution there.

Choosing one: start from the best preset and step down until the game holds full speed,
one game per platform. The ladders, best first:

| Platform | Presets |
|---|---|
| Home consoles, arcade | the Philips settings on `crt-guest-advanced`, its `-fast`, its `-fastest` version, `crt/zfast-crt` (a flat screen, `warpX`/`warpY` 0, on every rung; the rounded corners stay) |
| Mega Drive | `crt/crt-guest-advanced-ntsc` (composite), then the CRT one (`#reference "../global.slangp"`) |
| Game Boy | `handheld/gameboy`, `handheld/zfast-lcd` |
| Game Boy Color | `handheld/authentic_gbc`, `handheld/authentic_gbc_fast` |

On a PC, `bash config/app/RetroArch/measure_speed.sh <core> "<platform folder>/<game>" [<preset>]`
runs the game uncapped and prints its frame rate (full speed with no dips: 25% above the game's
own rate, 75 for a 60 Hz game; the PCs' results are in `doc/retroarch-trials/`); with a preset file
(written as the shared ones), it tries that one instead, the shared folder left as it is. A
platform that misses full speed even with no shader doesn't go to that device (its content
include list, AArch64_setup).

The PCs' presets are the ladders' top rungs. A PC that can't hold one gets its own:
`config/host/<host>/retroarch/`, laid out as the config folder (`global.slangp`,
`SameBoy/19981021 Game Boy Color.slangp`, ...), each file named as the shared preset it
replaces; the build installs them and the launcher binds each over the shared one on that PC
only. `config/host/macbook/retroarch/` is the example. A content folder's core options go there
too (`<Core>/<platform folder>.opt`, over the shared one of that name): the Deck's DS and 3DS
screen layouts for its wide screen (`config/host/deck/retroarch/`), the other PCs' stacked.

## Add a game to the library

The Digital Play Interface lists the games of two files in `config/app/Digital Play Interface/`,
matched by Game and Date (a game renamed or redated: change both; the interface's log names the
rows that don't match):

- `library/games.tsv`, public: Follows (the previous game of its series, or empty), Game, System
  (what runs it: `Windows`, or a name in `play/emulator.py`), Platform, Date.
- `data/sources.tsv`, git-ignored: Game, Date, Source. Without it, every game shows, but none can be
  downloaded from Steam or by torrent. Columns are separated by tabs:

```
Game	Date	Source
Example on Steam	2020-01-31	Steam (123456, my_account)
Example for Windows only	2020-01-31	Windows Steam (123456)
Example by torrent	2020-01-31	0123456789abcdef0123456789abcdef01234567
Example kept in Proton Drive	2020-01-31	Proton Drive
Example I don't have	2020-01-31	N/A
```

A Source says where Download gets the game (and that a `Windows Steam` one doesn't run
here). A game that is already in a platform folder, named as in `games.tsv`, plays without one: a GOG offline installer's result, an itch.io download or
freeware, for instance. The folders' layout:
[`library-layout.md`](../.claude/skills/clean-torrents/library-layout.md#games).

What a game needs before it starts, or after steamcmd installed it, can be done by a script of yours
in `data/hooks/` (`play/hooks.py` says when each runs); none is needed.

The game library's folders are frozen (`proton_drive_frozen` in `config/base.toml`): a
game added on a machine stays on it, never uploaded. `proton_drive publish "<path to the
game>"` uploads one game to the others; only a game is published, never a platform folder
(`proton_drive_publishable`): a new platform folder is made in Proton Drive itself (its web
app), then the machines see it.

Arcade games mostly stay on the desktop, by choice: the Android devices get them from the
desktop's folder through Syncthing (each device's include list, AArch64_setup), and the PCs
with the Digital Play Interface's qBittorrent Download (the MAME ROMs and CHDs torrents). Five
are published, the user's choice (2026-12-13), so every PC can download them from Proton
Drive, the desktop off too: the three MAME computer games below (`spacewar`, `icss`,
`oregon`) and `pong.zip`, `breakout.zip`. The cloud's arcade folder holds only those.

## Give the emulators their BIOS, firmware and keys

None is in this repository. Dump them from your own consoles, then check each file against the
checksum in the emulator's documentation ([libretro's](https://docs.libretro.com/) has a BIOS table
for most cores): a bad dump or the wrong region is a common reason why a game won't start.

| For | Where |
| --- | --- |
| RetroArch's cores | `~/consume/play/digital/app/RetroArch/system/`, under the name and subfolder the core's page gives |
| PlayStation 2 | `.../RetroArch/system/pcsx2/bios/` |
| Wii U | `.../RetroArch/system/Cemu/keys.txt` |
| PlayStation 3, Xbox, Xbox 360 | `.../RetroArch/system/rpcs3/`, `xemu/`, `Xenia-Edge/` |
| Switch (Eden), Switch 2 (Lichii) | `~/consume/play/digital/app/Eden/` and `Lichii/`: `keys/` for the keys, `nand/` for the firmware |

Every machine shares these folders through Proton Drive. The Game Boy, Game Boy Advance, DS and
Dreamcast cores run most games without one; the Family Computer's Disk System
needs its own. PPSSPP's files come with its package (`ppsspp-assets`).

## Where to get things

Enough to try every part of the setup:

| For | Where |
| --- | --- |
| Windows games | [GOG](https://www.gog.com/) (its offline installers), [itch.io](https://itch.io/), freeware from its authors' sites |
| Emulators | Homebrew from [Homebrew Hub](https://hh.gbdev.io/) (Game Boy) and [itch.io](https://itch.io/), or dumps of your own games |
| Jellyfin | [Blender's open movies](https://studio.blender.org/films/), old films from the [Internet Archive](https://archive.org/details/feature_films) |
| Music | [Bandcamp](https://bandcamp.com/), [Jamendo](https://www.jamendo.com/), the [Live Music Archive](https://archive.org/details/etree) |
| qBittorrent | Linux distributions' own torrents ([Arch's](https://archlinux.org/download/), for one) |

Where each goes, and under what name:
[`library-layout.md`](../.claude/skills/clean-torrents/library-layout.md).

## A MAME computer game (a machine with its software)

A game of one of MAME's computers (the PDP-1, the Apple IIe, ...) is a folder in the arcade
folder, named as in `config/app/Digital Play Interface/play/mame_names.json`, holding the
media, the machine's ROM zips if it has any, and `<name>.cmd`: the MAME command line, the
machine then its media (`pdp1 -ptap1 spacewar_2b_m_2016.rim`, `apple2e -flop1
OREGON1975APPLE.DSK`). The interface starts the `.cmd` (`SYSTEM_EXTENSIONS["MAME"]` in its
`play/emulator.py`).

- Floppy images must be read-only files (`chmod 444`): the sandbox mounts the content
  read-only, and MAME opens an image whose file is writable for writing, which fails there.
- The PDP-1's hardware multiply/divide (Computer Space needs it) is switched on in
  RetroArch's shared `saves/MAME/mame/cfg/pdp1.cfg`.
- Android's MAME is the arcade-only build (`mamearcade`): these play on the PCs only (each
  device's include list leaves them out).

## Add a sandboxed app

Example: an app "Foo" from the package `foo-bin` whose binary is
`/usr/bin/foo`.

1. **Package.** Add `"foo-bin"` as in the previous recipe.
2. **Launcher script** `config/app/Foo/Foo.sh`. Copy the closest existing script and
   change the app name and binary:
   - offline app that needs only display, GPU, audio and input:
     `config/app/lib/standalone_emulator.sh` (the simplest script; for another standalone emulator
     just add a line to its `case` block, with the folders of its saves (and keys...)
     in its home as `synced`: kept in Proton Drive, and the emulator's
     `app` in the Digital Play Interface's `play/emulator.py` `STANDALONE`);
   - app that needs the network, notifications, tray, or opening links:
     `config/app/Proton Pass/Proton Pass.sh` (least access) or `config/app/Signal/Signal.sh` (adds audio,
     camera and the system bus).

   Read the script you copy from top to bottom: everything the app may see
   is listed explicitly, and anything not bound is invisible to it.
   `config/app/Proton Pass/Proton Pass.sh`, `config/app/Signal/Signal.sh` and `config/app/WeChat/WeChat.sh` take their
   common blocks from `config/app/lib/sandbox.sh`
   (`sandbox_gpu_binds`, `sandbox_audio_binds`, ...). A launcher has a
   capability only if it calls the function and passes the resulting array
   to `bwrap`. Give an app less by deleting those two lines; give it
   something extra in its own script, never by editing the library.

   Two rules hold for every launcher:
   - **Never bind the session bus socket** (`$XDG_RUNTIME_DIR/bus`) into a
     sandbox. Call `sandbox_session_bus "Foo" "${sandbox_bus_desktop_rules[@]}"`
     and pass `"${session_bus_binds[@]}"` to `bwrap`: the app then reaches
     notifications, the tray, portals and nothing else. See
     [Give a sandboxed app access to a D-Bus service](#give-a-sandboxed-app-access-to-a-d-bus-service).
   - A launcher that starts from `--ro-bind / /` must call
     `sandbox_private_runtime_dir` (as `config/app/lib/standalone_emulator.sh` does); otherwise the
     whole runtime directory, including the real bus socket, is visible.

   `test/test_sandbox_library.py` enforces both.

   Keep `app_home="/home/max/app/Foo"`; the sandbox's home directory is that
   folder, so the app's state persists and stays out of the real home.
3. **Registry.** Add an entry to `APPS` in `config/apps.py` (keep the list
   alphabetical):

   ```python
   App(
       "Foo",
       package="foo-bin",
       wrappers={"x86-64-setup-foo": "config/app/Foo/Foo.sh"},
       launcher="Foo",                       # only if not installed on every host
       vendor_desktop_files=("foo.desktop",),
   ),
   ```

   `vendor_desktop_files` are the menu entries shipped by the package; find
   them with `pacman -Fl foo-bin | grep applications/` (or `pacman -Ql` if it
   is installed). They are deleted so that only our launcher shows up.
4. **Menu entry** `config/home/.local/share/applications/Foo.desktop`.
   Copy an existing one (for example `Eden.desktop`) and set `Name`, `Icon`
   and `Exec=/usr/local/bin/x86-64-setup-foo`. Use `config/host/<host>/home/...`
   instead of `all` if only one host should show it.
5. Optional:
   - start at login: `config/home/.config/autostart/foo.desktop`
     (copy `protonpass.desktop`);
   - dark theme for a Qt app: `qt_dark_theme=True` in the registry entry;
   - extra setup (config files, migrations): a function
     `setup_foo(username)` in `build/ne_setup_app_data.py`, called from
     `build/n_setup_apps.py`.
6. `python test.py`. `test/test_registry.py` and
   `test/test_build_smoke.py` verify that the script exists, the package is
   listed, and the menu entry points at an installed command.

The test cannot start the app. Say that the sandbox itself is untested
until someone launches it.

When you change an existing launcher or `config/app/lib/sandbox.sh` without meaning
to change what the app can access, prove it: put a fake `bwrap` that prints
its arguments first in `PATH`
(`printf '#!/bin/bash\nprintf "%s\\n" "$@"\n' > /tmp/stub/bwrap`), run the
old and the new script with the same environment, and `diff` the two
outputs. They must be identical.

## Give a sandboxed app access to a D-Bus service

Sandboxed apps talk to the session bus through a filter
(`sandbox_session_bus` in `config/app/lib/sandbox.sh`, which runs `xdg-dbus-proxy`).
Without the filter an app could ask systemd, KWin or Plasma to run a program
outside the sandbox. A feature that silently does nothing (no tray icon, no
saved login, a button without effect) is often a refused bus name.

1. Find the name. Start the app from a terminal with a log file, use the
   feature, and quit:

   ```
   X86_64_SETUP_BUS_LOG=/tmp/bus.log x86-64-setup-foo
   grep -n "HIDDEN\|Filtering" /tmp/bus.log
   ```

   `Filtering message due to arg0 org.example.Name` and the line before a
   `*HIDDEN*` name the service the app asked for. Names that do not exist on
   KDE (`org.gnome.*`) and `org.freedesktop.systemd1` are expected there.
2. Find the process that owns the name: `busctl --user list | grep <name>`.
3. Add a rule after `"${sandbox_bus_desktop_rules[@]}"` in the app's
   launcher (not in the library, unless every app should have it):
   - the app must **own** a name (its own application ID, a tray name):
     `--own=org.example.Foo`;
   - the owner is a process that serves only this purpose (the app's own
     daemon, the wallet): `--talk=org.example.Daemon`. For the wallet use
     `"${sandbox_bus_secret_rules[@]}"`;
   - the owner is KWin, kded6, plasmashell or another process that does many
     things: expose one object only, with
     `$(sandbox_bus_object_rules org.example.Name /object/path)`. `--talk`
     would expose every object of that process.
4. Never add `org.freedesktop.systemd1`, `org.kde.KWin`,
   `org.kde.plasmashell`, `org.kde.krunner`, `org.kde.klauncher*`,
   `org.kde.kded6` or `org.freedesktop.Flatpak`; the test reject them.

Links and files that an app opens go through the desktop portal:
`sandbox_url_opener_binds` puts `config/app/lib/open_url.sh` in place of `xdg-open` and
`kde-open` inside the sandbox.

Not filtered, on purpose: VSCodium (it has the real home directory and a
terminal). The FortiGate VPN's login window gets no session bus at all.
The **system** bus is passed
through unchanged where a launcher binds it; polkit guards it.

## Change a Jellyfin setting

Jellyfin's settings are its own (the dashboard), except those in
`config/app/Jellyfin/settings/`, which the Jellyfin mirror puts back whenever they differ, a
fresh Jellyfin included; a change made there in the dashboard is undone at the mirror's next
pass (one runs whenever Jellyfin changes something, and at least once a day). Change them in the repository, then rebuild the desktop:

| What | Where |
| --- | --- |
| Hide a part of the interface, in every client | `custom.css`: find the element's class or id in jellyfin-web (`podman exec jellyfin grep -o '...' /jellyfin/jellyfin-web/*.js`); scope a rule to one page with `body:has(#<pageId>:not(.hide))` |
| A plugin from Jellyfin's catalog | `plugins` in `settings.toml`, its catalog name; Jellyfin restarts to load it |
| Hide a library from Home and the menu | `[user] hidden_libraries`, by name |
| A library's setting | `[library.<name>]`, the key as in Jellyfin's `LibraryOptions` (`GET /Library/VirtualFolders`) |
| Music's album artists and album names | `[music]` in `settings.toml` (lyrics and covers are Waves's: `config/app/Waves/settings/settings.toml`) |
| A setting of Jellyfin Desktop, the player on legion | `config/app/Jellyfin Desktop/settings/settings.toml`, section and key as in its `jellyfin-desktop.conf`; rebuild legion, it applies at the app's next start |

To try a CSS rule before committing it, paste it in *Dashboard → General → Branding*: the
mirror puts the repository's back within seconds (it watches Jellyfin's settings files), so stop it meanwhile
(`systemctl --user stop jellyfin-mirror.service`, then `start`).

## Script the running qBittorrent

To act on many torrents at once (rename, recategorize, list files), use
qBittorrent's Web API, not its files. Nothing to build: this works on the
running app.

- The sandbox (`config/app/qBittorrent/qBittorrent.sh`) shares the host network, so the API is
  at `http://127.0.0.1:8085` from outside it.
- `config/service/forwarded_port/forwarded_port.py` (`prepare_qbittorrent`) turns the
  web interface on before each start, with user `admin` and a new random
  password in `/run/user/1000/x86-64-setup-qbittorrent`. Read the password
  from that file; never print it. If qBittorrent is not running, start it
  first: the file belongs to its current run.
- The web interface's settings are in the `[WebUI]` section of
  `qBittorrent.conf` since qBittorrent 5.3; `WebUI\...` keys under
  `[Preferences]` are the older ones, which it no longer reads. A login
  refused with the right file means the two disagree: the log
  (`~/app/qBittorrent/.local/share/qBittorrent/logs/qbittorrent.log`) says
  `invalid credentials` or that the IP is banned.
- Every request needs a `Referer: http://127.0.0.1:8085` header and the login
  cookie. qBittorrent 5 answers a good login with an empty `204`, not the
  `Ok.` that older versions sent; a bad one is `401`/`Fails.`. Repeated bad
  logins ban 127.0.0.1 for a while, so do not retry in a loop.

```python
import json, urllib.parse, urllib.request
from pathlib import Path

WEBUI = "http://127.0.0.1:8085"
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())

def call(path, **fields):
    data = urllib.parse.urlencode(fields).encode() if fields else None
    request = urllib.request.Request(f"{WEBUI}/api/v2/{path}", data, {"Referer": WEBUI})
    with opener.open(request, timeout=10) as response:
        return response.read().decode()

call("auth/login", username="admin",
     password=Path("/run/user/1000/x86-64-setup-qbittorrent").read_text())
torrents = json.loads(call("torrents/info"))  # hash, name, category, save_path, content_path, ...
```

Useful calls (all `POST` with form fields except the two reads):

| Call | Does |
| --- | --- |
| `torrents/info` | Every torrent. |
| `torrents/files?hash=H` | Its files, to tell what an unclear name holds. |
| `torrents/rename` `hash`, `name` | Changes the name shown in the list only: files on disk and seeding stay as they are. |
| `torrents/renameFolder` / `renameFile` `hash`, `oldPath`, `newPath` | Renames on disk: breaks anything else that points at those paths. Ask first. |
| `torrents/setCategory` `hashes`, `category` | Moves torrents to a category. |

For a bulk change: dump `torrents/info` to a JSON file, write a
`{hash: new value}` map, show the user the old → new list and wait for their
approval, save the old values as an undo map, apply, then read
`torrents/info` again and compare. Key everything by `hash`: names are not
unique.

## Remove an app

1. Delete its `App(...)` entry in `config/apps.py`.
2. Delete `config/app/<Name>/` (its launcher `<Name>.sh` and the rest) (check with `rg -n '<Name>.sh'` that nothing else
   uses it).
3. Delete its files under `config/home/` (`rg -n -i '<name>' home_file`):
   menu entry, autostart entry, D-Bus service, MIME associations in
   `config/home/.config/mimeapps.list`.
4. Remove the package from the TOML files.
5. Remove dedicated code: `rg -n -i '<name>' step util config test`.
   Delete its setup function, the call in the orchestrator, and its tests.
6. `python test.py`.

The app's data in `~/app/<Name>` is persistent and is **not** deleted by a
rebuild. Mention this to the user instead of deleting it for them.

## Add a Brave web app

Add a `BraveWebApp(...)` to `BRAVE_WEB_APPS` in `util/brave_web_apps.py`:

```python
BraveWebApp(
    "example",                 # id: lowercase, used in file names
    "Example",                 # menu name
    "What the site is for",    # description
    "https://example.com/",
),
```

Optional fields: `desktop_only=True` (desktop host only), `start_menu=False`
(installed but hidden from the menu), `icon_url=...` when the automatic
favicon looks wrong (also raise `icon_revision` to replace a cached icon).
`test/test_brave_web_apps.py` lists the expected app ids; add the new id
there.

## Patch a repository package

For a package that needs a small source patch which upstream does not ship
yet (existing examples: `config/app/Dolphin/package/kio/`, `config/system/Plasma/package/plasma-nm/`):

1. Copy an existing patched `package/<name>/` folder next to what the package is for and adapt its four files:
   `PKGBUILD.in`, the `.patch`, the helper `x86-64-setup-patch-<name>` and the
   pacman hook `90-x86-64-setup-<name>.hook`. The file names must follow this
   pattern.
2. Add a `PatchedPackage("<name>", "<file>.patch", (<build dependencies>))`
   entry, with a comment explaining the patch, to `_PATCHED_PACKAGES` in
   `build/h_install_packages.py`.

The helper rebuilds the package during the build and again after every
upgrade of that package. Remove the entry and the directory once upstream
contains the fix.

## Add or change a file in the home directory

Put the file under `config/home/` at the same relative path it should have
in the home directory (`config/home/.config/foo/foo.conf` becomes
`~/.config/foo/foo.conf`). A file under `config/host/<host>/home/` is used on that
host only and overrides the `all` version.

Files are copied as they are: no templating. Executable scripts belong in
`config/home/*/.local/bin/`.

This only suits files the application does not rewrite. If the application
modifies its configuration at runtime, or the file needs the user name or
host name inserted, generate it in a step instead (next recipes).

## Hide an application menu entry

Add the entry's file name (for example `"org.kde.kwrite.desktop"`) to
`HIDDEN_MENU_ENTRIES` at the end of `config/apps.py`. The application stays
installed and keeps its file associations. Both `build.py update` and
`sync_home_files.py` apply it.

Find the file name with `ls /usr/share/applications | grep -i <name>`.

## Add a system configuration file

1. Pick the step by topic: hardware → a `build/l?_*.py` module; desktop
   session → `build/o?_*.py`; applications → `build/n?_*.py`; general system →
   `build/j_configure_system.py`.
2. Add a function and call it from that step's orchestrator
   (`l_configure_hardware.py`, `n_setup_apps.py`, `o_configure_session.py`):

   ```python
   from util.shell import build_path, write_file

   def setup_foo() -> None:
       """One sentence: what this achieves and why."""
       write_file(build_path("/etc/foo.d/10-x86-64-setup.conf"), "key=value\n")
   ```

   Anything longer than a few lines, and every script, is stored as a real
   file under `config/<group>/<topic>/` and copied:
   `copy_project_file("config/foo/10-x86-64-setup.conf", build_path("/etc/foo.d/10-x86-64-setup.conf"))`
   (add `mode=0o755` for scripts).
3. Prefer a drop-in file (`/etc/foo.d/…`, `/etc/systemd/system/x.service.d/…`)
   over editing a file owned by a package.
4. Add a test ([Write a test](#write-a-test)).

To run a command in the new system instead, use `chroot("...")` with target
paths (`/etc/...`, not `/mnt/build/etc/...`).

## Add a systemd service

System service (runs as root, at boot):

```python
write_file(build_path("/etc/systemd/system/x86-64-setup-foo.service"), unit_text)
chroot("systemctl enable x86-64-setup-foo.service")
```

User service (runs in the desktop session):

```python
write_file(build_path("/etc/systemd/user/x86-64-setup-foo.service"), unit_text)
enable_unit(
    build_path("/etc/systemd/user"),
    "graphical-session.target",        # must equal WantedBy= in the unit
    "x86-64-setup-foo.service",
)
```

`systemctl --user enable` does not work during the build, hence
`enable_unit`. Use `graphical-session.target` for anything that needs the
display; `default.target` starts before the desktop is ready.

Working examples: `build/laa_setup_battery_limits.py` (system),
`setup_proton_drive` in `build/nb_setup_app_services.py` (user).

## Make something host-specific

| What | Where |
| --- | --- |
| Package | `config/host/<host>/<host>.toml` |
| Home file | `config/host/<host>/home/...` |
| A whole setup function | Guard the call in the orchestrator: `if hostname == "legion": ...` in `build/l_configure_hardware.py`, `build/n_setup_apps.py` or `build/o_configure_session.py` |
| A value inside a function | Pass `hostname` in and branch there, or use a small dict like `_CRITICAL_BATTERY_ACTIONS` in `build/oea_configure_plasma_basics.py` |
| The same host group in two or more steps | A named set in `config/hosts.py` |
| A setting that is data, not behaviour (a disk, a display name) | [Add a configuration option](#add-a-configuration-option) |

`test/test_build_smoke.py` runs every host; it will catch a branch that
crashes on a host you did not think about.

## Change a KDE Plasma setting

- Plain setting stored in a KDE config file: add a `kwriteconfig6` call to
  `_setup_plasma_basics` in `build/oea_configure_plasma_basics.py`, next to
  the similar ones. Find the file/group/key by changing the setting in
  System Settings and looking at which file under `~/.config` changed.
- Panel, tray or widget layout: these need a Plasma script. Create
  `config/system/Plasma/updates/<name>.js` (copy a similar one) and add
  `install_plasma_update("<name>.js")` with a comment to
  `build/oeb_install_plasma_updates.py`. Each script runs once per user; to
  change behaviour later, use a new file name rather than editing a script
  that has already run.
- A whole static config file: `config/home/.config/<file>` (only if Plasma
  does not rewrite it).

## Persist a directory across reboots

Add its path to `persisting_dirs` in `config/base.toml` (`~/...` for paths in
the home directory). Without this, the directory is empty again after every
reboot. Application state under `~/app/<Name>` is already covered by the
`~/app` entry.

To show a persisted directory at a new place in the home, add it to
`persisting_moved` (new path -> where it stays kept, both `~/...`) rather than
moving it: an image from before (the boot menu's previous build) still finds it
where it was, and the boot's cleanup never deletes what a moved directory is
kept in. Proton Drive's folders and Nextcloud's are shown this way
(`~/consume`, `~/exist`, `~/produce`, kept in `~/cloud`). What else of an older
layout has to move at boot goes in `config/setup/home_layout/home_layout.py`, which
runs before the cleanup and never leaves anything to it.

## Keep a Proton Drive folder on another drive

A folder too big for the main disk (the desktop's music library) can stay on one of the host's
`volume_storage` drives and sync from there: add it to `proton_drive_on_drive` in
`config/host/<host>/<host>.toml` (Proton Drive path -> the drive's folder, `~/...`), and to the
host's `proton_drive_always`, so Choose files never leaves it out. Before the first boot with it,
copy what the Proton Drive folder holds into the drive's folder (`rsync -a`, keeping the times):
the client then finds every file it has synced, and uploads only what the drive adds. The
folder's old copy, now under the mount, can go once the drive's has synced
(`/persist/home/max/cloud/Proton Drive/<path>`).

## Restore files from a snapshot of /persist

Every hour `x86-64-setup-persist-snapshot.timer` takes a read-only snapshot of
`@persist` (everything in `persisting_dirs`) and keeps 48 hours of them. They
are at the Btrfs top level, which is mounted nowhere. To get files back:

```bash
sudo mkdir -p /run/snapshots
sudo mount -o ro,subvolid=5 /dev/mapper/root /run/snapshots
ls /run/snapshots/@persist.snapshots/          # one per hour: 2026-12-01_1400, ...
# /persist/home/max/Downloads/report.pdf of 14:00 is
#   /run/snapshots/@persist.snapshots/2026-12-01_1400/home/max/Downloads/report.pdf
sudo cp -a /run/snapshots/@persist.snapshots/2026-12-01_1400/home/max/Downloads/report.pdf ~/Downloads/
sudo umount /run/snapshots
```

A file deleted from `/persist` keeps its disk space until the last snapshot
holding it is deleted, at most 48 hours later. While the disk has less than
50 GiB free, each hourly run deletes the oldest snapshots, down to the one it
just took, so the snapshots never fill it. The game library
(`~/consume/play/digital/content`) and the music library
(`~/consume/listen/content`) are not in the snapshots: each is a btrfs
subvolume of its own (`proton_drive_unsnapshotted` in `config/base.toml`), as
a new machine makes it before its first sync. On a machine where one is a
plain folder, `x86-64-setup-proton-drive-unsnapshot` makes it one, once
(Proton Drive stopped meanwhile; close what uses it first: the Digital Play
Interface, qBittorrent and any game; Jellyfin, Nicotine+ and any player). A
folder mounted from another drive (the desktop's music, on its HDD) is in no
snapshot already and stays as it is.

## Check a machine after an install or a rebuild

After a fresh install, after a reboot into a new build, or whenever something
seems off, run as the user:

```
x86-64-setup-check           # a checklist grouped by area
x86-64-setup-check --json    # the same, for a program
```

Each line is ✓ (fine), ✗ (a problem, followed by what to do: a command or a
section of this file) or – (not applicable here, or it can't tell: a phone
that is off, a file only root may read). The exit status is 1 when a line is
✗. It only looks: nothing is started, written or signed in to.

It covers, on every machine: failed system and user units; the last build
(stopped, or warnings that a `private/secrets/` file was missing) and whether this
boot runs it; the persisted folders being mounted and the timers active; the
checkout's `.git` and the `private/secrets/` files this machine's build reads; machine
state (each item restored or this machine's own, the save on change); Proton
Drive (signed in, syncing, conflicts, the ready unit, the selection list);
Tailscale (running, this machine's address of `~/.ssh/config`, the other
machines online); git checkouts in Proton Drive without `.git`; the last
backup; the SSH key and whether Codeberg accepts it; the cable link where
`legtop_link` is set. On the desktop also: Headscale (its certificate,
the DNS records on the home's IP, the router's forwarded ports), Jellyfin
(answers, set up, its users), Syncthing's devices, the device lists of
Clipboard Sync and Pi Remote, and the media ranking's last publish.

What this machine should have comes from its build:
`/etc/x86-64-setup/post-install-check`, written by
`build/ng_install_post_install_check.py` from the configuration. A new
feature that can go missing after an install gets a small check in
`config/setup/post_install_check/post_install_check.py` (a function returning
`Result`s, listed in `CHECKS`) and a test in `test/test_post_install_check.py`.

## Keep a machine's state through a reinstall

Small files that are a machine's identity or memory, which no build makes
again, are listed in `machine_state` (`config/base.toml`, and a host's own in
`config/host/<host>/<host>.toml`): the SSH key, the Tailscale node, the desktop's
Headscale database and key, the device lists of Clipboard Sync and Pi Remote.
When one of them changes, `x86-64-setup-machine-state-save.path` starts a save
that waits 5 minutes for the rest of the changes, then copies each one that
changed into `private/secrets/state/<host>/` (synced by Proton Drive, never in git).
Nothing runs while nothing changes; a shutdown during the wait saves at once.

After a reinstall, the machine makes new ones before Proton Drive has brought
`private/secrets/`; those are never saved over the kept ones. At the next boot
(after the first `build.py update`, say), `x86-64-setup-machine-state-restore`
puts the kept ones back before the services start, and the new ones are left
beside them as `<file>.before-restore`.

To add one: a line in `machine_state`, a whole file (a database ending in
`.sqlite` or `.db` is copied through SQLite). To put one back again on purpose:
`sudo rm /var/lib/x86-64-setup-machine-state/<path with # for />.mark` and
reboot.

## Get a git checkout's .git back

Proton Drive never syncs `.git` folders, executable bits or symbolic links: a
git checkout in Proton Drive's folders arrives without `.git` after a
reinstall, or when its folder is ticked in the selection on another machine.
As soon as Choose files or the selection brings a folder here, and once Proton Drive is ready (at login),
`x86-64-setup-git-checkouts` (a user service, never on a schedule):

1. Gives `.git` back to each folder some machine recorded that is here without
   one: a clone of its remote with no files, moved in, the index set to the
   recorded branch. Then it undoes what Proton Drive did: a file whose only
   difference is the executable bit is checked out again; a symbolic link that
   is missing, or is a regular file with the content of its target in the
   checkout (what an older client uploaded), becomes the link again. Any other
   difference is a change made here and stays (`local changes kept` in the
   log). A folder that has a `.git` is never touched; a remote that can't be
   reached is tried again next time.
2. Records this machine's checkouts (a `.git` directory and a remote) in
   `private/secrets/git_remotes/<host>.json`: `{path: {"url", "remote", "branch"}}`.
   An entry stays when the folder leaves this machine (unticked), so ticking it
   again anywhere brings `.git` back; it goes when the path is no longer in
   Proton Drive (the client's `remote_nodes` table). Two machines recording
   different remotes for one path: it is skipped.

A checkout inside another is restored after it, and only if the outer one
tracks no file in it. Submodules (a `.git` file) are not recorded. What it did:
`journalctl --user -u x86-64-setup-git-checkouts`.

## Back up and restore /persist

Every night each machine sends what `/persist` holds that cannot be downloaded
again to Proton Drive, in `produce/x86-64_setup/backup/<host>/`: a full archive every
7 days, and each day an archive of what changed since the last one. A week is
kept. What is left out is listed in `config/setup/backup/exclude` (Proton Drive's folders,
`~/Downloads`, all of LLM Serve, caches, games, what Claude Code's and Codex's sessions leave
in their homes (the sessions themselves are kept), ...).

- Root packs it at 02:30 (`x86-64-setup-backup-pack.timer`, the backup's only
  schedule; files in `/var/tmp/x86-64-setup-backup/`), then starts the upload in
  the desktop session if one is running; otherwise the session sends it at the
  next login, once Proton Drive is ready (`systemctl --user status
  x86-64-setup-backup-upload`).
- The folder is in the Proton Drive client's ignore list: it is never
  downloaded, and a deletion here never reaches it. Only the upload writes it.
- When `/persist` suddenly has less than half the files of the last backup,
  nothing is packed or deleted and a notification says so. If that is
  expected, `sudo rm /var/lib/x86-64-setup-backup/count`. The first backup
  after a change of `config/setup/backup/exclude` is not compared.
- An archive larger than usual (`LARGE` in `backup_upload.py`: 15 GB for a full
  one, 5 GB for a daily one) is sent too, but a notification names its largest
  folders: add what can be downloaded again to the exclude list.
- After deleting a machine's backups in Proton Drive, start its chain again:
  `sudo rm /var/lib/x86-64-setup-backup/last-full` makes the next archive a
  full one. Without that, the next ones are daily archives with no full one
  to build on.

To restore (after a new disk and a fresh install, say), as the user, signed
in to Proton Drive:

```bash
x86-64-setup-backup-restore --list                 # the archives it would use
x86-64-setup-backup-restore                        # this machine, the latest state
x86-64-setup-backup-restore --until 2026-12-05     # the state of that day
x86-64-setup-backup-restore --host desktop         # another machine's
```

It downloads the last full archive and every daily one after it into
`/var/tmp/x86-64-setup-restore/`, and unpacks them in order into `/persist`
(through sudo). Then reboot: the bind mounts show the restored files. A daily
archive also deletes what was deleted that day, which is why they go in
order, up to the day asked for.

## Add a configuration option

1. Add the key to `config/base.toml` (default for all hosts) and/or
   `config/host/<host>/<host>.toml`. Top-level keys must appear **before** the first
   `[section]` in a TOML file.
2. Add a field with the same name to `Config` in `config/config.py`. Give it
   a default if not every host sets it. A key without a field (for example
   a misspelled one) stops the build with a `ConfigError` that names the key.
3. Pass `config.<name>` to the step that needs it in `build.py` and add the
   parameter to that step's function (and to `_run_configuration_steps` in
   `test/test_build_smoke.py` if the step signature changed).

## Add a host

1. `config/hosts.py`: add the name to `HostName`; add it to the host groups
   it belongs to.
2. `config/host/<name>/<name>.toml`: copy the most similar host; set `main_disk`,
   kernel, microcode, firmware and GPU packages.
3. `config/util.py:detect_hostname`: add a hardware check that identifies the
   machine (before the final error: an unknown machine is refused).
4. `config/host/<name>/home/`: display configuration and other host-only files.
5. Search for host checks and decide each one:
   `rg -n 'hostname (==|!=|in|not in)' step`.
6. `python test.py`; the registry and smoke test pick up the new host
   automatically.

## Write a test

Create `test/test_<feature>.py`:

```python
import importlib
import unittest

from util.testing import fake_build

# Always import step modules this way: `from step import x` can return the
# step *function* of the same name instead of the module.
desktop_io = importlib.import_module("step.lb_configure_desktop_io")


class FooTests(unittest.TestCase):
    def test_foo_config_is_installed(self) -> None:
        with fake_build() as build:
            desktop_io.setup_foo()

            self.assertIn("key=value", build.read("/etc/foo.d/10-x86-64-setup.conf"))
            self.assertEqual(
                build.chroot_commands,
                ["systemctl enable x86-64-setup-foo.service"],
            )


if __name__ == "__main__":
    unittest.main()
```

Inside `fake_build()` nothing touches the real system: files go to a
temporary directory (`build.path("/etc/x")`, `build.home()`), and commands
are recorded in `build.commands` / `build.chroot_commands` instead of being
run. If the function reads a file that a package would have installed,
create it first with `build.path("/usr/share/...").write_text(...)`.

Run one file with `python test.py foo`.

Test what matters for the feature (the setting is present, the service is
enabled, the wrong host is unaffected). Do not assert on the source code of a
step, and do not copy registries such as `config/apps.py` into a test.
