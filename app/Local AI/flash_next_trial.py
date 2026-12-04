#!/usr/bin/env python3
"""Disposable Flash-Next/MTP hardware trial; does not change Qwen profiles."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shlex
import socket
import subprocess
import sys
import time
import urllib.request

ROOT = Path('/home/max/app/Local AI/flash-next')
SSH = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', '-o', 'HostName=10.42.0.2', 'legion']
SERVER = 'x86-64-setup-flash-next-trial'
RPC = 'x86-64-setup-flash-next-rpc-trial'
SOURCE_REVISION = '6fcaa16f4b360649933a54d1f91ad40ed35c0e11'
MODEL_REVISION = 'f5d175de2cf7f720d45d6064019a81fcf056e986'  # files unchanged since d962011 (Nov 13)
MODEL_REPOSITORY = 'unsloth/Qwen3.8-Flash-Next-GGUF'
MODEL_SHARDS = {'IQ1_S':3, 'IQ1_M':3, 'IQ2_XS':3, 'Q2_0':3, 'Q2_K_XL':4,
    'IQ3_XXS':4, 'Q3_K_XL':4, 'IQ4_XS':4, 'Q4_K_XL':4, 'Q5_K_XL':6, 'Q6_K_XL':6}
AMD_POWER_PATH = Path('/sys/class/drm/card1/device/power_dpm_force_performance_level')
AMD_POWER_STATE = ROOT/'amd-power-state.json'


def set_amd_power(level):
    try:AMD_POWER_PATH.write_text(level+'\n')
    except PermissionError:
        subprocess.run(['sudo','-n','tee',str(AMD_POWER_PATH)],input=level+'\n',text=True,
            stdout=subprocess.DEVNULL,check=True)


def restore_amd_power():
    if not AMD_POWER_STATE.exists():return
    state=json.loads(AMD_POWER_STATE.read_text())
    # Respect an intervening manual policy change.
    if AMD_POWER_PATH.read_text().strip()=='high':set_amd_power(state['previous'])
    AMD_POWER_STATE.unlink()


def enable_amd_high():
    restore_amd_power()
    AMD_POWER_STATE.write_text(json.dumps({'previous':AMD_POWER_PATH.read_text().strip()})+'\n')
    set_amd_power('high')


def model_manifest(quant):
    return ROOT/('download-manifest.json' if quant=='IQ4_XS' else 'download-manifest-'+quant.lower().replace('_','-')+'.json')


def fetch_model(quant='IQ4_XS'):
    """Download and verify pinned weights without rebuilding or stopping inference."""
    import concurrent.futures
    ROOT.mkdir(parents=True, exist_ok=True)
    url='https://huggingface.co/api/models/'+MODEL_REPOSITORY+'/revision/'+MODEL_REVISION+'?blobs=true'
    with urllib.request.urlopen(url, timeout=30) as response: metadata=json.load(response)
    files=[entry for entry in metadata['siblings'] if entry['rfilename'].startswith('UD-'+quant+'/')
        or entry['rfilename']=='MTP/mtp-Qwen3.8-Flash-Next-shared-Q4_K_M.gguf']
    if len(files)!=MODEL_SHARDS[quant]+1:raise RuntimeError('Unexpected model shard / shared MTP file count.')
    manifest={'repo':MODEL_REPOSITORY, 'revision':MODEL_REVISION, 'files':files}
    model_manifest(quant).write_text(json.dumps(manifest,indent=2)+'\n')

    def download(entry):
        name=entry['rfilename'];path=ROOT/'models'/name
        path.parent.mkdir(parents=True,exist_ok=True)
        receipt=path.with_suffix('.verified.json')
        digest=entry['lfs']['sha256']
        if path.exists() and path.stat().st_size==entry['size'] and receipt.exists():
            saved=json.loads(receipt.read_text())
            if saved.get('sha256')==digest and saved.get('mtime_ns')==path.stat().st_mtime_ns:return
        if not path.exists():
            # Some quants share the large, unchanged lookup shard.
            for other_receipt in (ROOT/'models').glob('*/*.verified.json'):
                saved=json.loads(other_receipt.read_text())
                other=other_receipt.with_name(other_receipt.name.removesuffix('.verified.json')+'.gguf')
                if (saved.get('sha256')==digest and other.exists()
                        and other.stat().st_size==entry['size']
                        and saved.get('mtime_ns')==other.stat().st_mtime_ns):
                    path.hardlink_to(other)
                    break
        if not path.exists():
            partial=path.with_suffix('.partial')
            print('Downloading '+name,flush=True)
            subprocess.run(['curl','--fail','--location','--silent','--show-error','--continue-at','-',
                '--retry','5','--retry-all-errors','--connect-timeout','20',
                '--speed-time','120','--speed-limit','1024','--output',str(partial),
                'https://huggingface.co/'+MODEL_REPOSITORY+'/resolve/'+MODEL_REVISION+'/'+name],check=True)
            if partial.stat().st_size!=entry['size']:raise RuntimeError('Size mismatch: '+name)
            partial.rename(path)
        print('Verifying '+name,flush=True)
        with path.open('rb') as stream:actual=hashlib.file_digest(stream,'sha256').hexdigest()
        if path.stat().st_size!=entry['size'] or actual!=digest:raise RuntimeError('Checksum mismatch: '+name)
        receipt.write_text(json.dumps({'sha256':digest,'size':entry['size'],
            'revision':MODEL_REVISION,'mtime_ns':path.stat().st_mtime_ns})+'\n')

    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:list(pool.map(download,files))


def prepare(quant='IQ4_XS'):
    """Fetch the exact trial artifacts and build isolated Vulkan/CUDA runtimes."""
    if subprocess.run(['systemctl','--user','is-active','--quiet',SERVER+'.service']).returncode==0:
        raise RuntimeError('Stop the trial before rebuilding its runtime.')
    fetch_model(quant)
    source=ROOT/'source'
    if not (source/'.git').exists():
        subprocess.run(['git','clone','--depth','1','--branch','qwen4exp/mtp',
            'https://github.com/danielhanchen/llama.cpp.git',str(source)],check=True)
    actual=subprocess.check_output(['git','-C',str(source),'rev-parse','HEAD'],text=True).strip()
    if subprocess.check_output(['git','-C',str(source),'status','--porcelain'],text=True).strip():
        raise RuntimeError('Experimental source has local edits; refusing to build an unrecorded revision.')
    if actual!=SOURCE_REVISION:
        subprocess.run(['git','-C',str(source),'fetch','--depth','1','origin',SOURCE_REVISION],check=True)
        subprocess.run(['git','-C',str(source),'checkout','--detach',SOURCE_REVISION],check=True)
    options=['-G','Ninja','-DGGML_RPC=ON','-DLLAMA_BUILD_TESTS=OFF',
        '-DLLAMA_BUILD_EXAMPLES=OFF','-DLLAMA_BUILD_UI=OFF','-DLLAMA_USE_PREBUILT_UI=OFF','-DLLAMA_BUILD_MTMD=OFF','-DCMAKE_BUILD_TYPE=Release']
    subprocess.run(['cmake','-S',str(source),'-B',str(ROOT/'build-vulkan'),*options,'-DGGML_VULKAN=ON'],check=True)
    subprocess.run(['cmake','--build',str(ROOT/'build-vulkan'),'--parallel','4','--target','llama-server'],check=True)
    # Transfer this exact source over Ethernet; Legion need not fetch GitHub itself.
    remote(['mkdir','-p',str(source)])
    archive=subprocess.Popen(['tar','-C',str(source),'--exclude=.git','-cf','-','.'],stdout=subprocess.PIPE)
    try:
        remote(['tar','-C',str(source),'-xf','-'],stdin=archive.stdout)
    finally:
        archive.stdout.close()
        if archive.wait():raise RuntimeError('Source archive failed.')
    remote(['cmake','-S',str(source),'-B',str(ROOT/'build-cuda'),*options,
        '-DGGML_CUDA=ON','-DCMAKE_CUDA_COMPILER=/opt/cuda/bin/nvcc','-DCMAKE_CUDA_ARCHITECTURES=120a-real'])
    remote(['cmake','--build',str(ROOT/'build-cuda'),'--parallel','4','--target','ggml-rpc-server'])


def remote(args, **kwargs):
    return subprocess.run(SSH + [shlex.join([str(a) for a in args])], check=True, **kwargs)


def remote_runtime(unit=None):
    code='''import json,subprocess
from pathlib import Path
pid=subprocess.check_output(['systemctl','--user','show','x86-64-setup-flash-next-rpc-trial.service','-p','MainPID','--value'],text=True).strip()
p=Path('/proc')/pid
env=dict(item.split('=',1) for item in (p/'environ').read_bytes().decode().split('\\0') if '=' in item)
print(json.dumps({'pid':int(pid),'command':(p/'cmdline').read_bytes().decode().strip('\\0').split('\\0'),
'environment':{k:env.get(k) for k in ['GGML_CUDA_DISABLE_GRAPHS','GGML_RPC_LOCAL_COPY','OMP_NUM_THREADS','GOMP_CPU_AFFINITY']},
'cpu_allowed_list':[line.split(':',1)[1].strip() for line in (p/'status').read_text().splitlines() if line.startswith('Cpus_allowed_list:')][0]}))'''
    chosen=unit or RPC+'.service'
    code=code.replace(repr(RPC+'.service'),repr(chosen))
    if chosen=='x86-64-setup-llm-rpc.service':
        code=code.replace("p=Path('/proc')/pid","pid=str(json.loads(Path('/home/max/app/Local AI/rpc-process.json').read_text())['pid'])\np=Path('/proc')/pid")
    return json.loads(remote(['python3','-c',code],capture_output=True,text=True).stdout)


def server_command(context=51200, draft_tokens=2, output_device='Vulkan0', cpu_ops=False,
        engine='standard', placement='layers', gpu_expert_layers=(6,5), quant='IQ4_XS',
        cpu_expert_down_layers=(), threads=8, threads_batch=8, draft_p_min=0.0, ctx_checkpoints=0,
        local_expert_layers=(), layer_boundary=25):
    build='stage-build-vulkan' if engine=='stage' else 'build-vulkan'
    command=[str(ROOT/build/'bin/llama-server'),
        '--model', str(ROOT/'models'/('UD-'+quant)/('Qwen3.8-Flash-Next-UD-'+quant+'-00001-of-'+str(MODEL_SHARDS[quant]).zfill(5)+'.gguf')),
        '--model-draft', str(ROOT/'models/MTP/mtp-Qwen3.8-Flash-Next-shared-Q4_K_M.gguf'),
        '--alias', 'flash-next-'+quant.lower().replace('_','-'), '--host', '127.0.0.1', '--port', '8081',
        '--rpc', '10.42.0.2:50053', '--device', 'Vulkan0,RPC0,RPC1',
        '--n-gpu-layers', '32', '--tensor-split', '8,7,17', '--split-mode', 'layer',
        '--override-tensor', 'output.weight='+output_device,
        '--load-mode', 'mmap', '--lazy-mode', 'on', '--fit', 'off',
        '--ctx-size', str(context), '--parallel', '1', '--batch-size', '512', '--ubatch-size', '256',
        '--no-context-shift',
        '--flash-attn', 'on', '--cache-type-k', 'q8_0', '--cache-type-v', 'q8_0',
        '--cache-ram', '0', '--ctx-checkpoints', str(ctx_checkpoints),
        '--spec-type', 'draft-mtp', '--spec-draft-n-max', str(draft_tokens),
        '--spec-draft-p-min', str(draft_p_min),
        '--spec-draft-device', 'Vulkan0', '--spec-draft-ngl', '99',
        '--threads', str(threads), '--threads-batch', str(threads_batch),
        '--temp', '1.0', '--top-p', '0.95', '--top-k', '20', '--min-p', '0',
        '--chat-template-kwargs', '{"reasoning_effort":"medium"}',
        '--no-warmup', '-lv', '4']
    if placement=='hybrid':
        if type(layer_boundary) is not int or not 1<=layer_boundary<48:
            raise ValueError('Flash layer boundary must be between 1 and 47.')
        # All attention/shared paths follow the GPUs. Keep routed experts for
        # selected layers in the RAM of the host that owns those layers.
        command[command.index('--n-gpu-layers')+1]='99'
        command[command.index('--tensor-split')+1]=f'{layer_boundary},{49-layer_boundary},0'
        overrides=['output.weight='+output_device]
        if local_expert_layers:
            indices='|'.join(str(layer) for layer in local_expert_layers)
            overrides.append(r'blk\.('+indices+r')\.ffn_(gate_up|gate|up|down)_exps\.weight=CPU')
        for layers,buffer in [(range(layer_boundary-gpu_expert_layers[0]),'CPU'),
                (range(layer_boundary+gpu_expert_layers[1],48),'RPC1[10.42.0.2:50053]')]:
            if layers:
                indices='|'.join(str(layer) for layer in layers)
                overrides.append(r'blk\.('+indices+r')\.ffn_(gate_up|gate|up|down)_exps\.weight='+buffer)
        for layer in cpu_expert_down_layers:
            buffer='CPU' if layer<layer_boundary else 'RPC1[10.42.0.2:50053]'
            overrides.append(r'blk\.'+str(layer)+r'\.ffn_down_exps\.weight='+buffer)
        command[command.index('--override-tensor')+1]=','.join(overrides)
        cpu_ops=True
    if cpu_ops:command+=['--no-op-offload']
    return command


def start(context, draft_tokens=2, output_device='Vulkan0', cpu_ops=False, rpc_threads=16,
        engine='standard', stage_execution=False, stage_trace=False, local_rpc_copies=False,
        placement='layers', gpu_expert_layers=(6,5), quant='IQ4_XS', cpu_expert_down_layers=(),
        threads=8, threads_batch=8, rpc_cpu_set=None, cuda_graphs=False,
        stage_compress=False, trim_load_staging=False, draft_p_min=0.0, ctx_checkpoints=0,
        amd_high=False, local_expert_layers=()):
    if socket.gethostname().split('.')[0]!='desktop':
        raise RuntimeError('Run this two-host trial from desktop.')
    if not 4096<=context<=262144 or context%256:
        raise ValueError('Trial context must be 4096–262144 tokens and a multiple of 256.')
    if not 1<=draft_tokens<=16:
        raise ValueError('Use 1–16 draft tokens.')
    if not 0<=draft_p_min<=1 or not 0<=ctx_checkpoints<=8:
        raise ValueError('Use draft confidence 0–1 and 0–8 context checkpoints.')
    if not 1<=rpc_threads<=32:
        raise ValueError('Use 1–32 RPC CPU threads.')
    if not 1<=threads<=16 or not 1<=threads_batch<=16:
        raise ValueError('Use 1–16 desktop CPU threads.')
    if not 0<=gpu_expert_layers[0]<=25 or not 0<=gpu_expert_layers[1]<=23:
        raise ValueError('GPU expert layer counts must be 0–25 on desktop and 0–23 on Legion.')
    if (stage_execution or stage_trace or local_rpc_copies) and engine!='stage':
        raise ValueError('Stage options require --engine stage.')
    if placement=='hybrid' and (engine!='stage' or not local_rpc_copies):
        raise ValueError('Hybrid placement requires --engine stage --local-rpc-copies.')
    if cpu_expert_down_layers and placement!='hybrid':
        raise ValueError('Partial expert placement requires --placement hybrid.')
    gpu_layers=set(range(25-gpu_expert_layers[0],25))|set(range(25,25+gpu_expert_layers[1]))
    if any(layer not in gpu_layers for layer in cpu_expert_down_layers):
        raise ValueError('CPU expert-down overrides must select GPU expert layers.')
    if local_expert_layers and (placement!='hybrid' or
            any(layer not in range(25+gpu_expert_layers[1],48) for layer in local_expert_layers)):
        raise ValueError('Local expert overrides must select remote CPU expert layers under hybrid placement.')
    if stage_compress and not stage_execution:
        raise ValueError('Compression requires --stage-execution.')
    if (stage_compress or trim_load_staging) and engine!='stage':
        raise ValueError('Compression and staging trim require --engine stage.')
    if engine=='stage':
        receipt=json.loads((ROOT/'stage-build.json').read_text())
        patch=Path(__file__).with_name('stage_rpc')/'ggml-stage-v1.patch'
        if receipt.get('patch_sha256')!=hashlib.sha256(patch.read_bytes()).hexdigest():
            raise RuntimeError('Rebuild the stage engine: its patch receipt is stale.')
    manifest=json.loads(model_manifest(quant).read_text())
    for entry in manifest['files']:
        path=ROOT/'models'/entry['rfilename']
        receipt=path.with_suffix('.verified.json')
        if (not path.exists() or path.stat().st_size != entry['size'] or not receipt.exists()
                or json.loads(receipt.read_text()).get('sha256')!=entry['lfs']['sha256']
                or json.loads(receipt.read_text()).get('mtime_ns')!=path.stat().st_mtime_ns):
            raise RuntimeError('Model file not yet downloaded/verified: '+entry['rfilename'])
    units=['x86-64-setup-llm-server.service','x86-64-setup-llm-rpc.service']
    local=subprocess.run(['systemctl','--user','show',*units,'-p','ActiveState','--value'],
        capture_output=True,text=True,check=True).stdout
    peer=remote(['systemctl','--user','show',*units,'-p','ActiveState','--value'],
        capture_output=True,text=True).stdout
    if any(state in ('active','activating') for state in (local+'\n'+peer).splitlines()):
        raise RuntimeError('Stop the existing llm profile before starting this trial.')
    rpc_build='stage-build-cuda' if engine=='stage' else 'build-cuda'
    rpc=[str(ROOT/rpc_build/'bin/ggml-rpc-server'), '--host', '10.42.0.2', '--port', '50053',
        '--device', 'CUDA0,CPU', '--threads', str(rpc_threads), '--cache']
    rpc_environment=['--setenv=LLAMA_CACHE='+str(ROOT/'cache')]
    if cuda_graphs:rpc=['env','-u','GGML_CUDA_DISABLE_GRAPHS',*rpc]
    else:rpc_environment+=['--setenv=GGML_CUDA_DISABLE_GRAPHS=1']
    if rpc_cpu_set:rpc=['taskset','--cpu-list',rpc_cpu_set,*rpc]
    # Bound the larger quant's experiment to its services if host RAM runs out.
    memory_limit=['--property=MemoryMax=28G'] if quant=='Q4_K_XL' else []
    if engine=='stage':rpc_environment+=['--setenv=GGML_RPC_LOCAL_COPY='+str(int(local_rpc_copies))]
    remote(['systemd-run', '--user', '--unit='+RPC, '--collect',
        '--property=MemorySwapMax=0', '--property=LimitCORE=0',
        '--property=StandardOutput=append:'+str(ROOT/'rpc.log'),
        '--property=StandardError=append:'+str(ROOT/'rpc.log'),
        *memory_limit, *rpc_environment, *rpc])
    try:
        for _ in range(60):
            try:
                with socket.create_connection(('10.42.0.2',50053),timeout=1):break
            except OSError:time.sleep(.5)
        else:raise RuntimeError('RPC server did not open its port; inspect the Legion rpc.log.')
        cleanup=[]
        if amd_high:
            enable_amd_high()
            cleanup=['--property=ExecStopPost='+shlex.join([sys.executable,str(Path(__file__).resolve()),'power-restore'])]
        environment=[]
        if engine=='stage':
            environment+=['--setenv=GGML_RPC_STAGE='+str(int(stage_execution)),
                '--setenv=GGML_RPC_STAGE_TRACE='+str(int(stage_trace)),
                '--setenv=GGML_RPC_LOCAL_COPY='+str(int(local_rpc_copies)),
                '--setenv=GGML_RPC_STAGE_COMPRESS='+str(int(stage_compress))]
            if trim_load_staging:environment+=['--setenv=GGML_VK_TRIM_LOAD_STAGING=1']
        subprocess.run(['systemd-run', '--user', '--unit='+SERVER, '--collect',
            '--property=MemorySwapMax=0', '--property=LimitCORE=0',
            '--property=StandardOutput=append:'+str(ROOT/'server.log'),
            '--property=StandardError=append:'+str(ROOT/'server.log'),
            *cleanup, *memory_limit, *environment, *server_command(context,draft_tokens,output_device,cpu_ops,engine,
                placement,gpu_expert_layers,quant,cpu_expert_down_layers,threads,threads_batch,
                draft_p_min,ctx_checkpoints,local_expert_layers)], check=True)
    except BaseException:
        try:remote(['systemctl','--user','stop',RPC+'.service'])
        finally:
            if amd_high:restore_amd_power()
        raise
    print('Trial starting on http://127.0.0.1:8081; logs under '+str(ROOT))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['prepare','fetch','start','stop','status','command','power-restore'])
    parser.add_argument('--amd-high',action='store_true',
        help='Use AMD stock high performance mode while the server runs; restore prior policy on exit (sudo may be needed)')
    parser.add_argument('--quant',choices=list(MODEL_SHARDS),default='IQ4_XS')
    def layer_list(value):
        try:
            layers=tuple(int(part) for part in value.split(','))
            if any(not 0<=layer<48 for layer in layers):raise ValueError()
            return layers
        except ValueError:raise argparse.ArgumentTypeError('Use comma-separated trunk layer indices, 0–47.')
    parser.add_argument('--cpu-expert-down-layers',type=layer_list,default=(),metavar='LAYERS',
        help='Under hybrid placement, keep these GPU expert layers’ down tensors on the owning CPU')
    parser.add_argument('--local-expert-layers',type=layer_list,default=(),metavar='LAYERS',
        help='Move selected remote CPU expert layers onto desktop CPU RAM under hybrid placement')
    parser.add_argument('--context',type=int,default=51200)
    parser.add_argument('--draft-tokens',type=int,default=2)
    parser.add_argument('--draft-p-min',type=float,default=0.0,
        help='Stop MTP drafting below this confidence (0–1, default: 0)')
    parser.add_argument('--ctx-checkpoints',type=int,default=0,
        help='Keep up to this many recurrent prompt checkpoints (0–8, default: 0)')
    parser.add_argument('--output-device',choices=['CPU','Vulkan0'],default='Vulkan0')
    parser.add_argument('--cpu-ops',action='store_true',help='Keep CPU-assigned operations off the GPU')
    parser.add_argument('--rpc-threads',type=int,default=16)
    parser.add_argument('--threads',type=int,default=8)
    parser.add_argument('--threads-batch',type=int,default=8)
    def cpu_set(value):
        if not re.fullmatch(r'\d+(?:-\d+)?(?:,\d+(?:-\d+)?)*',value):
            raise argparse.ArgumentTypeError('Use CPU indices/ranges such as 0-7 or 0-3,8-11.')
        for part in value.split(','):
            bounds=[int(x) for x in part.split('-')]
            if any(x>31 for x in bounds) or bounds[0]>bounds[-1]:
                raise argparse.ArgumentTypeError('Legion CPU indices must be 0–31, in ascending ranges.')
        return value
    parser.add_argument('--rpc-cpu-set',type=cpu_set,help='Pin Legion worker and its threads to these CPU indices')
    parser.add_argument('--cuda-graphs',action='store_true',help='Enable CUDA graph capture on Legion (experimental)')
    parser.add_argument('--stage-compress',action='store_true',help='Losslessly compress eligible RPC stage packets')
    parser.add_argument('--trim-load-staging',action='store_true',help='Release oversized Vulkan upload staging before graph execution')
    parser.add_argument('--engine',choices=['standard','stage'],default='standard')
    parser.add_argument('--stage-execution',action='store_true',help='Bundle eligible remote splits (experimental)')
    parser.add_argument('--stage-trace',action='store_true',help='Record per-stage timings and transfer sizes')
    parser.add_argument('--local-rpc-copies',action='store_true',help='Keep remote CPU/GPU fallback copies on Legion')
    parser.add_argument('--placement',choices=['layers','hybrid'],default='layers',
        help='Experimental hybrid: GPU attention/shared paths, selected routed experts in local RAM')
    def expert_layers(value):
        try:
            local,peer=(int(part) for part in value.split(','))
            if not 0<=local<=25 or not 0<=peer<=23:raise ValueError()
            return local,peer
        except ValueError:raise argparse.ArgumentTypeError('Use LOCAL,REMOTE layer counts in ranges 0–25,0–23.')
    parser.add_argument('--gpu-expert-layers',type=expert_layers,default=(6,5),metavar='LOCAL,REMOTE',
        help='Whole routed-expert layers kept on each GPU under hybrid placement (default: 6,5)')
    args=parser.parse_args()
    if args.action=='prepare':prepare(args.quant)
    elif args.action=='fetch':fetch_model(args.quant)
    elif args.action=='start':start(args.context,args.draft_tokens,args.output_device,args.cpu_ops,args.rpc_threads,
        args.engine,args.stage_execution,args.stage_trace,args.local_rpc_copies,args.placement,args.gpu_expert_layers,
        args.quant,args.cpu_expert_down_layers,args.threads,args.threads_batch,args.rpc_cpu_set,args.cuda_graphs,
        args.stage_compress,args.trim_load_staging,args.draft_p_min,args.ctx_checkpoints,args.amd_high,
        args.local_expert_layers)
    elif args.action=='stop':
        try:
            loaded=subprocess.run(['systemctl','--user','show',SERVER+'.service','-p','LoadState','--value'],
                capture_output=True,text=True,check=True).stdout.strip()
            if loaded!='not-found':subprocess.run(['systemctl','--user','stop',SERVER+'.service'],check=True)
            loaded=remote(['systemctl','--user','show',RPC+'.service','-p','LoadState','--value'],
                capture_output=True,text=True).stdout.strip()
            if loaded!='not-found':remote(['systemctl','--user','stop',RPC+'.service'])
        finally:restore_amd_power()
    elif args.action=='power-restore':restore_amd_power()
    elif args.action=='command':print(shlex.join(server_command(args.context,args.draft_tokens,args.output_device,
        args.cpu_ops,args.engine,args.placement,args.gpu_expert_layers,args.quant,args.cpu_expert_down_layers,
        args.threads,args.threads_batch,args.draft_p_min,args.ctx_checkpoints,args.local_expert_layers)))
    else:
        subprocess.run(['systemctl','--user','show',SERVER+'.service','-p','ActiveState','-p','MemoryCurrent','-p','MemoryPeak'])
        remote(['systemctl','--user','show',RPC+'.service','-p','ActiveState','-p','MemoryCurrent','-p','MemoryPeak'])
        try:
            with urllib.request.urlopen('http://127.0.0.1:8081/health',timeout=3) as response:print(response.read().decode())
        except OSError as error:print(str(error))


if __name__=='__main__':
    try:main()
    except (OSError,RuntimeError,ValueError,subprocess.SubprocessError) as error:
        raise SystemExit('flash-next trial: '+str(error))
