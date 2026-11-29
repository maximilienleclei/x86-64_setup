#!/usr/bin/env python3
"""Run a deterministic, uncached paired workload against the Flash-Next trial."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import time

HERE=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('probe',HERE.parent/'flash_next_probe.py')
probe=importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


def runtime():
    pid=subprocess.check_output(['systemctl','--user','show',probe.SERVER_UNIT,
        '-p','MainPID','--value'],text=True).strip()
    if probe.SERVER_UNIT == 'x86-64-setup-llm-server.service':
        pid=str(json.loads(Path('/home/max/app/Local AI/server-process.json').read_text())['pid'])
    proc=Path('/proc')/pid
    args=proc.joinpath('cmdline').read_bytes().decode().strip('\0').split('\0')
    environment=dict(item.split('=',1) for item in proc.joinpath('environ').read_bytes().decode().split('\0') if '=' in item)
    libraries=sorted({line.split()[-1] for line in proc.joinpath('maps').read_text().splitlines()
        if any(name in line for name in ['libggml-base.so','libggml-rpc.so','libggml-cpu.so','libggml-vulkan.so','libggml-cuda.so','libllama.so'])})
    result={'pid':int(pid),'command':args,'environment':{key:environment.get(key) for key in
        ['GGML_RPC_STAGE','GGML_RPC_STAGE_TRACE','GGML_RPC_LOCAL_COPY']},
        'binary_sha256':hashlib.sha256(Path(args[0]).read_bytes()).hexdigest(),
        'libraries':{name:hashlib.sha256(Path(name).read_bytes()).hexdigest() for name in libraries}}
    result['service_limits']=dict(line.split('=',1) for line in subprocess.check_output(['systemctl','--user','show',probe.SERVER_UNIT,'-p','MemoryMax,MemorySwapMax'],text=True).splitlines() if '=' in line)
    result['rpc_runtime']=probe.rpc_runtime() if '--rpc' in args else None
    power=Path('/sys/class/drm/card1/device/power_dpm_force_performance_level')
    result['amd_performance_level']=power.read_text().strip() if power.exists() else None
    for key in ['GGML_RPC_STAGE_COMPRESS','GGML_VK_TRIM_LOAD_STAGING']:
        result['environment'][key]=environment.get(key)
    if 'stage-build-vulkan' in args[0]:
        result['prototype_build']=json.loads((probe.ROOT/'stage-build.json').read_text())
    return result


def network():
    base=Path('/sys/class/net/enp16s0/statistics')
    return {key:int((base/key).read_text()) for key in ['rx_bytes','tx_bytes']} if base.exists() else {}


def process_io(pid):
    proc=Path('/proc')/str(pid)
    counters={key:int(value) for key,value in
        (line.split(':',1) for line in (proc/'io').read_text().splitlines())}
    fields=(proc/'stat').read_text().split()
    return {**{key:counters[key] for key in ['read_bytes','write_bytes']},
        'minor_faults':int(fields[9]),'major_faults':int(fields[11])}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--label',required=True)
    parser.add_argument('--compare',type=Path)
    parser.add_argument('--compare-quants',action='store_true',
        help='Record cross-quant differences without requiring identical generated outputs')
    parser.add_argument('--strict-cases',default='inventory,code,followup,tool',
        help='Comma-separated cases requiring exact output agreement; all differences are still recorded')
    parser.add_argument('--warm-each-case',action='store_true',
        help='Run each exact workload once before measuring it, to reduce file-cache differences')
    args=parser.parse_args()
    if args.compare_quants and not args.compare:
        parser.error('--compare-quants requires --compare.')
    if not set(args.strict_cases.split(',')) <= {'inventory','code','followup','tool'}:
        parser.error('Unknown strict case; use inventory,code,followup,tool.')
    props=probe.api('/props')
    if props['default_generation_settings']['n_ctx']<50000:
        raise SystemExit('Keep at least 50K configured context for this comparison.')
    log_path=probe.LOG_PATH
    run_log_offset=log_path.stat().st_size
    inventory=''.join(f'Module {i}: handle_{i}(request) validates input, reads record {i*7}, updates cache key {i*13}, and returns the result. Tests cover missing records and retries.\n' for i in range(12))
    code='Write Python code for a bounded LRU cache with get and put methods. Use OrderedDict. Include three unittest tests: eviction, updating an existing key, and moving a hit to the most recent position. Return only code.'
    cases=[('inventory',[{'role':'user','content':inventory+'\nGive three concrete improvements to validation and testing.'}],192,None),
        ('code',[{'role':'user','content':code}],192,None)]
    report={'label':args.label,'context':props['default_generation_settings']['n_ctx'],
        'build':props.get('build_info'),'runtime':runtime(),'warm_each_case':args.warm_each_case,'cases':[]}
    # Warm-up is separate from reported cases, including file-cache warm-up.
    probe.api('/v1/chat/completions',{'model':props['model_alias'],'messages':[{'role':'user','content':'Count from one to ten.'}],
        'temperature':0,'seed':42,'max_tokens':32,'cache_prompt':False,
        'chat_template_kwargs':{'enable_thinking':False,'reasoning_effort':'none'}})
    code_message=None
    for index in range(4):
        if index<2:
            name,messages,limit,tools=cases[index]
        elif index==2:
            name='followup'
            messages=[{'role':'user','content':code},code_message,
                {'role':'user','content':'Which additional test would catch an implementation that evicts the newest key? Answer briefly.'}]
            limit=96;tools=None
        else:
            name='tool'
            messages=[{'role':'user','content':'Find the definition of parse_settings using lookup_symbol.'}]
            tools=[{'type':'function','function':{'name':'lookup_symbol','description':'Find a named symbol.',
                'parameters':{'type':'object','properties':{'name':{'type':'string'}},'required':['name']}}}]
            limit=96
        request={'model':props['model_alias'],'messages':messages,'temperature':0,'seed':42,
            'max_tokens':limit,'cache_prompt':False,
            'chat_template_kwargs':{'enable_thinking':False,'reasoning_effort':'none'}}
        if tools:
            request.update(tools=tools,tool_choice={'type':'function','function':{'name':'lookup_symbol'}})
        if args.warm_each_case:probe.api('/v1/chat/completions',request)
        offset=log_path.stat().st_size
        io_before=process_io(report['runtime']['pid'])
        before=network();start=time.monotonic()
        response=probe.api('/v1/chat/completions',request)
        elapsed=time.monotonic()-start;after=network()
        io_after=process_io(report['runtime']['pid'])
        with log_path.open() as stream:
            stream.seek(offset);log=stream.read()
        errors=[line for line in log.splitlines() if ' E ' in line or 'GGML_ASSERT' in line]
        stage=[{key:int(value) for key,value in re.findall(r'(\w+)=(\d+)',line)}
            for line in log.splitlines() if 'rpc_stage_v1: steps=' in line]
        message=response['choices'][0]['message']
        tool_ok=True
        if tools:
            calls=message.get('tool_calls',[])
            tool_ok=len(calls)==1 and calls[0]['function']['name']=='lookup_symbol' and json.loads(
                calls[0]['function']['arguments'])=={'name':'parse_settings'}
        if index==1:code_message=message
        case={'name':name,'request':request,'response':response,'elapsed_s':elapsed,'server_errors':errors,
            'tool_ok':tool_ok,
            'process_io_delta':{key:io_after[key]-io_before[key] for key in io_before},
            'network_bytes':{key:after[key]-before[key] for key in before},
            'stages':{'calls':len(stage),'totals':{key:sum(row.get(key,0) for row in stage)
                for key in (stage[0] if stage else [])}}}
        report['cases'].append(case)
        print(name,json.dumps({'usage':response.get('usage'),'timings':response.get('timings'),
            'errors':len(errors),'stage_calls':len(stage)}),flush=True)
        if errors:break
    with log_path.open() as stream:
        stream.seek(run_log_offset);run_log=stream.read().splitlines()
    report['run_server_errors']=[line for line in run_log if ' E ' in line or 'GGML_ASSERT' in line]
    report['staging_trim_events']=[line for line in run_log if 'releasing load staging buffer' in line]
    if args.compare:
        reference=json.loads(args.compare.read_text())
        report['reference']=str(args.compare)
        report['strict_cases']=[] if args.compare_quants else args.strict_cases.split(',')
        report['compare_quants']=args.compare_quants
        report['comparison']=[{'name':current['name'],
            'strict':current['name'] in report['strict_cases'],
            'request_equal':current['request']==previous['request'],
            'request_equal_except_model':{k:v for k,v in current['request'].items() if k!='model'}==
                {k:v for k,v in previous['request'].items() if k!='model'},
            'content_equal':current['response']['choices'][0]['message'].get('content')==previous['response']['choices'][0]['message'].get('content'),
            'tool_calls_equal':[(x['function']['name'],json.loads(x['function']['arguments'])) for x in current['response']['choices'][0]['message'].get('tool_calls',[])]==
                [(x['function']['name'],json.loads(x['function']['arguments'])) for x in previous['response']['choices'][0]['message'].get('tool_calls',[])]}
            for current,previous in zip(report['cases'],reference['cases'])]
        report['incomplete']=len(report['cases'])!=len(reference['cases'])
    path=probe.ROOT/f'stage-benchmark-{args.label}-{time.time_ns()}.json'
    path.write_text(json.dumps(report,indent=2)+'\n')
    print(path,flush=True)
    if report.get('incomplete'):raise SystemExit('Incomplete comparison; reject benchmark.')
    if any(case['server_errors'] for case in report['cases']):raise SystemExit('Server errors; reject benchmark.')
    if report['run_server_errors']:raise SystemExit('Server errors during run/warm-up; reject benchmark.')
    if not all(case['tool_ok'] for case in report['cases']):raise SystemExit('Required tool call failed.')
    if (report['runtime']['environment'].get('GGML_RPC_STAGE')=='1'
            and report['runtime']['environment'].get('GGML_RPC_STAGE_TRACE')=='1'
            and not any(case['stages']['calls'] for case in report['cases'])):
        raise SystemExit('No stages executed; this is not a stage performance result.')
    if (report['runtime']['environment'].get('GGML_RPC_STAGE_COMPRESS')=='1'
            and not any(case['stages']['totals'].get('compressed',0) for case in report['cases'])):
        raise SystemExit('No compressed stages executed; reject compression result.')
    if args.compare and not all(all(row[key] for key in ['request_equal','content_equal','tool_calls_equal'])
            for row in report['comparison'] if row['strict']):
        raise SystemExit('Output or request mismatch; inspect comparison before accepting the stage engine.')
    if args.compare_quants and not all(row['request_equal_except_model'] for row in report['comparison']
            if row['name'] in ['inventory','code','tool']):
        raise SystemExit('Cross-quant fixed inputs differ; reject comparison.')


if __name__=='__main__':main()
