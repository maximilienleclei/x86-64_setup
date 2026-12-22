# Boot update safety

`build.py update` builds a complete new system image in `@build` while the
running system stays as it is. Two things protect the machine: a failed
*build* never changes what boots, and a build that succeeded but does not
*work* can be left through a second boot menu entry.

## What an update publishes

Package installation, package hooks, and mkinitcpio write `/boot` inside
`@build`. The working EFI partition is not mounted into the build. A failed or
interrupted package install therefore leaves the current boot files and
`@clean` untouched. `/etc/fstab` still mounts the real ESP by UUID at runtime.

Only after every build step succeeds does cleanup validate the kernel against
its installed module tree, verify the initramfs version and required hooks,
and check EFI free space. It copies the current EFI contents to a temporary
Btrfs backup, flushes it, and publishes the replacement files. Publication
uses temporary files and rename, never a blanket deletion of `/boot`.
The new `@clean` snapshot is created before moving the working snapshot aside.
The previous root remains available until publication and promotion succeed.
Command failures, Python exceptions, and interrupts during this transaction
restore the boot files and every subvolume. Success removes the temporary
backup and the images that are no longer needed.

This is not an atomic transaction across FAT and Btrfs. A power failure or
SIGKILL during final publication can still require live-USB recovery. The
backup and old snapshot are retained for that case; the next update refuses
to overwrite an unfinished backup. Do not claim this protects against every
possible sudden loss of power or storage failure.

## The two boot menu entries

| Menu entry | File on the ESP | Kernel and initramfs | Root is restored from |
| --- | --- | --- | --- |
| **Arch** (first, default) | `loader/entries/arch.conf` | `/vmlinuz-*`, `/initramfs-*` | `@clean`, the newest build |
| **Arch (previous build)** | `loader/entries/arch-previous.conf` | `/arch-previous/*` | `@clean.previous` |

The previous build is the image, kernel, initramfs and kernel command line
that the machine was running when the update was made. An update turns the
image it replaces into the previous build only if the running system was
booted from that image (`build/z_cleanup.py:_clean_is_the_running_image`), so
the entry always points at something that has booted on this machine:

- normal update: the old `@clean` becomes `@clean.previous`; the older
  previous build is deleted;
- update made while running the previous build (because the current one is
  broken), or a second update without a reboot in between: the replaced
  `@clean` was never booted successfully and is deleted; the previous build
  stays as it is.

The entry appears after the first update that replaces an image containing
this mechanism: the first update after this change was introduced has no
previous build yet, and neither has a fresh installation.

Order and default come from `sort-key` in the two entry files (systemd-boot
sorts ascending: `arch-1-current`, `arch-2-previous`) and from
`default arch.conf` in `loader/loader.conf`. The previous-build entry differs
from the entry it was copied from in three lines: title, image paths, and the
kernel parameter `impermanence_source=@clean.previous`, which the initramfs
hook (`config/system/mkinitcpio/impermanence/hook`) reads. The hook accepts only
`@clean` and `@clean.previous`.

## When a new build does not work

