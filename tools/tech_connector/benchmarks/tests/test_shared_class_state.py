import ast
import unittest
from tech_connector.services.shared_class_state_service import has_shared_mutable_state

class SharedClassStateTests(unittest.TestCase):
    def test_shared_state_without_method_prefixes(self):
        node=ast.parse("class Queue:\n def __init__(self): self.jobs=[]\n def enqueue(self, x): self.jobs.append(x)\n def pop_next(self): return self.jobs.pop()\n").body[0]
        self.assertTrue(has_shared_mutable_state(node))

    def test_stateless_methods_do_not_widen_scope(self):
        node=ast.parse("class Helpers:\n def one(self, x): return x+1\n def two(self, x): return x*2\n").body[0]
        self.assertFalse(has_shared_mutable_state(node))

    def test_unrelated_attributes_and_nested_functions_do_not_count(self):
        node=ast.parse("class Isolated:\n def one(self): self.a=1\n def two(self):\n  def nested(): return self.a\n  self.b=2\n").body[0]
        self.assertFalse(has_shared_mutable_state(node))


class ApprovedRepairBoundaryTests(unittest.TestCase):
    def test_only_approved_affected_class_can_expand(self):
        from tech_connector.services.shared_class_state_service import approved_shared_state_class_keys
        source="class Queue:\n def __init__(self): self.jobs=[]\n def enqueue(self,x): self.jobs.append(x)\n def pop_next(self): return self.jobs.pop()\n"
        files=[('queue.py','',source)]
        targets=[{'path':'queue.py','symbol':'Queue.enqueue'}]
        chunk={'path':'queue.py','kind':'class','owner':'Queue'}
        self.assertEqual(approved_shared_state_class_keys(files,{'chunks':[chunk]},targets),{('queue.py','Queue')})
        for change in ({'kind':'method'},{'owner':'Other'},{'path':'other.py'}):
            self.assertEqual(approved_shared_state_class_keys(files,{'chunks':[{**chunk,**change}]},targets),set())
        self.assertEqual(approved_shared_state_class_keys(files,{'chunks':[chunk]},[{'path':'queue.py','symbol':'Other.enqueue'}]),set())
