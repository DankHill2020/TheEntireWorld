import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from tech_connector.services import project_edit_codex_preview_service as service
from tech_connector.services.cloud_timeout_snapshot_service import timed_out_artifact_snapshot

class TimeoutSnapshotTests(unittest.TestCase):
    def setUp(self):
        from tech_connector.benchmarks.tests.test_codex_cloud_preview import CodexCloudPreviewTests
        CodexCloudPreviewTests.setUp(self)

    def test_complete_timeout_snapshot_runs_real_proof_in_frozen_copy(self):
        original_run=subprocess.run
        original_stage=[];calls=[]
        source='def count() -> int:\n    """Count approved entries.\n\n    :return: The two approved entries.\n    """\n    return 2\n'
        def run(command,**kwargs):
            if command[0]==sys.executable:
                calls.append('proof')
                self.assertNotEqual(Path(kwargs['cwd']),original_stage[0])
                # Simulate a leftover process changing the timed-out workspace.
                (original_stage[0]/'blender_tools/mesh.py').write_text('def count(): return 999\n')
                return original_run(command,**kwargs)
            calls.append('agent')
            staged=Path(command[command.index('-C')+1]);original_stage.append(staged)
            (staged/'blender_tools/mesh.py').write_text(source)
            proofs=staged/'_tc_validation';proofs.mkdir()
            (proofs/'test_count.py').write_text('import unittest\nfrom blender_tools.mesh import count\nclass Proof(unittest.TestCase):\n def test_count(self): self.assertEqual(count(),2)\n')
            raise subprocess.TimeoutExpired(command,kwargs['timeout'],output=b'')
        with patch.object(service,'resolve_provider_executable',return_value=str(self.executable)),patch.object(service,'_provider_environment',return_value={}),patch.object(service.subprocess,'run',side_effect=run):
            result=service.try_codex_cloud_preview(self.workflow)
        self.assertIsNotNone(result,self.workflow.timings)
        self.assertTrue(result.ok)
        self.assertEqual(calls.count('agent'),1)
        self.assertGreaterEqual(calls.count('proof'),1)
        self.assertTrue(result.timings[-1]['agent_turn_incomplete'])
        self.assertTrue(result.timings[-1]['disposable_proof_passed'])
        self.assertIn('return 2',json.loads(result.candidate)['changes'][0]['new_content'])
        self.assertNotIn('999',json.loads(result.candidate)['changes'][0]['new_content'])
        self.assertEqual(self.owner.read_text(),'def count():\n    return 1\n')

    def test_partial_source_and_missing_real_tests_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'task.py').write_text('def count(')
            self.assertEqual(timed_out_artifact_snapshot(root,{Path('task.py')})[1],'incomplete_or_unreadable_python')
            (root/'task.py').write_text('def count(): return 2\n')
            self.assertEqual(timed_out_artifact_snapshot(root,{Path('task.py')})[1],'no_executable_proof_methods')
            (root/'extra.txt').write_text('unapproved')
            self.assertEqual(timed_out_artifact_snapshot(root,{Path('task.py')})[1],'unexpected_staged_file')

    def test_source_only_timeout_uses_one_test_only_call_on_rebased_frozen_root(self):
        import os
        actual_run=subprocess.run;stages=[];source='def count() -> int:\n    """Count the approved entries.\n\n    :return: The two approved entries.\n    """\n    return 2\n'
        def run(command,**kwargs):
            if command[0]==sys.executable:return actual_run(command,**kwargs)
            root=Path(command[command.index('-C')+1]);stages.append(root)
            self.assertEqual(root,Path(kwargs['cwd']))
            if len(stages)==1:
                (root/'blender_tools/mesh.py').write_text(source)
                raise subprocess.TimeoutExpired(command,kwargs['timeout'],output=b'')
            self.assertNotEqual(root,stages[0]);self.assertIn('test-only completion',kwargs['input'])
            (stages[0]/'blender_tools/mesh.py').write_text('def count():return 999')
            proofs=root/'_tc_validation';proofs.mkdir()
            (proofs/'test_count.py').write_text('import unittest\nfrom blender_tools.mesh import count\nclass Proof(unittest.TestCase):\n def test_count(self):self.assertEqual(count(),2)\n')
            return subprocess.CompletedProcess(command,0,'{"type":"turn.completed","usage":{}}','')
        with patch.dict(os.environ,{'TECH_CONNECTOR_NATIVE_SOURCE_TIMEOUT_RECOVERY':'1'}),patch.object(service,'resolve_provider_executable',return_value=str(self.executable)),patch.object(service,'_provider_environment',return_value=dict(os.environ)),patch.object(service.subprocess,'run',side_effect=run):
            result=service.try_codex_cloud_preview(self.workflow)
        self.assertIsNotNone(result,self.workflow.timings);self.assertTrue(result.ok);self.assertEqual(2,len(stages))
        self.assertTrue(result.timings[-1]['timeout_source_only_recovery']);self.assertTrue(result.timings[-1]['disposable_proof_passed'])
        self.assertNotIn('999',json.loads(result.candidate)['changes'][0]['new_content']);self.assertIn('return 1',self.owner.read_text())

    def test_source_only_capture_does_not_relax_default_snapshot_guard(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'task.py').write_text('def count(): return 2\n')
            self.assertEqual('no_executable_proof_methods',timed_out_artifact_snapshot(root,{Path('task.py')})[1])
            snapshot,error=timed_out_artifact_snapshot(root,{Path('task.py')},require_proof=False)
            self.assertEqual('',error);self.assertEqual((root/'task.py').read_bytes(),snapshot[Path('task.py')])
            (root/'extra.py').write_text('UNAPPROVED=1')
            self.assertEqual('unexpected_staged_file',timed_out_artifact_snapshot(root,{Path('task.py')},require_proof=False)[1])
