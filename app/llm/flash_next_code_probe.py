#!/usr/bin/env python3
"""Edit a full-context question and measure coding with the retained prefix."""
import argparse
import ast
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import time

spec=importlib.util.spec_from_file_location('probe',Path(__file__).with_name('flash_next_probe.py'))
probe=importlib.util.module_from_spec(spec);spec.loader.exec_module(probe)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--from-full-report',required=True,type=Path)
    parser.add_argument('--label',required=True)
    args=parser.parse_args()
    full=json.loads(args.from_full_report.read_text());props=probe.api('/props')
    messages=probe.messages_for_tokens(full['document_tokens'])
    digest=hashlib.sha256(json.dumps(messages,sort_keys=True).encode()).hexdigest()
    if digest!=full['messages_sha256'] or full['model']!=props['model_alias'] or full.get('model_path') not in (None,props.get('model_path')):
        raise RuntimeError('Full-context input/model mismatch.')
    messages[-1]['content']=messages[-1]['content'].rsplit('\n',1)[0]+'\n'+(
        'Write Python code for LRUCache(capacity) using OrderedDict. get(key) returns -1 if missing. '
        'put(key, value) inserts or updates and evicts the least recently used entry when full. '
        'Include unittest tests for eviction, updating an existing key, moving a hit to the most recent position, '
        'and a missing key. Return only code.')
    offset=probe.LOG_PATH.stat().st_size
    start=time.monotonic()
    response=probe.api('/v1/chat/completions',{'model':props['model_alias'],'messages':messages,
        'max_tokens':900,'cache_prompt':True,'temperature':0,'seed':42,
        'chat_template_kwargs':{'enable_thinking':False,'reasoning_effort':'none'}})
    elapsed=time.monotonic()-start
    message=response['choices'][0]['message'];content=message.get('content') or ''
    match=re.search(r'```(?:python)?\s*\n(.*?)```',content,re.S)
    code=(match[1] if match else content).strip()+'\n'
    stamp=time.time_ns();code_path=probe.ROOT/f'code-{args.label}-{stamp}.py'
    code_path.write_text(code)
    syntax_error=None
    try:ast.parse(code)
    except SyntaxError as error:syntax_error=str(error)
    with probe.LOG_PATH.open() as stream:
        stream.seek(offset);lines=stream.read().splitlines()
    result={'label':args.label,'model':props['model_alias'],'model_path':props.get('model_path'),'context':props['default_generation_settings']['n_ctx'],
        'document_tokens':full['document_tokens'],'source_full_report':args.from_full_report.name,
        'messages':messages,'messages_sha256':hashlib.sha256(json.dumps(messages,sort_keys=True).encode()).hexdigest(),
        'elapsed_s':elapsed,'usage':response.get('usage'),'timings':response.get('timings'),
        'finish_reason':response['choices'][0]['finish_reason'],'response':message,
        'code_path':str(code_path),'syntax_error':syntax_error,
        'server_errors':[line for line in lines if ' E ' in line or 'GGML_ASSERT' in line],
        'cache_log':[line for line in lines if 'checkpoint' in line or 'n_tokens_reuse' in line]}
    path=probe.ROOT/f'code-probe-{args.label}-{stamp}.json'
    path.write_text(json.dumps(result,indent=2)+'\n')
    print(path,flush=True);print(json.dumps({k:result[k] for k in ['elapsed_s','usage','timings','finish_reason','syntax_error','server_errors']}),flush=True)
    if result['server_errors']:raise SystemExit('Server errors; reject coding result.')
    if syntax_error or result['finish_reason']!='stop':raise SystemExit('Generated code was not complete Python.')
    if result['timings'].get('cache_n',0)<full['usage']['prompt_tokens']*.9:
        raise SystemExit('Prefix reuse failed; do not count this as a cached coding run.')


if __name__=='__main__':main()
