#!/usr/bin/env python3
"""Start a temporary stage RPC worker, wait for readiness, and run tensor checks."""
import importlib.util
import argparse
import os
from pathlib import Path
import socket
import subprocess
import time

HERE=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('stage_build',HERE/'build.py')
build=importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)
trial=build.trial
UNIT='x86-64-setup-flash-next-stage-smoke'


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--local-rpc-copies',action='store_true')
    parser.add_argument('--compress',action='store_true')
    parser.add_argument('--cuda-graphs',action='store_true')
    args=parser.parse_args()
    active=trial.remote(['systemctl','--user','show',UNIT+'.service','-p','ActiveState','--value'],
        capture_output=True,text=True).stdout.strip()
    if active in ('active','activating'):
        raise SystemExit('The stage smoke worker is already running; stop it before this check.')
    cuda_environment=[] if args.cuda_graphs else ['--setenv=GGML_CUDA_DISABLE_GRAPHS=1']
    trial.remote(['systemd-run','--user','--unit='+UNIT,'--collect','--property=LimitCORE=0',
        '--property=StandardOutput=append:'+str(trial.ROOT/'stage-smoke-rpc.log'),
        '--property=StandardError=append:'+str(trial.ROOT/'stage-smoke-rpc.log'),
        *cuda_environment,'--setenv=GGML_RPC_LOCAL_COPY='+str(int(args.local_rpc_copies)),
        str(trial.ROOT/'stage-build-cuda/bin/ggml-rpc-server'),
        '--host','10.42.0.2','--port','50054','--device','CUDA0,CPU','--threads','16'])
    try:
        for _ in range(150):
            try:
                with socket.create_connection(('10.42.0.2',50054),timeout=1):break
            except OSError:time.sleep(.2)
        else:raise RuntimeError('Stage worker did not become ready; inspect stage-smoke-rpc.log on Legion.')
        environment=dict(os.environ,GGML_RPC_STAGE_TRACE='1',GGML_RPC_STAGE_COMPRESS=str(int(args.compress)))
        result=subprocess.run([str(trial.ROOT/'stage-smoke')],env=environment,
            capture_output=True,text=True,timeout=60)
        log=result.stdout+result.stderr
        (trial.ROOT/'stage-smoke-result.log').write_text(log)
        print(log,end='')
        result.check_returncode()
        if args.compress and ' compressed=1 ' not in log:
            raise RuntimeError('No compressed stage executed; reject this compression check.')
    finally:
        trial.remote(['systemctl','--user','stop',UNIT+'.service'])


if __name__=='__main__':main()
