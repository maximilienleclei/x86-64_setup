"""Build and verify the tested llama.cpp revision of a host (Vulkan, CUDA or CPU only)."""
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time


def pinned_revision(host=None):
    """The manifest's revision, or the host's own when it pins one (newer model families)."""
    manifest=json.loads(Path(__file__).with_name('profiles.json').read_text())
    revision=manifest['hosts'].get(host,{}).get('llama_revision',manifest['llama_revision'])
    if not re.fullmatch(r'[0-9a-f]{40}',revision):
        raise RuntimeError('llama_revision must be a full Git commit SHA.')
    return revision


def matches_revision(binary, revision):
    if not binary.is_file():return False
    result=subprocess.run([str(binary),'--version'],capture_output=True,text=True,timeout=15)
    match=re.search(r'(?:commit |\()([0-9a-f]{7,40})\b',result.stdout+'\n'+result.stderr)
    return result.returncode==0 and match is not None and revision.startswith(match[1])


def report(message):
    print(message, file=sys.stderr, flush=True)


def follow_steps(log, progress, done):
    """Report ninja's [step/total] lines from the build log, once per percent, until done."""
    shown=-1
    with open(log, errors='replace') as stream:
        while True:
            finished=done.is_set()
            for line in stream.readlines():
                match=re.match(r'\[(\d+)/(\d+)\]', line)
                if match and int(match[1])*100//int(match[2])!=shown:
                    shown=int(match[1])*100//int(match[2])
                    progress(f'Building the llama.cpp engine: step {match[1]} of {match[2]} ({shown} %)')
            if finished:return
            done.wait(2)


def logged(args, log, progress):
    """Run a build command into its log; a failure reports the log's last lines."""
    done=threading.Event()
    follower=threading.Thread(target=follow_steps, args=(log, progress, done), daemon=True)
    follower.start()
    try:
        with open(log,'a') as out:
            subprocess.run(args, check=True, stdout=out, stderr=subprocess.STDOUT)
    except subprocess.CalledProcessError as error:
        tail='\n'.join(Path(log).read_text(errors='replace').splitlines()[-15:])
        raise RuntimeError(f'Engine build failed (full log: {log}):\n{tail}') from error
    finally:
        done.set();follower.join()


def ensure_engine(root, backend, update=False, host=None, progress=report):
    revision=pinned_revision(host)
    root=Path(root);build=root/f'build-{backend}'
    expected=[build/'bin/llama-server']
    if backend=='cuda':expected.append(build/'bin/ggml-rpc-server')
    if all(p.exists() for p in expected) and not update and matches_revision(expected[0],revision):return
    required=['git','cmake','ninja','c++']
    missing=[name for name in required if not shutil.which(name)]
    if missing:raise RuntimeError('Missing build tools: '+', '.join(missing)+'. Install the repository package configuration.')
    if backend=='cuda' and not Path('/opt/cuda/bin/nvcc').exists() and not shutil.which('nvcc'):
        raise RuntimeError('CUDA compiler missing. Install the cuda package on Legion.')
    source=root/'upstream';source.mkdir(parents=True,exist_ok=True)
    def run(args, timeout=None):subprocess.run(args,check=True,stdout=__import__('sys').stderr,timeout=timeout)
    if not (source/'.git').exists():
        run(['git','init',str(source)])
        run(['git','-C',str(source),'remote','add','origin','https://github.com/ggml-org/llama.cpp.git'])
    dirty=subprocess.check_output(['git','-C',str(source),'status','--porcelain'],text=True)
    if dirty:raise RuntimeError(f'{source} has local changes; refusing to replace them.')
    progress(f'Fetching tested llama.cpp {revision[:7]}...')
    run(['git','-C',str(source),'-c','http.lowSpeedLimit=1000','-c','http.lowSpeedTime=30','fetch','--depth=1','origin',revision],timeout=120)
    fetched=subprocess.check_output(['git','-C',str(source),'rev-parse','FETCH_HEAD'],text=True).strip()
    if fetched!=revision:raise RuntimeError('Fetched llama.cpp commit does not match the configured revision.')
    run(['git','-C',str(source),'checkout','--detach',revision])
    # A separate build tree avoids mutating a running installed engine on failure.
    staging=root/f'build-{backend}-{time.time_ns()}'
    options=['-DLLAMA_BUILD_SERVER=ON','-DLLAMA_BUILD_TOOLS=ON',
             '-DLLAMA_BUILD_TESTS=OFF','-DLLAMA_BUILD_EXAMPLES=OFF','-DLLAMA_BUILD_UI=OFF','-DLLAMA_USE_PREBUILT_UI=OFF',
             '-DLLAMA_BUILD_MTMD=OFF','-DCMAKE_BUILD_TYPE=Release',
             # Libraries found next to the binary: the folder can move.
             '-DCMAKE_BUILD_RPATH_USE_ORIGIN=ON']
    options += {'vulkan':['-DGGML_VULKAN=ON'],'cpu':[],
                'cuda':['-DGGML_CUDA=ON','-DCMAKE_CUDA_ARCHITECTURES=120a-real']}[backend]
    if backend=='cuda' and Path('/opt/cuda/bin/nvcc').exists():options+=['-DCMAKE_CUDA_COMPILER=/opt/cuda/bin/nvcc']
    log=root/f'build-{backend}.log';log.write_text('')
    progress('Building the llama.cpp engine: once per engine version, up to an hour on a slow machine...')
    logged(['cmake','-S',str(source),'-B',str(staging),'-G','Ninja',*options],log,progress)
    targets=['llama-server']
    logged(['cmake','--build',str(staging),'--parallel',str(min(4,os.cpu_count() or 2)),'--target',*targets],log,progress)
    for target in targets:
        if not (staging/'bin'/target).exists():raise RuntimeError(f'Build did not produce {target}.')
    if not matches_revision(staging/'bin/llama-server',revision):
        raise RuntimeError('Built engine version does not match the configured revision; previous build retained.')
    link=root/f'.build-{backend}-next'
    link.unlink(missing_ok=True)
    link.symlink_to(staging.name, target_is_directory=True)
    replaced=build.resolve() if build.is_symlink() else None
    if build.exists() and not build.is_symlink():
        build.rename(root/f'build-{backend}-previous-{time.time_ns()}')
    link.replace(build)
    # Older builds take disk only: keep the new one and the one it replaced (a running server may use it).
    for old in root.glob(f'build-{backend}-*'):
        if old.is_dir() and not old.is_symlink() and old.resolve() not in (staging.resolve(),replaced):
            shutil.rmtree(old)
    revision=subprocess.check_output(['git','-C',str(source),'rev-parse','HEAD'],text=True).strip()
    (root/f'installed-{backend}.json').write_text(json.dumps({'revision':revision,'installed_at':time.time(),'backend':backend},indent=2)+'\n')
