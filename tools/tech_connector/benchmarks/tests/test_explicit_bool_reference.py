import ast, importlib.util, pathlib, unittest
from tech_connector.services import reference_contract_guard_service as module
class ExplicitBooleanRejectionTests(unittest.TestCase):
    weak='def export_frames(start_frame, end_frame=None):\n if not isinstance(start_frame,int): raise TypeError()\n if end_frame is None: end_frame=start_frame\n return start_frame,end_frame\n'
    strict=weak.replace('not isinstance(start_frame,int)','type(start_frame) is not int')
    def check(self,source,clause):
        return module.reference_contract_guard_errors(ast.parse(source).body[0],[clause])
    def test_written_rejection_variants_reject_bool_accepting_reference(self):
        for verb in ('Reject bool','Disallow booleans','Exclude bool','Excluding bool'):
            with self.subTest(verb=verb):
                self.assertTrue(any('explicit bool exclusion' in e for e in self.check(self.weak,verb+' bounds with TypeError.')))
    def test_strict_integer_reference_is_accepted(self):
        self.assertEqual(self.check(self.strict,'Reject bool or non-integer bounds with TypeError.'),[])
    def test_allowed_boolean_contract_is_not_rewritten(self):
        self.assertEqual(self.check(self.weak,'Accept bool as integer bounds.'),[])
    def test_unrelated_boolean_output_is_not_rejection(self):
        self.assertEqual(self.check(self.weak,'Return bool when entries are rejected.'),[])
if __name__=='__main__': unittest.main()
