import ast
import json
import os
import unittest
from unittest.mock import patch
from tech_connector.services.model_source_transport_service import normalize_model_source_layout


class ModelSourceTransportTests(unittest.TestCase):
    def test_escaped_layout_preserves_unicode_and_string_backslashes(self):
        source = r'def probe():\n    return ("héllo", r"C:\new\test", "\\n")'
        result = normalize_model_source_layout(source)
        namespace={}; exec(result, namespace)
        self.assertEqual(('héllo',r'C:\new\test','\\n'),namespace['probe']())
        self.assertEqual(ast.dump(ast.parse('def probe():\n    return ("héllo", r"C:\\new\\test", "\\\\n")')),ast.dump(ast.parse(result)))

    def test_valid_python_and_ambiguous_mixed_layout_are_not_changed(self):
        for source in ('def probe(): return "\\n"', 'def probe():\n    return "\\n"', r'def probe():\n    return "unterminated'):
            self.assertEqual(source,normalize_model_source_layout(source))

    def test_comment_boundaries_do_not_swallow_the_following_statement(self):
        source=r'def probe():\n    value=3 # explanatory text\n    return value'
        namespace={}; exec(normalize_model_source_layout(source),namespace)
        self.assertEqual(3,namespace['probe']())

    def test_code_and_reference_transports_share_the_same_bounded_repair(self):
        from tech_connector.services.code_source_envelope_service import unpack_code_source_envelope
        from tech_connector.services.executable_reference_service import parse_reference
        source=r'def probe(value):\n    return value'
        with patch.dict(os.environ,{'TECH_CONNECTOR_SOURCE_LAYOUT_NORMALIZATION':'1'}):
            result=unpack_code_source_envelope(json.dumps({'source':source}))
            parsed,errors=parse_reference(json.dumps({'source':source}),[('task.py','','def probe(value):\n    pass\n')],'probe',['Return the input.'])
        self.assertEqual([],errors)
        self.assertEqual(ast.dump(ast.parse(result)),ast.dump(ast.parse(parsed)))
