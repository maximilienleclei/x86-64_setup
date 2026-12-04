"""Pinned Flash-Next profiles shared by the installed LLM controller."""
import contextlib
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import time
import re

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


def batch_settings(args, profile):
    for key, flag in (('batch', '--batch-size'), ('microbatch', '--ubatch-size')):
        if key in profile:
            args[args.index(flag)+1]=str(profile[key])
    return args


def command(profile):
    f = trial()
    placement = profile['placement']
    if profile.get('single_host'):
        if placement.get('local_expert_down_layers') or placement.get('remote_expert_down_layers'):
            raise ValueError('Expert-down host overrides require legtop.')
        device = 'CUDA0' if profile['backend']=='cuda' else 'Vulkan0'
        threads = profile.get('threads',16 if profile['backend']=='cuda' else 8)
        args = f.server_command(profile['context'], draft_tokens=profile.get('mtp_depth',3), output_device=device,
            engine='stage', cpu_ops=True, threads=threads, threads_batch=profile.get('threads_batch',threads), ctx_checkpoints=2,
            quant=profile['model'])
        args[0] = str(single_binary(profile))
        for flag in ('--rpc', '--tensor-split', '--split-mode'):
            index=args.index(flag);del args[index:index+2]
        args[args.index('--device')+1] = device
        args[args.index('--spec-draft-device')+1] = device
        args[args.index('--spec-draft-p-min')+1] = str(profile.get('mtp_p_min',0.0))
        args[args.index('--n-gpu-layers')+1] = '99'
        cpu_count=48-placement['gpu_expert_layers']
        overrides=['output.weight='+('CPU' if profile.get('cpu_output') else device)]
        if cpu_count:
            indices='|'.join(map(str,range(cpu_count)))
            overrides.append(r'blk\.('+indices+r')\.ffn_(gate_up|gate|up|down)_exps\.weight=CPU')
        down_layers=placement.get('cpu_expert_down_layers',[])
        if any(type(layer) is not int or not cpu_count<=layer<48 for layer in down_layers):
            raise ValueError('Standalone expert-down overrides must select GPU expert layers.')
        for layer in sorted(set(down_layers)):
            overrides.append(r'blk\.'+str(layer)+r'\.ffn_down_exps\.weight=CPU')
        args[args.index('--override-tensor')+1]=','.join(overrides)
        args[args.index('--port')+1]='8080'
        args[args.index('--alias')+1]='qwen-desktop-legion'
        if profile.get('draft_cache'):
            args += ['--cache-type-k-draft',profile['draft_cache'],'--cache-type-v-draft',profile['draft_cache']]
        return batch_settings(args, profile)
    args = f.server_command(profile['context'], draft_tokens=profile.get('mtp_depth',3), engine='stage', placement='hybrid',
        output_device='CPU' if profile.get('cpu_output') else 'Vulkan0',
        gpu_expert_layers=tuple(placement['gpu_expert_layers']), quant=profile['model'],
        cpu_expert_down_layers=tuple(placement.get('cpu_expert_down_layers', [])),
        local_expert_layers=tuple(placement.get('local_expert_layers', [])), layer_boundary=placement.get('layer_boundary',25), ctx_checkpoints=2,
        threads=profile.get('threads',8), threads_batch=profile.get('threads_batch',8))
    args[args.index('--port') + 1] = '8080'
    args[args.index('--alias') + 1] = 'qwen-desktop-legion'
    args[args.index('--spec-draft-p-min')+1] = str(profile.get('mtp_p_min',0.0))
    # CPU projections can change host without relocating the gate/up weights.
    # First-match precedence is required to override the owning CPU's rule.
    down=set(placement.get('cpu_expert_down_layers',[]))
    local=set(placement.get('local_expert_down_layers',[]))
    remote=set(placement.get('remote_expert_down_layers',[]))
    boundary=placement.get('layer_boundary',25)
    if (local & remote or not local <= down or not remote <= down
            or any(type(i) is not int or not boundary<=i<48 for i in local)
            or any(type(i) is not int or not 0<=i<boundary for i in remote)):
        raise ValueError('Expert-down host overrides must select CPU down projections on the other host.')
    rules=[]
    for layers,target in ((local,'CPU'),(remote,'RPC1[10.42.0.2:50053]')):
        if layers:
            indices='|'.join(map(str,sorted(layers)))
            rules.append(r'blk\.('+indices+r')\.ffn_down_exps\.weight='+target)
    if rules:
        index=args.index('--override-tensor')+1
        args[index]=','.join(rules)+','+args[index]
    if placement.get('remote_expert_layers'):
        indices='|'.join(str(layer) for layer in placement['remote_expert_layers'])
        rule=r'blk\.('+indices+r')\.ffn_(gate_up|gate|up|down)_exps\.weight=RPC1[10.42.0.2:50053]'
        index=args.index('--override-tensor')+1
        args[index]=rule+','+args[index]
    if profile.get('draft_cache'):
        args += ['--cache-type-k-draft',profile['draft_cache'],'--cache-type-v-draft',profile['draft_cache']]
    return batch_settings(args, profile)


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
    if profile.get('single_host'):
        return prepare_single_engine(profile)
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


