"""Strata (https://github.com/Niko1221/Strata) for Qwen4-35B-A3B on the desktop and Legion.

Everything is pinned in profiles.json ("strata"): the source checkout (its server and the scripts that
derive Strata's files from the Unsloth GGUF), the Python packages of its server, and the prebuilt engine
for each GPU make, checked by the SHA-256 of its signed component file.  Strata's own setup runs once per
pin set to prepare the files; where it installs a newer engine, the pinned one is downloaded; its server then runs offline.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

FAMILY = 'qwen4-35b-a3b'
SETUP_CONFIG = 'strata-qwen4-35b-a3b-ud-q4_k_xl.json'   # the run config Strata's setup writes for UD-Q4_K_XL


def home(root):
    return Path(root) / 'strata'


def source(root):
    return home(root) / 'src'


def gguf_dir(root):
    """The Unsloth GGUF files. What Strata derives from them is in data/."""
    return home(root) / 'gguf'


def components(root):
    return home(root) / 'components'


def environment(root):
    """Strata keeps its engines in the persisted components folder (the default, ~/.local/share, is rebuilt at boot)."""
    return {'STRATA_COMPONENTS_DIR': str(components(root))}


def engine_pin(pin, backend):
    if backend not in pin['engines']:
        raise ValueError(f'No pinned Strata engine for {backend}.')
    return pin['engines'][backend]


def engine_folder(root, pin, backend):
    return components(root) / 'shapes' / 'q4_lite' / 'engine' / engine_pin(pin, backend)['component']


def engine_ready(root, pin, backend):
    """The installed engine is the pinned one: its signed component file has the pinned SHA-256."""
    record = engine_folder(root, pin, backend) / 'engine-component.json'
    if not record.is_file():
        return False
    return hashlib.sha256(record.read_bytes()).hexdigest() == engine_pin(pin, backend)['sha256']


def install_engine(root, pin, backend):
    """The pinned engine from its own release: Strata's setup only knows the newest one."""
    engine, folder = engine_pin(pin, backend), engine_folder(root, pin, backend)
    folder.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=components(root)) as scratch:
        archive, unpacked = Path(scratch) / 'engine.tar.gz', Path(scratch) / 'engine'
        run(['curl', '--fail', '--location', '--silent', '--show-error', '--output', str(archive), engine['url']])
        with archive.open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != engine['archive_sha256']:
                raise RuntimeError(f'{engine["url"]} is not the pinned file; nothing was started.')
        with tarfile.open(archive) as tar:
            tar.extractall(unpacked, filter='data')
        if folder.is_dir():
            shutil.rmtree(folder)
        unpacked.rename(folder)
    if not engine_ready(root, pin, backend):
        raise RuntimeError(f'{engine["url"]} does not hold the pinned engine; nothing was started.')


def receipt(root):
    return home(root) / 'prepared.json'


def wanted(pin, backend, model):
    engine = {key: engine_pin(pin, backend)[key] for key in ('component', 'sha256')}  # not where it was downloaded from
    return {'commit': pin['commit'], 'backend': backend, 'engine': engine,
            'python': pin['python'], 'model': model['sha256']}


def prepared(root, pin, backend, model):
    try:
        return (json.loads(receipt(root).read_text()) == wanted(pin, backend, model)
                and engine_ready(root, pin, backend) and (source(root) / 'terminal' / SETUP_CONFIG).is_file())
    except (OSError, ValueError):
        return False


def run(command, cwd=None, env=None):
    subprocess.run(command, cwd=cwd, env=env, check=True, stdout=sys.stderr, stderr=sys.stderr)


