"""Progress cards report observed evidence, with bounded memory and no extra inference."""
import unittest
from unittest.mock import MagicMock,patch
from tech_connector.services.prompt.work_progress_context_service import (
    evidence_signature,
    humanize_progress_activity,
    is_chat_worthy_milestone,
    record_work_observation,
    render_work_context,
    should_publish_progress,
)
from tech_connector.app.main_window_chat_runtime import MainWindowChatRuntimeMixin

class WorkProgressContextTests(unittest.TestCase):
    def test_keeps_finding_through_transport_noise_and_does_not_claim_completion(self):
        state={'started_at':10,'last_message':'Generating remaining checks'}
        record_work_observation(state,'Retained 8/10 valid proofs; retrying failed test groups.',20)
        record_work_observation(state,'Waiting for model response',21)
        text=render_work_context(state,35,current='Checking remaining tests')
        self.assertIn('8/10',text)
        self.assertIn("I’m checking remaining tests",text)
        self.assertNotIn('Elapsed:',text)
        self.assertNotIn('Working on:',text)
        self.assertNotIn('Observed:',text)
        self.assertNotIn('All tests passed',text)
        self.assertNotIn('Waiting for model response',text)

    def test_bounded_history_preserves_distinct_result_counts(self):
        state={}
        for i in range(20):record_work_observation(state,f'Retained {i}/20 tests.',i)
        self.assertEqual(6,len(state['work_observations']))
        self.assertIn('19/20',evidence_signature(state))
        self.assertNotIn('17/20',evidence_signature(state))
        record_work_observation(state,'Retained 19/20 tests.',21)
        self.assertEqual(6,len(state['work_observations']))

    def test_target_is_a_file_link_and_model_details_are_optional(self):
        text=render_work_context({'started_at':0},3,target='C:/project/game/combat.py',model='local',provider='ollama')
        self.assertIn('[combat.py](<C:/project/game/combat.py>)',text)
        self.assertNotIn('Model:',text)
        self.assertNotIn('javascript:',render_work_context({},3,target='javascript:alert(1)'))

    def test_ui_publishes_new_evidence_even_with_details_hidden_but_not_duplicates(self):
        class Harness(MainWindowChatRuntimeMixin):
            def show_activity_details_enabled(self):return False
        window=Harness();window.append=MagicMock()
        state={'active':True,'started_at':1,'stage_started_at':1,'last_event_at':99,'last_chat_update_at':0,'last_message':'Checking tests','last_raw_message':'Retained 8/10 tests.','last_human_stage':''}
        record_work_observation(state,'Retained 8/10 tests.',99)
        window._prompt_progress_observers={'main':state}
        with patch('tech_connector.app.main_window_chat_runtime.time.time',return_value=100):window._tick_prompt_progress_observers()
        self.assertEqual(1,window.append.call_count)
        self.assertIn('8/10',window.append.call_args[0][0])
        with patch('tech_connector.app.main_window_chat_runtime.time.time',return_value=120):window._tick_prompt_progress_observers()
        self.assertEqual(1,window.append.call_count)

    def test_recent_findings_survive_many_work_stage_messages(self):
        state={}
        record_work_observation(state,'Verified 3 input files.',1)
        for i in range(20):record_work_observation(state,f'Preparing section {i}',i+2)
        self.assertIn('Verified 3 input files.',evidence_signature(state))
        self.assertLessEqual(len(state['work_observations']),6)

    def test_concrete_failure_survives_without_dumping_validator_json(self):
        import json
        state={}
        message='Disposable proof rejected: Independent reference preflight before production is loaded. '+json.dumps({'errors':[{'test':'test_leaf (__main__.Proof)','message':'AssertionError: missing leaf was not exercised'}]})
        record_work_observation(state,message,1)
        text=render_work_context(state,2,current='Repairing test setup')
        self.assertIn('test_leaf: AssertionError',text)
        self.assertIn('Candidate code has not run',text)
        self.assertNotIn('"errors"',text)

    def test_progress_policy_reports_stage_changes_and_long_active_work(self):
        state={'started_at':100,'last_chat_update_at':100,'last_human_stage':'understanding'}
        publish,reason=should_publish_progress(
            state,121,stage_key='validating',finding_signature=''
        )
        self.assertTrue(publish)
        self.assertEqual('stage',reason)

        state['last_human_stage']='validating'
        publish,reason=should_publish_progress(
            state,146,stage_key='validating',finding_signature=''
        )
        self.assertTrue(publish)
        self.assertEqual('heartbeat',reason)

    def test_new_evidence_is_reported_without_waiting_for_heartbeat(self):
        state={'started_at':100,'last_chat_update_at':100,'last_human_stage':'validating'}
        publish,reason=should_publish_progress(
            state,109,stage_key='validating',finding_signature='tests:2 failed'
        )
        self.assertTrue(publish)
        self.assertEqual('evidence',reason)

    def test_internal_repair_plumbing_is_not_a_chat_milestone(self):
        self.assertFalse(is_chat_worthy_milestone(
            'Callable repair model 2/2 for set_t_pose_quadruped'
        ))
        self.assertTrue(is_chat_worthy_milestone('Code preview ready for review'))
        self.assertEqual(
            'Repairing the generated change against the validation findings',
            humanize_progress_activity(
                'Callable repair model 2/2 for set_t_pose_quadruped'
            ),
        )

    def test_live_status_keeps_routine_stages_out_of_chat(self):
        class Harness(MainWindowChatRuntimeMixin):
            pass

        window=Harness()
        window.set_card=MagicMock()
        window.append=MagicMock()
        window._last_live_process=''
        window._last_live_process_at=0
        window._last_human_progress_chat_at=0
        window.set_live_process('Comparing the strongest candidate evidence')
        window.append.assert_not_called()

    def test_live_status_publishes_review_ready_milestone_in_plain_language(self):
        class Harness(MainWindowChatRuntimeMixin):
            pass

        window=Harness()
        window.set_card=MagicMock()
        window.append=MagicMock()
        window._last_live_process=''
        window._last_live_process_at=0
        window._last_human_progress_chat_at=0
        window._prompt_progress_observers={
            'main':{
                'active':True,
                'started_at':90,
                'last_chat_update_at':90,
                'last_human_stage':'validating',
            }
        }
        with patch('tech_connector.app.main_window_chat_runtime.time.time',return_value=100):
            window.set_live_process('Code preview ready for review')
        update=window.append.call_args[0][0]
        self.assertIn('Code preview ready for review.',update)
        self.assertNotIn('Working on:',update)
        self.assertNotIn('Elapsed:',update)
        self.assertEqual(100,window._prompt_progress_observers['main']['last_chat_update_at'])

    def test_live_status_never_publishes_failed_internal_repair_transaction(self):
        class Harness(MainWindowChatRuntimeMixin):
            pass

        window=Harness()
        window.set_card=MagicMock()
        window.append=MagicMock()
        window._last_live_process=''
        window._last_live_process_at=0
        window._last_human_progress_chat_at=0
        window.set_live_process('Rejected deterministic repair transaction because validation failed')
        window.append.assert_not_called()
