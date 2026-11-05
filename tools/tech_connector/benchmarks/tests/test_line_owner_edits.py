import json,unittest
from tech_connector.services.line_owner_edit_service import apply_line_owner_edit

class LineOwnerEditTests(unittest.TestCase):
    def setUp(self):
        self.source='def probe(value: int) -> int:\n    if not isinstance(value,int): raise ValueError()\n    return value\n'
        self.spec={'source':self.source,'owner':'probe'}
    def test_semantic_correction_without_old_text_copying(self):
        result,errors=apply_line_owner_edit(json.dumps({'edits':[{'start_line':2,'end_line':2,'replacement':'    if type(value) is not int: raise ValueError()'}]}),self.spec)
        self.assertEqual([],errors)
        namespace={};exec(result,namespace)
        self.assertEqual(0,namespace['probe'](0))
        with self.assertRaises(ValueError):namespace['probe'](True)
        self.assertEqual(self.source,self.spec['source'])
    def test_invalid_or_overlapping_ranges_roll_back(self):
        for edits in [[{'start_line':0,'end_line':1,'replacement':''}], [{'start_line':True,'end_line':2,'replacement':''}], [{'start_line':1,'end_line':4,'replacement':''}], [{'start_line':2,'end_line':2,'replacement':'    pass'},{'start_line':2,'end_line':3,'replacement':'    pass'}]]:
            result,errors=apply_line_owner_edit(json.dumps({'edits':edits}),self.spec)
            self.assertEqual(self.source,result);self.assertTrue(errors)
    def test_api_changes_siblings_and_unchanged_edits_are_rejected(self):
        for start,end,replacement in [(1,1,'def probe(value,extra):'),(3,3,'    return value\n\ndef sibling(): return 0'),(2,2,'    if not isinstance(value,int): raise ValueError()'),(2,2,'    if (')]:
            result,errors=apply_line_owner_edit(json.dumps({'edits':[{'start_line':start,'end_line':end,'replacement':replacement}]}),self.spec)
            self.assertEqual(self.source,result);self.assertTrue(errors)
