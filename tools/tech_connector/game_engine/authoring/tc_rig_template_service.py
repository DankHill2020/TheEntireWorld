"""Versioned TC-native skeleton template loading."""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path
import re
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from tech_connector.game_engine.scene.federated_scene_service import EditableRigGraph


IDENTITY_MATRIX = (
    1.0, 0.0, 0.0, 0.0,
    0.0, 1.0, 0.0, 0.0,
    0.0, 0.0, 1.0, 0.0,
    0.0, 0.0, 0.0, 1.0,
)


TC_RIG_TEMPLATE_SCHEMA = "tech_connector.rig_template.v1"
DEFAULT_TC_BIPED_TEMPLATE = str(
    Path(__file__).resolve().parents[2] / "assets" / "templates" / "tc_biped_v1.tcrig.json"
)


DEFAULT_TC_QUADRUPED_TEMPLATE = str(
    Path(DEFAULT_TC_BIPED_TEMPLATE).with_name("tc_quadruped_v1.tcrig.json")
)


def default_character_template(quadruped: bool = False) -> str:
    """Choose the local studio biped when available, with portable fallbacks."""
    if quadruped:
        return DEFAULT_TC_QUADRUPED_TEMPLATE
    from .studio_biped import DEFAULT_STUDIO_BIPED_TEMPLATE

    if Path(DEFAULT_STUDIO_BIPED_TEMPLATE).is_file():
        return DEFAULT_STUDIO_BIPED_TEMPLATE
    return DEFAULT_TC_BIPED_TEMPLATE


def load_tc_rig_template(path: str | Path = DEFAULT_TC_BIPED_TEMPLATE) -> dict[str, Any]:
    source = Path(path).expanduser().resolve()
    if source.suffix.lower() == ".ma":
        from .studio_biped import load_studio_biped
        payload = load_studio_biped(source)
    else:
        payload = json.loads(source.read_text(encoding="utf-8"))
    if str(payload.get("schema") or "") != TC_RIG_TEMPLATE_SCHEMA:
        raise ValueError("Unsupported TC rig template schema.")
    if not isinstance(payload.get("joints"), list) or not payload["joints"]:
        raise ValueError("A TC rig template must contain joints.")
    payload["source_path"] = str(source)
    return payload


def expanded_tc_rig_template_joints(
    path: str | Path = DEFAULT_TC_BIPED_TEMPLATE,
) -> list[dict[str, Any]]:
    """Return the complete authored hierarchy, including generated finger chains."""

    return character_template_joints(path)[1]


def character_template_joints(path: str | Path) -> tuple[str, list[dict[str, Any]]]:
    """Read the identity and joint data together so a fit uses a single file revision."""
    template = load_tc_rig_template(path)
    rows = _expanded_joint_rows(template)
    _validate_rows(rows)
    if any("r" in row or "jo" in row for row in rows):
        import numpy as np

        world = {}
        for row in rows:
            matrix = np.asarray(_joint_matrix(row)).reshape(4, 4)
            if row.get("parent"):
                matrix = matrix @ world[row["parent"]]
            world[row["id"]] = matrix
            row["world_position"] = matrix[3, :3].tolist()
    return str(template.get("id") or ""), copy.deepcopy(rows)


