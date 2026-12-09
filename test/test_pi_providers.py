import asyncio
import importlib.util
import json
import shutil
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / 'config/app/Pi'
spec = importlib.util.spec_from_file_location('provider_config', SOURCE/'provider_config.py')
providers = importlib.util.module_from_spec(spec)
spec.loader.exec_module(providers)


class CredentialTests(unittest.TestCase):
    def test_small_local_compaction_budgets_fit_without_changing_other_models(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            paths=(root/'config/settings.json',root/'home/.pi-agent/settings.json',root/'home/.pi-agent-sandbox/settings.json')
            for path in paths:
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_text(json.dumps({'theme':'dark','compaction':{'enabled':False,
                    'modelOverrides':{'anthropic/sonnet':{'reserveTokens':12345}}}}))
            for context in (12288,16384,24576,32768,262144):
                providers.configure_local_compaction(root,{'stale-preset':4096})
                providers.configure_local_compaction(root,{'a-preset':context})
                for path in paths:
                    data=json.loads(path.read_text());settings=data['compaction']
                    self.assertNotIn('local/stale-preset',settings['modelOverrides'])
                    local=settings['modelOverrides']['local/a-preset']
                    self.assertGreaterEqual(local['reserveTokens'],min(8192,context//4))
                    self.assertLess(local['reserveTokens']+local['keepRecentTokens'],context)
                    self.assertEqual(settings['modelOverrides']['anthropic/sonnet']['reserveTokens'],12345)
                    self.assertFalse(settings['enabled'])
                    self.assertEqual(data['theme'],'dark')

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)

    def test_key_is_private_and_never_stored_in_session(self):
        key = 'sk-ant-test-credentials-only'
        path = providers.save_key(self.root, key)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(providers.read_key(self.root), key)
        token = providers.create_session(self.root, 'anthropic')
        data = (self.root/'run/provider-sessions'/(token+'.json')).read_text()
        self.assertNotIn(key, data)
        self.assertEqual(providers.session_provider(self.root, token), 'anthropic')

    def test_unsafe_key_and_permissions_rejected(self):
        for key in ['', 'short', 'sk-ant-'+('a'*20)+'\nheader', 'sk-ant-'+('a'*20)+'\0']:
            with self.assertRaises(ValueError):providers.save_key(self.root, key)
        path = providers.save_key(self.root, 'sk-ant-private-test-value')
        path.chmod(0o644)
        with self.assertRaises(ValueError):providers.read_key(self.root)

    def test_key_symlink_is_not_followed(self):
        path = providers.key_path(self.root)
        path.parent.mkdir()
        target = self.root/'other';target.write_text('sk-ant-private-test-value')
        path.symlink_to(target)
        with self.assertRaises(OSError):providers.read_key(self.root)

    def test_dead_or_reused_process_capability_rejected(self):
        token = providers.create_session(self.root, 'local')
        path = self.root/'run/provider-sessions'/(token+'.json')
        data = json.loads(path.read_text());data['process_start'] = 'not-the-current-process'
        path.write_text(json.dumps(data))
        with self.assertRaises(ValueError):providers.session_provider(self.root, token)
        providers.create_session(self.root, 'local')
        self.assertFalse(path.exists())
        with self.assertRaises(ValueError):providers.session_provider(self.root, '../../secrets/anthropic-api-key')


    def test_the_hub_names_its_sessions_and_nothing_else(self):
        token = providers.create_session(self.root, 'local', 'remote:0a1b2c3d')
        self.assertEqual(providers.session_info(self.root, token)['approver'], 'remote:0a1b2c3d')
        self.assertNotIn('approver', providers.session_info(self.root, providers.create_session(self.root, 'local')))
        for bad in ('desktop', 'remote:../x', 'remote:0A1B2C3D'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                providers.create_session(self.root, 'local', bad)
        self.assertEqual(providers.approvals_socket(self.root).parent, self.root/'run/provider-sessions')


HAS_GATEWAY = bool(importlib.util.find_spec('aiohttp') and importlib.util.find_spec('bs4'))


@unittest.skipUnless(HAS_GATEWAY, 'Gateway dependencies are installed in the Pi venv')
class GatewayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from aiohttp import web, ClientSession
        from aiohttp.test_utils import TestClient, TestServer
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.calls = []
        self.payload = b'event: message_start\ndata: {"type":"message_start"}\n\nevent: content_block_delta\ndata: {"type":"content_block_delta","delta":{"type":"input_json_delta","partial_json":"{}"}}\n\nevent: message_stop\ndata: {"type":"message_stop"}\n\n'

        async def upstream(req):
            body = await req.json()
            self.calls.append({'body':body, 'headers':dict(req.headers), 'path':req.path})
            if getattr(self, 'native_fixture', False):
                def event(kind, **values):
                    return 'event: '+kind+'\ndata: '+json.dumps({'type':kind,**values})+'\n\n'
                index=len(self.calls)
                content=event('message_start',message={'id':'msg_fixture_'+str(index),'type':'message','role':'assistant','model':body['model'],'content':[],
                    'stop_reason':None,'stop_sequence':None,'usage':{'input_tokens':100,'output_tokens':0,'cache_creation_input_tokens':0,'cache_read_input_tokens':80}})
                if index==1:
                    self.assertIn('read',[t['name'] for t in body['tools']])
                    content+=event('content_block_start',index=0,content_block={'type':'tool_use','id':'toolu_fixture','name':'read','input':{}})
                    content+=event('content_block_delta',index=0,delta={'type':'input_json_delta','partial_json':json.dumps({'path':str(self.root/'fixture.txt')})})
                    stop='tool_use'
                else:
                    self.assertIn('SDK_FIXTURE_TEXT',json.dumps(body['messages']))
                    content+=event('content_block_start',index=0,content_block={'type':'text','text':''})
                    content+=event('content_block_delta',index=0,delta={'type':'text_delta','text':'SDK_CLOUD_OK'})
                    stop='end_turn'
                content+=event('content_block_stop',index=0)
                content+=event('message_delta',delta={'stop_reason':stop,'stop_sequence':None},usage={'output_tokens':20})
                content+=event('message_stop')
                return web.Response(text=content,headers={'Content-Type':'text/event-stream','request-id':'fixture-request'})
            if body.get('model') == 'claude-redirect':
                return web.Response(status=302,headers={'Location':'/credential-trap'})
            if body.get('model') == 'claude-rate-limit':
                return web.json_response({'type':'error','error':{'type':'rate_limit_error','message':'fixture'}},status=429,headers={'retry-after':'3'})
            if body.get('stream'):
                return web.Response(body=self.payload,headers={'Content-Type':'text/event-stream','request-id':'fixture-request'})
            return web.json_response({'choices':[{'message':{'role':'assistant','content':'READY'}}], 'usage':{'prompt_tokens':100,'prompt_tokens_details':{'cached_tokens':90}}})

        async def public_page(req):return web.Response(text='NETWORK_OK')
        backend = web.Application()
        backend.router.add_get('/public',public_page)
        backend.router.add_post('/v1/chat/completions',upstream)
        backend.router.add_post('/v1/messages',upstream)
        self.backend = TestServer(backend);await self.backend.start_server()
        with patch.dict(sys.modules, {'provider_config':providers}):
            spec = importlib.util.spec_from_file_location('gateway_fixture', SOURCE/'gateway.py')
            self.gateway = importlib.util.module_from_spec(spec);spec.loader.exec_module(self.gateway)
        self.gateway.R = self.root
        self.running='';self.llm_calls=[];self.start_exit=0
        async def fake_llm(*arguments,sink=None):
            self.llm_calls.append(arguments)
            if arguments[0]=='profiles':return 0,json.dumps([{'name':'3.8_27b-iq3xxs-128k'},{'name':'flash-iq1-128k'}])
            if arguments[0]=='current':return 0,self.running
            if arguments[0]=='start' and '--dry-run' not in arguments:
                if sink:await sink('Loading')
                if self.start_exit:return self.start_exit,'Server exited: out of memory'
                self.running=arguments[1]
            if sink:await sink('ok')
            return 0,'ok'
        self.gateway.llm_run=fake_llm
        parent = self

        class RoutingSession:
            def __init__(self, **kwargs):self.kwargs=kwargs
            async def __aenter__(self):self.session=ClientSession(**self.kwargs);return self
            async def __aexit__(self,*args):await self.session.close()
            def request(self, method, target, **kwargs):
                if target.startswith('https://api.anthropic.com/'):
                    path=target.removeprefix('https://api.anthropic.com')
                elif target.startswith('http://127.0.0.1:8080/'):
                    path=target.removeprefix('http://127.0.0.1:8080')
                else:raise AssertionError('Unexpected external request in gateway test')
                return self.session.request(method,parent.backend.make_url(path),**kwargs)

        self.session_patch=patch.object(self.gateway,'ClientSession',RoutingSession)
        self.session_patch.start()
        self.client=TestClient(TestServer(self.gateway.app));await self.client.start_server()
        self.local=providers.create_session(self.root,'local')
        self.cloud=providers.create_session(self.root,'anthropic')

    async def asyncTearDown(self):
        await self.client.close();await self.backend.close()
        self.session_patch.stop();self.directory.cleanup()

    async def test_local_cache_enabled_and_usage_forwarded(self):
        response=await self.client.post('/v1/chat/completions',json={'model':'3.8_27b-iq3xxs-128k','messages':[{'role':'user','content':[{'type':'text','text':'hello'}]}]},headers={'Authorization':'Bearer '+self.local})
        self.assertEqual(response.status,200)
        self.assertTrue(self.calls[0]['body']['cache_prompt'])
        self.assertEqual(self.calls[0]['body']['messages'][0]['content'],'hello')
        self.assertEqual((await response.json())['usage']['prompt_tokens_details']['cached_tokens'],90)

    async def test_free_session_cloud_has_no_approval_dialog(self):
        from unittest.mock import AsyncMock
        token=providers.create_session(self.root,'free')
        providers.save_key(self.root,'sk-ant-fixture-private-key')
        with patch.object(self.gateway,'approve',new_callable=AsyncMock) as approve:
            response=await self.client.post('/anthropic/v1/messages',json={'model':'claude-sonnet-5','messages':[]},headers={'Authorization':'Bearer '+token})
            self.assertEqual(response.status,200,await response.text())
            approve.assert_not_awaited()
        self.assertEqual(providers.session_provider(self.root,self.local),'local')

    async def test_free_web_fetch_allows_http_private_urls_without_approval(self):
        from aiohttp import ClientSession
        from unittest.mock import AsyncMock
        token=providers.create_session(self.root,'free')
        with patch.object(self.gateway,'ClientSession',ClientSession),patch.object(self.gateway,'approve',new_callable=AsyncMock) as approve:
            response=await self.client.post('/fetch',json={'url':str(self.backend.make_url('/public'))},headers={'Authorization':'Bearer '+token})
            self.assertEqual(response.status,200,await response.text())
            self.assertEqual((await response.json())['text'],'NETWORK_OK')
            approve.assert_not_awaited()

    async def test_a_host_session_never_runs_a_local_model(self):
        # A session on the host runs its tools with full access: local models stay in the sandbox.
        token=providers.create_session(self.root,'free')
        headers={'Authorization':'Bearer '+token}
        response=await self.client.post('/v1/chat/completions',json={'model':'3.8_27b-iq3xxs-128k','messages':[]},headers=headers)
        self.assertEqual(response.status,403)
        self.assertIn('pi --model',await response.text())
        self.assertEqual((await self.client.post('/llm/start',json={'preset':'3.8_27b-iq3xxs-128k'},headers=headers)).status,403)
        self.assertEqual(self.calls,[]);self.assertEqual(self.started(),[])

    async def test_explicit_cold_control_and_stream_usage(self):
        response=await self.client.post('/v1/chat/completions',json={'model':'3.8_27b-iq3xxs-128k','messages':[],'cache_prompt':False,'stream':True},headers={'Authorization':'Bearer '+self.local})
        self.assertEqual(await response.read(),self.payload)
        self.assertFalse(self.calls[0]['body']['cache_prompt'])
        self.assertTrue(self.calls[0]['body']['stream_options']['include_usage'])

    def started(self):return [c[1] for c in self.llm_calls if c[0]=='start']

    async def test_first_message_loads_the_selected_preset_once(self):
        body={'model':'3.8_27b-iq3xxs-128k','messages':[{'role':'user','content':'hi'}]}
        headers={'Authorization':'Bearer '+self.local}
        for _ in range(2):
            self.assertEqual((await self.client.post('/v1/chat/completions',json=body,headers=headers)).status,200)
        self.assertEqual(self.started(),['3.8_27b-iq3xxs-128k'])
        self.assertEqual(self.calls[0]['body']['model'],'local')
        body['model']='flash-iq1-128k'
        await self.client.post('/v1/chat/completions',json=body,headers=headers)
        self.assertEqual(self.started(),['3.8_27b-iq3xxs-128k','flash-iq1-128k'])

    async def test_streaming_switch_failure_is_reported_in_stream(self):
        self.start_exit=1
        response=await self.client.post('/v1/chat/completions',json={'model':'flash-iq1-128k','stream':True,'messages':[]},headers={'Authorization':'Bearer '+self.local})
        text=await response.text()
        self.assertIn('out of memory',text);self.assertEqual(self.calls,[])
        response=await self.client.post('/v1/chat/completions',json={'model':'flash-iq1-128k','messages':[]},headers={'Authorization':'Bearer '+self.local})
        self.assertEqual(response.status,502)
        self.assertEqual(self.calls,[])

    async def test_unknown_preset_never_reaches_the_controller(self):
        response=await self.client.post('/v1/chat/completions',json={'model':'local','messages':[]},headers={'Authorization':'Bearer '+self.local})
        self.assertEqual(response.status,400)
        response=await self.client.post('/llm/start',json={'preset':'--dry-run'},headers={'Authorization':'Bearer '+self.local})
        self.assertEqual(response.status,400)
        self.assertEqual(self.started(),[])

    async def test_model_selection_start_needs_a_session_and_streams_progress(self):
        self.assertEqual((await self.client.post('/llm/start',json={'preset':'flash-iq1-128k'})).status,401)
        headers={'Authorization':'Bearer '+self.local}
        text=await (await self.client.post('/llm/start',json={'preset':'flash-iq1-128k'},headers=headers)).text()
        self.assertIn('Loading',text);self.assertIn('Ready: flash-iq1-128k',text)
        self.assertEqual(self.running,'flash-iq1-128k')
        self.start_exit=1
        text=await (await self.client.post('/llm/start',json={'preset':'3.8_27b-iq3xxs-128k'},headers=headers)).text()
        self.assertIn('FAILED',text)
        self.assertEqual((await self.client.post('/llm/stop',json={},headers=headers)).status,404)

    async def test_cloud_redirect_does_not_forward_credentials(self):
        providers.save_key(self.root,'sk-ant-redirect-fixture-only')
        response=await self.client.post('/anthropic/v1/messages',json={'model':'claude-redirect'},headers={'x-api-key':self.cloud},allow_redirects=False)
        self.assertEqual(response.status,302)
        self.assertEqual(len(self.calls),1)

    async def test_local_session_needs_host_approval_to_use_claude(self):
        providers.save_key(self.root,'sk-ant-fixture-only-credentials')
        asked=[]
        async def deny(kind,value,**kwargs):
            asked.append(kind);raise self.gateway.web.HTTPForbidden(text='declined')
        body={'model':'claude-sonnet-5','messages':[]}
        with patch.object(self.gateway,'approve',deny):
            response=await self.client.post('/anthropic/v1/messages',json=body,headers={'x-api-key':self.local})
            self.assertEqual(response.status,403);self.assertEqual(self.calls,[])
            self.assertIn('not approved',await response.text())
            self.assertEqual((await self.client.get('/anthropic/v1/models',headers={'x-api-key':self.local})).status,403)
        self.assertEqual(len(asked),1)
        async def allow(kind,value,**kwargs):asked.append(kind)
        with patch.object(self.gateway,'approve',allow):
            for _ in range(2):
                self.assertEqual((await self.client.post('/anthropic/v1/messages',json=body,headers={'x-api-key':self.local})).status,200)
        self.assertEqual(len(asked),2)  # approved once, remembered for the session
        self.assertEqual(len(self.calls),2)
        other=providers.create_session(self.root,'local')
        with patch.object(self.gateway,'approve',deny):
            self.assertEqual((await self.client.post('/anthropic/v1/messages',json=body,headers={'x-api-key':other})).status,403)

    async def test_a_phone_sessions_questions_go_to_the_phone(self):
        asked=[]
        async def phone(hub_session,kind,value,note,ok):
            asked.append((hub_session,kind,value));return hub_session=='0a1b2c3d'
        (self.root/'logs').mkdir(exist_ok=True)
        phone_token=providers.create_session(self.root,'local','remote:0a1b2c3d')
        with patch.object(self.gateway,'ask_phone',phone), \
             patch.object(self.gateway.asyncio,'create_subprocess_exec',side_effect=AssertionError('no desktop dialog')):
            await self.gateway.approve('Fetch public page:','https://example.org',token=phone_token)
        self.assertEqual(asked,[('0a1b2c3d','Fetch public page:','https://example.org')])
        blocked=providers.create_session(self.root,'local','remote:ffffffff')
        with patch.object(self.gateway,'ask_phone',phone), self.assertRaises(self.gateway.web.HTTPForbidden):
            await self.gateway.approve('Search engines will receive:','q',token=blocked)

    async def test_a_terminal_sessions_questions_go_to_the_desktop_and_to_the_phone_showing_it(self):
        import hashlib
        (self.root/'logs').mkdir(exist_ok=True)
        key=hashlib.sha256(self.local.encode()).hexdigest()[:8]
        class Dialog:
            def __init__(self,code=None,after=0):self.code=code;self.after=after;self.returncode=None;self.killed=False
            async def wait(self):
                if self.code is None and not self.killed:await asyncio.sleep(3600)
                await asyncio.sleep(self.after)
                self.returncode=0 if self.code is None else self.code;return self.returncode
            def kill(self):self.killed=True
        def by():return json.loads((self.root/'logs/web-requests.jsonl').read_text().splitlines()[-1])['by']
        # Not shown on the phone: the desktop dialog alone answers.
        async def absent(hub_session,kind,value,note,ok,desktop=None):
            self.assertEqual(hub_session,key);return None
        with patch.object(self.gateway,'ask_phone',absent), \
             patch.object(self.gateway.asyncio,'create_subprocess_exec',return_value=Dialog(0)) as shown:
            await self.gateway.approve('Fetch public page:','https://example.org',token=self.local)
        self.assertEqual(shown.call_args.args[0],'/usr/bin/zenity')
        self.assertEqual(by(),'desktop')
        # The phone answers first: the dialog goes away.
        async def phone(hub_session,kind,value,note,ok,desktop=None):return False
        dialog=Dialog()
        with patch.object(self.gateway,'ask_phone',phone), \
             patch.object(self.gateway.asyncio,'create_subprocess_exec',return_value=dialog), \
             self.assertRaises(self.gateway.web.HTTPForbidden):
            await self.gateway.approve('Search engines will receive:','q',token=self.local)
        self.assertTrue(dialog.killed)
        self.assertEqual(by(),'phone')
        # The desktop answers first: the phone hears it, and its question goes away.
        heard=[]
        async def hub(reader,writer):
            heard.append(json.loads(await reader.readline()))
            heard.append(json.loads(await reader.readline()))
            writer.close()
        path=providers.approvals_socket(self.root);path.parent.mkdir(parents=True,exist_ok=True)
        server=await asyncio.start_unix_server(hub,str(path))
        try:
            with patch.object(self.gateway.asyncio,'create_subprocess_exec',return_value=Dialog(0,after=0.3)):
                await self.gateway.approve('Fetch public page:','https://example.org',token=self.local)
            for _ in range(100):
                if len(heard)==2:break
                await asyncio.sleep(0.01)
        finally:
            server.close();await server.wait_closed()
        self.assertEqual((heard[0]['session'],heard[0]['text']),(key,'https://example.org'))
        self.assertEqual(heard[1],{'answered':True})
        self.assertEqual(by(),'desktop')

    async def test_no_hub_answering_means_blocked(self):
        self.assertIsNone(await self.gateway.ask_phone('0a1b2c3d','Fetch public page:','https://example.org','',''))
        blocked=providers.create_session(self.root,'local','remote:0a1b2c3d')
        (self.root/'logs').mkdir(exist_ok=True)
        with patch.object(self.gateway.asyncio,'create_subprocess_exec',side_effect=AssertionError('no desktop dialog')), \
             self.assertRaises(self.gateway.web.HTTPForbidden):
            await self.gateway.approve('Fetch public page:','https://example.org',token=blocked)

    async def test_a_terminal_session_reports_to_the_hub_under_its_own_name(self):
        import hashlib
        heard=[]
        async def hub(reader,writer):
            question=json.loads(await reader.readline());heard.append(question)
            writer.write((json.dumps({'status':200,'body':{'commands':[]}} if question['op']=='inbox' else {'status':200})+'\n').encode())
            await writer.drain();writer.close()
        path=providers.mirror_socket(self.root);path.parent.mkdir(parents=True,exist_ok=True)
        server=await asyncio.start_unix_server(hub,str(path))
        try:
            headers={'Authorization':'Bearer '+self.local}
            response=await self.client.post('/mirror/start',json={'cwd':'/repo','model':'m','messages':[],'key':'ffffffff'},headers=headers)
            self.assertEqual(response.status,200)
            self.assertEqual((await self.client.get('/mirror/inbox',headers=headers)).status,200)
            self.assertEqual([q['op'] for q in heard],['start','inbox'])
            self.assertEqual(heard[0]['key'],hashlib.sha256(self.local.encode()).hexdigest()[:8])
            phone=providers.create_session(self.root,'local','remote:0a1b2c3d')
            self.assertEqual((await self.client.post('/mirror/start',json={},headers={'Authorization':'Bearer '+phone})).status,204)
            self.assertEqual((await self.client.post('/mirror/start',json={},headers={'Authorization':'Bearer nope'})).status,401)
            self.assertEqual(len(heard),2)
        finally:
            server.close();await server.wait_closed()
        self.assertEqual((await self.client.post('/mirror/events',json={'events':[]},headers={'Authorization':'Bearer '+self.local})).status,503)

    async def test_local_session_without_a_key_is_never_asked(self):
        with patch.object(self.gateway,'approve',side_effect=AssertionError('no dialog without a key')):
            response=await self.client.post('/anthropic/v1/messages',json={'model':'claude-sonnet-5'},headers={'x-api-key':self.local})
            self.assertEqual(response.status,401)

    async def test_cloud_key_remains_host_side_and_sse_is_preserved(self):
        key='sk-ant-fixture-only-credentials'
        providers.save_key(self.root,key)
        body={'model':'claude-sonnet-5','stream':True,'messages':[{'role':'user','content':'hello'}],'cache_control':{'type':'ephemeral'}}
        response=await self.client.post('/anthropic/v1/messages',json=body,headers={'x-api-key':self.cloud,'anthropic-version':'2023-06-01','anthropic-beta':'fixture-beta'})
        self.assertEqual(response.status,200)
        self.assertEqual(await response.read(),self.payload)
        self.assertEqual(response.headers['request-id'],'fixture-request')
        request=self.calls[0]
        self.assertEqual(request['body'],body)
        self.assertEqual(request['headers']['x-api-key'],key)
        self.assertNotIn(self.cloud,request['headers'].values())
        self.assertEqual(request['headers']['anthropic-version'],'2023-06-01')
        self.assertEqual(request['headers']['anthropic-beta'],'fixture-beta')

    async def test_cloud_errors_propagate_without_fallback(self):
        providers.save_key(self.root,'sk-ant-fixture-only-credentials')
        response=await self.client.post('/anthropic/v1/messages',json={'model':'claude-rate-limit'},headers={'x-api-key':self.cloud})
        self.assertEqual(response.status,429)
        self.assertEqual(response.headers['retry-after'],'3')
        self.assertEqual((await response.json())['error']['type'],'rate_limit_error')
        self.assertEqual(len(self.calls),1)

    async def test_unknown_session_and_local_images_rejected(self):
        response=await self.client.post('/v1/chat/completions',json={'model':'3.8_27b-iq3xxs-128k'})
        self.assertEqual(response.status,401)
        response=await self.client.post('/v1/chat/completions',json={'model':'3.8_27b-iq3xxs-128k','messages':[{'role':'user','content':[{'type':'image_url','image_url':{'url':'fixture'}}]}]},headers={'Authorization':'Bearer '+self.local})
        self.assertEqual(response.status,400)
        self.assertEqual(self.calls,[])

    async def test_installed_pi_sdk_cloud_tool_roundtrip_without_external_network(self):
        from aiohttp import web
        runtime=Path('/home/max/app/Pi')
        if not all(shutil.which(x) for x in ['bwrap','socat']) or not (runtime/'runtime/install/current-version').exists():
            self.skipTest('Installed Pi and sandbox tools are required for the SDK integration check')
        version=(runtime/'runtime/install/current-version').read_text().strip()
        cli=runtime/'runtime/install/releases'/version/'node_modules/@earendil-works/pi-coding-agent/dist/cli.js'
        node=runtime/'node/bin/node'
        if not cli.exists() or not node.exists():self.skipTest('Pi managed release is incomplete')
        self.native_fixture=True
        (self.root/'fixture.txt').write_text('SDK_FIXTURE_TEXT\n')
        providers.save_key(self.root,'sk-ant-fixture-only-credentials')
        agent=self.root/'agent';agent.mkdir()
        shutil.copy2(SOURCE/'models.json',agent/'models.json')
        shutil.copy2(SOURCE/'settings.json',agent/'settings.json')
        socket_path=self.root/'sdk-gateway.sock'
        site=web.UnixSite(self.client.server.runner,str(socket_path));await site.start()
        script=self.root/'run-sdk.sh'
        script.write_text('set -eu\nsocat TCP4-LISTEN:18080,bind=127.0.0.1,reuseaddr,fork UNIX-CONNECT:"$1" &\nshift\nexec "$@"\n')
        args=['bwrap','--unshare-all','--die-with-parent','--new-session','--cap-drop','ALL',
            '--ro-bind','/','/','--bind',str(self.root),str(self.root),'--proc','/proc','--dev','/dev',
            '--chdir',str(self.root),'--clearenv','--setenv','PATH','/usr/bin',
            '--setenv','HOME',str(self.root),'--setenv','TERM','dumb',
            '--setenv','PI_CODING_AGENT_DIR',str(agent),'--setenv','PI_CODING_AGENT_SESSION_DIR',str(self.root/'sessions'),
            '--setenv','PI_GATEWAY_TOKEN',self.cloud,'--setenv','PI_OFFLINE','1',
            '/bin/bash',str(script),str(socket_path),str(node),str(cli),
            '--offline','--no-extensions','--no-skills','--no-prompt-templates','--no-themes',
            '--no-context-files','--no-approve','--no-session','--provider','anthropic','--model','sonnet',
            '--api-key',self.cloud,'--mode','json','-p','Read fixture.txt using the read tool, then say SDK_CLOUD_OK.']
        process=await asyncio.create_subprocess_exec(*args,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
        try:
            stdout,stderr=await asyncio.wait_for(process.communicate(),90)
        except BaseException:
            process.kill();await process.wait();raise
        self.assertEqual(process.returncode,0,stderr.decode()[-3000:])
        self.assertEqual(len(self.calls),2,stdout.decode()[-2000:])
        self.assertIn('SDK_CLOUD_OK',stdout.decode())
        records=[json.loads(line) for line in stdout.decode().splitlines() if line.startswith('{')]
        messages=[row['message'] for row in records if row.get('type')=='message_end' and row.get('message',{}).get('role')=='assistant']
        self.assertTrue(messages,stdout.decode()[-3000:])
        self.assertTrue(any(message.get('usage',{}).get('cacheRead')==80 for message in messages))
