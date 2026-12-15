"""DeepSeek-V4.1-Flash split over the desktop and Legion (config/app/LLM Serve/split_engine.py)."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from test.test_llm import llm, on_host

split = llm.split_engine
PIN = llm.MANIFEST['split']
NAME = 'ds4.1_748b-iq1s-128k'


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
    def test_both_quants_are_legions_presets_on_their_own_engine(self):
        for name in (NAME, 'ds4.1_748b-iq1m-128k'):
            profile = llm.resolve_profile('legion', name)
            self.assertEqual((profile['engine'], profile['context']), ('split', 131072))
            self.assertEqual((llm.mtp_label(profile), llm.cache_label(profile)), ('DSpark', 'F16'))
        self.assertEqual(llm.resolve_profile('legion', '4_35b-nvfp4-768k')['engine'], 'basalt')

    def test_each_machine_downloads_what_it_reads_and_has_stubs_of_the_rest(self):
        for model in ('DSV41_IQ1_S', 'DSV41_IQ1_M'):
            spec = llm.MANIFEST['models'][model]
            for role in ('head', 'worker'):
                parts = split.files(spec, role)
                names = [part['file'] for part in parts] + [stub['file'] for stub in spec['stubs'][role]]
                self.assertEqual(sorted(name[-19:-14] for name in names if 'of-00005' in name), [f'0000{i}' for i in range(1, 6)])
                self.assertEqual(any(name.startswith('dspark') for name in names), role == 'head')
                for part in parts:
                    self.assertRegex(part['sha256'], r'^[0-9a-f]{64}$')
                    llm.model_metadata(part)
            drafter = next(part for part in split.files(spec, 'head') if part['file'].startswith('dspark'))
            self.assertTrue(llm.model_url(drafter).endswith(f'/resolve/{spec["revision"]}/{drafter["file"]}'))  # at the repository's root

    def test_the_patch_belongs_to_the_pinned_commit(self):
        self.assertRegex(PIN['commit'], r'^[0-9a-f]{40}$')
        self.assertIn('src/llama-stage.cpp', split.PATCH.read_text())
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
        self.disk = {'folder': str(self.root / 'ssd/llm'), 'speeds': [4, 6], 'keep_free_gib': 0}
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
    def test_the_experts_take_what_the_rest_leaves(self):
        need = self.profile['split']['worker']
        vram, ram = split.sizes(self.profile, 'worker', 15300, 27900)
        self.assertEqual(vram, 15300 - need['vram_mib'] - need['reserve_vram_mib'])
        self.assertEqual(ram, 27900 - need['ram_mib'] - need['reserve_ram_mib'])
        self.assertEqual(split.sizes(self.profile, 'worker', 15300, 60000)[1], need['most_ram_mib'])
        with self.assertRaisesRegex(RuntimeError, 'Close applications'):
            split.sizes(self.profile, 'head', 9000, 28000)

    def test_the_halves_meet_at_the_split_layer_through_their_sockets(self):
        with patch.object(split, 'mirror_of', return_value='/ssd'):
            worker = split.environment(self.root, PIN, self.profile, 'worker', 15300, 27900, PIN['second_ssd'])
        head = split.environment(self.root, PIN, self.profile, 'head', 11530, 28300)
        self.assertEqual((worker['LLAMA_STAGE'], head['LLAMA_STAGE']), ('0:20', '20:40'))
        self.assertEqual(worker['LLAMA_STAGE_BIND'], f'unix:{self.root}/run/stage.sock')
        self.assertEqual(head['LLAMA_STAGE_PEER'], worker['LLAMA_STAGE_BIND'])
        self.assertEqual((worker['LLAMA_MOE_MIRROR'], worker['LLAMA_MOE_DISK_SPEEDS']), ('/ssd', '4.4,6.1'))
        self.assertNotIn('LLAMA_MOE_MIRROR', head)
        listen, _ = split.link(self.root, PIN, 'worker')
        self.assertIn('bind=10.42.0.1,range=10.42.0.2/32', listen)  # the cable, and only Legion

    def test_the_server_command(self):
        command = llm.server_command(self.profile)
        self.assertEqual(command[0], str(split.install(self.root, PIN) / 'bin/llama-server'))
        self.assertEqual(command[command.index('--ctx-size') + 1], '131072')
        self.assertEqual(command[command.index('--host') + 1], '127.0.0.1')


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
            return {'/health': {'status': 'ok'}, '/props': {'default_generation_settings': {'n_ctx': 131072}}}.get(path, {})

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
        self.assertEqual(json.loads((self.root / 'active.json').read_text())['model'], 'DSV41_IQ1_S')

    def test_a_desktop_that_cannot_stops_the_start(self):
        calls, error = self.start(worker_result=1)
        self.assertIn('desktop could not prepare', error)
        self.assertNotIn('head starts', calls)

    def test_a_start_that_fails_stops_the_desktops_half(self):
        calls, error = self.start(vram=100)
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
