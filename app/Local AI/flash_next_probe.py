#!/usr/bin/env python3
"""Exercise Flash-Next with uncached prompts and record server timings."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import time
import urllib.request

ROOT=Path('/home/max/app/Local AI/flash-next')
API_URL=os.environ.get('LLM_API_URL','http://127.0.0.1:8081').rstrip('/')
SERVER_UNIT=os.environ.get('LLM_SERVER_UNIT','x86-64-setup-flash-next-trial.service')
LOG_PATH=Path(os.environ.get('LLM_LOG_FILE',str(ROOT/'server.log')))
spec=importlib.util.spec_from_file_location('trial',Path(__file__).with_name('flash_next_trial.py'))
trial=importlib.util.module_from_spec(spec)
spec.loader.exec_module(trial)


def api(path,data=None,timeout=21600):
    body=None if data is None else json.dumps(data).encode()
    request=urllib.request.Request(API_URL+path,data=body,headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(request,timeout=timeout) as response:return json.load(response)


def rpc_runtime():
    if SERVER_UNIT=='x86-64-setup-llm-server.service':
        record=Path(os.environ.get('LLM_PROCESS_FILE',str(ROOT.parent/'server-process.json')))
        if not record.exists() or '--rpc' not in json.loads(record.read_text()).get('command',[]):
            return None
        return trial.remote_runtime('x86-64-setup-llm-rpc.service')
    pid=subprocess.check_output(['systemctl','--user','show',SERVER_UNIT,'-p','MainPID','--value'],text=True).strip()
    if not pid.isdigit() or pid=='0':
        return None
    args=(Path('/proc')/pid/'cmdline').read_bytes().decode().split('\0')
    if '--rpc' not in args:
        return None
    return trial.remote_runtime()


def messages_for_tokens(count):
    document=''.join(f'Module {i}: function handle_{i}(request): validate input, read record {i*7}, update cache key {i*13}, return the result. Tests cover missing records, retries, and concurrent callers.\n' for i in range(max(5000,count//40+500)))
    tokens=api('/tokenize',{'content':document})['tokens']
    text=api('/detokenize',{'tokens':tokens[:count]})['content']
    return [{'role':'system','content':'You are a software engineer reviewing a synthetic repository inventory. Do not use tools.'},
        {'role':'user','content':text+'\nExplain how to improve validation and testing. Give concrete details.'}]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tokens',type=int,default=1024)
    parser.add_argument('--generate',type=int,default=128)
    parser.add_argument('--temperature',type=float,default=0.6)
    parser.add_argument('--label',default='')
    parser.add_argument('--request-timeout',type=float,default=21600,help='Maximum request duration in seconds')
    parser.add_argument('--reuse-prefix',action='store_true',help='Resume a retained prefix after an interrupted request')
    args=parser.parse_args()
    if not 1<=args.tokens<=260000 or not 1<=args.generate<=1024:
        parser.error('Use 1–260000 document tokens and 1–1024 output tokens.')
    props=api('/props')
    if args.tokens+args.generate+64>props['default_generation_settings']['n_ctx']:
        parser.error('The requested document/output budget exceeds the configured context.')
    configuration={'api_url':API_URL,'server_unit':SERVER_UNIT,'log_path':str(LOG_PATH)}
    configuration['amd_performance_level']=trial.AMD_POWER_PATH.read_text().strip() if trial.AMD_POWER_PATH.exists() else None
    pid=subprocess.check_output(['systemctl','--user','show',SERVER_UNIT,'-p','MainPID','--value'],text=True).strip()
    process_file=Path(os.environ.get('LLM_PROCESS_FILE',str(ROOT.parent/'server-process.json')))
    if pid not in ('','0') and SERVER_UNIT=='x86-64-setup-llm-server.service' and process_file.exists():
        pid=str(json.loads(process_file.read_text())['pid'])
    if pid.isdigit() and pid!='0':
        arguments=(Path('/proc')/pid/'cmdline').read_bytes().decode().split('\0')
        configuration['executable']=arguments[0]
        environment=dict(entry.split('=',1) for entry in (Path('/proc')/pid/'environ').read_bytes().decode().split('\0') if '=' in entry)
        configuration['environment']={key:environment.get(key) for key in
            ['GGML_RPC_STAGE','GGML_RPC_STAGE_TRACE','GGML_RPC_LOCAL_COPY','GGML_RPC_STAGE_COMPRESS','GGML_VK_TRIM_LOAD_STAGING']}
        configuration['rpc_runtime']=rpc_runtime() if '--rpc' in arguments else None
        if 'stage-build-vulkan' in arguments[0]:
            configuration['prototype_build']=json.loads((ROOT/'stage-build.json').read_text())
        for flag in ['--spec-draft-n-max','--spec-draft-p-min','--ctx-checkpoints','--override-tensor','--tensor-split','--n-gpu-layers',
                '--spec-draft-device','--threads','--threads-batch','--load-mode','--batch-size','--ubatch-size','--moe-cache-mib']:
            if flag in arguments:configuration[flag]=arguments[arguments.index(flag)+1]
        configuration['--no-op-offload']='--no-op-offload' in arguments
    messages=messages_for_tokens(args.tokens)
    print('Starting '+('prefix-reusing' if args.reuse_prefix else 'uncached')+' prompt:',args.tokens,flush=True)
    log_path=LOG_PATH
    log_offset=log_path.stat().st_size if log_path.exists() else 0
    start=time.monotonic()
    response=api('/v1/chat/completions',{'model':props['model_alias'],'messages':messages,
        'max_tokens':args.generate,'cache_prompt':args.reuse_prefix,'temperature':args.temperature,'seed':42,
        'chat_template_kwargs':{'enable_thinking':False,'reasoning_effort':'none'}},timeout=args.request_timeout)
    log_errors=[]
    if log_path.exists():
        with log_path.open() as log:
            log.seek(log_offset)
            log_errors=[line.strip() for line in log if ' E ' in line or 'GGML_ASSERT' in line]
    result={'server_errors':log_errors,'document_tokens':args.tokens,'elapsed_s':time.monotonic()-start,
        'label':args.label,'temperature':args.temperature,'prefix_reuse_requested':args.reuse_prefix,
        'messages_sha256':hashlib.sha256(json.dumps(messages,sort_keys=True).encode()).hexdigest(),
        'model':props['model_alias'],'context':props['default_generation_settings']['n_ctx'],'model_path':props.get('model_path'),
        'build':props.get('build_info'),
        'configuration':configuration,
        'usage':response.get('usage'),'timings':response.get('timings'),
        'finish_reason':response['choices'][0]['finish_reason'],
        'response':response['choices'][0]['message']}
    path=ROOT/f'probe-{args.tokens}-{time.time_ns()}.json'
    path.write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result,indent=2),flush=True)
    if log_errors:raise SystemExit('Server reported errors; exclude this run from performance comparisons.')
    if args.tokens>=50000 and response.get('usage',{}).get('prompt_tokens',0)<args.tokens:
        raise SystemExit('Full-context probe did not process the requested prompt token count.')


if __name__=='__main__':main()
