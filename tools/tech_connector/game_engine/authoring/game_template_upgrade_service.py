"""Backward-compatible upgrades for authored starter-template scene data."""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Mapping


_FIRST_PERSON_VIEWMODEL_PIECES = (
    ("FirstPersonSleeveL", [-0.24, -0.26, 0.61], [0.10, 0.10, 0.56], [0.055, 0.075, 0.09], [-8.0, 0.0, -6.0]),
    ("FirstPersonSleeveR", [0.24, -0.26, 0.61], [0.10, 0.10, 0.56], [0.055, 0.075, 0.09], [-8.0, 0.0, 6.0]),
    ("FirstPersonHandL", [-0.24, -0.22, 0.96], [0.115, 0.095, 0.14], [0.52, 0.31, 0.22], [4.0, 0.0, -4.0]),
    ("FirstPersonHandR", [0.24, -0.22, 0.96], [0.115, 0.095, 0.14], [0.52, 0.31, 0.22], [4.0, 0.0, 4.0]),
)


def first_person_viewmodel_entities() -> list[dict[str, Any]]:
    """Return starter hands/sleeves attached to the authored runtime camera."""
    return [{
        "name": name, "role": "first_person_viewmodel",
        "transform": {"scale": deepcopy(scale)},
        "render": {
            "mesh": "builtin:cube", "base_color": deepcopy(color),
            "roughness": 0.62, "metallic": 0.0, "casts_shadow": False,
        },
        "attachment": {
            "parent": "RuntimeCamera", "position_offset": deepcopy(offset),
            "rotation_offset": deepcopy(rotation), "inherit_rotation": True,
        },
    } for name, offset, scale, color, rotation in _FIRST_PERSON_VIEWMODEL_PIECES]


def upgrade_template_metadata(metadata: dict[str, Any]) -> bool:
    """Upgrade older template worlds in memory while preserving user edits."""
    source = metadata.get("template_source")
    if not isinstance(source, Mapping) or (
        str(source.get("template_id") or ""), str(source.get("variant_id") or "")
    ) != ("first_person", "survival_horror"):
        return False
    world = metadata.get("runtime_world")
    if not isinstance(world, dict):
        return False
    entities = world.get("entities")
    if not isinstance(entities, list):
        return False
    existing_names = {
        str(entity.get("name") or "") for entity in entities if isinstance(entity, Mapping)
    }
    additions = [
        entity for entity in first_person_viewmodel_entities()
        if entity["name"] not in existing_names
    ]
    if not additions:
        return False
    entities.extend(additions)
    contract = world.get("template_contract")
    if isinstance(contract, dict):
        roles = contract.setdefault("required_entity_roles", [])
        if isinstance(roles, list) and "first_person_viewmodel" not in roles:
            roles.append("first_person_viewmodel")
    upgrades = metadata.setdefault("template_runtime_upgrades", [])
    if isinstance(upgrades, list) and "survival_horror_first_person_body_v1" not in upgrades:
        upgrades.append("survival_horror_first_person_body_v1")
    return True


__all__ = ["first_person_viewmodel_entities", "upgrade_template_metadata"]
