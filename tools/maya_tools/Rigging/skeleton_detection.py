"""Automatic biped/quadruped skeleton classification and module planning.

The classifier deliberately consumes plain dictionaries so it can be tested
outside Maya.  Maya scene access is isolated in :func:`scene_joint_rows`.
"""

from __future__ import annotations

from collections import defaultdict
import re


QUADRUPED_SCHEMA = "tech_connector.quadruped_rig.v1"

_QUADRUPED_LIMB_ROLES = {
    "front": ("front_shoulder", "front_elbow", "front_carpus", "front_paw"),
    "hind": ("hind_hip", "hind_stifle", "hind_hock", "hind_paw"),
}

_BIPED_TOKENS = {
    "hips", "leftupleg", "rightupleg", "leftleg", "rightleg",
    "leftarm", "rightarm", "leftforearm", "rightforearm",
    "lefthand", "righthand",
}


def _leaf(node):
    return str(node or "").rsplit("|", 1)[-1].rsplit(":", 1)[-1]


def _token(node):
    return re.sub(r"[^a-z0-9]+", "", _leaf(node).casefold())


def _attrs(row):
    return dict(row.get("attrs") or {})


def classify_joint_rows(rows):
    """Return a deterministic skeleton classification for joint row data."""
    rows = list(rows or [])
    roles = defaultdict(list)
    schema_hits = []
    template_type_hits = []
    tokens = set()
    for row in rows:
        attrs = _attrs(row)
        role = str(attrs.get("tcQuadrupedRole") or "").strip()
        side = str(attrs.get("tcQuadrupedSide") or "").strip()
        if role:
            roles[(side.casefold(), role.casefold())].append(str(row.get("path") or row.get("name") or ""))
        if attrs.get("tcRigTemplateSchema") == QUADRUPED_SCHEMA:
            schema_hits.append(str(row.get("path") or row.get("name") or ""))
        if str(attrs.get("tcRigTemplateType") or "").casefold() == "quadruped":
            template_type_hits.append(str(row.get("path") or row.get("name") or ""))
        tokens.add(_token(row.get("name") or row.get("path")))

    quadruped_pairs = 0
    missing_quadruped_roles = []
    for side in ("l", "r"):
        for region, chain in _QUADRUPED_LIMB_ROLES.items():
            for role in chain:
                if roles.get((side, role)):
                    quadruped_pairs += 1
                else:
                    missing_quadruped_roles.append("{}_{}_{}".format(region, side, role))

    name_quadruped_hits = sum(
        any(part in token for token in tokens)
        for part in ("frontlshoulder", "frontrshoulder", "hindlhip", "hindrhip")
    )
    biped_hits = len(_BIPED_TOKENS & tokens)
    quadruped_score = min(
        1.0,
        (0.55 if schema_hits or template_type_hits else 0.0)
        + (quadruped_pairs / 16.0) * 0.4
        + min(0.05, name_quadruped_hits * 0.0125),
    )
    biped_score = min(1.0, biped_hits / 8.0)

    if quadruped_score >= 0.6:
        skeleton_type = "quadruped"
        confidence = quadruped_score
        evidence = "quadruped metadata and four-limb topology"
    else:
        # Existing rigging behavior is biped.  Defaulting here preserves that
        # contract for untagged studio skeletons while still reporting score.
        skeleton_type = "biped"
        confidence = max(0.5, biped_score)
        evidence = "HumanIK/biped naming or legacy biped fallback"

    return {
        "skeleton_type": skeleton_type,
        "confidence": round(confidence, 4),
        "joint_count": len(rows),
        "quadruped_score": round(quadruped_score, 4),
        "biped_score": round(biped_score, 4),
        "quadruped_schema_roots": schema_hits,
        "missing_quadruped_roles": missing_quadruped_roles,
        "evidence": evidence,
    }


def scene_joint_rows():
    """Read the current Maya scene into the classifier's portable row shape."""
    import maya.cmds as cmds

    rows = []
    for joint in cmds.ls(type="joint", long=True) or []:
        parent = cmds.listRelatives(joint, parent=True, type="joint", fullPath=True) or []
        attrs = {}
        for attr in (
            "tcQuadrupedRole", "tcQuadrupedSide",
            "tcRigTemplateSchema", "tcRigTemplateType",
        ):
            if cmds.attributeQuery(attr, node=joint, exists=True):
                try:
                    attrs[attr] = cmds.getAttr("{}.{}".format(joint, attr))
                except Exception:
                    attrs[attr] = None
        rows.append({
            "path": joint,
            "name": _leaf(joint),
            "parent": parent[0] if parent else None,
            "attrs": attrs,
        })
    return rows


def detect_scene_skeleton():
    """Classify the current Maya scene skeleton."""
    return classify_joint_rows(scene_joint_rows())


