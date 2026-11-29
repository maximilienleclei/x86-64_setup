import errno
import logging

from config.apps import app_wrappers
from util.shell import PROJECT_ROOT, build_path, write_file

logger = logging.getLogger(__name__)

# Shell functions shared by several launchers. Launchers load the installed
# copy with `source /usr/local/lib/x86-64-setup/sandbox.sh`.
_SANDBOX_LIBRARY_SOURCE = "app/lib/sandbox.sh"
_SANDBOX_LIBRARY_TARGET = "/usr/local/lib/x86-64-setup/sandbox.sh"


def make_app_scripts_executable() -> None:
    """Restore executable bits when the payload allows source-file changes.

    The live ISO payload is normally mounted read-only.  The installed wrapper
    files receive mode 0755 in ``write_file()``, so a read-only source payload
    must not abort the build here.
    """
    app_dir = PROJECT_ROOT / "app"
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
    for command, relative_source in app_wrappers().items():
        write_file(
            build_path(f"/usr/local/bin/{command}"),
            (PROJECT_ROOT / relative_source).read_text(),
            mode=0o755,
        )


def install_llm_wrapper() -> None:
    """Install the local LLM controller and profile manifest (driven by Pi's /llm and model picker; no shell command)."""
    for filename in ("llm.py", "engine_setup.py", "profiles.json", "README.md", "ROLLOUT.md", "MEMORY_PROFILES.md", "flash_profiles.py",
                     "flash_next_trial.py", "stage_rpc/build.py", "stage_rpc/ggml-stage-v1.patch",
                     "stage_rpc/smoke.cpp", "stage_rpc/stage_codec_smoke.cpp", "stage_rpc/vulkan_staging_smoke.cpp"):
        source = PROJECT_ROOT / "app" / "Local AI" / filename
        write_file(
            build_path(f"/usr/local/lib/x86-64-setup-llm/{filename}"),
            source.read_text(),
            mode=0o755 if filename == "llm.py" else 0o644,
        )


def install_pi_wrapper() -> None:
    """Install everything required for a first-run Pi bootstrap."""
    for source in sorted((PROJECT_ROOT / "app/pi").iterdir()):
        if source.is_file():
            write_file(build_path(f"/usr/local/lib/x86-64-setup-pi/{source.name}"), source.read_text(), mode=0o644)
    write_file(build_path("/usr/local/bin/pi"), (PROJECT_ROOT / "app/pi.sh").read_text(), mode=0o755)
