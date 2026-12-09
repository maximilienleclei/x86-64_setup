import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import tempfile
import unittest

spec=importlib.util.spec_from_file_location('engine_setup',Path(__file__).parents[1]/'config/service/local_ai_inference/engine_setup.py')
engine=importlib.util.module_from_spec(spec);spec.loader.exec_module(engine)

class EnginePinTests(unittest.TestCase):
    def test_version_check_rejects_other_or_unparseable_build(self):
        with tempfile.TemporaryDirectory() as d:
            binary=Path(d)/'llama-server';binary.touch()
            for commit,expected in [(engine.pinned_revision()[:7],True),('9575389',False),('unknown',False)]:
                with self.subTest(commit=commit), patch.object(engine.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout='',stderr=f'version: 0.4.1-dev (commit {commit})')):
                    self.assertEqual(engine.matches_revision(binary,engine.pinned_revision()),expected)

    def test_the_llama_cpp_hosts_build_the_pinned_revision(self):
        import json
        manifest=json.loads((Path(engine.__file__).with_name('profiles.json')).read_text())
        # llama.cpp runs on the Deck and the MacBook only, both at v1.1.0 (074f1f3).
        for host in ('deck','macbook'):
            self.assertEqual(engine.pinned_revision(host),manifest['llama_revision'])
        self.assertTrue(manifest['llama_revision'].startswith('074f1f3'))
        binary_output='version: 1 (074f1f3)'
        with tempfile.TemporaryDirectory() as d:
            binary=Path(d)/'llama-server';binary.touch()
            with patch.object(engine.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout=binary_output,stderr='')):
                self.assertTrue(engine.matches_revision(binary,engine.pinned_revision('deck')))

    def test_matching_existing_build_does_not_fetch(self):
        with tempfile.TemporaryDirectory() as d:
            binary=Path(d)/'build-vulkan/bin/llama-server';binary.parent.mkdir(parents=True);binary.touch()
            with patch.object(engine,'matches_revision',return_value=True), patch.object(engine.subprocess,'run') as run:
                engine.ensure_engine(d,'vulkan')
                run.assert_not_called()

    def build(self,root,version_matches,backend='vulkan'):
        calls=[]
        def run(args,**kwargs):
            calls.append(args)
            if args[:2]==['cmake','--build']:
                binary=Path(args[2])/'bin/llama-server';binary.parent.mkdir(parents=True);binary.touch()
            return SimpleNamespace(returncode=0)
        def output(args,**kwargs):
            return '' if 'status' in args else engine.pinned_revision()+'\n'
        with patch.object(engine.shutil,'which',return_value='/usr/bin/tool'), patch.object(engine.subprocess,'run',side_effect=run), patch.object(engine.subprocess,'check_output',side_effect=output), patch.object(engine,'matches_revision',return_value=version_matches):
            engine.ensure_engine(root,backend,update=True)
        return calls

    def test_fresh_build_fetches_exact_pin_and_promotes_verified_binary(self):
        with tempfile.TemporaryDirectory() as d:
            calls=self.build(Path(d),True)
            fetch=next(c for c in calls if 'fetch' in c)
            self.assertEqual(fetch[-1],engine.pinned_revision())
            self.assertTrue((Path(d)/'build-vulkan').is_symlink())

    def test_cpu_build_enables_no_gpu_backend(self):
        with tempfile.TemporaryDirectory() as d:
            configure=next(c for c in self.build(Path(d),True,'cpu') if c[:2]==['cmake','-S'])
            self.assertFalse([o for o in configure if 'VULKAN' in o or 'CUDA' in o])
            self.assertTrue((Path(d)/'build-cpu').is_symlink())

    def test_build_progress_reports_steps_once_per_percent(self):
        import threading
        with tempfile.TemporaryDirectory() as d:
            log=Path(d)/'build.log'
            log.write_text('-- configuring\n'+''.join(f'[{i}/200] Building x{i}.o\n' for i in range(1,201)))
            seen=[];done=threading.Event();done.set()
            engine.follow_steps(log,seen.append,done)
            self.assertEqual(seen[0],'Building the llama.cpp engine: step 1 of 200 (0 %)')
            self.assertEqual(seen[-1],'Building the llama.cpp engine: step 200 of 200 (100 %)')
            self.assertEqual(len(seen),101)

    def test_failed_build_reports_the_end_of_its_log(self):
        with tempfile.TemporaryDirectory() as d:
            log=Path(d)/'build.log';log.write_text('')
            def fail(args,stdout=None,**kwargs):
                stdout.write('error: shader compiler crashed\n');stdout.flush()
                raise engine.subprocess.CalledProcessError(1,args)
            with patch.object(engine.subprocess,'run',side_effect=fail), self.assertRaisesRegex(RuntimeError,'shader compiler crashed'):
                engine.logged(['ninja'],log,lambda message:None)

    def test_failed_version_check_preserves_previous_build(self):
        with tempfile.TemporaryDirectory() as d:
            old=Path(d)/'build-vulkan';old.mkdir();(old/'keep').touch()
            with self.assertRaisesRegex(RuntimeError,'previous build retained'):
                self.build(Path(d),False)
            self.assertTrue((old/'keep').exists())
