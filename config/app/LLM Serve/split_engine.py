"""DeepSeek-V4.1-Flash split over the desktop and Legion, through the cable between them.

Strata's DeepSeek engine at the last commit that had it, plus split_engine.patch (both pinned in profiles.json,
"split"), built once on each machine: for the Radeon with ROCm, for the GeForce with CUDA. Legion is the head:
the API server, layers 20-39, the output and the drafter. The desktop is the worker: the token embeddings, the
n-gram (Engram) table and layers 0-19. For each step the head sends token ids and the worker answers with the
state after layer 19. Neither machine holds its half: the most used experts are in VRAM, the next ones in RAM,
the rest are read from the NVMe SSDs while the model runs; the machine that waits for its turn computes a share
of the other's experts (so both have every layer's files).

doc/llm-trials/SPLIT_DEEPSEEK_2026_12_15.md has the measurements.
"""
import contextlib
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from engine_setup import logged

PATCH = Path(__file__).resolve().with_name('split_engine.patch')
NVCC = Path('/opt/cuda/bin/nvcc')
ROCM = Path('/opt/rocm')
TARGETS = {'head': ('strata-dsv41', 'ds4_requant'), 'worker': ('strata-dsv41',)}
BLOCK = 16 << 20
FDS = (20, 21, 22)  # the three connections between the halves, opened outside the engines' sandboxes


def home(root):
    return Path(root) / 'split'


def models(root):
    return home(root) / 'models'


def role_of(pin, host):
    return 'worker' if host == pin['worker'] else 'head'


# The files


def files(spec, role):
    """What this machine downloads: the metadata shard and the experts' shards; the worker the n-gram table, the head the drafter."""
    common = {key: value for key, value in spec.items() if key not in ('shared', 'head', 'worker', 'stubs', 'mirror', 'draft')}
    return [common, *({**common, **part} for part in [*spec['shared'], *spec[role]])]


def write_stubs(root, spec, role, url):
    """The shards this machine never reads: llama.cpp opens every shard, so each needs its header and its size."""
    for stub in spec['stubs'][role]:
        path = models(root) / stub['file']
        if path.exists() and path.stat().st_size == stub['bytes']:
            continue  # a stub, or the whole shard
        size = stub['header_bytes']
        header = subprocess.run(['curl', '--fail', '--silent', '--show-error', '--location', '--retry', '2', '--range', f'0-{size - 1}',
                                 url({**spec, **stub})], check=True, stdout=subprocess.PIPE).stdout
        if hashlib.sha256(header).hexdigest() != stub['header_sha256']:
            raise RuntimeError(f'Checksum mismatch in the header of {stub["file"]}.')
        partial = path.with_suffix('.partial')
        with partial.open('wb') as out:
            out.write(header)
            out.truncate(stub['bytes'])
        partial.replace(path)


def shards(spec):
    """The model's own files, in order, without the n-gram table (another quant's: spec['engram'])."""
    return [spec['file'], *(part['file'] for part in spec['shared'])]


def signature(path):
    stat = Path(path).stat()
    return [stat.st_size, stat.st_mtime_ns, stat.st_ino]


def read_json(path):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None


def pack(root, spec):
    return home(root) / 'packs' / spec['model']


def lookahead(root, pin, spec, role):
    """The look-ahead of this machine's layers fitted to this quant, where there is one (README.md, "The split engine")."""
    return home(root) / 'lookahead' / spec['model'] / f'ahead.{0 if role == "worker" else pin["split_layer"]}'


def pack_receipt(root, pin, spec, role):
    names = [*shards(spec), spec['engram'], *([spec['draft']['file']] if role == 'head' else [])]
    return {'build': build_id(pin), 'experts': spec['draft']['experts'] if role == 'head' else None,
            'files': {name: signature(models(root) / name) for name in names}}


def build_pack(root, pin, spec, role, progress):
    """The engine's index of the model's files (no weights copied), but for the drafter's experts: those are made
    smaller, they draft as well and the memory goes to the model."""
    folder = pack(root, spec)
    want = pack_receipt(root, pin, spec, role)
    if read_json(folder / 'pack.json') == want:
        return
    progress('Indexing the model\'s files...')
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    log = home(root) / 'build.log'
    source = install(root, pin) / 'source'
    command = [sys.executable, str(source / 'tools/dsv41/pack_gguf.py'), '--model', str(models(root)), '--shards', *shards(spec),
               '--engram', str(models(root) / spec['engram']), '--out', str(folder)]
    if role == 'head':
        command += ['--dspark-gguf', str(models(root) / spec['draft']['file'])]
    logged(['env', 'DS4_ENGRAM_OF=1', *command], log, progress)
    if role == 'head':
        shrink_drafter(root, pin, spec, folder)
    (folder / 'pack.json').write_text(json.dumps(want) + '\n')


