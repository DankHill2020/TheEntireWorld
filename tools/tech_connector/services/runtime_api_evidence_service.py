"""Expose measured host-runtime capabilities to project-edit generation."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import platform
import sys
from uuid import uuid4


@lru_cache(maxsize=1)
def _relative_resolve_is_absolute() -> bool | None:
    """Probe nonexistent relative-path resolution without creating any files."""
    try:
        return Path('__tc_runtime_probe_' + uuid4().hex).resolve(strict=False).is_absolute()
    except OSError:
        return None


def runtime_api_evidence(request: str = '') -> dict[str, object]:
    """Return measured runtime facts, never a benchmark solution or expected value.

    :param request: Original request used only to select relevant API notes.
    :return: Version/platform evidence and any applicable measured compatibility gap.
    """
    evidence: dict[str, object] = {'python': platform.python_version(), 'platform': sys.platform}
    if any(term in request.casefold() for term in ('path', 'project_root', 'directory', 'folder')):
        absolute = _relative_resolve_is_absolute()
        evidence['pathlib_nonexistent_relative_resolve_is_absolute'] = absolute
        if absolute is False:
            evidence['pathlib_compatibility'] = (
                'On this measured runtime, Path(relative_nonexistent).resolve(strict=False) '
                'can remain relative. Do not assume resolve alone produces an absolute path; '
                'establish an absolute path before resolution and containment comparisons.'
            )
    return evidence
