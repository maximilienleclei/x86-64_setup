import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SOURCE=Path(__file__).resolve().parents[1]/'config/service/local_ai_inference/llm.py'
# Never the real ~/app/local_ai_inference (see test_llm.py)
_HOME=tempfile.TemporaryDirectory()
os.environ['LLM_HOME']=str(Path(_HOME.name)/'home')
os.environ['LLM_ENGINE_HOME']=str(Path(_HOME.name)/'engine')
spec=importlib.util.spec_from_file_location('llm_idle_fixture',SOURCE)
llm=importlib.util.module_from_spec(spec);spec.loader.exec_module(llm)


class RuntimeIdleTests(unittest.TestCase):
    def fixture(self, root, policy='auto', status='active'):
        device=root/'0000:01:00.0';(device/'power').mkdir(parents=True)
        (device/'vendor').write_text('0x10de\n');(device/'class').write_text('0x030200\n')
        (device/'power/control').write_text(policy)
        (device/'power/runtime_status').write_text(status)
        return device/'power'

    def test_existing_suspended_gpu_is_immediate(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);self.fixture(root,status='suspended')
            with patch.object(llm.time,'sleep',side_effect=AssertionError('Already idle')):
                self.assertEqual(llm.wait_nvidia_idle(devices=root)['status'],'suspended')

    def test_waits_for_normal_runtime_pm_without_changing_policy(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);power=self.fixture(root)
            with patch.object(llm.time,'sleep',side_effect=lambda _: (power/'runtime_status').write_text('suspended')):
                self.assertEqual(llm.wait_nvidia_idle(timeout=2,devices=root)['status'],'suspended')
            self.assertEqual((power/'control').read_text(),'auto')

    def test_busy_device_and_explicit_on_policy_are_preserved(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);power=self.fixture(root,policy='on')
            with patch.object(llm.time,'sleep',side_effect=AssertionError('Respect explicit policy')):
                result=llm.wait_nvidia_idle(devices=root)
            self.assertEqual((result['policy'],result['status']),('on','active'))
            (power/'control').write_text('auto')
            result=llm.wait_nvidia_idle(timeout=0,devices=root)
            self.assertEqual(result['status'],'active')
            self.assertEqual((power/'control').read_text(),'auto')

    def test_missing_gpu_is_optional(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(llm.wait_nvidia_idle(devices=Path(folder))['status'],'unavailable')
