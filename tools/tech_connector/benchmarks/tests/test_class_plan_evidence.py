import copy
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from tech_connector.services.class_plan_evidence_service import explicit_constructor_interface, overlay_constructor_interface, resolve_single_class_plan


class ClassPlanEvidenceTests(unittest.TestCase):
    def test_constructor_interface_is_literal_and_does_not_copy_old_defaults(self):
        with patch.dict(os.environ,{'TECH_CONNECTOR_SINGLE_CLASS_PLAN_EVIDENCE':'1'}):
            signature=explicit_constructor_interface('Cache','Cache(capacity, ttl_seconds, clock=time.monotonic) must preserve falsey values.')
            self.assertEqual('def __init__(self, capacity, ttl_seconds, clock=time.monotonic) -> None',signature)
            self.assertEqual('',explicit_constructor_interface('Cache','For example Cache(2, 5) must work.'))
            self.assertEqual('',explicit_constructor_interface('Cache','Call Cache(value) before proceeding.'))
            signatures=overlay_constructor_interface(['def __init__(self,capacity=16)','def get(self,key)'],'Cache','Cache(capacity, ttl_seconds) must reject invalid input.')
        self.assertEqual(['def __init__(self, capacity, ttl_seconds) -> None','def get(self,key)'],signatures)

    def fixture(self,extra=''):
        folder=tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        path=Path(folder.name)/'cache.py'
        path.write_text('class Cache:\n    def put(self,key,value): pass\n'+extra,encoding='utf-8')
        manifest=[{'path':str(path),'absolute_path':str(path),'public_symbols':[{'name':'Cache','kind':'class','qualified_name':'Cache','existing_declaration':True}], 'requirement_ids':['R1','R2','R3']}]
        ledger=[{'id':'R1','text':'Repair '+str(path)+' and modify only that file.'},
                {'id':'R2','text':'Cache must provide thread-safe put(key,value).'},
                {'id':'R3','text':'Preserve falsey values.'}]
        return path,manifest,ledger

    def test_single_class_ownership_keeps_each_original_clause(self):
        path,manifest,ledger=self.fixture(); before=copy.deepcopy(ledger)
        unresolved=[{**row,'path':str(path)} for row in ledger]
        with patch.dict(os.environ,{'TECH_CONNECTOR_SINGLE_CLASS_PLAN_EVIDENCE':'1'}):
            assignments,remaining=resolve_single_class_plan(manifest,ledger,unresolved)
        self.assertEqual([],remaining)
        self.assertEqual(['R1','R2','R3'],[a['requirement_id'] for a in assignments])
        self.assertEqual('structure',assignments[0]['semantic_role'])
        self.assertEqual(['D1_MODULE'],assignments[0]['declaration_ids'])
        self.assertEqual(['D1_1'],assignments[2]['declaration_ids'])
        self.assertEqual(before,ledger)

    def test_multiple_owners_and_explicit_module_behavior_keep_reasoning_path(self):
        path,manifest,ledger=self.fixture('\ndef helper(): pass\n')
        unresolved=[{**ledger[2],'path':str(path)}]
        with patch.dict(os.environ,{'TECH_CONNECTOR_SINGLE_CLASS_PLAN_EVIDENCE':'1'}):
            self.assertEqual(([],unresolved),resolve_single_class_plan(manifest,ledger,unresolved))
        path,manifest,ledger=self.fixture()
        unresolved=[{'id':'R3','text':'Add a module-level entry point.','path':str(path)}]
        with patch.dict(os.environ,{'TECH_CONNECTOR_SINGLE_CLASS_PLAN_EVIDENCE':'1'}):
            self.assertEqual(([],unresolved),resolve_single_class_plan(manifest,ledger,unresolved))

    def test_default_shortcut_and_explicit_off_switch(self):
        path,manifest,ledger=self.fixture()
        unresolved=[{**row,'path':str(path)} for row in ledger]
        before=path.read_bytes()
        with patch.dict(os.environ):
            os.environ.pop('TECH_CONNECTOR_SINGLE_CLASS_PLAN_EVIDENCE',None)
            assignments,remaining=resolve_single_class_plan(manifest,ledger,unresolved)
            self.assertEqual(len(assignments),len(ledger))
            self.assertEqual(remaining,[])
        with patch.dict(os.environ,{'TECH_CONNECTOR_SINGLE_CLASS_PLAN_EVIDENCE':'0'}):
            self.assertEqual(([],unresolved),resolve_single_class_plan(manifest,ledger,unresolved))
        self.assertEqual(path.read_bytes(),before)

    def test_existing_source_is_unchanged_when_constructor_metadata_is_updated(self):
        from tech_connector.services.project_edit_agent_part_04 import _reconcile_existing_explicit_symbols
        path,manifest,ledger=self.fixture(); before=path.read_bytes()
        request='Cache(capacity, ttl_seconds, clock=time.monotonic) must provide put(key,value).'
        with patch.dict(os.environ,{'TECH_CONNECTOR_SINGLE_CLASS_PLAN_EVIDENCE':'1'}):
            symbols=_reconcile_existing_explicit_symbols(manifest[0],request)
        cache=next(s for s in symbols if s['name']=='Cache')
        self.assertIn('def __init__(self, capacity, ttl_seconds, clock=time.monotonic) -> None',cache['inferred_callable_signatures'])
        self.assertIn('def put(self, key, value)',cache['inferred_callable_signatures'])
        self.assertEqual(before,path.read_bytes())