def shrink_drafter(root, pin, spec, folder):
    """The drafter's routed experts from MXFP4 to Q2_K, in a file of their own the index then names."""
    index = folder / 'tensors.txt'
    lines = index.read_text().splitlines()
    chosen = [i for i, line in enumerate(lines) if line.startswith('t mtp.') and '.ffn.experts.' in line]
    # t <name> <type> <file> <offset> <bytes> <rows> <columns>
    fields = {i: lines[i].split(' ') for i in chosen}
    if {field[2] for field in fields.values()} != {'MXFP4'}:
        raise RuntimeError('The drafter\'s experts are not of the expected type.')
    made = folder / 'drafter-experts.bin'
    listing = ''.join(f'{f[4]} {f[6]} {f[7]}\n' for f in fields.values())
    subprocess.run([str(install(root, pin) / 'bin/ds4_requant'), '39', '10', str(models(root) / spec['draft']['file']), str(made)],
                   input=listing.encode(), check=True, stdout=subprocess.DEVNULL)
    number = sum(line.startswith('file ') for line in lines)
    offset = 0
    for i, f in fields.items():
        size = int(f[6]) * int(f[7]) // 256 * 84
        lines[i] = ' '.join([*f[:2], 'Q2_K', str(number), str(offset), str(size), *f[6:]])
        offset += size
    if made.stat().st_size != offset:
        raise RuntimeError('The drafter\'s smaller experts are incomplete.')
    last = max(i for i, line in enumerate(lines) if line.startswith('file '))
    lines.insert(last + 1, f'file {number} {os.path.relpath(made, models(root))}')
    index.write_text('\n'.join(lines) + '\n')


# The copy of the worker's layers on its second SSD


def hash_range(path, size):
    digest = hashlib.sha256()
    with open(path, 'rb') as stream:
        while size and (data := stream.read(min(size, BLOCK))):
            digest.update(data)
            size -= len(data)
    return digest.hexdigest()


def mirror_receipt(folder, part):
    return Path(folder) / (part['file'] + '.json')


def mirror_ready(folder, part, source):
    path = Path(folder) / part['file']
    return path.is_file() and path.stat().st_size == source.stat().st_size and read_json(mirror_receipt(folder, part)) == {
        'copied': part['copied'], 'signature': signature(path), 'source': signature(source)}


def mirror_of(root, spec, disk):
    """The folder whose copies can be read in place of the model's files; None when one is missing or not checked."""
    if not disk or not spec.get('mirror'):
        return None
    ready = all(mirror_ready(disk['folder'], part, models(root) / part['file']) for part in spec['mirror'])
    return disk['folder'] if ready else None


def prepare_mirror(root, spec, disk, progress):
    """Copies the worker's layers to its second SSD, so that experts are read from both at once. Optional: skipped
    when that SSD is not there or would be left with too little room. A copy counts only once it is read back
    and compared: a partial one would give wrong experts without an error."""
    if not disk or not spec.get('mirror') or mirror_of(root, spec, disk):
        return
    folder = Path(disk['folder'])
    if not folder.parent.is_mount():
        progress(f'{folder.parent} is not mounted: experts are read from one SSD.')
        return
    folder.mkdir(exist_ok=True)
    subprocess.run(['chattr', '+C', str(folder)], check=False, stderr=subprocess.DEVNULL)  # neither copied on write nor compressed
    for part in spec['mirror']:
        source, path = models(root) / part['file'], folder / part['file']
        if mirror_ready(folder, part, source):
            continue
        mirror_receipt(folder, part).unlink(missing_ok=True)
        if path.exists():
            path.unlink()
            subprocess.run(['sync', '-f', str(folder)], check=False)  # btrfs counts the room of a deleted file later
        free = shutil.disk_usage(folder).free
        if free - part['copied'] < disk['keep_free_gib'] * 2**30:
            progress(f'{folder.parent} would keep less than {disk["keep_free_gib"]} GiB free: experts are read from one SSD.')
            return
        progress(f'Copying {part["copied"] / 2**30:.0f} GiB of experts to the second SSD...')
        try:
            with source.open('rb') as data, path.open('wb') as out:
                left = part['copied']
                while left and (block := data.read(min(left, BLOCK))):
                    out.write(block)
                    left -= len(block)
                out.truncate(source.stat().st_size)
                out.flush()
                os.fsync(out.fileno())
            drop_cache(path)
            if hash_range(path, part['copied']) != hash_range(source, part['copied']):
                raise OSError(f'{path} differs from its source')
        except OSError as error:
            path.unlink(missing_ok=True)
            progress(f'No copy on the second SSD ({error}): experts are read from one SSD.')
            return
        mirror_receipt(folder, part).write_text(json.dumps(
            {'copied': part['copied'], 'signature': signature(path), 'source': signature(source)}) + '\n')


