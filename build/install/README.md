# Custom Arch ISO setup

This directory contains every custom input needed to build the Arch live ISO
used by `x86-64_setup`.

## Layout

- `profile/` is the Archiso releng profile and live-environment package list.
- `profile/localrepo/` contains the MT7927 DKMS package used by the live image.
- `install` (this folder's) is the source for the executable live launcher.
- `live_install.sh` performs the Wi-Fi, Codex, and installer sequence.
- `flash_iso.sh` writes the latest verified build to the dedicated setup USB
  and initializes its writable `X86_64_SETUP` partition.
- `output_dir.sh` chooses where the ISOs go.
- `../util/live_network.py` implements the prompted Wi-Fi connection.
- `logs/` stores live-install transcripts on the writable USB copy and is
  ignored by Git.

The ISO contains the live environment and a small bootstrap launcher, but no
`x86-64_setup/` repository payload. When the ISO is flashed by `flash_iso.sh`,
the remaining USB space is formatted as an ext4 volume labeled
`X86_64_SETUP` and initialized with the one writable copy of the repository.
This is the copy to edit, replace, and commit from the live environment.
Generated ISO files and mkarchiso work directories are kept outside this
repository.

## Building

Build from an Arch or CachyOS environment with `archiso`, `xorriso`, and
`rsync` installed:

```bash
bash build/install/build_iso.sh
```

By default, output goes to `x86-64_setup_iso_output/` on this machine's
storage subvolume (`~/mnt/<main disk name>`), never beside the checkout: Proton
Drive would upload every ISO to all the machines. Set
`X86_64_SETUP_ISO_OUTPUT_DIR` to choose another output directory.

If the host does not have Archiso installed, use Docker or Podman instead:

```bash
bash build/install/build_iso_container.sh
```

The container recipe is defined by `Containerfile` and
`builder-packages.txt`. The runtime needs network access and privileged
container support because `mkarchiso` creates filesystems and boot images. The
Podman path uses rootful Podman automatically because rootless containers cannot
perform the mounts required by `mkarchiso`.

The script creates a temporary profile, injects the repository’s bootstrap
launcher, builds the live filesystem with `mkarchiso`, and writes a SHA-256
checksum beside the ISO.

At runtime, the launcher first looks for a writable GUI-mounted
`x86-64_setup/` copy. If the data volume has not been auto-mounted, it locates
`X86_64_SETUP` by filesystem label and mounts it before selecting the
checkout. The boot entries use `copytoram=n` so the boot medium remains
mounted, while the project checkout and live-install transcript stay on the
writable data volume.

After flashing, the writable copy normally appears in the file manager as
`X86_64_SETUP`. Copy or replace its `x86-64_setup/` directory as needed; the
launcher will prefer that writable copy automatically. The ISO volume itself
will still appear as `ARCH_YYYYMM` and remains read-only; it contains no
second repository copy.

The boot entries set `cow_spacesize=8G`, giving the live session headroom for
the Codex installer and temporary package files. This is a tmpfs ceiling, not
an 8 GB allocation at boot.

Live installs write their transcript to `x86-64_setup/logs/` on the USB when
that folder is writable. The same transcript is also copied to the installed
system under `/var/log/boot/arch-setup/` after the target filesystem is ready.

## Build and flash the setup USB

The normal Linux workflow is now:

```bash
bash build/install/build_iso_container.sh
sudo bash build/install/flash_iso.sh --yes
```

The flash helper selects the newest
`archlinux-mt7927-setup-*.iso` from the output directory, verifies its
adjacent `.sha256` file, confirms the USB model and serial, and refuses to
continue if any partition is mounted. It writes to the dedicated whole-device
path:

`/dev/disk/by-id/usb-SanDisk_Cruzer_4C530001260517123301-0:0`

The `--yes` option skips the final confirmation after those checks. Omit it to
review the target and type `FLASH` interactively. This operation overwrites the
USB and recreates the writable data partition; do not substitute a partition
path such as `-part1`.

No image of the old USB is saved first (reading the whole stick was slow):
the USB is only an ISO and a clone of a commit, and both are kept.
`build_iso.sh` keeps the two newest ISOs, and each flash adds a line with the
date and the commit to the ISO's `.flashed` file. If a new USB doesn't boot,
flash the previous ISO with the commit its `.flashed` file names:

```bash
sudo bash build/install/flash_iso.sh --commit <commit> <output dir>/archlinux-mt7927-setup-<previous>.iso
```

The writable copy is a git clone at the repository's `origin/main` (or the
`--commit` given), fetched just before (the files of the checkout may lag behind it while Proton Drive
syncs). The flash prints the commit it used. Git-ignored files are not on the
USB, `private/secrets/` included: a lost USB gives away no password hash, key or
certificate. A fresh install asks for its passwords and skips, with a
warning, what needs a secret; once Proton Drive has synced `private/secrets/` into the
installed checkout, the first `sudo python build.py update` adds the rest.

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
`profile/localrepo/` and regenerate the `x86-64-setup-live` repository database
before building.

The installed target system separately receives its host-specific CachyOS
kernel and Legion packages through `build.py`; the live Arch kernel is only
the installer environment unless the optional USB-kernel update path is used.
