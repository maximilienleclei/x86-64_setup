#!/usr/bin/env python3
"""Local model presets: Qwen4 on Strata (the desktop) and Basalt (Legion), llama.cpp on the Deck and the MacBook,
and DeepSeek-V4.1-Flash on the desktop and Legion together (Legion's presets: split_engine.py).

Each machine serves its model on http://127.0.0.1:8080/ (Pi's /model switches presets). Each also offers
the presets of the machines it may use (its "peers": the desktop and Legion each other, the Deck and the
MacBook both): started there over SSH and reached through a tunnel on that machine's port (Legion's model
on 8081, the desktop's on 8082). A model runs while someone holds a lease on it: its own machine's Pi
sessions ("self"), or another machine's."""
import argparse
import base64
import contextlib
import errno
import fcntl
import glob
import hashlib
import json
import math
import os
import re
from pathlib import Path
import shlex
import shutil
import signal
import socket
import stat
import statistics
import subprocess
import sys
import threading
import time
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parent))
import basalt_engine  # noqa: E402
import split_engine  # noqa: E402
import strata_engine  # noqa: E402

ROOT = Path(os.environ.get('LLM_HOME', '/home/max/app/LLM Serve'))
ENGINE = Path(os.environ.get('LLM_ENGINE_HOME', '/home/max/app/LLM Serve/llama.cpp'))
MANIFEST = json.loads(Path(__file__).resolve().with_name('profiles.json').read_text())
# A preset is called <model>,<quantization>,<context>: the first two as the model's file spells them
MODEL_NAMES = {
    'desktop': {'QWEN4_Q4_K_XL': 'Qwen4-35B-A3B,UD-Q4_K_XL'},
    'legion': {'QWEN4_NVFP4_BASALT': 'Qwen4-35B-A3B,NVFP4.basalt', 'DSV41_Q2_K_XL': 'DeepSeek-V4.1-Flash-1214,UD-Q2_K_XL',
               'DSV41_IQ2_XXS': 'DeepSeek-V4.1-Flash-1214,UD-IQ2_XXS'},
    'deck': {'QWEN35_9B_MTP': 'Qwen3.5-9B,Q4_K_M'},
    'macbook': {'QWEN35_4B': 'Qwen3.5-4B,Q4_K_M'},
}
UNIT = 'x86-64-setup-llm-server.service'
WORKER_UNIT = 'x86-64-setup-llm-worker.service'  # the desktop's half of Legion's split model
SELF = Path(__file__).resolve()
# The controller the other machine runs (its installed copy, as Pi uses it).
PEER_SCRIPT = os.environ.get('LLM_PEER_SCRIPT', '/usr/local/lib/x86-64-setup-llm/llm.py')
TUNING_SETTINGS = {'llama': {'mtp_depth', 'mtp_p_min', 'threads', 'threads_batch', 'draft_cache', 'ngram',
                             'microbatch', 'batch', 'cache_k', 'cache_v'},
                   'strata': {'reserve_vram_mib', 'reserve_ram_mib', 'kv', 'kv_resident', 'engine_vram_reserve_mib', 'draft_tokens',
                              'engine_environment'},
                   'basalt': {'reserve_vram_mib', 'reserve_ram_mib', 'kv', 'kv_resident', 'engine_ram_reserve_mib',
                              'make_room', 'resident_budget_gib'},
                   'split': {'reserve_vram_mib', 'reserve_ram_mib', 'split'}}


def local_host():
    host = socket.gethostname().split('.')[0]
    if host not in MANIFEST['hosts']:
        raise RuntimeError(f'Unknown host {host!r}; expected one of {", ".join(MANIFEST["hosts"])}.')
    return host


def engine_of(host):
    return MANIFEST['hosts'][host]['engine']


def engine_for(host, model):
    """The machine's engine, unless the model runs on one of its own."""
    return MANIFEST['models'][model].get('engine', engine_of(host))


def context_label(size):
    return f'{size / 1024:g}K'


def named_presets(mode):
    return {f'{MODEL_NAMES[mode][key]},{context_label(size).lower()}': (key, size)
            for key, sizes in MANIFEST['profiles'][mode]['context_presets'].items() for size in sizes}


def named_preset_choice(mode, name):
    if not isinstance(name, str):
        return None
    name = name.lower()
    for label, choice in named_presets(mode).items():
        if name in (label.lower(), label[:-1].lower()):
            return choice
    return None


def preset_label(profile):
    if 'name' in profile:  # a peer's preset, as the peer lists it
        return profile['name']
    return f'{MODEL_NAMES[profile["mode"]][profile["model"]]},{context_label(profile["context"]).lower()}'


def cache_label(profile):
    """The context cache type: Strata's or Basalt's kv, or llama.cpp's K and V types (shown apart when they differ)."""
    if profile['engine'] in ('strata', 'basalt'):
        return profile.get('kv', 'int8').upper()
    if profile['engine'] == 'split':
        return 'FP4'  # as DeepSeek packs it: FP4 beyond the last 128 tokens, FP8 for those
    default = MANIFEST['settings']['cache']
    k, v = (profile.get('cache_k', default), profile.get('cache_v', default))
    return (k if k == v else f'K {k} / V {v}').upper().replace('_0', '')


def mtp_label(profile):
    """The drafter: Strata's MTP, Basalt's DFlash 2 (its default on one card), or llama.cpp's MTP at its depth."""
    if profile['engine'] == 'basalt':
        return 'DFlash2'
    if profile['engine'] == 'split':
        return 'DSpark'
    return 'MTP' if profile['engine'] == 'strata' else f'MTP{profile.get("mtp_depth", MANIFEST["settings"]["mtp_depth"])}'


def peers_of(host):
    """The machines whose models this one may use (served there)."""
    return MANIFEST['hosts'][host].get('peers', [])


def offered_modes(host):
    """The machines whose presets this one offers: its own, then its peers'."""
    return [host] + peers_of(host)


def online_machines():
    """The machines Tailscale sees online now; None when it cannot tell (then nothing is hidden)."""
    try:
        status = json.loads(subprocess.run(['tailscale', 'status', '--json'], capture_output=True, text=True,
                                           timeout=3, check=True).stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return {peer.get('HostName') for peer in (status.get('Peer') or {}).values() if peer.get('Online')}


PEER_LIST_AGE = 60  # seconds a peer's list is reused (the gateway asks at every request)


def peer_list_file(peer):
    return ROOT / f'peer-{peer}-presets.json'


def ask_peer(peer):
    """The peer's presets, as its own installed controller lists them; None when it cannot be asked."""
    try:
        result = subprocess.run(ssh_command(peer, 'profiles', '--json', '--own'), capture_output=True, text=True, timeout=20)
        rows = json.loads(result.stdout) if result.returncode == 0 else None
    except (OSError, subprocess.SubprocessError, ValueError, TypeError):
        return None
    valid = isinstance(rows, list) and all(
        isinstance(row, dict) and isinstance(row.get('name'), str) and row.get('mode') == peer
        and type(row.get('context')) is int for row in rows)
    return rows if valid else None


def peer_rows(peer, host):
    """The peer's presets as it offers them now: its image may be newer (or older) than this one's, so its
    own list counts. This machine's copy of its presets when it cannot be asked. Reused for PEER_LIST_AGE."""
    path = peer_list_file(peer)
    rows = None
    with contextlib.suppress(OSError, ValueError):
        if time.time() - path.stat().st_mtime < PEER_LIST_AGE:
            rows = json.loads(path.read_text())
    if rows is None:
        # A failed answer is kept as long, so an unreachable peer costs one SSH timeout a minute, not one a request.
        rows = ask_peer(peer) or rows_for(peer)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f'.{path.name}.{os.getpid()}')
        temporary.write_text(json.dumps(rows) + '\n')
        temporary.replace(path)
    return [{**row, 'port': port_of(peer, host)} for row in rows]


