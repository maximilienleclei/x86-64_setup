from pathlib import Path
from utils.shell import run_cmd


def g_install_non_core_packages(extra_packages: list[str], username: str):
    mount_persiting_paru_pip_cache(username)
    run_cmd(f"arch-chroot /mnt/build chown -R {username}:{username} /home/{username}")
    paru_install_packages(extra_packages, username)
    setup_venv_maestral(username)
    setup_shadps4_appimage(username)


def mount_persiting_paru_pip_cache(username: str):
    # Create persist directories first (source for bind mount)
    run_cmd(f"mkdir -p /mnt/build/persist/home/{username}/.cache/paru/clone")
    run_cmd(f"mkdir -p /mnt/build/persist/home/{username}/.cache/pip")
    # Create build directories (target for bind mount)
    run_cmd(f"mkdir -p /mnt/build/home/{username}/.cache/paru/clone")
    run_cmd(f"mkdir -p /mnt/build/home/{username}/.cache/pip")
    # Bind mount persist to build
    run_cmd(f"mount --bind /mnt/build/persist/home/{username}/.cache/paru/clone /mnt/build/home/{username}/.cache/paru/clone")
    run_cmd(f"mount --bind /mnt/build/persist/home/{username}/.cache/pip /mnt/build/home/{username}/.cache/pip")
    

def paru_install_packages(packages: list[str], username: str, needed: bool = False):
    """Install packages via paru."""
    needed_flag = "--needed " if needed else ""
    # --ask 4 auto-accepts removing conflicting packages (e.g. iptables -> iptables-nft)
    run_cmd(f"arch-chroot /mnt/build su - {username} -c 'paru -S --noconfirm --ask 4 {needed_flag}{' '.join(packages)}'")


def setup_venv_maestral(username: str):
    """Create venv and install maestral packages."""
    # Create venv
    run_cmd(f"arch-chroot /mnt/build su - {username} -c 'python -m venv /home/{username}/venv'")
    # Install maestral packages
    run_cmd(f"arch-chroot /mnt/build su - {username} -c '/home/{username}/venv/bin/pip install maestral==1.9.5 maestral_qt==1.9.5'")


def setup_shadps4_appimage(username: str):
    """Download and setup ShadPS4Plus AppImage."""
    zip_url = "https://github.com/AzaharPlus/shadPS4Plus/releases/download/SHAD_PS4_PLUS_0_12_0_A/ShadPs4Plus-0.12.0-A-linux.zip"
    zip_path = f"/home/{username}/Downloads/ShadPs4Plus-0.12.0-A-linux.zip"

    run_cmd(f"arch-chroot /mnt/build curl -L {zip_url} -o {zip_path}")
    run_cmd(f"arch-chroot /mnt/build unzip -o {zip_path} -d /usr/local/bin/")
    run_cmd(f"rm /mnt/build{zip_path}")

    run_cmd(f"arch-chroot /mnt/build chmod +x /usr/local/bin/shadps4plus.AppImage")

    desktop_dir = f"/home/{username}/.local/share/applications"
    run_cmd(f"mkdir -p /mnt/build{desktop_dir}")

    desktop_content = f"""[Desktop Entry]
Type=Application
Name=ShadPS4
Exec=/usr/local/bin/shadps4plus.AppImage
Icon=application-x-executable
Categories=Game;Emulator;
"""

    desktop_path = f"/mnt/build{desktop_dir}/shadps4.desktop"
    with open(desktop_path, "w") as f:
        f.write(desktop_content)

    # Fix ownership
    run_cmd(f"arch-chroot /mnt/build chown -R {username}:{username} /home/{username}/.local")
