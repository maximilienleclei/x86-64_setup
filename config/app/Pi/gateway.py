import asyncio,hashlib,json,socket,ipaddress,os,time
from pathlib import Path
from urllib.parse import urlsplit
from aiohttp import web,ClientSession,ClientTimeout,TCPConnector
from aiohttp.resolver import DefaultResolver
from bs4 import BeautifulSoup
from provider_config import approvals_socket,mirror_socket,read_key,session_info,session_provider
R=Path(os.environ.get('PI_HOME','/home/max/app/Pi')); SEARCH_PORT=int(os.environ.get('PI_SEARCH_PORT','18088')); approval_lock=asyncio.Lock(); cloud_approved=set()
LLM=os.environ.get('PI_LLM','/usr/local/lib/x86-64-setup-llm/llm.py'); switch_lock=asyncio.Lock(); switching={}

def authorise(req,cloud=False,local=False):
 token=req.headers.get('x-api-key') or req.headers.get('Authorization','').removeprefix('Bearer ')
 try:provider=session_provider(R,token)
 except ValueError as error:
  raise web.HTTPUnauthorized(text=json.dumps({'type':'error','error':{'type':'authentication_error','message':str(error)}}),content_type='application/json')
 if local and provider=='free':
  # A host session runs its tools with the user's full access: a local model never drives one.
  raise web.HTTPForbidden(text='This Pi session runs on the host, where local models are not allowed: start a sandboxed one with pi --model <preset>.')
 if cloud and provider not in ('anthropic','free') and token not in cloud_approved:
  # A local session may switch to Claude from /model, but only after the user approves on the host.
  if req.method!='POST':raise web.HTTPForbidden(text=json.dumps({'type':'error','error':{'type':'permission_error','message':'Approve cloud use for this Pi session first.'}}),content_type='application/json')
  return token
 return None

def unrestricted(req):
 token=req.headers.get('Authorization','').removeprefix('Bearer ')
 try:return session_provider(R,token)=='free'
 except ValueError:return False

async def forward(req,target,body=None,headers=None,out=None):
 # A cold 100K local prefill already takes >15 minutes; larger windows take longer.
 async with ClientSession(timeout=ClientTimeout(total=21600,sock_connect=15)) as s:
  async with s.request(req.method,target,json=body,headers=headers,params=req.query,allow_redirects=False) as r:
   response_headers={'Content-Type':r.headers.get('Content-Type','application/json')}
   for name in ['request-id','x-request-id','retry-after','cache-control']:
    if name in r.headers:response_headers[name]=r.headers[name]
   if out is None:out=web.StreamResponse(status=r.status,headers=response_headers);await out.prepare(req)
   async for b in r.content.iter_any():await out.write(b)
   await out.write_eof();return out

async def anthropic(req):
 pending=authorise(req,cloud=True)
 try:key=read_key(R)
 except (ValueError,OSError) as error:
  raise web.HTTPUnauthorized(text=json.dumps({'type':'error','error':{'type':'authentication_error','message':str(error)}}),content_type='application/json')
 if pending:
  try:await approve('Send this Pi conversation to Anthropic?','A local Pi session selected a Claude model. Allowing sends this conversation, file contents and tool results to Anthropic for the rest of this session.',note='Choose Block to keep everything local.',ok='Allow this session',token=pending)
  except web.HTTPForbidden:raise web.HTTPForbidden(text=json.dumps({'type':'error','error':{'type':'permission_error','message':'Cloud use was not approved. Pick a local model, or approve when asked.'}}),content_type='application/json')
  cloud_approved.add(pending)
 body=await req.json() if req.method=='POST' else None
 if body is not None and (not isinstance(body.get('model'),str) or not body['model'].startswith('claude-')):
  raise web.HTTPBadRequest(text='Choose an Anthropic Claude model.')
 headers={'x-api-key':key,'anthropic-version':req.headers.get('anthropic-version','2023-06-01')}
 for name in ['anthropic-beta','anthropic-workspace-id']:
  if name in req.headers:headers[name]=req.headers[name]
 # The destination is fixed; clients cannot select an arbitrary host or URL.
 return await forward(req,'https://api.anthropic.com'+req.path.removeprefix('/anthropic'),body,headers)
def request_token(req):
 return req.headers.get('x-api-key') or req.headers.get('Authorization','').removeprefix('Bearer ')

