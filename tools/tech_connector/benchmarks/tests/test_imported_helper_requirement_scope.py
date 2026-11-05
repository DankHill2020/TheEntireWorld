"""Using an imported callee must not reset the consumer file's requirement scope."""
import unittest
from tech_connector.services.project_edit_agent_part_01 import extract_project_edit_artifact_requirements

class ImportedHelperRequirementScopeTests(unittest.TestCase):
    def test_imported_helper_usage_and_continuations_remain_in_consumer_file(self):
        prompt='In helpers.py implement transform(value): return value. In consumer.py implement collect(values): accept entries. Use the imported transform helper for every entry, validate all entries, and return a tuple of names.'
        rows=extract_project_edit_artifact_requirements(prompt)
        for fragment in ['Use the imported transform helper','validate all entries','return a tuple of names']:
            matches=[r for r in rows if fragment.casefold() in r['source_span'].casefold()]
            self.assertEqual(1,len(matches))
            self.assertTrue(matches[0]['text'].startswith('In consumer.py '),matches[0])
            self.assertFalse(matches[0]['source_span'].startswith('In consumer.py '))
    def test_project_wide_use_only_rule_still_resets_local_context(self):
        rows=extract_project_edit_artifact_requirements('In consumer.py implement collect(values): return values. Use only the standard library. Validate all entries.')
        row=next(r for r in rows if r['source_span']=='Validate all entries')
        self.assertEqual('Validate all entries',row['text'])

    def test_rough_import_usage_without_helper_noun_keeps_consumer_context(self):
        rows=extract_project_edit_artifact_requirements('In consumer.py implement collect(values): accept entries. use the imported transform for every entry, validate all entries and return selected names.')
        for fragment in ['use the imported transform','validate all entries','return selected names']:
            row=next(r for r in rows if fragment in r['source_span'])
            self.assertTrue(row['text'].startswith('In consumer.py '),row)
