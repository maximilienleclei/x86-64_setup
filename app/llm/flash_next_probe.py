#!/usr/bin/env python3
"""Exercise Flash-Next with uncached prompts and record server timings."""
import argparse
import json
from pathlib import Path
import time
import urllib.request

ROOT=Path('/home/max/app/llm/flash-next')


def api(path,data=None,timeout=3600):
    body=None if data is None else json.dumps(data).encode()
    request=urllib.request.Request('http://127.0.0.1:8081'+path,data=body,headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(request,timeout=timeout) as response:return json.load(response)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tokens',type=int,default=1024)
    parser.add_argument('--generate',type=int,default=128)
    args=parser.parse_args()
    if not 1<=args.tokens<=50000 or not 1<=args.generate<=1024:
        parser.error('Use 1–50000 document tokens and 1–1024 output tokens.')
    props=api('/props')
    document=''.join(f'Module {i}: function handle_{i}(request): validate input, read record {i*7}, update cache key {i*13}, return the result. Tests cover missing records, retries, and concurrent callers.\n' for i in range(5000))
    tokens=api('/tokenize',{'content':document})['tokens']
    text=api('/detokenize',{'tokens':tokens[:args.tokens]})['content']
    messages=[{'role':'system','content':'You are a software engineer reviewing a synthetic repository inventory. Do not use tools.'},
        {'role':'user','content':text+'\nExplain how to improve validation and testing. Give concrete details.'}]
    print('Starting uncached prompt:',args.tokens,flush=True)
    start=time.monotonic()
    response=api('/v1/chat/completions',{'model':'flash-next-iq4-xs','messages':messages,
        'max_tokens':args.generate,'cache_prompt':False,'temperature':0.6,'seed':42,
        'chat_template_kwargs':{'enable_thinking':False,'reasoning_effort':'none'}})
    result={'document_tokens':args.tokens,'elapsed_s':time.monotonic()-start,
        'model':props['model_alias'],'context':props['default_generation_settings']['n_ctx'],
        'build':props.get('build_info'),
        'usage':response.get('usage'),'timings':response.get('timings'),
        'finish_reason':response['choices'][0]['finish_reason'],
        'response':response['choices'][0]['message']}
    path=ROOT/f'probe-{args.tokens}-{time.time_ns()}.json'
    path.write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result,indent=2),flush=True)


if __name__=='__main__':main()
