# Keep Python bytecode, conventional caches, and temporary files outside the
# Proton Drive tree for login shells and desktop-launched processes.
export PYTHONPYCACHEPREFIX=/home/max/.cache/python
export XDG_CACHE_HOME=/home/max/.cache
export TMPDIR=/tmp
unset PYTHONDONTWRITEBYTECODE

if [ -n "${BASH_VERSION:-}" ] && [ -f /home/max/.bashrc ]; then
    . /home/max/.bashrc
fi
