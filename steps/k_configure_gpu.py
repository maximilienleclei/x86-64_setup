from utils.shell import write_file, build_path, HostName
from utils.hosts import get_host_config


def k_configure_gpu(hostname: HostName) -> None:
    """Configure GPU environment variables per host."""
    host = get_host_config(hostname)

    if host.gpu_env_vars:
        env_path = build_path("/etc/environment.d/10-gpu.conf")
        write_file(env_path, host.gpu_env_vars)
