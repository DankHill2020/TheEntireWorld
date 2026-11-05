"""Project result cards distinguish validated previews from actual saved edits."""
import unittest
from types import SimpleNamespace
from tech_connector.services.prompt.project_edit_result_context_service import render_project_edit_result_context

class ProjectEditResultContextTests(unittest.TestCase):
    def workflow(self,ok=True):
        return SimpleNamespace(ok=ok,errors=[] if ok else ['Missing behavior proof'],preview=SimpleNamespace(changes=[{'path':'C:/game/combat.py'}],validation=[{'ok':True,'check':'syntax'},{'ok':True,'command':'candidate:validation_timing'}]),timings=[{'model':'local-coder','prompt_chars':100},{'model':'phase_timer','elapsed_ms':20},{'model':'local-coder','prompt_chars':100}])
    def test_ready_is_still_an_unsaved_preview_with_measured_evidence(self):
        text=render_project_edit_result_context(self.workflow(),{'ready':True},elapsed_seconds=12.34)
        self.assertIn('## Validated preview',text)
        self.assertIn('files have not been saved',text)
        self.assertIn('[combat.py](<C:/game/combat.py>)',text)
        self.assertIn('1/1 passed',text)
        self.assertIn('Models used: local-coder.',text)
        self.assertIn('12.3s',text)
        self.assertNotIn('phase_timer',text)
        self.assertNotIn('Production Ready',text)
    def test_partial_checks_do_not_make_an_incomplete_workflow_ready(self):
        text=render_project_edit_result_context(self.workflow(False),{'ready':False},elapsed_seconds=8)
        self.assertIn('## Validation incomplete',text)
        self.assertIn('Completion has not been verified',text)
        self.assertNotIn('All current workflow gates passed',text)
        self.assertIn('Repair the reported findings',text)

    def test_serving_failure_is_visible_in_the_result_context(self):
        workflow=self.workflow(False)
        workflow.timings.append({'model':'local-coder','prompt_chars':100,'call_error':'Local model produced no generated text for 30 seconds.'})
        text=render_project_edit_result_context(workflow,{'ready':False},elapsed_seconds=40)
        self.assertIn('Model request issue: Local model produced no generated text',text)
        self.assertIn('Validation incomplete',text)