def instantiate_tc_rig_template(
    graph: "EditableRigGraph",
    *,
    template_path: str | Path = DEFAULT_TC_BIPED_TEMPLATE,
    namespace: str = "",
    require_quadruped: bool | None = None,
) -> dict[str, Any]:
    template = load_tc_rig_template(template_path)
    rows = _expanded_joint_rows(template)
    _validate_rows(rows)
    if require_quadruped:
        _validate_quadruped(rows)
    elif require_quadruped is False and {"L_front_paw", "R_front_paw"} <= {r.get("slot") for r in rows}:
        raise ValueError("Use the quadruped template loader for this skeleton.")
    prefix = _namespace_prefix(namespace)
    id_map = {str(row["id"]): prefix + str(row["id"]) for row in rows}
    collisions = sorted(set(id_map.values()) & (graph.joints.keys() | graph.nodes.keys()))
    if collisions:
        raise ValueError(
            "The TC rig template is already present in this namespace: "
            + ", ".join(collisions[:5])
        )

    created = []
    for row in rows:
        source_id = str(row["id"])
        parent = id_map.get(str(row.get("parent") or ""), "")
        joint_id = graph.add_joint(
            id_map[source_id],
            parent_id=parent,
            joint_id=id_map[source_id],
            local_matrix=_joint_matrix(row),
        )
        graph.nodes[joint_id].setdefault("attributes", {}).update({
            "rig_template": str(template.get("id") or "tc_biped"),
            "joint_role": str(row.get("slot") or row.get("face_slot") or "helper"),
            "display_radius": float(row.get("radius", 1.0) or 1.0),
        })
        created.append(joint_id)

    body_slots = {
        str(row["slot"]): id_map[str(row["id"])]
        for row in rows if row.get("slot")
    }
    face_slots = {
        str(row["face_slot"]): id_map[str(row["id"])]
        for row in rows if row.get("face_slot")
    }
    face_chains = {
        str(slot): [id_map[str(value)] for value in values]
        for slot, values in dict(template.get("face_chains") or {}).items()
    }
    root_ids = [id_map[str(row["id"])] for row in rows if not row.get("parent")]
    instance = {
        "template_id": str(template.get("id") or "tc_biped"),
        "template_name": str(template.get("name") or "TC Biped"),
        "template_path": str(template["source_path"]),
        "namespace": str(namespace or ""),
        "joint_ids": created,
        "root_joints": root_ids,
        "joint_map": body_slots,
        "face_slots": face_slots,
        "face_chains": face_chains,
        "new_node_count": len(created),
        "roll_joint_count": sum(1 for row in rows if "Roll" in str(row.get("slot") or "")),
        "rfl_joint_count": sum(joint_id.endswith("_RFL") for joint_id in created),
        "finger_joint_count": sum(1 for row in rows if row.get("category") == "finger"),
        "coordinate_system": copy.deepcopy(template.get("coordinate_system") or {}),
    }
    graph.metadata.setdefault("rig_templates", []).append(copy.deepcopy(instance))
    return instance


def _expanded_joint_rows(template: dict[str, Any]) -> list[dict[str, Any]]:
    rows = [dict(row) for row in template.get("joints") or []]
    profile = dict(template.get("finger_profile") or {})
    segments = int(profile.get("segments", 4) or 4)
    digits = [str(value) for value in profile.get("digits") or []]
    metacarpals = {str(value) for value in profile.get("metacarpals") or []}
    spread = dict(profile.get("spread_z") or {})
    for short_side, slot_side, sign in (("l", "Left", 1.0), ("r", "Right", -1.0)):
        hand = f"tc_{short_side}_hand"
        for digit in digits:
            parent = hand
            z = float(spread.get(digit, 0.0) or 0.0)
            if digit in metacarpals:
                metacarp = f"tc_{short_side}_inhand_{digit.lower()}"
                rows.append({
                    "id": metacarp,
                    "parent": hand,
                    "t": [sign * 3.0, -1.0, z],
                    "slot": f"{slot_side}InHand{digit}",
                    "radius": 0.7,
                    "category": "finger",
                })
                parent = metacarp
            for index in range(1, segments + 1):
                joint_id = f"tc_{short_side}_{digit.lower()}_{index:02d}"
                first_offset = [sign * (4.0 if digit == "Thumb" else 3.2), -2.0 if digit == "Thumb" else 0.0,
                                z if digit == "Thumb" else 0.0]
                rows.append({
                    "id": joint_id,
                    "parent": parent,
                    "t": first_offset if index == 1 else [sign * 3.0, 0.0, 0.0],
                    "slot": f"{slot_side}Hand{digit}{index}",
                    "radius": 0.6,
                    "category": "finger",
                })
                parent = joint_id
    return rows


