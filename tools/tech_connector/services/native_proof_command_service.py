"""Execute cloud proofs against staged packages, including namespace packages."""
from __future__ import annotations

def native_proof_command(executable: str) -> list[str]:
    """Build an isolated-process test command preferring the staged project.

    :param executable: Existing Python interpreter used by normal proof execution.
    :return: Direct argument vector; no shell or generated expected values.
    """
    program = '''import importlib.abc
import importlib.machinery
import os
import sys
import unittest
root = os.getcwd()
# Fresh bytecode for every candidate, even when same-size edits share an mtime.
sys.dont_write_bytecode = True
sys.pycache_prefix = os.path.join(root, '_tc_unwritten_proof_bytecode')
sys.path.insert(0, root)
class StagedFirst(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if path is None and '.' not in fullname:
            return importlib.machinery.PathFinder.find_spec(fullname, [root])
        return None
sys.meta_path.insert(0, StagedFirst())
suite = unittest.defaultTestLoader.discover('_tc_validation', pattern='test_*.py')
result = unittest.TextTestRunner(verbosity=1).run(suite)
raise SystemExit(0 if result.wasSuccessful() else 1)
'''
    return [executable, '-c', program]