def environment(role, profile=None):
    values = {'GGML_RPC_LOCAL_COPY': '1', 'LLAMA_CACHE': str(trial().ROOT/'cache')}
    if role == 'server':
        enabled='0' if (profile or {}).get('single_host') else '1'
        values.update(GGML_RPC_STAGE=enabled, GGML_RPC_STAGE_TRACE=enabled, GGML_RPC_STAGE_COMPRESS=enabled)
    return values


def single_binary(profile):
    f=trial()
    if profile['backend']=='vulkan' and (f.ROOT/'stage-build.json').exists():
        return f.ROOT/'stage-build-vulkan/bin/llama-server'
    return f.ROOT/('single-build-'+profile['backend'])/'bin/llama-server'


def record_single_engine(profile):
    """Record the pinned native build and the actual model-library dependencies."""
    f=trial();binary=single_binary(profile)
    libraries={}
    for line in subprocess.check_output(['ldd',str(binary)],text=True).splitlines():
        match=re.search(r'=>\s+(/\S+)',line)
        if match and match[1].startswith(str(f.ROOT)):
            with Path(match[1]).open('rb') as stream:libraries[match[1]]=hashlib.file_digest(stream,'sha256').hexdigest()
    with binary.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
    receipt={'base_revision':f.SOURCE_REVISION,'patch_sha256':hashlib.sha256((Path(__file__).parent/'stage_rpc/ggml-stage-v1.patch').read_bytes()).hexdigest(),
        'binary':str(binary),'server_sha256':digest,'libraries':libraries}
    path=f.ROOT/('single-engine-'+profile['backend']+'.json')
    path.write_text(json.dumps(receipt,indent=2)+'\n')
    return receipt