def drop_cache(path):
    """So that the copy is checked on the disk, not in RAM."""
    with open(path, 'rb') as stream:
        os.posix_fadvise(stream.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)


# The engine


def patch_id():
    return hashlib.sha256(PATCH.read_bytes()).hexdigest()


def build_id(pin):
    return f'{pin["commit"][:12]}-{patch_id()[:12]}'


def install(root, pin):
    return home(root) / build_id(pin)


def ready(root, pin, role):
    folder = install(root, pin)
    return read_json(folder / 'built.json') == {'build': build_id(pin), 'role': role, 'python': pin['python'] if role == 'head' else None} and all(
        (folder / 'bin' / name).is_file() for name in TARGETS[role])


def build(root, pin, role, progress):
    if ready(root, pin, role):
        return
    missing = [tool for tool in ('git', 'cmake', 'ninja', 'c++') if not shutil.which(tool)]
    if missing:
        raise RuntimeError('Missing build tools: ' + ', '.join(missing) + '.')
    if role == 'head' and not NVCC.exists():
        raise RuntimeError('CUDA compiler missing. Install the cuda package on Legion.')
    if role == 'worker' and not (ROCM / 'lib/cmake/hipblas').is_dir():
        raise RuntimeError('ROCm missing. Install the hipblas and hipblaslt packages on the desktop.')
    folder = install(root, pin)
    if folder.exists():
        shutil.rmtree(folder)  # a build that did not finish
    folder.mkdir(parents=True)
    log = home(root) / 'build.log'
    log.write_text('')
    source = folder / 'source'
    progress('Fetching the split engine...')
    logged(['git', 'init', '--quiet', str(source)], log, progress)
    logged(['git', '-C', str(source), 'fetch', '--quiet', '--depth=1', pin['repository'], pin['commit']], log, progress)
    logged(['git', '-C', str(source), 'checkout', '--quiet', '--detach', pin['commit']], log, progress)
    logged(['git', '-C', str(source), 'apply', str(PATCH)], log, progress)
    options = {'worker': ['-DSTRATA_ENABLE_HIP=ON', '-DSTRATA_ENABLE_CUDA=OFF', f'-DCMAKE_HIP_ARCHITECTURES={pin["worker_gpu"]}'],
               'head': ['-DSTRATA_ENABLE_CUDA=ON', f'-DCMAKE_CUDA_ARCHITECTURES={pin["head_gpu"]}', f'-DCMAKE_CUDA_COMPILER={NVCC}']}[role]
    tools = ['env', f'PATH={ROCM}/bin:{ROCM}/llvm/bin:{os.environ.get("PATH", "/usr/bin")}', f'ROCM_PATH={ROCM}'] if role == 'worker' else []
    progress('Building the split engine (once per version, a few minutes)...')
    with tempfile.TemporaryDirectory(prefix='split-engine-') as short:  # ROCm's compiler splits a path at its spaces
        path = Path(short) / 'engine'
        path.symlink_to(folder)
        logged([*tools, 'cmake', '-S', str(path / 'source'), '-B', str(path / 'build'), '-G', 'Ninja', '-DCMAKE_BUILD_TYPE=Release',
                '-DSTRATA_BUILD_DSV41=ON', '-DSTRATA_NATIVE_EXPERTS=ON', '-DBUILD_TESTING=OFF', *options], log, progress)
        logged([*tools, 'cmake', '--build', str(path / 'build'), '--parallel', str(min(12, os.cpu_count() or 2)),
                '--target', *TARGETS[role]], log, progress)
    (folder / 'bin').mkdir()
    for name in TARGETS[role]:
        shutil.copy2(folder / 'build' / name, folder / 'bin' / name)
    shutil.rmtree(folder / 'build')
    if role == 'head':  # its API server's packages
        logged([sys.executable, '-m', 'venv', str(folder / 'venv')], log, progress)
        logged([str(folder / 'venv/bin/python'), '-m', 'pip', 'install', '--quiet', '--disable-pip-version-check', *pin['python']], log, progress)
    (folder / 'built.json').write_text(json.dumps({'build': build_id(pin), 'role': role, 'python': pin['python'] if role == 'head' else None}) + '\n')
    for other in home(root).iterdir():
        if other != folder and (other / 'built.json').is_file():
            shutil.rmtree(other)


