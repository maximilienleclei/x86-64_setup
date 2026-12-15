"""DeepSeek-V4.1-Flash split over the desktop and Legion, through the cable between them.

llama.cpp at a pinned commit plus split_engine.patch (pinned in profiles.json, "split"), built once on each
machine. Legion is the head: its server, layers 20-39, the output and the drafter. The desktop is the worker:
the token embeddings, the n-gram (Engram) table and layers 0-19. For each step the head sends token ids and
the worker answers with the state after layer 19. Neither machine holds its half: the most used experts are
in VRAM, the next ones in RAM, the rest are read from the NVMe SSDs while the model runs.

Each machine keeps only the files it reads; of the others, a stub with the file's header and a hole.
doc/llm-trials/SPLIT_DEEPSEEK_2026_12_15.md has the measurements.
"""
import contextlib
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

from engine_setup import logged

PATCH = Path(__file__).resolve().with_name('split_engine.patch')
NVCC = Path('/opt/cuda/bin/nvcc')
TARGETS = {'head': ('llama-server', 'llama-quantize'), 'worker': ('llama-stage-worker',)}
BLOCK = 16 << 20


def home(root):
    return Path(root) / 'split'


def models(root):
    return home(root) / 'models'


def role_of(pin, host):
    return 'worker' if host == pin['worker'] else 'head'


# The files


def files(spec, role):
    """What this machine downloads: the metadata shard, the shards with its layers, the head's drafter."""
    common = {key: value for key, value in spec.items() if key not in ('head', 'worker', 'stubs', 'mirror', 'draft')}
    parts = [common, *({**common, **part} for part in spec[role])]
    if role == 'head':
        parts.append({**common, **{key: spec['draft'][key] for key in ('file', 'bytes', 'sha256', 'remote_dir')}})
    return parts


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


def draft_path(root, spec):
    return models(root) / spec['draft']['built']


def signature(path):
    stat = Path(path).stat()
    return [stat.st_size, stat.st_mtime_ns, stat.st_ino]


def read_json(path):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None


def build_draft(root, pin, spec, progress):
    """DeepSeek's drafter with smaller experts: it accepts as many drafts, and the memory goes to the model."""
    out, draft = draft_path(root, spec), spec['draft']
    receipt = out.with_suffix('.json')
    want = {'source': draft['sha256'], 'experts': draft['experts']}
    if out.is_file() and read_json(receipt) == {**want, 'signature': signature(out)}:
        return
    progress('Preparing the drafter...')
    partial = out.with_suffix('.partial')
    log = home(root) / 'build.log'
    logged([str(install(root, pin) / 'bin/llama-quantize'), '--allow-requantize', '--tensor-type', f'ffn_.*_exps={draft["experts"]}',
            str(models(root) / draft['file']), str(partial), 'Q8_0', str(min(16, os.cpu_count() or 4))], log, progress)
    partial.replace(out)
    receipt.write_text(json.dumps({**want, 'signature': signature(out)}) + '\n')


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
    return read_json(folder / 'built.json') == {'build': build_id(pin), 'role': role} and all(
        (folder / 'bin' / name).is_file() for name in TARGETS[role])


def build(root, pin, role, progress):
    if ready(root, pin, role):
        return
    missing = [tool for tool in ('git', 'cmake', 'ninja', 'c++') if not shutil.which(tool)]
    if missing:
        raise RuntimeError('Missing build tools: ' + ', '.join(missing) + '.')
    if role == 'head' and not NVCC.exists():
        raise RuntimeError('CUDA compiler missing. Install the cuda package on Legion.')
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
    options = {'worker': ['-DGGML_VULKAN=ON'],
               # 120a: Blackwell's own instructions, FP4 among them
               'head': ['-DGGML_CUDA=ON', '-DCMAKE_CUDA_ARCHITECTURES=120a-real', f'-DCMAKE_CUDA_COMPILER={NVCC}']}[role]
    progress('Building the split engine (once per version, about 10 minutes)...')
    logged(['cmake', '-S', str(source), '-B', str(folder / 'build'), '-G', 'Ninja', '-DCMAKE_BUILD_TYPE=Release',
            '-DBUILD_SHARED_LIBS=OFF', '-DLLAMA_BUILD_TESTS=OFF', '-DLLAMA_BUILD_EXAMPLES=OFF', '-DLLAMA_BUILD_UI=OFF',
            '-DLLAMA_USE_PREBUILT_UI=OFF', *options], log, progress)
    logged(['cmake', '--build', str(folder / 'build'), '--parallel', str(min(12, os.cpu_count() or 2)),
            '--target', *TARGETS[role]], log, progress)
    (folder / 'bin').mkdir()
    for name in TARGETS[role]:
        shutil.copy2(folder / 'build/bin' / name, folder / 'bin' / name)
    shutil.rmtree(folder / 'build')
    (folder / 'built.json').write_text(json.dumps({'build': build_id(pin), 'role': role}) + '\n')
    for other in home(root).iterdir():
        if other != folder and (other / 'built.json').is_file():
            shutil.rmtree(other)


