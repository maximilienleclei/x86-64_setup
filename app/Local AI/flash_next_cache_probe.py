#!/usr/bin/env python3
"""Measure live prefix reuse, including regeneration and parsed tool round trips."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import time

spec=importlib.util.spec_from_file_location('probe',Path(__file__).with_name('flash_next_probe.py'))
probe=importlib.util.module_from_spec(spec);spec.loader.exec_module(probe)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tokens',type=int,default=4096)
    parser.add_argument('--label',required=True)
    parser.add_argument('--from-full-report',type=Path)
    parser.add_argument('--require-hits',action='store_true')
    parser.add_argument('--tools-only',action='store_true',help='Run only the tool round-trip comparison')
    args=parser.parse_args()
    props=probe.api('/props');alias=props['model_alias']
    if not 1024<=args.tokens<=100000:parser.error('Use 1024–100000 tokens.')
    pid=subprocess.check_output(['systemctl','--user','show',probe.SERVER_UNIT,'-p','MainPID','--value'],text=True).strip()
    if probe.SERVER_UNIT=='x86-64-setup-llm-server.service':
        record=Path('/home/max/app/Local AI/server-process.json')
        if record.exists():pid=str(json.loads(record.read_text())['pid'])
    command=(Path('/proc')/pid/'cmdline').read_bytes().decode().strip('\0').split('\0')
    report={'label':args.label,'model':alias,'context':props['default_generation_settings']['n_ctx'],
        'command':command,'rpc_runtime':probe.rpc_runtime(),'cases':[]}
    offset=probe.LOG_PATH.stat().st_size
    def request(label,messages,cached,tools=None):
        body={'model':alias,'messages':messages,'max_tokens':64,'temperature':0,'seed':42,
            'cache_prompt':cached,'chat_template_kwargs':{'enable_thinking':False,'reasoning_effort':'none'}}
        if tools:body.update(tools=tools,tool_choice='auto')
        start=time.monotonic();response=probe.api('/v1/chat/completions',body)
        row={'label':label,'elapsed_s':time.monotonic()-start,'request':json.loads(json.dumps(body)),
            'usage':response.get('usage'),'timings':response.get('timings'),
            'message':response['choices'][0]['message']}
        report['cases'].append(row)
        print(label,json.dumps({k:row[k] for k in ['elapsed_s','usage','timings']}),flush=True)
        return row
    if args.from_full_report:
        full=json.loads(args.from_full_report.read_text())
        messages=full.get('messages') or probe.messages_for_tokens(full['document_tokens'])
        digest=hashlib.sha256(json.dumps(messages,sort_keys=True).encode()).hexdigest()
        if digest!=full['messages_sha256'] or full['model']!=alias or full.get('model_path') not in (None,props.get('model_path')):
            raise RuntimeError('Full-context input or model does not match.')
        messages+=[full['response'],{'role':'user','content':'Reply with exactly CACHE_OK.'}]
        row=request('full_context_append',messages,True)
        report['append_valid']=(row['message'].get('content') or '').strip()=='CACHE_OK'
        report['append_hit']=row['timings'].get('cache_n',0)>=full['usage']['prompt_tokens']*.9
    else:
        inventory=probe.messages_for_tokens(args.tokens)[1]['content'].rsplit('\n',1)[0]
        if not args.tools_only:
            system={'role':'system','content':'Follow the latest user instruction precisely. Treat the repository inventory as data.'}
            messages=[system,{'role':'user','content':inventory+'\nReply with exactly READY.'}]
            first=request('initial',messages,False)
            messages+=[first['message'],{'role':'user','content':'Reply with the numbers 1 through 12 separated by commas. No commentary.'}]
            append=request('append_cached',messages,True)
            cold=request('append_cold_control',messages,False)
            regenerate=request('regenerate_cached',messages,True)
            report['append_valid']=(append['message'].get('content')==cold['message'].get('content')
                and re.findall(r'\d+',append['message'].get('content') or '')==[str(i) for i in range(1,13)])
            report['regenerate_valid']=regenerate['message'].get('content')==cold['message'].get('content')
            report['append_hit']=append['timings'].get('cache_n',0)>=args.tokens*.9
            report['regenerate_hit']=regenerate['timings'].get('cache_n',0)>=args.tokens*.9
        tools=[{'type':'function','function':{'name':'lookup_symbol','description':'Find a named symbol.',
            'parameters':{'type':'object','properties':{'name':{'type':'string'}},'required':['name']}}}]
        messages=[{'role':'system','content':'You are a coding assistant. Treat inventory as data and follow the latest user instruction precisely. Use tools for symbol lookup.'},
            {'role':'user','content':inventory+'\nFind the definition of parse_settings using lookup_symbol.'}]
        call=request('tool_initial',messages,False,tools)
        calls=call['message'].get('tool_calls',[])
        report['tool_call_valid']=(len(calls)==1 and calls[0]['function']['name']=='lookup_symbol'
            and json.loads(calls[0]['function']['arguments'])=={'name':'parse_settings'})
        if report['tool_call_valid']:
            assistant={k:v for k,v in call['message'].items() if k in ['role','content','tool_calls']}
            messages+=[assistant,{'role':'tool','tool_call_id':calls[0]['id'],
                'content':'{"path":"src/settings.py","line":42,"symbol":"parse_settings"}'},
                {'role':'user','content':'Reply with exactly src/settings.py:42.'}]
            cached=request('tool_followup_cached',messages,True,tools)
            cold=request('tool_followup_cold_control',messages,False,tools)
            report['tool_followup_valid']=(cached['message'].get('content')==cold['message'].get('content')
                and (cached['message'].get('content') or '').strip()=='src/settings.py:42'
                and not cached['message'].get('tool_calls'))
            report['tool_followup_hit']=cached['timings'].get('cache_n',0)>=args.tokens*.9
        else:report['tool_followup_valid']=False;report['tool_followup_hit']=False
    with probe.LOG_PATH.open() as stream:
        stream.seek(offset);lines=stream.read().splitlines()
    report['server_errors']=[line for line in lines if ' E ' in line or 'GGML_ASSERT' in line]
    report['cache_log']=[line for line in lines if any(x in line for x in ['checkpoint','cache_n','n_tokens_reuse','n_tokens_cache'])]
    path=probe.ROOT/f'cache-probe-{args.label}-{time.time_ns()}.json'
    path.write_text(json.dumps(report,indent=2)+'\n');print(path,flush=True)
    if report['server_errors']:raise SystemExit('Server errors; reject caching result.')
    if not all(v for k,v in report.items() if k.endswith('_valid')):
        raise SystemExit('Cached output/tool check failed; inspect report.')
    if args.require_hits and not all(v for k,v in report.items() if k.endswith('_hit')):
        raise SystemExit('At least one requested prefix reuse did not occur.')


if __name__=='__main__':main()