def checkout(root, pin):
    src = source(root)
    if not (src / '.git').is_dir():
        src.parent.mkdir(parents=True, exist_ok=True)
        run(['git', 'clone', '--quiet', pin['repository'], str(src)])
    head = subprocess.run(['git', '-C', str(src), 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()
    if head != pin['commit']:
        run(['git', '-C', str(src), 'fetch', '--quiet', 'origin', pin['commit']])
        run(['git', '-C', str(src), 'checkout', '--quiet', '--force', '--detach', pin['commit']])
    run(['git', '-C', str(src), 'clean', '--quiet', '-fdx', '-e', 'terminal/.venv', '-e', 'terminal/' + SETUP_CONFIG])


def python_environment(root, pin):
    """The server's packages at the pinned versions, in place before Strata's setup looks for them."""
    venv = source(root) / 'terminal' / '.venv'
    if not (venv / 'bin' / 'python').exists():
        run([sys.executable, '-m', 'venv', str(venv)])
    run([str(venv / 'bin' / 'python'), '-m', 'pip', 'install', '--quiet', '--disable-pip-version-check', *pin['python']])
    return venv / 'bin' / 'python'


def prepare(root, pin, backend, model, context, progress):
    """Prepare Strata for the model (the GGUF files already verified in gguf_dir): runs once per pin set."""
    if prepared(root, pin, backend, model):
        return
    progress('Preparing Strata: its pinned source, server packages, engine and the files it derives from the model (once; about 15 minutes)...')
    checkout(root, pin)
    python_environment(root, pin)
    components(root).mkdir(parents=True, exist_ok=True)
    env = {**os.environ, **environment(root)}
    run(['./setup.sh', '--setup', '--family', FAMILY, '--model', 'UD-Q4_K_XL',
         '--gguf-dir', str(gguf_dir(root)), '--data-dir', str(home(root) / 'data'), '--context', str(context),
         '--expert-skip', 'off', '--mtp', 'on', '--backend', backend, '--yes', '--no-start'],
        cwd=source(root), env=env)
    if not engine_ready(root, pin, backend):  # its setup installs the newest release's
        progress('Downloading the pinned Strata engine...')
        install_engine(root, pin, backend)
    remove_superseded(root)
    receipt(root).write_text(json.dumps(wanted(pin, backend, model), indent=2) + '\n')


DERIVED = ('trunk40.gguf', 'expert-profile-40x256.bin', 'mtp-rt')  # what Strata made beside the GGUF files until 0.2.26 (23 GiB)


def remove_superseded(root):
    """The files an earlier Strata derived, where the run config of this one names others (it keeps them under data/)."""
    config = (source(root) / 'terminal' / SETUP_CONFIG).read_text()
    for name in DERIVED:
        path = gguf_dir(root) / name
        if str(path) in config or not path.exists():
            continue
        shutil.rmtree(path) if path.is_dir() else path.unlink()


def with_flag(args, flag, value):
    """args with flag set to value: replaced where it is, else appended."""
    args = list(args)
    if flag in args:
        args[args.index(flag) + 1] = str(value)
    else:
        args += [flag, str(value)]
    return args


def run_config(root, profile):
    """Strata's run config for the preset: the one its setup wrote, with the preset's context, cache and VRAM reserve."""
    config = json.loads((source(root) / 'terminal' / SETUP_CONFIG).read_text())
    for key in ('args', 'user_args'):
        args = config.get(key, [])
        if key == 'args':
            args = with_flag(args, '--max-context', profile['context'])
            args = with_flag(args, '--kv', profile.get('kv', 'int8'))
            if 'kv_resident' in profile:  # the newest tokens whose cache stays in VRAM
                args = with_flag(args, '--kv-resident', profile['kv_resident'])
        # What Strata leaves free when it sizes its expert cache; it allocates more as it runs (most on AMD),
        # so this is above the free VRAM llm.py requires once the model is up (reserve_vram_mib).
        args = with_flag(args, '--vram-reserve-mib', profile['engine_vram_reserve_mib'])
        config[key] = args
    config['port'] = 8080
    if 'draft_tokens' in profile:  # the draft layer's, at most, a step
        config['qwen4_mtp_spec'] = profile['draft_tokens']
    config['env'] = {**config.get('env', {}), **profile.get('engine_environment', {})}
    path = home(root) / f'run-{profile["context"]}.json'
    path.write_text(json.dumps(config, indent=1) + '\n')
    return path


def server_command(root, profile):
    terminal = source(root) / 'terminal'
    return [str(terminal / '.venv' / 'bin' / 'python'), str(terminal / 'serve' / 'server.py'),
            '--engine', 'strata', '--config', str(run_config(root, profile)),
            '--host', '127.0.0.1', '--port', '8080', '--offline']


def remove_unpinned(root, pin, backend):
    """Engines Strata's setup may have installed besides the pinned one (other versions) take disk only: drop them."""
    folder = engine_folder(root, pin, backend).parent
    for other in folder.glob('*') if folder.is_dir() else []:
        if other.name != engine_pin(pin, backend)['component'] and other.is_dir():
            shutil.rmtree(other)
