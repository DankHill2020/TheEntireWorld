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
    # Maya scene rows historically used ``attrs`` while the federated TC scene
    # graph uses ``attributes``.  Accept both so the pure classifier is the
    # single cross-DCC quadruped contract.
    return dict(row.get("attrs") or row.get("attributes") or {})


def _effective_role_side(row):
    """Repair stale mirrored template metadata from authoritative joint names.

    Early quadruped templates duplicated left-side string attributes onto the
    right hierarchy and mislabeled the hock as a second stifle. The generated
    joint names remain unambiguous, so normalize only those known limb/RFL
    tokens while preserving custom role metadata everywhere else.
    """
    attrs = _attrs(row)
    role = str(attrs.get("tcQuadrupedRole") or "").strip().casefold()
    side = str(attrs.get("tcQuadrupedSide") or "").strip().casefold()
    leaf = _leaf(row.get("name") or row.get("path")).casefold()
    match = re.match(r"^(front|hind)_([lr])_(.+?)(?:_jnt)?$", leaf)
    if not match:
        # The current quadruped template intentionally shortens front-limb
        # names to ``l_shoulder`` / ``r_shoulder`` (and the matching RFL
        # helpers).  Hind limbs retain their region prefix.  Treat the absent
        # region as ``front`` only for known front-chain/RFL suffixes so a
        # generic side-prefixed studio joint cannot be reclassified by name.
        short_match = re.match(r"^([lr])_(.+?)(?:_jnt)?$", leaf)
        short_suffixes = {
            "shoulder", "elbow", "carpus", "paw",
            "heel_rfl", "outerbank_rfl", "innerbank_rfl",
            "toetip_rfl", "toe_rfl", "ankle_rfl",
        }
        if short_match and short_match.group(2) in short_suffixes:
            match = ("front", short_match.group(1), short_match.group(2))
    if not match:
        return role, side
    if isinstance(match, tuple):
        region, name_side, suffix = match
    else:
        region, name_side, suffix = match.groups()
    primary_roles = {
        "front": {
            "shoulder": "front_shoulder",
            "elbow": "front_elbow",
            "carpus": "front_carpus",
            "paw": "front_paw",
        },
        "hind": {
            "hip": "hind_hip",
            "stifle": "hind_stifle",
            "hock": "hind_hock",
            "paw": "hind_paw",
        },
    }
    if suffix in primary_roles[region]:
        return primary_roles[region][suffix], name_side
    rfl_roles = {
        "heel_rfl", "outerbank_rfl", "innerbank_rfl",
        "toetip_rfl", "toe_rfl", "ankle_rfl",
    }
    if suffix in rfl_roles:
        return role or suffix, "{}_{}".format(region, name_side)
    return role, side


def classify_joint_rows(rows):
    """Return a deterministic skeleton classification for joint row data."""
    rows = list(rows or [])
    roles = defaultdict(list)
    schema_hits = []
    template_type_hits = []
    tokens = set()
    for row in rows:
        attrs = _attrs(row)
        role, side = _effective_role_side(row)
        if role:
            roles[(side, role)].append(str(row.get("path") or row.get("name") or ""))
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
        # Complete four-limb role topology must remain sufficient when a DCC
        # or interchange format does not preserve Maya custom attributes.
        (0.35 if schema_hits or template_type_hits else 0.0)
        + (quadruped_pairs / 16.0) * 0.6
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
        role, side = _effective_role_side(row)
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
            terminal_names = ["{}_{}_toetip".format(region, side)]
            if region == "front":
                terminal_names.append("{}_toetip".format(side))
            terminal = next((
                paths_by_leaf.get(name.casefold())
                for name in terminal_names
                if paths_by_leaf.get(name.casefold())
            ), None)
            limb_chain = _ordered_chain(index, side, chain_roles)
            if terminal:
                limb_chain.append(terminal)
            rfl_side = "{}_{}".format(region, side)
            rfl_chain = _ordered_chain(index, rfl_side, rfl_roles)
            limb_options = {}
            if len(rfl_chain) == len(rfl_roles):
                limb_options.update({
                    "rfl_joints": rfl_chain,
                    "rfl_side": "{}_{}".format(region, side.upper()),
                })
            toe_prefix = side if region == "front" else "hind_{}".format(side)
            toe_bases = ["{}_toe_{:02d}".format(toe_prefix, index) for index in range(1, 5)]
            if region == "front":
                toe_bases.insert(0, "{}_dewclaw".format(side))
            toe_chains = []
            for toe_base in toe_bases:
                chain = [
                    paths_by_leaf.get(toe_base.casefold()),
                    paths_by_leaf.get((toe_base + "_tip").casefold()),
                ]
                chain = [joint for joint in chain if joint]
                if chain:
                    toe_chains.append(chain)
            if toe_chains:
                limb_options["toe_chains"] = toe_chains
            add(
                limb_id,
                "{} {} Leg".format("Left" if side == "l" else "Right", region.title()),
                "ik_fk_limb",
                limb_chain,
                "spine" if region == "front" else "root",
                **limb_options
            )

    eye_joints = (
        _ordered_chain(index, "l", ("eye",))
        + _ordered_chain(index, "r", ("eye",))
    )
    other_head_features = (
        _ordered_chain(index, "", ("jaw",))
        + _ordered_chain(index, "l", ("ear",))
        + _ordered_chain(index, "r", ("ear",))
    )
    tongue_joints = sorted([
        str(row.get("path") or row.get("name") or "")
        for row in rows
        if str(_attrs(row).get("tcQuadrupedRole") or "").casefold() == "tongue"
    ], key=lambda node: (node.count("|"), node))
    add(
        "quadruped_head_features",
        "Head Features",
        "controls",
        other_head_features + tongue_joints + eye_joints,
        "head",
        eye_joints=eye_joints,
        feature_joints=other_head_features,
        tongue_joints=tongue_joints,
    )

    return {"detection": detection, "modules": modules}


