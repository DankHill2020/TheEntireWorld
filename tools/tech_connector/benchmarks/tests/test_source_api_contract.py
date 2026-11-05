"""API retention is a source property, never a substitute for behavior checks."""
import unittest
from tech_connector.services.source_api_contract_service import source_proves_public_api_clause

class SourceApiContractTests(unittest.TestCase):
    def files(self,source,original=None):return [('task.py',source if original is None else original,source)]

    def test_signature_with_added_annotations_is_proven(self):
        source='def publish(name: str, payload: object) -> dict:\n    return {}\n'
        self.assertTrue(source_proves_public_api_clause('keep publish(name, payload)',self.files(source)))

    def test_changed_parameter_default_or_kind_is_not_proven(self):
        for request,source in [('keep publish(name, payload)','def publish(name, data):\n    return data\n'),
            ('Keep publish(payload=0)','def publish(payload=1):\n    return payload\n'),
            ('Keep publish(payload, *, strict=False)','def publish(payload, strict=False):\n    return payload\n')]:
            self.assertFalse(source_proves_public_api_clause(request,self.files(source)))

    def test_mixed_behavior_clause_still_requires_runtime_proof(self):
        source='def publish(payload):\n    return payload\n'
        for request in ('Keep publish(payload) and reject None.','Keep publish(payload); return a fresh mapping.'):
            self.assertFalse(source_proves_public_api_clause(request,self.files(source)))

    def test_ambiguous_or_decorated_owner_is_not_proven(self):
        source='def publish(payload):\n    return payload\n'
        self.assertFalse(source_proves_public_api_clause('Keep publish(payload)',self.files(source)+[('other.py',source,source)]))
        decorated='@wrap\ndef publish(payload):\n    return payload\n'
        self.assertFalse(source_proves_public_api_clause('Keep publish(payload)',self.files(decorated)))

    def test_explicit_annotation_and_dynamic_defaults_are_not_ignored(self):
        self.assertFalse(source_proves_public_api_clause('Keep publish(payload: str)',self.files('def publish(payload: int):\n    return payload\n')))
        self.assertFalse(source_proves_public_api_clause('Keep publish(payload=make_value())',self.files('def publish(payload=make_value()):\n    return payload\n')))

    def test_async_conversion_is_not_treated_as_api_retention(self):
        before='def publish(payload):\n    return payload\n'
        after='async def publish(payload):\n    return payload\n'
        self.assertFalse(source_proves_public_api_clause('Keep publish(payload)',self.files(after,before)))
