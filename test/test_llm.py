import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import tarfile
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import patch

MODULE = Path(__file__).parents[1] / 'config/app/LLM Serve/llm.py'
# The controller's folders default to the real ~/app/LLM Serve: every test starts from a folder of its
# own, so that none ever writes there (one did: peer-desktop-presets.json, which then stopped a build's rename)
_HOME = tempfile.TemporaryDirectory()
os.environ['LLM_HOME'] = str(Path(_HOME.name) / 'home')
os.environ['LLM_ENGINE_HOME'] = str(Path(_HOME.name) / 'engine')
spec = importlib.util.spec_from_file_location('llm', MODULE)
llm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(llm)
strata = llm.strata_engine
basalt = llm.basalt_engine
ASK_PEER = llm.ask_peer

HOSTS = ('desktop', 'legion', 'deck', 'macbook')
DESKTOP = ['Qwen4-35B-A3B,UD-Q4_K_XL,128k', 'Qwen4-35B-A3B,UD-Q4_K_XL,256k']  # the desktop's presets


@contextlib.contextmanager
def on_host(host):
    with patch.object(llm, 'local_host', return_value=host):
        yield


def run_cli(*arguments, host='desktop'):
    """llm.py's command line, in process, on host."""
    out, err = io.StringIO(), io.StringIO()
    with on_host(host), patch.object(llm.sys, 'argv', ['llm', *arguments]), \
         contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            llm.main()
            code = 0
        except SystemExit as exit:
            code = exit.code or 0
    return code, out.getvalue(), err.getvalue()


class PresetTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for name, value in (('ROOT', Path(folder.name)), ('ask_peer', lambda peer: None)):
            p = patch.object(llm, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_a_peers_presets_are_the_ones_it_lists_itself(self):
        # Legion's image is newer than the desktop's: its own list counts, not the desktop's copy.
        listed = [{'name': 'Qwen4-35B-A3B,new,1024k', 'mode': 'legion', 'host': 'legion', 'port': 8080, 'context': 1048576}]
        asked = []
        with on_host('desktop'), patch.object(llm, 'online_machines', return_value={'legion'}), \
             patch.object(llm, 'ask_peer', side_effect=lambda peer: asked.append(peer) or listed):
            rows = [row for group in llm.profile_groups() for row in group]
            self.assertEqual([(row['name'], row['port']) for row in rows], [('Qwen4-35B-A3B,UD-Q4_K_XL,128k', 8080), ('Qwen4-35B-A3B,UD-Q4_K_XL,256k', 8080), ('Qwen4-35B-A3B,new,1024k', 8081)])
            profile = llm.start_profile('qwen4-35b-a3b,NEW,1024')
            self.assertEqual((profile['mode'], llm.preset_label(profile)), ('legion', 'Qwen4-35B-A3B,new,1024k'))
            with self.assertRaises(llm.argparse.ArgumentTypeError):
                llm.start_profile('Qwen4-35B-A3B,NVFP4.basalt,768k')  # the desktop's copy names it; Legion no longer offers it
        self.assertEqual(asked, ['legion'])  # reused for a minute

    def test_a_peer_that_cannot_be_asked_is_offered_from_this_machines_copy_for_a_minute(self):
        asked = []
        with on_host('desktop'), patch.object(llm, 'ask_peer', side_effect=lambda peer: asked.append(peer)):
            for _ in range(2):
                self.assertEqual([row['name'] for row in llm.peer_rows('legion', 'desktop')], [row['name'] for row in llm.rows_for('legion')])
            self.assertEqual(asked, ['legion'])
            os.utime(llm.peer_list_file('legion'), (0, 0))
            llm.peer_rows('legion', 'desktop')
            self.assertEqual(asked, ['legion', 'legion'])

    def test_asking_a_peer_runs_its_controller_and_checks_the_answer(self):
        rows = [{'name': 'Qwen4-35B-A3B,NVFP4.basalt,768k', 'mode': 'legion', 'context': 786432}]
        for stdout, expected in ((json.dumps(rows), rows), ('[{"name": 1}]', None), ('not json', None)):
            with self.subTest(stdout=stdout), patch.object(llm.subprocess, 'run',
                                                           return_value=subprocess.CompletedProcess([], 0, stdout, '')) as run:
                self.assertEqual(ASK_PEER('legion'), expected)
            self.assertEqual(run.call_args.args[0][5], 'legion')
            self.assertTrue(run.call_args.args[0][6].endswith('llm.py profiles --json --own'))

    def test_own_lists_only_this_machines_presets(self):
        with patch.object(llm, 'online_machines', return_value=set(HOSTS)):
            code, out, _ = run_cli('profiles', '--json', '--own', host='desktop')
        self.assertEqual([row['name'] for row in json.loads(out)], DESKTOP)

    def test_a_machine_off_the_tailnet_offers_nothing(self):
        def names(online):
            with on_host('deck'), patch.object(llm, 'online_machines', return_value=online):
                return [row['name'] for rows in llm.profile_groups() for row in rows]
        self.assertEqual(names({'desktop'}), ['Qwen3.5-9B,Q4_K_M,128k', *DESKTOP])
        self.assertEqual(names(set()), ['Qwen3.5-9B,Q4_K_M,128k'])
        # Tailscale cannot tell: nothing is hidden.
        self.assertEqual(names(None), ['Qwen3.5-9B,Q4_K_M,128k', *(row['name'] for row in llm.rows_for('legion')), *DESKTOP])

    def test_tailscales_view_of_the_machines(self):
        status = {'Self': {'HostName': 'desktop', 'Online': True},
                  'Peer': {'a': {'HostName': 'legion', 'Online': True}, 'b': {'HostName': 'deck', 'Online': False}}}
        with patch.object(llm.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, json.dumps(status), '')):
            self.assertEqual(llm.online_machines(), {'legion'})
        with patch.object(llm.subprocess, 'run', side_effect=FileNotFoundError('tailscale')):
            self.assertIsNone(llm.online_machines())

    def test_every_machine_offers_the_desktops_and_legions_presets(self):
        # (name, machine it runs on, port it is reached on from here)
        # Legion's model is reached on 8081 and the desktop's on 8082 wherever another machine uses it.
        legion = ['Qwen4-35B-A3B,NVFP4.basalt,768k', 'DeepSeek-V4.1-Flash-1214,UD-IQ2_XXS,1024k', 'DeepSeek-V4.1-Flash-1214,UD-Q2_K_XL,1024k']  # fastest first
        remote = [(name, 'legion', 8081) for name in legion]
        desktops = [(name, 'desktop', 8082) for name in DESKTOP]
        expected = {'desktop': [*((name, 'desktop', 8080) for name in DESKTOP), *remote],
                    'legion': [*((name, 'legion', 8080) for name in legion), *desktops],
                    'deck': [('Qwen3.5-9B,Q4_K_M,128k', 'deck', 8080), *remote, *desktops],
                    'macbook': [('Qwen3.5-4B,Q4_K_M,64k', 'macbook', 8080), *remote, *desktops]}
        for host in HOSTS:
            with self.subTest(host=host), on_host(host), patch.object(llm, 'online_machines', return_value=set(HOSTS)):
                self.assertEqual([(row['name'], row['host'], row['port']) for rows in llm.profile_groups() for row in rows],
                                 expected[host])
        with on_host('desktop'):
            self.assertEqual(llm.start_profile('Qwen4-35B-A3B,NVFP4.basalt,768k')['mode'], 'legion')

    def test_the_desktop_runs_qwen4_on_strata_and_legion_on_basalt(self):
        desktop = llm.resolve_profile('desktop', 'Qwen4-35B-A3B,UD-Q4_K_XL,128k')
        self.assertEqual((desktop['engine'], desktop['backend'], desktop['context'], desktop['model']),
                         ('strata', 'hip', 131072, 'QWEN4_Q4_K_XL'))
        self.assertEqual((desktop['reserve_vram_mib'], desktop['engine_vram_reserve_mib'], desktop['reserve_ram_mib'],
                          desktop['kv']), (256, 1536, 1024, 'int8'))
        legion = llm.resolve_profile('legion', 'Qwen4-35B-A3B,NVFP4.basalt,768k')
        self.assertEqual((legion['engine'], legion['backend'], legion['context'], legion['model']),
                         ('basalt', 'cuda', 786432, 'QWEN4_NVFP4_BASALT'))
        self.assertEqual((legion['reserve_vram_mib'], legion['reserve_ram_mib'], legion['engine_ram_reserve_mib'],
                          legion['kv'], legion['kv_resident']), (256, 1024, 1024, 'int8', 20480))
        self.assertEqual((llm.mtp_label(legion), llm.cache_label(legion)), ('DFlash2', 'INT8'))
        for profile in (desktop, legion):
            # Pi's thinking levels in Qwen4's names, which Strata and Basalt both take.
            self.assertEqual(profile['reasoning_efforts'], {'none': 'off', 'minimal': 'low', 'medium': 'high'})

    def test_deck_and_macbook_run_llama_cpp(self):
        for host, name in (('deck', 'Qwen3.5-9B,Q4_K_M,128k'), ('macbook', 'Qwen3.5-4B,Q4_K_M,64k')):
            with self.subTest(host=host):
                profile = llm.resolve_profile(host, name)
                self.assertEqual(profile['engine'], 'llama')
                args = llm.server_command(profile)
                self.assertEqual(args[0], str(llm.ENGINE / 'build-vulkan/bin/llama-server'))
                self.assertEqual(args[args.index('--device') + 1], 'Vulkan0')
                self.assertEqual(args[args.index('--ctx-size') + 1], str(profile['context']))
                self.assertNotIn('--rpc', args)

    def test_names_accept_the_k_suffix_or_not_and_reject_others(self):
        with on_host('legion'):
            self.assertEqual(llm.start_profile('Qwen4-35B-A3B,NVFP4.basalt,768')['context'], 786432)
            self.assertEqual(llm.start_profile('qwen4-35b-a3b,nvfp4.basalt,768K')['context'], 786432)
            with self.assertRaises(llm.argparse.ArgumentTypeError):
                llm.start_profile('3.8_27b-q2kxl-64k')
        with self.assertRaisesRegex(ValueError, 'legion presets'):
            llm.resolve_profile('legion', 'Qwen4-35B-A3B,UD-Q4_K_XL,128k')

    def test_tuning_settings_are_checked_per_engine(self):
        tuning = llm.MANIFEST['profiles']['legion']['context_tuning']['QWEN4_NVFP4_BASALT']['786432']['settings']
        with patch.dict(tuning, mtp_depth=2), self.assertRaisesRegex(ValueError, 'Unsupported tuning settings for basalt'):
            llm.resolve_profile('legion', 'Qwen4-35B-A3B,NVFP4.basalt,768k')
        for key in ('reserve_ram_mib', 'kv_resident'):
            with self.subTest(key=key), patch.dict(tuning, {key: -1}), self.assertRaisesRegex(ValueError, 'nonnegative'):
                llm.resolve_profile('legion', 'Qwen4-35B-A3B,NVFP4.basalt,768k')

    def test_ngram_drafting_is_checked(self):
        profile = {**llm.resolve_profile('deck', 'Qwen3.5-9B,Q4_K_M,128k'), 'ngram': 'ngram-mod'}
        args = llm.server_command(profile)
        self.assertIn('ngram-mod', args[args.index('--spec-type') + 1])
        with self.assertRaisesRegex(ValueError, 'ngram'):
            llm.server_command({**profile, 'ngram': 'lookup'})

    def test_profiles_list_speed_and_engine(self):
        code, out, _ = run_cli('profiles', '--json', host='desktop')
        self.assertEqual(code, 0)
        row = json.loads(out)[0]
        self.assertEqual((row['name'], row['engine'], row['mtp']), ('Qwen4-35B-A3B,UD-Q4_K_XL,128k', 'strata', 'MTP'))
        code, out, _ = run_cli('profiles', host='deck')
        self.assertEqual(code, 0)
        self.assertIn('Qwen3.5-9B,Q4_K_M,128k', out)
        self.assertIn('llama', out)

    def test_the_speed_shown_is_the_first_code_and_edit_answers(self):
        self.assertEqual(llm.measured_speed_summary({'coding_tps': [100.0, 80.0, 300.0]})[1], '90.0 tok/s')
        self.assertEqual(llm.measured_speed_summary({})[1], 'unmeasured')

    def test_dry_run_has_no_side_effects(self):
        with patch.object(llm, 'run_start') as start, patch.object(llm, 'prepare_engine') as prepare:
            code, out, _ = run_cli('start', 'Qwen3.5-9B,Q4_K_M,128k', '--dry-run', host='deck')
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)['profile']['context'], 131072)
        start.assert_not_called()
        prepare.assert_not_called()


class StrataTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.pin = llm.MANIFEST['strata']
        self.model = llm.MANIFEST['models']['QWEN4_Q4_K_XL']

    def install_engine(self, backend, content=None):
        folder = strata.engine_folder(self.root, self.pin, backend)
        folder.mkdir(parents=True)
        record = folder / 'engine-component.json'
        record.write_bytes(content if content is not None else b'{"fixture": true}')
        return record

    def write_setup_config(self):
        config = strata.source(self.root) / 'terminal' / strata.SETUP_CONFIG
        config.parent.mkdir(parents=True)
        config.write_text(json.dumps({'exe': 'component:strata-q4-lite', 'port': 8080,
            'args': ['--pack', 'p', '--max-context', '131072', '--kv', 'fp16', '--vram-reserve-mib', '896'],
            'user_args': ['--vram-reserve-mib', '896']}))

    def test_installs_the_pinned_engine_when_setup_left_a_newer_one(self):
        record = b'{"fixture": true}'
        served = self.root / 'served.tar.gz'
        with tarfile.open(served, 'w:gz') as tar:
            entry = tarfile.TarInfo('engine-component.json')
            entry.size = len(record)
            tar.addfile(entry, io.BytesIO(record))
        engine = {'sha256': hashlib.sha256(record).hexdigest(), 'url': served.as_uri(),
                  'archive_sha256': hashlib.sha256(served.read_bytes()).hexdigest()}
        with patch.dict(self.pin['engines']['hip'], engine):
            strata.install_engine(self.root, self.pin, 'hip')
            self.assertTrue(strata.engine_ready(self.root, self.pin, 'hip'))
        with patch.dict(self.pin['engines']['hip'], {**engine, 'archive_sha256': '0' * 64}):
            with self.assertRaisesRegex(RuntimeError, 'not the pinned file'):
                strata.install_engine(self.root, self.pin, 'hip')

    def test_only_the_pinned_engine_counts(self):
        record = self.install_engine('hip')
        with patch.dict(self.pin['engines']['hip'], sha256=hashlib.sha256(record.read_bytes()).hexdigest()):
            self.assertTrue(strata.engine_ready(self.root, self.pin, 'hip'))
        self.assertFalse(strata.engine_ready(self.root, self.pin, 'hip'))
        # Legion runs Basalt: Strata pins no CUDA engine.
        with self.assertRaisesRegex(ValueError, 'No pinned Strata engine'):
            strata.engine_ready(self.root, self.pin, 'cuda')
        with self.assertRaisesRegex(ValueError, 'No pinned Strata engine'):
            strata.engine_ready(self.root, self.pin, 'sycl')

    def test_the_desktops_gpu_has_a_pinned_engine_of_the_tested_release(self):
        self.assertRegex(self.pin['commit'], r'^[0-9a-f]{40}$')
        self.assertEqual(list(self.pin['engines']), ['hip'])
        self.assertRegex(self.pin['engines']['hip']['sha256'], r'^[0-9a-f]{64}$')
        self.assertTrue(self.pin['engines']['hip']['component'].startswith('0.1.81-linux-x86_64-'))
        self.assertTrue(all('==' in package for package in self.pin['python']))

    def test_preparation_runs_once_per_pin_set(self):
        record = self.install_engine('hip')
        self.write_setup_config()
        pin = {**self.pin, 'engines': {**self.pin['engines'], 'hip': {**self.pin['engines']['hip'],
               'sha256': hashlib.sha256(record.read_bytes()).hexdigest()}}}
        strata.receipt(self.root).write_text(json.dumps(strata.wanted(pin, 'hip', self.model)))
        with patch.object(strata, 'run') as run:
            strata.prepare(self.root, pin, 'hip', self.model, 524288, print)
            run.assert_not_called()
        # Another commit is another pin set: everything is prepared again.
        other = {**pin, 'commit': '1' * 40}
        with patch.object(strata, 'run') as run, patch.object(strata, 'checkout'), patch.object(strata, 'python_environment'):
            strata.prepare(self.root, other, 'hip', self.model, 524288, lambda message: None)
        setup = run.call_args_list[-1].args[0]
        self.assertEqual(setup[0], './setup.sh')
        for flag, value in (('--family', 'qwen4-35b-a3b'), ('--model', 'UD-Q4_K_XL'), ('--backend', 'hip'),
                            ('--gguf-dir', str(strata.gguf_dir(self.root))), ('--expert-skip', 'off')):
            self.assertEqual(setup[setup.index(flag) + 1], value)
        self.assertIn('--no-start', setup)
        self.assertEqual(run.call_args_list[-1].kwargs['env']['STRATA_COMPONENTS_DIR'], str(strata.components(self.root)))
        self.assertEqual(json.loads(strata.receipt(self.root).read_text())['commit'], '1' * 40)

    def test_an_engine_other_than_the_pinned_one_is_refused(self):
        self.install_engine('hip', b'another engine')
        with tarfile.open(self.root / 'served.tar.gz', 'w:gz') as tar:
            tar.addfile(tarfile.TarInfo('engine-component.json'))
        served = {'url': (self.root / 'served.tar.gz').as_uri(),
                  'archive_sha256': hashlib.sha256((self.root / 'served.tar.gz').read_bytes()).hexdigest()}
        def download(command, **_options):
            if command[0] == 'curl':
                subprocess.run(command, check=True)
        with patch.dict(self.pin['engines']['hip'], served), patch.object(strata, 'run', download), \
             patch.object(strata, 'checkout'), patch.object(strata, 'python_environment'), \
             self.assertRaisesRegex(RuntimeError, 'does not hold the pinned engine'):
            strata.prepare(self.root, self.pin, 'hip', self.model, 131072, lambda message: None)
        self.assertFalse(strata.receipt(self.root).exists())

    def test_the_run_config_carries_the_presets_context_cache_and_reserve(self):
        self.write_setup_config()
        profile = llm.resolve_profile('desktop', 'Qwen4-35B-A3B,UD-Q4_K_XL,128k')
        args = strata.server_command(self.root, profile)
        self.assertEqual(args[0], str(strata.source(self.root) / 'terminal/.venv/bin/python'))
        self.assertEqual(args[args.index('--config') + 1], str(strata.home(self.root) / 'run-131072.json'))
        self.assertEqual((args[args.index('--host') + 1], args[args.index('--port') + 1]), ('127.0.0.1', '8080'))
        self.assertEqual(args[-1], '--offline')
        config = json.loads(Path(args[args.index('--config') + 1]).read_text())
        # Strata sizes its cache to leave engine_vram_reserve_mib; llm.py then requires reserve_vram_mib free.
        for flag, value in (('--max-context', '131072'), ('--kv', 'int8'), ('--vram-reserve-mib', '1536')):
            self.assertEqual(config['args'][config['args'].index(flag) + 1], value)
        self.assertEqual(config['args'].count('--max-context'), 1)
        self.assertEqual(config['user_args'], ['--vram-reserve-mib', '1536'])
        self.assertEqual(config['port'], 8080)
        # The VRAM goes to experts: little of the context cache and no unpacked copies of the other weights.
        self.assertEqual(config['args'][config['args'].index('--kv-resident') + 1], '16384')
        self.assertEqual((config['qwen4_mtp_spec'], config['env']['STRATA_Q8_PACKED']), (4, '0'))
        self.assertTrue(all(isinstance(value, str) for value in config['env'].values()))

    def test_what_an_older_strata_derived_goes_once_this_one_has_its_own(self):
        self.write_setup_config()
        for name in strata.DERIVED:
            (strata.gguf_dir(self.root) / name / 'x').parent.mkdir(parents=True)
        config = strata.source(self.root) / 'terminal' / strata.SETUP_CONFIG
        config.write_text(json.dumps({'args': ['--native', str(strata.gguf_dir(self.root) / 'trunk40.gguf')]}))  # (still in use)
        (strata.gguf_dir(self.root) / 'model.gguf').write_bytes(b'')
        strata.remove_superseded(self.root)
        self.assertEqual(sorted(path.name for path in strata.gguf_dir(self.root).iterdir()), ['model.gguf', 'trunk40.gguf'])

    def test_older_engines_are_removed(self):
        self.install_engine('hip')
        old = strata.engine_folder(self.root, self.pin, 'hip').with_name('0.1.70-linux-x86_64-hip-rx7900')
        old.mkdir()
        strata.remove_unpinned(self.root, self.pin, 'hip')
        self.assertFalse(old.exists())
        self.assertTrue(strata.engine_folder(self.root, self.pin, 'hip').exists())

    def test_qwen4_files_live_with_strata(self):
        profile = llm.resolve_profile('desktop', 'Qwen4-35B-A3B,UD-Q4_K_XL,128k')
        paths = [llm.model_path(part) for part in llm.model_files(profile)]
        self.assertEqual({path.parent for path in paths}, {strata.gguf_dir(llm.ROOT)})
        self.assertEqual([path.name for path in paths], ['Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf',
                                                         'Qwen4-35B-A3B-UD-Q4_K_XL-00002-of-00002.gguf'])


class BasaltTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.pin = llm.MANIFEST['basalt']
        self.profile = llm.resolve_profile('legion', 'Qwen4-35B-A3B,NVFP4.basalt,768k')

    def complete(self, commit=None):
        folder = basalt.install(self.root, {**self.pin, 'commit': commit or self.pin['commit']})
        (folder / 'bin').mkdir(parents=True)
        (folder / 'bin' / 'basalt').touch()
        (folder / '.venv' / 'bin').mkdir(parents=True)
        (folder / '.venv' / 'bin' / 'python').touch()
        return folder

    def test_the_pin_is_a_commit_and_the_model_file_is_pinned(self):
        self.assertRegex(self.pin['commit'], r'^[0-9a-f]{40}$')
        self.assertEqual(llm.model_path(self.profile), basalt.models(llm.ROOT) / 'Qwen4-35B-A3B-NVFP4.basalt')
        self.assertIn('/jesdga/Qwen4-35B-A3B-Basalt/resolve/' + self.profile['revision'] + '/Qwen4-35B-A3B-NVFP4.basalt',
                      llm.model_url(self.profile))

    def test_only_a_build_with_its_receipt_is_ready(self):
        folder = self.complete()
        self.assertFalse(basalt.ready(self.root, self.pin))
        basalt.receipt(folder).write_text(json.dumps(basalt.wanted(self.pin)))
        self.assertTrue(basalt.ready(self.root, self.pin))
        self.assertFalse(basalt.ready(self.root, {**self.pin, 'commit': '1' * 40}))

    def test_a_build_fetches_the_pinned_commit_for_qwen4_only_then_its_venv(self):
        commands = []

        def run(command, log, progress=None, cwd=None):
            commands.append(command)
            if command[:2] == ['cmake', '--build']:
                folder = Path(command[2]).parent
                (folder / 'bin').mkdir()
                (folder / 'bin' / 'basalt').touch()
            if command[1:3] == ['-m', 'venv']:
                (Path(command[3]) / 'bin').mkdir(parents=True)
                (Path(command[3]) / 'bin' / 'python').touch()
        old = self.complete('2' * 40)
        head = subprocess.CompletedProcess([], 0, self.pin['commit'] + '\n', '')
        with patch.object(basalt, 'run', side_effect=run), patch.object(basalt.subprocess, 'run', return_value=head), \
             patch.object(basalt, 'NVCC', self.root / 'nvcc'), patch.object(basalt.shutil, 'which', return_value='/usr/bin/tool'):
            nvcc = basalt.NVCC
            nvcc.touch()
            basalt.build(self.root, self.pin, lambda message: None)
        fetch = next(command for command in commands if 'fetch' in command)
        self.assertEqual(fetch[-2:], [self.pin['repository'], self.pin['commit']])
        configure = next(command for command in commands if command[:2] == ['cmake', '-S'])
        self.assertIn('-DBASALT_MODELS=qwen4exp', configure)
        self.assertIn(f'-DCMAKE_CUDA_COMPILER={nvcc}', configure)
        self.assertEqual(commands[-1][-2:], ['-r', str(basalt.install(self.root, self.pin) / 'requirements.txt')])
        self.assertTrue(basalt.ready(self.root, self.pin))
        self.assertFalse(old.exists())  # another commit's build goes

    def test_without_the_cuda_compiler_nothing_is_built(self):
        with patch.object(basalt, 'NVCC', self.root / 'missing'), patch.object(basalt, 'run') as run, \
             self.assertRaisesRegex(RuntimeError, 'cuda package'):
            basalt.build(self.root, self.pin, lambda message: None)
        run.assert_not_called()

    def test_the_run_config_carries_the_presets_context_cache_and_reserves(self):
        with patch.object(llm, 'ROOT', self.root):
            command = llm.server_command(self.profile)
        self.assertEqual(command[:2], [str(basalt.install(self.root, self.pin) / 'bin' / 'basalt'), 'serve'])
        config = json.loads(Path(command[command.index('--config') + 1]).read_text())
        entry = config['models'][0]
        self.assertEqual((entry['model'], entry['alias'], entry['max-context'], entry['kv'], entry['kv-resident'],
                          entry['max-running'], entry['vision']),
                         (str(basalt.models(self.root) / 'Qwen4-35B-A3B-NVFP4.basalt'), 'local', 786432, 'int8', 20480, 1, 'off'))
        self.assertEqual(config['engine'], {'ram-reserve-mib': 1024, 'resident-budget-gib': 11.0})
        self.assertEqual(config['server'], {'host': '127.0.0.1', 'port': 8080})


