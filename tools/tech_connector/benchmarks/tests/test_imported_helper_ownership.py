"""Check caller ownership from source imports, without supplying implementations."""
from pathlib import Path
import ast
import tempfile
import unittest

from tech_connector.services.proof_collaborator_service import imported_helper_consumer_owner, imported_helper_shadow_error, evidenced_original_project_imports
from tech_connector.services.repair_prompt_enforcement_service import _algorithmic_repair_guidance


class ImportedHelperOwnershipTests(unittest.TestCase):
    def test_repair_context_recovers_only_still_verified_original_project_imports(self):
        files = [('assets/provider.py','','def order(graph):\n    return graph\n'),
                 ('assets/consumer.py','from assets.provider import order\nfrom external import invented\n',
                  'def publish(graph):\n    return graph\n')]
        self.assertEqual(evidenced_original_project_imports('assets/consumer.py',files),
                         ['from assets.provider import order'])
        files[0] = ('assets/provider.py','','def renamed(graph):\n    return graph\n')
        self.assertEqual(evidenced_original_project_imports('assets/consumer.py',files),[])

    def test_copied_helper_cannot_stand_in_for_import(self):
        original = 'from assets.dependencies import order\ndef publish(graph):\n    return order(graph)\n'
        copied = ast.parse('def publish(graph):\n    def order(graph):\n        return graph\n    return order(graph)\n')
        clause = 'Use the imported order helper'
        self.assertIn('local declaration shadows', imported_helper_shadow_error(copied,copied.body[0],original,clause))
        valid = ast.parse(original)
        self.assertEqual(imported_helper_shadow_error(valid,valid.body[1],original,clause),'')
        relative = ast.parse('from .dependencies import order\ndef publish(graph):\n    return order(graph)\n')
        self.assertEqual(imported_helper_shadow_error(relative,relative.body[1],original,clause),'')
        self.assertEqual(imported_helper_shadow_error(copied,copied.body[0],original,'Return a list'),'')
        separate = ast.parse('from assets.dependencies import order\ndef publish(graph):\n    def other():\n        def order(value):\n            return value\n        return order(1)\n    return order(graph)\n')
        self.assertEqual(imported_helper_shadow_error(separate,separate.body[1],original,clause),'')
        renamed = ast.parse('def publish(graph):\n    def copied_order(value):\n        return value\n    return copied_order(graph)\n')
        self.assertIn('no call through', imported_helper_shadow_error(renamed,renamed.body[0],original,clause))
        qualified = ast.parse('import assets.dependencies as deps\ndef publish(graph):\n    return deps.order(graph)\n')
        self.assertEqual(imported_helper_shadow_error(qualified,qualified.body[1],original,clause),'')

    def test_import_usage_belongs_to_consumer(self):
        with tempfile.TemporaryDirectory() as folder:
            provider = Path(folder) / 'provider.py'
            consumer = Path(folder) / 'consumer.py'
            provider.write_text('def order(graph):\n    return graph\n', encoding='utf-8')
            consumer.write_text('from provider import order\ndef publish(graph):\n    return graph\n', encoding='utf-8')
            rows = [dict(path=str(provider), kind='function', owner='order', declaration_id='provider'),
                    dict(path=str(consumer), kind='function', owner='publish', declaration_id='consumer')]
            self.assertEqual(imported_helper_consumer_owner('Use the imported order helper', rows), 'consumer')
            self.assertEqual(imported_helper_consumer_owner('Implement order(graph)', rows), '')
            rows.append(dict(path=str(consumer), kind='function', owner='other', declaration_id='other'))
            self.assertEqual(imported_helper_consumer_owner('Use the imported order helper', rows), '')

    def test_dfs_guidance_distinguishes_cycle_from_shared_dependency(self):
        guidance = _algorithmic_repair_guidance([
            'Depth-first traversal preserving dependency order; reject reachable cycles.'])
        self.assertIn('active-path', guidance)
        self.assertIn('completed', guidance)
        self.assertNotIn('ready = sorted', guidance)
        self.assertNotIn('active-path', _algorithmic_repair_guidance(['Return sorted names.']))


if __name__ == '__main__':
    unittest.main()
