import errno
import logging

from config.apps import app_wrappers
from util.shell import PROJECT_ROOT, build_path, write_file

logger = logging.getLogger(__name__)

# Shell functions shared by several launchers. Launchers load the installed
# copy with `source /usr/local/lib/x86-64-setup/sandbox.sh`.
_SANDBOX_LIBRARY_SOURCE = "config/app/lib/sandbox.sh"
_SANDBOX_LIBRARY_TARGET = "/usr/local/lib/x86-64-setup/sandbox.sh"
_LAUNCHER_FOLDERS_SOURCE = "config/app/lib/launcher_folders.sh"
_LAUNCHER_FOLDERS_TARGET = "/usr/local/lib/x86-64-setup/launcher_folders.sh"
_LAUNCHER_RECORDS_SOURCE = "config/app/lib/launcher_records.py"
_LAUNCHER_RECORDS_TARGET = "/usr/local/lib/x86-64-setup/launcher-records"
_SWITCH_CONTROLLERS_SOURCE = "config/app/lib/switch_controllers.py"
_SWITCH_CONTROLLERS_TARGET = "/usr/local/lib/x86-64-setup/switch-controllers"


def make_app_scripts_executable() -> None:
    """Restore executable bits when the payload allows source-file changes.

    The live ISO payload is normally mounted read-only.  The installed wrapper
    files receive mode 0755 in ``write_file()``, so a read-only source payload
    must not abort the build here.
    """
    app_dir = PROJECT_ROOT / "config/app"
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


def install_app_wrappers() -> None:
    """Install every launcher command registered in ``config/apps.py``.

    The installed copies live in /usr/local/bin so that launchers never
    depend on the source checkout.
    """
    write_file(
        build_path(_SANDBOX_LIBRARY_TARGET),
        (PROJECT_ROOT / _SANDBOX_LIBRARY_SOURCE).read_text(),
        mode=0o644,
    )
    # The publishers' launchers' game folders on the USB SSD: made at start, the empty ones removed at close
    write_file(
        build_path(_LAUNCHER_FOLDERS_TARGET),
        (PROJECT_ROOT / _LAUNCHER_FOLDERS_SOURCE).read_text(),
        mode=0o644,
    )
    # What the publishers' launchers installed, shared through the drive their games are on
    write_file(
        build_path(_LAUNCHER_RECORDS_TARGET),
        (PROJECT_ROOT / _LAUNCHER_RECORDS_SOURCE).read_text(),
        mode=0o755,
    )
    # Eden's and Lichii's players: every controller connected bound before the emulator starts
    write_file(
        build_path(_SWITCH_CONTROLLERS_TARGET),
        (PROJECT_ROOT / _SWITCH_CONTROLLERS_SOURCE).read_text(),
        mode=0o755,
    )
    # Jellyfin Desktop's settings, put in its profiles by its launcher before it starts
    for name, mode in (("apply_settings.py", 0o755), ("settings.toml", 0o644)):
        write_file(
            build_path(f"/usr/local/lib/x86-64-setup/jellyfin-desktop/{name}"),
            (PROJECT_ROOT / "config/app/Jellyfin Desktop/settings" / name).read_text(),
            mode=mode,
        )
    # Jellyfin Desktop's way to Jellyfin, which plays the Dolby Atmos version of a track when the
    # soundbar's rear speakers are on: run by its launcher while the app runs
    write_file(
        build_path("/usr/local/lib/x86-64-setup/jellyfin-desktop/atmos_proxy.py"),
        (PROJECT_ROOT / "config/app/Jellyfin Desktop/atmos_proxy.py").read_text(),
        mode=0o755,
    )
    # Waves's settings, put in its settings.json by its launcher before it starts
    for name, mode in (("apply_settings.py", 0o755), ("settings.toml", 0o644)):
        write_file(
            build_path(f"/usr/local/lib/x86-64-setup/waves/{name}"),
            (PROJECT_ROOT / "config/app/Waves/settings" / name).read_text(),
            mode=mode,
        )
    # The titles of the albums and tracks Waves saved, without their edition labels: run by its launcher once it quits
    write_file(
        build_path("/usr/local/lib/x86-64-setup/waves/tidy_titles.py"),
        (PROJECT_ROOT / "config/app/Waves/tidy_titles.py").read_text(),
        mode=0o755,
    )
    # The Dolby Atmos versions of tracks saved in stereo too, left out of Jellyfin by a .ignore: run
    # by Waves's launcher after the titles; legion's Jellyfin Desktop proxy finds them with it too
    write_file(
        build_path("/usr/local/lib/x86-64-setup/waves/atmos_twins.py"),
        (PROJECT_ROOT / "config/app/Waves/atmos_twins.py").read_text(),
        mode=0o755,
    )
    # Lavender's settings, put in its database by its launcher before it starts
    for name, mode in (("apply_settings.py", 0o755), ("settings.toml", 0o644)):
        write_file(
            build_path(f"/usr/local/lib/x86-64-setup/lavender/{name}"),
            (PROJECT_ROOT / "config/app/Lavender/settings" / name).read_text(),
            mode=mode,
        )
    # Nicotine+'s shares of the Dolby Atmos albums, made by its launcher before it starts
    write_file(
        build_path("/usr/local/lib/x86-64-setup/nicotine/atmos_shares.py"),
        (PROJECT_ROOT / "config/app/Nicotine+/atmos_shares.py").read_text(),
        mode=0o755,
    )
    for command, relative_source in app_wrappers().items():
        write_file(
            build_path(f"/usr/local/bin/{command}"),
            (PROJECT_ROOT / relative_source).read_text(),
            mode=0o755,
        )


def install_llm_wrapper() -> None:
    """Install the local LLM controller and profile manifest (driven by Pi's /llm and model picker; no shell command)."""
    for filename in ("llm.py", "strata_engine.py", "basalt_engine.py", "split_engine.py", "split_engine.patch",
                     "engine_setup.py", "profiles.json", "README.md"):
        source = PROJECT_ROOT / "config/app/LLM Serve" / filename
        write_file(
            build_path(f"/usr/local/lib/x86-64-setup-llm/{filename}"),
            source.read_text(),
            mode=0o755 if filename == "llm.py" else 0o644,
        )


def install_pi_wrapper() -> None:
    """Install everything required for a first-run Pi bootstrap."""
    for source in sorted((PROJECT_ROOT / "config/app/Pi").iterdir()):
        if source.is_file() and source.name != "Pi.sh":  # Pi.sh is the command, below
            write_file(build_path(f"/usr/local/lib/x86-64-setup-pi/{source.name}"), source.read_text(), mode=0o644)
    write_file(build_path("/usr/local/bin/pi"), (PROJECT_ROOT / "config/app/Pi/Pi.sh").read_text(), mode=0o755)