# The processes


def check_memory(profile, role, free_vram_mib, free_ram_mib):
    """The engine fills what is free with experts, less its reserves: here, whether that is enough to be worth a start."""
    need = profile['split'][role]
    if free_vram_mib < need['least_vram_mib'] or free_ram_mib < need['least_ram_mib']:
        raise RuntimeError(
            f'Too little memory is free on {"the desktop" if role == "worker" else "Legion"}: {free_vram_mib / 1024:.1f} GiB of VRAM and '
            f'{free_ram_mib / 1024:.1f} GiB of RAM (at least {need["least_vram_mib"] / 1024:.1f} and {need["least_ram_mib"] / 1024:.1f}). '
            'Close applications, then try again.')


def engine_arguments(root, pin, profile, role):
    """Both halves' settings. The engine compares the ones that must agree when the halves meet."""
    cut, need = pin['split_layer'], profile['split'][role]
    scores = Path.home() / '.cache/split' / f'{profile["model"]}-{role}'  # what was used most, to fill the memory at the next start
    arguments = ['--pack', str(pack(root, profile)), '--layers', f'0-{cut - 1}' if role == 'worker' else f'{cut}-{pin["layers"] - 1}',
                 '--split', 'fd:' + ','.join(map(str, FDS)), '--experts', '6', '--tp', '1', '--vision', 'off',
                 '--max-context', str(profile['context']), '--prefill-chunk', str(profile['split']['prompt_chunk'][role]),
                 '--reserve-mib', str(need['reserve_vram_mib']), '--expert-profile', str(scores)]
    if role == 'worker':
        return [*arguments, '--split-peer', pin['link']['head'], '--once', '--verbose']
    return [*arguments, '--dspark', 'on', '--dspark-conf', str(profile['split']['draft_confidence']), '--eos', '1']


def engine_environment(root, pin, profile, role, disk=None):
    result = {'DS4_STORE_FLOOR_GB': str(profile['split'][role]['reserve_ram_gb'])}
    if lookahead(root, pin, profile, role).is_file():
        result['DS4_AHEAD_FIT'] = str(lookahead(root, pin, profile, role))
    folder = mirror_of(root, profile, disk) if role == 'worker' else None
    if folder:
        result.update(DS4_MIRROR=folder, DS4_MIRROR_SPEED=str(disk['speed']))
    return result


def environment(root, pin, profile, role, disk=None):
    """The unit's: engine-cache is ~/.cache in the sandbox, and persists."""
    (Path(root) / 'engine-cache/split').mkdir(parents=True, exist_ok=True)
    if role == 'worker':
        return {**engine_environment(root, pin, profile, role, disk), 'LD_LIBRARY_PATH': str(ROCM / 'lib')}
    cache = Path.home() / '.cache/split'
    return {'STRATA_PASS_FDS': ','.join(map(str, FDS)), 'STRATA_ENGINE_NICE': '0',
            # conversations set aside for another one, on the SSD: /tmp is RAM
            'STRATA_DS4_SLOT_DIR': str(cache / 'conversations'), 'STRATA_DS4_SLOT_GB': '8'}


def worker_command(root, pin, profile):
    return [str(install(root, pin) / 'bin/strata-dsv41'), *engine_arguments(root, pin, profile, 'worker')]


