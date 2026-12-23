"""DeepSeek-V4.1-Flash split over the desktop and Legion (config/app/LLM Serve/split_engine.py)."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from test.test_llm import llm, on_host

split = llm.split_engine
PIN = llm.MANIFEST['split']
NAME = 'DeepSeek-V4.1-Flash-1214,UD-Q2_K_XL,1024k'
MODELS = ('DSV41_Q2_K_XL', 'DSV41_IQ2_XXS')


class SplitCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        p = patch.object(llm, 'ROOT', self.root)
        p.start()
        self.addCleanup(p.stop)
        self.profile = llm.resolve_profile('legion', NAME)


class ManifestTests(SplitCase):
    def test_the_split_model_is_legions_preset_on_its_own_engine(self):
        self.assertEqual((self.profile['engine'], self.profile['context']), ('split', 1 << 20))
        self.assertEqual((llm.mtp_label(self.profile), llm.cache_label(self.profile)), ('DSpark', 'FP4'))
        self.assertEqual(llm.resolve_profile('legion', 'Qwen4-35B-A3B,NVFP4.basalt,768k')['engine'], 'basalt')

    def test_both_machines_have_every_layer_and_only_the_worker_the_ngram_table(self):
        for spec, role in ((llm.MANIFEST['models'][name], role) for name in MODELS for role in ('head', 'worker')):
            parts = split.files(spec, role)
            names = [part['file'] for part in parts]
            self.assertTrue(set(split.shards(spec)) <= set(names))
            self.assertEqual(spec['engram'] in names, role == 'worker')
            self.assertEqual(spec['draft']['file'] in names, role == 'head')
            for part in parts:
                self.assertRegex(part['sha256'], r'^[0-9a-f]{64}$')
                llm.model_metadata(part)
            self.assertEqual([stub['file'] for stub in spec['stubs']['head']], [spec['engram']])

    def test_one_quant_has_the_second_ssds_room(self):
        self.assertEqual([name for name in MODELS if llm.MANIFEST['models'][name].get('mirror')], ['DSV41_Q2_K_XL'])
        for part in self.profile['mirror']:
            self.assertIn(part['file'], split.shards(self.profile))

    def test_the_patch_belongs_to_the_pinned_commit(self):
        self.assertRegex(PIN['commit'], r'^[0-9a-f]{40}$')
        self.assertIn('src/dsv41/ds4_tiers.hpp', split.PATCH.read_text())
        self.assertEqual(split.build_id(PIN), f'{PIN["commit"][:12]}-{hashlib.sha256(split.PATCH.read_bytes()).hexdigest()[:12]}')


class StubTests(SplitCase):
    def test_a_stub_is_the_shards_header_and_a_hole_of_its_size(self):
        header = b'GGUF' + bytes(1020)
        stub = {'file': 'x-00005-of-00005.gguf', 'bytes': 50 << 20, 'header_bytes': 1024, 'header_sha256': hashlib.sha256(header).hexdigest()}
        spec = {**self.profile, 'stubs': {'head': [stub]}}
        split.models(self.root).mkdir(parents=True)
        with patch.object(split.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, header)) as run:
            split.write_stubs(self.root, spec, 'head', llm.model_url)
            split.write_stubs(self.root, spec, 'head', llm.model_url)
        run.assert_called_once()
        path = split.models(self.root) / stub['file']
        self.assertEqual(path.stat().st_size, 50 << 20)
        self.assertLess(path.stat().st_blocks * 512, 1 << 20)
        with patch.object(split.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, b'other')), \
             self.assertRaisesRegex(RuntimeError, 'Checksum'):
            split.write_stubs(self.root, {**spec, 'stubs': {'head': [{**stub, 'file': 'y.gguf'}]}}, 'head', llm.model_url)


class MirrorTests(SplitCase):
    """A wrong copy would give wrong experts silently: it counts only once it is read back."""
    def setUp(self):
        super().setUp()
        split.models(self.root).mkdir(parents=True)
        self.source = split.models(self.root) / 'shard.gguf'
        self.source.write_bytes(os.urandom(300000))
        self.spec = {'mirror': [{'file': 'shard.gguf', 'copied': 200000}]}
        self.disk = {'folder': str(self.root / 'ssd/llm'), 'speed': 1, 'keep_free_gib': 0}
        (self.root / 'ssd').mkdir()
        self.said = []
        for target, name, value in ((split.Path, 'is_mount', lambda path: True), (split.subprocess, 'run', lambda *a, **k: None)):
            p = patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def prepare(self):
        split.prepare_mirror(self.root, self.spec, self.disk, self.said.append)
        return split.mirror_of(self.root, self.spec, self.disk)

    def test_the_copy_has_the_layers_read_and_the_files_size(self):
        self.assertIsNone(split.mirror_of(self.root, self.spec, self.disk))
        self.assertEqual(self.prepare(), self.disk['folder'])
        copy = (Path(self.disk['folder']) / 'shard.gguf').read_bytes()
        self.assertEqual((copy[:200000], len(copy)), (self.source.read_bytes()[:200000], 300000))

    def test_a_copy_that_differs_is_deleted_and_not_used(self):
        with patch.object(split, 'hash_range', side_effect=lambda path, size: str(path)):
            self.assertIsNone(self.prepare())
        self.assertFalse((Path(self.disk['folder']) / 'shard.gguf').exists())

    def test_a_copy_or_a_source_changed_since_is_not_used(self):
        self.prepare()
        (Path(self.disk['folder']) / 'shard.gguf').write_bytes(bytes(300000))
        self.assertIsNone(split.mirror_of(self.root, self.spec, self.disk))
        self.assertEqual(self.prepare(), self.disk['folder'])
        self.source.write_bytes(os.urandom(300000))
        self.assertIsNone(split.mirror_of(self.root, self.spec, self.disk))

    def test_the_second_ssd_keeps_its_free_space(self):
        self.disk['keep_free_gib'] = 10**6
        self.assertIsNone(self.prepare())
        self.assertIn('free', self.said[-1])
        self.assertFalse((Path(self.disk['folder']) / 'shard.gguf').exists())

    def test_no_second_ssd_no_copy(self):
        with patch.object(split.Path, 'is_mount', lambda path: False):
            self.assertIsNone(self.prepare())
        self.assertIsNone(split.mirror_of(self.root, {}, self.disk))


class CommandTests(SplitCase):
    def test_too_little_memory_is_said_before_the_start(self):
        split.check_memory(self.profile, 'worker', 15300, 27900)
        with self.assertRaisesRegex(RuntimeError, 'Close applications'):
            split.check_memory(self.profile, 'head', 4000, 28000)

    def test_the_halves_meet_at_the_split_layer_over_the_cable(self):
        worker, head = (split.engine_arguments(self.root, PIN, self.profile, role) for role in ('worker', 'head'))
        self.assertEqual([args[args.index('--layers') + 1] for args in (worker, head)], ['0-19', '20-39'])
        for flag in ('--max-context', '--split'):  # must agree
            self.assertEqual(worker[worker.index(flag) + 1], head[head.index(flag) + 1])
        chunks = [int(args[args.index('--prefill-chunk') + 1]) for args in (worker, head)]
        self.assertEqual(chunks[0] % chunks[1], 0)  # the worker reads a number of the head's chunks at once
        self.assertEqual(worker[worker.index('--split-peer') + 1], '10.42.0.2')  # only Legion is let in
        self.assertEqual(split.link(PIN, 'worker')['host'], '10.42.0.1')
        with patch.object(split, 'mirror_of', return_value='/ssd'):
            disk = {'folder': '/ssd', 'speed': 1.04, 'keep_free_gib': 40}  # A second SSD (the desktop has none now)
            self.assertEqual(split.engine_environment(self.root, PIN, self.profile, 'worker', disk)['DS4_MIRROR'], '/ssd')

    def test_each_quant_has_its_own_look_ahead(self):
        self.assertNotIn('DS4_AHEAD_FIT', split.engine_environment(self.root, PIN, self.profile, 'head'))
        for name in MODELS:
            path = split.lookahead(self.root, PIN, {'model': name}, 'head')
            path.parent.mkdir(parents=True)
            path.write_bytes(b'')
        path = split.engine_environment(self.root, PIN, self.profile, 'head')['DS4_AHEAD_FIT']
        self.assertEqual(Path(path).relative_to(split.home(self.root)), Path('lookahead/DSV41_Q2_K_XL/ahead.20'))

    def test_the_connections_are_the_fixed_descriptors_and_close(self):
        # In a process of its own: here the numbers may belong to another test's files
        code = """if True:
            import os, socket, sys
            sys.path.insert(0, sys.argv[1])
            import split_engine as split
            where = {'role': 'worker', 'host': '127.0.0.1', 'ports': [0, 0, 0]}  # any free ones
            with split.connections(where) as fds:
                assert fds == split.FDS
                address = socket.socket(fileno=os.dup(fds[2])).getsockname()
                socket.create_connection(address).close()
            for fd in split.FDS:
                try:
                    os.fstat(fd)
                except OSError:
                    continue
                raise AssertionError(f'{fd} is still open')
            with split.connections(None) as fds:
                assert fds == ()
            """
        done = subprocess.run([sys.executable, '-c', code, str(Path(split.__file__).parent)], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_the_server_command(self):
        command = llm.server_command(self.profile)
        self.assertEqual(command[0], str(split.install(self.root, PIN) / 'venv/bin/python'))
        self.assertEqual(command[command.index('--host') + 1], '127.0.0.1')
        config = json.loads(Path(command[command.index('--config') + 1]).read_text())
        self.assertEqual(config['args'][config['args'].index('--max-context') + 1], str(1 << 20))


class ClockTests(SplitCase):
    def test_clocks_are_put_back(self):
        files = [self.root / 'epp', self.root / 'gpu']
        for path in files:
            path.write_text('auto\n')
        state, nvidia = self.root / 'clocks.json', []

        def sudo(command, input=None):
            if command[0] == 'tee':
                Path(command[1]).write_bytes(input)
            else:
                nvidia.append(command[1:])
        with patch.object(split, 'clock_files', return_value=[(path, 'high') for path in files]), patch.object(split, 'sudo', side_effect=sudo):
            split.raise_clocks(self.root, 'head', state)
            self.assertEqual([path.read_text() for path in files], ['high', 'high'])
            split.raise_clocks(self.root, 'head', state)  # a restart does not take the raised clocks for the usual ones
            split.lower_clocks(state)
            self.assertEqual([path.read_text() for path in files], ['auto', 'auto'])
            split.lower_clocks(state)
        self.assertEqual(nvidia[-3:], [['-rgc'], ['-rmc'], ['-pm', '0']])
        self.assertFalse(state.exists())

    def test_clocks_it_cannot_set_never_block_a_start(self):
        with patch.object(split, 'clock_files', return_value=[(self.root / 'missing', 'x')]), contextlib.redirect_stdout(io.StringIO()) as out:
            split.raise_clocks(self.root, 'worker', self.root / 'clocks.json')
        self.assertIn('slower', out.getvalue())


class ControllerTests(SplitCase):
    def start(self, worker_result=0, vram=400):
        calls = []

        def api(path, body=None, timeout=5):
            return {'/health': {'status': 'ok'}, '/props': {'default_generation_settings': {'n_ctx': 1 << 20}}}.get(path, {})

        def run(command, **options):
            calls.append(command[-1])
            return subprocess.CompletedProcess(command, worker_result)
        with contextlib.ExitStack() as stack, contextlib.redirect_stdout(io.StringIO()):
            for name in ('prepare_model', 'prepare_engine', 'check_cuda_device', 'wait_nvidia_idle', 'start_unit', 'stop_server', 'port_busy'):
                mock = stack.enter_context(patch.object(llm, name))
                mock.return_value = {'status': 'suspended', 'waited_s': 0} if name == 'wait_nvidia_idle' else False
                if name == 'start_unit':
                    mock.side_effect = lambda profile: calls.append('head starts')
            for name, value in (('idle', True), ('gpu_memory', {'free_mib': vram, 'used_mib': 11000}), ('available_ram_mib', 3000),
                                ('unit_state', {'ActiveState': 'active'})):
                stack.enter_context(patch.object(llm, name, return_value=value))
            stack.enter_context(patch.object(split, 'ready', return_value=True))
            stack.enter_context(patch.object(llm, 'api', side_effect=api))
            stack.enter_context(patch.object(llm.subprocess, 'run', side_effect=run))
            stack.enter_context(on_host('legion'))
            try:
                llm.run_start(self.profile)
            except RuntimeError as error:
                return calls, str(error)
        return calls, None

    def test_the_desktops_half_is_prepared_started_then_checked(self):
        calls, error = self.start()
        self.assertIsNone(error)
        steps = [call if call == 'head starts' else call.split('worker ')[1].split()[0] for call in calls]
        self.assertEqual(steps, ['prepare', 'start', 'head starts', 'check'])
        self.assertIn(f'--build {split.build_id(PIN)}', calls[0])
        self.assertEqual(json.loads((self.root / 'active.json').read_text())['model'], 'DSV41_Q2_K_XL')

    def test_a_desktop_that_cannot_stops_the_start(self):
        calls, error = self.start(worker_result=1)
        self.assertIn('desktop could not prepare', error)
        self.assertNotIn('head starts', calls)

    def test_a_start_that_fails_stops_the_desktops_half(self):
        calls, error = self.start(vram=50)
        self.assertIn('VRAM', error)
        self.assertIn('worker stop', calls[-1])
        self.assertFalse((self.root / 'active.json').exists())

    def test_machines_with_different_engines_are_told_so(self):
        with on_host('desktop'), self.assertRaisesRegex(RuntimeError, 'different versions'):
            llm.run_worker('start', NAME, 'other-build')
        with on_host('legion'), self.assertRaisesRegex(RuntimeError, 'runs on desktop'):
            llm.run_worker('stop')

    def test_the_desktops_own_model_waits_for_its_half_to_be_given_back(self):
        states = iter(['active', 'inactive', 'active', 'active'])
        with on_host('desktop'), patch.object(llm, 'unit_state', side_effect=lambda unit: {'ActiveState': next(states)}), \
             patch.object(llm, 'stop_tunnel') as tunnel, patch.object(llm.subprocess, 'run') as run, contextlib.redirect_stdout(io.StringIO()):
            llm.free_worker()
            tunnel.assert_called_once_with('legion')
            self.assertIn('release --for desktop', run.call_args.args[0][-1])
            with self.assertRaisesRegex(RuntimeError, 'half of Legion'):
                llm.free_worker()
        with on_host('legion'), patch.object(llm, 'unit_state', side_effect=AssertionError):
            llm.free_worker()


if __name__ == '__main__':
    unittest.main()
