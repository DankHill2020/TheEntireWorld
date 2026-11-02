"""Editor/runtime participation rules for unified DCC and engine authoring.

The editor may display live source references and authoring helpers beside TC
assets.  Play and package builds must consume only runtime-ready TC content.
This module keeps that boundary deterministic and independent of UI visibility.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Mapping


EDITOR_ONLY_KINDS = frozenset({
    "control", "controller", "rig_control", "guide", "helper", "manipulator",
    "construction_history", "constraint_handle", "debug", "diagnostic",
})


def runtime_participation(entity: Mapping[str, Any] | None) -> dict[str, Any]:
    """Resolve one actor's editor/play/build participation without guessing from visibility."""
    row = dict(entity or {})
    policy = dict(row.get("participation") or {})
    instance = dict(row.get("asset_instance") or {})
    source_link = dict(row.get("source_link") or row.get("dcc_source") or {})
    kind = str(
        row.get("authoring_kind") or row.get("role") or row.get("object_type") or row.get("type") or ""
    ).casefold()
    type_id = str(instance.get("type_id") or row.get("type_id") or "")
    asset_id = str(instance.get("asset_id") or row.get("asset_id") or "")
    source = str(instance.get("source") or row.get("source") or "")

    explicit_play = policy.get("play")
    editor_only = bool(row.get("editor_only", False) or policy.get("editor_only", False))
    helper = bool(row.get("authoring_helper", False) or kind in EDITOR_ONLY_KINDS)
    external_reference = bool(
        row.get("source_reference", False)
        or policy.get("source_reference", False)
        or (source_link and str(source_link.get("provider") or "tech_connector").casefold() not in {"", "tech_connector", "tc"})
    )
    tc_asset = bool(type_id.startswith("tc.") and (asset_id or source.startswith("builtin:")))
    native_engine_actor = bool(type_id.startswith("tc.") and source.startswith("builtin:"))

    if explicit_play is not None:
        playable = bool(explicit_play)
        reason = str(policy.get("reason") or ("explicit_runtime" if playable else "explicit_editor_only"))
    elif editor_only or helper:
        playable = False
        reason = "authoring_helper" if helper else "editor_only"
    elif external_reference and not tc_asset:
        playable = False
        reason = "external_source_reference"
    else:
        # Existing authored runtime entities predate participation metadata and
        # remain playable. Live DCC objects are not runtime entities unless they
        # are deliberately promoted to a TC asset.
        playable = bool(tc_asset or native_engine_actor or not source_link)
        reason = "tc_asset" if tc_asset else "engine_actor" if playable else "external_source_reference"

    return {
        "editor": bool(policy.get("editor", True)),
        "play": playable,
        "build": bool(policy.get("build", playable)) and playable,
        "reason": reason,
        "tc_asset": tc_asset,
        "external_reference": external_reference,
    }


def runtime_entity_copy(entity: Mapping[str, Any]) -> dict[str, Any] | None:
    """Return the isolated PIE form of an entity, or ``None`` when editor-only."""
    policy = runtime_participation(entity)
    if not policy["play"]:
        return None
    result = deepcopy(dict(entity))
    components = []
    for component in result.get("components") or ():
        if not isinstance(component, Mapping):
            continue
        component_policy = runtime_participation(component)
        if component_policy["play"]:
            components.append(dict(component))
    if "components" in result:
        result["components"] = components
    for key in (
        "participation", "editor_only", "authoring_helper", "authoring_kind",
        "source_reference", "editor_locked", "editor_folder", "editor_notes",
    ):
        result.pop(key, None)
    return result


def runtime_participation_audit(entities: list[Any] | tuple[Any, ...]) -> dict[str, Any]:
    included: list[str] = []
    excluded: list[dict[str, str]] = []
    for index, entity in enumerate(entities or ()):
        if not isinstance(entity, Mapping):
            continue
        name = str(entity.get("name") or entity.get("entity_id") or f"Entity {index + 1}")
        policy = runtime_participation(entity)
        if policy["play"]:
            included.append(name)
        else:
            excluded.append({"name": name, "reason": str(policy["reason"])})
    return {"included": included, "excluded": excluded, "included_count": len(included), "excluded_count": len(excluded)}


__all__ = ["runtime_entity_copy", "runtime_participation", "runtime_participation_audit"]
