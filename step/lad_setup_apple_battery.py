import shlex

from step.lac_read_apple_metadata import (
    _installed_kernel_releases,
    _verify_kernel_package_pair,
)
from step.lae_patch_apple_btf import _strip_apple_dkms_btf
from util.shell import build_path, chroot, write_file


def _setup_apple_battery(
    kernel: str,
    *,
    build_path_fn=build_path,
    write_file_fn=write_file,
    chroot_fn=chroot,
    verify_kernel_package_pair_fn=_verify_kernel_package_pair,
    strip_apple_dkms_btf_fn=_strip_apple_dkms_btf,
    installed_kernel_releases_fn=_installed_kernel_releases,
) -> None:
    """Make the patched Apple battery driver load in the installed system."""
    verify_kernel_package_pair_fn(kernel)
    modules_load_path = build_path_fn("/etc/modules-load.d/apple-battery.conf")
    write_file_fn(modules_load_path, "sbs\napplesmc\n")

    strip_apple_dkms_btf_fn()
    # arch-chroot does not change uname(2), so bare depmod would inspect the
    # live USB's kernel rather than the kernel installed in the target.
    for kernel_release in installed_kernel_releases_fn(kernel):
        chroot_fn(f"depmod -a {shlex.quote(kernel_release)}")
    # The DKMS package hook ran before the BTF sections were removed.  Rebuild
    # the image so its module metadata is consistent with the final files.
    chroot_fn("mkinitcpio -P")
