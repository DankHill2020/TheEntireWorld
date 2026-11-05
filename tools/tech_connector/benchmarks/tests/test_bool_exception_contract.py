import unittest
from tech_connector.services.project_edit_workflow_part_02 import _enforce_explicit_bool_rejection_for_int_guards

class BoolExceptionContractTests(unittest.TestCase):
    def test_collection_elements_reject_bool_and_accept_zero_idempotently(self):
        source='def check(values):\n if not all(isinstance(x,int) and x>=0 for x in values): raise ValueError()\n return tuple(values)\n'
        fixed=_enforce_explicit_bool_rejection_for_int_guards(source,error_type='ValueError')
        self.assertEqual(fixed,_enforce_explicit_bool_rejection_for_int_guards(fixed,error_type='ValueError'))
        namespace={}
        exec(fixed,namespace)
        self.assertEqual(namespace['check']([0,1]),(0,1))
        with self.assertRaises(ValueError): namespace['check']([True])

    def test_requested_valueerror_is_preserved(self):
        source = 'def count(n):\n if not isinstance(n,int) or n<0: raise ValueError()\n return n\n'
        namespace = {}
        exec(_enforce_explicit_bool_rejection_for_int_guards(source,error_type='ValueError'), namespace)
        with self.assertRaises(ValueError): namespace['count'](True)
        self.assertEqual(namespace['count'](0),0)

    def test_default_typeerror_is_preserved(self):
        namespace={}
        exec(_enforce_explicit_bool_rejection_for_int_guards('def count(n):\n return n if isinstance(n,int) else 0\n'),namespace)
        with self.assertRaises(TypeError): namespace['count'](False)

    def test_mapping_field_guard_is_idempotent_and_preserves_missing_key_handling(self):
        source="def check(data):\n if 'gold' not in data or not isinstance(data['gold'],int): raise ValueError()\n return data['gold']\n"
        fixed=_enforce_explicit_bool_rejection_for_int_guards(source,error_type='ValueError')
        self.assertEqual(fixed,_enforce_explicit_bool_rejection_for_int_guards(fixed,error_type='ValueError'))
        namespace={}
        exec(fixed,namespace)
        self.assertEqual(namespace['check']({'gold':0}),0)
        for value in ({},{'gold':True}):
            with self.assertRaises(ValueError): namespace['check'](value)
