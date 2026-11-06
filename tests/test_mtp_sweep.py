import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch, MagicMock

spec=importlib.util.spec_from_file_location('mtp_sweep',Path(__file__).parents[1]/'app/llm/mtp_sweep.py')
sweep=importlib.util.module_from_spec(spec)
spec.loader.exec_module(sweep)


class ToolRoundTripTests(unittest.TestCase):
    def test_followup_keeps_schema_and_requires_actual_prefix_reuse(self):
        for cache_n, expected in ((200,True),(0,False)):
            requests=[]
            def request(messages,limit=400,tools=None,cached=False,force_tool=False):
                requests.append((messages,tools,cached,force_tool))
                message={'role':'assistant','content':'src/settings.py:42'}
                if force_tool:
                    message['tool_calls']=[{'id':'call-1','type':'function',
                        'function':{'name':'read_file','arguments':'{"path":"src/settings.py"}'}}]
                return {'message':message,'usage':{'prompt_tokens':100},'timings':{'cache_n':cache_n}}
            telemetry=MagicMock();telemetry.__enter__.return_value.rows=[]
            with self.subTest(cache_n=cache_n), patch.object(sweep,'request',side_effect=request), \
                 patch.object(sweep,'sandbox',return_value={'ok':True}), \
                 patch.object(sweep,'Telemetry',return_value=telemetry):
                rows,_=sweep.suite('legtop')
            followups=[r for r in rows if r['name']=='tool_followup']
            self.assertEqual(len(followups),2)
            self.assertTrue(all(r['validation']['ok']==expected for r in followups))
            for messages,tools,cached,forced in requests:
                if messages[-1]['content']=='Reply with exactly src/settings.py:42.':
                    self.assertEqual(tools,[sweep.TOOL])
                    self.assertTrue(cached)
                    self.assertFalse(forced)


if __name__=='__main__':unittest.main()