# The processes


def link_socket(root):
    """The two halves talk through this socket; on the host, socat carries it over the cable (the engines'
    sandboxes have no network)."""
    return Path(root) / 'run/stage.sock'


def sizes(profile, role, free_vram_mib, free_ram_mib):
    """What the experts may take: what is free, less what the rest of the engine needs (measured) and the reserve."""
    need = profile['split'][role]
    vram = int(free_vram_mib - need['vram_mib'] - need['reserve_vram_mib'])
    ram = int(min(need['most_ram_mib'], free_ram_mib - need['ram_mib'] - need['reserve_ram_mib']))
    if vram < need['least_vram_mib'] or ram < need['least_ram_mib']:
        raise RuntimeError(
            f'Too little memory is free for the experts on the {"desktop" if role == "worker" else "Legion"}: '
            f'{max(vram, 0) / 1024:.1f} GiB of VRAM and {max(ram, 0) / 1024:.1f} GiB of RAM (at least '
            f'{need["least_vram_mib"] / 1024:.1f} and {need["least_ram_mib"] / 1024:.1f}). Close applications, then try again.')
    return vram, ram


def environment(root, pin, profile, role, free_vram_mib, free_ram_mib, disk=None):
    vram, ram = sizes(profile, role, free_vram_mib, free_ram_mib)
    # The routing of earlier runs, to fill the memory at the start. engine-cache is ~/.cache in the sandbox, and persists.
    (Path(root) / 'engine-cache/split').mkdir(parents=True, exist_ok=True)
    scores = Path.home() / '.cache/split' / f'{profile["model"]}-{role}.bin'
    result = {
        'LLAMA_ARG_MOE_CACHE_MIB': str(vram),
        'LLAMA_MOE_RAM_MIB': str(ram),
        'LLAMA_MOE_PREDICT': '2',
        'LLAMA_MOE_PROFILE': str(scores),
        'LLAMA_MOE_STATS': '2000',
        'LLAMA_STAGE': f'0:{pin["split_layer"]}' if role == 'worker' else f'{pin["split_layer"]}:{pin["layers"]}',
    }
    if role == 'worker':
        result.update(LLAMA_STAGE_BIND=f'unix:{link_socket(root)}', LLAMA_STAGE_ONCE='1',
                      LLAMA_MOE_PINNED_MIB=str(profile['split'][role]['pinned_mib']))
        folder = mirror_of(root, profile, disk)
        if folder:
            result.update(LLAMA_MOE_MIRROR=folder, LLAMA_MOE_DISK_SPEEDS=','.join(map(str, disk['speeds'])))
    else:
        draft = profile['split']['draft']
        result.update(LLAMA_STAGE_PEER=f'unix:{link_socket(root)}', LLAMA_MOE_DFT_CACHE_MIB=str(draft['vram_mib']),
                      LLAMA_MOE_DFT_RAM_MIB=str(draft['ram_mib']), LLAMA_MOE_DFT_PROFILE=str(scores.with_name('draft.bin')))
    return result


def worker_command(root, pin, profile):
    return [str(install(root, pin) / 'bin/llama-stage-worker'), '--model', str(models(root) / profile['file']),
            '--n-gpu-layers', '99', '--cpu-moe', '--fit', 'off', '--threads', '8', '-lv', '4']


def server_command(root, pin, profile):
    split = profile['split']
    return [str(install(root, pin) / 'bin/llama-server'), '--model', str(models(root) / profile['file']), '--alias', 'local',
            '--n-gpu-layers', '99', '--cpu-moe', '--fit', 'off', '--flash-attn', 'on', '--no-warmup', '--threads', '12',
            '--ctx-size', str(profile['context']), '--parallel', '1', '--batch-size', '4096', '--ubatch-size', str(split['microbatch']),
            '--model-draft', str(draft_path(root, profile)), '--spec-type', 'draft-dspark',
            '--spec-draft-n-max', str(split['draft']['tokens']), '--spec-draft-p-min', str(split['draft']['p_min']),
            '--spec-draft-ngl', '99', '--spec-draft-cpu-moe', '--spec-draft-n-ubatch', '8',
            # DeepSeek's sampling, for requests that do not set their own
            '--temp', '1.0', '--top-p', '1.0', '--top-k', '0', '--min-p', '0.0',
            '--host', '127.0.0.1', '--port', '8080', '--ctx-checkpoints', '8', '--cache-ram', '0', '-lv', '4']


def link(root, pin, role):
    """socat's two ends on the host: the engine's socket and the cable. Only the other machine is let in."""
    ends = pin['link']
    if role == 'worker':
        return [f'TCP4-LISTEN:{ends["port"]},bind={ends["worker"]},range={ends["head"]}/32,reuseaddr,fork,nodelay,keepalive',
                f'UNIX-CONNECT:{link_socket(root)}']
    return [f'UNIX-LISTEN:{link_socket(root)},unlink-early,fork', f'TCP4:{ends["worker"]}:{ends["port"]},nodelay,keepalive']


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
