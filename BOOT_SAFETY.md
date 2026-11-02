# Boot update safety

`build.py update` keeps the existing single Arch menu entry and the existing
`@build` / `@clean` / `@` design.

Package installation, package hooks, and mkinitcpio now write `/boot` inside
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
restore the boot files and previous root. Success removes the temporary
backup, previous root, and obsolete package images. It creates no additional
boot entries or retained boot releases.

This is not an atomic transaction across FAT and Btrfs. A power failure or
SIGKILL during final publication can still require live-USB recovery. The
backup and old snapshot are retained for that case; the next update refuses
to overwrite an unfinished backup. Do not claim this protects against every
possible sudden loss of power or storage failure.

## Interrupted final publication

Unlock LUKS and mount the Btrfs top level. Recovery data is at
`.arch-setup-boot-backup`, with a sibling `.arch-setup-boot-backup.state`:

- No state file: backup creation did not finish; publication did not begin.
- `prepared`: publication started. Restore the EFI files from the backup and,
  if present, restore `@clean.old` to `@clean`. A normal handled failure already
  performs these restores, but retains the backup for inspection.
- `committed`: both boot and root were flushed successfully; only backup
  cleanup remains. Do not restore a partially removed backup.

Inspect recovery state before deleting these paths. After recovery, remove
leftover `@clean.next` and the temporary backup/state file, then retry the update.
