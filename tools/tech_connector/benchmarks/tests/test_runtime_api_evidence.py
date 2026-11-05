import unittest
from unittest.mock import patch
from tech_connector.services.runtime_api_evidence_service import runtime_api_evidence


class RuntimeApiEvidenceTests(unittest.TestCase):
    def test_path_notes_follow_the_measured_capability(self):
        with patch('tech_connector.services.runtime_api_evidence_service._relative_resolve_is_absolute',return_value=False):
            info=runtime_api_evidence('Normalize project_root and export paths.')
        self.assertFalse(info['pathlib_nonexistent_relative_resolve_is_absolute'])
        self.assertIn('establish an absolute path',info['pathlib_compatibility'])
        with patch('tech_connector.services.runtime_api_evidence_service._relative_resolve_is_absolute',return_value=True):
            self.assertNotIn('pathlib_compatibility',runtime_api_evidence('Normalize paths.'))

    def test_unrelated_requests_do_not_probe_filesystem_apis(self):
        with patch('tech_connector.services.runtime_api_evidence_service._relative_resolve_is_absolute') as probe:
            info=runtime_api_evidence('Implement an inventory transaction.')
        probe.assert_not_called()
        self.assertIn('python',info)
        self.assertIn('platform',info)

    def test_reference_path_metadata_is_allowed_but_file_contents_are_not(self):
        from tech_connector.services.executable_reference_service import parse_reference
        files=[('task.py','','def normalize(root):\n    pass\n')]
        header='from pathlib import Path\ndef normalize(root):\n'
        good=header+'    return Path(root).absolute().resolve()\n'
        _,errors=parse_reference(good,files,'normalize',['Return a resolved path.'])
        self.assertEqual([],errors)
        for expression in ('Path(root).read_text()', 'Path(root).write_text("changed")', 'getattr(Path(root), "read_bytes")()', 'Path(root).replace("other")'):
            _,errors=parse_reference(header+'    return '+expression+'\n',files,'normalize',['Return a resolved path.'])
            self.assertTrue(any('file contents' in error for error in errors),errors)
        _,errors=parse_reference('from pathlib import os\ndef normalize(root):\n    return root\n',files,'normalize',['Return a resolved path.'])
        self.assertTrue(errors)
        _,errors=parse_reference('import pathlib\ndef normalize(root):\n    return pathlib.os.getcwd()\n',files,'normalize',['Return a resolved path.'])
        self.assertTrue(errors)
