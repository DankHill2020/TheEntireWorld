import unittest
from tech_connector.services.literal_context_echo_service import normalize_literal_context_echo
from tech_connector.services.reference_interface_service import reference_signature_audit

class LiteralContextEchoTests(unittest.TestCase):
    def test_only_exact_evidenced_echo_is_trimmed(self):
        source='LIMIT=100\ndef probe(value): return min(value,LIMIT)'
        result,changed=normalize_literal_context_echo(source,'probe',['module.py: LIMIT=100; probe(value)'])
        self.assertTrue(changed);self.assertTrue(result.startswith('def probe('))
        namespace={'LIMIT':100};exec(result,namespace);self.assertEqual(100,namespace['probe'](200))
        for bad in [source.replace('100','0'),source.replace('100','load()'),source+'\ndef other(): return 0',source.replace('LIMIT','NEW')]:
            self.assertEqual((bad,False),normalize_literal_context_echo(bad,'probe',['module.py: LIMIT=100; probe(value)']))
        self.assertEqual((source,False),normalize_literal_context_echo(source,'probe',[]))
    def test_signature_evidence_ignores_annotations_but_retains_parameters(self):
        files=[('module.py','','def probe(value: object, strict=True) -> object: return SECRET_BODY')]
        audit=reference_signature_audit('def probe(value: int, strict=True) -> int: return value',files,'probe')
        self.assertTrue(audit['verified']);self.assertTrue(audit['parameter_shape_matches'])
        self.assertFalse(reference_signature_audit('def probe(value, strict=False): return value',files,'probe')['parameter_shape_matches'])
        self.assertFalse(reference_signature_audit('def probe(other, strict=True): return other',files,'probe')['parameter_shape_matches'])
        self.assertNotIn('SECRET_BODY',str(audit))
