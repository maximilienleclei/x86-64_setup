import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch, MagicMock

spec=importlib.util.spec_from_file_location('mtp_sweep',Path(__file__).parents[1]/'app/llm/mtp_sweep.py')
sweep=importlib.util.module_from_spec(spec)
spec.loader.exec_module(sweep)


class ToolRoundTripTests(unittest.TestCase):
    def test_native_legion_telemetry_does_not_ssh_to_itself(self):
        process=MagicMock();process.stdout=[]
        with patch.object(sweep.llm,'local_host',return_value='legion'), \
             patch.object(sweep.subprocess,'Popen',return_value=process) as start, \
             patch.object(sweep.llm,'Host') as host:
            with sweep.Telemetry('legion'):
                pass
        self.assertEqual(start.call_args.args[0][0],'nvidia-smi')
        host.assert_not_called()

    def test_occupied_cases_keep_one_schema_to_preserve_the_large_prefix(self):
        requests=[]
        histories=[]
        def request(messages,limit=400,tools=None,cached=False,force_tool=False):
            requests.append((tools,cached))
            if histories:
                self.assertEqual(messages[:len(histories[-1])],histories[-1])
            content='READY' if messages[-1]['content'].endswith('Reply with exactly READY.') else 'src/settings.py:42'
            message={'role':'assistant','content':content}
            if force_tool:message['tool_calls']=[{'id':'call-1','type':'function','function':{'name':'read_file','arguments':'{"path":"src/settings.py"}'}}]
            histories.append(messages+[message])
            return {'message':message,'usage':{'prompt_tokens':100},'timings':{'cache_n':10000}}
        telemetry=MagicMock();telemetry.__enter__.return_value.rows=[]
        with patch.object(sweep,'request',side_effect=request), patch.object(sweep,'sandbox',return_value={'ok':True}), \
             patch.object(sweep,'Telemetry',return_value=telemetry), \
             patch.object(sweep,'api',side_effect=[{'tokens':list(range(8192))},{'content':'repository context'}]):
            rows,_=sweep.suite('legtop',occupied=8192,repetitions=2)
        self.assertTrue(all(tools==[sweep.TOOL] for tools,_ in requests))
        self.assertTrue(all(r['validation']['ok'] for r in rows))
        self.assertTrue(all(r.get('occupied_prefix_hit') for r in rows if r['name']!='occupied_prefill'))

    def test_occupied_cache_miss_stops_before_further_tasks(self):
        telemetry=MagicMock();telemetry.__enter__.return_value.rows=[]
        response={'message':{'role':'assistant','content':'READY'},'timings':{'cache_n':0}}
        with patch.object(sweep,'request',return_value=response) as request, \
             patch.object(sweep,'Telemetry',return_value=telemetry), \
             patch.object(sweep,'api',side_effect=[{'tokens':[1]},{'content':'repository context'}]):
            with self.assertRaisesRegex(RuntimeError,'Occupied-context cache miss'):
                sweep.suite('legtop',occupied=8192)
        self.assertEqual(request.call_count,2)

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
