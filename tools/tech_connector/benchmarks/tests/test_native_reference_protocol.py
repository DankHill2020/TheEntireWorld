"""Independent reference protocol must avoid escaping errors without weakening isolation."""
import json,os,unittest
from unittest.mock import patch
from tech_connector.services.executable_reference_service import build_reference_stage,parse_reference

class NativeReferenceProtocolTests(unittest.TestCase):
    def files(self):
        return [('task.py','def publish(value):\n    raise RuntimeError("REJECTED_BODY_SENTINEL")\n','def publish(value):\n    return value\n')]

    def test_native_and_legacy_json_have_the_same_validation(self):
        source='def publish(value):\n    if value is None:\n        raise ValueError("missing")\n    return value\n'
        clauses=['Falsey values are valid; only None is missing (ValueError).']
        raw,raw_errors=parse_reference(source,self.files(),'publish',clauses)
        wrapped,wrapped_errors=parse_reference(json.dumps({'source':source}),self.files(),'publish',clauses)
        self.assertFalse(raw_errors)
        self.assertFalse(wrapped_errors)
        self.assertEqual(raw,wrapped)

    def test_native_external_access_remains_rejected(self):
        _,errors=parse_reference('def publish(value):\n    return open(value).read()\n',self.files(),'publish',['Return value'])
        self.assertTrue(any('external/project' in error for error in errors))

    def test_first_stage_includes_required_none_protocol(self):
        with patch.dict(os.environ,{'TECH_CONNECTOR_NATIVE_REFERENCE_SOURCE':'1'}):
            stage=build_reference_stage('Only None is missing (ValueError).',self.files(),'publish',
                ['Only None is missing (ValueError).'],include_original_owner=False)
        self.assertIsNone(stage.response_format)
        self.assertIn('FIRST response',stage.system_prompt)
        self.assertNotIn('REJECTED_BODY_SENTINEL',stage.user_prompt)
        self.assertIn('raw Python source only',stage.system_prompt)

    def test_missing_guard_is_not_accepted_by_native_protocol(self):
        _,errors=parse_reference('def publish(value):\n    return value\n',self.files(),'publish',
            ['Only None is missing (ValueError).'])
        self.assertTrue(any('direct None identity guard' in error for error in errors))