def port_of(mode, host):
    """Where host reaches mode's model: its own on 8080, a peer's through that peer's tunnel port."""
    return 8080 if mode == host else MANIFEST['hosts'][mode]['remote_port']


def peer_unit(peer):
    return f'x86-64-setup-llm-peer-{peer}.service'


def peer_file(peer):
    return ROOT / f'peer-{peer}.json'


def start_profile(preset):
    """A preset of this machine (resolved here), or of a peer (as the peer lists it; the peer resolves it)."""
    host = local_host()
    if named_preset_choice(host, preset):
        return resolve_profile(host, preset)
    if isinstance(preset, str):
        for peer in peers_of(host):
            for row in peer_rows(peer, host):
                if preset.lower() in (row['name'].lower(), row['name'][:-1].lower()):
                    return {'mode': peer, 'name': row['name'], 'context': row['context'], 'engine': row.get('engine')}
    example = next(iter(named_presets(host)))
    raise argparse.ArgumentTypeError(f'Unknown preset on this machine. Run llm.py profiles for choices; e.g. {example}.')


def measured_speed_summary(validation):
    """The speed shown for a preset: the mean decode speed of its first code answer and first edit
    answer, as a user sees them (the suite's repeated answers, copied by drafting, are left out)."""
    rates = (validation or {}).get('coding_tps', [])[:2]
    if not rates or not all(type(x) in (int, float) and math.isfinite(x) and x > 0 for x in rates):
        return -math.inf, 'unmeasured'
    speed = statistics.mean(rates)
    return speed, f'{speed:.1f} tok/s'


def resolve_profile(mode, name):
    """The preset's settings: its model, context, engine and tuning."""
    if mode not in MANIFEST['profiles']:
        raise ValueError(f'Unknown machine: {mode}; choose {", ".join(MANIFEST["profiles"])}')
    selected = named_preset_choice(mode, name)
    if not selected:
        raise ValueError(f'{mode} presets: {", ".join(named_presets(mode))}')
    model, context = selected
    spec = MANIFEST['profiles'][mode]
    engine = engine_for(mode, model)
    profile = {'mode': mode, 'model': model, 'context': context, 'engine': engine,
               'backend': MANIFEST['hosts'][mode]['backend'],
               'reserve_vram_mib': spec.get('reserve_vram_mib', MANIFEST['settings']['reserve_mib']),
               'reserve_ram_mib': spec.get('reserve_ram_mib', MANIFEST['settings']['reserve_ram_mib']),
               **MANIFEST['models'][model]}
    settings = spec.get('context_tuning', {}).get(model, {}).get(str(context), {}).get('settings', {})
    unknown = set(settings) - TUNING_SETTINGS[engine]
    if unknown:
        raise ValueError('Unsupported tuning settings for ' + engine + ': ' + ', '.join(sorted(unknown)))
    profile.update(settings)
    if engine == 'strata':
        profile.setdefault('engine_vram_reserve_mib', profile['reserve_vram_mib'])
    if engine == 'basalt':
        profile.setdefault('engine_ram_reserve_mib', profile['reserve_ram_mib'])
    for key in ('reserve_vram_mib', 'reserve_ram_mib', 'engine_vram_reserve_mib', 'engine_ram_reserve_mib', 'kv_resident', 'draft_tokens'):
        if key in profile and (type(profile[key]) is not int or profile[key] < 0):
            raise ValueError(f'{key} must be a nonnegative count (MiB, or tokens for kv_resident).')
    if context < 4096 or context % 256:
        raise ValueError('A context must be at least 4096 and a multiple of 256 tokens.')
    return profile


def atomic_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(data, indent=2) + '\n')
    tmp.replace(path)


def activity_path():
    return ROOT / 'activity.json'


def note_activity(message):
    """Print a progress line (Pi shows the latest one) and keep it to explain a refused second request."""
    print(message, file=sys.stderr, flush=True)
    try:
        since = json.loads(activity_path().read_text()).get('since', time.time()) if activity_path().exists() else time.time()
        activity_path().parent.mkdir(parents=True, exist_ok=True)
        activity_path().write_text(json.dumps({'message': message, 'since': since}))
    except (OSError, ValueError):
        pass


@contextlib.contextmanager
def long_task():
    """Forget the activity note when a build or download ends, however it ends."""
    try:
        yield
    finally:
        activity_path().unlink(missing_ok=True)


def busy_message():
    """Why the lock is taken: the activity note when it is fresh, else the generic reason."""
    try:
        note = json.loads(activity_path().read_text())
        if time.time() - activity_path().stat().st_mtime < 1800:
            since = time.strftime('%H:%M', time.localtime(note['since']))
            return f'Busy since {since}: {note["message"]} Wait for it to finish, then choose the model again.'
    except (OSError, ValueError, KeyError):
        pass
    return 'Another llm operation is active on this machine.'


@contextlib.contextmanager
def control_lock():
    ROOT.mkdir(parents=True, exist_ok=True)
    with (ROOT / 'control.lock').open('w') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError(busy_message()) from None
        yield


def follow_download(partial, total, name, done, interval=5):
    """Report the partial file's growth, once per percent, until done."""
    shown = -1
    while not done.wait(interval):
        size = partial.stat().st_size if partial.exists() else 0
        if size * 100 // total != shown:
            shown = size * 100 // total
            note_activity(f'Downloading {name}: {shown} % ({size / 1024**3:.1f} of {total / 1024**3:.1f} GiB)')


def verified(path, spec):
    if not path.is_file() or path.stat().st_size != spec['bytes']:
        return False
    stat = path.stat()
    signature = [stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_ino]
    receipt = ROOT / 'verified' / (spec['sha256'] + '.json')
    if receipt.exists():
        try:
            if json.loads(receipt.read_text()) == {'path': str(path), 'signature': signature}:
                return True
        except (OSError, ValueError):
            pass
    print(f'Verifying {path.name}...', file=sys.stderr, flush=True)
    with path.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    if digest != spec['sha256']:
        return False
    atomic_json(receipt, {'path': str(path), 'signature': signature})
    return True


def model_path(spec):
    if spec.get('engine') == 'strata':
        return strata_engine.gguf_dir(ROOT) / spec['file']
    if spec.get('engine') == 'basalt':
        return basalt_engine.models(ROOT) / spec['file']
    if spec.get('engine') == 'split':
        return split_engine.models(ROOT) / spec['file']
    return ENGINE / spec.get('directory', 'models') / spec['file']


def model_metadata(spec):
    """Every GGUF is pinned in profiles.json to the revision, size and SHA-256 that were measured."""
    missing = [key for key in ('revision', 'bytes', 'sha256') if key not in spec]
    if missing:
        raise RuntimeError(f'{spec["file"]} is not pinned in profiles.json (missing {", ".join(missing)}).')
    return spec


def model_url(spec):
    folder = spec['remote_dir'] + '/' if spec.get('remote_dir') else ''
    return f'https://huggingface.co/{spec.get("repository", MANIFEST["repository"])}/resolve/{spec["revision"]}/{folder}{spec["file"]}'


def model_files(spec):
    """The model's files: its first GGUF, then its extra shards (Qwen4's second file holds only its n-gram table)."""
    if any(set(shard) - {'file', 'bytes', 'sha256'} for shard in spec.get('shards', [])):
        raise ValueError('A shard pins only its file, bytes and sha256.')
    return [spec, *({**spec, **shard} for shard in spec.get('shards', []))]


def prepare_model(spec):
    spec = model_metadata(spec)
    if spec.get('engine') == 'split':
        role = split_engine.role_of(MANIFEST['split'], local_host())
        paths = [prepare_file(part) for part in split_engine.files(spec, role)]
        split_engine.write_stubs(ROOT, spec, role, model_url)
        return paths[0]
    return [prepare_file(part) for part in model_files(spec)][0]


