from pathlib import Path
from utils.shell import run_cmd


def g_install_non_core_packages(extra_packages: list[str], sandboxed_packages: dict, username: str):
    mount_persiting_paru_pip_cache(username)
    paru_install_packages(extra_packages, username)
    install_sandboxed_packages(sandboxed_packages, username)
    setup_venv_maestral(username)
    setup_shadps4_appimage(username)


def mount_persiting_paru_pip_cache(username: str):
    run_cmd(f"mkdir -p /mnt/build/home/{username}/.cache/paru/clone")
    run_cmd(f"mkdir -p /mnt/build/home/{username}/.cache/pip")
    run_cmd(f"mount --bind /mnt/build/persist/home/{username}/.cache/paru/clone /mnt/build/home/{username}/.cache/paru/clone")
    run_cmd(f"mount --bind /mnt/build/persist/home/{username}/.cache/pip /mnt/build/home/{username}/.cache/pip")
    

def paru_install_packages(packages: list[str], username: str, needed: bool = False):
    """Install packages via paru."""
    needed_flag = "--needed " if needed else ""
    # --ask 4 auto-accepts removing conflicting packages (e.g. iptables -> iptables-nft)
    run_cmd(f"arch-chroot /mnt/build su - {username} -c 'paru -S --noconfirm --ask 4 {needed_flag}{' '.join(packages)}'")


def install_sandboxed_packages(sandboxed: dict, username: str, needed: bool = False):
    package_names = [pkg.name for pkg in sandboxed.values()]
    paru_install_packages(package_names, username, needed=needed)
    for key, pkg in sandboxed.items():
        setup_sandbox_dir(username, key)
        wrap_dot_desktop_files(pkg.name, sandbox_key=key, username=username)


def setup_sandbox_dir(username: str, sandbox_key: str):
    """Create sandbox directory for a sandboxed app."""
    run_cmd(f"mkdir -p /mnt/build/home/{username}/sandboxed/{sandbox_key.lower()}")
    run_cmd(f"arch-chroot /mnt/build chown {username}:{username} /home/{username}/sandboxed/{sandbox_key.lower()}")


def wrap_dot_desktop_files(package_name: str, sandbox_key: str, username: str):
    # Find .desktop files installed by the package (paru works for both repo and AUR)
    result = run_cmd(f"arch-chroot /mnt/build paru -Ql {package_name} | grep '\\.desktop$'", exit_on_non_zero_returncode=False)
    if not result.stdout.strip():
        return
    # Process each .desktop file
    for line in result.stdout.strip().split('\n'):
        dot_desktop_path = line.split()[-1]  # e.g., /usr/share/applications/brave-browser.desktop
        # Skip .desktop files from /usr/lib (use /usr/share/applications instead)
        if '/usr/lib' in dot_desktop_path:
            continue
        dot_desktop_name = dot_desktop_path.split('/')[-1]
        user_dot_desktop = f"/home/{username}/.local/share/applications/{dot_desktop_name}"
        # Skip if wrapper already exists
        if Path(f"/mnt/build{user_dot_desktop}").exists():
            continue
        # Create user applications directory
        run_cmd(f"mkdir -p /mnt/build/home/{username}/.local/share/applications")
        # Copy .desktop file to user directory
        run_cmd(f"cp /mnt/build{dot_desktop_path} /mnt/build{user_dot_desktop}")
        # Build bwrap command with sandboxed home but real Downloads folder
        bwrap = f"bwrap --dev-bind / / --proc /proc --bind /home/{username}/sandboxed/{sandbox_key.lower()} /home/{username} --bind /home/{username}/Downloads /home/{username}/Downloads"
        # Modify Exec= line to use bwrap
        run_cmd(f"sed -i 's|^Exec=|Exec={bwrap} |' /mnt/build{user_dot_desktop}")
        # Fix ownership
        run_cmd(f"arch-chroot /mnt/build chown -R {username}:{username} /home/{username}/.local")


def setup_venv_maestral(username: str):
    """Create venv and install maestral packages."""
    # Create venv
    run_cmd(f"arch-chroot /mnt/build su - {username} -c 'python -m venv /home/{username}/venv'")
    # Install maestral packages
    run_cmd(f"arch-chroot /mnt/build su - {username} -c '/home/{username}/venv/bin/pip install maestral==1.9.6 maestral_qt==1.9.5'")
    # Create sandbox directory for maestral
    setup_sandbox_dir(username, "maestral")


def setup_shadps4_appimage(username: str):
    """Download and setup ShadPS4Plus AppImage."""
    # Create sandbox directory
    setup_sandbox_dir(username, "shadps4")

    # Download AppImage zip from GitHub
    zip_url = "https://github.com/AzaharPlus/shadPS4Plus/releases/download/SHAD_PS4_PLUS_0_12_0_A/ShadPs4Plus-0.12.0-A-linux.zip"
    zip_path = f"/mnt/build/home/{username}/sandboxed/shadps4/ShadPs4Plus-0.12.0-A-linux.zip"
    run_cmd(f"curl -L {zip_url} -o {zip_path}")

    # Extract AppImage from zip
    run_cmd(f"unzip -o {zip_path} -d /mnt/build/home/{username}/sandboxed/shadps4/")

    # Remove zip after extraction
    run_cmd(f"rm {zip_path}")

    # Make AppImage executable
    run_cmd(f"chmod +x /mnt/build/home/{username}/sandboxed/shadps4/shadps4plus.AppImage")

    # Create .desktop file
    desktop_dir = f"/mnt/build/home/{username}/.local/share/applications"
    run_cmd(f"mkdir -p {desktop_dir}")

    desktop_content = f"""[Desktop Entry]
Type=Application
Name=ShadPS4
Exec=bwrap --dev-bind / / --proc /proc --bind /home/{username}/sandboxed/shadps4 /home/{username} /home/{username}/sandboxed/shadps4/shadps4plus.AppImage
Icon=application-x-executable
Categories=Game;Emulator;
"""

    desktop_path = f"{desktop_dir}/shadps4.desktop"
    with open(desktop_path, "w") as f:
        f.write(desktop_content)

    # Fix ownership
    run_cmd(f"arch-chroot /mnt/build chown -R {username}:{username} /home/{username}/.local")
    run_cmd(f"arch-chroot /mnt/build chown -R {username}:{username} /home/{username}/sandboxed/shadps4")
