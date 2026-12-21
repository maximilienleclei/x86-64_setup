"""Sign the boot files for Secure Boot and add the Easy Anti-Cheat boot entry.

Only on a host whose packages have ``linux-cachyos-eac``. Easy Anti-Cheat (Fortnite) starts a
game only on a machine booted with Secure Boot, by a boot manager and a kernel signed with a
key Epic knows: CachyOS's are. They get a boot entry of their own; the normal entries keep
their kernel, signed with this machine's own key so that Secure Boot lets it start too.
doc/BOOT_SAFETY.md ("Secure Boot") has the whole of it.
"""

from pathlib import Path

from util.boot_transaction import EAC_ENTRY, ENTRY
from util.shell import build_path, chroot, copy_project_file, write_file

EAC_KERNEL = "linux-cachyos-eac"
# After the previous build's: never the first entry, never the default
EAC_SORT_KEY = "arch-3-eac"
# What Easy Anti-Cheat looks for on the kernel's command line
# (https://wiki.cachyos.org/configuration/easy_anti_cheat/)
EAC_OPTIONS = (
    "lockdown=integrity lsm=landlock,lockdown,yama,integrity,bpf iommu.passthrough=0 "
    "intel_iommu=on module.sig_enforce=1 sysctl.kernel.kexec_load_disabled=1"
)
_SOURCE = "config/system/secure_boot"
_SIGN = "/usr/local/libexec/x86-64-setup-sign-boot-files"


def s_sign_boot_files(kernel: str, packages: list[str]) -> None:
    """Sign, check and list the boot files of a host with the EAC kernel."""
    if EAC_KERNEL not in packages:
        return
    copy_project_file(f"{_SOURCE}/sign_boot_files.sh", build_path(_SIGN), mode=0o755)
    copy_project_file(
        f"{_SOURCE}/x86-64-setup-secure-boot",
        build_path("/usr/local/bin/x86-64-setup-secure-boot"),
        mode=0o755,
    )
    chroot(f"{_SIGN} {kernel}")
    entry = build_path(f"/boot/{ENTRY}").read_text()
    write_file(build_path(f"/boot/{EAC_ENTRY}"), eac_entry_text(entry, kernel))


def eac_entry_text(entry_text: str, kernel: str) -> str:
    """The normal entry with the EAC kernel, its initramfs and its options."""
    lines = []
    for line in entry_text.splitlines():
        key, _, value = line.partition(" ")
        value = value.strip()
        if key == "title":
            value = "Arch (Easy Anti-Cheat)"
        elif key == "linux":
            value = f"/vmlinuz-{EAC_KERNEL}"
        elif key == "initrd" and Path(value).name == f"initramfs-{kernel}.img":
            value = f"/initramfs-{EAC_KERNEL}.img"
        elif key == "options":
            value = f"{value} {EAC_OPTIONS}"
        elif key == "sort-key":
            value = EAC_SORT_KEY
        lines.append(f"{key:<7} {value}")
    return "\n".join(lines) + "\n"
