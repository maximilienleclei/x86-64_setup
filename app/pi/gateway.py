import asyncio,json,socket,ipaddress,os,time
from pathlib import Path
from urllib.parse import urlsplit
from aiohttp import web,ClientSession,ClientTimeout,TCPConnector
from aiohttp.resolver import DefaultResolver
from bs4 import BeautifulSoup
from provider_config import read_key,session_provider
R=Path(os.environ.get('PI_HOME','/home/max/app/pi')); SEARCH_PORT=int(os.environ.get('PI_SEARCH_PORT','18088')); approval_lock=asyncio.Lock()

def authorise(req,cloud=False):
 token=req.headers.get('x-api-key') or req.headers.get('Authorization','').removeprefix('Bearer ')
 try:provider=session_provider(R,token)
 except ValueError as error:
  raise web.HTTPUnauthorized(text=json.dumps({'type':'error','error':{'type':'authentication_error','message':str(error)}}),content_type='application/json')
 if cloud and provider!='anthropic':
  raise web.HTTPForbidden(text=json.dumps({'type':'error','error':{'type':'permission_error','message':'Start Pi with --provider anthropic to enable cloud model requests.'}}),content_type='application/json')

async def forward(req,target,body=None,headers=None):
 # A cold 100K local prefill already takes >15 minutes; larger windows take longer.
 async with ClientSession(timeout=ClientTimeout(total=21600,sock_connect=15)) as s:
  async with s.request(req.method,target,json=body,headers=headers,params=req.query,allow_redirects=False) as r:
   response_headers={'Content-Type':r.headers.get('Content-Type','application/json')}
   for name in ['request-id','x-request-id','retry-after','cache-control']:
    if name in r.headers:response_headers[name]=r.headers[name]
   out=web.StreamResponse(status=r.status,headers=response_headers);await out.prepare(req)
   async for b in r.content.iter_any():await out.write(b)
   await out.write_eof();return out

async def anthropic(req):
 authorise(req,cloud=True)
 try:key=read_key(R)
 except (ValueError,OSError) as error:
  raise web.HTTPUnauthorized(text=json.dumps({'type':'error','error':{'type':'authentication_error','message':str(error)}}),content_type='application/json')
 body=await req.json() if req.method=='POST' else None
 if body is not None and (not isinstance(body.get('model'),str) or not body['model'].startswith('claude-')):
  raise web.HTTPBadRequest(text='Choose an Anthropic Claude model.')
 headers={'x-api-key':key,'anthropic-version':req.headers.get('anthropic-version','2023-06-01')}
 for name in ['anthropic-beta','anthropic-workspace-id']:
  if name in req.headers:headers[name]=req.headers[name]
 # The destination is fixed; clients cannot select an arbitrary host or URL.
 return await forward(req,'https://api.anthropic.com'+req.path.removeprefix('/anthropic'),body,headers)
async def approve(kind,value):
 async with approval_lock:
  p=await asyncio.create_subprocess_exec('/usr/bin/zenity','--question','--no-markup','--title=Pi: outgoing web request','--width=650','--ok-label=Allow once','--cancel-label=Block','--text='+kind+'\n\n'+value+'\n\nThis query or URL will leave your machine. Your chat history is not included.')
  try:ok=await asyncio.wait_for(p.wait(),180)==0
  except asyncio.TimeoutError:p.kill();await p.wait();ok=False
  with (R/'logs/web-requests.jsonl').open('a') as f:f.write(json.dumps({'time':time.time(),'kind':kind,'value':value,'approved':ok})+'\n')
  if not ok:raise web.HTTPForbidden(text='User declined or approval timed out.')
class PublicResolver(DefaultResolver):
 async def resolve(self,host,port=0,family=socket.AF_INET):
  records=await super().resolve(host,port,family)
  if not records or any(not ipaddress.ip_address(r['host']).is_global for r in records):raise OSError('Private/local destinations blocked')
  return records
async def search(req):
 d=await req.json();q=d.get('query','')
 if not isinstance(q,str) or not 1<=len(q)<=500:raise web.HTTPBadRequest()
 await approve('Search engines will receive:',q)
 async with ClientSession(timeout=ClientTimeout(total=35)) as s:
  async with s.get(f'http://127.0.0.1:{SEARCH_PORT}/search',params={'q':q,'format':'json'}) as r:
   r.raise_for_status();data=await r.json()
 return web.json_response({'query':q,'results':[{k:x.get(k) for k in ['title','url','content','engines']} for x in data.get('results',[])[:8]],'unresponsive_engines':data.get('unresponsive_engines',[])})
async def fetch(req):
 d=await req.json();url=d.get('url','')
 if not isinstance(url,str) or len(url)>2000:raise web.HTTPBadRequest()
 await approve('Fetch public page:',url)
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
     url=urljoin(url,r.headers['Location']);await approve('Follow redirect to:',url);continue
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
async def model(req):
 authorise(req)
 path=req.path
 if path=='/v1/models' and req.method=='GET':
  async with ClientSession() as s:
   async with s.get('http://127.0.0.1:8080/v1/models') as r:return web.Response(body=await r.read(),content_type='application/json',status=r.status)
 if path!='/v1/chat/completions' or req.method!='POST':raise web.HTTPForbidden()
 d=await req.json()
 if d.get('model')!='qwen-desktop-legion':raise web.HTTPBadRequest(text='Only the local model is allowed')
 for m in d.get('messages',[]):
  if isinstance(m.get('content'),list):
   if any(x.get('type')!='text' or not isinstance(x.get('text'),str) for x in m['content']):raise web.HTTPBadRequest(text='Text-only model gateway')
   m['content']='\n'.join(x['text'] for x in m['content'])
  if m.get('content') is not None and not isinstance(m['content'],str):raise web.HTTPBadRequest(text='Text-only model gateway')
 d.setdefault('cache_prompt',True)
 if d.get('stream'):d.setdefault('stream_options',{}).setdefault('include_usage',True)
 return await forward(req,'http://127.0.0.1:8080/v1/chat/completions',d)
app=web.Application(client_max_size=8*1024*1024)
app.router.add_post('/search',search);app.router.add_post('/fetch',fetch);app.router.add_route('*','/v1/{rest:.*}',model)
app.router.add_post('/anthropic/v1/messages',anthropic)
app.router.add_post('/anthropic/v1/messages/count_tokens',anthropic)
app.router.add_get('/anthropic/v1/models',anthropic)
if __name__=='__main__':
 os.umask(0o077);p=R/'run/gateway.sock';p.unlink(missing_ok=True);web.run_app(app,path=str(p),print=None,handler_cancellation=True)
