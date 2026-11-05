"""Reference signatures and manifest ownership use verified evidence."""
import tempfile,unittest
from pathlib import Path
from tech_connector.services.reference_interface_service import annotation_free_interfaces
from tech_connector.services.manifest_import_ownership_service import verified_local_manifest_symbols

class ReferenceInterfaceAndOwnershipTests(unittest.TestCase):
    def test_placeholder_annotations_do_not_become_reference_contracts(self):
        source="LIMIT = 7\ndef probe(value: object, /, armor: object=0, *, enabled: object=True) -> object"
        result=annotation_free_interfaces([source])[0]
        self.assertNotIn('object',result)
        self.assertIn('value, /, armor=0, *, enabled=True',result)
        self.assertIn('LIMIT = 7',result)
        self.assertNotIn('pass',result)

    def test_imported_only_symbol_is_not_owned_by_consumer(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'consumer.py';path.write_text('from provider import helper\n\ndef consume(value): return helper(value)')
            original=[{'path':str(path),'public_symbols':[{'name':'helper','kind':'function'},{'name':'consume','kind':'function'}],'requirement_ids':['R1','R2']}]
            result,notes=verified_local_manifest_symbols(original,'Keep helper(x) and consume(x), use the imported helper.')
            self.assertEqual(['consume'],[row['name'] for row in result[0]['public_symbols']])
            self.assertEqual(['R1','R2'],result[0]['requirement_ids'])
            self.assertEqual(2,len(original[0]['public_symbols']))
            self.assertEqual(1,len(notes))
            for prompt in ['In consumer.py implement helper(value).','Define helper(value) in consumer.py.']:
                result,_=verified_local_manifest_symbols(original,prompt)
                self.assertEqual(2,len(result[0]['public_symbols']),prompt)

    def test_real_local_override_and_missing_files_are_preserved(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'consumer.py';path.write_text('from provider import helper\ndef helper(value): return value')
            for file in [path,Path(temp)/'new.py']:
                original=[{'path':str(file),'public_symbols':['helper']}]
                result,notes=verified_local_manifest_symbols(original,'Fix the function.')
                self.assertEqual(original,result)
                self.assertEqual([],notes)

    def test_empty_manifest_is_grounded_in_actual_source_definitions(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'consumer.py';path.write_text('from provider import helper\ndef consume(value): return helper(value)')
            result,notes=verified_local_manifest_symbols([{'path':str(path),'public_symbols':[],'requirement_ids':['R1']}],'Fix consumer.py.')
            self.assertEqual(['consume'],[row['name'] for row in result[0]['public_symbols']])
            self.assertTrue(result[0]['public_symbols'][0]['existing_declaration'])
            self.assertEqual(['R1'],result[0]['requirement_ids'])
            self.assertTrue(notes)
