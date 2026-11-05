"""Imported-provider mentions must not steal a consumer's repair failure."""
import unittest
from tech_connector.services.project_edit_workflow_part_08 import _callable_failure_evidence


class CallableFailureOwnershipTests(unittest.TestCase):
    def test_provider_mention_does_not_override_explicit_consumer_owner(self):
        consumer = 'C:/project/publish.py:publish: Use the imported assets.dependencies.order helper.'
        provider = 'C:/project/dependencies.py:order: Requested useful docstrings are too vague: missing :return:'
        self.assertEqual(_callable_failure_evidence([consumer,provider],'order'),[provider])
        self.assertEqual(_callable_failure_evidence([consumer,provider],'publish'),[consumer])
        self.assertEqual(_callable_failure_evidence([consumer],'order'),[])

    def test_unowned_runtime_evidence_remains_available(self):
        trace = 'RuntimeError: operation failed'
        self.assertEqual(_callable_failure_evidence([trace],'order'),[trace])


if __name__ == '__main__':
    unittest.main()