def _role_index(rows):
    index = defaultdict(list)
    for row in rows:
        attrs = _attrs(row)
        role = str(attrs.get("tcQuadrupedRole") or "").strip().casefold()
        side = str(attrs.get("tcQuadrupedSide") or "").strip().casefold()
        if role:
            index[(side, role)].append(str(row.get("path") or row.get("name") or ""))
    return index


def _ordered_chain(index, side, roles):
    chain = []
    for role in roles:
        matches = index.get((side, role), []) or index.get(("", role), [])
        if matches:
            chain.append(matches[0])
    return chain


def quadruped_module_plan(rows=None):
    """Generate the ordered module plan for a role-tagged quadruped."""
    rows = scene_joint_rows() if rows is None else list(rows)
    detection = classify_joint_rows(rows)
    if detection["skeleton_type"] != "quadruped":
        raise ValueError("Quadruped module planning requires a detected quadruped skeleton.")
    index = _role_index(rows)
    modules = []

    def add(module_id, label, kind, joints, parent_role="", **options):
        joints = [joint for joint in joints if joint]
        if joints:
            module = {
                "id": module_id,
                "label": label,
                "kind": kind,
                "joints": joints,
                "parent_role": parent_role,
            }
            module.update(options)
            modules.append(module)

    add("quadruped_root", "Root / Origin", "root", _ordered_chain(index, "", ("origin", "root")))
    add("quadruped_spine", "Spine", "controls", _ordered_chain(index, "", ("spine",)))

    # Spine and neck roles can repeat; preserve their hierarchy order from rows.
    for module_id, label, role, parent_role in (
        ("quadruped_spine", "Spine", "spine", "root"),
        ("quadruped_neck_head", "Neck / Head", "neck", "spine"),
        ("quadruped_tail", "Tail", "tail", "root"),
    ):
        joints = sorted([
            str(row.get("path") or row.get("name") or "")
            for row in rows
            if str(_attrs(row).get("tcQuadrupedRole") or "").casefold() == role
        ], key=lambda node: (node.count("|"), node))
        if role == "neck":
            joints += _ordered_chain(index, "", ("head",))
        if role == "tail":
            tail_tips = sorted(index.get(("", "tail_tip"), []), key=lambda node: (node.count("|"), node))
            joints += [joint for joint in tail_tips if joint not in joints]
        # Replace the simple spine row added above with the full repeated chain.
        modules[:] = [m for m in modules if m["id"] != module_id]
        add(module_id, label, "controls", joints, parent_role)

    paths_by_leaf = {
        _leaf(row.get("path") or row.get("name")).casefold():
        str(row.get("path") or row.get("name") or "")
        for row in rows
    }
    rfl_roles = (
        "heel_rfl", "outerbank_rfl", "innerbank_rfl",
        "toetip_rfl", "toe_rfl", "ankle_rfl",
    )
    for region, chain_roles in _QUADRUPED_LIMB_ROLES.items():
        for side in ("l", "r"):
            limb_id = "{}_{}_limb".format(region, side)
            terminal = paths_by_leaf.get(
                "{}_{}_toetip".format(region, side).casefold()
            )
            limb_chain = _ordered_chain(index, side, chain_roles)
            if terminal:
                limb_chain.append(terminal)
            add(
                limb_id,
                "{} {} Leg".format("Left" if side == "l" else "Right", region.title()),
                "ik_fk_limb",
                limb_chain,
                "spine" if region == "front" else "root",
            )
            rfl_side = "{}_{}".format(region, side)
            rfl_chain = _ordered_chain(index, rfl_side, rfl_roles)
            if len(rfl_chain) == len(rfl_roles) and len(limb_chain) >= 5:
                add(
                    "{}_{}_rfl".format(region, side),
                    "{} {} Reverse Foot".format(
                        "Left" if side == "l" else "Right", region.title()
                    ),
                    "reverse_foot",
                    rfl_chain,
                    parent_module=limb_id,
                    side="{}_{}".format(region, side.upper()),
                )

    add("quadruped_head_features", "Head Features", "controls",
        _ordered_chain(index, "", ("jaw",))
        + _ordered_chain(index, "l", ("eye", "ear"))
        + _ordered_chain(index, "r", ("eye", "ear")), "head")

    return {"detection": detection, "modules": modules}


def automatic_module_plan(rows=None):
    """Return the appropriate automation plan without changing biped behavior."""
    rows = scene_joint_rows() if rows is None else list(rows)
    detection = classify_joint_rows(rows)
    if detection["skeleton_type"] == "quadruped":
        return quadruped_module_plan(rows)
    return {"detection": detection, "modules": [], "strategy": "legacy_biped"}
