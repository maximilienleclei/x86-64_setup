from util.shell import build_path, chroot, copy_project_file


def setup_deck_gpu_memory() -> None:
    """Raise the Deck's GPU memory ceiling (GTT) from half of RAM to 12 GiB.

    ttm loads from the initramfs (the kms hook), so the option must be inside
    it: modconf copies /etc/modprobe.d, and the image is rebuilt here because
    step f built it before this file existed. The boot entries are unchanged.
    """
    copy_project_file(
        "config/host/deck/ttm-gpu-memory.conf",
        build_path("/etc/modprobe.d/ttm-gpu-memory.conf"),
        mode=0o644,
    )
    chroot("mkinitcpio -P")
