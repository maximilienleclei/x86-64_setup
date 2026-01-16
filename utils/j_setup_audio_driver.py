from utils.shell import run_cmd


def j_setup_audio_driver(hostname: str):
    """Build and install CS8409 audio driver for MacBook laptops."""
    if hostname != "laptop":
        # Only needed for MacBook laptops
        return

    # Install kernel headers matching the installed kernel
    run_cmd("arch-chroot /mnt/build pacman -S --noconfirm --needed linux-cachyos-lts-headers wget")

    # Clone the CS8409 driver repository inside the chroot
    build_dir = "/tmp/snd_hda_macbookpro_build"
    run_cmd(f"arch-chroot /mnt/build rm -rf {build_dir}")
    run_cmd(f"arch-chroot /mnt/build git clone https://github.com/davidjo/snd_hda_macbookpro.git {build_dir}")

    # Build and install the driver inside the chroot
    # The install script will handle downloading kernel sources and building the module
    run_cmd(f"arch-chroot /mnt/build bash -c 'cd {build_dir} && ./install.cirrus.driver.sh'")

    # Clean up
    run_cmd(f"arch-chroot /mnt/build rm -rf {build_dir}")
