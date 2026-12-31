"""Complete missing staged cloud proofs without regenerating approved source."""
from __future__ import annotations

from pathlib import Path
import subprocess
import time
from typing import Any, Callable


def repair_missing_cloud_proofs(staged_root: Path, allowed: set[Path], command: list[str],
                                environment: dict[str, str], request: str, timeout: int,
                                invoke: Callable[..., Any], completed_turn: Callable[[str], bool],
                                usage: Callable[[str], dict[str, int]]) -> dict[str, Any]:
    """Allow one test-only model call; reject any approved-source modification.

    :param staged_root: Disposable candidate workspace.
    :param allowed: Already approved relative source paths.
    :param command: Existing authenticated agent command.
    :param environment: Existing provider environment; no login state changes.
    :param request: Original behavior contract, without hidden tests or outputs.
    :param timeout: Existing per-call ceiling.
    :param invoke: Subprocess runner supplied by the official caller.
    :param completed_turn: Existing terminal-event verifier.
    :param usage: Existing actual-token counter extractor.
    :return: Recorded bounded repair outcome; passing tests remain a separate gate.
    """
    from .cloud_timeout_snapshot_service import checked_staged_proofs

    checked_staged_proofs(staged_root, allowed)
    snapshots = {relative: (staged_root/relative).read_bytes() for relative in allowed}
    prompt = (
        'The preceding edit turn changed the approved Python sources but omitted the REQUIRED '
        'automated behavioral proof. Keep EVERY existing file unchanged. Create only focused '
        'unittest files under _tc_validation/test_*.py. Import the staged APIs, assert the original '
        'requested behavior with valid, invalid and boundary inputs, and run these tests. '
        'Do not change production to fit tests, do not access the network or live DCC hosts, '
        'and do not create other artifacts. This is one test-only completion step. '
        'Source files to exercise:\n' + '\n'.join(sorted(p.as_posix() for p in allowed))
        + '\nOriginal request:\n' + request
    )
    started = time.perf_counter()
    details: dict[str, Any] = {'stage': 'codex_missing_proof_repair', 'test_only': True}
    result = invoke(command, input=prompt, capture_output=True, text=True, encoding='utf-8',
                    errors='replace', timeout=max(1, min(timeout, 45)), cwd=staged_root,
                    env=environment, check=False,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    details.update(elapsed_ms=(time.perf_counter()-started)*1000,
                   inference=usage(result.stdout), exit_code=result.returncode)
    checked_staged_proofs(staged_root, allowed)
    changed = any((staged_root / path).read_bytes() != data for path, data in snapshots.items())
    details['source_unchanged'] = not changed
    details['ok'] = not changed and result.returncode == 0 and completed_turn(result.stdout)
    if not details['ok']:
        details['failure_reason'] = 'test_only_repair_changed_source' if changed else 'test_only_turn_incomplete'
    return details


def remaining_cloud_preview(workflow: Any) -> Any:
    """Prevent the generation phase repeating an already rejected cached preview."""
    from tech_connector.services.project_edit_codex_preview_service import try_codex_cloud_preview
    prior = getattr(workflow, '_cached_codex_failure_timings', None)
    if prior:
        workflow.timings.extend(prior)
        workflow.timings.append({'stage': 'codex_duplicate_preview_skipped',
                                 'model': 'deterministic', 'model_call_skipped': True,
                                 'reason': 'Exact approved preview already attempted in this request.'})
        return None
    return try_codex_cloud_preview(workflow)
