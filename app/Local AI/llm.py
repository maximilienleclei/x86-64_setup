#!/usr/bin/env python3
"""Local llama.cpp profiles for desktop, Legion, RPC across both, and the standalone Deck and MacBook."""
import argparse
import base64
import contextlib
import fcntl
import select
import shlex
import signal
import socket
import hashlib
import json
import importlib.util
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import statistics
import sys
import threading
import time
import urllib.request

ROOT = Path(os.environ.get('LLM_HOME', '/home/max/app/Local AI'))
ENGINE = Path(os.environ.get('LLM_ENGINE_HOME', '/home/max/app/Local AI/llama.cpp'))
MANIFEST = json.loads(Path(__file__).resolve().with_name('profiles.json').read_text())
MODEL_NAMES = {
    'desktop': {'UD_Q3_K_XL':'3.8_27b-q3kxl', 'UD_IQ3_XXS':'3.8_27b-iq3xxs', 'FLASH_NEXT':'flash-q2', 'QWEN4_Q4_K_XL':'4_35b-q4kxl'},
    'legion': {'UD_Q2_K_XL':'3.8_27b-q2kxl', 'UD_IQ2_XS':'3.8_27b-iq2xs', 'FLASH_IQ1':'flash-iq1', 'QWEN4_Q4_K_XL':'4_35b-q4kxl'},
    'legtop': {'Q4_K_XL':'flash-q4', 'IQ4_XS':'flash-iq4', '27B':'3.8_27b-q6', 'QWEN4_Q4_K_XL':'4_35b-q4kxl'},
    'deck': {'QWEN35_9B_MTP':'3.5_9b', 'QWEN35_4B_MTP':'3.5_4b', 'UD_IQ2_XS':'3.8_27b-iq2xs', 'UD_Q2_K_XL':'3.8_27b-q2kxl'},
    'macbook': {'QWEN35_4B':'3.5_4b'},
}


def mode_hosts(mode):
    """The machines a preset of this target runs on."""
    return {'desktop', 'legion'} if mode == 'legtop' else {mode}


def legion_cable():
    """Whether the desktop's direct Ethernet link to Legion is up: the interface holding the
    desktop's link address has carrier."""
    address = MANIFEST['hosts']['desktop']['address']
    try:
        interfaces = json.loads(subprocess.run(['ip', '-j', '-4', 'addr', 'show'], capture_output=True,
                                               text=True, check=True, timeout=5).stdout)
        for interface in interfaces:
            if any(entry.get('local') == address for entry in interface.get('addr_info', [])):
                return Path(f'/sys/class/net/{interface["ifname"]}/carrier').read_text().strip() == '1'
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return False


def visible_modes(host):
    """The one target a host offers: the desktop runs both machines while the cable to Legion
    is plugged and alone otherwise; every other host runs its own presets."""
    if host == 'desktop':
        return ['legtop' if legion_cable() else 'desktop']
    return [host]


def model_choice(profile):
    model = profile.get('choice', profile['model'])
    if model == 'UD-Q6_K':
        model = '27B'
    return model


def model_label(profile):
    model = model_choice(profile)
    return MODEL_NAMES.get(profile['mode'], {}).get(model, model)


def context_presets(profile):
    return tuple(MANIFEST['profiles'][profile['mode']]['context_presets'][model_choice(profile)])


def context_label(size):
    return f'{size / 1024:g}K'


def named_presets(mode):
    return {f'{MODEL_NAMES[mode][key]}-{context_label(size).lower()}': (key,size)
            for key,sizes in MANIFEST['profiles'][mode]['context_presets'].items() for size in sizes}


def cache_label(profile):
    """The KV cache types: Q8 unless a preset sets its own (K and V shown apart when they differ)."""
    default=MANIFEST['settings']['cache']
    k,v=(profile.get('cache_k',default),profile.get('cache_v',default))
    return (k if k==v else f'K {k} / V {v}').upper().replace('_0','')


def preset_label(profile):
    return f'{model_label(profile)}-{context_label(profile["context"]).lower()}'


def named_preset_choice(mode, name):
    if not isinstance(name,str):
        return None
    name=name.lower()
    for label,choice in named_presets(mode).items():
        if name in (label,label[:-1]):
            return choice
    return None


def start_profile(preset):
    """A preset of the target this host offers now (see visible_modes)."""
    modes=visible_modes(local_host())
    for mode in modes:
        if named_preset_choice(mode,preset):
            return resolve_profile(mode,preset)
    example=next(iter(named_presets(modes[0])))
    raise argparse.ArgumentTypeError(f'Unknown preset on this machine. Run llm.py profiles for choices; e.g. {example}.')


def measured_speed_summary(validation):
    """The speed shown for a preset: the mean decode speed of its first code
    answer and first edit answer, as a user sees them (the suite's repeated
    answers, copied by n-gram drafting at 100-400 tok/s, are left out)."""
    validation=validation or {}
    rates=validation.get('coding_tps',[])[:2]
    if not rates or not all(type(x) in (int,float) and math.isfinite(x) and x>0 for x in rates):
        return -math.inf, 'unmeasured'
    prefix='' if validation.get('benchmark_version',0)>=5 else 'historical '
    speed=statistics.mean(rates)
    return speed, f'{prefix}{speed:.1f} tok/s'


def measured_speed_label(validation):
    return measured_speed_summary(validation)[1]


def vram_reserve(profile, host):
    overrides = profile.get('reserve_vram_mib_by_host', {})
    if not isinstance(overrides, dict) or any(
            name not in MANIFEST['hosts'] or type(value) is not int or value < 0
            for name, value in overrides.items()):
        raise ValueError('VRAM reserves require nonnegative MiB values per compute host.')
    return overrides.get(host, profile.get('reserve_vram_mib', MANIFEST['settings']['reserve_mib']))


def ram_reserve(profile, host):
    overrides = profile.get('reserve_ram_mib_by_host', {})
    if not isinstance(overrides, dict) or any(
            name not in MANIFEST['hosts'] or type(value) is not int or value < 0
            for name, value in overrides.items()):
        raise ValueError('RAM reserves require nonnegative MiB values per compute host.')
    return overrides.get(host, profile.get('reserve_ram_mib', MANIFEST['settings'].get('reserve_ram_mib',3072)))


