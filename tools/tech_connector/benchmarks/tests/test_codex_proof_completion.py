import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from tech_connector.services import project_edit_codex_preview_service as service
from tech_connector.services.codex_proof_repair_service import remaining_cloud_preview


class CloudProofCompletionTests(unittest.TestCase):
    def run_preview(self, rewrite_source=False):
        self.folder = tempfile.TemporaryDirectory(); self.addCleanup(self.folder.cleanup)
        root = Path(self.folder.name); owner = root/'task.py'
        owner.write_text('def count():\n    return 1\n', encoding='utf-8')
        executable = root/'codex.exe'; executable.write_text('fake', encoding='utf-8')
        workflow = SimpleNamespace(root=str(root), manifest=[{'path':'task.py'}],
            dry_run=True, approved_plan_id='plan', approval_id='plan', timeout=60,
            resolved_route=SimpleNamespace(cloud_active=True, provider='openai', transport='account', model='gpt-6.1-sol'),
            settings={}, requirement_ledger=[], user_prompt='Implement function count in task.py to return 2.',
            timings=[], implementation_plan={})
        actual_run = subprocess.run; calls=[]

        def run(command, **kwargs):
            if command[0] == sys.executable:
                calls.append('proof')
                return actual_run(command, **kwargs)
            staged = Path(command[command.index('-C')+1])
            if not calls:
                calls.append('edit')
                (staged/'task.py').write_text('def count() -> int:\n    return 2\n', encoding='utf-8')
            else:
                calls.append('test-only')
                self.assertIn('Keep EVERY existing file unchanged', kwargs['input'])
                proof = staged/'_tc_validation'; proof.mkdir()
                (proof/'test_count.py').write_text('import unittest\nfrom task import count\nclass Proof(unittest.TestCase):\n    def test_count(self): self.assertEqual(count(), 2)\n', encoding='utf-8')
                if rewrite_source:
                    (staged/'task.py').write_text('def count():\n    return 3\n', encoding='utf-8')
            return SimpleNamespace(returncode=0, stdout=json.dumps({'type':'turn.completed','usage':{'input_tokens':5}}), stderr='')

        with patch.object(service,'resolve_provider_executable',return_value=str(executable)), patch.object(service,'_provider_environment',return_value=dict(__import__('os').environ)), patch.object(service.subprocess,'run',side_effect=run):
            result = service.try_codex_cloud_preview(workflow)
        self.assertIn('return 1', owner.read_text(encoding='utf-8'))
        return result, calls, workflow

    def test_missing_proofs_get_one_bounded_test_only_completion(self):
        result, calls, workflow = self.run_preview()
        self.assertIsNotNone(result, str(workflow.timings))
        self.assertTrue(result.ok)
        self.assertEqual(['edit','test-only','proof'], calls)
        self.assertTrue(any(t.get('source_unchanged') for t in workflow.timings))

    def test_test_only_completion_cannot_rewrite_production(self):
        result, calls, workflow = self.run_preview(rewrite_source=True)
        self.assertIsNone(result)
        self.assertEqual(['edit','test-only'], calls)
        self.assertEqual('test_only_repair_changed_source', workflow.timings[-1]['failure_reason'])

    def test_cached_failure_is_not_paid_for_again_in_generation(self):
        workflow = SimpleNamespace(timings=[], _cached_codex_failure_timings=[{'stage':'codex_single_turn_preview','failure_reason':'failed'}])
        with patch.object(service,'try_codex_cloud_preview') as call:
            self.assertIsNone(remaining_cloud_preview(workflow))
        call.assert_not_called()
        self.assertTrue(workflow.timings[-1]['model_call_skipped'])
