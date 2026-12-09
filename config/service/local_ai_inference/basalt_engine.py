"""Basalt (https://github.com/jesdga95/basalt) for Qwen4-35B-A3B on Legion (NVIDIA Blackwell only).

Pinned in profiles.json ("basalt"): the commit, built here with the cuda package (CUDA 13, sm_120) for
the one model architecture Legion runs, and its server's Python packages, which that commit's
requirements.txt pins. Each commit is built in its own folder, which is its install root (bin/, serve/,
data/ and .venv/, as Basalt's release archives lay them out); a receipt written last marks it complete.
The model is Basalt's own file (.basalt), not a GGUF.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path

ARCHITECTURE = 'qwen4exp'   # Basalt's id for Qwen4-35B-A3B (and Flash-Next): the only one built
NVCC = Path('/opt/cuda/bin/nvcc')


def home(root):
    return Path(root) / 'basalt'


def models(root):
    return home(root) / 'models'


def install(root, pin):
    return home(root) / pin['commit']


def receipt(folder):
    return folder / 'built.json'


def wanted(pin):
    return {'commit': pin['commit'], 'architecture': ARCHITECTURE}


def ready(root, pin):
    folder = install(root, pin)
    try:
        return (json.loads(receipt(folder).read_text()) == wanted(pin) and (folder / 'bin' / 'basalt').is_file()
                and (folder / '.venv' / 'bin' / 'python').exists())
    except (OSError, ValueError):
        return False


def follow_percent(log, progress, done):
    """Report make's [ NN%] lines from the build log, once per percent, until done."""
    shown = -1
    with open(log, errors='replace') as stream:
        while True:
            finished = done.is_set()
            for line in stream.readlines():
                match = re.match(r'\[\s*(\d+)%\]', line)
                if match and int(match[1]) != shown:
                    shown = int(match[1])
                    progress(f'Building the Basalt engine: {shown} %')
            if finished:
                return
            done.wait(2)


def run(command, log, progress=None, cwd=None):
    """Run a build command into the log; a failure reports the log's last lines."""
    done = threading.Event()
    follower = threading.Thread(target=follow_percent, args=(log, progress, done), daemon=True) if progress else None
    if follower:
        follower.start()
    try:
        with open(log, 'a') as out:
            subprocess.run(command, cwd=cwd, check=True, stdout=out, stderr=subprocess.STDOUT)
    except subprocess.CalledProcessError as error:
        tail = '\n'.join(Path(log).read_text(errors='replace').splitlines()[-15:])
        raise RuntimeError(f'Basalt build failed (full log: {log}):\n{tail}') from error
    finally:
        done.set()
        if follower:
            follower.join()


def build(root, pin, progress, jobs=None):
    """Build the pinned commit (once): its engine for Legion's GPU, then its server's venv."""
    if ready(root, pin):
        return
    if not NVCC.exists():
        raise RuntimeError('CUDA compiler missing. Install the cuda package on Legion.')
    missing = [tool for tool in ('git', 'cmake', 'c++') if not shutil.which(tool)]
    if missing:
        raise RuntimeError('Missing build tools: ' + ', '.join(missing) + '.')
    folder = install(root, pin)
    if folder.exists():
        shutil.rmtree(folder)   # an earlier build of this commit that did not finish
    folder.mkdir(parents=True)
    log = home(root) / 'build.log'
    log.write_text('')
    progress(f'Building the Basalt engine {pin["commit"][:7]} (once per pinned commit; about 15 minutes)...')
    run(['git', 'init', '--quiet', str(folder)], log)
    run(['git', '-C', str(folder), 'fetch', '--quiet', '--depth=1', pin['repository'], pin['commit']], log)
    run(['git', '-C', str(folder), 'checkout', '--quiet', '--detach', 'FETCH_HEAD'], log)
    head = subprocess.run(['git', '-C', str(folder), 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()
    if head != pin['commit']:
        raise RuntimeError(f'Fetched Basalt commit {head} is not the pinned {pin["commit"]}.')
    # Nothing else runs then (llm.py stops the model first): CUDA compiles take about 2 GiB each.
    jobs = jobs or min(8, os.cpu_count() or 2)
    run(['cmake', '-S', str(folder), '-B', str(folder / 'build'), '-DCMAKE_BUILD_TYPE=Release',
         f'-DBASALT_MODELS={ARCHITECTURE}', f'-DCMAKE_CUDA_COMPILER={NVCC}'], log)
    run(['cmake', '--build', str(folder / 'build'), '--parallel', str(jobs)], log, progress)
    if not (folder / 'bin' / 'basalt').is_file():
        raise RuntimeError(f'The Basalt build did not produce {folder / "bin" / "basalt"}.')
    progress('Installing the Basalt server\'s Python packages...')
    run([sys.executable, '-m', 'venv', str(folder / '.venv')], log)
    run([str(folder / '.venv' / 'bin' / 'python'), '-m', 'pip', 'install', '--quiet', '--disable-pip-version-check',
         '-r', str(folder / 'requirements.txt')], log)
    receipt(folder).write_text(json.dumps(wanted(pin), indent=2) + '\n')
    remove_unpinned(root, pin)


def remove_unpinned(root, pin):
    """Builds of other commits take disk only (the model is stopped while one is built): drop them."""
    for other in home(root).glob('*'):
        if other.is_dir() and re.fullmatch(r'[0-9a-f]{40}', other.name) and other.name != pin['commit']:
            shutil.rmtree(other)


def run_config(root, profile):
    """Basalt's config for the preset: its context, cache, RAM reserve and the context cache kept in VRAM."""
    entry = {'model': str(models(root) / profile['file']), 'alias': 'local', 'gpu': '0',
             'max-context': profile['context'], 'kv': profile.get('kv', 'int8'), 'max-running': 1, 'vision': 'off'}
    if 'kv_resident' in profile:
        # Only the newest N tokens of the context cache in VRAM, the rest in page-locked RAM: on Legion's
        # 12 GB card a cache held whole in VRAM refused prompts past about 72K tokens.
        entry['kv-resident'] = profile['kv_resident']
    config = {'version': 2, 'models': [entry],
              # The RAM Basalt leaves free: it sizes its RAM copy of the experts to keep it.
              'engine': {'ram-reserve-mib': profile['engine_ram_reserve_mib']},
              'server': {'host': '127.0.0.1', 'port': 8080}}
    if 'resident_budget_gib' in profile:
        # A cap just under the experts the GPU does not hold: when they all fit, Basalt lends their room to prompts and
        # leaves none for the adaptive swaps, its GPU expert cache stops adapting and Legion ran at 141 tok/s, not 236.
        config['engine']['resident-budget-gib'] = profile['resident_budget_gib']
    path = home(root) / f'run-{profile["context"]}.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(config, indent=1) + '\n')
    return path


def server_command(root, pin, profile):
    return [str(install(root, pin) / 'bin' / 'basalt'), 'serve', '--config', str(run_config(root, profile))]
