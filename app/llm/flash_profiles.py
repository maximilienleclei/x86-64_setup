"""Pinned Flash-Next profiles shared by the installed LLM controller."""
import contextlib
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

_trial = None


def trial():
    global _trial
    if _trial is None:
        spec = importlib.util.spec_from_file_location('managed_flash_trial', Path(__file__).with_name('flash_next_trial.py'))
        _trial = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_trial)
    return _trial


def is_flash(profile):
    return profile.get('engine') == 'flash-next'


def command(profile):
    f = trial()
    placement = profile['placement']
    args = f.server_command(profile['context'], draft_tokens=3, engine='stage', placement='hybrid',
        gpu_expert_layers=tuple(placement['gpu_expert_layers']), quant=profile['model'],
        cpu_expert_down_layers=tuple(placement.get('cpu_expert_down_layers', [])),
        local_expert_layers=tuple(placement.get('local_expert_layers', [])), ctx_checkpoints=2)
    args[args.index('--port') + 1] = '8080'
    args[args.index('--alias') + 1] = 'qwen-desktop-legion'
    return args


def model_ready(profile):
    f = trial()
    path = f.model_manifest(profile['model'])
    if not path.exists():
        return False
    manifest = json.loads(path.read_text())
    if manifest.get('revision') != f.MODEL_REVISION or manifest.get('repo') != f.MODEL_REPOSITORY:
        return False
    for entry in manifest['files']:
        model = f.ROOT / 'models' / entry['rfilename']
        receipt = model.with_suffix('.verified.json')
        if not model.exists() or model.stat().st_size != entry['size'] or not receipt.exists():
            return False
        saved = json.loads(receipt.read_text())
        if saved.get('sha256') != entry['lfs']['sha256'] or saved.get('mtime_ns') != model.stat().st_mtime_ns:
            return False
    return True


def prepare_model(profile):
    if not model_ready(profile):
        with contextlib.redirect_stdout(sys.stderr):
            trial().fetch_model(profile['model'])
    if not model_ready(profile):
        raise RuntimeError('Flash-Next artifact verification failed.')
    return command(profile)[2]


def prepare_engine(profile):
    """Build only when missing; never substitute another engine revision."""
    f = trial()
    receipt_path = f.ROOT / 'stage-build.json'
    patch = Path(__file__).with_name('stage_rpc') / 'ggml-stage-v1.patch'
    if not receipt_path.exists():
        subprocess.run([sys.executable, str(Path(f.__file__)), 'prepare', '--quant', profile['model']],
                       check=True, stdout=sys.stderr)
        subprocess.run([sys.executable, str(patch.with_name('build.py')), '--reuse-cuda'],
                       check=True, stdout=sys.stderr)
    receipt = json.loads(receipt_path.read_text())
    if receipt['base_revision'] != f.SOURCE_REVISION or receipt['protocol'] != 78 or receipt['patch_sha256'] != hashlib.sha256(patch.read_bytes()).hexdigest():
        raise RuntimeError('Flash-Next engine receipt differs from the pinned build; preserve it before rebuilding.')
    for name, digest in {str(f.ROOT/'stage-build-vulkan/bin/llama-server'): receipt['server_sha256'],
                         **{str(f.ROOT/'stage-build-vulkan/bin'/name): digest for name, digest in receipt['local_libraries'].items()}}.items():
        with Path(name).open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != digest:
                raise RuntimeError('Flash-Next engine checksum mismatch: ' + name)
    code = "import hashlib,json; from pathlib import Path; d=json.loads(" + repr(json.dumps({
        str(f.ROOT/'stage-build-cuda/bin/ggml-rpc-server'): receipt['rpc_sha256'],
        str(f.ROOT/('build-cuda' if receipt.get('reuse_cuda') else 'stage-build-cuda')/'bin/libggml-cuda.so.0'): receipt['cuda_sha256']})) + "); print(json.dumps({p:hashlib.file_digest(Path(p).open('rb'),'sha256').hexdigest()==h for p,h in d.items()}))"
    checked = json.loads(f.remote(['python3', '-c', code], capture_output=True, text=True).stdout)
    if not all(checked.values()):
        raise RuntimeError('Legion Flash-Next binary checksum mismatch.')
    return True


def environment(role):
    values = {'GGML_RPC_LOCAL_COPY': '1', 'LLAMA_CACHE': str(trial().ROOT/'cache')}
    if role == 'server':
        values.update(GGML_RPC_STAGE='1', GGML_RPC_STAGE_TRACE='1', GGML_RPC_STAGE_COMPRESS='1')
    return values
