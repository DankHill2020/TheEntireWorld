"""Freeze complete staged source and proofs after an interrupted native turn."""
from __future__ import annotations
import ast
from pathlib import Path



class StagedScopeError(ValueError):
    """A staged artifact is not part of the approved edit or proof."""


def checked_staged_proofs(root: Path, approved: set[Path]) -> set[Path]:
    """Validate every staged source before reading it, including after test-only repair."""
    if root.is_symlink() or root.resolve() != root:
        raise StagedScopeError("linked_staged_path")
    found = set()
    proofs = set()
    pending = [root]
    while pending:
        for path in pending.pop().iterdir():
            if path.is_symlink() or path.resolve() != path:
                raise StagedScopeError("linked_staged_path")
            if path.is_dir():
                pending.append(path)
                continue
            if not path.is_file() or path.stat().st_nlink != 1:
                raise StagedScopeError("linked_staged_path")
            relative = path.relative_to(root)
            if relative in approved:
                found.add(relative)
            elif (len(relative.parts) == 2 and relative.parts[0] == "_tc_validation"
                  and relative.name.startswith("test_") and relative.suffix == ".py"):
                proofs.add(relative)
            elif not {"__pycache__", ".pytest_cache", ".ruff_cache"}.intersection(relative.parts):
                raise StagedScopeError("unexpected_staged_file")
    if found != approved:
        raise StagedScopeError("approved_source_missing")
    return proofs


def timed_out_artifact_snapshot(root: Path, approved: set[Path], *, require_proof: bool = True) -> tuple[dict[Path,bytes],str]:
    """Return immutable bytes only for complete scoped Python with real test methods.

    :param root: Disposable agent workspace, never the user's project root.
    :param approved: Exact approved relative source paths.
    :return: Frozen bytes or a rejection reason; this does not accept a workflow.
    """
    snapshots={}; proof_methods=0
    try:
        proofs = checked_staged_proofs(root, approved)
        for relative in approved | proofs:
            path = root / relative
            data=path.read_bytes()
            if path.suffix!='.py':
                return {},'non_python_artifact'
            tree=ast.parse(data.decode('utf-8'))
            if relative in proofs:
                proof_methods+=sum(isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef))
                    and node.name.startswith('test_') for node in ast.walk(tree))
            snapshots[relative]=data
    except StagedScopeError as exc:
        return {}, str(exc)
    except (OSError,UnicodeError,SyntaxError):
        return {},'incomplete_or_unreadable_python'
    if require_proof and not proof_methods:
        return {},'no_executable_proof_methods'
    return snapshots,''
