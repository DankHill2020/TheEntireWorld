"""Explicit local model-role selection from writable edit scope."""
from __future__ import annotations
import os
from typing import Any,Mapping

def local_edit_model(primary: str, settings: Mapping[str,Any], manifest: list[dict[str,Any]]) -> str:
    """Choose an explicitly configured local multi-file role without changing cloud routing.

    :param primary: Existing request model.
    :param settings: Request settings; saved preferences are not mutated.
    :param manifest: Approved writable file records, excluding read-only dependencies.
    :return: Configured local role for multiple Python targets, or the primary model.
    """
    if settings.get('model_source_mode')!='local_only':return primary
    configured=str(settings.get('local_multifile_code_model') or os.environ.get('TECH_CONNECTOR_EXPERIMENTAL_MULTIFILE_MODEL') or '').strip()
    if not configured.startswith('ollama:'):return primary
    paths={str(item.get('path') or '').replace(chr(92),'/').casefold() for item in manifest if not item.get('is_test') and str(item.get('path') or '').endswith('.py')}
    return configured.removeprefix('ollama:') if len(paths)>1 else primary
