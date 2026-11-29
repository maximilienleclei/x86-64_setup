"""Capacity checks must include the full Flash-Next prefill workspace."""
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

SOURCE=Path(__file__).resolve().parents[1]/'app/Local AI/llm.py'
spec=importlib.util.spec_from_file_location('llm_warmup_fixture',SOURCE)
llm=importlib.util.module_from_spec(spec);spec.loader.exec_module(llm)


class WarmupTests(unittest.TestCase):
    def test_flash_warmup_processes_a_complete_batch_before_headroom_check(self):
        calls=[]
        def api(path,body=None,timeout=5):
            calls.append((path,body,timeout))
            if path=='/tokenize':return {'tokens':list(range(2048))}
            if path=='/detokenize':
                self.assertEqual(body['tokens'],list(range(512)))
                return {'content':'full batch fixture'}
            return {'choices':[{'message':{'content':'READY'}}]}
        with patch.object(llm,'api',side_effect=api):
            result=llm.agent('warm',{'profile':{'engine':'flash-next'}})
        self.assertEqual([call[0] for call in calls],['/tokenize','/detokenize','/v1/chat/completions'])
        self.assertIn('full batch fixture',calls[-1][1]['messages'][0]['content'])
        self.assertFalse(calls[-1][1]['cache_prompt'])
        self.assertEqual(calls[-1][2],240)
        self.assertEqual(result['choices'][0]['message']['content'],'READY')

    def test_27b_keeps_the_short_warmup(self):
        with patch.object(llm,'api',return_value={'ok':True}) as api:
            llm.agent('warm',{'profile':{'model':'IQ4_XS'}})
        api.assert_called_once()
        self.assertEqual(api.call_args.args[1]['messages'][0]['content'],'Reply with exactly: READY')
        self.assertEqual(api.call_args.kwargs['timeout'],60)
