"""Pure helpers for combining detected and artist-authored rig mappings."""

from __future__ import annotations

import copy
from typing import Any, Mapping


def _has_mapping_value(value: Any) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, set)):
        return any(_has_mapping_value(item) for item in value)
    if isinstance(value, Mapping):
        return any(_has_mapping_value(item) for item in value.values())
    return value is not None


def merge_missing_mapping_values(
    authored: Mapping[str, Any] | None,
    detected: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Return a mapping that preserves authored values and fills its gaps.

    Both HIK body maps and face maps contain nested dictionaries and a mixture
    of single ``joint`` and plural ``joints`` entries.  This recursive merge
    keeps every non-empty artist/UI choice while copying detected values only
    into empty or absent leaves.
    """
    result: dict[str, Any] = copy.deepcopy(dict(authored or {}))
    for key, detected_value in dict(detected or {}).items():
        if key not in result:
            result[key] = copy.deepcopy(detected_value)
            continue
        authored_value = result[key]
        if isinstance(authored_value, Mapping) and isinstance(detected_value, Mapping):
            result[key] = merge_missing_mapping_values(authored_value, detected_value)
        elif not _has_mapping_value(authored_value):
            result[key] = copy.deepcopy(detected_value)
    return result


def overlay_authored_mapping_values(
    detected: dict[str, Any],
    authored: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Overlay authored values in-place while retaining detected gaps.

    The in-place form lets static pipeline analysis retain the original
    ``create_rig_mapping`` producer relationship; this UI-state preservation
    helper is implementation detail rather than a visible workflow step.
    """
    merged = merge_missing_mapping_values(authored, detected)
    detected.clear()
    detected.update(merged)
    return detected


__all__ = ["merge_missing_mapping_values", "overlay_authored_mapping_values"]
