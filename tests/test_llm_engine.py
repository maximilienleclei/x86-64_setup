import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import tempfile
import unittest

spec=importlib.util.spec_from_file_location('engine_setup',Path(__file__).parents[1]/'app/Local AI/engine_setup.py')
engine=importlib.util.module_from_spec(spec);spec.loader.exec_module(engine)

class EnginePinTests(unittest.TestCase):
    def test_version_check_rejects_other_or_unparseable_build(self):
        with tempfile.TemporaryDirectory() as d:
            binary=Path(d)/'llama-server';binary.touch()
            for commit,expected in [('4ceb171',True),('9575389',False),('unknown',False)]:
                with self.subTest(commit=commit), patch.object(engine.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout='',stderr=f'version: 0.4.1-dev (commit {commit})')):
                    self.assertEqual(engine.matches_revision(binary,engine.pinned_revision()),expected)

    def test_matching_existing_build_does_not_fetch(self):
        with tempfile.TemporaryDirectory() as d:
            binary=Path(d)/'build-vulkan/bin/llama-server';binary.parent.mkdir(parents=True);binary.touch()
            with patch.object(engine,'matches_revision',return_value=True), patch.object(engine.subprocess,'run') as run:
                engine.ensure_engine(d,'vulkan')
                run.assert_not_called()

    def build(self,root,version_matches):
        calls=[]
        def run(args,**kwargs):
            calls.append(args)
            if args[:2]==['cmake','--build']:
                binary=Path(args[2])/'bin/llama-server';binary.parent.mkdir(parents=True);binary.touch()
            return SimpleNamespace(returncode=0)
        def output(args,**kwargs):
            return '' if 'status' in args else engine.pinned_revision()+'\n'
        with patch.object(engine.shutil,'which',return_value='/usr/bin/tool'), patch.object(engine.subprocess,'run',side_effect=run), patch.object(engine.subprocess,'check_output',side_effect=output), patch.object(engine,'matches_revision',return_value=version_matches):
            engine.ensure_engine(root,'vulkan',update=True)
        return calls

    def test_fresh_build_fetches_exact_pin_and_promotes_verified_binary(self):
        with tempfile.TemporaryDirectory() as d:
            calls=self.build(Path(d),True)
            fetch=next(c for c in calls if 'fetch' in c)
            self.assertEqual(fetch[-1],engine.pinned_revision())
            self.assertTrue((Path(d)/'build-vulkan').is_symlink())

    def test_failed_version_check_preserves_previous_build(self):
        with tempfile.TemporaryDirectory() as d:
            old=Path(d)/'build-vulkan';old.mkdir();(old/'keep').touch()
            with self.assertRaisesRegex(RuntimeError,'previous build retained'):
                self.build(Path(d),False)
            self.assertTrue((old/'keep').exists())
