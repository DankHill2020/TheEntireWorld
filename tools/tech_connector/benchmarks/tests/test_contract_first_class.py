import unittest
from tech_connector.services.contract_first_class_service import generate_initial_class

class InitialClassGenerationTests(unittest.TestCase):
    def test_model_writes_only_approved_class_before_normal_validation(self):
        files=[('item.py','','class Item:\n    def value(self): return None\n\ndef unrelated(): return 9\n')]
        plan={'chunks':[{'kind':'class','owner':'Item','path':'item.py','requirements':[{'text':'Item.value returns a caller-supplied value.'}]}]}
        calls=[]
        def query(stage,**kwargs):
            calls.append((stage,kwargs))
            return 'class Item:\n    def value(self): return 4\n', {'elapsed_ms':1}
        proposed,timings,errors=generate_initial_class(files,plan,'Implement the approved Item contract.',query,'local-model',{},30)
        self.assertEqual(errors,[])
        self.assertEqual(len(calls),1)
        self.assertEqual(calls[0][1]['timeout'],30)
        self.assertIn('return 9',proposed[0][2])
        self.assertIn('return 4',proposed[0][2])
        self.assertEqual(files[0][2].count('return None'),1)
        self.assertEqual(timings[0]['stage'],'contract_first_class_generation')

    def test_wrong_or_incomplete_owner_preserves_source(self):
        files=[('item.py','','class Item:\n    def value(self): return None\n')]
        plan={'chunks':[{'kind':'class','owner':'Item','path':'item.py'}]}
        for response in ('class Other: pass','class Item:\n    def value('):
            proposed,timings,errors=generate_initial_class(files,plan,'Implement Item.',lambda *a,**k:(response,{}),'local-model',{},30)
            self.assertEqual(proposed,files)
            self.assertTrue(errors)

    def test_ambiguous_multiple_classes_make_no_model_call(self):
        def forbidden(*a,**k): raise AssertionError('must not call')
        plan={'chunks':[{'kind':'class','owner':'One'},{'kind':'class','owner':'Two'}]}
        self.assertEqual(generate_initial_class([],plan,'Implement both.',forbidden,'local-model',{},30),([],[],[]))