async def ask_phone(hub_session,kind,value,note,ok,desktop=None):
 # Pi Remote's hub (its socket is hidden from the sandbox) puts the question
 # on the phone. True/False: its answer. None: the hub doesn't show this
 # session, or isn't running. When the desktop answers first this is
 # cancelled with desktop['answer'] set, and the phone's question goes away.
 try:
  reader,writer=await asyncio.wait_for(asyncio.open_unix_connection(str(approvals_socket(R))),5)
 except (OSError,asyncio.TimeoutError):return None
 try:
  writer.write((json.dumps({'session':hub_session,'title':kind,'text':value,'note':note,'ok':ok})+'\n').encode());await writer.drain()
  answer=json.loads(await asyncio.wait_for(reader.readline(),185) or b'{}')
  return None if answer.get('absent') else answer.get('approved') is True
 except asyncio.CancelledError:
  if desktop and 'answer' in desktop:writer.write((json.dumps({'answered':desktop['answer']})+'\n').encode())
  raise
 except (OSError,ValueError,AttributeError,asyncio.TimeoutError):return None
 finally:writer.close()

async def ask_desktop(kind,value,note,ok):
 p=await asyncio.create_subprocess_exec('/usr/bin/zenity','--question','--no-markup','--title=Pi: outgoing web request','--width=650','--ok-label='+ok,'--cancel-label=Block','--text='+kind+'\n\n'+value+'\n\n'+note)
 try:return await asyncio.wait_for(p.wait(),180)==0
 except asyncio.TimeoutError:return False
 finally:
  if p.returncode is None:p.kill();await p.wait()

async def approve(kind,value,note='This query or URL will leave your machine. Your chat history is not included.',ok='Allow once',token=None):
 try:approver=session_info(R,token).get('approver','') if token else ''
 except ValueError:approver=''
 async with approval_lock:
  if approver.startswith('remote:'):
   # A session Pi Remote started: only its phone answers.
   ok=await ask_phone(approver.removeprefix('remote:'),kind,value,note,ok) is True;by='phone'
  else:
   # A terminal session asks on the desktop, and on the phone too while it
   # is shown there (Pi Remote knows it by its mirror key): first answer wins.
   desktop={};asks={asyncio.ensure_future(ask_desktop(kind,value,note,ok)):'desktop'}
   if token:asks[asyncio.ensure_future(ask_phone(hashlib.sha256(token.encode()).hexdigest()[:8],kind,value,note,ok,desktop))]='phone'
   pending=set(asks);answer=None
   while answer is None:
    done,pending=await asyncio.wait(pending,return_when=asyncio.FIRST_COMPLETED)
    for task in done:
     if task.result() is not None and answer is None:answer,by=task.result(),asks[task]
   desktop['answer']=answer
   for task in pending:task.cancel()
   await asyncio.gather(*pending,return_exceptions=True)
   ok=answer
  with (R/'logs/web-requests.jsonl').open('a') as f:f.write(json.dumps({'time':time.time(),'kind':kind,'value':value,'approved':ok,'by':by})+'\n')
  if not ok:raise web.HTTPForbidden(text='User declined or approval timed out.')
class PublicResolver(DefaultResolver):
 async def resolve(self,host,port=0,family=socket.AF_INET):
  records=await super().resolve(host,port,family)
  if not records or any(not ipaddress.ip_address(r['host']).is_global for r in records):raise OSError('Private/local destinations blocked')
  return records
async def search(req):
 d=await req.json();q=d.get('query','')
 if not isinstance(q,str) or not 1<=len(q)<=500:raise web.HTTPBadRequest()
 if not unrestricted(req):await approve('Search engines will receive:',q,token=request_token(req))
 async with ClientSession(timeout=ClientTimeout(total=35)) as s:
  async with s.get(f'http://127.0.0.1:{SEARCH_PORT}/search',params={'q':q,'format':'json'}) as r:
   r.raise_for_status();data=await r.json()
 return web.json_response({'query':q,'results':[{k:x.get(k) for k in ['title','url','content','engines']} for x in data.get('results',[])[:8]],'unresponsive_engines':data.get('unresponsive_engines',[])})
