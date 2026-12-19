# x86-64_setup

The complete operating system of my four machines, built from scratch from this one repository: packages, system
configuration, sandboxed applications and the KDE Plasma desktop, on Arch Linux with CachyOS packages.

![The desktop on legion: the game library, a terminal, the file manager and a local model, translucent over the wallpaper](doc/screenshot.webp)

| Machine | Hardware |
| --- | --- |
| `desktop` | Tower: Ryzen 7 7700X, Radeon RX 7800 XT (16 GB), 32 GB DDR5-6000, Gigabyte X670 AORUS ELITE AX; 3 TB of NVMe, 0.7 TB of SATA SSD, an 8 TB hard disk |
| `legion` | Lenovo Legion Pro 7 16AFR10H, GeForce RTX 5070 Ti |
| `macbook` | MacBook Pro 14,1 |
| `deck` | Steam Deck LCD |

**This is my setup, not a distribution.** My user name, disks, domain, time zone and SSH keys are hardcoded, and
will stay so. Read it, take pieces of it, or fork/clone it and make it yours.

> [!WARNING]
> **Don't install it as is.** `build.py install` erases a disk, and the system it makes lets *my* SSH keys in, with
> passwordless sudo. The build refuses hardware it doesn't know: before you add your machine, read
> [If you fork it](#if-you-fork-it).

## How it works

- **The system is rebuilt, not maintained.** `sudo python build.py update` assembles a whole new system image while
  the current one keeps running. It is used from the next boot.
- **The root is reset at every boot** to that image. Only the folders listed in [`config/base.toml`](config/base.toml) persist, so
  what isn't in the repository or in that list is gone after a reboot.
- **A bad build can be left.** A build that fails leaves the boot files as they were, and the boot menu keeps the
  previous build.
- **Most desktop apps are sandboxed** with bubblewrap, each with its own home in `~/app/<Name>` and, at most, a
  filtered D-Bus.
- **The disk is encrypted** (LUKS2, with Btrfs on it).

## Worth picking out individually

| What | Where |
| --- | --- |
| Rebuilding the system beside the running one, and publishing its boot files safely | [`doc/BOOT_SAFETY.md`](doc/BOOT_SAFETY.md), [`util/boot_transaction.py`](util/boot_transaction.py) |
| A root recreated at every boot | [`config/system/mkinitcpio/impermanence/`](config/system/mkinitcpio/impermanence/) |
| App sandboxes | [`config/app/lib/sandbox.sh`](config/app/lib/sandbox.sh), and each app's `config/app/<App>/<App>.sh` |
| A two-way Proton Drive sync client for Linux, with a tray icon (third-party, not made by Proton) | [`config/app/Proton Drive/`](config/app/Proton%20Drive/README.md) |
| A game library and launcher | [`config/app/Digital Play Interface/`](config/app/Digital%20Play%20Interface/) |
| Local language models, one of them split across two machines | [`config/app/LLM Serve/`](config/app/LLM%20Serve/README.md) |
| Recipes and patches for old games: translated, their bugs fixed, nothing else changed | [`doc/rom_hack/`](doc/rom_hack/README.md) |
| A coding agent's skill that tidies torrents and music, asking first | [`.claude/skills/clean-torrents/`](.claude/skills/clean-torrents/SKILL.md) |
| Fixes for the hardware above | [`config/host/`](config/host/) |

Most of it expects `/home/max` and the rest of this setup around it: expect to edit what you take.

## What isn't here

The repository has how everything works, not what I keep in it. These paths are named in the code, but left out of git:

| Missing | What it is | Without it |
| --- | --- | --- |
| `private/secrets/` | Passwords, keys and certificates | Updates need the folder, even empty; a feature whose file is missing is skipped. How to make yours: [`doc/RECIPES.md`](doc/RECIPES.md#make-your-own-secrets) |
| `data/` of the [game library](config/app/Digital%20Play%20Interface/) | Where each game comes from, launch settings, artwork | The list ([`games.tsv`](config/app/Digital%20Play%20Interface/library/games.tsv), games to play, not all of which I have) still shows. Formats: [`doc/RECIPES.md`](doc/RECIPES.md#add-a-game-to-the-library) |
| Its `data/hooks/` | What prepares the Steam games I bought to run offline | All else works the same, but a game that insists on Steam won't start offline |
| BIOS, firmware and keys | Dump them from your own consoles | Some systems won't start: [`doc/RECIPES.md`](doc/RECIPES.md#give-the-emulators-their-bios-firmware-and-keys) |
| The rest of `private/` | Personal notes and tools, and what keeps all this from being pushed by mistake | The build needs none of it |
| Games, films and music | Bring your own: [where to get things](doc/RECIPES.md#where-to-get-things) | How I lay them out: [`library-layout.md`](.claude/skills/clean-torrents/library-layout.md) |

`AArch64_setup`, named here and there, is the [same thing for my Android devices](https://codeberg.org/maximilienleclei/AArch64_setup).

## If you fork it

It is written to be worked on with a coding agent: point yours at [`AGENTS.md`](AGENTS.md).

Replace these **before** adding your machine:

1. [`config/home/.ssh/authorized_keys`](config/home/.ssh/authorized_keys): my keys. **Left there, they give me access to your machine.**
2. [`config/home/.gitconfig`](config/home/.gitconfig) and [`config/home/.ssh/config`](config/home/.ssh/config): my git identity and my hosts.
3. `main_disk` in `config/host/<host>/<host>.toml`: the disk that an install erases.
4. `/home/max` and the user name `max`, all over the repository.
5. `leclei.net`, and what runs on my `desktop` for the other machines (Headscale, Jellyfin, Syncthing, ...), with the
   ports its firewall opens for them ([`config/host/desktop/firewall.nft`](config/host/desktop/firewall.nft)).
6. The time zone and locale ([`build/j_configure_system.py`](build/j_configure_system.py)).
7. The USB stick that [`build/install/flash_iso.sh`](build/install/flash_iso.sh) writes to.

Then follow "Add a host" and "Make your own secrets" in [`doc/RECIPES.md`](doc/RECIPES.md), and remove the apps and services you don't want.

## Documentation

- [`FEATURES.md`](FEATURES.md): everything it sets up, in short.
- [`doc/ARCHITECTURE.md`](doc/ARCHITECTURE.md): how the build and the installed system work.
- [`doc/RECIPES.md`](doc/RECIPES.md): step-by-step instructions for the common changes.
- [`doc/BOOT_SAFETY.md`](doc/BOOT_SAFETY.md): what protects the boot, and how to recover.
- [`doc/rom_hack/`](doc/rom_hack/README.md): the old games I play translated and fixed, and how to build them.

## License

[0BSD](LICENSE): do what you want with it, without warranty. Parts that come from other projects keep their own
licenses (the Proton Drive client is [MIT](config/app/Proton%20Drive/LICENSE), for one).