class WarmupTests(unittest.TestCase):
    def test_each_engine_gets_its_own_effort_fields(self):
        # Strata reads the request's own reasoning_effort; Basalt and llama.cpp the template's.
        for host, name, top_level in (('desktop', 'Qwen4-35B-A3B,UD-Q4_K_XL,128k', 'off'), ('legion', 'Qwen4-35B-A3B,NVFP4.basalt,768k', None),
                                      ('deck', 'Qwen3.5-9B,Q4_K_M,128k', None)):
            with self.subTest(host=host), patch.object(llm, 'api', return_value={}) as api:
                llm.warm(llm.resolve_profile(host, name))
                body = api.call_args.args[1]
                self.assertEqual(body.get('reasoning_effort'), top_level)
                self.assertFalse(body['chat_template_kwargs']['enable_thinking'])


class ModelFilesTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        root = Path(self.directory.name)
        for name, value in [('ROOT', root / 'control'), ('ENGINE', root / 'engine')]:
            p = patch.object(llm, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.contents = b'GGUF-test-data-not-a-real-model'
        self.model = {'file': 'fixture.gguf', 'bytes': len(self.contents), 'sha256': hashlib.sha256(self.contents).hexdigest(),
                      'revision': '0' * 40}
        self.path = llm.model_path(self.model)
        self.path.parent.mkdir(parents=True)

    def test_existing_verified_file_does_not_download(self):
        self.path.write_bytes(self.contents)
        with patch.object(llm.subprocess, 'run') as run:
            self.assertEqual(llm.prepare_model(self.model), str(self.path))
            run.assert_not_called()

    def test_corruption_invalidates_receipt_and_is_not_overwritten(self):
        self.path.write_bytes(self.contents)
        self.assertTrue(llm.verified(self.path, self.model))
        self.path.write_bytes(b'x' * len(self.contents))
        self.assertFalse(llm.verified(self.path, self.model))
        with self.assertRaisesRegex(RuntimeError, 'not deleted'):
            llm.prepare_model(self.model)
        self.assertTrue(self.path.exists())

    def test_interrupted_download_resumes_and_checks_hash(self):
        partial = self.path.with_suffix('.gguf.partial')

        def interrupted(args, **kwargs):
            partial.write_bytes(self.contents[:8])
            raise subprocess.CalledProcessError(18, args)
        with patch.object(llm.subprocess, 'run', side_effect=interrupted), self.assertRaises(subprocess.CalledProcessError):
            llm.prepare_model(self.model)
        self.assertFalse(self.path.exists())

        def resume(args, **kwargs):
            self.assertEqual(partial.read_bytes(), self.contents[:8])
            self.assertIn('--continue-at', args)
            self.assertIn('/resolve/' + '0' * 40 + '/', args[-1])
            partial.write_bytes(self.contents)
        with patch.object(llm.subprocess, 'run', side_effect=resume):
            llm.prepare_model(self.model)
        self.assertEqual(self.path.read_bytes(), self.contents)
        self.assertFalse(partial.exists())

    def test_bad_download_never_installed(self):
        partial = self.path.with_suffix('.gguf.partial')

        def bad(args, **kwargs):
            partial.write_bytes(b'x' * len(self.contents))
        with patch.object(llm.subprocess, 'run', side_effect=bad), self.assertRaisesRegex(RuntimeError, 'Checksum mismatch'):
            llm.prepare_model(self.model)
        self.assertFalse(self.path.exists())
        self.assertTrue(partial.exists())

    def test_busy_machine_says_what_it_is_doing(self):
        self.assertIn('Another llm operation', llm.busy_message())
        with llm.long_task():
            llm.note_activity('Building the llama.cpp engine: step 111 of 536 (20 %)')
            message = llm.busy_message()
            self.assertIn('Busy since', message)
            self.assertIn('step 111 of 536', message)
        self.assertFalse(llm.activity_path().exists())

    def test_download_reports_its_percentage(self):
        partial = self.path.with_suffix('.gguf.partial')
        partial.write_bytes(b'x' * 512)
        done = threading.Event()
        seen = []
        with patch.object(llm, 'note_activity', side_effect=lambda message: (seen.append(message), done.set())):
            llm.follow_download(partial, 1024, 'fixture.gguf', done, interval=0.01)
        self.assertEqual(seen, ['Downloading fixture.gguf: 50 % (0.0 of 0.0 GiB)'])

    def test_every_shard_is_downloaded_from_its_folder_and_verified(self):
        table = b'GGUF-ngram-table'
        model = {**self.model, 'file': 'fixture-00001-of-00002.gguf', 'remote_dir': 'UD-Q4_K_XL',
                 'shards': [{'file': 'fixture-00002-of-00002.gguf', 'bytes': len(table), 'sha256': hashlib.sha256(table).hexdigest()}]}
        first = llm.model_path(model)
        second = first.with_name('fixture-00002-of-00002.gguf')
        urls = []

        def fetch(args, **kwargs):
            urls.append(args[-1])
            Path(args[args.index('--output') + 1]).write_bytes(self.contents if args[-1].endswith('00001-of-00002.gguf') else table)
        with patch.object(llm.subprocess, 'run', side_effect=fetch):
            self.assertEqual(llm.prepare_model(model), str(first))
        self.assertEqual([url.split('/resolve/')[1] for url in urls],
                         ['0' * 40 + '/UD-Q4_K_XL/fixture-00001-of-00002.gguf', '0' * 40 + '/UD-Q4_K_XL/fixture-00002-of-00002.gguf'])
        self.assertEqual(second.read_bytes(), table)
        with self.assertRaisesRegex(ValueError, 'shard'):
            llm.model_files({**model, 'shards': [{**model['shards'][0], 'revision': '1' * 40}]})

    def test_disk_space_checked_before_network(self):
        with patch.object(llm.shutil, 'disk_usage', return_value=type('Disk', (), {'free': 0})()), \
             patch.object(llm.subprocess, 'run') as run:
            with self.assertRaisesRegex(RuntimeError, 'disk space'):
                llm.prepare_model(self.model)
            run.assert_not_called()

    def test_real_http_resume_and_atomic_install(self):
        content = self.contents
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append(self.headers.get('Range'))
                offset = int(self.headers.get('Range', 'bytes=0-').split('=')[1].split('-')[0])
                self.send_response(206 if offset else 200)
                if offset:
                    self.send_header('Content-Range', f'bytes {offset}-{len(content)-1}/{len(content)}')
                self.send_header('Content-Length', str(len(content) - offset))
                self.end_headers()
                self.wfile.write(content[offset:])

            def log_message(self, *args):
                pass
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            self.path.with_suffix('.gguf.partial').write_bytes(content[:8])
            with patch.object(llm, 'model_url', return_value=f'http://127.0.0.1:{server.server_port}/fixture'):
                llm.prepare_model(self.model)
            self.assertEqual(requests, ['bytes=8-'])
            self.assertEqual(self.path.read_bytes(), content)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


class StartTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for name, value in (('ROOT', Path(folder.name)),):
            p = patch.object(llm, name, value)
            p.start()
            self.addCleanup(p.stop)
        for name in ('prepare_model', 'prepare_engine', 'check_cuda_device', 'start_unit', 'make_room', 'delete_stale_tmp', 'free_worker'):
            p = patch.object(llm, name)
            p.start()
            self.addCleanup(p.stop)
        for name, value in (('idle', True), ('port_busy', False), ('wait_nvidia_idle', {'status': 'suspended', 'waited_s': 0})):
            p = patch.object(llm, name, return_value=value)
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(llm.time, 'sleep')
        p.start()
        self.addCleanup(p.stop)

    def api(self, context, loaded=True):
        def answer(path, body=None, timeout=5):
            if path == '/health':
                return {'status': 'ok', 'loaded': loaded}
            if path == '/props':
                return {'default_generation_settings': {'n_ctx': context}}
            return {'choices': [{'message': {'content': 'READY'}}]}
        return answer

    def start(self, host, name, gpu, ram):
        profile = llm.resolve_profile(host, name)
        with on_host(host), patch.object(llm, 'api', side_effect=self.api(profile['context'])), \
             patch.object(llm, 'gpu_memory', return_value=gpu), patch.object(llm, 'available_ram_mib', return_value=ram), \
             patch.object(llm, 'stop_server') as stop, patch.object(llm, 'unit_state', return_value={'ActiveState': 'active'}):
            try:
                llm.run_start(profile)
            finally:
                self.stops = stop.call_count
        return profile

    def test_a_start_within_both_reserves_is_published(self):
        profile = self.start('legion', 'Qwen4-35B-A3B,NVFP4.basalt,768k', {'free_mib': 300, 'used_mib': 11000}, 1600)
        self.assertEqual(json.loads((llm.ROOT / 'active.json').read_text())['context'], profile['context'])
        llm.delete_stale_tmp.assert_called_once()
        llm.make_room.assert_not_called()
        self.assertEqual(llm.start_unit.call_count, 1)

    def test_experts_left_on_the_ssd_make_room_and_load_again_once(self):
        log = llm.ROOT / 'server.log'
        log.write_text('[server] warning: 3578 experts on SSD (5.9 GiB) · free 5.9 GiB RAM\n')
        with contextlib.redirect_stderr(io.StringIO()) as err, contextlib.redirect_stdout(io.StringIO()):
            self.start('legion', 'Qwen4-35B-A3B,NVFP4.basalt,768k', {'free_mib': 300, 'used_mib': 11000}, 1600)
        llm.make_room.assert_called_once_with(1600 + 5.9 * 1024 + 1024)  # RAM before the first load, the lack, a margin
        self.assertEqual(llm.start_unit.call_count, 2)
        self.assertIn('read from the SSD', err.getvalue())  # still short after the second load: said so

    def refusing(self, *allowed):
        """start_unit as Basalt refusing the RAM copy's cap while only `allowed` GiB fit, one value per load (None:
        accepted); a refused load exits."""
        loads = iter(allowed)
        caps = []

        def start(profile):
            caps.append(profile.get('resident_budget_gib'))
            fits = next(loads)
            if fits == 'crash':
                (llm.ROOT / 'server.log').write_text('[server] error: out of memory\n')
                self.exited = True
                return
            cap = profile.get('resident_budget_gib')
            refused = fits is not None and cap is not None and cap > fits  # uncapped, Basalt takes what is free
            (llm.ROOT / 'server.log').write_text(
                f'[server] error: --resident-budget-gib {cap} too high: 14.3 GiB free, '
                f'3.1 GiB reserve, file cache and the driver\'s page tracking; max {fits}\n' if refused else '')
            self.exited = refused
        llm.start_unit.side_effect = start
        return caps

    def start_refused(self):
        def state(*_):
            return {'ActiveState': 'failed' if self.exited else 'active'}
        with patch.object(llm, 'unit_state', side_effect=state), contextlib.redirect_stdout(io.StringIO()) as out, \
             contextlib.redirect_stderr(io.StringIO()):
            profile = llm.resolve_profile('legion', 'Qwen4-35B-A3B,NVFP4.basalt,768k')
            healthy = self.api(profile['context'])

            def api(path, body=None, timeout=5):
                if self.exited:
                    raise OSError('connection refused')
                return healthy(path, body, timeout)
            with on_host('legion'), patch.object(llm, 'api', side_effect=api), \
                 patch.object(llm, 'gpu_memory', return_value={'free_mib': 300, 'used_mib': 11000}), \
                 patch.object(llm, 'available_ram_mib', return_value=26000), patch.object(llm, 'stop_server'):
                llm.run_start(profile)
        return out.getvalue()

    def test_a_refused_cap_makes_room_and_loads_again(self):
        caps = self.refusing(10.8, None)
        self.start_refused()
        self.assertEqual(caps, [11.0, 11.0])
        llm.make_room.assert_called_once()
        self.assertAlmostEqual(llm.make_room.call_args.args[0], 26000 + 0.2 * 1024 + 1024)

    def test_a_cap_still_refused_is_dropped(self):
        # What is free shrinks between two loads (the processes swapped out take theirs back): Basalt named 10.9,
        # and would have refused it for 7.4. Uncapped, it cannot refuse.
        caps = self.refusing(10.8, 10.9, None)
        self.start_refused()
        self.assertEqual(caps, [11.0, 11.0, None])
        self.assertEqual(json.loads((llm.ROOT / 'active.json').read_text())['resident_budget_gib'], 11.0)

    def test_a_load_failing_otherwise_is_not_retried(self):
        self.refusing(10.8, 'crash')
        with self.assertRaisesRegex(RuntimeError, 'out of memory'):
            self.start_refused()
        self.assertEqual(llm.start_unit.call_count, 2)

    def test_a_small_shortfall_is_not_worth_a_reload_nor_a_warning(self):
        (llm.ROOT / 'server.log').write_text('[server] warning: 301 experts on SSD (0.5 GiB)\n')  # the cap's rest
        with contextlib.redirect_stderr(io.StringIO()) as err, contextlib.redirect_stdout(io.StringIO()):
            self.start('legion', 'Qwen4-35B-A3B,NVFP4.basalt,768k', {'free_mib': 300, 'used_mib': 11000}, 1600)
        self.assertEqual(llm.start_unit.call_count, 1)
        llm.make_room.assert_not_called()
        self.assertNotIn('read from the SSD', err.getvalue())

    def test_only_a_preset_that_asks_makes_room(self):
        (llm.ROOT / 'server.log').write_text('[server] warning: 3578 experts on SSD (5.9 GiB)\n')
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            self.start('desktop', 'Qwen4-35B-A3B,UD-Q4_K_XL,128k', {'free_mib': 2000, 'used_mib': 14000}, 4000)
        llm.delete_stale_tmp.assert_not_called()
        llm.make_room.assert_not_called()

    def test_too_little_vram_or_ram_stops_the_server(self):
        for gpu, ram, message in (({'free_mib': 200, 'used_mib': 16000}, 4000, 'free VRAM'),
                                  ({'free_mib': 2000, 'used_mib': 14000}, 900, 'RAM headroom')):
            with self.subTest(message=message), self.assertRaisesRegex(RuntimeError, message):
                self.start('desktop', 'Qwen4-35B-A3B,UD-Q4_K_XL,128k', gpu, ram)
            self.assertFalse((llm.ROOT / 'active.json').exists())
            self.assertEqual(self.stops, 2)

    def test_unified_memory_machines_are_checked_against_ram_only(self):
        self.start('deck', 'Qwen3.5-9B,Q4_K_M,128k', None, 1100)
        (llm.ROOT / 'active.json').unlink()
        with self.assertRaisesRegex(RuntimeError, 'RAM headroom'):
            self.start('deck', 'Qwen3.5-9B,Q4_K_M,128k', None, 900)

    def test_a_server_that_exits_reports_its_log(self):
        profile = llm.resolve_profile('legion', 'Qwen4-35B-A3B,NVFP4.basalt,768k')
        (llm.ROOT / 'server.log').write_text('out of memory')
        with on_host('legion'), patch.object(llm, 'api', side_effect=OSError), patch.object(llm, 'stop_server'), \
             patch.object(llm, 'unit_state', return_value={'ActiveState': 'failed'}), \
             self.assertRaisesRegex(RuntimeError, 'out of memory'):
            llm.run_start(profile)

    def test_basalt_is_built_only_after_the_running_model_stops(self):
        order = []
        profile = llm.resolve_profile('legion', 'Qwen4-35B-A3B,NVFP4.basalt,768k')
        with on_host('legion'), patch.object(llm.basalt_engine, 'ready', return_value=False), \
             patch.object(llm, 'prepare_engine', side_effect=lambda profile: order.append('build')), \
             patch.object(llm, 'stop_server', side_effect=lambda: order.append('stop')), \
             patch.object(llm, 'api', side_effect=self.api(profile['context'])), \
             patch.object(llm, 'gpu_memory', return_value={'free_mib': 400, 'used_mib': 11000}), \
             patch.object(llm, 'available_ram_mib', return_value=2500), \
             patch.object(llm, 'unit_state', return_value={'ActiveState': 'active'}):
            llm.run_start(profile)
        self.assertEqual(order[:2], ['stop', 'build'])

    def test_a_preset_left_by_an_older_controller_is_no_state(self):
        # Legion's Strata preset, as the controller before Basalt left it, with no server running.
        llm.atomic_json(llm.ROOT / 'active.json', {'mode': 'legion', 'model': 'QWEN4_Q4_K_XL', 'context': 327680,
                                                   'engine': 'strata'})
        self.assertIsNone(llm.state())
        with patch.object(llm, 'unit_state', return_value={'ActiveState': 'inactive'}):
            code, out, _ = run_cli('status', host='legion')
        self.assertEqual(code, 0)
        self.assertIn('No active managed profile.', out)
        profile = self.start('legion', 'Qwen4-35B-A3B,NVFP4.basalt,768k', {'free_mib': 400, 'used_mib': 11000}, 2400)
        self.assertEqual(json.loads((llm.ROOT / 'active.json').read_text())['model'], profile['model'])

    def test_an_unmanaged_listener_is_refused(self):
        with patch.object(llm, 'port_busy', return_value=True), patch.object(llm, 'stop_server'), on_host('deck'), \
             self.assertRaisesRegex(RuntimeError, 'unmanaged process'):
            llm.run_start(llm.resolve_profile('deck', 'Qwen3.5-9B,Q4_K_M,128k'))


class ReleaseServerTests(unittest.TestCase):
    def release(self, readings):
        with patch.object(llm, 'stop_server') as stop, patch.object(llm.time, 'sleep') as sleep, \
             patch.object(llm, 'available_ram_mib', side_effect=readings):
            llm.release_server()
        stop.assert_called_once()
        return sleep.call_count

    def test_waits_until_the_stopped_servers_ram_is_back(self):
        # As measured on Legion: the RAM comes back over about 1.5 seconds after the unit stops.
        self.assertEqual(self.release([3552, 7306, 25143, 26434, 26434]), 4)

    def test_gives_up_after_the_longest_wait(self):
        clock = iter(range(0, 100, 5))
        with patch.object(llm.time, 'monotonic', side_effect=lambda: next(clock)):
            self.assertEqual(self.release(iter(range(0, 10**6, 1000))), llm.RAM_RELEASE_WAIT // 5 - 1)


class SandboxTests(unittest.TestCase):
    def command(self, root):
        with patch.object(llm, 'ROOT', root), patch.object(llm.Path, 'home', return_value=root/'home'), \
             patch.object(llm.glob, 'glob', side_effect=lambda pattern: {'/dev/kfd': ['/dev/kfd'], '/dev/nvidia*': ['/dev/nvidia0']}.get(pattern, [])):
            return llm.sandboxed({'command': ['engine', '--port', '8080'], 'environment': {'A': 'b'}})

    def test_the_engine_has_no_network_no_host_sockets_and_no_lasting_writes(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            command = self.command(root)
        self.assertEqual(command[0], 'bwrap')
        for flag in ('--unshare-all', '--disable-userns', '--die-with-parent'):
            self.assertIn(flag, command)
        self.assertNotIn('--share-net', command)
        pairs = list(zip(command, command[1:]))
        self.assertIn(('--ro-bind', '/'), pairs)
        self.assertIn(('--tmpfs', '/run'), pairs)
        self.assertIn(('--tmpfs', '/tmp'), pairs)
        self.assertIn(('--tmp-overlay', str(root)), pairs)          # its folder: written only in a throwaway layer
        self.assertIn(('--overlay-src', str(root)), pairs)
        binds = [(command[i + 1], command[i + 2]) for i, arg in enumerate(command) if arg == '--bind']
        self.assertEqual(binds, [(str(root / 'engine-cache'), str(root / 'home/.cache')), (str(root / 'run'), str(root / 'run'))])
        devices = [command[i + 1] for i, arg in enumerate(command) if arg == '--dev-bind']
        self.assertEqual(devices, ['/dev/kfd', '/dev/nvidia0'])
        self.assertEqual(command[-3:-1], [str(llm.SELF), '_serve'])

    def test_the_host_reaches_the_engine_only_through_its_socket(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(llm, 'ROOT', Path(folder)), \
             patch.object(llm, 'sandboxed', return_value=['engine']), patch.object(llm.subprocess, 'Popen') as popen:
            popen.return_value.wait.return_value = 0
            popen.return_value.poll.return_value = 0
            popen.return_value.pid = 1234
            self.assertEqual(llm.watch({'command': ['engine']}), 0)
            bridge, engine = (call.args[0] for call in popen.call_args_list)
        self.assertEqual(bridge, ['socat', 'TCP4-LISTEN:8080,bind=127.0.0.1,reuseaddr,fork', f'UNIX-CONNECT:{folder}/run/engine.sock'])
        self.assertEqual(engine, ['engine'])
        with tempfile.TemporaryDirectory() as folder, patch.object(llm, 'ROOT', Path(folder)), patch.object(llm.subprocess, 'Popen') as popen, \
             patch.object(llm.subprocess, 'run') as run:
            run.return_value.returncode = 3
            self.assertEqual(llm.serve({'command': ['engine'], 'environment': {'A': 'b'}}), 3)
        self.assertEqual(popen.call_args.args[0], ['socat', f'UNIX-LISTEN:{folder}/run/engine.sock,fork', 'TCP4:127.0.0.1:8080'])
        self.assertEqual(run.call_args.args[0], ['engine'])
        self.assertEqual(run.call_args.kwargs['env']['A'], 'b')
        popen.return_value.terminate.assert_called_once()


class PeerTests(unittest.TestCase):
    """The desktop and Legion use each other's model: a lease each, a tunnel on port 8081."""
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        p = patch.object(llm, 'ROOT', Path(folder.name))
        p.start()
        self.addCleanup(p.stop)
        p = patch.object(llm, 'ask_peer', return_value=None)
        p.start()
        self.addCleanup(p.stop)
        self.units = {unit: 'inactive' for unit in (llm.UNIT, llm.peer_unit('legion'), llm.peer_unit('desktop'))}
        p = patch.object(llm, 'unit_state', side_effect=lambda unit=llm.UNIT: {'ActiveState': self.units[unit]})
        p.start()
        self.addCleanup(p.stop)
        p = patch.object(llm.time, 'sleep')
        p.start()
        self.addCleanup(p.stop)

    def test_the_peers_preset_starts_there_in_this_machines_name_and_is_reached_by_a_tunnel(self):
        calls = []

        def run(command, **kwargs):
            calls.append(command)
            if command[0] == 'systemd-run':
                self.units[command[4].split('=', 1)[1]] = 'active'
            return subprocess.CompletedProcess(command, 0)
        with on_host('desktop'), patch.object(llm.subprocess, 'run', side_effect=run), \
             patch.object(llm, 'api', return_value={'status': 'ok'}) as api:
            llm.run_start(llm.start_profile('Qwen4-35B-A3B,NVFP4.basalt,768k'))
        self.assertEqual(calls[0][:5], ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8'])
        self.assertEqual(calls[0][5], 'legion')
        self.assertTrue(calls[0][6].endswith('llm.py start Qwen4-35B-A3B,NVFP4.basalt,768k --for desktop'))
        self.assertIn('127.0.0.1:8081:127.0.0.1:8080', calls[1])
        self.assertEqual(api.call_args.kwargs['port'], 8081)
        with on_host('desktop'), patch.object(llm, 'api', return_value={'status': 'ok'}):
            self.assertEqual([llm.preset_label(peer) for peer in llm.peer_states()], ['Qwen4-35B-A3B,NVFP4.basalt,768k'])
            code, out, _ = run_cli('current', host='desktop')
        self.assertEqual(out.split(), ['Qwen4-35B-A3B,NVFP4.basalt,768k'])

    def test_a_running_preset_only_gains_a_lease(self):
        profile = llm.resolve_profile('legion', 'Qwen4-35B-A3B,NVFP4.basalt,768k')
        llm.atomic_json(llm.ROOT / 'active.json', profile)
        self.units[llm.UNIT] = 'active'
        llm.take_lease('self')
        with on_host('legion'), patch.object(llm, 'start_unit') as start, patch.object(llm, 'prepare_engine') as prepare:
            llm.run_start(profile, 'desktop')
        start.assert_not_called()
        prepare.assert_not_called()
        self.assertEqual(llm.leases(), ['desktop', 'self'])

    def test_the_model_stops_only_when_nobody_holds_a_lease(self):
        llm.take_lease('self')
        llm.take_lease('desktop')
        with on_host('legion'), patch.object(llm, 'idle', return_value=True), patch.object(llm, 'stop_server') as stop, \
             patch.object(llm, 'release_peers'):
            llm.run_release('self')
            stop.assert_not_called()
            self.assertEqual(llm.leases(), ['desktop'])
            llm.run_release('desktop')
            stop.assert_called_once()
        self.assertEqual(llm.leases(), [])

    def test_a_closed_sessions_answer_is_given_time_to_end_then_the_model_stops(self):
        llm.take_lease('self')
        with on_host('legion'), patch.object(llm, 'idle', side_effect=[False, False, True]), patch.object(llm.time, 'sleep'), \
             patch.object(llm, 'stop_server') as stop, patch.object(llm, 'release_peers'):
            llm.run_release('self')
        stop.assert_called_once()

    def test_a_peers_model_that_stopped_unused_is_no_longer_reached(self):
        llm.atomic_json(llm.peer_file('legion'), {'name': 'a-preset', 'mode': 'legion'})
        self.units[llm.peer_unit('legion')] = 'active'  # the tunnel outlives it
        with on_host('desktop'), patch.object(llm, 'api', side_effect=ConnectionResetError):
            self.assertEqual(llm.peer_states(), [])
        with on_host('desktop'), patch.object(llm, 'api', return_value={'status': 'ok'}):
            self.assertEqual(len(llm.peer_states()), 1)

    def unused(self, looks, minutes=1):
        """Run the server's watch over what /slots says every 15 s; the minutes it waited, and what it returned."""
        clock = [0.0]
        looks = iter(looks)

        def wait(timeout):
            clock[0] += timeout
            raise subprocess.TimeoutExpired('server', timeout)

        def look():
            found = next(looks)
            if isinstance(found, Exception):
                raise found
            return found
        with patch.dict(llm.MANIFEST['settings'], idle_stop_minutes=minutes), patch.object(llm, 'slots', side_effect=look), \
             patch.object(llm.time, 'monotonic', side_effect=lambda: clock[0]):
            code = llm.wait_until_unused(SimpleNamespace(wait=wait))
        return clock[0], code

    def test_the_model_stops_after_its_time_without_a_request_whoever_holds_a_lease(self):
        llm.take_lease('self')
        llm.take_lease('desktop')
        llm.atomic_json(llm.ROOT / 'active.json', {'model': 'a'})
        rest, busy, later = [{'n_prompt_tokens': 5}], [{'is_processing': True}], [{'n_prompt_tokens': 9}]
        # Loading, then an answer, then one that came and went between two looks: one minute from that one
        self.assertEqual(self.unused([OSError(), busy, rest, rest, later, later, later, later, later]), (135, 0))
        self.assertEqual(llm.leases(), [])
        self.assertFalse((llm.ROOT / 'active.json').exists())

    def test_statistics_that_move_by_themselves_are_not_a_request(self):
        self.assertEqual(self.unused([[{'ctx_used': 44, 'hit': {'ram_s': look}}] for look in range(9)]), (75, 0))

    def test_a_model_at_work_or_being_switched_is_not_stopped(self):
        busy, rest = [{'is_processing': True}], [{}]
        self.assertEqual(self.unused([busy] * 20 + [rest] * 5)[0], 20 * 15 + 60)
        llm.take_lease('self')
        with llm.control_lock():
            with self.assertRaises(StopIteration):  # still watching when the looks run out
                self.unused([rest] * 12)
        self.assertEqual(llm.leases(), ['self'])

    def test_the_deck_uses_both_big_machines_and_gives_both_back(self):
        calls = []

        def run(command, **kwargs):
            calls.append(command)
            if command[0] == 'systemd-run':
                self.units[command[4].split('=', 1)[1]] = 'active'
            return subprocess.CompletedProcess(command, 0)
        with on_host('deck'), patch.object(llm.subprocess, 'run', side_effect=run), \
             patch.object(llm, 'api', return_value={'status': 'ok'}):
            llm.run_start(llm.start_profile('Qwen4-35B-A3B,NVFP4.basalt,768k'))
            llm.run_start(llm.start_profile('Qwen4-35B-A3B,UD-Q4_K_XL,128k'))
        tunnels = [command for command in calls if command[0] == 'systemd-run']
        self.assertIn('127.0.0.1:8081:127.0.0.1:8080', tunnels[0])
        self.assertEqual(tunnels[0][-1], 'legion')
        self.assertIn('127.0.0.1:8082:127.0.0.1:8080', tunnels[1])
        self.assertEqual(tunnels[1][-1], 'desktop')
        with patch.object(llm, 'api', return_value={'status': 'ok'}):
            code, out, _ = run_cli('current', host='deck')
        self.assertEqual(out.split(), ['Qwen4-35B-A3B,NVFP4.basalt,768k', 'Qwen4-35B-A3B,UD-Q4_K_XL,128k'])
        calls.clear()
        with on_host('deck'), patch.object(llm.subprocess, 'run', side_effect=lambda command, **kwargs:
                                             (calls.append(command), subprocess.CompletedProcess(command, 0))[1]), \
             patch.object(llm, 'idle', return_value=True), patch.object(llm, 'stop_server'):
            llm.run_release('self')
        releases = [command for command in calls if command[0] == 'ssh']
        self.assertEqual([command[5] for command in releases], ['legion', 'desktop'])
        self.assertTrue(all(command[-1].endswith('llm.py release --for deck') for command in releases))
        self.assertFalse(any(llm.peer_file(peer).exists() for peer in ('legion', 'desktop')))

    def test_a_forced_stop_clears_every_lease(self):
        llm.take_lease('self')
        llm.take_lease('legion')
        with on_host('desktop'), patch.object(llm, 'idle', return_value=True), patch.object(llm, 'stop_server'), \
             patch.object(llm, 'release_peers'):
            llm.run_stop()
        self.assertEqual(llm.leases(), [])

    def test_lease_holders_are_machines(self):
        for command in (('start', 'Qwen3.5-9B,Q4_K_M,128k', '--for', 'phone'), ('release', '--for', 'phone')):
            with self.subTest(command=command[0]), self.assertRaisesRegex(ValueError, 'names a machine'):
                run_cli(*command, host='deck')


class ControllerTests(unittest.TestCase):
    def test_port_busy_sees_a_listener(self):
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            listener.listen()
            self.assertTrue(llm.port_busy(listener.getsockname()[1]))

    def test_installed_symlink_finds_adjacent_manifest_and_module(self):
        with tempfile.TemporaryDirectory() as directory:
            link = Path(directory) / 'llm'
            link.symlink_to(MODULE)
            result = subprocess.run(['python3', str(link), 'profiles', '--json'], capture_output=True, text=True, check=True)
            self.assertTrue(json.loads(result.stdout))

    def test_stop_leaves_an_inactive_server_alone(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(llm, 'ROOT', Path(directory)), \
             patch.object(llm, 'unit_state', return_value={'ActiveState': 'inactive'}), patch.object(llm.subprocess, 'run') as run:
            llm.stop_server()
            run.assert_not_called()

    def test_two_controllers_cannot_hold_the_lock(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(llm, 'ROOT', Path(directory)):
            with llm.control_lock():
                with self.assertRaisesRegex(RuntimeError, 'Another llm operation'):
                    with llm.control_lock():
                        pass
            with llm.control_lock():
                pass

    def test_idle_reads_llama_and_strata_slots(self):
        with patch.object(llm, 'unit_state', return_value={'ActiveState': 'active'}):
            for slots, expected in (([{'is_processing': True}], False), ([{'is_processing': False}], True),
                                    ({'busy': True}, False), ({'busy': False}, True)):
                with self.subTest(slots=slots), patch.object(llm, 'api', return_value=slots):
                    self.assertEqual(llm.idle(), expected)

    def test_installer_places_all_runtime_files(self):
        import build.na_setup_app_wrappers as wrappers
        writes = []
        with patch.object(wrappers, 'build_path', side_effect=lambda x: x), \
             patch.object(wrappers, 'write_file', side_effect=lambda p, t, mode: writes.append((p, t, mode))):
            wrappers.install_llm_wrapper()
        self.assertEqual({p for p, _, _ in writes}, {'/usr/local/lib/x86-64-setup-llm/' + name for name in
                         ('llm.py', 'strata_engine.py', 'basalt_engine.py', 'split_engine.py', 'split_engine.patch',
                          'engine_setup.py', 'profiles.json', 'README.md')})


class PinnedModelTests(unittest.TestCase):
    def test_every_model_file_is_pinned_and_resolved_offline(self):
        for key, spec in llm.MANIFEST['models'].items():
            with self.subTest(model=key):
                self.assertRegex(spec['revision'], r'^[0-9a-f]{40}$')
                self.assertRegex(spec['sha256'], r'^[0-9a-f]{64}$')
                self.assertGreater(spec['bytes'], 0)
        profile = llm.resolve_profile('desktop', 'Qwen4-35B-A3B,UD-Q4_K_XL,128k')
        self.assertIn('/unsloth/Qwen4-35B-A3B-GGUF/resolve/' + profile['revision'] + '/UD-Q4_K_XL/', llm.model_url(profile))

    def test_an_unpinned_model_is_refused(self):
        profile = {k: v for k, v in llm.resolve_profile('deck', 'Qwen3.5-9B,Q4_K_M,128k').items() if k != 'sha256'}
        with self.assertRaisesRegex(RuntimeError, 'not pinned'):
            llm.model_metadata(profile)


class MakeRoomTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.tmp = self.root / 'tmp'
        self.tmp.mkdir()
        self.reclaim = self.root / 'memory.reclaim'
        self.reclaim.write_text('')
        for name, value in (('TMP', self.tmp), ('STALE_TMP_MIB', 1), ('USER_RECLAIM', self.reclaim)):
            patcher = patch.object(llm, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(llm, 'is_tmpfs', return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def file(self, name, mib=2, age=3600):
        path = self.tmp / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, 'wb') as f:
            f.truncate(mib * 2**20)
        os.utime(path, (time.time() - age,) * 2)
        return path

    def test_only_big_old_unused_files_go(self):
        old = self.file('session/scratchpad/build.zip')
        small = self.file('small', mib=0)
        recent = self.file('recent', age=60)
        held = self.file('held')
        link = self.tmp / 'link'
        link.symlink_to(old)
        with open(held, 'rb'):
            deleted = llm.clean_stale_tmp()
        self.assertEqual([path for path, _ in deleted], [str(old)])
        self.assertFalse(old.exists())
        for kept in (small, recent, held):
            self.assertTrue(kept.exists())

    def test_nothing_deleted_when_tmp_is_on_disk(self):
        old = self.file('build.zip')
        with patch.object(llm, 'is_tmpfs', return_value=False):
            self.assertEqual(llm.clean_stale_tmp(), [])
        self.assertTrue(old.exists())

    def test_swaps_out_until_the_ram_wanted_is_available(self):
        available = iter([9000, 15000, 16000, 16000])
        with patch.object(llm, 'available_ram_mib', side_effect=lambda: next(available)), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            llm.make_room(16024)
        self.assertEqual(self.reclaim.read_text(), '24M swappiness=200')  # its last request: 16024 - 16000
        self.assertIn('15.6 GiB (wanted 15.6)', out.getvalue())

    def test_a_reclaim_it_cannot_write_never_blocks_a_start(self):
        self.reclaim.unlink()
        with patch.object(llm, 'available_ram_mib', return_value=9000), \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            llm.make_room(6000)

    def test_only_legion_asks_for_room(self):
        self.assertIs(llm.resolve_profile('legion', 'Qwen4-35B-A3B,NVFP4.basalt,768k')['make_room'], True)
        for host in ('desktop', 'deck', 'macbook'):
            for name in llm.named_presets(host):
                self.assertNotIn('make_room', llm.resolve_profile(host, name))


class LegionPowerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.profile_file = root / 'platform_profile'
        self.profile_file.write_text('balanced\n')
        adapter = root / 'supplies/ADP0'
        adapter.mkdir(parents=True)
        (adapter / 'type').write_text('Mains\n')
        self.online = adapter / 'online'
        self.online.write_text('1\n')
        for name, value in (('PLATFORM_PROFILE', self.profile_file), ('POWER_SUPPLIES', root / 'supplies'),
                            ('LEGION_POWER_STATE', root / 'state.json')):
            patcher = patch.object(llm, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(llm, 'local_host', return_value='legion')
        patcher.start()
        self.addCleanup(patcher.stop)

    def mode(self):
        return self.profile_file.read_text().strip()

    def test_max_power_while_serving_then_the_previous_mode(self):
        self.assertTrue(llm.legion_max_power())
        self.assertEqual(self.mode(), 'max-power')
        llm.restore_legion_power()
        self.assertEqual(self.mode(), 'balanced')
        llm.restore_legion_power()
        self.assertEqual(self.mode(), 'balanced')

    def test_a_mode_changed_meanwhile_is_kept(self):
        llm.legion_max_power()
        self.profile_file.write_text('quiet\n')
        llm.restore_legion_power()
        self.assertEqual(self.mode(), 'quiet')

    def test_left_alone_on_battery_elsewhere_or_already_max(self):
        self.online.write_text('0\n')
        self.assertFalse(llm.legion_max_power())
        self.assertEqual(self.mode(), 'balanced')
        self.online.write_text('1\n')
        with patch.object(llm, 'local_host', return_value='desktop'):
            self.assertFalse(llm.legion_max_power())
        self.profile_file.write_text('max-power\n')
        self.assertFalse(llm.legion_max_power())
        llm.restore_legion_power()
        self.assertEqual(self.mode(), 'max-power')

    def test_a_profile_it_cannot_write_never_blocks_a_start(self):
        self.profile_file.chmod(0o444)
        self.addCleanup(self.profile_file.chmod, 0o644)
        if os.access(self.profile_file, os.W_OK):
            self.skipTest('running as root')
        self.assertFalse(llm.legion_max_power())
        self.assertFalse(llm.LEGION_POWER_STATE.exists())


if __name__ == '__main__':
    unittest.main()
