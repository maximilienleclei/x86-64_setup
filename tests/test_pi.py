import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / 'app/Pi'
spec = importlib.util.spec_from_file_location('pi_launcher', SOURCE/'pi.py')
pi = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pi)


class BootstrapTests(unittest.TestCase):
    def test_free_flag_launches_without_sandbox_and_rejects_readonly(self):
        import sys
        with patch.object(sys,'argv',['pi','--free']),patch.object(pi,'launch') as launch:
            pi.main()
        self.assertTrue(launch.call_args.kwargs['free'])
        with patch.object(sys,'argv',['pi','--free','--read-only']),patch.object(pi,'launch') as launch:
            with self.assertRaises(SystemExit) as raised:pi.main()
        self.assertEqual(raised.exception.code,2);launch.assert_not_called()
        command=pi.free_command(Path('/home/max'),[],'a-preset','fixture')
        self.assertNotIn('bwrap',command);self.assertIn('PI_FREE=1',command)

    def test_free_launch_uses_a_free_capability_and_shared_bridge(self):
        import shutil
        with tempfile.TemporaryDirectory() as directory,patch.object(pi,'ROOT',Path(directory)),patch.object(pi,'UNIT_DIR',Path(directory)/'units'):
            root=Path(directory);(root/'config').mkdir();(root/'run').mkdir()
            shutil.copy2(SOURCE/'models.json',root/'config/models.json');(root/'run/gateway.sock').touch()
            with patch.object(pi,'runtime_ready',return_value=True),patch.object(pi,'local_presets',return_value=[]),patch.object(pi,'llm_output',return_value=''),patch.object(pi,'run') as run,patch.object(pi,'ensure_container'), patch.object(pi,'run_session') as execute:
                pi.launch(SOURCE,[],free=True)
            command=execute.call_args.args[0]
            token=next(arg.split('=',1)[1] for arg in command if arg.startswith('PI_GATEWAY_TOKEN='))
            self.assertEqual(pi.provider_config().session_provider(root,token),'free')
            self.assertIn('PI_FREE=1',command);self.assertNotIn('bwrap',command)
            self.assertIn(unittest.mock.call(['systemctl','--user','start',pi.UNIT+'-bridge.service']),run.call_args_list)
            self.assertTrue((root/'units'/(pi.UNIT+'-bridge.service')).exists())

    def test_free_runtime_preserves_host_network_files_and_environment(self):
        import os,shutil,subprocess
        with tempfile.TemporaryDirectory() as directory,patch.object(pi,'ROOT',Path(directory)):
            root=Path(directory);(root/'config').mkdir();(root/'secrets').mkdir()
            for name in ('models.json','settings.json'):shutil.copy2(SOURCE/name,root/'config'/name)
            shutil.copy2(SOURCE/'inside.sh',root/'inside.sh')
            (root/'secrets/visible').write_text('host access')
            code='import os,pathlib; assert os.environ["PI_TEST_HOST_ENV"]=="preserved"; assert "PI_OFFLINE" not in os.environ; assert pathlib.Path('+repr(str(root/'secrets/visible'))+').read_text()=="host access"; print(os.readlink("/proc/self/ns/net"))'
            result=subprocess.run(pi.free_command(root,['--sandbox-check','/usr/bin/python3','-c',code],'fixture','fixture'),capture_output=True,text=True,env={**os.environ,'PI_OFFLINE':'1','PI_TEST_HOST_ENV':'preserved'},timeout=10)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(result.stdout.strip(),os.readlink('/proc/self/ns/net'))
            binary=root/'runtime/bin/pi';binary.parent.mkdir(parents=True)
            binary.write_text('#!/usr/bin/python3\nimport sys; print("\\n".join(sys.argv[1:]))\n');binary.chmod(0o755)
            result=subprocess.run(pi.free_command(root,[],'fixture','fixture'),capture_output=True,text=True,timeout=10)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertIn('--approve',result.stdout)
            for flag in ('--offline','--no-extensions','--no-skills','--no-context-files','--no-approve'):
                self.assertNotIn(flag,result.stdout)

    def test_native_mode_and_prompt_arguments_are_not_consumed_by_wrapper(self):
        import sys
        with patch.object(sys,'argv',['pi','--mode','rpc','--no-session','-p','Reply hello']), patch.object(pi,'launch') as launch:
            pi.main()
        args=launch.call_args.args
        self.assertEqual(args[1],['--mode','rpc','--no-session','-p','Reply hello'])
        self.assertIsNone(args[3])

    def test_launch_passes_no_real_key_and_has_no_provider_flags(self):
        import shutil
        with tempfile.TemporaryDirectory() as directory, patch.object(pi,'ROOT',Path(directory)), patch.object(pi,'UNIT_DIR',Path(directory)/'units'):
            root=Path(directory);(root/'config').mkdir();(root/'run').mkdir()
            shutil.copy2(SOURCE/'models.json',root/'config/models.json')
            (root/'run/gateway.sock').touch()
            key='sk-ant-test-private-credentials'
            pi.provider_config().save_key(root,key)
            with patch.object(pi,'runtime_ready',return_value=True), patch.object(pi,'local_presets',return_value=[]), patch.object(pi,'llm_output',return_value=''), patch.object(pi.urllib.request,'urlopen') as request, patch.object(pi,'run'), patch.object(pi,'ensure_container'), patch.object(pi,'run_session') as execute:
                pi.launch(SOURCE,[])
            request.assert_not_called()
            command=execute.call_args.args[0]
            self.assertNotIn(key,command)
            config=json.loads((root/'config/models.json').read_text())
            self.assertEqual(config['providers']['anthropic']['apiKey'],'$PI_GATEWAY_TOKEN')
        import sys
        for flag in ('--anthropic','--local','--provider'):
            with patch.object(sys,'argv',['pi',flag]), patch.object(pi,'launch') as launch:
                pi.main()
            self.assertIn(flag,launch.call_args.args[1])  # not consumed by the wrapper

    def test_installer_copies_every_runtime_asset(self):
        from step import na_setup_app_wrappers as wrappers
        writes = {}
        with patch.object(wrappers, 'build_path', side_effect=lambda p:p), patch.object(wrappers, 'write_file', side_effect=lambda p,t,mode:writes.update({p:(t,mode)})):
            wrappers.install_pi_wrapper()
        for name in ('pi.py','gateway.py','gateway.service','web.ts','llm.ts','inside.sh','settings.json','models.json','searxng.yml'):
            self.assertIn('/usr/local/lib/x86-64-setup-pi/'+name,writes)
        self.assertEqual(writes['/usr/local/bin/pi'][1],0o755)

    def test_host_filesystem_is_available_at_real_paths(self):
        with patch.object(pi,'ROOT',Path('/tmp/pi-test')):
            cmd=pi.sandbox_command(Path('/home/max/project'),[])
        self.assertIn('--unshare-all',cmd)
        self.assertEqual(cmd[cmd.index('--chdir')+1],'/home/max/project')
        self.assertNotIn('--share-net',cmd)
        self.assertEqual(cmd[cmd.index('--bind')+1:cmd.index('--bind')+3],['/','/'])
        self.assertIn('PI_RUNTIME_DIR',cmd)
        self.assertNotIn('/workspace',cmd)

    def test_sandbox_passes_clipboard_session_settings_without_other_environment(self):
        import os
        session={'WAYLAND_DISPLAY':'wayland-1','DISPLAY':':1','XDG_RUNTIME_DIR':'/run/user/1000',
                 'XAUTHORITY':'/run/user/1000/xauth','DBUS_SESSION_BUS_ADDRESS':'unix:path=/run/user/1000/bus',
                 'PI_CLIPBOARD_OSC52':'1','SSH_CONNECTION':'fixture','PRIVATE_TEST_VALUE':'not-forwarded'}
        with patch.dict(os.environ,session,clear=True):
            cmd=pi.sandbox_command(Path('/home/max'),[])
        variables={cmd[i+1]:cmd[i+2] for i,arg in enumerate(cmd) if arg=='--setenv'}
        for key,value in session.items():
            if key!='PRIVATE_TEST_VALUE':self.assertEqual(variables[key],value)
        self.assertNotIn('PRIVATE_TEST_VALUE',variables)
        self.assertIn('--unshare-all',cmd);self.assertNotIn('--share-net',cmd)

    def test_sandbox_hides_gateway_keys_and_other_session_capabilities(self):
        import shutil,subprocess
        if not shutil.which('bwrap'):
            self.skipTest('bubblewrap is required for the mount check')
        with tempfile.TemporaryDirectory() as folder, patch.object(pi,'ROOT',Path(folder)):
            root=Path(folder)
            (root/'secrets').mkdir();(root/'run/provider-sessions').mkdir(parents=True)
            (root/'secrets/anthropic-api-key').write_text('fixture-key-private')
            (root/'run/provider-sessions/other.json').write_text('fixture-capability')
            (root/'visible.txt').write_text('VISIBLE_OK')
            (root/'inside.sh').write_text('set -eu\ntest ! -e '+str(root/'secrets/anthropic-api-key')+'\ntest ! -e '+str(root/'run/provider-sessions/other.json')+'\ncat '+str(root/'visible.txt')+'\n')
            result=subprocess.run(pi.sandbox_command(root,[],token='fixture'),capture_output=True,text=True,timeout=10)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(result.stdout,'VISIBLE_OK')
            self.assertEqual((root/'secrets/anthropic-api-key').read_text(),'fixture-key-private')

    def test_readonly_covers_host_files_but_preserves_pi_state(self):
        with patch.object(pi,'ROOT',Path('/home/max/app/Pi')):
            cmd=pi.sandbox_command(Path('/home/max'),[],readonly=True)
        self.assertEqual(cmd[cmd.index('--ro-bind')+1:cmd.index('--ro-bind')+3],['/','/'])
        self.assertEqual(cmd[cmd.index('--bind')+1:cmd.index('--bind')+3],['/home/max/app/Pi/home']*2)

    def test_current_node_install_is_reused_without_network(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(pi,'ROOT',Path(directory)):
            node=Path(directory)/'node/bin/node';node.parent.mkdir(parents=True);node.touch()
            with patch.object(pi.urllib.request,'urlopen') as request:
                pi.install_node()
                request.assert_not_called()

    def test_model_template_only_points_to_gateway(self):
        config=json.loads((SOURCE/'models.json').read_text())
        self.assertEqual(list(config['providers']),['local','anthropic'])
        self.assertEqual(config['providers']['anthropic']['baseUrl'],'http://127.0.0.1:18080/anthropic')
        self.assertEqual(config['providers']['local']['apiKey'],'$PI_GATEWAY_TOKEN')
        self.assertEqual(config['providers']['local']['baseUrl'],'http://127.0.0.1:18080/v1')

    def test_install_marker_does_not_hide_deleted_runtime(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(pi,'ROOT',Path(directory)):
            (Path(directory)/'installed.json').write_text('{}')
            self.assertFalse(pi.runtime_ready())

    def test_gateway_unit_is_restored_without_runtime_bootstrap(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(pi,'UNIT_DIR',Path(directory)), patch.object(pi,'run') as run:
            pi.ensure_gateway_unit()
            unit=Path(directory)/(pi.UNIT+'.service')
            self.assertIn('ExecStart='+str(pi.ROOT)+'/venv/bin/python',unit.read_text())
            run.assert_called_once_with(['systemctl','--user','daemon-reload'])
            run.reset_mock()
            pi.ensure_gateway_unit()
            run.assert_not_called()
            unit.unlink()
            pi.ensure_gateway_unit()
            self.assertTrue(unit.is_file())
            run.assert_called_once_with(['systemctl','--user','daemon-reload'])

    def test_bootstrap_recreates_wiped_home_with_surviving_container(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as directory, patch.object(pi,'ROOT',Path(directory)), patch.object(pi,'dependencies'), patch.object(pi,'install_pi'), patch.object(pi,'local_presets',return_value=[]), patch.object(pi,'pi_release',return_value=Path(directory)/'release'), patch.object(pi,'run') as run, patch.object(pi.subprocess,'run',return_value=SimpleNamespace(returncode=0)), patch.object(pi.subprocess,'check_output',return_value='test-version'), patch.object(pi,'UNIT_DIR',Path(directory)/'units'):
            # Mock dependency installation only; exercise all bootstrap control flow.
            package=Path(directory)/'release/node_modules'/pi.PACKAGE/'package.json'
            package.parent.mkdir(parents=True)
            with package.open('w') as stream:stream.write('{"version":"test"}')
            pi.install()
            calls=[c.args[0] for c in run.call_args_list]
            self.assertIn(['podman','rm','-f',pi.CONTAINER],calls)
            self.assertTrue(any(c[:2]==['podman','create'] for c in calls))
            self.assertIn(['systemctl','--user','try-restart',pi.UNIT+'.service'],calls)
            self.assertTrue((Path(directory)/'home').is_dir())

    def test_container_is_recreated_when_its_settings_folder_moved(self):
        from types import SimpleNamespace
        for mounted,expected in (('/home/max/app/pi/searxng',True),(None,False)):
            with tempfile.TemporaryDirectory() as directory, patch.object(pi,'ROOT',Path(directory)), patch.object(pi,'run') as run, \
                 patch.object(pi.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout=(mounted or str(Path(directory)/'searxng'))+'\n')):
                pi.ensure_container()
            calls=[c.args[0] for c in run.call_args_list]
            self.assertEqual(['podman','rm','-f',pi.CONTAINER] in calls,expected)
            self.assertEqual(any(c[:2]==['podman','create'] and str(Path(directory)/'searxng')+':/etc/searxng:rw' in c for c in calls),expected)

    def test_official_installer_uses_private_home_and_managed_install(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(pi,'ROOT',Path(directory)), patch.object(pi,'install_node'), patch.object(pi,'run') as run:
            release=Path(directory)/'runtime/install/releases/test'
            def installed(*args,**kwargs):
                marker=Path(directory)/'runtime/install/current-version'
                marker.parent.mkdir(parents=True,exist_ok=True);marker.write_text('test')
                binary=release/'node_modules/.bin/pi'
                binary.parent.mkdir(parents=True);binary.touch()
            run.side_effect=installed
            pi.install_pi()
            args,kwargs=run.call_args
            self.assertIn('https://pi.dev/install.sh | sh',args[0][-1])
            self.assertIn('pipefail',args[0])
            self.assertEqual(kwargs['env']['HOME'],str(Path(directory)/'home'))
            self.assertEqual(kwargs['env']['PI_CODING_AGENT_DIR'],str(Path(directory)/'runtime'))
            self.assertTrue(kwargs['start_new_session'])

    def test_machine_setup_installs_pi_alongside_other_clis(self):
        from step import ne_setup_app_data as data
        with patch.object(data,'chroot_user') as chroot, patch.object(data,'_remove_codex_installer_path'):
            data.install_native_cli_tools('max')
        chroot.assert_any_call('python3 /usr/local/lib/x86-64-setup-pi/pi.py --install-runtime','max')

    def test_launch_recreates_home_and_lists_every_preset_without_a_running_server(self):
        import shutil
        presets=[{'name':'3.8_27b-iq3xs-112k','mode':'desktop','model':'3.8_27b-iq3xs','context':114688,'mtp':4,'tps':74.3},
                 {'name':'flash-iq1-64k','mode':'legion','model':'flash-iq1','context':65536,'mtp':3,'tps':None}]
        with tempfile.TemporaryDirectory() as directory, patch.object(pi,'ROOT',Path(directory)), patch.object(pi,'UNIT_DIR',Path(directory)/'units'):
            root=Path(directory);(root/'config').mkdir();(root/'run').mkdir()
            shutil.copy2(SOURCE/'models.json',root/'config/models.json')
            (root/'config/settings.json').write_text('{}')
            (root/'run/gateway.sock').touch()
            with patch.object(pi,'runtime_ready',return_value=True), patch.object(pi,'install') as install, patch.object(pi,'local_presets',return_value=presets), \
                 patch.object(pi,'llm_output',return_value=''), patch.object(pi.urllib.request,'urlopen') as request, patch.object(pi,'run'), patch.object(pi,'ensure_container'), patch.object(pi,'run_session') as execute:
                pi.launch(SOURCE,[])
                default=execute.call_args.args[0]
                pi.launch(SOURCE,[],model='3.8_27b-iq3xs-112k')
                chosen=execute.call_args.args[0]
            install.assert_not_called()
            request.assert_not_called()
            self.assertTrue((root/'home').is_dir())
            models=json.loads((root/'config/models.json').read_text())['providers']['local']['models']
            self.assertEqual([m['id'] for m in models],['3.8_27b-iq3xs-112k','flash-iq1-64k'])
            self.assertEqual(models[0]['contextWindow'],114688)
            self.assertEqual(models[0]['maxTokens'],8192)
            self.assertIn('~74 tok/s',models[0]['name'])
            self.assertNotIn('tok/s',models[1]['name'])
            overrides=json.loads((root/'config/settings.json').read_text())['compaction']['modelOverrides']
            self.assertEqual(set(overrides),{'local/3.8_27b-iq3xs-112k','local/flash-iq1-64k'})
            # Pi starts on Opus; a local preset given with --model starts on the local provider.
            self.assertEqual(default[default.index('PI_SELECTED_MODEL')+1],'claude-opus-5-5')
            self.assertEqual(default[default.index('PI_SELECTED_PROVIDER')+1],'anthropic')
            self.assertEqual(chosen[chosen.index('PI_SELECTED_MODEL')+1],'3.8_27b-iq3xs-112k')
            self.assertEqual(chosen[chosen.index('PI_SELECTED_PROVIDER')+1],'local')
            for name in ('web.ts','llm.ts','gateway.py'):
                self.assertTrue(((root/'config'/name) if name.endswith('.ts') else (root/name)).is_file())

    def test_last_local_session_stops_the_model_but_others_keep_it(self):
        import fcntl
        with tempfile.TemporaryDirectory() as directory, patch.object(pi,'ROOT',Path(directory)), patch.object(pi,'stop_local_model') as stop:
            root=Path(directory)
            other_marker=None
            class Child:
                def wait(self):return 3
            with patch.object(pi.subprocess,'Popen',return_value=Child()), patch.object(pi.signal,'signal'):
                other=root/'run/local-sessions';other.mkdir(parents=True)
                other_marker=(other/'999999').open('w');fcntl.flock(other_marker,fcntl.LOCK_EX)
                with self.assertRaises(SystemExit) as raised:pi.run_session(['bwrap'])
                self.assertEqual(raised.exception.code,3)
                stop.assert_not_called()
                other_marker.close()
                with self.assertRaises(SystemExit):pi.run_session(['bwrap'])
                stop.assert_called_once()
                self.assertEqual(list(other.iterdir()),[])


class GatewayReasoningTests(unittest.TestCase):
    def test_thinking_levels_use_the_names_of_the_preset_template(self):
        import asyncio
        import sys
        import types
        sys.modules.setdefault('bs4', types.SimpleNamespace(BeautifulSoup=None))
        sys.path.insert(0, str(SOURCE))
        self.addCleanup(sys.path.remove, str(SOURCE))
        spec = importlib.util.spec_from_file_location('pi_gateway', SOURCE/'gateway.py')
        gateway = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gateway)
        rows = {'4_35b-q4kxl-128k': {'name': '4_35b-q4kxl-128k', 'port': 8080, 'reasoning_efforts': {'none': 'off', 'medium': 'high'}},
                '4_35b-q4kxl-320k': {'name': '4_35b-q4kxl-320k', 'port': 8081, 'reasoning_efforts': {'none': 'off', 'medium': 'high'}},
                '3.5_9b-128k': {'name': '3.5_9b-128k', 'reasoning_efforts': {}}}
        targets = []

        async def send(body):
            sent = []

            class Request:
                path = '/v1/chat/completions'
                method = 'POST'
                async def json(self):
                    return json.loads(json.dumps(body))

            async def presets():
                return rows

            async def current():
                return {body['model']}

            async def forward(req, target, d, out=None):
                sent.append(d)
                targets.append(target)

            with patch.object(gateway, 'authorise'), patch.object(gateway, 'presets', presets), \
                 patch.object(gateway, 'current', current), patch.object(gateway, 'forward', forward):
                await gateway.model(Request())
            return sent[0]

        qwen4 = asyncio.run(send({'model': '4_35b-q4kxl-128k', 'messages': [], 'reasoning_effort': 'medium',
                                  'chat_template_kwargs': {'reasoning_effort': 'none'}}))
        self.assertEqual((qwen4['reasoning_effort'], qwen4['chat_template_kwargs']['reasoning_effort']), ('high', 'off'))
        self.assertEqual(qwen4['model'], 'local')
        dense = asyncio.run(send({'model': '3.5_9b-128k', 'messages': [], 'reasoning_effort': 'medium'}))
        self.assertEqual(dense['reasoning_effort'], 'medium')
        # The other machine's preset is reached through the controller's tunnel.
        asyncio.run(send({'model': '4_35b-q4kxl-320k', 'messages': []}))
        self.assertEqual(targets, ['http://127.0.0.1:8080/v1/chat/completions', 'http://127.0.0.1:8080/v1/chat/completions',
                                   'http://127.0.0.1:8081/v1/chat/completions'])


class BridgeTests(unittest.TestCase):
    def test_the_bridge_never_writes_over_pis_screen(self):
        # socat reports every client that hangs up mid-request; Pi's terminal is not the place for it.
        script = (Path(__file__).resolve().parents[1] / 'app/Pi/inside.sh').read_text()
        bridge = script[script.index('socat TCP4-LISTEN:18080'):script.index('bridge_pid=$!')]
        self.assertIn('2>>"$PI_RUNTIME_DIR/home/gateway-bridge.log"', bridge)
