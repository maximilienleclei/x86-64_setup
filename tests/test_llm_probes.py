"""Probe routing must preserve standalone independence."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SOURCE=Path(__file__).resolve().parents[1]/'app/Local AI/flash_next_probe.py'
spec=importlib.util.spec_from_file_location('flash_probe_fixture',SOURCE)
probe=importlib.util.module_from_spec(spec);spec.loader.exec_module(probe)


class ProbeRoutingTests(unittest.TestCase):
    def test_native_unit_never_contacts_a_peer(self):
        with patch.object(probe,'SERVER_UNIT','native-fixture.service'), patch.object(
                probe.subprocess,'check_output',return_value=str(os.getpid())), patch.object(
                probe.trial,'remote_runtime',side_effect=AssertionError('Standalone probe contacted RPC')):
            self.assertIsNone(probe.rpc_runtime())

    def test_managed_rpc_uses_the_managed_worker_unit(self):
        with tempfile.TemporaryDirectory() as folder:
            record=Path(folder)/'process.json';record.write_text(json.dumps({'command':['server','--rpc','peer']}))
            with patch.object(probe,'SERVER_UNIT','x86-64-setup-llm-server.service'), patch.dict(
                    os.environ,{'LLM_PROCESS_FILE':str(record)}), patch.object(
                    probe.trial,'remote_runtime',return_value={'pid':123}) as remote:
                self.assertEqual(probe.rpc_runtime(),{'pid':123})
                remote.assert_called_once_with('x86-64-setup-llm-rpc.service')
