# Custom live ISO

This directory contains every custom input needed to build the Arch live ISO
used by `arch_setup`.

## Layout

- `profile/` is the Archiso releng profile and live-environment package list.
- `profile/localrepo/` contains the MT7927 DKMS package used by the live image.
- `../install` is the source for the executable live launcher.
- `../live_install.sh` performs the Wi-Fi, Codex, and installer sequence.
- `flash_iso.sh` writes the latest verified build to the dedicated setup USB
  and initializes its writable `ARCH_SETUP_DATA` partition.
- `../util/live_network.py` implements the prompted Wi-Fi connection.
- `logs/` stores live-install transcripts on the writable USB copy and is
  ignored by Git.

The repository root, including `.git/`, is copied into the ISO as
`/arch_setup`. That copy is a read-only fallback. When the ISO is flashed by
`flash_iso.sh`, the remaining USB space is formatted as an ext4 volume labeled
`ARCH_SETUP_DATA` and initialized with a writable copy of the repository. This
is the copy to edit, replace, and commit from the live environment.
Generated ISO files and mkarchiso work directories are kept outside this
repository.

## Building

Build from an Arch or CachyOS environment with `archiso`, `xorriso`, and
`rsync` installed:

```bash
bash live_iso/build_iso.sh
```

By default, output goes to `../arch_setup_iso_output`. Set
`ARCH_SETUP_ISO_OUTPUT_DIR` to choose another output directory.

If the host does not have Archiso installed, use Docker or Podman instead:

```bash
bash live_iso/build_iso_container.sh
```

The container recipe is defined by `Containerfile` and
`builder-packages.txt`. The runtime needs network access and privileged
container support because `mkarchiso` creates filesystems and boot images. The
Podman path uses rootful Podman automatically because rootless containers cannot
perform the mounts required by `mkarchiso`.

The script creates a temporary profile, injects the repository’s launcher,
builds the live filesystem with `mkarchiso`, adds the repository payload at
the ISO root, and writes a SHA-256 checksum beside the ISO.

At runtime, the launcher first looks for a writable GUI-mounted
`arch_setup/` copy and then the boot-media copy at
`/run/archiso/bootmnt/arch_setup`. When the boot-media copy is selected, the
live launcher attempts to remount the USB read-write before creating `logs/`.
The boot entries use `copytoram=n` so the boot medium remains mounted for
live-session edits; a genuinely read-only medium still falls back to a
temporary transcript.

After flashing, the writable copy normally appears in the file manager as
`ARCH_SETUP_DATA`. Copy or replace its `arch_setup/` directory as needed; the
launcher will prefer that writable copy automatically. The ISO volume itself
will still appear as `ARCH_YYYYMM` and remains read-only.

The boot entries set `cow_spacesize=8G`, giving the live session headroom for
the Codex installer and temporary package files. This is a tmpfs ceiling, not
an 8 GB allocation at boot.

Live installs write their transcript to `arch_setup/logs/` on the USB when
that folder is writable. The same transcript is also copied to the installed
system under `/var/log/boot/arch-setup/` after the target filesystem is ready.

## Build and flash the setup USB

The normal Linux workflow is now:

```bash
bash live_iso/build_iso_container.sh
sudo bash live_iso/flash_iso.sh --yes
```

The flash helper selects the newest
`archlinux-mt7927-setup-*.iso` from `../arch_setup_iso_output`, verifies its
adjacent `.sha256` file, confirms the USB model and serial, and refuses to
continue if any partition is mounted. It writes to the dedicated whole-device
path:

`/dev/disk/by-id/usb-SanDisk_Cruzer_4C530001260517123301-0:0`

The `--yes` option skips the final confirmation after those checks. Omit it to
review the target and type `FLASH` interactively. This operation overwrites the
USB, recreates the writable data partition, and initializes it from the current
checkout; do not substitute a partition path such as `-part1`.

## Refreshing the Arch base

The checked-in profile is the known-good base for this setup. When a newer
Archiso releng profile is needed, update `profile/` from the current Archiso
releng profile, then reapply the tracked custom changes: the package list,
`pacman.conf`, `profiledef.sh`, the live network defaults, and the local MT7927
repository. Run the build script again and retain the previous ISO until the
new one has booted and connected on the Legion.

The official Arch ISO itself does not need to be copied into this repository;
the profile and package repositories are the reproducible build inputs. Verify
the resulting ISO and its checksum before writing it to USB.

## MT7927 driver

The local `mediatek-mt7927-dkms` package contains the DKMS source and is
installed together with the live kernel and matching headers. DKMS therefore
builds the modules for the kernel selected by the current Archiso profile;
precompiled modules from an older ISO are not reused.

If the driver package is updated, replace the package in
`profile/localrepo/` and regenerate the `arch-setup-live` repository database
before building.

The installed target system separately receives its host-specific CachyOS
kernel and Legion packages through `build.py`; the live Arch kernel is only
the installer environment unless the optional USB-kernel update path is used.
