#!/usr/bin/env python3
"""Run adaptive preset experiments from JSON jobs, preserving the user's profile."""
import importlib.util
import json
from pathlib import Path
import signal
import time

spec=importlib.util.spec_from_file_location('sweep',Path(__file__).with_name('mtp_sweep.py'))
sweep=importlib.util.module_from_spec(spec);spec.loader.exec_module(sweep)
llm=sweep.llm
ROOT=Path('/home/max/app/llm/preset-tuning')


def experiment(job):
    profile=llm.resolve_profile(job['mode'],job['model'])
    if job.get('capacity_trial'):
        if not profile.get('single_host') or profile.get('engine')!='flash-next' or not 4096<=job['context']<=262144 or job['context']%256:
            raise ValueError('Capacity trials require a standalone Flash-Next context within the native 256K limit.')
        profile.update(ceiling=262144,context=job['context'],cut=262144-job['context'])
    else:
        profile=llm.resolve_profile(job['mode'],job['model'],context=job['context'])
    for key in ('placement','mtp_depth','mtp_p_min','threads','threads_batch','rpc_threads','draft_cache'):
        if key in job:profile[key]=job[key]
    report={'job':job,'profile':profile,'started_at':time.time()}
    print('START',job['label'],flush=True)
    try:
        current=llm.agent('state',{}) or {}
        identical=all(current.get(k,0.0 if k=='mtp_p_min' else None)==v for k,v in profile.items())
        if identical:
            try:identical=sweep.api('/health').get('status')=='ok'
            except Exception:identical=False
        if not identical:llm.run_start(profile)
        hosts=['desktop','legion'] if profile['mode']=='legtop' else [profile['server_host']]
        report['memory_before']={host:llm.Host(host).call('status') for host in hosts}
        report['command']=llm.server_command(profile)
        sweep.ROOT=ROOT/'requests'/job['label'];sweep.ROOT.mkdir(parents=True,exist_ok=True)
        if job['phase']!='allocation':
            log_start=llm.ROOT.joinpath('server.log').stat().st_size if profile['server_host']=='desktop' else None
            report['cases'],report['gpu_samples']=sweep.suite(job['mode'],job.get('occupied',0),
                repetitions=1 if job['phase']=='screen' else 2)
            if log_start is not None:
                with llm.ROOT.joinpath('server.log').open() as stream:stream.seek(log_start);log=stream.read()
            else:log=llm.Host(profile['server_host']).call('log')
            report['server_errors']=[line for line in log.splitlines() if ' E ' in line or 'GGML_ASSERT' in line]
            if report['server_errors']:report['error']='Server errors'
            report['score_s']=sweep.score(report)
            code=[row for row in report['cases'] if row['name'] in ('code','edit')]
            report['coding_tps']=[(row.get('timings') or {}).get('predicted_per_second',0) for row in code]
            report['speed_floor_passed']=report['score_s'] is not None and min(report['coding_tps'],default=0)>=10
        report['memory_after']={host:llm.Host(host).call('status') for host in hosts}
    except Exception as error:report['error']=repr(error)
    report['ended_at']=time.time()
    llm.atomic_json(ROOT/'results'/(job['label']+'.json'),report)
    print('RESULT',job['label'],'score',report.get('score_s'),'coding',report.get('coding_tps'),'error',report.get('error'),flush=True)


def main():
    def stop(signum,frame):raise KeyboardInterrupt('Restoring the original profile')
    signal.signal(signal.SIGTERM,stop)
    for name in ('queue','results','processed'):ROOT.joinpath(name).mkdir(parents=True,exist_ok=True)
    original=llm.agent('state',{})
    llm.atomic_json(ROOT/'queue-original-profile.json',original)
    idle_since=time.monotonic()
    try:
        while True:
            jobs=sorted(ROOT.joinpath('queue').glob('*.json'))
            if not jobs:
                if time.monotonic()-idle_since>=60 or ROOT.joinpath('STOP').exists():break
                time.sleep(1);continue
            path=jobs[0];job=json.loads(path.read_text())
            if not ROOT.joinpath('results',job['label']+'.json').exists():experiment(job)
            path.rename(ROOT/'processed'/path.name)
            idle_since=time.monotonic()
    finally:
        print('RESTORE_ORIGINAL_PROFILE',flush=True)
        if original:llm.run_start(original)
        else:llm.run_stop()


if __name__=='__main__':main()
