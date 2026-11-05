import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from tech_connector.services.fixture_probe_proof_service import validate_fixture_expression, scaffold_fixture_probes
from tech_connector.services.native_proof_command_service import native_proof_command
from tech_connector.services.reference_fixture_preflight_service import reference_fixture_preflight

REFERENCE = """def chain(callbacks, initial):
    if isinstance(callbacks, (str, bytes)):
        raise ValueError('container')
    try: callbacks = list(callbacks)
    except TypeError: raise ValueError('container')
    if any(not callable(cb) for cb in callbacks): raise ValueError('callback')
    values=[]
    for index,cb in enumerate(callbacks):
        try: initial=cb(initial)
        except Exception as error: raise RuntimeError('callback %d failed' % index) from error
        values.append(initial)
    return initial, tuple(values)
"""

class CallableProbeProofTests(unittest.TestCase):
    def spec(self, **extra):
        return {'test_value':{'module':'task','owner':'chain','parameters':['callbacks','initial'],
            'positional_only':[],'reference_source':REFERENCE,'callable_fixtures':True,
            'callback_parameters':['callbacks'],'exceptions':['ValueError','RuntimeError','KeyboardInterrupt'],
            'required_rejections':[],'observation_policy':{'same_as':False,'fresh_from':False},
            'compare_callback_order':True,**extra}}

    def probe(self,callbacks,raises='',unchanged=None):
        return {'arguments':{'callbacks':callbacks,'initial':'0'},'raises':raises,
            'unchanged':unchanged or [],'same_as':[],'fresh_from':[],'observe_helper':False}

    def run_proof(self, production, probes, **spec):
        source=scaffold_fixture_probes(json.dumps({'probes':{'test_value':probes}}),self.spec(**spec))
        self.assertFalse(source.startswith('__TECH_CONNECTOR_PROOF_ERROR__'),source)
        self.assertEqual(reference_fixture_preflight(source,[('task.py','',production)]),[])
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'task.py').write_text(production)
            (root/'_tc_validation').mkdir();(root/'_tc_validation/test_value.py').write_text(source)
            return subprocess.run(native_proof_command(sys.executable),cwd=root,capture_output=True,text=True,timeout=10)

    def test_exception_schema_uses_transport_supported_patterns(self):
        import os
        from unittest.mock import patch
        from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
        from tech_connector.services.fixture_probe_proof_service import build_fixture_probe_stage
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'task.py'
            source='from typing import Callable, Iterable\n'+REFERENCE.replace('def chain(callbacks, initial):','def chain(callbacks: Iterable[Callable], initial):')
            row={'test_name':'test_value','behavior_id':'R1_B01','requirement_id':'R1',
                 'requirement_text':'On an Exception from a callback','production_owners':[{'path':str(path),'symbol':'chain','callable_name':'chain'}],
                 'owner_execution':{},'propagated_exception_types':['RuntimeError'],
                 'condition_consequence_context':'raise RuntimeError with the original exception as cause'}
            stage=ProjectEditPromptStage('proof','proof','','',metadata={'behavior_rows':[row]})
            with patch.dict(os.environ,{'TECH_CONNECTOR_CALLABLE_FIXTURE_PROBES':'1'}):
                prepared=build_fixture_probe_stage(stage,[(str(path),'',source)],folder,'Callbacks is an iterable of callables.',REFERENCE)
            self.assertIsNotNone(prepared)
            schema=prepared.response_format['properties']['probes']['properties']['test_value']['items']['properties']
            self.assertEqual(schema['raises']['enum'],['RuntimeError'])
            self.assertNotIn('pattern',schema['arguments']['properties']['callbacks'])
            self.assertEqual(prepared.metadata['fixture_probe_proofs']['test_value']['callback_parameters'],['callbacks'])

    def test_safe_fixtures_and_rejection_of_arbitrary_python(self):
        for value in ('[lambda x: x, lambda x: False, lambda x: x + 1]', 'iter([throws("ValueError", "bad")])'):
            self.assertTrue(validate_fixture_expression(value,allow_callables=True),value)
        for value in ('lambda: 3','lambda x: __import__("os")','throws("open", "file")','lambda x: x**10000'):
            self.assertFalse(validate_fixture_expression(value,allow_callables=True),value)

    def test_fresh_callback_fixtures_validate_nonmutation_and_falsey_flow(self):
        probes=[self.probe('[lambda x: False, lambda x: x, lambda x: None]','', ['callbacks']),
                self.probe('iter([lambda x: 0, lambda x: x])')]
        run=self.run_proof(REFERENCE,probes)
        self.assertEqual(run.returncode,0,run.stdout+run.stderr)

    def test_bad_duplicate_invocation_is_detected_even_with_same_return(self):
        broken=REFERENCE.replace('try: initial=cb(initial)','try:\n            cb(initial)\n            initial=cb(initial)')
        run=self.run_proof(broken,[self.probe('[lambda x: 0]')])
        self.assertNotEqual(run.returncode,0)

    def test_early_call_before_full_validation_is_detected(self):
        broken=REFERENCE.replace("if any(not callable(cb) for cb in callbacks): raise ValueError('callback')",'')
        run=self.run_proof(broken,[self.probe('[lambda x: 0, 7]','ValueError')])
        self.assertNotEqual(run.returncode,0)

    def test_original_exception_cause_and_message_are_checked(self):
        probes=[self.probe('[throws("ValueError", "boom")]','RuntimeError')]
        spec={'compare_exception_cause':True,'compare_exception_message':True}
        run=self.run_proof(REFERENCE,probes,**spec)
        self.assertEqual(run.returncode,0,run.stdout+run.stderr)
        run=self.run_proof(REFERENCE.replace(' from error',' from None'),probes,**spec)
        self.assertNotEqual(run.returncode,0)

    def test_base_exception_propagation_remains_observable(self):
        probes=[self.probe('[throws("KeyboardInterrupt", "stop")]','KeyboardInterrupt')]
        run=self.run_proof(REFERENCE,probes)
        self.assertEqual(run.returncode,0,run.stdout+run.stderr)
        run=self.run_proof(REFERENCE.replace('except Exception as error','except BaseException as error'),probes)
        self.assertNotEqual(run.returncode,0)
