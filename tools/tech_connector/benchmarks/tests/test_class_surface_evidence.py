import unittest
from tech_connector.services.class_surface_evidence_service import has_explicit_class_callable


class ClassSurfaceEvidenceTests(unittest.TestCase):
    def test_thread_safe_api_and_existing_member_are_explicit(self):
        source='class Queue:\n    def enqueue(self, job): pass\n'
        self.assertTrue(has_explicit_class_callable(source,'Queue','Queue must provide thread-safe enqueue(job) and cancel(job).'))
        self.assertTrue(has_explicit_class_callable(source,'Queue','Fix enqueue(job) without changing its name.'))
        empty='class Queue:\n    pass\n'
        self.assertTrue(has_explicit_class_callable(empty,'Queue','Queue must support atomic enqueue(job).'))

    def test_constructor_and_unrelated_qualified_calls_do_not_invent_a_method(self):
        source='class Queue:\n    def __init__(self): pass\n'
        self.assertFalse(has_explicit_class_callable(source,'Queue','Queue() must show a user interface.'))
        self.assertFalse(has_explicit_class_callable(source,'Queue','Queue should provide synchronization using threading.Lock().'))
        self.assertFalse(has_explicit_class_callable(source,'Missing','Provide enqueue(job).'))

    def test_nested_class_ownership_is_resolved_exactly(self):
        source='class Outer:\n    class Inner:\n        async def submit(self,job): pass\n'
        self.assertTrue(has_explicit_class_callable(source,'Outer.Inner','Fix submit(job).'))
        self.assertFalse(has_explicit_class_callable(source,'Inner','Fix submit(job).'))
