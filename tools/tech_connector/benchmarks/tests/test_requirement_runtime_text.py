import re
import unittest
from tech_connector.services.requirement_runtime_text_service import runtime_requirement_text

class RuntimeTextTests(unittest.TestCase):
    def test_documentation_labels_do_not_invent_execution(self):
        text='add useful type hints and :param and :return: docstrings'
        cleaned=runtime_requirement_text(text)
        self.assertNotRegex(cleaned, r"\breturn\b")
        self.assertEqual(text, 'add useful type hints and :param and :return: docstrings')

    def test_mixed_clauses_keep_real_runtime_obligations(self):
        for text in ('add :return: docs and return the integer sum', 'add :raises: documentation and raise ValueError for None', 'Return the tuple; add useful docstrings'):
            self.assertRegex(runtime_requirement_text(text),r"(?i)\b(return|raise)\b")

    def test_ordinary_colons_do_not_erase_runtime_prose(self):
        self.assertIn('return', runtime_requirement_text('must: return False'))
