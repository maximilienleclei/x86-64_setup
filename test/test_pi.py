import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / 'config/app/Pi'
# Load the module simply: one copy, as every other module in the suite gets.
sys.path.insert(0, str(SOURCE))
sys.modules.pop('pi', None)
import pi  # noqa: E402


class BootstrapTests(unittest.TestCase):
    def test_sandbox_flags_and_the_retired_free_flag(self):
        import sys
        with patch.object(sys,'argv',['pi','--sandbox']),patch.object(pi,'launch') as launch:
            pi.main()
        self.assertTrue(launch.call_args.kwargs['sandbox'])
        with patch.object(sys,'argv',['pi']),patch.object(pi,'launch') as launch:
            pi.main()
        self.assertFalse(launch.call_args.kwargs['sandbox'])
        with patch.object(sys,'argv',['pi','--free']),patch.object(pi,'launch') as launch:
            with self.assertRaises(SystemExit) as raised:pi.main()
        self.assertEqual(raised.exception.code,2);launch.assert_not_called()
        command=pi.free_command(Path('/home/max'),[],'a-preset','fixture')
        self.assertNotIn('bwrap',command);self.assertIn('PI_FREE=1',command)

    def launch_modes(self,root,local=()):
        """The command and capability each kind of launch gets."""
        import shutil
        (root/'config').mkdir();(root/'run').mkdir()
        shutil.copy2(SOURCE/'models.json',root/'config/models.json');(root/'run/gateway.sock').touch()
        presets=[{'name':name,'model':name,'context':65536,'mtp':3} for name in local]
        commands=[]
        with patch.object(pi,'runtime_ready',return_value=True),patch.object(pi,'local_presets',return_value=presets),patch.object(pi,'llm_output',return_value=''),patch.object(pi,'run') as run,patch.object(pi,'ensure_container'), patch.object(pi,'run_session') as execute:
            def launch(**options):
                pi.launch(SOURCE,[],**options);commands.append(execute.call_args.args[0])
                return commands[-1]
            yield launch,run

    def test_claude_runs_on_the_host_and_a_local_model_in_the_sandbox(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(pi,'ROOT',Path(directory)),patch.object(pi,'UNIT_DIR',Path(directory)/'units'):
            root=Path(directory)
            for launch,run in self.launch_modes(root,local=['a-preset']):
                host=launch()
                token=next(arg.split('=',1)[1] for arg in host if arg.startswith('PI_GATEWAY_TOKEN='))
                self.assertEqual(pi.provider_config().session_provider(root,token),'free')
                self.assertIn('PI_FREE=1',host);self.assertNotIn('bwrap',host)
                self.assertIn(unittest.mock.call(['systemctl','--user','start',pi.UNIT+'-bridge.service']),run.call_args_list)
                self.assertTrue((root/'units'/(pi.UNIT+'-bridge.service')).exists())
                for sandboxed in (launch(model='a-preset'),launch(sandbox=True),launch(readonly=True)):
                    self.assertEqual(sandboxed[0],'systemd-run');self.assertIn('--property=MemoryMax='+pi.SANDBOX_MEMORY,sandboxed)
                    self.assertEqual(sandboxed[sandboxed.index('--')+1],'bwrap')
                    token=sandboxed[sandboxed.index('PI_GATEWAY_TOKEN')+1]
                    self.assertEqual(pi.provider_config().session_provider(root,token),'local')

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
            # Project-local Pi files load only in projects trusted with /trust: a sandboxed
            # local model can write them into its project.
            for flag in ('--offline','--no-extensions','--no-skills','--no-context-files','--no-approve','--approve'):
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
        from build import na_setup_app_wrappers as wrappers
        writes = {}
        with patch.object(wrappers, 'build_path', side_effect=lambda p:p), patch.object(wrappers, 'write_file', side_effect=lambda p,t,mode:writes.update({p:(t,mode)})):
            wrappers.install_pi_wrapper()
        for name in ('pi.py','gateway.py','gateway.service','web.ts','llm.ts','inside.sh','settings.json','models.json','searxng.yml'):
            self.assertIn('/usr/local/lib/x86-64-setup-pi/'+name,writes)
        self.assertEqual(writes['/usr/local/bin/pi'][1],0o755)

    def test_host_files_keep_their_real_paths_read_only_except_the_project(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(pi,'ROOT',Path(directory)/'Pi'):
            project=Path(directory)/'project';(project/'.git/hooks').mkdir(parents=True);(project/'.git/config').touch()
            (project/'.pi').mkdir();(project/'src').mkdir()
            cmd=pi.sandbox_command(project/'src',[])
        self.assertIn('--unshare-all',cmd);self.assertIn('--disable-userns',cmd)
        self.assertEqual(cmd[cmd.index('--chdir')+1],str(project/'src'))
        self.assertNotIn('--share-net',cmd)
        self.assertEqual(cmd[cmd.index('--ro-bind')+1:cmd.index('--ro-bind')+3],['/','/'])
        binds=[cmd[i+1] for i,arg in enumerate(cmd) if arg=='--bind']
        self.assertIn(str(project),binds)  # the whole Git work tree, not only the folder Pi opened in
        read_only=[cmd[i+1] for i,arg in enumerate(cmd) if arg=='--ro-bind']
        for path in ('.git/hooks','.git/config','.pi'):self.assertIn(str(project/path),read_only)
        tmpfs=[cmd[i+1] for i,arg in enumerate(cmd) if arg=='--tmpfs']
        self.assertIn('/run',tmpfs);self.assertIn('/tmp',tmpfs)
        self.assertIn('PI_RUNTIME_DIR',cmd)

    def test_write_json_survives_concurrent_writers_on_one_path(self):
        # Two pis started in the same moment used to share one fixed 'settings.tmp'
        # and fail with 'No such file or directory: settings.tmp -> settings.json'.
        errors: list[BaseException] = []
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory)/'config/settings.json'

            def writer(number):
                try:
                    for round_number in range(20):
                        pi.write_json(target, {'writer': number, 'round': round_number})
                except BaseException as error:  # noqa: BLE001 - recorded, not raised
                    errors.append(error)

            threads = [threading.Thread(target=writer, args=(number,)) for number in range(8)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=60)
            self.assertFalse(any(thread.is_alive() for thread in threads))
            self.assertIn('writer', json.loads(target.read_text()))  # always valid JSON
            self.assertEqual([path.name for path in (Path(directory)/'config').iterdir()],
                             ['settings.json'])  # every temporary file was replaced or removed

    def test_write_json_removes_its_temporary_file_when_writing_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory)/'settings.json'
            with self.assertRaises(TypeError):
                pi.write_json(target, {'bad': object()})
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_a_worktrees_git_file_stays_read_only_in_the_sandbox(self):
        # In a worktree .git is a file naming the real git dir: a model that replaced
        # it would make the host's git run its commands from somewhere else.
        with tempfile.TemporaryDirectory() as directory, patch.object(pi, 'ROOT', Path(directory)/'Pi'):
            project = Path(directory)/'project'
            project.mkdir()
            (project/'.git').write_text('gitdir: /elsewhere/main/.git/worktrees/x\n')
            (project/'src').mkdir()
            cmd = pi.sandbox_command(project/'src', [])
        pairs = [(cmd[i+1], cmd[i+2]) for i, arg in enumerate(cmd) if arg == '--ro-bind']
        self.assertIn((str(project/'.git'), str(project/'.git')), pairs)

    def test_a_sandbox_never_writes_where_the_host_runs_files(self):
        with patch.object(pi,'ROOT',Path('/home/max/app/Pi')):
            for folder in ('/','/home','/home/max','/home/max/.config','/home/max/.config/systemd/user','/home/max/app',
                           '/home/max/app/Claude Code','/home/max/app/Pi/home','/home/max/.ssh','/home/max/.local/bin'):
                self.assertTrue(pi.writes_host_startup(Path(folder)),folder)
            for folder in ('/home/max/cloud/Proton Drive/produce/x86-64_setup','/tmp/project','/home/max/code'):
                self.assertFalse(pi.writes_host_startup(Path(folder)),folder)

    def test_sandbox_gets_no_display_or_session_bus_and_copies_through_the_terminal(self):
        import os
        session={'WAYLAND_DISPLAY':'wayland-1','DISPLAY':':1','XDG_RUNTIME_DIR':'/run/user/1000',
                 'XAUTHORITY':'/run/user/1000/xauth','DBUS_SESSION_BUS_ADDRESS':'unix:path=/run/user/1000/bus',
                 'SSH_CONNECTION':'fixture','PRIVATE_TEST_VALUE':'not-forwarded'}
        with tempfile.TemporaryDirectory() as directory,patch.object(pi,'ROOT',Path(directory)),patch.dict(os.environ,session,clear=True):
            cmd=pi.sandbox_command(Path(directory),[])
        variables={cmd[i+1]:cmd[i+2] for i,arg in enumerate(cmd) if arg=='--setenv'}
        for key in ('WAYLAND_DISPLAY','DISPLAY','XDG_RUNTIME_DIR','XAUTHORITY','DBUS_SESSION_BUS_ADDRESS','PRIVATE_TEST_VALUE'):
            self.assertNotIn(key,variables)
        self.assertEqual(variables['SSH_CONNECTION'],'fixture')
        self.assertEqual(variables['PI_CLIPBOARD_OSC52'],'1')

    def test_sandbox_hides_gateway_keys_and_other_session_capabilities(self):
        import shutil,subprocess
        if not shutil.which('bwrap'):
            self.skipTest('bubblewrap is required for the mount check')
        # Not under /tmp: the sandbox has its own.
        with tempfile.TemporaryDirectory(dir='/var/tmp') as folder, patch.object(pi,'ROOT',Path(folder)/'Pi'):
            root=Path(folder)/'Pi';project=Path(folder)/'project'
            (root/'secrets').mkdir(parents=True);(root/'run/provider-sessions').mkdir(parents=True)
            (project/'.git/hooks').mkdir(parents=True);(project/'.git/config').write_text('')
            (root/'secrets/anthropic-api-key').write_text('fixture-key-private')
            (root/'run/provider-sessions/other.json').write_text('fixture-capability')
            (root/'home/.pi-agent').mkdir(parents=True);(root/'home/.pi-agent/settings.json').write_text('host')
            (root/'visible.txt').write_text('VISIBLE_OK')
            checks=['set -u',
                'test ! -e '+str(root/'secrets/anthropic-api-key'),
                'test ! -e '+str(root/'run/provider-sessions/other.json'),
                'test -z "$(ls -A /run)$(ls -A /tmp)"',                             # no host sockets
                '! unshare -Ur true 2>/dev/null',                              # no nested namespaces
                'test ! -e '+str(root/'home/.pi-agent/settings.json'),         # its own Pi settings
                'echo sandbox > '+str(root/'home/.pi-agent/settings.json'),
                '! touch '+str(root/'visible.txt')+' 2>/dev/null',             # host files are read-only
                '! touch '+str(project/'.git/hooks/pre-commit')+' 2>/dev/null',
                '! touch '+str(project/'.git/config')+' 2>/dev/null',
                'touch '+str(project/'written'),
                'cat '+str(root/'visible.txt')]
            (root/'inside.sh').write_text(' && '.join(checks)+'\n')
            result=subprocess.run(pi.sandbox_command(project,[],token='fixture'),capture_output=True,text=True,timeout=10)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(result.stdout,'VISIBLE_OK')
            self.assertEqual((root/'secrets/anthropic-api-key').read_text(),'fixture-key-private')
            self.assertEqual((root/'home/.pi-agent/settings.json').read_text(),'host')
            self.assertEqual((root/'home/.pi-agent-sandbox/settings.json').read_text(),'sandbox\n')
            self.assertTrue((project/'written').exists())

    def test_readonly_covers_the_project_but_preserves_pi_state(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(pi,'ROOT',Path(directory)):
            cmd=pi.sandbox_command(Path('/home/max/project'),[],readonly=True)
        self.assertEqual(cmd[cmd.index('--ro-bind')+1:cmd.index('--ro-bind')+3],['/','/'])
        binds=[cmd[i+1] for i,arg in enumerate(cmd) if arg=='--bind']
        self.assertEqual(binds,[directory+'/home/.pi-sessions',directory+'/home/.pi-agent-sandbox'])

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

    def test_podman_uses_the_real_homes_store(self):
        # Under Claude Code HOME and XDG_DATA_HOME point elsewhere: a second store
        # would get a second pi-searxng holding the search port.
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as directory, patch.object(pi,'ROOT',Path(directory)), patch.object(pi,'run') as run, \
             patch.object(pi.subprocess,'run',return_value=SimpleNamespace(returncode=1,stdout='')) as probe:
            pi.ensure_container()
        for call in (*run.call_args_list,*probe.call_args_list):
            self.assertEqual(call.args[0][0],'podman')
            self.assertEqual(call.kwargs['env']['XDG_DATA_HOME'],'/home/max/.local/share')
            self.assertEqual(call.kwargs['env']['HOME'],'/home/max')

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
        from build import ne_setup_app_data as data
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
            # Pi starts on Opus, on the host; a local preset given with --model starts on the local provider.
            self.assertIn('PI_SELECTED_MODEL=claude-opus-5-5',default)
            self.assertIn('PI_SELECTED_PROVIDER=anthropic',default)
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

    def test_closing_the_terminal_still_releases_the_model(self):
        # The tab is closed: its terminal is gone (writing to it fails) and everything in its session is hung up on
        import os,pty,subprocess,time
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);(root/'run').mkdir()
            (root/'llm.py').write_text("import sys,time,pathlib\ntime.sleep(.5);print('Stopped')\n"
                                       "pathlib.Path(sys.argv[0]).with_name('released').write_text(sys.argv[1])\n")
            code=("import importlib.util,pathlib,signal,sys,time\n"
                  "spec=importlib.util.spec_from_file_location('pi',sys.argv[1]);pi=importlib.util.module_from_spec(spec);spec.loader.exec_module(pi)\n"
                  "signal.signal(signal.SIGHUP,lambda *_:None);root=pathlib.Path(sys.argv[2]);pi.ROOT=root;pi.llm_script=lambda:root/'llm.py'\n"
                  "(root/'up').touch();time.sleep(1);pi.stop_local_model()\n")
            ours,theirs=pty.openpty()
            child=subprocess.Popen([sys.executable,'-c',code,str(SOURCE/'pi.py'),directory],stdin=theirs,stdout=theirs,
                                   stderr=subprocess.DEVNULL,start_new_session=True)
            os.close(theirs)
            while not (root/'up').exists() and child.poll() is None:time.sleep(.02)
            os.close(ours)
            child.wait(timeout=20)
            self.assertEqual((root/'released').read_text(),'release')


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
        rows = {'Qwen4-35B-A3B,UD-Q4_K_XL,128k': {'name': 'Qwen4-35B-A3B,UD-Q4_K_XL,128k', 'port': 8080, 'reasoning_efforts': {'none': 'off', 'medium': 'high'}},
                'Qwen4-35B-A3B,UD-Q4_K_XL,320k': {'name': 'Qwen4-35B-A3B,UD-Q4_K_XL,320k', 'port': 8081, 'reasoning_efforts': {'none': 'off', 'medium': 'high'}},
                'Qwen3.5-9B,Q4_K_M,128k': {'name': 'Qwen3.5-9B,Q4_K_M,128k', 'reasoning_efforts': {}}}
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

        qwen4 = asyncio.run(send({'model': 'Qwen4-35B-A3B,UD-Q4_K_XL,128k', 'messages': [], 'reasoning_effort': 'medium',
                                  'chat_template_kwargs': {'reasoning_effort': 'none'}}))
        self.assertEqual((qwen4['reasoning_effort'], qwen4['chat_template_kwargs']['reasoning_effort']), ('high', 'off'))
        self.assertEqual(qwen4['model'], 'local')
        dense = asyncio.run(send({'model': 'Qwen3.5-9B,Q4_K_M,128k', 'messages': [], 'reasoning_effort': 'medium'}))
        self.assertEqual(dense['reasoning_effort'], 'medium')
        # The other machine's preset is reached through the controller's tunnel.
        asyncio.run(send({'model': 'Qwen4-35B-A3B,UD-Q4_K_XL,320k', 'messages': []}))
        self.assertEqual(targets, ['http://127.0.0.1:8080/v1/chat/completions', 'http://127.0.0.1:8080/v1/chat/completions',
                                   'http://127.0.0.1:8081/v1/chat/completions'])


class BridgeTests(unittest.TestCase):
    def test_the_bridge_never_writes_over_pis_screen(self):
        # socat reports every client that hangs up mid-request; Pi's terminal is not the place for it.
        script = (Path(__file__).resolve().parents[1] / 'config/app/Pi/inside.sh').read_text()
        bridge = script[script.index('socat TCP4-LISTEN:18080'):script.index('bridge_pid=$!')]
        self.assertIn('2>>/tmp/gateway-bridge.log', bridge)
