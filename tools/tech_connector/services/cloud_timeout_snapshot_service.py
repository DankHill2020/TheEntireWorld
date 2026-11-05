"""Freeze complete staged source and proofs after an interrupted native turn."""
from __future__ import annotations
import ast
from pathlib import Path

def timed_out_artifact_snapshot(root: Path, approved: set[Path], *, require_proof: bool = True) -> tuple[dict[Path,bytes],str]:
    """Return immutable bytes only for complete scoped Python with real test methods.

    :param root: Disposable agent workspace, never the user's project root.
    :param approved: Exact approved relative source paths.
    :return: Frozen bytes or a rejection reason; this does not accept a workflow.
    """
    snapshots={}; proof_methods=0
    try:
        for path in root.rglob('*'):
            if path.is_symlink():
                return {},'linked_staged_path'
            if not path.is_file():
                continue
            relative=path.relative_to(root)
            if {'__pycache__','.pytest_cache','.ruff_cache'}.intersection(relative.parts):
                continue
            proof=(len(relative.parts)==2 and relative.parts[0]=='_tc_validation'
                   and relative.name.startswith('test_') and relative.suffix=='.py')
            if relative not in approved and not proof:
                return {},'unexpected_staged_file'
            data=path.read_bytes()
            if path.suffix!='.py':
                return {},'non_python_artifact'
            tree=ast.parse(data.decode('utf-8'))
            if proof:
                proof_methods+=sum(isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef))
                    and node.name.startswith('test_') for node in ast.walk(tree))
            snapshots[relative]=data
    except (OSError,UnicodeError,SyntaxError):
        return {},'incomplete_or_unreadable_python'
    if not approved.issubset(snapshots):
        return {},'approved_source_missing'
    if require_proof and not proof_methods:
        return {},'no_executable_proof_methods'
    return snapshots,''