def prepare_file(spec):
    path = model_path(spec)
    if verified(path, spec):
        return str(path)
    if path.exists():
        raise RuntimeError(f'Checksum mismatch: {path}. Move it aside before retrying; it was not deleted.')
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(path.suffix + '.partial')
    offset = partial.stat().st_size if partial.exists() else 0
    if offset > spec['bytes']:
        raise RuntimeError(f'Oversized partial download: {partial}')
    needed = spec['bytes'] - offset + 256 * 1024**2
    if shutil.disk_usage(path.parent).free < needed:
        raise RuntimeError(f'Not enough disk space: need {needed / 1024**3:.2f} GiB more on this host.')
    if offset < spec['bytes']:
        note_activity(f'Downloading {spec["file"]} ({spec["bytes"] / 1024**3:.1f} GiB, {offset * 100 // spec["bytes"]} % already here)...')
        done = threading.Event()
        follower = threading.Thread(target=follow_download, args=(partial, spec['bytes'], spec['file'], done), daemon=True)
        follower.start()
        try:
            with long_task():
                subprocess.run(['curl', '--fail', '--silent', '--show-error', '--location', '--continue-at', '-', '--retry', '2',
                                '--retry-all-errors', '--connect-timeout', '15', '--speed-time', '60', '--speed-limit', '1024',
                                '--output', str(partial), model_url(spec)], check=True, stdout=sys.stderr)
        finally:
            done.set()
            follower.join()
    if not verified(partial, spec):
        raise RuntimeError(f'Checksum mismatch: {partial}; final model was not installed.')
    partial.replace(path)
    verified(path, spec)
    return str(path)


def reasoning_effort(profile, effort):
    """The model template's name for a reasoning effort (Qwen4 knows xhigh, high, low and off)."""
    return profile.get('reasoning_efforts', {}).get(effort, effort)


def llama_command(profile):
    settings = MANIFEST['settings']
    backend = profile['backend']
    depth = profile.get('mtp_depth', settings['mtp_depth'])
    command = [str(ENGINE / f'build-{backend}/bin/llama-server'),
               '--model', str(model_path(profile)), '--alias', 'local',
               '--fit', 'off', '--n-gpu-layers', '0' if backend == 'cpu' else '99', '--ctx-size', str(profile['context']),
               '--parallel', '1', '--flash-attn', 'on', '--cache-type-k', profile.get('cache_k', settings['cache']),
               '--cache-type-v', profile.get('cache_v', settings['cache'])]
    ngram = profile.get('ngram')  # drafts copied from the context: no extra memory
    if ngram not in (None, 'ngram-mod', 'ngram-simple'):
        raise ValueError('ngram must be ngram-mod or ngram-simple.')
    kinds = (['draft-mtp'] if depth else []) + ([ngram] if ngram else [])
    if kinds:
        command += ['--spec-type', ','.join(kinds)]
    if depth:
        command += ['--spec-draft-n-max', str(depth), '--spec-draft-p-min', str(profile.get('mtp_p_min', 0.0)),
                    '--cache-type-k-draft', profile.get('draft_cache', settings['cache']),
                    '--cache-type-v-draft', profile.get('draft_cache', settings['cache'])]
    command += ['--batch-size', str(profile.get('batch', settings['batch'])),
                '--ubatch-size', str(profile.get('microbatch', settings['microbatch'])),
                '--host', '127.0.0.1', '--port', '8080', '--ctx-checkpoints', '2', '--cache-ram', '0', '-lv', '4']
    if backend != 'cpu':
        command += ['--device', 'CUDA0' if backend == 'cuda' else 'Vulkan0']
    for key, flag in (('threads', '--threads'), ('threads_batch', '--threads-batch')):
        if key in profile:
            command += [flag, str(profile[key])]
    return command


def server_command(profile):
    if profile['engine'] == 'strata':
        return strata_engine.server_command(ROOT, profile)
    if profile['engine'] == 'basalt':
        return basalt_engine.server_command(ROOT, MANIFEST['basalt'], profile)
    if profile['engine'] == 'split':
        return split_engine.server_command(ROOT, MANIFEST['split'], profile)
    return llama_command(profile)


def prepare_engine(profile):
    """Build (llama.cpp, Basalt) or prepare (Strata) the engine; all are pinned in profiles.json."""
    with long_task():
        if profile['engine'] == 'split':
            role = split_engine.role_of(MANIFEST['split'], local_host())
            split_engine.build(ROOT, MANIFEST['split'], role, note_activity)
            split_engine.build_pack(ROOT, MANIFEST['split'], profile, role, note_activity)
            return
        if profile['engine'] == 'basalt':
            basalt_engine.build(ROOT, MANIFEST['basalt'], note_activity)
            return
        if profile['engine'] == 'strata':
            strata_engine.prepare(ROOT, MANIFEST['strata'], profile['backend'], profile, profile['context'], note_activity)
            strata_engine.remove_unpinned(ROOT, MANIFEST['strata'], profile['backend'])
            return
        from engine_setup import ensure_engine
        ensure_engine(ENGINE, profile['backend'], host=local_host(), progress=note_activity)
        binary = ENGINE / f'build-{profile["backend"]}/bin/llama-server'
        if not binary.is_file():
            raise RuntimeError(f'Engine build did not provide {binary}.')


