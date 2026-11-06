import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch


source = Path(__file__).parents[1] / 'app/llm/preset_tune_queue.py'
spec = importlib.util.spec_from_file_location('preset_queue', source)
queue = importlib.util.module_from_spec(spec)
spec.loader.exec_module(queue)


class QueueFailureTests(unittest.TestCase):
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