1. Reboot and choose **Arch (previous build)** in the boot menu (it is shown
   for 10 seconds). The system that comes up is the one from before the
   update; persisted data (`~/app`, Proton Drive's folders, ...) is the same as always
   (they are kept where an image from before looks for them).
2. Run `sudo x86-64-setup-failed-boot`. It lists and prepares the evidence:

   | Evidence | Where | Covers |
   | --- | --- | --- |
   | Journal of the failed boot | `journalctl -b -1` | everything after the persisted directories were mounted: services, SDDM, Plasma |
   | Initramfs log | `/var/log/boot/boot-<id>.initramfs*.log` | LUKS, Btrfs, restoring the root |
   | The same, on the ESP | `/boot/EFI/ARCH-BOOTLOG/` | boots that never unlocked the disk |
   | Root of the failed boot | `/run/x86-64-setup/failed-root` (subvolume `@failed`, mounted read-only by the command) | files outside persisted directories: `/var/log`, SDDM logs in the home directory, core dumps, the generated `/etc` |
   | Build log | `/var/log/boot/arch-setup/` | what the build did |

   `@failed` exists because the hook, when it starts the previous build,
   keeps the root that the failed boot left behind instead of deleting it. It
   is replaced by the next failure and deleted by the first update that is
   made from a working current build. Not captured: messages between leaving
   the initramfs and mounting the persisted directories, if the boot stopped
   exactly there (they exist only in memory).
3. Fix the repository, commit, and run `sudo python build.py update` from the
   previous build. This replaces the broken `@clean` and keeps the previous
   build as the fallback. Reboot into **Arch**.

Without the helper (for example on a previous build that predates it):

```
sudo mkdir -p /run/x86-64-setup/failed-root
sudo mount -o ro,subvol=@failed /dev/mapper/root /run/x86-64-setup/failed-root
```

## Secure Boot and the Easy Anti-Cheat entry (desktop)

A host whose packages have `linux-cachyos-eac` gets a third entry, **Arch (Easy
Anti-Cheat)** (`loader/entries/arch-eac.conf`): the same image and the same `@clean`,
with CachyOS's signed kernel and the options Easy Anti-Cheat asks for. It is never
the default. That kernel loads no DKMS module. Easy Anti-Cheat's own service, which runs
as root, is started in this entry alone, and only while a game that has it runs
(`config/app/Epic Games Launcher/package/easyanticheat-eos/`).

`build/s_sign_boot_files.py` signs the normal kernel with the machine's own key
(`/var/lib/x86-64-setup-secure-boot`, persisted) and checks that systemd-boot and
the EAC kernel have CachyOS's signature alone. A file that isn't signed stops the
build, before anything is published. The boot files start with Secure Boot on or off.

To turn it on, once, from an image built with this:

1. `sudo x86-64-setup-secure-boot check`: the entries' files are signed (the
   previous build's may not be yet: `enroll` signs it).
2. `systemctl reboot --firmware-setup`: Secure Boot in Setup Mode (delete its keys),
   Secure Boot itself off.
3. `sudo x86-64-setup-secure-boot enroll`: this machine's key, Microsoft's (Windows,
   the graphics card's firmware) and CachyOS's go into the firmware.
4. `systemctl reboot --firmware-setup`: Secure Boot on.
5. `sudo x86-64-setup-secure-boot eac` reboots into the entry once (Play does, for
   Fortnite in the Digital Play Interface); there,
   `sudo eac-status` says whether Easy Anti-Cheat's conditions are met.

**If the machine refuses to boot, turn Secure Boot off in the firmware settings:**
everything starts as before. The install USB isn't signed and needs it off too, and
so does an image built from a commit older than this. To undo it all, turn it off
there and restore the firmware's factory keys. If the persisted keys are lost, the
next build makes new ones: do the steps above again. Turn Secure Boot off **before**
rebooting into such a build.

## The disk does not accept the password

`build.py update` can change the disk (LUKS) password: after a successful
build it swaps in the password set with `change_password.py`
(`util/disk_password.py`). The change applies to the disk, so to both boot
entries. It adds and checks the new password before removing the old one, so
one of the two always opens the disk.

At the boot prompt, try the old password, then the new one. Avoid the numpad
(the desktop layout changes it; the boot prompt does not). Once booted:

```
journalctl -t x86-64-setup | grep -i 'disk password'     # what the build did
sudo ls /var/lib/arch-setup-disk-password/              # header-*.img backups
sudo cryptsetup luksHeaderRestore /dev/<partition> \
    --header-backup-file /var/lib/arch-setup-disk-password/header-<date>.img
```

Restoring a header brings back the passwords it had. The backups live inside
the encrypted disk: they help only while the machine still boots.

## Interrupted final publication

Unlock LUKS and mount the Btrfs top level. Recovery data is at
`.arch-setup-boot-backup`, with a sibling `.arch-setup-boot-backup.state`:

- No state file: backup creation did not finish; publication did not begin.
- `prepared`: publication started. Restore the EFI files from the backup
  (including `arch-previous/` and `loader/entries/arch-previous.conf`) and,
  if present, restore `@clean.old` to `@clean`. A normal handled failure
  already performs these restores, but retains the backup for inspection.
- `committed`: both boot and root were flushed successfully; only backup
  cleanup remains. Do not restore a partially removed backup.

Inspect recovery state before deleting these paths. After recovery, remove
leftover `@clean.next` and the temporary backup/state file, then retry the update.

The replaced image is renamed from `@clean.old` to `@clean.previous` only
after the commit. If the machine loses power in that instant, the
previous-build entry may refer to a missing or older image; the initramfs
then stops with a message naming the subvolume, the **Arch** entry is
unaffected, and the next update completes or rebuilds the pair.