def _validate_rows(rows: list[dict[str, Any]]) -> None:
    ids = [str(row.get("id") or "") for row in rows]
    if any(not value for value in ids):
        raise ValueError("Every TC template joint requires an id.")
    if len(ids) != len(set(ids)):
        raise ValueError("A TC rig template contains duplicate joint ids.")
    known = set(ids)
    seen = set()
    for row in rows:
        parent = str(row.get("parent") or "")
        if parent and parent not in known:
            raise ValueError(f"Unknown template parent: {parent}")
        if parent and parent not in seen:
            raise ValueError(f"Template parent must appear before its child: {parent}")
        for key, label in (("t", "translation"), ("r", "rotation"), ("jo", "joint orientation")):
            if key != "t" and key not in row:
                continue
            vector = row.get(key)
            if (not isinstance(vector, (list, tuple)) or len(vector) != 3
                    or not all(math.isfinite(float(v)) for v in vector)):
                raise ValueError(f"Template joint {row['id']} requires a finite three-value {label}.")
        seen.add(str(row["id"]))


def _validate_quadruped(rows: list[dict[str, Any]]) -> None:
    """Check the anatomy and reverse-foot chains before touching the current graph."""
    slots = {row.get("slot"): row for row in rows}
    if len(slots) != len(rows) or None in slots:
        raise ValueError("Choose a TC quadruped template with unique joint roles.")

    def check(parent, roles):
        for slot in roles:
            expected = slots[parent]["id"] if parent else ""
            if slot not in slots or slots[slot].get("parent", "") != expected:
                raise ValueError(f"Missing or incorrectly parented quadruped role: {slot}")
            parent = slot

    check("", ("origin", "root", "spine_01", "spine_02", "spine_03", "neck_01", "neck_02", "head"))
    check("head", ("jaw", "tongue_01", "tongue_02", "tongue_03", "tongue_04"))
    for side in ("L", "R"):
        check("head", (side + "_ear",))
        check("head", (side + "_eye",))
        for end, base, roles in (
            ("front", "spine_03", ("shoulder", "elbow", "carpus", "paw")),
            ("hind", "root", ("hip", "stifle", "hock", "paw")),
        ):
            check(base, (f"{side}_{end}_{role}" for role in roles))
            check("root", (f"{end}_{side}_{role}_RFL" for role in
                           ("heel", "outerBank", "innerBank", "toeTip", "toe", "ankle")))


def _joint_matrix(row: dict[str, Any]) -> list[float]:
    """Rest rotations use Maya XYZ degrees in the native row-vector convention."""
    if "r" not in row and "jo" not in row:
        return _translation_matrix(row["t"])
    from .rig_evaluation_service import _local_matrix

    # TC's quaternion product orders column rotations. Reverse for Maya's
    # row-vector Rx @ Ry @ Rz, then apply jointOrient before translation.
    matrix = _local_matrix({"rotate": row.get("r", [0, 0, 0]), "rotate_order": "zyx"})
    if "jo" in row:
        matrix = matrix @ _local_matrix({"rotate": row["jo"], "rotate_order": "zyx"})
    matrix[3, :3] = row["t"]
    return matrix.reshape(-1).tolist()


def _translation_matrix(values) -> list[float]:
    matrix = list(IDENTITY_MATRIX)
    matrix[12:15] = [float(value) for value in values]
    return matrix


def _namespace_prefix(namespace: str) -> str:
    value = str(namespace or "").strip().strip(":")
    if not value:
        return ""
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "_", value).strip("_")
    if not cleaned:
        raise ValueError("The TC template namespace contains no usable characters.")
    return cleaned + ":"


__all__ = [
    "DEFAULT_TC_BIPED_TEMPLATE",
    "DEFAULT_TC_QUADRUPED_TEMPLATE",
    "TC_RIG_TEMPLATE_SCHEMA",
    "default_character_template",
    "expanded_tc_rig_template_joints",
    "character_template_joints",
    "instantiate_tc_rig_template",
    "load_tc_rig_template",
]

