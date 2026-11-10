import shlex

from step.lac_read_apple_metadata import (
    _installed_kernel_releases,
    _verify_kernel_package_pair,
)
from step.lae_patch_apple_btf import _strip_apple_dkms_btf
from util.shell import build_path, chroot, write_file


def _setup_apple_battery(kernel: str) -> None:
    """Make the patched Apple battery driver load in the installed system."""
    _verify_kernel_package_pair(kernel)
    modules_load_path = build_path("/etc/modules-load.d/apple-battery.conf")
    write_file(modules_load_path, "sbs\napplesmc\n")

    _strip_apple_dkms_btf()
    # arch-chroot does not change uname(2), so bare depmod would inspect the
    # live USB's kernel rather than the kernel installed in the target.
    for kernel_release in _installed_kernel_releases(kernel):
        chroot(f"depmod -a {shlex.quote(kernel_release)}")
    # The DKMS package hook ran before the BTF sections were removed.  Rebuild
    # the image so its module metadata is consistent with the final files.
    chroot("mkinitcpio -P")