def prepare_single_engine(profile):
    f=trial();backend=profile['backend']
    patch=Path(__file__).parent/'stage_rpc/ggml-stage-v1.patch'
    patch_hash=hashlib.sha256(patch.read_bytes()).hexdigest()
    receipt=f.ROOT/('single-engine-'+backend+'.json')
    if backend=='vulkan' and (f.ROOT/'stage-build.json').exists():
        old=json.loads((f.ROOT/'stage-build.json').read_text())
        if old['base_revision']!=f.SOURCE_REVISION or old['patch_sha256']!=patch_hash:
            raise RuntimeError('Local Vulkan stage build does not match the pinned source.')
        expected={str(f.ROOT/'stage-build-vulkan/bin/llama-server'):old['server_sha256'],
            **{str(f.ROOT/'stage-build-vulkan/bin'/name):digest for name,digest in old['local_libraries'].items()}}
        for name,digest in expected.items():
            with Path(name).open('rb') as stream:
                if hashlib.file_digest(stream,'sha256').hexdigest()!=digest:raise RuntimeError('Vulkan binary checksum mismatch: '+name)
        return True
    if receipt.exists():
        data=json.loads(receipt.read_text())
        if data['base_revision']!=f.SOURCE_REVISION or data['patch_sha256']!=patch_hash:
            raise RuntimeError('Native Flash-Next receipt differs from the configured source.')
        for name,digest in {data['binary']:data['server_sha256'],**data['libraries']}.items():
            with Path(name).open('rb') as stream:
                if hashlib.file_digest(stream,'sha256').hexdigest()!=digest:raise RuntimeError('Native binary checksum mismatch: '+name)
        return True
    source=f.ROOT/'single-source'
    def run(args):subprocess.run(list(map(str,args)),check=True,stdout=sys.stderr)
    if not source.exists():
        run(['git','clone','--depth','1','--branch','qwen4exp/mtp','https://github.com/danielhanchen/llama.cpp.git',source])
    if subprocess.check_output(['git','-C',str(source),'rev-parse','HEAD'],text=True).strip()!=f.SOURCE_REVISION:
        if subprocess.check_output(['git','-C',str(source),'status','--porcelain'],text=True).strip():raise RuntimeError('Native source has local changes; preserve them before rebuilding.')
        run(['git','-C',source,'fetch','--depth','1','origin',f.SOURCE_REVISION]);run(['git','-C',source,'checkout','--detach',f.SOURCE_REVISION])
    current=subprocess.check_output(['git','-C',str(source),'diff','--binary','HEAD'])
    if not current:run(['git','-C',source,'apply','--index',patch])
    elif current!=patch.read_bytes():raise RuntimeError('Native source differs from the recorded patch.')
    build=f.ROOT/('single-build-'+backend)
    if build.exists():build.rename(build.with_name(build.name+'.previous-'+str(time.time_ns())))
    options=['-G','Ninja','-DCMAKE_BUILD_TYPE=Release','-DGGML_RPC=ON','-DGGML_OPENMP=ON',
        '-DLLAMA_BUILD_TESTS=OFF','-DLLAMA_BUILD_EXAMPLES=OFF','-DLLAMA_BUILD_UI=OFF','-DLLAMA_USE_PREBUILT_UI=OFF','-DLLAMA_BUILD_MTMD=OFF']
    if backend=='vulkan':options+=['-DGGML_VULKAN=ON','-DGGML_CUDA=OFF']
    else:
        prebuilt=f.ROOT/'build-cuda/bin/libggml-cuda.so.0'
        # Optional verified reuse of this system's already-built, same-revision CUDA kernels.
        expected='c77f54340d5fffea58e2f9150e37d90e6993d7c5766b10ab18c8f5d6b30372a5'
        reusable=False
        if prebuilt.exists():
            with prebuilt.open('rb') as stream:reusable=hashlib.file_digest(stream,'sha256').hexdigest()==expected
        if reusable:options+=['-DGGML_CUDA=OFF','-DGGML_STAGE_PREBUILT_CUDA='+str(prebuilt)]
        else:options+=['-DGGML_CUDA=ON','-DCMAKE_CUDA_COMPILER=/opt/cuda/bin/nvcc','-DCMAKE_CUDA_ARCHITECTURES=120a-real']
    run(['cmake','-S',source,'-B',build,*options]);run(['cmake','--build',build,'--parallel','2','--target','llama-server'])
    record_single_engine(profile)
    return True


def verify_transferred_model(profile, manifest):
    f=trial()
    if manifest.get('repo')!=f.MODEL_REPOSITORY or manifest.get('revision')!=f.MODEL_REVISION:
        raise RuntimeError('Transferred model does not match the pinned repository revision.')
    # Select expected paths from the quant, never trust arbitrary transfer paths.
    expected={f'UD-{profile["model"]}/Qwen3.8-Flash-Next-UD-{profile["model"]}-{i:05}-of-{f.MODEL_SHARDS[profile["model"]]:05}.gguf'
        for i in range(1,f.MODEL_SHARDS[profile['model']]+1)}
    expected.add('MTP/mtp-Qwen3.8-Flash-Next-shared-Q4_K_M.gguf')
    if {entry['rfilename'] for entry in manifest['files']}!=expected:
        raise RuntimeError('Unexpected transferred shard paths.')
    for entry in manifest['files']:
        path=f.ROOT/'models'/entry['rfilename']
        with path.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
        if path.stat().st_size!=entry['size'] or digest!=entry['lfs']['sha256']:
            raise RuntimeError('Transferred shard checksum mismatch: '+str(path))
        path.with_suffix('.verified.json').write_text(json.dumps({'sha256':digest,'size':entry['size'],
            'revision':f.MODEL_REVISION,'mtime_ns':path.stat().st_mtime_ns})+'\n')
    f.model_manifest(profile['model']).write_text(json.dumps(manifest,indent=2)+'\n')
    return True
