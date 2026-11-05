"""Exact edit transactions preserve owner boundaries and meaningful runtime repairs."""
import json,unittest
from tech_connector.services.literal_source_edit_service import apply_literal_source_edits
from tech_connector.services.literal_function_repair_service import apply_literal_function_repair


class LiteralSourceEditTests(unittest.TestCase):
    def test_valid_model_edits_are_applied_exactly(self):
        source='def probe(value):\n    return value + 1\n'
        result,errors=apply_literal_function_repair(json.dumps({'edits':[{'old':'return value + 1','new':'return value'}]}),{'source':source,'owner':'probe'})
        self.assertEqual([],errors)
        self.assertEqual('def probe(value):\n    return value\n',result)

    def test_failed_later_edit_rolls_back_the_whole_transaction(self):
        source='alpha\nbeta\n'
        result,errors=apply_literal_source_edits(source,json.dumps({'edits':[{'old':'alpha','new':'first'},{'old':'missing','new':'x'}]}))
        self.assertTrue(errors)
        self.assertEqual(source,result)
        for edit in ({'old':'','new':'x'},{'old':'alpha','new':'alpha'}):
            self.assertTrue(apply_literal_source_edits(source,json.dumps({'edits':[edit]}))[1])
        self.assertTrue(apply_literal_source_edits('x x',json.dumps({'edits':[{'old':'x','new':'y'}]}))[1])

    def test_runtime_edits_cannot_escape_the_function_or_change_its_api(self):
        source='def probe(value):\n    return value\n'
        for replacement in ('return value\n\ndef other():\n    return 0','return ('):
            result,errors=apply_literal_function_repair(json.dumps({'edits':[{'old':'return value','new':replacement}]}),{'source':source,'owner':'probe'})
            self.assertTrue(errors);self.assertEqual(source,result)
        result,errors=apply_literal_function_repair(json.dumps({'edits':[{'old':'probe(value)','new':'probe(value, other)'}]}),{'source':source,'owner':'probe'})
        self.assertTrue(errors);self.assertEqual(source,result)

    def test_unchanged_entries_do_not_discard_a_real_model_authored_fix(self):
        source='def probe(value):\n    if not isinstance(value, int): raise ValueError()\n    if value < 0: raise ValueError()\n    return value\n'
        response=json.dumps({'edits':[
            {'old':'isinstance(value, int)','new':'type(value) is int'},
            {'old':'if value < 0: raise ValueError()','new':'if value < 0: raise ValueError()'}]})
        result,errors=apply_literal_function_repair(response,{'source':source,'owner':'probe'})
        self.assertEqual([],errors)
        self.assertEqual(source.replace('isinstance(value, int)','type(value) is int'),result)
        namespace={};exec(result,namespace)
        with self.assertRaises(ValueError):namespace['probe'](True)
        with self.assertRaises(ValueError):namespace['probe'](-1)
        self.assertEqual(0,namespace['probe'](0))
        for old in ['missing','value']:
            failed,errors=apply_literal_source_edits(source,json.dumps({'edits':[{'old':old,'new':old}]}))
            self.assertEqual(source,failed);self.assertTrue(errors)
