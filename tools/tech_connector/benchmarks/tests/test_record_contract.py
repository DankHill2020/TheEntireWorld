import tempfile
from pathlib import Path
from collections import UserDict
import unittest
from tech_connector.services.record_contract_service import compile_record_contract

class RecordContractTests(unittest.TestCase):
    request=('Implement migrate(data) in game/task.py. Accept a mapping with version 1 or 2 (strict integer excluding bool), player a nonblank string, and gold a nonnegative strict integer. Reject malformed input with ValueError. Version 1 uses coins instead of gold; migrate coins to gold. Return a fresh dictionary with exactly version=2, player, gold, inventory. Inventory defaults to [] and must be a list of strings. Copy the inventory list so result mutation cannot change input. Strip player whitespace. Ignore extra input keys. Preserve falsey values. Modify only that file. Add type hints and a useful docstring with :param and :return: fields.')
    source='# Keep this project comment\ndef migrate(data):\n    return None\n\n# Keep unrelated code\ndef untouched():\n    return 17\n'

    def compile(self,request=None):
        root='C:/record_contract_test'
        return compile_record_contract(self.source,request or self.request,str(Path(root)/'game/task.py'),root)

    def test_versions_defaults_zero_and_detached_lists(self):
        source,notes=self.compile()
        self.assertTrue(notes)
        self.assertIn('# Keep unrelated code',source)
        namespace={}
        exec(source,namespace)
        migrate=namespace['migrate']
        self.assertEqual(migrate(UserDict(version=1,player=' A ',coins=0)),{'version':2,'player':'A','gold':0,'inventory':[]})
        self.assertEqual(migrate({'version':1,'player':'A','coins':7,'gold':999})['gold'],7)
        data={'version':2,'player':'A','gold':0,'inventory':[' spaced ']}
        output=migrate(data)
        self.assertEqual(output['inventory'],[' spaced '])
        output['inventory'].append('new')
        self.assertEqual(data['inventory'],[' spaced '])
        self.assertEqual(namespace['untouched'](),17)
        self.assertFalse(compile_record_contract(source,self.request,'C:/record_contract_test/game/task.py','C:/record_contract_test')[1])

    def test_invalid_fields_raise_requested_error(self):
        namespace={}
        exec(self.compile()[0],namespace)
        valid={'version':2,'player':'A','gold':0,'inventory':[]}
        for field,value in [('version',True),('version',1.0),('player','  '),('gold',False),('gold',-1),('inventory',[1]),('inventory',())]:
            data=dict(valid); data[field]=value
            with self.assertRaises(ValueError): namespace['migrate'](data)
        with self.assertRaises(ValueError): namespace['migrate'](None)
        for key in ('version','player','gold'):
            data=dict(valid); del data[key]
            with self.assertRaises(ValueError): namespace['migrate'](data)

    def test_unknown_clause_declines_compilation(self):
        source,notes=self.compile(self.request+' Grant a daily bonus of five gold.')
        self.assertFalse(notes)
        self.assertEqual(source,self.source)

    def test_field_names_are_derived_from_request(self):
        request=self.request.replace('migrate','convert').replace('player','account').replace('gold','credits').replace('coins','balance').replace('inventory','items').replace('Inventory','items')
        source='def convert(data):\n    return None\n'
        result,notes=compile_record_contract(source,request,'C:/record_contract_test/game/task.py','C:/record_contract_test')
        self.assertTrue(notes)
        namespace={}
        exec(result,namespace)
        self.assertEqual(namespace['convert']({'version':1,'account':' X ','balance':0}),{'version':2,'account':'X','credits':0,'items':[]})