def quadruped_mapping(rows=None):
    """Return the auto-detected quadruped mapping used by UI pose/build steps."""
    rows = scene_joint_rows() if rows is None else list(rows)
    plan = quadruped_module_plan(rows)
    role_index = _role_index(rows)
    roles = {
        "{}_{}".format(side, role).strip("_"): list(nodes)
        for (side, role), nodes in sorted(role_index.items())
    }
    deformation_joints = []
    rfl_helpers = []
    for module in plan.get("modules") or []:
        for joint in module.get("joints") or []:
            if joint not in deformation_joints:
                deformation_joints.append(joint)
        for joint in module.get("rfl_joints") or []:
            if joint not in rfl_helpers:
                rfl_helpers.append(joint)
        for chain in module.get("toe_chains") or []:
            for joint in chain:
                if joint not in deformation_joints:
                    deformation_joints.append(joint)

    modules_by_id = {
        module.get("id"): module for module in plan.get("modules") or []
    }
    paths_by_leaf = {
        _leaf(row.get("path") or row.get("name")).casefold():
        str(row.get("path") or row.get("name") or "")
        for row in rows
    }

    def named(leaf):
        return paths_by_leaf.get(str(leaf or "").casefold(), "")

    hik_slots = {}

    def assign(slot, joint):
        if joint:
            hik_slots[slot] = joint

    assign("Reference", named("origin"))
    assign("Hips", named("pelvis"))
    for slot, joint in zip(
        ("Spine", "Spine1", "Spine2", "Spine3"),
        (modules_by_id.get("quadruped_spine") or {}).get("joints") or [],
    ):
        assign(slot, joint)
    neck_head = list(
        (modules_by_id.get("quadruped_neck_head") or {}).get("joints") or []
    )
    for slot, joint in zip(("Neck", "Neck1"), neck_head[:-1]):
        assign(slot, joint)
    if neck_head:
        assign("Head", neck_head[-1])

    digit_names = ("Index", "Middle", "Ring", "Pinky")
    for side, hik_side in (("l", "Left"), ("r", "Right")):
        front = list(
            (modules_by_id.get("front_{}_limb".format(side)) or {}).get("joints") or []
        )
        assign(hik_side + "Shoulder", named("{}_clavicle".format(side)))
        for slot, joint in zip(("Arm", "ForeArm", "Hand"), front):
            assign(hik_side + slot, joint)

        # A quadruped paw is an uncharacterized metacarpal parent.  Its four
        # toe branches map cleanly to HIK fingers; the dewclaw maps to Thumb.
        for digit_index, digit_name in enumerate(digit_names, 1):
            base = named("{}_toe_{:02d}".format(side, digit_index))
            tip = named("{}_toe_{:02d}_tip".format(side, digit_index))
            assign("{}Hand{}1".format(hik_side, digit_name), base)
            assign("{}Hand{}2".format(hik_side, digit_name), tip)
        assign(hik_side + "HandThumb1", named("{}_dewclaw".format(side)))
        assign(hik_side + "HandThumb2", named("{}_dewclaw_tip".format(side)))

        hind = list(
            (modules_by_id.get("hind_{}_limb".format(side)) or {}).get("joints") or []
        )
        for slot, joint in zip(("UpLeg", "Leg", "Foot", "ToeBase"), hind):
            assign(hik_side + slot, joint)

    return {
        "skeleton_type": "quadruped",
        "detection": plan.get("detection") or {},
        "roles": roles,
        "modules": list(plan.get("modules") or []),
        "deformation_joints": deformation_joints,
        "rfl_helpers": rfl_helpers,
        "hik_slots": hik_slots,
        "root": next(iter(roles.get("origin") or roles.get("root") or []), ""),
    }


def automatic_module_plan(rows=None):
    """Return the appropriate automation plan without changing biped behavior."""
    rows = scene_joint_rows() if rows is None else list(rows)
    detection = classify_joint_rows(rows)
    if detection["skeleton_type"] == "quadruped":
        return quadruped_module_plan(rows)
    return {"detection": detection, "modules": [], "strategy": "legacy_biped"}
