#!/usr/bin/env python3
"""Run adaptive preset experiments from JSON jobs, preserving the user's profile."""
import importlib.util
import hashlib
import json
from pathlib import Path
import shlex
import signal
import subprocess
import time

spec=importlib.util.spec_from_file_location('sweep',Path(__file__).with_name('mtp_sweep.py'))
sweep=importlib.util.module_from_spec(spec);spec.loader.exec_module(sweep)
llm=sweep.llm
ROOT=Path('/home/max/app/Local AI/preset-tuning')


def auto_ffn_experiment(job):
    """Find minimal dense FFN CPU placement with a small margin above reserves."""
    profile=llm.resolve_profile(job['mode'],job['model'])
    if profile.get('engine')=='flash-next':raise ValueError('Automatic FFN tuning is only for 27B profiles.')
    names=['legion','desktop'] if job['mode']=='legtop' else [job['mode']]
    previous=profile.get('cpu_ffn_layers',[])
    counts={name:sum((layer<32 if name=='legion' else layer>=32) for layer in previous)
            if job['mode']=='legtop' else len(previous) for name in names}
    trials=[];fault=None
    def trial(candidate):
        nonlocal fault
        layers=[]
        for name,count in candidate.items():
            layers.extend(range(count) if job['mode']=='legtop' and name=='legion' else range(64-count,64))
        child={**job,'auto_cpu_ffn':False,'phase':'allocation','cpu_ffn_layers':sorted(layers),
               'label':job['label']+'-alloc-'+'-'.join(str(candidate[n]) for n in names)}
        result=experiment(child)
        free={name:result.get('memory_after',{}).get(name,{}).get('memory',{}).get(name,{}).get('free_mib',0) for name in names}
        trials.append({'label':child['label'],'counts':dict(candidate),'free_vram_mib':free,'error':result.get('error')})
        if result.get('gpu_unavailable'):fault=result
        detail=(str(result.get('error'))+json.dumps(result.get('failure_logs',{}))).lower()
        if result.get('error') and (any(word in detail for word in ('device lost','reset required','vk_error_device_lost'))
                or not any(word in detail for word in
                ('failed to allocate','alloc_tensor_range','out of memory','outofdevicememory',
                 'out_of_device_memory','memory allocation','insufficient free vram','residency','allocations spilled'))):
            fault=result
        return not result.get('error') and all(
            free[name] >= llm.vram_reserve(profile, name) + 64 for name in names),child
    ok,chosen=trial(counts)
    if not ok and not fault:
        for seed in (8,16,24,32):
            counts={name:max(seed,counts[name]) for name in names};ok,chosen=trial(counts)
            if ok or fault:break
    if ok:
        for name in names:
            low,high=0,counts[name]
            while low<high and not fault:
                middle=(low+high)//2;candidate={**counts,name:middle}
                fit,child=trial(candidate)
                if fit:high=middle;chosen=child
                else:low=middle+1
            counts[name]=high
        ok,chosen=trial(counts) if not fault else (False,chosen)
    if fault or not ok:
        result=fault or {'job':job,'error':'No dense placement met the application reserve margin.'}
        result={**result,'job':job,'placement_trials':trials}
    else:
        result=experiment({**chosen,'label':job['label'],'phase':job['phase'],
                           **({'occupied':job['occupied']} if 'occupied' in job else {})})
        result['job']=job;result['placement_trials']=trials
    llm.atomic_json(ROOT/'results'/(job['label']+'.json'),result)
    return result


