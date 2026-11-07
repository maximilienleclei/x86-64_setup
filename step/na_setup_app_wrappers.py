import errno
import logging
from pathlib import Path

from util.shell import build_path, write_file

logger = logging.getLogger(__name__)

_SANDBOXED_APP_WRAPPERS = {
    "arch-setup-proton-pass": "app/ProtonPass.sh",
    "arch-setup-signal": "app/Signal.sh",
    "signal-desktop": "app/Signal.sh",
    "arch-setup-wechat": "app/WeChat.sh",
    "wechat": "app/WeChat.sh",
    "arch-setup-kdeconnect": "app/KDEConnect.sh",
    "kdeconnect-app": "app/KDEConnect.sh",
    "arch-setup-kdeconnectd": "app/KDEConnectDaemon.sh",
    "arch-setup-steam": "app/Steam.sh",
    "arch-setup-cemu": "app/Cemu.sh",
    "arch-setup-rpcs3": "app/RPCS3.sh",
    "arch-setup-retroarch": "app/RetroArch.sh",
    "arch-setup-ryujinx": "app/Ryujinx.sh",
    "arch-setup-shadps4": "app/ShadPS4.sh",
    "arch-setup-qbittorrent": "app/qBittorrent.sh",
    "arch-setup-jellyfin": "app/Jellyfin.sh",
    "arch-setup-apollo": "app/Apollo.sh",
    "arch-setup-moonlight": "app/Moonlight.sh",
    "moonlight": "app/Moonlight.sh",
    "arch-setup-ludusavi": "app/Ludusavi.sh",
}
def _make_app_scripts_executable() -> None:
    """Restore executable bits when the payload allows source-file changes.

    The live ISO payload is normally mounted read-only.  The installed wrapper
    files receive mode 0755 in ``write_file()``, so a read-only source payload
    must not abort the build here.
    """
    project_root = Path(__file__).parent.parent
    app_dir = project_root / "app"
    for sh_file in app_dir.rglob("*.sh"):
        if sh_file.stat().st_mode & 0o111 == 0o111:
            continue
        try:
            sh_file.chmod(0o755)
        except OSError as error:
            if error.errno in {errno.EACCES, errno.EPERM, errno.EROFS}:
                logger.warning(
                    "Could not set executable bit on read-only payload file %s; "
                    "installed copies set their own mode",
                    sh_file,
                )
                continue
            raise


def _install_claude_wrapper() -> None:
    """Install the app-local Claude Code wrapper to /usr/local/bin/claude."""
    project_root = Path(__file__).parent.parent
    wrapper_src = project_root / "app/claude.sh"
    write_file(build_path("/usr/local/bin/claude"), wrapper_src.read_text(), mode=0o755)


def _install_codex_wrapper() -> None:
    """Install the app-local Codex CLI wrapper to /usr/local/bin/codex."""
    project_root = Path(__file__).parent.parent
    wrapper_src = project_root / "app/codex.sh"
    write_file(build_path("/usr/local/bin/codex"), wrapper_src.read_text(), mode=0o755)


def _install_code_wrapper() -> None:
    """Install VSCodium wrapper to /usr/local/bin/ so 'code .' opens VSCodium."""
    project_root = Path(__file__).parent.parent
    wrapper_src = project_root / "app/VSCodium.sh"
    write_file(build_path("/usr/local/bin/code"), wrapper_src.read_text(), mode=0o755)


def _install_protonvpn_wrapper() -> None:
    """Install ProtonVPN wrapper to /usr/local/bin/protonvpn."""
    project_root = Path(__file__).parent.parent
    wrapper_src = project_root / "app/ProtonVPN.sh"
    write_file(build_path("/usr/local/bin/protonvpn"), wrapper_src.read_text(), mode=0o755)


def _install_nextcloud_wrapper() -> None:
    """Install Nextcloud and shared portal URL wrappers."""
    project_root = Path(__file__).parent.parent
    wrapper_src = project_root / "app/Nextcloud.sh"
    write_file(build_path("/usr/local/bin/nextcloud"), wrapper_src.read_text(), mode=0o755)
    open_url_src = project_root / "app/NextcloudOpenURL.sh"
    open_url = open_url_src.read_text()
    for command in ("nextcloud-open-url", "arch-setup-open-url"):
        write_file(
            build_path(f"/usr/local/bin/{command}"),
            open_url,
            mode=0o755,
        )


def _install_sandboxed_app_wrappers() -> None:
    """Install wrappers whose launchers must not depend on the source checkout."""
    project_root = Path(__file__).parent.parent
    for command, relative_source in _SANDBOXED_APP_WRAPPERS.items():
        wrapper_src = project_root / relative_source
        write_file(
            build_path(f"/usr/local/bin/{command}"),
            wrapper_src.read_text(),
            mode=0o755,
        )


def _install_llm_wrapper() -> None:
    """Install the local LLM controller and profile manifest."""
    project_root = Path(__file__).parent.parent
    for filename in ("llm.py", "engine_setup.py", "profiles.json", "README.md", "ROLLOUT.md", "MEMORY_PROFILES.md", "flash_profiles.py",
                     "flash_next_trial.py", "stage_rpc/build.py", "stage_rpc/ggml-stage-v1.patch",
                     "stage_rpc/smoke.cpp", "stage_rpc/stage_codec_smoke.cpp", "stage_rpc/vulkan_staging_smoke.cpp"):
        source = project_root / "app" / "llm" / filename
        write_file(
            build_path(f"/usr/local/lib/arch-setup-llm/{filename}"),
            source.read_text(),
            mode=0o755 if filename == "llm.py" else 0o644,
        )
    write_file(
        build_path("/usr/local/bin/llm"),
        (project_root / "app/llm.sh").read_text(),
        mode=0o755,
    )


def _install_pi_wrapper() -> None:
    """Install everything required for a first-run Pi bootstrap."""
    project_root = Path(__file__).parent.parent
    for source in sorted((project_root / "app/pi").iterdir()):
        if source.is_file():
            write_file(build_path(f"/usr/local/lib/arch-setup-pi/{source.name}"), source.read_text(), mode=0o644)
    write_file(build_path("/usr/local/bin/pi"), (project_root / "app/pi.sh").read_text(), mode=0o755)