def api(path, body=None, timeout=5, port=8080):
    request = urllib.request.Request(f'http://127.0.0.1:{port}' + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


def unit_state(unit=UNIT):
    result = subprocess.run(['systemctl', '--user', 'show', unit, '--property=ActiveState,SubState,MainPID'],
                            capture_output=True, text=True, check=True)
    return dict(line.split('=', 1) for line in result.stdout.splitlines() if '=' in line)


def port_busy(port, address='127.0.0.1'):
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((address, port))
            return False
        except OSError:
            return True


def gpu_memory():
    """Free and used VRAM of this machine's GPU: AMD through sysfs, NVIDIA through nvidia-smi."""
    for device in sorted(Path('/sys/class/drm').glob('card*/device'),
                         key=lambda d: int((d / 'mem_info_vram_total').read_text()) if (d / 'mem_info_vram_total').exists() else 0,
                         reverse=True):
        if (device / 'mem_info_vram_total').exists():
            total = int((device / 'mem_info_vram_total').read_text()) / 1024**2
            used = int((device / 'mem_info_vram_used').read_text()) / 1024**2
            if total > 2048:  # a discrete card, not an APU's small carve-out
                return {'used_mib': used, 'free_mib': total - used}
    if shutil.which('nvidia-smi'):
        proc = subprocess.run(['nvidia-smi', '--query-gpu=memory.used,memory.free', '--format=csv,noheader,nounits'],
                              capture_output=True, text=True, timeout=10)
        if proc.returncode == 0:
            used, free = map(float, proc.stdout.strip().splitlines()[0].split(','))
            return {'used_mib': used, 'free_mib': free}
    return None


def available_ram_mib():
    return next(int(line.split()[1]) / 1024 for line in Path('/proc/meminfo').read_text().splitlines()
                if line.startswith('MemAvailable:'))


TMP = Path('/tmp')
STALE_TMP_MIB = 1  # smaller files are not worth deleting
STALE_TMP_AGE = 15 * 60  # seconds since a file last changed
USER_RECLAIM = Path(f'/sys/fs/cgroup/user.slice/user-{os.getuid()}.slice/user@{os.getuid()}.service/memory.reclaim')


def paths_in_use():
    """The files any process this user can see holds open or mapped."""
    paths = set()
    for proc in Path('/proc').glob('[0-9]*'):
        try:
            paths.update(os.readlink(fd) for fd in (proc / 'fd').iterdir())
            paths.update(line.split(None, 5)[5] for line in (proc / 'maps').read_text().splitlines()
                         if line.count(' ') >= 5 and '/' in line)
        except OSError:
            continue
    return paths


def is_tmpfs(path):
    return any(line.split()[1:3] == [str(path), 'tmpfs'] for line in Path('/proc/self/mounts').read_text().splitlines())


def clean_stale_tmp():
    """Deletes this user's big files in /tmp, a tmpfs, that nothing holds open and nothing changed for a while:
    swap cannot free them (a build's archives do not compress in zram). Returns [(path, bytes)]."""
    if not is_tmpfs(TMP):
        return []
    in_use, cutoff, deleted = paths_in_use(), time.time() - STALE_TMP_AGE, []
    for folder, _, files in os.walk(TMP, onerror=lambda error: None):
        for name in files:
            path = os.path.join(folder, name)
            try:
                st = os.lstat(path)
                if (st.st_uid == os.getuid() and stat.S_ISREG(st.st_mode) and st.st_size >= STALE_TMP_MIB * 2**20
                        and st.st_mtime < cutoff and path not in in_use):
                    os.unlink(path)
                    deleted.append((path, st.st_size))
            except OSError:
                continue
    return deleted


def reclaim_user_memory(mib):
    """Asks the kernel to swap out up to mib MiB of this user's processes (memory.reclaim, anonymous memory first).
    They stay running; nothing is killed. A partial reclaim (EAGAIN) is normal."""
    for request in (f'{mib}M swappiness=200', f'{mib}M'):  # kernels before 6.12 take no swappiness
        try:
            USER_RECLAIM.write_text(request)
            return
        except OSError as error:
            if error.errno == errno.EAGAIN:
                return
            if error.errno != errno.EINVAL:
                print(f'Memory not reclaimed: {error}', file=sys.stderr)
                return


def delete_stale_tmp():
    for path, size in clean_stale_tmp():
        print(f'Deleted {path} ({size / 2**20:.0f} MiB, unused for 15 minutes) to free RAM.', flush=True)


ROOM_MARGIN_MIB = 1024  # beyond what Basalt said it lacked: its file cache floor and headroom move with the RAM
SSD_WARNING_MIB = 1024  # less on the SSD costs a few percent at most: not worth a reload, nor a warning


def make_room(want_mib):
    """Swaps out other processes until want_mib MiB are available, or nothing more comes. Never blocks a start."""
    for _ in range(3):  # zram keeps part of what it swaps in RAM: ask again for what is still missing
        missing = want_mib - available_ram_mib()
        if missing <= 0:
            break
        reclaim_user_memory(int(missing))
    print(f'RAM available: {available_ram_mib() / 1024:.1f} GiB (wanted {want_mib / 1024:.1f}).', flush=True)


def experts_on_ssd_mib():
    """What Basalt's load left in the model file for want of RAM (its warning: "... experts on SSD (5.9 GiB)")."""
    found = re.search(r'experts on SSD \(([\d.]+) GiB\)', server_log())
    return float(found.group(1)) * 1024 if found else 0


def wait_nvidia_idle(timeout=60, devices=Path('/sys/bus/pci/devices')):
    """Let existing runtime PM idle the GPU; never alter power policy or apps."""
    for device in sorted(devices.glob('*')):
        try:
            if (device/'vendor').read_text().strip() != '0x10de' or int((device/'class').read_text().strip(), 16) >> 16 != 3:
                continue
            power = device/'power'
            policy = (power/'control').read_text().strip()
            status = (power/'runtime_status').read_text().strip()
        except (OSError, ValueError):
            continue
        start = time.monotonic()
        while policy == 'auto' and status in ('active', 'suspending', 'resuming') and time.monotonic()-start < timeout:
            time.sleep(min(1, max(0, timeout-(time.monotonic()-start))))
            status = (power/'runtime_status').read_text().strip()
            policy = (power/'control').read_text().strip()
        return {'device': device.name, 'policy': policy, 'status': status, 'waited_s': round(time.monotonic()-start, 2)}
    return {'status': 'unavailable', 'waited_s': 0}


def check_cuda_device():
    """Probe in a child process so the controller never retains a CUDA context."""
    probe = '''import ctypes,json
cuda=ctypes.CDLL('libcuda.so.1')
initialized=cuda.cuInit(0)
count=ctypes.c_int()
enumerated=cuda.cuDeviceGetCount(ctypes.byref(count)) if initialized==0 else None
print(json.dumps({'init':initialized,'enumerate':enumerated,'devices':count.value}))
'''
    try:
        result = subprocess.run([sys.executable, '-c', probe], capture_output=True, text=True, timeout=15, check=True)
        state = json.loads(result.stdout)
        if state['init'] == 0 and state['enumerate'] == 0 and state['devices'] > 0:
            return
        reason = str(state)
    except (OSError, subprocess.SubprocessError, ValueError, KeyError) as error:
        reason = str(error)
    raise RuntimeError('Legion CUDA GPU is unavailable (' + reason +
                       '). Check the NVIDIA driver/kernel log before retrying; no services were stopped.')


def engine_socket():
    """Where the sandboxed engine's port is reached from the host (llm.py's own checks, Pi's gateway, the
    other machines' SSH tunnels all still use 127.0.0.1:8080)."""
    return ROOT / 'run' / 'engine.sock'


GPU_DEVICES = ('/dev/dri', '/dev/kfd', '/dev/nvidia*', '/dev/nvidia-caps')


def sandboxed(payload, operation='_serve'):
    """The engine in Bubblewrap: its own network namespace (no route out; its port only through
    engine_socket), no host sockets (/run, /tmp), the GPU's device nodes, files read-only. Its own folder
    (ROOT: the engines, their virtual environments and the models) is writable only in a throwaway layer, so
    nothing it writes survives it, nor reaches what llm.py later runs on the host (builds, pip, Strata's setup).
    Its ~/.cache is a folder of its own that persists: compile caches, Basalt's log and conversation cache
    (Basalt writes ~/.cache/basalt whatever XDG_CACHE_HOME says)."""
    cache, home_cache = ROOT / 'engine-cache', Path.home() / '.cache'
    for folder in (cache, home_cache, engine_socket().parent):
        folder.mkdir(parents=True, exist_ok=True)
    command = ['bwrap', '--unshare-all', '--unshare-user', '--disable-userns', '--die-with-parent', '--new-session',
               '--cap-drop', 'ALL', '--ro-bind', '/', '/', '--proc', '/proc', '--dev', '/dev',
               '--tmpfs', '/run', '--tmpfs', '/tmp',
               '--overlay-src', str(ROOT), '--tmp-overlay', str(ROOT),
               '--bind', str(cache), str(home_cache), '--bind', str(engine_socket().parent), str(engine_socket().parent),
               '--setenv', 'XDG_CACHE_HOME', str(home_cache), '--setenv', 'CUDA_CACHE_PATH', str(home_cache / 'nv')]
    for device in sorted(path for pattern in GPU_DEVICES for path in glob.glob(pattern)):
        command += ['--dev-bind', device, device]
    for name in ('DBUS_SESSION_BUS_ADDRESS', 'XDG_RUNTIME_DIR', 'DISPLAY', 'WAYLAND_DISPLAY', 'SSH_AUTH_SOCK'):
        command += ['--unsetenv', name]
    return command + internal(operation, payload)


def serve(payload):
    """Inside the sandbox: the engine, and the end of the bridge that carries the host's connections to it."""
    socket_path = engine_socket()
    socket_path.unlink(missing_ok=True)
    bridge = subprocess.Popen(['socat', f'UNIX-LISTEN:{socket_path},fork', 'TCP4:127.0.0.1:8080'], stderr=subprocess.DEVNULL)
    try:
        return run_engine(payload)
    finally:
        bridge.terminate()


def run_engine(payload):
    """Inside the sandbox: the engine itself, with the connections to a split model's other half."""
    return subprocess.run(payload['command'], env={**os.environ, **payload.get('environment', {})},
                          pass_fds=split_engine.FDS if payload.get('link') else ()).returncode


def watch(payload):
    """systemd owns the process group: run the server in its sandbox, logging to server.log, and the host's
    end of the bridge to it on 127.0.0.1:8080."""
    ROOT.mkdir(parents=True, exist_ok=True)
    with (ROOT / 'server.log').open('w') as output:
        bridge = subprocess.Popen(['socat', 'TCP4-LISTEN:8080,bind=127.0.0.1,reuseaddr,fork', f'UNIX-CONNECT:{engine_socket()}'],
                                  stderr=subprocess.DEVNULL)
        with split_engine.connections(payload.get('link')) as link:  # a split model: the cable to its other half
            child = subprocess.Popen(sandboxed(payload), stdout=output, stderr=subprocess.STDOUT, pass_fds=link)
        atomic_json(ROOT / 'server-process.json', {'pid': child.pid, 'command': payload['command']})

        def terminate(signum, frame):
            if child.poll() is None:
                child.terminate()
        signal.signal(signal.SIGTERM, terminate)
        try:
            return wait_until_unused(child)
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
            bridge.terminate()


def slots():
    """The server's request slots; OSError when it does not answer."""
    found = api('/slots')
    return found if isinstance(found, list) else [found]


def working(found):
    return any(slot.get('is_processing') or slot.get('busy') for slot in found)


# What a slot says of its last request: llama.cpp's, Strata's and Basalt's names. Not the rest: Basalt's
# rates and histories keep moving for a minute after one.
LAST_REQUEST = ('id_task', 'n_prompt_tokens', 'ctx_used', 'drafts_offered')


def wait_until_unused(child, poll=15):
    """Wait for the server to end, and end it after `idle_stop_minutes` without a request, whoever holds a lease:
    a Pi session left open, or one that ended without giving the model back. The next message loads it again."""
    limit = MANIFEST['settings']['idle_stop_minutes'] * 60
    last, seen = time.monotonic(), None
    while True:
        try:
            return child.wait(timeout=poll)
        except subprocess.TimeoutExpired:
            pass
        try:
            found = slots()
        except (OSError, ValueError):
            found = None  # Still loading, or too busy to answer
        # Another last request: one came and went between two looks
        request = None if found is None else [[slot.get(key) for key in LAST_REQUEST] for slot in found]
        if found is None or working(found) or request != seen:
            last, seen = time.monotonic(), request
        if time.monotonic() - last < limit:
            continue
        try:
            with control_lock():  # Held by a start or a release: look again later
                for holder in leases():
                    drop_lease(holder)
                (ROOT / 'active.json').unlink(missing_ok=True)
        except RuntimeError:
            continue
        print(f'No request for {limit / 60:g} minutes: stopping the model.', flush=True)
        return 0  # watch() ends the server


PLATFORM_PROFILE = Path('/sys/firmware/acpi/platform_profile')
POWER_SUPPLIES = Path('/sys/class/power_supply')
LEGION_POWER_STATE = ROOT / 'legion-power-state.json'


def on_mains():
    for supply in POWER_SUPPLIES.glob('*'):
        try:
            if (supply/'type').read_text().strip() == 'Mains' and (supply/'online').read_text().strip() == '1':
                return True
        except OSError:
            continue
    return False


def legion_max_power():
    """Legion serves a model: max-power while on mains. With nvidia-powerd (Dynamic Boost) that lets
    the GPU draw up to 140 W instead of 70 W (doc/llm-trials/LEGION_POWER_2026_12_01.md). Never blocks a start."""
    if local_host() != 'legion' or not on_mains():
        return False
    restore_legion_power()
    try:
        previous = PLATFORM_PROFILE.read_text().strip()
        if previous == 'max-power':
            return False
        atomic_json(LEGION_POWER_STATE, {'previous': previous})
        PLATFORM_PROFILE.write_text('max-power\n')
        return True
    except OSError as error:
        LEGION_POWER_STATE.unlink(missing_ok=True)
        print(f'Legion power mode unchanged: {error}', file=sys.stderr)
        return False


def restore_legion_power():
    """Puts back the mode legion_max_power replaced, unless it was changed since."""
    if not LEGION_POWER_STATE.exists():
        return
    try:
        previous = json.loads(LEGION_POWER_STATE.read_text())['previous']
        if PLATFORM_PROFILE.read_text().strip() == 'max-power':
            PLATFORM_PROFILE.write_text(previous + '\n')
    except (OSError, ValueError, KeyError) as error:
        print(f'Legion power mode not restored: {error}', file=sys.stderr)
    LEGION_POWER_STATE.unlink(missing_ok=True)


def internal(operation, data=None):
    payload = base64.urlsafe_b64encode(json.dumps(data or {}).encode()).decode()
    return ['/usr/bin/python3', str(SELF), operation, payload]


def test_script():
    """A controller under test on the other machine (LLM_PEER_SCRIPT): the units must ask that one too."""
    return [f'--setenv=LLM_PEER_SCRIPT={PEER_SCRIPT}'] if 'LLM_PEER_SCRIPT' in os.environ else []


def start_unit(profile):
    if unit_state().get('ActiveState') in ('active', 'activating'):
        raise RuntimeError(f'{UNIT} is already running.')
    environment = strata_engine.environment(ROOT) if profile['engine'] == 'strata' else {}
    extra, link = [], None
    if profile['engine'] == 'split':
        environment, link = split_environment(profile, 'head'), split_engine.link(MANIFEST['split'], 'head')
        # However this half ends, the desktop's ends too. Its RAM holds experts: in zram they would only take more.
        extra += ['--property=MemorySwapMax=0', '--property=ExecStopPost=' + shlex.join(internal('_split_stopped')),
                  '--property=TimeoutStopSec=60']
        split_engine.raise_clocks(ROOT, 'head', clock_state())
    if legion_max_power():
        extra.append('--property=ExecStopPost=' + shlex.join(internal('_power_restore')))
    try:
        subprocess.run(['systemd-run', '--user', '--quiet', '--collect', '--unit=' + UNIT,
                        '--property=KillMode=control-group', '--property=TimeoutStopSec=15', *test_script(), *extra,
                        *internal('_watch', {'command': server_command(profile), 'environment': environment, 'link': link})], check=True)
    except BaseException:
        restore_legion_power()
        split_engine.lower_clocks(clock_state())
        raise


def clock_state():
    return ROOT / 'clocks.json'


def split_environment(profile, role):
    disk = MANIFEST['split'].get('second_ssd') if role == 'worker' else None
    gpu = gpu_memory()
    split_engine.check_memory(profile, role, gpu['free_mib'] if gpu else 0, available_ram_mib())
    return split_engine.environment(ROOT, MANIFEST['split'], profile, role, disk)


def split_stopped():
    """After Legion's half stopped: its clocks, then the desktop's half."""
    split_engine.lower_clocks(clock_state())
    subprocess.run(ssh_command(MANIFEST['split']['worker'], 'worker', 'stop'), timeout=45, check=False)


@contextlib.contextmanager
def worker_lock():
    """Apart from control_lock: a start from the desktop holds that one here while Legion asks for this half."""
    ROOT.mkdir(parents=True, exist_ok=True)
    with (ROOT / 'worker.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def worker_log():
    path = ROOT / 'worker.log'
    return path.read_text(errors='replace')[-20000:] if path.exists() else ''


def run_worker(action, preset=None, build=None):
    """The desktop's half of a split model, for Legion (over SSH): 'prepare' its files and engine, 'start' it,
    'check' the memory it leaves once the model answered, 'stop' it."""
    pin = MANIFEST['split']
    if local_host() != pin['worker']:
        raise RuntimeError(f'The other half of a split model runs on {pin["worker"]}.')
    if action == 'stop':
        with worker_lock():
            stop_worker()
        return
    if build != split_engine.build_id(pin):
        raise RuntimeError('This machine and Legion have different versions of the split engine: update the older one.')
    profile = resolve_profile(next(host for host in MANIFEST['profiles'] if named_preset_choice(host, preset)), preset)
    if action == 'prepare':
        with worker_lock():
            prepare_model(profile)
            prepare_engine(profile)
            with long_task():
                split_engine.prepare_mirror(ROOT, profile, pin.get('second_ssd'), note_activity)
        return
    if action == 'check':
        check_headroom(profile['split']['worker'])
        return
    with worker_lock():
        stop_worker()
        stop_when_idle()  # this machine's own model
        before = available_ram_mib()
        split_engine.raise_clocks(ROOT, 'worker', clock_state())
        try:
            payload = {'command': split_engine.worker_command(ROOT, pin, profile), 'environment': split_environment(profile, 'worker'),
                       'link': split_engine.link(pin, 'worker')}
            subprocess.run(['systemd-run', '--user', '--quiet', '--collect', '--unit=' + WORKER_UNIT, '--property=KillMode=control-group',
                            '--property=TimeoutStopSec=15', '--property=MemorySwapMax=0',
                            '--property=ExecStopPost=' + shlex.join(internal('_clocks_restore')), *internal('_worker', payload)], check=True)
            deadline = time.monotonic() + 120
            while 'worker ready' not in worker_log():
                if unit_state(WORKER_UNIT).get('ActiveState') not in ('active', 'activating') or time.monotonic() > deadline:
                    raise RuntimeError('The desktop\'s half did not start: ' + worker_log()[-2000:])
                time.sleep(0.5)
        except BaseException:
            stop_worker()
            split_engine.lower_clocks(clock_state())
            raise
        print(f'The desktop\'s half is ready ({before / 1024:.0f} GiB of RAM were free).', flush=True)


def stop_worker():
    if unit_state(WORKER_UNIT).get('ActiveState') not in ('inactive', None):
        subprocess.run(['systemctl', '--user', 'stop', WORKER_UNIT], check=True, stdout=sys.stderr, stderr=sys.stderr)


def watch_worker(payload):
    """systemd owns the process group: the worker in its sandbox, logging to worker.log, and the cable's end."""
    with (ROOT / 'worker.log').open('w') as output:
        with split_engine.connections(payload['link']) as link:
            child = subprocess.Popen(sandboxed(payload, '_run'), stdout=output, stderr=subprocess.STDOUT, pass_fds=link)
        signal.signal(signal.SIGTERM, lambda signum, frame: child.terminate())
        return child.wait()


def free_worker():
    """This machine starts its own model: the half it computes for Legion must go first, if only this machine uses it."""
    if local_host() != MANIFEST['split']['worker'] or unit_state(WORKER_UNIT).get('ActiveState') not in ('active', 'activating'):
        return
    print('Giving back the model shared with Legion...', flush=True)
    stop_tunnel('legion')
    subprocess.run(ssh_command('legion', 'release', '--for', local_host()), check=False)
    if unit_state(WORKER_UNIT).get('ActiveState') in ('active', 'activating'):
        raise RuntimeError('This machine computes half of Legion\'s model, which is still in use. Close that session, or run llm.py stop on Legion.')


def start_split_worker(profile, action):
    worker = MANIFEST['split']['worker']
    if subprocess.run(ssh_command(worker, 'worker', action, preset_label(profile), '--build', split_engine.build_id(MANIFEST['split']))).returncode:
        raise RuntimeError(f'The {worker} could not {action} its half of {preset_label(profile)}; see its output above.')


def check_headroom(need):
    gpu = gpu_memory()
    if not gpu or gpu['free_mib'] < need['least_free_vram_mib']:
        raise RuntimeError(f'Insufficient free VRAM ({gpu["free_mib"] if gpu else 0:.0f} MiB free; {need["least_free_vram_mib"]} MiB required).')
    if available_ram_mib() < need['least_free_ram_mib']:
        raise RuntimeError(f'Insufficient RAM headroom ({available_ram_mib():.0f} MiB available; {need["least_free_ram_mib"]} MiB required).')


def state():
    """The preset this machine last started; None when there is none, or when it names a preset this
    controller no longer has (left by an older version: Strata's on Legion before Basalt)."""
    path = ROOT / 'active.json'
    if not path.exists():
        return None
    active = json.loads(path.read_text())
    return active if active.get('model') in MODEL_NAMES.get(active.get('mode'), {}) else None


def peer_states():
    """The peers' presets this machine reaches now: those that answer through their tunnel."""
    states = []
    for peer in peers_of(local_host()):
        if peer_file(peer).exists() and unit_state(peer_unit(peer)).get('ActiveState') in ('active', 'activating'):
            try:
                api('/health', timeout=3, port=port_of(peer, local_host()))
            except OSError:
                continue  # The tunnel outlives a model its machine stopped unused
            states.append(json.loads(peer_file(peer).read_text()))
    return states


def leases():
    """Who uses this machine's model: 'self' (its Pi sessions) or a peer's name."""
    folder = ROOT / 'leases'
    return sorted(path.name for path in folder.glob('*')) if folder.is_dir() else []


def take_lease(holder):
    (ROOT / 'leases').mkdir(parents=True, exist_ok=True)
    (ROOT / 'leases' / holder).write_text(str(time.time()))


def drop_lease(holder):
    (ROOT / 'leases' / holder).unlink(missing_ok=True)


def ssh_command(host, *arguments):
    return ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', MANIFEST['hosts'][host]['ssh'],
            shlex.join([*(['env', f'LLM_PEER_SCRIPT={PEER_SCRIPT}'] if 'LLM_PEER_SCRIPT' in os.environ else []),
                        'python3', PEER_SCRIPT, *arguments])]


def idle():
    if unit_state().get('ActiveState') != 'active':
        return True
    try:
        return not working(slots())
    except OSError:
        return True


def stop_server():
    if unit_state().get('ActiveState') not in ('inactive', None):
        subprocess.run(['systemctl', '--user', 'stop', UNIT], check=True, stdout=sys.stderr, stderr=sys.stderr)
    (ROOT / 'active.json').unlink(missing_ok=True)


def server_log():
    path = ROOT / 'server.log'
    return path.read_text(errors='replace')[-20000:] if path.exists() else ''


def warm(profile):
    effort = reasoning_effort(profile, 'none')
    body = {'model': 'local', 'messages': [{'role': 'user', 'content': 'Reply with exactly: READY'}], 'max_tokens': 16,
            'temperature': 0, 'chat_template_kwargs': {'enable_thinking': False, 'reasoning_effort': effort}}
    if profile['engine'] in ('strata', 'split'):
        body['reasoning_effort'] = effort  # Strata's server reads the request's own field
    return api('/v1/chat/completions', body, timeout=120)


def running(profile):
    active = state()
    return bool(active and preset_label(active) == preset_label(profile) and unit_state().get('ActiveState') == 'active')


def stop_when_idle():
    deadline = time.monotonic() + 300
    while not idle():
        if time.monotonic() > deadline:
            raise RuntimeError('Existing request is still running; no preset switch was made.')
        print('Waiting for the current generation to finish...', flush=True)
        time.sleep(5)
    stop_server()


def load(profile):
    """Starts the server and waits until its model is loaded."""
    start_unit(profile)
    deadline = time.monotonic() + 1200  # a cold Strata start (model not in the page cache) took over 10 minutes
    next_report = time.monotonic() + 10
    while True:
        try:
            health = api('/health', timeout=2)
            if health.get('status') == 'ok' and health.get('loaded', True):
                break
        except OSError:
            pass
        if unit_state().get('ActiveState') in ('failed', 'inactive'):
            raise RuntimeError('Server exited: ' + server_log())
        if time.monotonic() > deadline:
            raise RuntimeError('Server did not become ready within its startup deadline.')
        if time.monotonic() >= next_report:
            print('Waiting for the model to load...', flush=True)
            next_report = time.monotonic() + 10
        time.sleep(2)


def refused_budget_gib():
    """The cap Basalt takes now when it refused resident_budget_gib ("... too high: ...; max 10.8"), else None."""
    found = re.search(r'--resident-budget-gib [\d.]+ too high: .*; max ([\d.]+)', server_log())
    return float(found.group(1)) if found else None


RAM_RELEASE_WAIT = 15  # seconds a stopped server's RAM may take to come back (about 1.5 measured on Legion)


def release_server():
    """Stops the server and waits for its RAM: the next load would size itself from what is free before it came back."""
    stop_server()
    deadline = time.monotonic() + RAM_RELEASE_WAIT
    last = available_ram_mib()
    while time.monotonic() < deadline:
        time.sleep(0.5)
        now = available_ram_mib()
        if now - last < 100:
            return
        last = now


def load_making_room(profile, before_load):
    """Basalt sizes its RAM copy of the experts to the RAM free at load, and refuses a cap above it. When it lacked
    RAM, swap out other processes for what it lacked and load again; a cap it still refuses is dropped."""
    try:
        load(profile)
        missing = experts_on_ssd_mib()
        if missing <= SSD_WARNING_MIB:
            return
        print(f'Too little RAM: {missing / 1024:.1f} GiB of experts would be read from the SSD.', flush=True)
    except RuntimeError:
        allowed = refused_budget_gib()
        if allowed is None:
            raise
        missing = (profile['resident_budget_gib'] - allowed) * 1024
        print(f'Too little RAM: room for {allowed} of the {profile["resident_budget_gib"]} GiB of experts kept in RAM.',
              flush=True)
    print('Swapping out other processes, then loading again...', flush=True)
    release_server()
    make_room(before_load + missing + ROOM_MARGIN_MIB)
    try:
        load(profile)
    except RuntimeError:
        if refused_budget_gib() is None:
            raise
        # What the processes swapped out take back between two loads makes any cap Basalt names a moving target.
        # Uncapped, it takes what is free and cannot refuse; the cap only matters when every expert fits.
        print('Still too little RAM: loading with the RAM Basalt finds free.', flush=True)
        release_server()
        load({key: value for key, value in profile.items() if key != 'resident_budget_gib'})


def run_start(profile, holder='self'):
    if profile['mode'] != local_host():
        return run_start_peer(profile)
    with control_lock():
        if running(profile):
            take_lease(holder)
            print(f'Ready: {preset_label(profile)} already runs at http://127.0.0.1:8080/.', flush=True)
            return
        if profile['mode'] == 'legion':
            check_cuda_device()
        free_worker()
        print('Checking model files...', flush=True)
        prepare_model(profile)
        if profile['engine'] == 'split':
            if not split_engine.ready(ROOT, MANIFEST['split'], 'head'):
                stop_when_idle()  # the build needs the RAM a loaded model holds
            start_split_worker(profile, 'prepare')
        if profile['engine'] == 'basalt' and not basalt_engine.ready(ROOT, MANIFEST['basalt']):
            # The build needs the RAM a loaded model holds (a build beside one ran Legion out of memory).
            stop_when_idle()
        prepare_engine(profile)
        stop_when_idle()
        if port_busy(8080):
            raise RuntimeError('Port 127.0.0.1:8080 belongs to an unmanaged process. Stop it explicitly before starting llm.')
        if profile['mode'] == 'legion':
            print('Allowing Legion GPU runtime idle before loading (up to 60 seconds)...', flush=True)
            waited = wait_nvidia_idle(60)
            print(f'Legion GPU: {waited["status"]} after {waited["waited_s"]:.0f}s; existing power policy retained.', flush=True)
        if profile.get('make_room'):
            delete_stale_tmp()  # swap cannot free these: their memory is freed only by deleting them
        if profile['engine'] == 'split':
            start_split_worker(profile, 'start')
        before_load = available_ram_mib()
        print(f'{preset_label(profile)}: {profile["engine"]}, {mtp_label(profile)}, {cache_label(profile)} cache, text only.', flush=True)
        try:
            if profile.get('make_room'):
                load_making_room(profile, before_load)
            else:
                load(profile)
            warm(profile)
            if experts_on_ssd_mib() > SSD_WARNING_MIB:
                print('Warning: too little RAM was free; some experts are read from the SSD and generation is slower '
                      '(see server.log). Free RAM, then load the preset again.', file=sys.stderr, flush=True)
            actual = api('/props')['default_generation_settings']['n_ctx']
            if actual != profile['context']:
                raise RuntimeError(f'Server context {actual} does not match requested {profile["context"]}.')
            if not MANIFEST['hosts'][profile['mode']].get('unified_memory'):
                gpu = gpu_memory()
                if not gpu or gpu['free_mib'] < profile['reserve_vram_mib']:
                    free = gpu['free_mib'] if gpu else 0
                    raise RuntimeError(f'Insufficient free VRAM ({free:.0f} MiB free; {profile["reserve_vram_mib"]} MiB required).')
            available = available_ram_mib()
            if available < profile['reserve_ram_mib']:
                raise RuntimeError(f'Insufficient application RAM headroom ({available:.0f} MiB available; '
                                   f'{profile["reserve_ram_mib"]} MiB required).')
            if profile['engine'] == 'split':
                start_split_worker(profile, 'check')
            atomic_json(ROOT / 'active.json', profile)
            take_lease(holder)
            print('Ready: http://127.0.0.1:8080/ — Pi selects presets from /model and switches on its first message.', flush=True)
        except BaseException:
            try:
                stop_server()
                if profile['engine'] == 'split':
                    split_stopped()  # also when the server never started
            except Exception as error:
                print(f'Cleanup: {error}', file=sys.stderr)
            raise


def run_start_peer(profile):
    """Start the peer's preset there (holding a lease in this machine's name) and reach it on port 8081."""
    peer = profile['mode']
    with control_lock():
        print(f'Starting {preset_label(profile)} on {peer}...', flush=True)
        if subprocess.run(ssh_command(peer, 'start', preset_label(profile), '--for', local_host())).returncode:
            raise RuntimeError(f'{peer} could not start {preset_label(profile)}; see its output above.')
        port = port_of(peer, local_host())
        if unit_state(peer_unit(peer)).get('ActiveState') not in ('active', 'activating'):
            subprocess.run(['systemd-run', '--user', '--quiet', '--collect', '--unit=' + peer_unit(peer),
                            'ssh', '-N', '-o', 'BatchMode=yes', '-o', 'ExitOnForwardFailure=yes', '-o', 'ServerAliveInterval=15',
                            '-o', 'ServerAliveCountMax=3', '-L', f'127.0.0.1:{port}:127.0.0.1:8080', MANIFEST['hosts'][peer]['ssh']],
                           check=True)
        for _ in range(30):
            try:
                if api('/health', timeout=2, port=port).get('status') == 'ok':
                    break
            except OSError:
                pass
            time.sleep(1)
        else:
            raise RuntimeError(f'The tunnel to {peer} did not answer on port {port}.')
        atomic_json(peer_file(peer), profile)
    print(f'Ready: http://127.0.0.1:{port}/ — {preset_label(profile)} runs on {peer}.', flush=True)


def stop_tunnel(peer):
    if unit_state(peer_unit(peer)).get('ActiveState') not in ('inactive', None):
        subprocess.run(['systemctl', '--user', 'stop', peer_unit(peer)], check=True, stdout=sys.stderr, stderr=sys.stderr)
    peer_file(peer).unlink(missing_ok=True)


def release_peers():
    """Give the peers' models back: close each tunnel and drop this machine's lease there."""
    for peer in peers_of(local_host()):
        used = peer_file(peer).exists()
        stop_tunnel(peer)
        if not used:
            continue
        for attempt in range(3):  # its lock may be held by its own release or start for a moment
            if subprocess.run(ssh_command(peer, 'release', '--for', local_host())).returncode == 0:
                break
            time.sleep(5)
        else:
            print(f'Could not drop the lease on {peer}; its model keeps running until it is released there.', file=sys.stderr)


CANCEL_WAIT = 20  # seconds the engine may take to drop the answer a closed session was reading


def run_release(holder='self'):
    """A user is done: this machine's Pi sessions ('self', which also gives the peers' models back) or a peer."""
    with control_lock():
        drop_lease(holder)
    if holder == 'self':
        release_peers()
    with control_lock():
        if leases():
            print('The local model keeps running for: ' + ', '.join(leases()) + '.')
            return
        for _ in range(CANCEL_WAIT):
            if idle():
                stop_server()
                print('Stopped the local model: nobody uses it.')
                return
            time.sleep(1)
        print('The local model still answers a request: it stops once unused for '
              f'{MANIFEST["settings"]["idle_stop_minutes"]} minutes.')


def run_stop():
    with control_lock():
        if not idle():
            raise RuntimeError('A generation is active; finish it before stopping.')
        stop_server()
        for holder in leases():
            drop_lease(holder)
    release_peers()
    print('Stopped managed LLM processes.')


def run_status():
    active = state()
    if active:
        print(f'{preset_label(active)} / {active["engine"]} / {mtp_label(active)} / {cache_label(active)} cache'
              + (f' / used by: {", ".join(leases())}' if leases() else ''))
    else:
        print('No active managed profile.')
    for peer in peer_states():
        print(f'{preset_label(peer)} on {peer["mode"]}, through the tunnel on port {port_of(peer["mode"], local_host())}')
    print(f'{local_host()}: server={unit_state().get("ActiveState", "unknown")}')
    if local_host() == MANIFEST['split']['worker'] and unit_state(WORKER_UNIT).get('ActiveState') == 'active':
        print('  Computes half of Legion\'s model.')
    gpu = gpu_memory()
    if gpu:
        print(f'  VRAM: {gpu["used_mib"]:.0f} MiB used, {gpu["free_mib"]:.0f} MiB free')
    print(f'  RAM: {available_ram_mib():.0f} MiB available')


def profile_groups():
    """Presets this machine can start: its own, then those of its peers online now; each fastest first."""
    try:
        host = local_host()
    except RuntimeError:
        return [rows_for(mode) for mode in MANIFEST['profiles']]
    online = online_machines()
    peers = [peer for peer in peers_of(host) if online is None or peer in online]
    return [rows_for(host)] + [peer_rows(peer, host) for peer in peers]


def rows_for(mode, port=8080):
    spec = MANIFEST['profiles'][mode]
    rows = []
    for name, (model, size) in named_presets(mode).items():
        variant = resolve_profile(mode, name)
        validation = spec.get('context_tuning', {}).get(model, {}).get(str(size), {}).get('validation', {})
        speed, _ = measured_speed_summary(validation)
        rows.append({'name': name, 'mode': mode, 'host': mode, 'port': port, 'model': MODEL_NAMES[mode][model], 'context': size,
                     'mtp': mtp_label(variant), 'engine': variant['engine'],
                     'tps': speed if math.isfinite(speed) else None,
                     # Pi's thinking levels in this model's template names (the gateway translates).
                     'reasoning_efforts': variant.get('reasoning_efforts', {})})
    return sorted(rows, key=lambda row: -(row['tps'] if row['tps'] is not None else -math.inf))


def main():
    if len(sys.argv) > 1 and sys.argv[1].startswith('_'):
        operation = sys.argv[1]
        payload = json.loads(base64.urlsafe_b64decode(sys.argv[2]))
        if operation == '_watch':
            sys.exit(watch(payload))
        elif operation == '_serve':
            sys.exit(serve(payload))
        elif operation == '_worker':
            sys.exit(watch_worker(payload))
        elif operation == '_run':
            sys.exit(run_engine(payload))
        elif operation == '_power_restore':
            restore_legion_power()
        elif operation == '_split_stopped':
            split_stopped()
        elif operation == '_clocks_restore':
            split_engine.lower_clocks(clock_state())
        else:
            raise ValueError('Unknown internal operation')
        return
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    start = commands.add_parser('start', help='Prepare missing files and start a preset')
    start.add_argument('preset', type=start_profile, metavar='PRESET', help='Required preset. Run llm.py profiles for choices.')
    start.add_argument('--dry-run', action='store_true', help='Show resolved settings without downloading or starting')
    start.add_argument('--for', dest='holder', default='self', metavar='HOST', help=argparse.SUPPRESS)  # the peer's lease
    release = commands.add_parser('release', help='This machine\'s Pi no longer needs a model: stop what nobody else uses')
    release.add_argument('--for', dest='holder', default='self', metavar='HOST', help=argparse.SUPPRESS)
    listing = commands.add_parser('profiles', help='List this machine\'s presets')
    listing.add_argument('--json', action='store_true', help='Machine-readable list used by Pi')
    listing.add_argument('--own', action='store_true', help=argparse.SUPPRESS)  # only this machine's: asked by its peers
    commands.add_parser('current', help='Print the presets this machine reaches now: its own, then its peer\'s')
    commands.add_parser('update', help='Build or prepare the pinned engine of this machine')
    commands.add_parser('stop', help='Stop the managed preset')
    worker = commands.add_parser('worker', help=argparse.SUPPRESS)  # asked by Legion for a split model
    worker.add_argument('operation', choices=('prepare', 'start', 'check', 'stop'))
    worker.add_argument('preset', nargs='?')
    worker.add_argument('--build')
    commands.add_parser('status', help='Show the server, VRAM and RAM of this machine')
    args = parser.parse_args()
    if args.action == 'update':
        if unit_state().get('ActiveState') in ('active', 'activating'):
            raise RuntimeError('Run llm.py stop before updating this machine.')
        with control_lock():
            for name in named_presets(local_host()):
                profile = resolve_profile(local_host(), name)
                prepare_model(profile)
                prepare_engine(profile)
        return
    if args.action == 'stop':
        return run_stop()
    if args.action == 'worker':
        return run_worker(args.operation, args.preset, args.build)
    if args.action == 'release':
        if args.holder != 'self' and args.holder not in MANIFEST['hosts']:
            raise ValueError('release --for names a machine.')
        return run_release(args.holder)
    if args.action == 'status':
        return run_status()
    if args.action == 'current':
        active = state()
        if active and unit_state().get('ActiveState') == 'active':
            print(preset_label(active))
        for peer in peer_states():
            print(preset_label(peer))
        return
    if args.action == 'profiles':
        groups = [rows_for(local_host())] if args.own else profile_groups()
        if args.json:
            print(json.dumps([row for rows in groups for row in rows]))
            return
        header = f'  {"tok/s":5} {"name":40} {"runs on":8} engine'
        print(header)
        print('-'*len(header))
        for index, rows in enumerate(groups):
            if index:
                print('-'*len(header))
            for row in rows:
                label = f'~{row["tps"]:.0f}' if row['tps'] is not None else '?'
                print(f'  {label:5} {row["name"]:40} {row["host"]:8} {row["engine"]}')
        return
    profile = args.preset
    if args.dry_run and profile['mode'] != local_host():
        print(json.dumps({'profile': profile, 'command': f'llm.py start {profile["name"]} on {profile["mode"]}'}, indent=2))
        return
    if args.dry_run:
        try:
            command = server_command(profile)
        except FileNotFoundError:
            command = 'written when Strata is first prepared (llm.py start or update)'
        print(json.dumps({'profile': profile, 'command': command}, indent=2))
        return
    if args.holder != 'self' and args.holder not in MANIFEST['hosts']:
        raise ValueError('start --for names a machine.')
    run_start(profile, args.holder)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as error:
        print(f'llm: {error}', file=sys.stderr)
        sys.exit(1)