def server_command(root, pin, profile):
    """Strata's API server, which starts the head's engine."""
    folder, cache = install(root, pin), Path.home() / '.cache/split'
    config = {'exe': str(folder / 'bin/strata-dsv41'), 'args': engine_arguments(root, pin, profile, 'head'), 'cwd': str(folder / 'source'),
              'tokenizer': str(pack(root, profile) / 'tokenizer'), 'model_name': 'local', 'arch': 'deepseek41',
              'lib_dirs': ['/opt/cuda/lib64'], 'log': str(cache / 'engine.log'), 'env': engine_environment(root, pin, profile, 'head'), 'port': 8080}
    path = home(root) / f'run-{profile["model"]}.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(config, indent=1) + '\n')
    return [str(folder / 'venv/bin/python'), str(folder / 'source/serve/server.py'), '--engine', 'strata', '--config', str(path),
            '--host', '127.0.0.1', '--port', '8080', '--offline']


def link(pin, role):
    """Where the halves meet: the cable, three ports in a row (the steps; each machine's questions about experts)."""
    ends = pin['link']
    return {'role': role, 'host': ends['worker'], 'ports': [ends['port'] + i for i in range(len(FDS))]}


@contextlib.contextmanager
def connections(where, timeout=20):
    """The sockets between the halves, as the fixed descriptors FDS for a process started inside (pass_fds). Opened here,
    on the host: the engines' sandboxes have no network, and a relay would double the time of each question."""
    if not where:
        yield ()
        return
    opened = []
    try:
        for fd, port in zip(FDS, where['ports'], strict=True):
            if where['role'] == 'worker':
                end = socket.create_server((where['host'], port), backlog=1)
            else:
                deadline = time.monotonic() + timeout
                while True:
                    try:
                        end = socket.create_connection((where['host'], port), timeout=5)
                        break
                    except OSError:
                        if time.monotonic() > deadline:
                            raise
                        time.sleep(0.5)
                end.settimeout(None)
            os.dup2(end.fileno(), fd)
            opened.append(fd)
            end.close()
        yield FDS
    finally:
        for fd in opened:
            with contextlib.suppress(OSError):
                os.close(fd)


# The clocks. Each step wakes a GPU for a few ms at a time, too short for the governors to leave their low clocks:
# without this the model runs at 15 tok/s instead of 19, with Legion's GPU at 1,250 of its 3,090 MHz.


def clock_files(role):
    wanted = [(path, 'performance') for path in Path('/sys/devices/system/cpu').glob('cpu[0-9]*/cpufreq/energy_performance_preference')]
    if role == 'worker':
        for device in Path('/sys/class/drm').glob('card[0-9]/device'):
            with contextlib.suppress(OSError, ValueError):
                if int((device / 'mem_info_vram_total').read_text()) > 8 << 30:
                    wanted.append((device / 'power_dpm_force_performance_level', 'high'))
    return wanted


def sudo(command, **options):
    return subprocess.run(['sudo', '-n', *command], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20, **options)


def write_root(path, value):
    sudo(['tee', str(path)], input=value.encode())


NVIDIA_CLOCKS = (['-pm', '1'], ['-lgc', '2300,3090'], ['-lmc', '14001,14001'])  # within the card's own range
NVIDIA_DEFAULTS = (['-rgc'], ['-rmc'], ['-pm', '0'])


def raise_clocks(root, role, state):
    """Holds the clocks up while the model is loaded; state keeps what to put back. Never blocks a start."""
    lower_clocks(state)
    try:
        previous = {str(path): path.read_text().strip() for path, _ in clock_files(role)}
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text(json.dumps({'files': previous, 'nvidia': role == 'head'}) + '\n')
        for path, value in clock_files(role):
            write_root(path, value)
        if role == 'head':
            for arguments in NVIDIA_CLOCKS:
                sudo(['nvidia-smi', *arguments])
    except (OSError, subprocess.SubprocessError) as error:
        print(f'Clocks unchanged ({error}): the model will be slower.', flush=True)


def lower_clocks(state):
    """Puts back the clocks raise_clocks replaced."""
    saved = read_json(state)
    if saved is None:
        return
    for path, value in saved['files'].items():
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            write_root(path, value)
    for arguments in NVIDIA_DEFAULTS if saved['nvidia'] else ():
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            sudo(['nvidia-smi', *arguments])
    state.unlink(missing_ok=True)