def flash_profiles():
    spec = importlib.util.spec_from_file_location('managed_flash_profiles', Path(__file__).resolve().with_name('flash_profiles.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def tokens(value):
    match = re.fullmatch(r'(\d+)(?:\.(\d+))?([kK]?)', value)
    if not match:
        raise argparse.ArgumentTypeError('Use a token count such as 51200 or 50k.')
    fraction = match[2] or ''
    numerator = int(match[1] + fraction) * (1024 if match[3] else 1)
    denominator = 10 ** len(fraction)
    if numerator % denominator:
        raise argparse.ArgumentTypeError('Context must be a whole number of tokens.')
    return numerator // denominator


def resolve_profile(mode, model=None, cut=0, context=None):
    profile = _resolve_profile(mode, model, cut, context)
    key = profile.get('choice', profile['model'])
    tuning = MANIFEST['profiles'][mode].get('context_tuning', {}).get(key, {}).get(str(profile['context']), {})
    settings = tuning.get('settings', {})
    allowed = {'placement', 'mtp_depth', 'mtp_p_min', 'threads', 'threads_batch',
               'rpc_threads', 'draft_cache', 'ngram', 'cuda_graphs', 'microbatch', 'batch', 'cpu_ffn_layers', 'cpu_output',
               'prefill_ram_mib', 'tensor_split', 'reserve_vram_mib_by_host', 'reserve_ram_mib_by_host', 'allow_gpu_paging',
               'cache_k', 'cache_v', 'cpu_moe_layers', 'moe_cache_mib'}
    if set(settings) - allowed:
        raise ValueError('Unsupported context tuning settings: ' + ', '.join(sorted(set(settings) - allowed)))
    profile.update(settings)
    paging=profile.get('allow_gpu_paging',False)
    if type(paging) is not bool or paging and (profile.get('engine')!='flash-next'
            or profile['server_host']!='desktop' or not profile.get('allow_host_memory')):
        raise ValueError('GPU paging requires an explicitly configured Desktop Flash host-memory profile.')
    if 'tensor_split' in settings:
        try:parts=[float(value) for value in profile['tensor_split'].split(',')]
        except (AttributeError,ValueError):parts=[]
        if (mode!='legtop' or profile.get('engine')=='flash-next' or len(parts)!=2
                or any(not 0<value<100 for value in parts)):
            raise ValueError('Dense tensor split requires two positive GPU shares for legtop 27B.')
    for host in MANIFEST['hosts']:
        vram_reserve(profile, host)
        ram_reserve(profile, host)
    workspace=profile.get('prefill_ram_mib',{})
    if not isinstance(workspace,dict) or any(name not in MANIFEST['hosts'] or type(value) is not int or value<0
                                           for name,value in workspace.items()):
        raise ValueError('Prefill RAM budgets require nonnegative MiB values per compute host.')
    return profile


def _resolve_profile(mode, model=None, cut=0, context=None):
    if mode not in MANIFEST['profiles']:
        raise ValueError(f'Unknown profile: {mode}; choose {", ".join(MANIFEST["profiles"])}')
    spec = MANIFEST['profiles'][mode]
    if not model:
        raise ValueError('A model preset is required. Run llm.py profiles for choices.')
    selected=named_preset_choice(mode,model)
    if selected:
        model,selected_context=selected
        if cut or context is not None and context!=selected_context:
            raise ValueError('A named preset already selects its context; do not combine it with a different context or a context cut.')
        context=selected_context
    if model is not None:
        model = {name: quant for quant, name in MODEL_NAMES[mode].items()}.get(model.lower(), model)
    model = model.upper().replace('-', '_')
    model = {'IQ4XS':'IQ4_XS', 'Q4KXL':'Q4_K_XL', 'UD_Q6_K':'UD-Q6_K', 'FLASHNEXT':'FLASH_NEXT'}.get(model, model)
    if mode == 'legtop' and model == 'UD-Q6_K':
        model = '27B'
    if model not in spec['contexts']:
        raise ValueError(f'{mode} presets: {", ".join(named_presets(mode))}')
    ceiling = spec['contexts'][model]
    if context is not None:
        if cut:
            raise ValueError('Cannot combine an explicit context with a context cut.')
        if context > ceiling:
            raise ValueError(f'{mode}/{model} supports at most {ceiling:,} configured tokens.')
        cut = ceiling - context
    context = ceiling - cut
    if cut < 0 or context < 4096 or context % 256:
        raise ValueError('The resulting context must be at least 4096 and a multiple of 256 tokens.')
    profile = {'mode': mode, 'model': model, 'ceiling': ceiling, 'cut': cut,
            'context': context, 'server_host': mode if mode in MANIFEST['hosts'] else 'desktop',
            'tensor_split': spec.get('tensor_split'),
            'reserve_vram_mib':spec.get('reserve_vram_mib',MANIFEST['settings']['reserve_mib']),
            'reserve_ram_mib':spec.get('reserve_ram_mib',MANIFEST['settings'].get('reserve_ram_mib',3072))}
    if 'reserve_vram_mib_by_host' in spec:
        profile['reserve_vram_mib_by_host'] = dict(spec['reserve_vram_mib_by_host'])
    if model == 'FLASH_NEXT' or model in spec.get('flash_options',{}):
        single=spec['flash_next'] if model=='FLASH_NEXT' else spec['flash_options'][model]
        profile.update(engine='flash-next',single_host=True,choice=model,model=single['quant'],
            repository='unsloth/Qwen3.8-Flash-Next-GGUF',backend=MANIFEST['hosts'][mode]['backend'],
            placement={'gpu_expert_layers':single['gpu_expert_layers']},mtp_depth=3,allow_host_memory=True)
        return profile
    if mode == 'legtop':
        profile.update(reserve_vram_mib=spec['reserve_vram_mib'], reserve_ram_mib=spec['reserve_ram_mib'])
        if model in MANIFEST['models']:  # upstream llama.cpp across both GPUs (Qwen4)
            return {**profile, **MANIFEST['models'][model]}
        if model != '27B':
            profile.update(engine='flash-next', repository='unsloth/Qwen3.8-Flash-Next-GGUF',
                placement=(spec['small_context_placements'][model] if context<=spec.get('small_context_max',0) else spec['flash_placements'][model]), mtp_depth=3, allow_host_memory=True)
            return profile
        profile.update(model='UD-Q6_K', choice='27B')
    return {**profile, **MANIFEST['models'][profile['model']]}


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


def busy_message(host):
    """Why the host's lock is taken: the activity note when it is fresh, else the generic reason."""
    try:
        note = json.loads(activity_path().read_text()) if host.local else None
        if note and time.time() - activity_path().stat().st_mtime < 1800:
            since = time.strftime('%H:%M', time.localtime(note['since']))
            return f'{host.name} is busy since {since}: {note["message"]} Wait for it to finish, then choose the model again.'
    except (OSError, ValueError, KeyError):
        pass
    return f'Another llm operation is active on {host.name}, or the host is unreachable.'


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
            old = json.loads(receipt.read_text())
        except (OSError, ValueError):
            old = None
        if old == {'path': str(path), 'signature': signature}:
            return True
    print(f'Verifying {path.name}...', file=sys.stderr, flush=True)
    with path.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    if digest != spec['sha256']:
        return False
    atomic_json(receipt, {'path': str(path), 'signature': signature})
    return True


def model_path(spec):
    return ENGINE / spec.get('directory', 'qwen3.8-27b') / spec['file']


def model_metadata(spec):
    """Every GGUF is pinned in profiles.json to the revision, size and SHA-256 that were measured."""
    missing = [key for key in ('revision', 'bytes', 'sha256') if key not in spec]
    if missing:
        raise RuntimeError(f'{spec.get("model", spec["file"])} is not pinned in profiles.json (missing {", ".join(missing)}).')
    return spec


def model_url(spec):
    folder = spec['remote_dir'] + '/' if spec.get('remote_dir') else ''
    return f'https://huggingface.co/{spec.get("repository", MANIFEST["repository"])}/resolve/{spec.get("revision", "main")}/{folder}{spec["file"]}'


def reasoning_effort(profile, effort):
    """The model template's name for a reasoning effort (Qwen4 knows xhigh, high, low and off)."""
    return profile.get('reasoning_efforts', {}).get(effort, effort)


def model_files(spec):
    """The model's files: its first GGUF, then the extra shards llama.cpp loads beside it
    (Qwen4's second file holds only its n-gram embedding table)."""
    extra = [{**spec, **shard} for shard in spec.get('shards', [])]
    if any(set(shard) - {'file', 'bytes', 'sha256'} for shard in spec.get('shards', [])):
        raise ValueError('A shard pins only its file, bytes and sha256.')
    return [spec, *extra]


def prepare_model(spec):
    if spec.get('engine') == 'flash-next':
        return flash_profiles().prepare_model(spec)
    spec = model_metadata(spec)
    paths = [prepare_file(part) for part in model_files(spec)]
    return paths[0]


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
    url = model_url(spec)
    if offset < spec['bytes']:
        note_activity(f'Downloading {spec["file"]} ({spec["bytes"] / 1024**3:.1f} GiB, {offset * 100 // spec["bytes"]} % already here)...')
        done = threading.Event()
        follower = threading.Thread(target=follow_download, args=(partial, spec['bytes'], spec['file'], done), daemon=True)
        follower.start()
        try:
            with long_task():
                subprocess.run(['curl', '--fail', '--silent', '--show-error', '--location', '--continue-at', '-', '--retry', '2',
                                '--retry-all-errors', '--connect-timeout', '15', '--speed-time', '60', '--speed-limit', '1024',
                                '--output', str(partial), url], check=True, stdout=sys.stderr)
        finally:
            done.set()
            follower.join()
    if not verified(partial, spec):
        raise RuntimeError(f'Checksum mismatch: {partial}; final model was not installed.')
    partial.replace(path)
    verified(path, spec)
    return str(path)


def server_command(profile):
    if profile.get('engine') == 'flash-next':
        return flash_profiles().command(profile)
    settings = MANIFEST['settings']
    backend = MANIFEST['hosts'][profile['server_host']]['backend']
    depth = profile.get('mtp_depth', settings['mtp_depth'])
    command = [str(ENGINE / f'build-{backend}/bin/llama-server'),
               '--model', str(model_path(profile)), '--alias', 'qwen-desktop-legion',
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
        command += ['--spec-draft-n-max', str(depth),
                    '--spec-draft-p-min', str(profile.get('mtp_p_min', 0.0)),
                    '--cache-type-k-draft', profile.get('draft_cache', settings['cache']), '--cache-type-v-draft', profile.get('draft_cache', settings['cache'])]
    command += ['--batch-size', str(profile.get('batch', settings['batch'])), '--ubatch-size', str(profile.get('microbatch', settings['microbatch'])),
                '--host', '127.0.0.1', '--port', '8080']
    if profile['file'].startswith('Qwen3.8-27B-'):  # its chat template; other families keep their defaults
        command += ['--chat-template-kwargs', '{"reasoning_effort":"medium"}']
    command += ['--ctx-checkpoints', '2', '--cache-ram', '0', '-lv', '4']
    if profile['mode'] == 'legtop':
        command += ['--rpc', MANIFEST['hosts']['legion']['address'] + ':50052',
                    '--device', 'RPC0,Vulkan0', '--split-mode', 'layer',
                    '--tensor-split', profile['tensor_split']]
    elif backend != 'cpu':
        command += ['--device', 'CUDA0' if backend == 'cuda' else 'Vulkan0']
    for key,flag in (('threads','--threads'),('threads_batch','--threads-batch')):
        if key in profile:command += [flag,str(profile[key])]
    cpu_rules=[]
    if profile.get('cpu_ffn_layers'):
        layers=profile['cpu_ffn_layers']
        if any(type(layer) is not int or not 0<=layer<64 for layer in layers):
            raise ValueError('27B CPU FFN layer indices must be integers from 0 to 63.')
        indices='|'.join(str(layer) for layer in sorted(set(layers)))
        cpu_rules.append(r'blk\.('+indices+r')\.ffn_(gate|up|down)\.weight=CPU')
    if profile.get('cpu_output'):cpu_rules.append('output.weight=CPU')
    for name in profile.get('cpu_tensors', []):  # e.g. Qwen4's n-gram table: read from RAM, paged from disk
        if not re.fullmatch(r'[a-z_]+', name):
            raise ValueError('cpu_tensors names a tensor by its plain name.')
        cpu_rules.append(f'{name}=CPU')
    if cpu_rules:command += ['--override-tensor', ','.join(cpu_rules)]
    if 'cpu_moe_layers' in profile:  # an MoE on one GPU: the experts of the first N layers stay in RAM
        layers=profile['cpu_moe_layers']
        if type(layers) is not int or not 0<=layers<=profile.get('layers',0):
            raise ValueError('cpu_moe_layers counts layers of the model, from 0 to its layer count.')
        command += ['--n-cpu-moe', str(layers)]
    if 'moe_cache_mib' in profile:  # a GPU cache of the most used experts among those in RAM
        size=profile['moe_cache_mib']
        if type(size) is not int or size<=0 or not profile.get('cpu_moe_layers'):
            raise ValueError('moe_cache_mib is a positive MiB size for a model with experts in RAM.')
        command += ['--moe-cache-mib', str(size)]
    return command


UNITS = {role: f'x86-64-setup-llm-{role}.service' for role in ('server', 'rpc', 'tunnel')}
SELF = Path(__file__).resolve()


def local_host():
    host = socket.gethostname().split('.')[0]
    if host not in MANIFEST['hosts']:
        raise RuntimeError(f'Unknown host {host!r}; expected one of {", ".join(MANIFEST["hosts"])}.')
    return host


def api(path, body=None, timeout=5):
    request = urllib.request.Request('http://127.0.0.1:8080' + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


def unit_state(role):
    result = subprocess.run(['systemctl', '--user', 'show', UNITS[role],
        '--property=ActiveState,SubState,MainPID'], capture_output=True, text=True, check=True)
    return dict(line.split('=', 1) for line in result.stdout.splitlines() if '=' in line)


def port_busy(port, address='127.0.0.1'):
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((address, port))
            return False
        except OSError:
            return True


def drm_counters(text):
    counters = {}
    for key in ('total-vram', 'resident-vram', 'purgeable-vram', 'total-gtt', 'resident-gtt'):
        aliases = {'total-vram':'memory-vram','total-gtt':'memory-gtt'}
        field = '(?:'+key+'|'+aliases[key]+')' if key in aliases else key
        match = re.search(r'^drm-' + field + r':\s+(\d+)(?:[ \t]+(KiB|MiB|GiB))?', text, re.M)
        if match:
            counters[key] = int(match[1]) * {None:1/1024**2, 'KiB':1/1024, 'MiB':1, 'GiB':1024}[match[2]]
    return counters


def gpu_memory(pid=None):
    result = {}
    amd_devices = list(Path('/sys/class/drm').glob('card*/device')) if local_host() == 'desktop' else []
    amd_devices.sort(key=lambda d: int((d / 'mem_info_vram_total').read_text()) if (d / 'mem_info_vram_total').exists() else 0, reverse=True)
    for device in amd_devices:
        if not (device / 'mem_info_vram_total').exists():
            continue
        total = int((device / 'mem_info_vram_total').read_text()) / 1024**2
        used = int((device / 'mem_info_vram_used').read_text()) / 1024**2
        result['desktop'] = {'used_mib': used, 'free_mib': total - used}
        break
    if shutil.which('nvidia-smi'):
        proc = subprocess.run(['nvidia-smi', '--query-gpu=memory.used,memory.free',
            '--format=csv,noheader,nounits'], capture_output=True, text=True, timeout=10)
        if proc.returncode == 0:
            used, free = map(float, proc.stdout.strip().splitlines()[0].split(','))
            result['legion'] = {'used_mib': used, 'free_mib': free}
    if pid:
        counters = {}; seen = set()
        for fd in Path(f'/proc/{pid}/fdinfo').glob('*'):
            try:
                text = fd.read_text()
            except OSError:
                continue
            client = re.search(r'drm-client-id:\s+(\d+)', text)
            if 'amdgpu' not in text or not client or client[1] in seen:
                continue
            seen.add(client[1])
            for key, value in drm_counters(text).items():
                counters[key] = counters.get(key, 0) + value
        if counters:
            purgeable = counters.get('purgeable-vram', 0)
            counters['spill_mib'] = max(0, counters.get('resident-gtt', 0) - counters.get('total-gtt', 0) - purgeable)
            counters['unresident_mib'] = max(0, counters.get('total-vram', 0) - counters.get('resident-vram', 0) - purgeable)
            result['residency'] = counters
    return result


def wait_nvidia_idle(timeout=60, devices=Path('/sys/bus/pci/devices')):
    """Let existing runtime PM idle the GPU; never alter power policy or apps."""
    for device in sorted(devices.glob('*')):
        try:
            if (device/'vendor').read_text().strip()!='0x10de' or int((device/'class').read_text().strip(),16)>>16!=3:
                continue
            power=device/'power'
            policy=(power/'control').read_text().strip()
            status=(power/'runtime_status').read_text().strip()
        except (OSError,ValueError):
            continue
        start=time.monotonic()
        while policy=='auto' and status in ('active','suspending','resuming') and time.monotonic()-start<timeout:
            time.sleep(min(1,max(0,timeout-(time.monotonic()-start))))
            status=(power/'runtime_status').read_text().strip()
            policy=(power/'control').read_text().strip()
        return {'device':device.name,'policy':policy,'status':status,'waited_s':round(time.monotonic()-start,2)}
    return {'status':'unavailable','waited_s':0}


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
        result = subprocess.run([sys.executable, '-c', probe], capture_output=True,
                                text=True, timeout=15, check=True)
        state = json.loads(result.stdout)
        if state['init'] == 0 and state['enumerate'] == 0 and state['devices'] > 0:
            return
        reason = str(state)
    except (OSError, subprocess.SubprocessError, ValueError, KeyError) as error:
        reason = str(error)
    raise RuntimeError('Legion CUDA GPU is unavailable (' + reason +
                       '). Check the NVIDIA driver/kernel log before retrying; no services were stopped.')


def nvidia_telemetry():
    """Read clock limits for diagnostics without changing GPU policy."""
    if not shutil.which('nvidia-smi'):
        return None
    fields=['pstate','clocks.sm','clocks.mem','temperature.gpu','power.draw','clocks_event_reasons.active']
    try:
        result=subprocess.run(['nvidia-smi','--query-gpu='+','.join(fields),
            '--format=csv,noheader,nounits'],capture_output=True,text=True,timeout=10)
        if result.returncode:
            return None
        values=[value.strip() for value in result.stdout.splitlines()[0].split(',')]
        if len(values)!=len(fields):
            return None
        data=dict(zip(fields,values))
        bits=int(data['clocks_event_reasons.active'],16)
        labels=['idle','application clocks','power cap','hardware slowdown','sync boost',
            'software thermal','hardware thermal','power brake','display clocks','board limit','reliability']
        data['active_limits']=[label for bit,label in enumerate(labels) if bits & (1 << bit)]
        if bits >> len(labels):data['active_limits'].append(hex(bits & ~((1 << len(labels))-1)))
        return data
    except (OSError,subprocess.TimeoutExpired,ValueError,IndexError):
        return None


def watch(payload):
    """systemd owns the process group; fail closed if AMD starts spilling."""
    role, command = payload['role'], payload['command']
    ROOT.mkdir(parents=True, exist_ok=True)
    log = ROOT / f'{role}.log'
    error_path = ROOT / f'{role}-error.json'
    error_path.unlink(missing_ok=True)
    env = os.environ.copy()
    env.pop('GGML_VK_ALLOW_SYSMEM_FALLBACK', None)
    env['LLAMA_CACHE'] = str(ROOT / 'rpc-cache')
    env.update(payload.get('environment', {}))
    if payload.get('allow_host_memory'):
        env.pop('GGML_CUDA_DISABLE_GRAPHS', None)
    if payload.get('disable_cuda_graphs', False):
        env['GGML_CUDA_DISABLE_GRAPHS'] = '1'
    with log.open('w') as output:
        child = subprocess.Popen(command, stdout=output, stderr=subprocess.STDOUT, env=env)
        atomic_json(ROOT / f'{role}-process.json', {'pid': child.pid, 'command': command})
        def terminate(signum, frame):
            if child.poll() is None:
                child.terminate()
        signal.signal(signal.SIGTERM, terminate)
        try:
            while child.poll() is None:
                time.sleep(2)
                if role == 'server' and local_host() == 'desktop' and not payload.get('allow_host_memory'):
                    memory = gpu_memory(child.pid)
                    atomic_json(ROOT / 'memory.json', memory)
                    residency = memory.get('residency', {})
                    if residency.get('spill_mib', 0) > 32:
                        atomic_json(error_path, {'error': 'GPU allocations spilled into system RAM. Choose a smaller context preset or model.', 'memory': memory})
                        child.terminate()
                        try:
                            child.wait(timeout=10)
                        except subprocess.TimeoutExpired:
                            child.kill()
                        return 1
            return child.returncode
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()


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
    """Legion serves a model (its server, or its RPC half of legtop): max-power
    while on mains. With nvidia-powerd (Dynamic Boost) that lets the GPU draw up
    to 140 W instead of 70 W: about twice the decode speed of balanced without it
    (docs/llm-trials/LEGION_POWER_2026_12_01.md). Never blocks a start."""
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


def start_unit(role, command, disable_cuda_graphs=False, profile=None):
    if unit_state(role).get('ActiveState') in ('active', 'activating'):
        raise RuntimeError(f'{UNITS[role]} is already running.')
    profile = profile or {}
    extra = []
    data = {'role': role, 'command': command, 'disable_cuda_graphs': disable_cuda_graphs}
    if profile.get('engine') == 'flash-next' and role in ('server', 'rpc'):
        f = flash_profiles()
        data.update(environment=f.environment(role, profile), allow_host_memory=True)
        extra += ['--property=MemorySwapMax=0', '--property=LimitCORE=0']
        if profile['model'] == 'Q4_K_XL':
            extra += ['--property=MemoryMax=28G']
        if role == 'server' and profile.get('backend','vulkan') == 'vulkan':
            f.trial().enable_amd_high()
            extra += ['--property=ExecStopPost='+shlex.join([sys.executable, f.trial().__file__, 'power-restore'])]
    if role in ('server', 'rpc') and legion_max_power():
        extra += ['--property=ExecStopPost=' + shlex.join([sys.executable, str(SELF), '_power_restore', base64.urlsafe_b64encode(b'{}').decode()])]
    payload = base64.urlsafe_b64encode(json.dumps(data).encode()).decode()
    try:
        subprocess.run(['systemd-run', '--user', '--quiet', '--collect', '--unit=' + UNITS[role],
        '--property=KillMode=control-group', '--property=TimeoutStopSec=15',
        *extra, '/usr/bin/python3', str(SELF), '_watch', payload], check=True)
    except BaseException:
        if profile.get('engine') == 'flash-next' and role == 'server' and profile.get('backend','vulkan') == 'vulkan':
            flash_profiles().trial().restore_amd_power()
        restore_legion_power()
        raise


def check_engine(role, profile=None):
    if profile and profile.get('engine') == 'flash-next':
        if profile.get('single_host'):
            return str(flash_profiles().single_binary(profile))
        f = flash_profiles().trial()
        binary = f.ROOT / ('stage-build-cuda' if role == 'rpc' else 'stage-build-vulkan') / 'bin' / ('ggml-rpc-server' if role == 'rpc' else 'llama-server')
        if not binary.is_file():
            raise RuntimeError('Missing pinned Flash-Next binary: ' + str(binary))
        return str(binary)
    backend = MANIFEST['hosts'][local_host()]['backend']
    name = 'ggml-rpc-server' if role == 'rpc' else 'llama-server'
    binary = ENGINE / f'build-{backend}/bin' / name
    from engine_setup import ensure_engine
    with long_task():
        ensure_engine(ENGINE, backend, host=local_host(), progress=note_activity)
    if not binary.is_file():
        raise RuntimeError(f'Engine build did not provide {binary}.')
    return str(binary)


def update_pi(profile):
    """Pi lists every preset itself and the gateway switches on first use; nothing to publish."""
    return False


def agent(action, data):
    if action == 'flash_directory':
        (flash_profiles().trial().ROOT/'models').mkdir(parents=True,exist_ok=True)
        return True
    if action == 'flash_verify':
        return flash_profiles().verify_transferred_model(data['profile'], data['manifest'])
    if action == 'flash_relay':
        if local_host() != 'desktop':
            raise RuntimeError('Flash download relay must run on desktop.')
        return relay_flash(Host('legion'), data['profile'])
    if action == 'relay':
        if local_host() != 'desktop':
            raise RuntimeError('Download relay must run on desktop.')
        profile = resolve_profile('legion', data['model'])
        relay_model(Host('legion'), profile)
        return True
    if action == 'partial':
        spec = resolve_profile(local_host(), data['model'])
        spec = model_metadata(spec)
        path = model_path(spec).with_suffix('.gguf.partial')
        path.parent.mkdir(parents=True, exist_ok=True)
        offset = path.stat().st_size if path.exists() else 0
        if offset > spec['bytes'] or shutil.disk_usage(path.parent).free < spec['bytes'] - offset + 256 * 1024**2:
            raise RuntimeError('Invalid partial size or insufficient disk space on destination.')
        return {'offset':offset, 'spec':spec}
    if action == 'state':
        path = ROOT / 'active.json'
        return json.loads(path.read_text()) if path.exists() else None
    if action == 'status':
        state = agent('state', {})
        processes = {}
        for role in UNITS:
            unit = unit_state(role)
            error = ROOT / f'{role}-error.json'
            processes[role] = {**unit, 'error': json.loads(error.read_text()) if error.exists() else None}
        return {'host': local_host(), 'profile': state, 'processes': processes, 'memory': gpu_memory(), 'gpu_telemetry':nvidia_telemetry() if local_host()=='legion' else None}
    if action == 'gpu_idle':
        return wait_nvidia_idle(min(60,max(0,int(data.get('timeout',60)))))
    if action == 'ram':
        available = next(int(line.split()[1]) / 1024 for line in Path('/proc/meminfo').read_text().splitlines() if line.startswith('MemAvailable:'))
        return {'available_mib': available}
    if action == 'preflight':
        profile = data.get('profile', {})
        if local_host() == 'legion' and any(role in ('server', 'rpc') for role in data['roles']):
            check_cuda_device()
        for role in data['roles']:
            if role in ('server', 'rpc'):
                check_engine(role, profile)
            port = (50053 if profile.get('engine') == 'flash-next' else 50052) if role == 'rpc' else 8080
            address = MANIFEST['hosts']['legion']['address'] if role == 'rpc' else '127.0.0.1'
            managed_roles = ('rpc',) if role == 'rpc' else ('server', 'tunnel')
            managed = any(unit_state(r).get('ActiveState') in ('active', 'activating') for r in managed_roles)
            if role == 'rpc' and profile.get('engine') == 'flash-next':
                managed = managed or subprocess.run(['systemctl', '--user', 'is-active', '--quiet',
                    'x86-64-setup-flash-next-rpc-trial.service']).returncode == 0
            if port_busy(port, address) and not managed:
                raise RuntimeError(f'Port {address}:{port} belongs to an unmanaged process. Stop it explicitly before starting llm.')
        return True
    if action == 'prepare_engine':
        return flash_profiles().prepare_engine(data['profile'])
    if action == 'prepare':
        spec = data.get('profile') or resolve_profile(data.get('mode',local_host()), data['model'])
        return prepare_model(spec)
    if action == 'idle':
        if data.get('include_trial') and subprocess.run(['systemctl', '--user', 'is-active', '--quiet',
                'x86-64-setup-flash-next-trial.service']).returncode == 0:
            with urllib.request.urlopen('http://127.0.0.1:8081/slots', timeout=5) as response:
                if any(slot.get('is_processing') for slot in json.load(response)):
                    return False
        if unit_state('server').get('ActiveState') != 'active':
            return True
        return not any(slot.get('is_processing') for slot in api('/slots'))
    if action == 'launch':
        role = data['role']; profile = data['profile']
        if role == 'server' and profile.get('engine') != 'flash-next':profile = model_metadata(profile)
        if role == 'server':
            command = server_command(profile)
        elif role == 'rpc':
            flash = profile.get('engine') == 'flash-next'
            command = [check_engine('rpc', profile), '--host', MANIFEST['hosts']['legion']['address'],
                       '--port', '50053' if flash else '50052', '--device', 'CUDA0,CPU' if flash else 'CUDA0', '--cache']
            if flash:command += ['--threads', str(profile.get('rpc_threads',16))]
        elif role == 'tunnel':
            target = MANIFEST['hosts'][profile['server_host']]
            command = ['ssh', '-N', '-o', 'BatchMode=yes', '-o', 'ExitOnForwardFailure=yes',
                '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=3',
                '-o', 'HostName=' + target['address'], '-L', '127.0.0.1:8080:127.0.0.1:8080', target['ssh']]
        else:
            raise ValueError('Unknown role')
        start_unit(role, command, disable_cuda_graphs=(profile.get('cuda_graphs') is False and role in ('server', 'rpc')), profile=profile)
        return True
    if action == 'stop':
        if data.get('include_trial'):
            for unit in ('x86-64-setup-flash-next-trial.service', 'x86-64-setup-flash-next-rpc-trial.service'):
                if subprocess.run(['systemctl', '--user', 'is-active', '--quiet', unit]).returncode == 0:
                    subprocess.run(['systemctl', '--user', 'stop', unit], check=True, stdout=sys.stderr)
        for role in ('tunnel', 'server', 'rpc'):
            if unit_state(role).get('ActiveState') not in ('inactive', None):
                subprocess.run(['systemctl', '--user', 'stop', UNITS[role]], check=True, stdout=sys.stderr, stderr=sys.stderr)
        (ROOT / 'active.json').unlink(missing_ok=True)
        return True
    if action == 'save':
        atomic_json(ROOT / 'active.json', data)
        return update_pi(data) if local_host() == data['client_host'] else False
    if action == 'ready':
        try:
            health = api('/health', timeout=2)
        except OSError:
            return {'health': {'status': 'loading'}}
        process = json.loads((ROOT / 'server-process.json').read_text())
        text = (ROOT / 'server.log').read_text(errors='replace')  # llama.cpp cuts tokens mid-character
        state = agent('state', {})
        flash = any('Qwen3.8-Flash-Next' in arg for arg in process['command'])
        offload = re.search(r'offloaded (\d+)/(\d+) layers to GPU', text)
        gpu = MANIFEST['hosts'][local_host()]['backend'] != 'cpu'
        if not flash and gpu and not (offload and offload[1] == offload[2]):
            raise RuntimeError('Full GPU layer placement has not been confirmed.')
        mem = gpu_memory(process['pid'])
        available = next(int(line.split()[1]) / 1024 for line in Path('/proc/meminfo').read_text().splitlines() if line.startswith('MemAvailable:'))
        return {'health': health, 'memory': mem, 'available_ram_mib': available}
    if action == 'warm':
        flash=data.get('profile',{}).get('engine')=='flash-next'
        content='Reply with exactly: READY'
        if flash:
            # Allocate a complete prefill batch before measuring application headroom.
            text=''.join(f'Entry {i}: validate request {i}, update item {i*7}, and check retries.\n' for i in range(100))
            token_ids=api('/tokenize',{'content':text},timeout=15)['tokens'][:512]
            content=api('/detokenize',{'tokens':token_ids},timeout=15)['content']+'\nReply with exactly: READY'
        return api('/v1/chat/completions', {'model':'qwen-desktop-legion',
            'messages':[{'role':'user','content':content}], 'max_tokens':16,'cache_prompt':False,
            'temperature':0, 'chat_template_kwargs':{'enable_thinking':False,
            'reasoning_effort':reasoning_effort(data.get('profile',{}),'none')}}, timeout=240 if flash else 60)
    if action == 'log':
        role=data.get('role','server')
        if role not in ('server','rpc'):raise ValueError('Unknown log role')
        path=ROOT/(role+'.log')
        return path.read_text()[-100000:] if path.exists() else ''
    if action == 'cuda_check':
        check_cuda_device()
        return True
    raise ValueError('Unknown agent operation')


class Host:
    def __init__(self, name):
        self.name = name
        self.local = name == local_host()
        self.script = SELF
        self.ssh = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8',
                    '-o', 'HostName=' + MANIFEST['hosts'][name]['address'], MANIFEST['hosts'][name]['ssh']]
        if not self.local:
            # Immutable bundles avoid rewriting code used by a running server.
            assets = ('llm.py', 'profiles.json', 'engine_setup.py', 'flash_profiles.py',
                      'flash_next_trial.py', 'stage_rpc/build.py', 'stage_rpc/ggml-stage-v1.patch',
                      'stage_rpc/smoke.cpp', 'stage_rpc/stage_codec_smoke.cpp', 'stage_rpc/vulkan_staging_smoke.cpp')
            files = {name: (SELF.parent/name).read_text() for name in assets}
            version = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()[:16]
            folder = ROOT / 'launchers' / version
            self.script = folder / 'llm.py'
            installer = "import json,sys; from pathlib import Path; d=json.load(sys.stdin); p=Path(d['folder']); p.mkdir(parents=True,exist_ok=True); [((p/k).parent.mkdir(parents=True,exist_ok=True),(p/k).write_text(v)) for k,v in d['files'].items() if not (p/k).exists()]"
            subprocess.run(self.ssh + [shlex.join(['python3', '-c', installer])],
                input=json.dumps({'folder':str(folder),'files':files}), text=True, check=True)

    def command(self, operation, data):
        payload = base64.urlsafe_b64encode(json.dumps(data).encode()).decode()
        args = ['python3', str(self.script), operation, payload]
        return args if self.local else self.ssh + [shlex.join(args)]

    def call(self, action, data=None, timeout=60):
        result = subprocess.run(self.command('_agent', {'action':action,'data':data or {}}),
            text=True, stdout=subprocess.PIPE, check=True, timeout=timeout)
        return json.loads(result.stdout)

    @contextlib.contextmanager
    def lock(self):
        proc = subprocess.Popen(self.command('_lock', {}), stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            ready, _, _ = select.select([proc.stdout], [], [], 15)
            if not ready or proc.stdout.readline().strip() != 'LOCKED':
                raise RuntimeError(busy_message(self))
            yield
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(timeout=5)


def receive_model(data):
    spec = model_metadata(resolve_profile(local_host(), data['model']))
    path = model_path(spec)
    if path.exists():
        raise RuntimeError('Destination model already exists; refusing to overwrite.')
    partial = path.with_suffix('.gguf.partial')
    offset = partial.stat().st_size if partial.exists() else 0
    if offset != data['offset']:
        raise RuntimeError('Partial changed during transfer; retry.')
    with partial.open('ab') as out:
        remaining = spec['bytes'] - offset
        while remaining:
            chunk = sys.stdin.buffer.read(min(4 * 1024**2, remaining))
            if not chunk:
                raise RuntimeError('Transfer interrupted; partial retained for resume.')
            out.write(chunk)
            remaining -= len(chunk)
        if sys.stdin.buffer.read(1):
            raise RuntimeError('Transfer larger than manifest; refusing to install.')
    if not verified(partial, spec):
        raise RuntimeError('Transferred model checksum mismatch; partial retained.')
    partial.replace(path)
    verified(path, spec)


def relay_flash(host, profile):
    f=flash_profiles()
    f.prepare_model(profile)
    manifest=json.loads(f.trial().model_manifest(profile['model']).read_text())
    host.call('flash_directory')
    paths=[str(f.trial().ROOT/'models'/('UD-'+profile['model'])),str(f.trial().ROOT/'models/MTP')]
    subprocess.run(['rsync','-a','--partial','-e',shlex.join(host.ssh[:-1]),*paths,
        host.ssh[-1]+':'+str(f.trial().ROOT/'models/')],check=True,stdout=sys.stderr)
    return host.call('flash_verify',{'profile':profile,'manifest':manifest},timeout=None)


def relay_model(host, profile):
    profile = model_metadata(profile)
    info = host.call('partial', {'model':profile['model']})
    profile.update(info['spec'])
    offset = info['offset']
    source = model_path(profile)
    if verified(source, profile):
        stream = source.open('rb')
        stream.seek(offset)
    else:
        url = model_url(profile)
        request = urllib.request.Request(url, headers={'Range':f'bytes={offset}-'} if offset else {})
        stream = urllib.request.urlopen(request, timeout=30)
        if offset and (stream.status != 206 or not stream.headers.get('Content-Range','').startswith(f'bytes {offset}-')):
            stream.close()
            raise RuntimeError('Download server did not honor resume range; partial retained.')
    with stream:
        process = subprocess.Popen(host.command('_receive', {'model':profile['model'],'offset':offset}), stdin=subprocess.PIPE)
        last_report = time.monotonic()
        transferred = offset
        try:
            while chunk := stream.read(4 * 1024**2):
                process.stdin.write(chunk)
                transferred += len(chunk)
                if time.monotonic() - last_report > 2:
                    print(f'Transfer to Legion: {transferred / profile["bytes"]:.1%}', file=sys.stderr, flush=True)
                    last_report = time.monotonic()
            process.stdin.close()
            if process.wait() != 0:
                raise RuntimeError('Transfer verification failed on Legion.')
        finally:
            if process.poll() is None:
                process.stdin.close()
                process.terminate()
                process.wait(timeout=15)


def run_start(profile):
    caller = local_host()
    profile['client_host'] = caller
    previous = agent('state', {})
    names = {caller, profile['server_host']}
    if profile['mode'] == 'legtop':
        names.add('legion')
    if previous:
        names.update(previous['hosts'])
    hosts = {name:Host(name) for name in sorted(names)}
    roles = {name:[] for name in names}
    roles[profile['server_host']].append('server')
    if profile['mode'] == 'legtop':
        roles['legion'].append('rpc')
    if caller != profile['server_host']:
        roles[caller].append('tunnel')
    with contextlib.ExitStack() as stack:
        for host in hosts.values():
            stack.enter_context(host.lock())
        for host in hosts.values():
            current = host.call('state')
            if current and set(current['hosts']) - names:
                raise RuntimeError('The active profile changed during startup. Retry this command; nothing was stopped.')
        for name, host in hosts.items():
            if name == profile['server_host'] and profile.get('engine') == 'flash-next':
                host.call('prepare_engine', {'profile':profile}, timeout=None)
        for name, host in hosts.items():
            host.call('preflight', {'roles':roles[name], 'profile':profile}, timeout=None)
        print('Checking model files on ' + profile['server_host'] + '...', flush=True)
        try:
            hosts[profile['server_host']].call('prepare', {'model':profile['model'],'mode':profile['mode'],'profile':profile}, timeout=None)
        except subprocess.CalledProcessError:
            if profile['server_host'] != 'legion':
                raise
            print('Legion preparation failed; trying the verified desktop download relay...', flush=True)
            if profile.get('engine') == 'flash-next':
                if caller == 'desktop':
                    relay_flash(hosts['legion'],profile)
                else:
                    Host('desktop').call('flash_relay',{'profile':profile},timeout=None)
            elif caller == 'desktop':
                relay_model(hosts['legion'], profile)
            else:
                Host('desktop').call('relay', {'model':profile['model']}, timeout=None)
        deadline = time.monotonic() + 300
        while not all(h.call('idle', {'include_trial':profile['mode']=='legtop'}) for h in hosts.values()):
            if time.monotonic() > deadline:
                raise RuntimeError('Existing request is still running; no profile switch was made.')
            print('Waiting for the current generation to finish...', flush=True)
            time.sleep(5)
        for host in hosts.values():
            host.call('stop', {'include_trial':profile['mode']=='legtop'})
        if any(role in roles.get('legion',[]) for role in ('server','rpc')):
            print('Allowing Legion GPU runtime idle before loading (up to 60 seconds)...',flush=True)
            idle=hosts['legion'].call('gpu_idle',{'timeout':60},timeout=75)
            print(f'Legion GPU: {idle["status"]} after {idle["waited_s"]:.0f}s; existing power policy retained.',flush=True)
        profile['hosts'] = sorted(name for name in names if roles[name])
        print(f'{preset_label(profile)}: MTP{profile.get("mtp_depth",2)}, {cache_label(profile)}, text only.', flush=True)
        try:
            if profile['mode'] == 'legtop':
                hosts['legion'].call('launch', {'role':'rpc','profile':profile})
                time.sleep(2)
            server = hosts[profile['server_host']]
            server.call('launch', {'role':'server','profile':profile})
            deadline = time.monotonic() + (600 if profile.get('engine') == 'flash-next' else 240)
            next_report = time.monotonic() + 10
            while True:
                try:
                    ready = server.call('ready', timeout=10)
                    if ready['health'].get('status') == 'ok':
                        break
                except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                    pass
                status = server.call('status')
                if status['processes']['server'].get('ActiveState') in ('failed','inactive'):
                    raise RuntimeError('Server exited: ' + server.call('log'))
                if time.monotonic() > deadline:
                    raise RuntimeError('Server did not become ready within its startup deadline.')
                if time.monotonic() >= next_report:
                    print('Waiting for model loading and configured placement...', flush=True)
                    next_report = time.monotonic() + 10
                time.sleep(2)
            if profile.get('engine')=='flash-next':
                print('Warming a full prefill batch before checking application headroom...',flush=True)
            server.call('warm', {'profile':profile}, timeout=255 if profile.get('engine')=='flash-next' else 75)
            ready = server.call('ready')
            residency = ready.get('memory', {}).get('residency', {})
            if not profile.get('allow_host_memory') and profile['server_host'] == 'desktop' and (residency.get('total-vram', 0) <= 0 or residency.get('spill_mib', 0) > 32):
                raise RuntimeError('Full GPU residency could not be verified. Choose a smaller context preset or model and inspect server.log.')
            for name in profile['hosts']:
                if name == caller and caller != profile['server_host']:
                    hosts[name].call('launch', {'role':'tunnel','profile':profile})
                memory = hosts[name].call('status')['memory']
                # Unified memory (Deck APU, MacBook CPU): the RAM reserve below is the margin.
                if roles[name] and ('server' in roles[name] or 'rpc' in roles[name]) and not MANIFEST['hosts'][name].get('unified_memory'):
                    gpu = memory.get(name)
                    unresident = residency.get('unresident_mib', 0) if name == 'desktop' else 0
                    reserve = vram_reserve(profile, name)
                    raw_free = (gpu or {}).get('free_mib', 0)
                    effective_free = raw_free - (0 if profile.get('allow_gpu_paging') else unresident)
                    if not gpu or effective_free < reserve:
                        raise RuntimeError(f'{name}: insufficient free VRAM ({effective_free:.0f} MiB free after pending GPU allocations; {raw_free:.0f} MiB raw free, {unresident:.0f} MiB unresident, {reserve} MiB required). Choose a smaller context preset or model; no automatic fallback was applied.')
            for _ in range(20):
                try:
                    if api('/health')['status'] == 'ok':
                        break
                except OSError:
                    pass
                time.sleep(1)
            else:
                raise RuntimeError('Local API tunnel did not become ready.')
            actual = api('/props')['default_generation_settings']['n_ctx']
            if actual != profile['context']:
                raise RuntimeError(f'Server context {actual} does not match requested {profile["context"]}.')
            if profile.get('reserve_ram_mib') or profile.get('reserve_ram_mib_by_host'):
                for name in profile['hosts']:
                    memory = hosts[name].call('ram')
                    workspace=profile.get('prefill_ram_mib',{}).get(name,0)
                    required=ram_reserve(profile,name)+workspace
                    if memory['available_mib'] < required:
                        raise RuntimeError(f'{name}: insufficient application RAM headroom ({memory["available_mib"]:.0f} MiB available; {required} MiB needed including {workspace} MiB of prefill workspace).')
            for name in profile['hosts']:
                hosts[name].call('save', profile)
            print('Ready: http://127.0.0.1:8080/ — Pi selects presets from /model and switches on its first message.', flush=True)
        except BaseException:
            for host in hosts.values():
                try:
                    host.call('stop')
                except Exception as error:
                    print(f'Cleanup on {host.name}: {error}', file=sys.stderr)
            raise


def run_stop():
    state = agent('state', {})
    names = state['hosts'] if state else [local_host()]
    hosts = [Host(name) for name in sorted(names)]
    with contextlib.ExitStack() as stack:
        for host in hosts:
            stack.enter_context(host.lock())
        if not all(host.call('idle') for host in hosts):
            raise RuntimeError('A generation is active; finish it before stopping.')
        for host in hosts:
            host.call('stop')
    print('Stopped managed LLM processes.')


def run_status():
    state = agent('state', {})
    names = state['hosts'] if state else [local_host()]
    if state:
        print(f'{preset_label(state)} / MTP{state.get("mtp_depth",2)} / {cache_label(state)}')
    else:
        print('No active managed profile.')
    for name in names:
        try:
            status = Host(name).call('status')
            print(f'{name}: ' + ', '.join(f'{r}={v.get("ActiveState", "unknown")}' for r,v in status['processes'].items()))
            telemetry=status.get('gpu_telemetry')
            if telemetry:
                print(f'  NVIDIA: {telemetry["pstate"]}, SM {telemetry["clocks.sm"]} MHz, memory {telemetry["clocks.mem"]} MHz; clock limits: '+(', '.join(telemetry['active_limits']) or 'none'))
            for gpu, memory in status['memory'].items():
                if 'used_mib' in memory:
                    print(f'  {gpu} VRAM: {memory["used_mib"]:.0f} MiB used, {memory["free_mib"]:.0f} MiB free')
            for role, process in status['processes'].items():
                if process.get('error'):
                    print(f'  {role}: {process["error"]["error"]}')
        except Exception as error:
            print(f'{name}: unavailable ({error})')


def profile_groups():
    """Presets this host can start, per machine, fastest first; unmeasured presets last."""
    groups=[]
    try:modes=visible_modes(local_host())
    except RuntimeError:modes=list(MANIFEST['profiles'])
    for mode in modes:
        spec=MANIFEST['profiles'][mode]
        rows=[]
        for name,(model,size) in named_presets(mode).items():
            variant=resolve_profile(mode,name)
            validation=spec.get('context_tuning',{}).get(model,{}).get(str(size),{}).get('validation',{})
            speed,_=measured_speed_summary(validation)
            rows.append({'name':name,'mode':mode,'model':MODEL_NAMES[mode][model],'context':variant['context'],
                         'mtp':variant.get('mtp_depth',MANIFEST['settings']['mtp_depth']),
                         'tps':speed if math.isfinite(speed) else None,
                         'engine':variant.get('engine'),
                         # Pi's thinking levels in this model's template names (the gateway translates).
                         'reasoning_efforts':variant.get('reasoning_efforts',{})})
        groups.append(sorted(rows,key=lambda row:-(row['tps'] if row['tps'] is not None else -math.inf)))
    return groups


def main():
    if len(sys.argv) > 1 and sys.argv[1].startswith('_'):
        operation = sys.argv[1]
        payload = json.loads(base64.urlsafe_b64decode(sys.argv[2]))
        if operation == '_agent':
            print(json.dumps(agent(payload['action'], payload['data'])))
        elif operation == '_receive':
            receive_model(payload)
        elif operation == '_watch':
            sys.exit(watch(payload))
        elif operation == '_power_restore':
            restore_legion_power()
        elif operation == '_lock':
            ROOT.mkdir(parents=True, exist_ok=True)
            with (ROOT / 'control.lock').open('w') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                print('LOCKED', flush=True)
                sys.stdin.read()
        else:
            raise ValueError('Unknown internal operation')
        return
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    start = commands.add_parser('start', help='Prepare missing files and start a profile')
    start.add_argument('preset', type=start_profile, metavar='PRESET', help='Required preset, e.g. 3.8_27b-iq3xxs-128k. Run llm.py profiles for choices.')
    start.add_argument('--dry-run', action='store_true', help='Show resolved settings without downloading or starting')
    listing = commands.add_parser('profiles', help='List available model/context presets')
    listing.add_argument('--json', action='store_true', help='Machine-readable list used by Pi')
    commands.add_parser('current', help='Print the running preset name, if any')
    commands.add_parser('update', help='Rebuild the pinned, tested llama.cpp revision')
    commands.add_parser('stop', help='Stop the managed profile')
    commands.add_parser('status', help='Show processes and VRAM on participating hosts')
    args = parser.parse_args()
    if args.action == 'update':
        if any(unit_state(role).get('ActiveState') in ('active','activating') for role in UNITS):
            raise RuntimeError('Run llm.py stop before updating this host.')
        from engine_setup import ensure_engine
        with Host(local_host()).lock():
            with long_task():
                ensure_engine(ENGINE, MANIFEST['hosts'][local_host()]['backend'], update=True, host=local_host(), progress=note_activity)
        return
    if args.action == 'stop':
        return run_stop()
    if args.action == 'status':
        return run_status()
    if args.action == 'current':
        state = agent('state', {})
        if state:
            print(preset_label(state))
        return
    if args.action == 'profiles':
        groups=profile_groups()
        if args.json:
            print(json.dumps([row for rows in groups for row in rows]))
            return
        header=f'  {"tok/s":5} {"name":26} mtp'
        print(header)
        print('-'*len(header))
        for index,rows in enumerate(groups):
            if index:
                print('-'*len(header))
            for row in rows:
                label=f'~{row["tps"]:.0f}' if row['tps'] is not None else '?'
                print(f'  {label:5} {row["name"]:26} {row["mtp"]}')
        return
    profile = args.preset
    if args.dry_run:
        print(json.dumps({'profile': profile, 'command': server_command(profile)}, indent=2))
        return
    run_start(profile)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as error:
        print(f'llm: {error}', file=sys.stderr)
        sys.exit(1)
