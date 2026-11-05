import ast
import unittest
from tech_connector.services.repair_dependency_order_service import order_selected_repairs,expand_proof_dependency_paths
from tech_connector.services.ordered_reference_validation_service import unordered_reference_output_error
from tech_connector.services.project_edit_workflow_part_07 import _requirement_source_hash


class RepairDependencyOrderTests(unittest.TestCase):
    files=[('/project/pkg/core.py','','def helper(x): return x*2'),
           ('/project/pkg/client.py','','from pkg.core import helper as double\ndef run(x): return double(x)'),
           ('/project/unrelated.py','','def other(x): return x')]
    def targets(self):
        return [{'path':'/project/pkg/client.py','symbol':'run'},
                {'path':'/project/pkg/core.py','symbol':'helper'}]

    def test_selected_failing_helper_precedes_caller(self):
        ordered,providers=order_selected_repairs(self.targets(),self.files)
        self.assertEqual([item['symbol'] for item in ordered],['helper','run'])
        self.assertEqual(providers,{('/project/pkg/core.py','helper')})

    def test_unselected_helper_is_never_added(self):
        target=self.targets()[:1]
        ordered,providers=order_selected_repairs(target,self.files)
        self.assertEqual(ordered,target)
        self.assertFalse(providers)

    def test_relative_and_qualified_imports_are_resolved(self):
        for code in ['from .core import helper as double\ndef run(x): return double(x)',
                     'import pkg.core as lib\ndef run(x): return lib.helper(x)',
                     'from pkg import core as lib\ndef run(x): return lib.helper(x)']:
            files=[self.files[0],('/project/pkg/client.py','',code)]
            ordered,_=order_selected_repairs(self.targets(),files)
            self.assertEqual(ordered[0]['symbol'],'helper')

    def test_import_cycle_retains_all_selected_owners(self):
        files=[('/project/a.py','','from b import second\ndef first(): return second()'),
               ('/project/b.py','','from a import first\ndef second(): return first()')]
        targets=[{'path':path,'symbol':name} for path,name in [('/project/a.py','first'),('/project/b.py','second')]]
        ordered,_=order_selected_repairs(targets,files)
        self.assertEqual(ordered,targets)

    def test_caller_proof_hash_tracks_helper_but_not_unrelated_file(self):
        plan={'chunks':[{'path':'/project/pkg/client.py','requirement_ids':['R1']}]}
        original=_requirement_source_hash('R1',implementation_plan=plan,generated_files=self.files)
        changed=list(self.files); path,before,_=changed[0]; changed[0]=(path,before,'def helper(x): return x*3')
        self.assertNotEqual(original,_requirement_source_hash('R1',implementation_plan=plan,generated_files=changed))
        changed=list(self.files); path,before,_=changed[2]; changed[2]=(path,before,'def other(x): return x+1')
        self.assertEqual(original,_requirement_source_hash('R1',implementation_plan=plan,generated_files=changed))

    def test_import_dependency_expansion_is_transitive(self):
        files=[('/project/a.py','','from b import second'),('/project/b.py','','from c import third'),('/project/c.py','','def third(): return 1')]
        self.assertEqual(expand_proof_dependency_paths(files,{'/project/a.py'}),{path for path,_,_ in files})


class OrderedReferenceTests(unittest.TestCase):
    def check(self,body,requirement='Return a tuple preserving the input order'):
        return unordered_reference_output_error(ast.parse(body),'collect',[requirement])

    def test_set_conversion_cannot_prove_stable_order(self):
        self.assertIn('unordered',self.check('def collect(items):\n visited=set(items)\n return tuple(visited)'))

    def test_set_membership_with_ordered_result_is_allowed(self):
        self.assertFalse(self.check('def collect(items):\n visited=set()\n result=[]\n for item in items:\n  if item not in visited: result.append(item); visited.add(item)\n return tuple(result)'))

    def test_explicit_order_recovery_is_not_rejected(self):
        self.assertFalse(self.check('def collect(items):\n visited=set(items)\n return tuple(sorted(visited,key=items.index))'))

    def test_unrequested_lexical_sort_does_not_preserve_input_order(self):
        self.assertIn('unordered',self.check('def collect(items):\n visited=set(items)\n return tuple(sorted(visited))'))

    def test_unordered_contract_is_not_rejected(self):
        self.assertFalse(self.check('def collect(items): return set(items)','Return unique items'))