async def fetch(req):
 d=await req.json();url=d.get('url','')
 if not isinstance(url,str) or len(url)>2000:raise web.HTTPBadRequest()
 if unrestricted(req):
  async with ClientSession() as s:
   async with s.get(url) as r:
    r.raise_for_status()
    return web.json_response({'url':str(r.url),'text':await r.text(errors='replace')})
 await approve('Fetch public page:',url,token=request_token(req))
 async with ClientSession(connector=TCPConnector(resolver=PublicResolver(),use_dns_cache=False),timeout=ClientTimeout(total=30),headers={'User-Agent':'PiLocalResearch/1.0'}) as s:
  for _ in range(5):
   u=urlsplit(url)
   if u.scheme!='https' or not u.hostname or u.username or u.password or (u.port not in [None,443]):raise web.HTTPBadRequest(text='Only public HTTPS URLs on port 443 allowed')
   try:literal=ipaddress.ip_address(u.hostname)
   except ValueError:literal=None
   if literal is not None and not literal.is_global:raise web.HTTPBadRequest(text='Private/local destinations blocked')
   async with s.get(url,allow_redirects=False) as r:
    if r.status in [301,302,303,307,308]:
     from urllib.parse import urljoin
     url=urljoin(url,r.headers['Location']);await approve('Follow redirect to:',url,token=request_token(req));continue
    r.raise_for_status()
    if not any(t in r.headers.get('Content-Type','') for t in ['text/','application/json']):raise web.HTTPBadRequest(text='Only text pages supported')
    chunks=[];size=0
    async for b in r.content.iter_chunked(65536):
     size+=len(b)
     if size>2_000_000:raise web.HTTPBadRequest(text='Page exceeds 2 MB limit')
     chunks.append(b)
    text=b''.join(chunks).decode('utf-8',errors='replace');soup=BeautifulSoup(text,'html.parser')
    for tag in soup(['script','style','noscript','nav','footer']):tag.decompose()
    return web.json_response({'url':url,'text':soup.get_text(' ',strip=True)[:24000]})
 raise web.HTTPBadRequest(text='Too many redirects')
async def llm_run(*arguments,sink=None):
 """Run the LLM controller on this host; returns (exit code, output). sink gets each line."""
 p=await asyncio.create_subprocess_exec('/usr/bin/python3',LLM,*arguments,stdin=asyncio.subprocess.DEVNULL,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.STDOUT)
 lines=[]
 async for raw in p.stdout:
  line=raw.decode(errors='replace').rstrip()
  lines.append(line)
  if sink:await sink(line)
 return await p.wait(),'\n'.join(lines)
async def presets():
 # Not cached: cheap, and always the installed controller's view (its own presets, then the other machine's).
 code,out=await llm_run('profiles','--json')
 if code:raise web.HTTPServiceUnavailable(text='Cannot list local presets: '+out[-500:])
 return {x['name']:x for x in json.loads(out)}
async def current():
 """The presets this machine reaches now: its own model, and the other machine's through the tunnel."""
 code,out=await llm_run('current');return set(out.split()) if code==0 else set()
class SwitchFailed(Exception):pass
async def switch(preset,progress=None):
 """Make preset the running model. Concurrent requests for it share one load, and a client disconnect never abandons it."""
 async def work():
  async with switch_lock:
   if preset in await current():return
   async def note(line):
    for f in list(listeners):await f(line)
   code,out=await llm_run('start',preset,sink=note)
   if code:raise SwitchFailed(out[-1500:] or 'llm start failed')
 listeners=switching.setdefault(preset,{'task':None,'listeners':set()})['listeners']
 entry=switching[preset]
 if progress:listeners.add(progress)
 if entry['task'] is None or entry['task'].done():
  entry['task']=asyncio.create_task(work())
  entry['task'].add_done_callback(lambda t:(switching.pop(preset,None),t.exception()))
 try:await asyncio.shield(entry['task'])
 finally:listeners.discard(progress)
async def llm_start(req):
 """Load a preset when the user picks it in /model. Progress streams back as plain text."""
 authorise(req,local=True)
 d=await req.json()
 if d.get('preset') not in await presets():raise web.HTTPBadRequest(text='Choose a local preset from /model')
 out=web.StreamResponse(headers={'Content-Type':'text/plain; charset=utf-8','Cache-Control':'no-cache'});await out.prepare(req)
 async def write(line):await out.write((line+'\n').encode())
 try:await switch(d['preset'],write);await write('Ready: '+d['preset'])
 except SwitchFailed as error:await write('FAILED: '+str(error))
 await out.write_eof();return out
