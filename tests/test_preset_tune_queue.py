import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
import subprocess
from unittest.mock import MagicMock, patch


source = Path(__file__).parents[1] / 'app/llm/preset_tune_queue.py'
spec = importlib.util.spec_from_file_location('preset_queue', source)
queue = importlib.util.module_from_spec(spec)
spec.loader.exec_module(queue)


class QueueFailureTests(unittest.TestCase):
    def test_quant_trials_change_only_standalone_flash_target(self):
        job=dict(label='quant',mode='desktop',model='flash-q2',context=51200,
                 phase='allocation',target_quant='IQ2_XS',cuda_graphs=False)
        telemetry=MagicMock();telemetry.__enter__.return_value.rows=[]
        host=MagicMock();host.call.return_value='fixture log'
        with tempfile.TemporaryDirectory() as folder,patch.object(queue,'ROOT',Path(folder)), \
             patch.object(queue.llm,'agent',return_value={}),patch.object(queue.llm,'Host',return_value=host), \
             patch.object(queue.sweep,'Telemetry',return_value=telemetry), \
             patch.object(queue.llm,'run_start',side_effect=RuntimeError('fixture stop')) as start:
            report=queue.experiment(job)
            self.assertEqual(start.call_args.args[0]['model'],'IQ2_XS')
            self.assertIs(start.call_args.args[0]['cuda_graphs'],False)
            self.assertEqual(report['profile']['choice'],'FLASH_NEXT')
        for mode,model in [('desktop','27b-iq4'),('legtop','flash-iq4')]:
            with self.subTest(mode=mode),self.assertRaisesRegex(ValueError,'standalone Flash-Next'):
                queue.experiment({**job,'mode':mode,'model':model,'context':65536 if mode=='legtop' else 57344})

    def test_fast_workload_is_rejected_if_it_consumes_app_headroom(self):
        for free,expected in ((900,False),(1400,True)):
            with self.subTest(free=free),tempfile.TemporaryDirectory() as folder:
                root=Path(folder);(root/'server.log').write_text('')
                host=MagicMock()
                host.call.side_effect=lambda action,data=None: ({'available_mib':4096} if action=='ram'
                    else {'memory':{'desktop':{'free_mib':free}}})
                rows=[{'name':name,'validation':{'ok':True},'finish_reason':'stop','elapsed_s':1,
                       'timings':{'predicted_per_second':20}} for name in ('code','edit','shell','tool','tool_followup')]
                telemetry=MagicMock();telemetry.__enter__.return_value.rows=[]
                with (patch.object(queue,'ROOT',root),patch.object(queue.llm,'ROOT',root),
                      patch.object(queue.llm,'agent',return_value={}),patch.object(queue.llm,'Host',return_value=host),
                      patch.object(queue.llm,'run_start'),patch.object(queue.sweep,'Telemetry',return_value=telemetry),
                      patch.object(queue.sweep,'suite',return_value=(rows,[]))):
                    report=queue.experiment({'label':'headroom','mode':'desktop','model':'flash-q2',
                                             'context':51200,'phase':'screen'})
                self.assertEqual(report['headroom_passed'],expected)
                self.assertEqual(report['speed_floor_passed'],expected)

    def test_dense_placement_search_keeps_only_required_cpu_layers(self):
        for mode,expected in [('desktop',list(range(58,64))),
                              ('legtop',list(range(5))+list(range(61,64)))]:
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as folder:
                job={'label':'dense','mode':mode,'model':'27b-iq4' if mode=='desktop' else '27b-q6',
                     'context':57344 if mode=='desktop' else 94208,'phase':'screen','auto_cpu_ffn':True}
                def experiment(child):
                    layers=child['cpu_ffn_layers']
                    free={'desktop':500+128*len(layers)} if mode=='desktop' else {
                        'legion':700+100*sum(n<32 for n in layers),
                        'desktop':900+100*sum(n>=32 for n in layers)}
                    return {'job':child,'profile':{'cpu_ffn_layers':layers},'memory_after':{
                        host:{'memory':{host:{'free_mib':value}}} for host,value in free.items()}}
                with patch.object(queue,'ROOT',Path(folder)),patch.object(queue,'experiment',side_effect=experiment):
                    report=queue.auto_ffn_experiment(job)
                self.assertEqual(report['profile']['cpu_ffn_layers'],expected)
                self.assertEqual(report['job'],job)

    def test_dense_placement_search_stops_on_hardware_fault(self):
        job={'label':'fault','mode':'desktop','model':'27b-iq4','context':57344,'phase':'screen'}
        with tempfile.TemporaryDirectory() as folder,patch.object(queue,'ROOT',Path(folder)), \
             patch.object(queue,'experiment',return_value={'error':'CUDA device lost','gpu_unavailable':True}) as run:
            report=queue.auto_ffn_experiment(job)
        self.assertTrue(report['gpu_unavailable'])
        self.assertEqual(run.call_count,1)

    def test_native_legion_job_runs_remote_and_preserves_its_report(self):
        job={'label':'native','mode':'legion','native_client':True}
        report={'job':job,'coding_tps':[14,16],'speed_floor_passed':True}
        host=MagicMock();host.script=Path('/remote/launchers/version/llm.py');host.ssh=['ssh','legion']
        with tempfile.TemporaryDirectory() as folder, \
             patch.object(queue,'ROOT',Path(folder)), \
             patch.object(queue.llm,'local_host',return_value='desktop'), \
             patch.object(queue.llm,'run_stop') as stop, \
             patch.object(queue.llm,'Host',return_value=host), \
             patch.object(queue.subprocess,'run',return_value=subprocess.CompletedProcess(
                 [],0,'diagnostic output\n_NATIVE_REPORT_'+json.dumps(report),'')) as run:
            self.assertEqual(queue.experiment(job),report)
            stop.assert_called_once()
            payload=json.loads(run.call_args.kwargs['input'])
            self.assertEqual(payload['job'],job)
            self.assertNotIn('-L',run.call_args.args[0])
            self.assertEqual(json.loads((Path(folder)/'results/native.json').read_text()),report)

    def test_gpu_fault_preserves_logs_and_is_distinguished_from_capacity_failure(self):
        job = dict(label='fault', mode='legtop', model='flash-iq4', context=65536, phase='screen')
        for cuda_ok in (False, True):
            with self.subTest(cuda_ok=cuda_ok), tempfile.TemporaryDirectory() as folder:
                host = MagicMock()
                def call(action, data=None):
                    if action == 'cuda_check' and not cuda_ok:
                        raise RuntimeError('CUDA unavailable')
                    return 'saved worker log'
                host.call.side_effect = call
                telemetry = MagicMock()
                telemetry.__enter__.return_value.rows = []
                with (patch.object(queue, 'ROOT', Path(folder)),
                      patch.object(queue.llm, 'agent', return_value={}),
                      patch.object(queue.llm, 'Host', return_value=host),
                      patch.object(queue.llm, 'run_start', side_effect=RuntimeError('warm-up failed')),
                      patch.object(queue.sweep, 'Telemetry', return_value=telemetry)):
                    report = queue.experiment(job)
                self.assertEqual(report.get('gpu_unavailable', False), not cuda_ok)
                self.assertEqual(report['failure_logs']['legion']['rpc'], 'saved worker log')
                self.assertTrue((Path(folder) / 'results/fault.json').exists())

    def test_queue_leaves_remaining_jobs_pending_after_gpu_fault(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'queue').mkdir()
            for name in ('01', '02'):
                (root / f'queue/{name}.json').write_text(json.dumps({'label': name}))
            with (patch.object(queue, 'ROOT', root),
                  patch.object(queue.llm, 'agent', return_value=None),
                  patch.object(queue, 'experiment', return_value={'gpu_unavailable': True}) as run,
                  patch.object(queue.llm, 'run_stop') as stop):
                queue.main()
            self.assertEqual(run.call_count, 1)
            self.assertTrue((root / 'queue/02.json').exists())
            stop.assert_called_once()
