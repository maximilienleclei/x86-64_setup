from util.shell import write_file, build_path


def k_configure_gpu(gpu_env_vars: str) -> None:
    """Configure GPU environment variables per host."""
    env_path = build_path("/etc/environment.d/10-gpu.conf")
    write_file(env_path, gpu_env_vars)