async def model(req):
 authorise(req,local=True)
 path=req.path
 if path=='/v1/models' and req.method=='GET':
  return web.json_response({'object':'list','data':[{'id':x,'object':'model'} for x in sorted(await presets())]})
 if path!='/v1/chat/completions' or req.method!='POST':raise web.HTTPForbidden()
 d=await req.json()
 preset=d.get('model')
 rows=await presets()
 if not isinstance(preset,str) or preset not in rows:raise web.HTTPBadRequest(text='Choose a local preset from /model')
 for m in d.get('messages',[]):
  if isinstance(m.get('content'),list):
   if any(x.get('type')!='text' or not isinstance(x.get('text'),str) for x in m['content']):raise web.HTTPBadRequest(text='Text-only model gateway')
   m['content']='\n'.join(x['text'] for x in m['content'])
  if m.get('content') is not None and not isinstance(m['content'],str):raise web.HTTPBadRequest(text='Text-only model gateway')
 # Pi's thinking levels in the names this model's template knows (Qwen4: medium -> high).
 efforts=rows[preset].get('reasoning_efforts') or {}
 if d.get('reasoning_effort') in efforts:d['reasoning_effort']=efforts[d['reasoning_effort']]
 kwargs=d.get('chat_template_kwargs')
 if isinstance(kwargs,dict) and kwargs.get('reasoning_effort') in efforts:kwargs['reasoning_effort']=efforts[kwargs['reasoning_effort']]
 d.setdefault('cache_prompt',True)
 if d.get('stream'):d.setdefault('stream_options',{}).setdefault('include_usage',True)
 d['model']='local' # the name every local server (llama.cpp's alias, Strata's any) answers to
 out=None
 if preset not in await current():
  # Loading takes minutes; keep the SSE connection alive meanwhile with comment lines.
  if d.get('stream'):
   out=web.StreamResponse(headers={'Content-Type':'text/event-stream','Cache-Control':'no-cache'});await out.prepare(req)
  last=['']
  async def progress(line):last[0]=line
  task=asyncio.ensure_future(switch(preset,progress))
  try:
   while True:
    done,_=await asyncio.wait({task},timeout=10)
    if done:break
    if out is not None:await out.write((': loading '+preset+' - '+last[0].replace('\n',' ')+'\n\n').encode())
   task.result()
  except SwitchFailed as error:
   if out is None:raise web.HTTPBadGateway(text='Loading '+preset+' failed: '+str(error))
   await out.write(('data: '+json.dumps({'error':{'message':'Loading '+preset+' failed: '+str(error),'type':'server_error'}})+'\n\ndata: [DONE]\n\n').encode());await out.write_eof();return out
  finally:
   if not task.done():task.cancel()
 port=int(rows[preset].get('port',8080)) # 8081: the other machine's model, through the controller's tunnel
 return await forward(req,f'http://127.0.0.1:{port}/v1/chat/completions',d,out=out)
async def mirror(req):
 # Pi Remote: remote.ts in a desktop session reports to the hub through here.
 # The session is named by its capability, never by what it sends; the
 # sessions the hub started itself (approver remote:) are already its own.
 token=request_token(req)
 try:info=session_info(R,token)
 except ValueError:raise web.HTTPUnauthorized()
 if info.get('approver','').startswith('remote:'):return web.Response(status=204)
 op=req.match_info['op']
 question={'op':op,'key':hashlib.sha256(token.encode()).hexdigest()[:8]}
 if req.method=='POST':
  body=await req.json()
  if not isinstance(body,dict):raise web.HTTPBadRequest()
  question.update({k:body[k] for k in ('cwd','model','messages','events') if k in body})
 try:
  reader,writer=await asyncio.wait_for(asyncio.open_unix_connection(str(mirror_socket(R)),limit=16*1024*1024),5)
  writer.write((json.dumps(question)+'\n').encode());await writer.drain()
  answer=json.loads(await asyncio.wait_for(reader.readline(),70) or b'{}');writer.close()
 except (OSError,ValueError,asyncio.TimeoutError):return web.Response(status=503,text='Pi Remote is not running.')
 status=answer.get('status',503)
 return web.json_response(answer['body'],status=status) if 'body' in answer else web.Response(status=status)

app=web.Application(client_max_size=8*1024*1024)
app.router.add_post('/search',search);app.router.add_post('/fetch',fetch);app.router.add_route('*','/v1/{rest:.*}',model)
app.router.add_post('/llm/start',llm_start)
app.router.add_post('/mirror/{op:start|events|end}',mirror);app.router.add_get('/mirror/{op:inbox}',mirror)
app.router.add_post('/anthropic/v1/messages',anthropic)
app.router.add_post('/anthropic/v1/messages/count_tokens',anthropic)
app.router.add_get('/anthropic/v1/models',anthropic)
if __name__=='__main__':
 os.umask(0o077);p=R/'run/gateway.sock';p.unlink(missing_ok=True);web.run_app(app,path=str(p),print=None,handler_cancellation=True)
