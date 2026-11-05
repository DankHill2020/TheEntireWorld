import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from tech_connector.services.native_proof_command_service import native_proof_command

class StagedProofImportTests(unittest.TestCase):
    def test_staged_namespace_wins_over_external_regular_package(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);staged=root/'staged';external=root/'external'
            for base in (staged,external): (base/'shared_pkg').mkdir(parents=True)
            (staged/'shared_pkg/api.py').write_text('def value(): return 7\n')
            (external/'shared_pkg/__init__.py').write_text('')
            outside=external/'shared_pkg/api.py';outside.write_text('def value(): return 99\n')
            proof=staged/'_tc_validation';proof.mkdir()
            (proof/'test_value.py').write_text('import unittest\nfrom shared_pkg.api import value\nclass Proof(unittest.TestCase):\n def test_value(self): self.assertEqual(value(),7)\n')
            env={**os.environ,'PYTHONPATH':str(external)}
            run=subprocess.run(native_proof_command(sys.executable),cwd=staged,env=env,capture_output=True,text=True,timeout=10)
            self.assertEqual(run.returncode,0,run.stdout+run.stderr)
            self.assertIn('Ran 1 test',run.stderr)
            (staged/'shared_pkg/api.py').write_text('def value(): return 8\n')
            run=subprocess.run(native_proof_command(sys.executable),cwd=staged,env=env,capture_output=True,text=True,timeout=10)
            self.assertNotEqual(run.returncode,0)
            self.assertEqual(outside.read_text(),'def value(): return 99\n')