def native_experiment(job):
    """Run standalone Legion tests at its loopback API, without an SSH tunnel."""
    print('START',job['label'],'(native Legion client)',flush=True)
    # Retire the prior multi-host test from its existing controller before
    # switching to a native client, which should not need reverse SSH access.
    llm.run_stop()
    host=llm.Host('legion')
    helpers={name:Path(__file__).with_name(name).read_text() for name in ('mtp_sweep.py','preset_tune_queue.py')}
    version=hashlib.sha256((str(host.script)+json.dumps(helpers,sort_keys=True)).encode()).hexdigest()[:16]
    folder=llm.ROOT/'benchmark-launchers'/version
    payload={'base':str(host.script.parent),'folder':str(folder),'helpers':helpers,'job':job}
    program='''import importlib.util,json,shutil,sys
from pathlib import Path
data=json.load(sys.stdin);folder=Path(data['folder'])
if not folder.exists():
    shutil.copytree(data['base'],folder)
    for name,content in data['helpers'].items():(folder/name).write_text(content)
spec=importlib.util.spec_from_file_location('native_queue',folder/'preset_tune_queue.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
try:
    report=module.experiment(data['job'])
finally:
    module.llm.run_stop()
print('_NATIVE_REPORT_'+json.dumps(report))
'''
    result=subprocess.run(host.ssh+['python3 -c '+shlex.quote(program)],input=json.dumps(payload),
                          text=True,capture_output=True,check=True)
    report=json.loads(result.stdout.rsplit('_NATIVE_REPORT_',1)[1])
    llm.atomic_json(ROOT/'results'/(job['label']+'.json'),report)
    print('RESULT',job['label'],'score',report.get('score_s'),'coding',report.get('coding_tps'),'error',report.get('error'),flush=True)
    return report


def experiment(job):
    if job.get('native_client') and job['mode']=='legion' and llm.local_host()!='legion':
        return native_experiment(job)
    if job.get('auto_cpu_ffn'):return auto_ffn_experiment(job)
    profile=llm.resolve_profile(job['mode'],job['model'])
    if job.get('capacity_trial'):
        if not profile.get('single_host') or profile.get('engine')!='flash-next' or not 4096<=job['context']<=262144 or job['context']%256:
            raise ValueError('Capacity trials require a standalone Flash-Next context within the native 256K limit.')
        profile.update(ceiling=262144,context=job['context'],cut=262144-job['context'])
    else:
        profile=llm.resolve_profile(job['mode'],job['model'],context=job['context'])
    if 'target_quant' in job:
        quant=job['target_quant']
        if not profile.get('single_host') or profile.get('engine')!='flash-next' or quant not in llm.flash_profiles().trial().MODEL_SHARDS:
            raise ValueError('Quant trials require a supported standalone Flash-Next quant.')
        profile['model']=quant
    profile.setdefault('reserve_vram_mib',llm.MANIFEST['settings']['reserve_mib'])
    profile.setdefault('reserve_ram_mib',3072)
    for key in ('placement','mtp_depth','mtp_p_min','threads','threads_batch','rpc_threads','draft_cache','cpu_ffn_layers','batch','microbatch','cpu_output','prefill_ram_mib','cuda_graphs','tensor_split'):
        if key in job:profile[key]=job[key]
    report={'job':job,'profile':profile,'started_at':time.time(),
            'benchmark_version':getattr(sweep,'BENCHMARK_VERSION',1)}
    hosts=['desktop','legion'] if profile['mode']=='legtop' else [profile['server_host']]
    print('START',job['label'],flush=True)
    try:
        current=llm.agent('state',{}) or {}
        identical=all(current.get(k,0.0 if k=='mtp_p_min' else None)==v for k,v in profile.items())
        if identical:
            try:identical=sweep.api('/health').get('status')=='ok'
            except Exception:identical=False
        with sweep.Telemetry(job['mode'],ROOT/'requests'/job['label']/'startup-gpu.jsonl') as startup:
            if not identical:llm.run_start(profile)
        report['startup_gpu_samples']=startup.rows
        report['memory_before']={host:llm.Host(host).call('status') for host in hosts}
        report['ram_before']={host:llm.Host(host).call('ram') for host in hosts}
        report['command']=llm.server_command(profile)
        sweep.ROOT=ROOT/'requests'/job['label'];sweep.ROOT.mkdir(parents=True,exist_ok=True)
        if job['phase']!='allocation':
            log_start=llm.ROOT.joinpath('server.log').stat().st_size if profile['server_host']=='desktop' else None
            report['cases'],report['gpu_samples']=sweep.suite(job['mode'],job.get('occupied',0),
                repetitions=job.get('repetitions',1 if job['phase']=='screen' else 2),
                minimum_tps=0 if job.get('collect_below_floor') else 10)
            if log_start is not None:
                with llm.ROOT.joinpath('server.log').open() as stream:stream.seek(log_start);log=stream.read()
            else:log=llm.Host(profile['server_host']).call('log')
            report['server_errors']=[line for line in log.splitlines() if ' E ' in line or 'GGML_ASSERT' in line]
            if report['server_errors']:report['error']='Server errors'
            report['score_s']=sweep.score(report)
            code=[row for row in report['cases'] if row['name'] in ('code','edit')]
            report['coding_tps']=[(attempt.get('timings') or {}).get('predicted_per_second',0)
                                  for row in code for attempt in row.get('attempts',[row])]
            report['speed_floor_passed']=report['score_s'] is not None and min(report['coding_tps'],default=0)>=10
        report['memory_after']={host:llm.Host(host).call('status') for host in hosts}
        report['ram_after']={host:llm.Host(host).call('ram') for host in hosts}
        report['headroom_passed']=all(
            report['memory_after'][host]['memory'].get(host,{}).get('free_mib',0)>=llm.vram_reserve(profile,host)
            and report['ram_after'][host]['available_mib']>=llm.ram_reserve(profile,host) for host in hosts)
        if not report['headroom_passed']:
            report['error']='Application headroom fell below its reserve after the workload.'
            report['speed_floor_passed']=False
            report['score_s']=None
    except Exception as error:
        report['error']=repr(error)
        report['failure_logs']={}
        for host in hosts:
            try:
                report['failure_logs'][host]={role:llm.Host(host).call('log',{'role':role}) for role in ('server','rpc')}
            except Exception as log_error:report['failure_logs'][host]={'error':repr(log_error)}
        if 'legion' in hosts:
            try:llm.Host('legion').call('cuda_check')
            except Exception as gpu_error:
                report['gpu_unavailable']=True
                report['gpu_error']=repr(gpu_error)
    report['ended_at']=time.time()
    llm.atomic_json(ROOT/'results'/(job['label']+'.json'),report)
    print('RESULT',job['label'],'score',report.get('score_s'),'coding',report.get('coding_tps'),'error',report.get('error'),flush=True)
    return report


