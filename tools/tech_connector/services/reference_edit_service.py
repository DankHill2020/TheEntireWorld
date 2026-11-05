"""Apply model-authored snippet edits to an independent reference."""
from __future__ import annotations
from tech_connector.services.literal_source_edit_service import apply_literal_source_edits


def apply_reference_edits(source: str, response: str) -> tuple[str,list[str]]:
    """Repair the provided reference without touching the production candidate.

    :param source: Current independent reference source.
    :param response: Model-selected exact snippet replacements.
    :return: Updated source or the original and edit errors.
    """
    return apply_literal_source_edits(source,response)
