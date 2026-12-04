#!/usr/bin/env python3
"""Build an isolated, pinned RPC stage prototype on desktop and Legion."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess

HERE=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('trial',HERE.parent/'flash_next_trial.py')
trial=importlib.util.module_from_spec(spec)
spec.loader.exec_module(trial)
ROOT=trial.ROOT


def run(*args, **kwargs):
    return subprocess.run([str(arg) for arg in args],check=True,**kwargs)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reuse-cuda',action='store_true',
        help='Link the existing pinned trial CUDA kernels; rebuild the RPC/core/CPU components')
    args=parser.parse_args()
    # Both modes use separate binaries and require an idle prototype build.
    command=subprocess.run(['systemctl','--user','show',trial.SERVER+'.service','-p','ExecStart','--value'],
        capture_output=True,text=True,check=True).stdout
    if 'stage-build-vulkan' in command and subprocess.run(
            ['systemctl','--user','is-active','--quiet',trial.SERVER+'.service']).returncode==0:
        raise SystemExit('Stop the stage trial before rebuilding it.')
    original=ROOT/'source'
    revision=subprocess.check_output(['git','-C',str(original),'rev-parse','HEAD'],text=True).strip()
    dirty=subprocess.check_output(['git','-C',str(original),'status','--porcelain'],text=True).strip()
    if revision!=trial.SOURCE_REVISION or dirty:
        raise SystemExit('Run the standard trial prepare action first; the pinned source is required.')
    source=ROOT/'stage-source'
    if not source.exists():
        run('git','-C',original,'worktree','add','--detach',source,revision)
    if subprocess.check_output(['git','-C',str(source),'rev-parse','HEAD'],text=True).strip()!=revision:
        raise SystemExit('Stage worktree has the wrong base revision.')
    patch=(HERE/'ggml-stage-v1.patch').read_bytes()
    current=subprocess.check_output(['git','-C',str(source),'diff','--binary','HEAD'])
    if not current:
        run('git','-C',source,'apply','--index',HERE/'ggml-stage-v1.patch')
    elif current!=patch:
        raise SystemExit('Stage source differs from the recorded patch; preserve those changes before rebuilding.')
    options=['-G','Ninja','-DCMAKE_BUILD_TYPE=Release','-DGGML_RPC=ON','-DGGML_OPENMP=ON',
        '-DLLAMA_BUILD_TESTS=OFF','-DLLAMA_BUILD_EXAMPLES=OFF','-DLLAMA_BUILD_UI=OFF','-DLLAMA_USE_PREBUILT_UI=OFF','-DLLAMA_BUILD_MTMD=OFF']
    run('cmake','-S',source,'-B',ROOT/'stage-build-vulkan',*options,'-DGGML_VULKAN=ON')
    run('cmake','--build',ROOT/'stage-build-vulkan','--parallel','4','--target','llama-server','ggml-rpc-server')
    trial.remote(['mkdir','-p',str(source)])
    archive=subprocess.Popen(['tar','-C',str(source),'--exclude=.git','-cf','-','.'],stdout=subprocess.PIPE)
    try:
        trial.remote(['tar','-C',str(source),'-xf','-'],stdin=archive.stdout)
    finally:
        archive.stdout.close()
        if archive.wait():raise RuntimeError('Source transfer failed.')
    cuda=ROOT/'build-cuda/bin/libggml-cuda.so.0'
    if args.reuse_cuda:
        # This bypass changes no existing ggml ABI. The CUDA library must be
        # from the exact original trial build, not a newer llama.cpp runtime.
        # The standard prepare action transfers source without its .git folder.
        abi_files=['ggml/include/ggml.h','ggml/include/ggml-backend.h',
            'ggml/src/ggml-backend-impl.h','ggml/src/ggml-cuda/ggml-cuda.cu']
        remote_hashes=trial.remote(['sha256sum',*[str(original/name) for name in abi_files]],
            capture_output=True,text=True).stdout.splitlines()
        expected=[hashlib.sha256((original/name).read_bytes()).hexdigest() for name in abi_files]
        if [line.split()[0] for line in remote_hashes]!=expected:
            raise SystemExit('Refusing CUDA reuse: original remote CUDA source/ABI differs from the pinned source.')
        cuda_options=['-DGGML_CUDA=OFF','-DGGML_STAGE_PREBUILT_CUDA='+str(cuda)]
    else:
        cuda_options=['-DGGML_CUDA=ON','-DGGML_STAGE_PREBUILT_CUDA=',
            '-DCMAKE_CUDA_COMPILER=/opt/cuda/bin/nvcc','-DCMAKE_CUDA_ARCHITECTURES=120a-real']
    trial.remote(['cmake','-S',str(source),'-B',str(ROOT/'stage-build-cuda'),*options,*cuda_options])
    trial.remote(['cmake','--build',str(ROOT/'stage-build-cuda'),'--parallel','4','--target','ggml-rpc-server'])
    run('c++','-std=c++17','-O2',HERE/'smoke.cpp','-I',source/'ggml/include','-I',source/'ggml/src',
        '-L',ROOT/'stage-build-vulkan/bin','-Wl,-rpath,'+str(ROOT/'stage-build-vulkan/bin'),
        '-lggml','-lggml-rpc','-lggml-cpu','-lggml-base','-o',ROOT/'stage-smoke')
    run('c++','-std=c++17','-O2',HERE/'vulkan_staging_smoke.cpp','-I',source/'ggml/include',
        '-L',ROOT/'stage-build-vulkan/bin','-Wl,-rpath,'+str(ROOT/'stage-build-vulkan/bin'),
        '-lggml','-lggml-base','-o',ROOT/'vulkan-staging-smoke')
    run('c++','-std=c++17','-O2',HERE/'stage_codec_smoke.cpp','-I',source/'ggml/src/ggml-rpc',
        '-llz4','-o',ROOT/'stage-codec-smoke')
    receipt={'base_revision':revision,'patch_sha256':hashlib.sha256(patch).hexdigest(),
        'reuse_cuda':args.reuse_cuda,'protocol':78,'options':options}
    binary=ROOT/'stage-build-vulkan/bin/llama-server'
    receipt['server_sha256']=hashlib.sha256(binary.read_bytes()).hexdigest()
    receipt['local_libraries']={name:hashlib.sha256((ROOT/'stage-build-vulkan/bin'/name).read_bytes()).hexdigest()
        for name in ['libggml-base.so','libggml-rpc.so','libggml-cpu.so','libggml-vulkan.so','libllama.so']}
    receipt['rpc_sha256']=trial.remote(['sha256sum',str(ROOT/'stage-build-cuda/bin/ggml-rpc-server')],
        capture_output=True,text=True).stdout.split()[0]
    if args.reuse_cuda:
        receipt['cuda_sha256']=trial.remote(['sha256sum',str(cuda)],capture_output=True,text=True).stdout.split()[0]
    (ROOT/'stage-build.json').write_text(json.dumps(receipt,indent=2)+'\n')
    print('Built isolated stage runtime. Run stage-smoke against its dedicated RPC server before model tests.')


if __name__=='__main__':main()