def main():
    def stop(signum,frame):raise KeyboardInterrupt('Restoring the original profile')
    signal.signal(signal.SIGTERM,stop)
    for name in ('queue','results','processed'):ROOT.joinpath(name).mkdir(parents=True,exist_ok=True)
    original=llm.agent('state',{})
    llm.atomic_json(ROOT/'queue-original-profile.json',original)
    idle_since=time.monotonic()
    gpu_unavailable=False
    try:
        while True:
            jobs=sorted(ROOT.joinpath('queue').glob('*.json'))
            if not jobs:
                if time.monotonic()-idle_since>=60 or ROOT.joinpath('STOP').exists():break
                time.sleep(1);continue
            path=jobs[0];job=json.loads(path.read_text())
            if not ROOT.joinpath('results',job['label']+'.json').exists():
                result=experiment(job)
                gpu_unavailable=result.get('gpu_unavailable',False)
            path.rename(ROOT/'processed'/path.name)
            if gpu_unavailable:
                print('GPU_UNAVAILABLE: stopping the queue; remaining jobs retained.',flush=True)
                break
            idle_since=time.monotonic()
    finally:
        print('RESTORE_ORIGINAL_PROFILE',flush=True)
        if original and not (gpu_unavailable and 'legion' in original.get('hosts',[])):llm.run_start(original)
        else:llm.run_stop()


if __name__=='__main__':main()
