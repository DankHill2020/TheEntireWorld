"""Track rig ownership and preserve user-authored systems across a rebuild."""

from __future__ import annotations

import maya.cmds as cmds

from maya_tools.Rigging.rig_dynamic_modules import RIG_MODULE_IDS, get_dynamic_rig_modules
from maya_tools.Rigging.rig_module_metadata import (
    _discover_module_cleanup_nodes,
    _discover_module_controls,
    _metadata_joint_nodes,
    load_module_metadata,
)
from maya_tools.Rigging.rig_node_records import (
    _extension_base_name,
    _find_saved_node as _resolve_node_reference,
    _is_builder_owned_extension_root,
    _node_name_without_parents as _short_scene_name,
    _read_rig_record as _get_store_json,
    _save_rig_record as _set_store_json,
)


POST_BUILD_EXTENSION_ATTR = "postBuildExtensionManifest"
RIG_OWNERSHIP_ATTR = "rigOwnedNodeUuids"
POST_BUILD_EXTENSION_GROUP = "rig_user_extensions_preserve_grp"
BUILDER_OWNED_CONTROL_ROOTS = (
    # Principal nose controls are created inside Other Face Joints but are not
    # one-control-per-joint, so legacy metadata discovery cannot infer them.
    "nose_root_ctrl_pad",
    # These secondary face controls can survive in old extension manifests
    # from scenes built before Other Face Joints stored complete ownership.
    # Keep the stems registered even when a pad is currently missing.
    "l_chin_ctrl_pad",
    "l_mandible_ctrl_pad",
    "r_chin_ctrl_pad",
    "r_mandible_ctrl_pad",
)


def repair_preserved_extension_body_mapping(body_joint_map):
    """Keep preserved user systems out of fixed HumanIK body module slots.

    Auto-detection can map a later user joint branch (for example baby_neck)
    into the standard Neck/Head slots. During rebuild that would create a
    second control with the same name as the detached extension. When a mapped
    joint matches a preserved control stem, restore the last standard module
    input saved in module metadata instead.
    """
    manifest = _get_store_json(POST_BUILD_EXTENSION_ATTR, {}) or {}
    if not manifest.get("preserved") or not body_joint_map:
        return {}

    extension_stems = set()
    for row in manifest.get("roots", []):
        root = _resolve_unique_node(row.get("node"))
        if not root:
            continue
        hierarchy = [root] + (
            cmds.listRelatives(root, allDescendents=True, fullPath=True) or []
        )
        for node in hierarchy:
            if cmds.nodeType(node) != "transform":
                continue
            shapes = cmds.listRelatives(node, shapes=True, type="nurbsCurve") or []
            if shapes or _short_scene_name(node).endswith("_ctrl_pad"):
                extension_stems.add(_extension_base_name(node))

    slot_sources = {
        "Neck": ("Neck", 0),
        "Neck1": ("Neck", 1),
        "Head": ("Head", 0),
        "Reference": ("Root / Origin", 0),
        "Hips": ("Pelvis & Hips", 0),
        "Spine": ("Spine", 0),
        "Spine1": ("Spine", 1),
        "Spine2": ("Spine", 2),
        "Spine3": ("Spine", 3),
        "LeftArm": ("Left Arm", 0),
        "LeftForeArm": ("Left Arm", 1),
        "LeftHand": ("Left Arm", 2),
        "RightArm": ("Right Arm", 0),
        "RightForeArm": ("Right Arm", 1),
        "RightHand": ("Right Arm", 2),
        "LeftUpLeg": ("Left Leg", 0),
        "LeftLeg": ("Left Leg", 1),
        "LeftFoot": ("Left Leg", 2),
        "RightUpLeg": ("Right Leg", 0),
        "RightLeg": ("Right Leg", 1),
        "RightFoot": ("Right Leg", 2),
    }
    repairs = {}
    for slot, (module_id, index) in slot_sources.items():
        value = body_joint_map.get(slot)
        current = value.get("joint") if isinstance(value, dict) else value
        if not current or _extension_base_name(current) not in extension_stems:
            continue
        saved_joints = (load_module_metadata(module_id) or {}).get("joints", [])
        replacement = saved_joints[index] if index < len(saved_joints) else None
        if not replacement or not cmds.objExists(replacement):
            continue
        if isinstance(value, dict):
            value["joint"] = replacement
        else:
            body_joint_map[slot] = replacement
        repairs[slot] = replacement
    return repairs


def _metadata_rig_ownership():
    """Return builder-owned nodes, base joints, and known authored stems."""
    owned = set()
    base_joints = set()
    known_bases = set()
    for module_id in RIG_MODULE_IDS:
        metadata = load_module_metadata(module_id) or {}
        controls = _discover_module_controls(module_id, metadata)
        cleanup = _discover_module_cleanup_nodes(module_id, metadata)
        joints = _metadata_joint_nodes(metadata)
        owned.update(_short_scene_name(node) for node in controls + cleanup)
        base_joints.update(_short_scene_name(node) for node in joints)
        known_bases.update(
            _extension_base_name(node) for node in controls + cleanup + joints
        )
    for record in get_dynamic_rig_modules():
        for reference in record.get("generated_nodes", []):
            node = _resolve_node_reference(reference)
            if not node:
                continue
            short_name = _short_scene_name(node)
            owned.add(short_name)
            known_bases.add(_extension_base_name(short_name))
        for reference in (record.get("build_spec") or {}).get("joints", []):
            node = _resolve_node_reference(reference)
            if node:
                base_joints.add(_short_scene_name(node))
    for root_name in BUILDER_OWNED_CONTROL_ROOTS:
        # Register the authored stem even when the control is temporarily
        # missing. This lets get_external_rig_systems discard stale manifest
        # rows such as a removed l_chin_ctrl_pad instead of presenting them as
        # user-authored modules.
        known_bases.add(_extension_base_name(root_name))
        roots = cmds.ls(root_name, long=True) or []
        if len(roots) != 1:
            continue
        root = roots[0]
        hierarchy = [root] + (
            cmds.listRelatives(root, allDescendents=True, fullPath=True) or []
        )
        owned.update(_short_scene_name(node) for node in hierarchy)
        known_bases.update(_extension_base_name(node) for node in hierarchy)
    # Joint Placer marks the complete deformation template, including terminal
    # and detail joints that are intentionally omitted from compact module
    # metadata. User-authored joints added later do not carry this marker.
    for joint in cmds.ls(type="joint", long=True) or []:
        if not cmds.attributeQuery(
                "autoJointPlacerGenerated", node=joint, exists=True):
            continue
        if not cmds.getAttr(joint + ".autoJointPlacerGenerated"):
            continue
        short = _short_scene_name(joint)
        base_joints.add(short)
        known_bases.add(_extension_base_name(short))
    return owned, base_joints, known_bases


def record_rig_owned_nodes():
    """Record the exact builder-owned scene nodes before extensions reattach."""
    owned, base_joints, known_bases = _metadata_rig_ownership()
    # At this stage preserved extensions are detached. Everything beneath the
    # generated control-rig root can therefore be marked exactly, closing the
    # gaps left by older per-module metadata.
    root_control = _resolve_unique_node("origin_ctrl_pad")
    if root_control:
        top = root_control
        while True:
            parent = cmds.listRelatives(top, parent=True, fullPath=True) or []
            if not parent:
                break
            top = parent[0]
        owned.add(_short_scene_name(top))
        owned.update(
            _short_scene_name(node) for node in (
                cmds.listRelatives(top, allDescendents=True, fullPath=True) or []
            )
        )

    # The detached extension group is deliberately excluded from the base
    # skeleton snapshot. Thus later joint branches can be recognized as user
    # additions even when the source skeleton did not come from Joint Placer.
    origin = _resolve_unique_node("origin")
    if origin:
        base_joints.add(_short_scene_name(origin))
        base_joints.update(
            _short_scene_name(node) for node in (
                cmds.listRelatives(
                    origin, allDescendents=True, type="joint", fullPath=True
                ) or []
            )
        )
        known_bases.update(_extension_base_name(node) for node in base_joints)

    rows = []
    for name in sorted(owned):
        matches = cmds.ls(name, long=True) or []
        if len(matches) != 1:
            continue
        uuids = cmds.ls(matches[0], uuid=True) or []
        rows.append({
            "name": name,
            "uuid": uuids[0] if uuids else "",
        })
    payload = {
        "schema": 1,
        "nodes": rows,
        "base_joints": sorted(base_joints),
        "known_bases": sorted(known_bases),
    }
    _set_store_json(RIG_OWNERSHIP_ATTR, payload)
    return payload


def _current_rig_ownership():
    """Resolve the latest exact ownership snapshot, with legacy fallback."""
    fallback_owned, fallback_joints, fallback_bases = _metadata_rig_ownership()
    stored = _get_store_json(RIG_OWNERSHIP_ATTR, {}) or {}
    if not stored.get("nodes"):
        return fallback_owned, fallback_joints, fallback_bases

    live_by_uuid = {}
    for node in cmds.ls(long=True) or []:
        uuids = cmds.ls(node, uuid=True) or []
        if uuids:
            live_by_uuid[uuids[0]] = _short_scene_name(node)
    exact_owned = {
        live_by_uuid[row.get("uuid")]
        for row in stored.get("nodes", [])
        if row.get("uuid") in live_by_uuid
    }
    # Metadata may have been refreshed after the ownership snapshot. Unioning
    # it is conservative: builder-declared nodes must never become extensions.
    exact_owned.update(fallback_owned)
    return (
        exact_owned,
        set(stored.get("base_joints") or fallback_joints),
        set(stored.get("known_bases") or fallback_bases),
    )


def _extension_boundary_roots(owned, base_joints, known_bases):
    """Find unowned control branches attached to the generated rig.

    Extra deformation joints remain safe beneath the source skeleton during
    teardown. Only control DAG branches must be detached from control parents
    that the builder replaces.
    """
    boundary_parents = set(owned) | set(base_joints)
    roots = []
    for node in cmds.ls(type="transform", long=True) or []:
        short = _short_scene_name(node)
        if short in owned or short == POST_BUILD_EXTENSION_GROUP:
            continue
        parent = cmds.listRelatives(node, parent=True, fullPath=True) or []
        if not parent or _short_scene_name(parent[0]) not in boundary_parents:
            continue
        if _extension_base_name(short) in known_bases:
            continue
        curve_shapes = [
            descendant for descendant in (cmds.listRelatives(
                node, allDescendents=True, fullPath=True
            ) or [])
            if cmds.nodeType(descendant) == "nurbsCurve"
        ]
        if not curve_shapes:
            continue
        curve_bases = {
            _extension_base_name((
                cmds.listRelatives(shape, parent=True, fullPath=False) or [""]
            )[0])
            for shape in curve_shapes
        }
        if curve_bases and curve_bases.issubset(known_bases):
            continue
        roots.append(node)
    return roots


def _constraint_record(node):
    constraint_type = cmds.nodeType(node)
    command = getattr(cmds, constraint_type, None)
    if command is None:
        return None
    driven = cmds.listRelatives(node, parent=True, fullPath=False) or []
    try:
        targets = command(node, query=True, targetList=True) or []
        aliases = command(node, query=True, weightAliasList=True) or []
    except Exception:
        return None
    settings = {}
    for attribute in (
        "interpType", "offsetX", "offsetY", "offsetZ",
        "aimVectorX", "aimVectorY", "aimVectorZ",
        "upVectorX", "upVectorY", "upVectorZ", "worldUpType",
        "worldUpVectorX", "worldUpVectorY", "worldUpVectorZ",
    ):
        plug = node + "." + attribute
        if cmds.objExists(plug):
            try:
                settings[attribute] = cmds.getAttr(plug)
            except Exception:
                pass
    return {
        "name": _short_scene_name(node),
        "type": constraint_type,
        "driven": _short_scene_name(driven[0]) if driven else "",
        "targets": [_short_scene_name(target) for target in targets],
        "weights": [float(cmds.getAttr(node + "." + alias)) for alias in aliases],
        "settings": settings,
    }


def _node_from_plug(plug):
    return _short_scene_name(str(plug).split(".", 1)[0])


def _cross_boundary_connections(extension_nodes, owned, constraint_nodes):
    records = set()
    for node in extension_nodes:
        if not cmds.objExists(node):
            continue
        pairs = cmds.listConnections(
            node, source=True, destination=True,
            connections=True, plugs=True,
        ) or []
        for first, second in zip(pairs[0::2], pairs[1::2]):
            if _node_from_plug(first) in constraint_nodes or _node_from_plug(second) in constraint_nodes:
                continue
            first_is_destination = bool(cmds.connectionInfo(first, isDestination=True))
            second_is_destination = bool(cmds.connectionInfo(second, isDestination=True))
            if first_is_destination and not second_is_destination:
                source, destination = second, first
            elif second_is_destination and not first_is_destination:
                source, destination = first, second
            else:
                continue
            source_node = _node_from_plug(source)
            destination_node = _node_from_plug(destination)
            if not (
                (source_node in extension_nodes and destination_node in owned)
                or (source_node in owned and destination_node in extension_nodes)
            ):
                continue
            if source.endswith(".message") or destination.endswith(".message"):
                continue
            records.add((source, destination))
    return [
        {"source": source, "destination": destination}
        for source, destination in sorted(records)
    ]


def preserve_post_build_extensions():
    """Detach and store every post-build system crossing the rig boundary."""
    existing = _get_store_json(POST_BUILD_EXTENSION_ATTR, {}) or {}
    if existing.get("preserved"):
        return existing

    owned, base_joints, known_bases = _current_rig_ownership()
    roots = _extension_boundary_roots(owned, base_joints, known_bases)

    # Divine Being secondary arms are built into the main control hierarchy,
    # so the ownership scan classifies them as core rig nodes. Preserve their
    # control-pad roots explicitly before standard arm teardown deletes their
    # controls. Their source joints stay in the skeleton as usual.
    root_paths = [
        (cmds.ls(root, long=True) or [root])[0]
        for root in roots
        if cmds.objExists(root)
    ]
    for system in get_embedded_secondary_arm_systems():
        root_ctrl = _resolve_unique_node(system.get("root", ""))
        if not root_ctrl:
            continue
        root_pad = cmds.listRelatives(root_ctrl, parent=True, fullPath=True) or []
        if not root_pad or not _short_scene_name(root_pad[0]).endswith("_ctrl_pad"):
            continue
        pad_path = root_pad[0]
        if any(
            pad_path == existing or pad_path.startswith(existing + "|")
            for existing in root_paths
        ):
            continue
        # Keep the highest root if a general extension scan found a nested
        # authored system inside this built-in secondary arm.
        nested_roots = [
            root for root in roots
            if (cmds.ls(root, long=True) or [root])[0].startswith(pad_path + "|")
        ]
        roots = [root for root in roots if root not in nested_roots]
        root_paths = [
            path for path in root_paths
            if not path.startswith(pad_path + "|")
        ]
        roots.append(pad_path)
        root_paths.append(pad_path)

    extension_nodes = set()
    extension_root_by_node = {}
    for root in roots:
        root_short = _short_scene_name(root)
        hierarchy = {root_short}
        hierarchy.update(
            _short_scene_name(node) for node in (
                cmds.listRelatives(root, allDescendents=True, fullPath=True) or []
            )
        )
        extension_nodes.update(hierarchy)
        extension_root_by_node.update(
            (node, root_short) for node in hierarchy
        )

    constraint_types = (
        "parentConstraint", "pointConstraint", "orientConstraint",
        "scaleConstraint", "aimConstraint",
    )
    constraints = []
    cross_constraint_nodes = set()
    for constraint_type in constraint_types:
        for node in cmds.ls(type=constraint_type, long=True) or []:
            record = _constraint_record(node)
            if not record:
                continue
            endpoints = set(record["targets"] + [record["driven"]])
            if endpoints & extension_nodes and endpoints - extension_nodes:
                system_nodes = sorted(endpoints & extension_nodes)
                record["system"] = extension_root_by_node.get(system_nodes[0], "")
                constraints.append(record)
                cross_constraint_nodes.add(record["name"])

    connections = _all_boundary_connections(
        extension_nodes, cross_constraint_nodes
    )
    for record in connections:
        inside = (
            _node_from_plug(record["source"])
            if _node_from_plug(record["source"]) in extension_nodes
            else _node_from_plug(record["destination"])
        )
        record["system"] = extension_root_by_node.get(inside, "")
    if not roots and not constraints and not connections:
        manifest = {
            "schema": 1, "preserved": False, "roots": [],
            "constraints": [], "connections": [],
        }
        _set_store_json(POST_BUILD_EXTENSION_ATTR, manifest)
        return manifest
    root_records = []
    for root in roots:
        parent = cmds.listRelatives(root, parent=True, fullPath=True) or []
        root_records.append({
            "node": _short_scene_name(root),
            "parent": _short_scene_name(parent[0]) if parent else "",
            "world_matrix": [float(value) for value in cmds.xform(
                root, query=True, worldSpace=True, matrix=True
            )],
            "detached": True,
        })

    # Disconnect cross-boundary DG links before module discovery/teardown can
    # mistake an extension helper for a generated module helper.
    for row in connections:
        if cmds.isConnected(row["source"], row["destination"]):
            cmds.disconnectAttr(row["source"], row["destination"])
    for record in constraints:
        if cmds.objExists(record["name"]):
            cmds.delete(record["name"])

    if not cmds.objExists(POST_BUILD_EXTENSION_GROUP):
        cmds.group(empty=True, world=True, name=POST_BUILD_EXTENSION_GROUP)
    for root in roots:
        if cmds.objExists(root):
            cmds.parent(root, POST_BUILD_EXTENSION_GROUP, absolute=True)
    cmds.setAttr(POST_BUILD_EXTENSION_GROUP + ".visibility", 0)

    manifest = {
        "schema": 1,
        "preserved": True,
        "roots": root_records,
        "constraints": constraints,
        "connections": connections,
    }
    _set_store_json(POST_BUILD_EXTENSION_ATTR, manifest)
    print("[Rig Extensions] Preserved {} root system(s).".format(len(root_records)))
    return manifest


def _resolve_unique_node(name):
    matches = cmds.ls(name, long=True) or []
    return matches[0] if len(matches) == 1 else None


def _additional_system_display_name(name):
    """Return a concise animator-facing label for an authored system root."""
    stem = _extension_base_name(name)
    side_labels = {"l": "Left", "r": "Right", "c": "Center"}
    pieces = [piece for piece in stem.split("_") if piece]
    if pieces and pieces[0].lower() in side_labels:
        pieces[0] = side_labels[pieces[0].lower()]
    return " ".join(piece[:1].upper() + piece[1:] for piece in pieces) or stem


def _normalize_extension_manifest_state(manifest):
    """Clear a stale preserved flag once every saved root is reattached."""
    if not manifest.get("preserved") or cmds.objExists(POST_BUILD_EXTENSION_GROUP):
        return manifest
    if any(row.get("detached") for row in manifest.get("roots", [])):
        return manifest
    for row in manifest.get("roots", []):
        node = _resolve_unique_node(row.get("node"))
        expected_parent = _resolve_unique_node(row.get("parent"))
        if not node or not expected_parent:
            return manifest
        parent = cmds.listRelatives(node, parent=True, fullPath=True) or []
        if not parent or parent[0] != expected_parent:
            return manifest
    manifest = dict(manifest)
    manifest["preserved"] = False
    _set_store_json(POST_BUILD_EXTENSION_ATTR, manifest)
    return manifest


def get_external_rig_systems(discover_live=True):
    """Return user-authored control systems attached around the generated rig.

    Saved manifest roots remain an inventory after restoration.  A live scan
    also exposes newly-authored systems before the first Remove/Rebuild cycle.
    Builder-owned systems (including the nose rig) and registered dynamic
    modules are excluded by the ownership boundary calculation.
    """
    manifest = _normalize_extension_manifest_state(
        _get_store_json(POST_BUILD_EXTENSION_ATTR, {}) or {}
    )
    owned, base_joints, known_bases = _current_rig_ownership()
    root_rows = {}
    for row in manifest.get("roots", []):
        node = _resolve_unique_node(row.get("node"))
        key = _short_scene_name(node or row.get("node"))
        if key and not _is_builder_owned_extension_root(
                key, owned, known_bases):
            root_rows[key] = dict(row)

    if discover_live:
        for node in _extension_boundary_roots(owned, base_joints, known_bases):
            short = _short_scene_name(node)
            if _is_builder_owned_extension_root(
                    short, owned, known_bases):
                continue
            if short in root_rows:
                continue
            parent = cmds.listRelatives(node, parent=True, fullPath=True) or []
            root_rows[short] = {
                "node": short,
                "parent": _short_scene_name(parent[0]) if parent else "",
            }

    systems = []
    for short, row in sorted(root_rows.items()):
        node = _resolve_unique_node(short)
        if not node:
            state = "missing"
            parent_name = row.get("parent", "")
            node_count = 0
        else:
            parent = cmds.listRelatives(node, parent=True, fullPath=True) or []
            parent_name = _short_scene_name(parent[0]) if parent else "World"
            state = (
                "preserved"
                if row.get("detached") or parent_name == POST_BUILD_EXTENSION_GROUP
                else "attached"
            )
            node_count = 1 + len(
                cmds.listRelatives(node, allDescendents=True, fullPath=True) or []
            )
        inspection = inspect_external_rig_system(short, manifest=manifest)
        systems.append({
            "system_id": "external:{}".format(short),
            "label": _additional_system_display_name(short),
            "kind": "External",
            "state": state,
            "root": short,
            "parent": parent_name,
            "node_count": node_count,
            "constraints": inspection["constraints"],
            "connections": inspection["connections"],
        })
    return systems


def get_embedded_secondary_arm_systems():
    """Discover complete secondary arm modules embedded in the core rig.

    Divine Being's extra arms are authored beneath the main control hierarchy,
    so the general external-extension scanner correctly treats them as owned
    core nodes. Expose their complete low-arm chains as inventory-only entries
    in the HIK UI without detaching or reparenting parts of the core rig.
    """
    joints = cmds.ls(type="joint", long=True) or []
    transforms = cmds.ls(type="transform", long=True) or []

    def _unique_leaf(nodes, expected):
        matches = [
            node for node in nodes
            if _short_scene_name(node).split(":")[-1] == expected
        ]
        return matches[0] if len(matches) == 1 else None

    def _has_curve(node):
        return bool(cmds.listRelatives(node, shapes=True, type="nurbsCurve") or [])

    systems = []
    for side, side_label in (("l", "Left"), ("r", "Right")):
        chain_names = [
            "{}_upperarm_low".format(side),
            "{}_lowerarm_low".format(side),
            "{}_hand_low".format(side),
        ]
        chain = [_unique_leaf(joints, name) for name in chain_names]
        if any(node is None for node in chain):
            continue
        contiguous = True
        for parent_joint, child_joint in zip(chain[:-1], chain[1:]):
            actual_parent = cmds.listRelatives(
                child_joint, parent=True, type="joint", fullPath=True
            ) or []
            if not actual_parent or actual_parent[0] != parent_joint:
                contiguous = False
                break
        if not contiguous:
            continue

        control_names = {
            "root_pad": "{}_clavicle1_ctrl_pad".format(side),
            "root_ctrl": "{}_clavicle1_ctrl".format(side),
            "fk": "{}_upperarm_low_fk_ctrl".format(side),
            "ik": "{}_hand_low_ik_ctrl".format(side),
            "pole": "{}_lowerarm_low_pv_ctrl".format(side),
        }
        controls = {
            key: _unique_leaf(transforms, name)
            for key, name in control_names.items()
        }
        if any(node is None for node in controls.values()):
            continue
        if not all(_has_curve(controls[key]) for key in ("root_ctrl", "fk", "ik", "pole")):
            continue
        parent_control = "World"
        current = controls["root_pad"]
        while True:
            parents = cmds.listRelatives(current, parent=True, fullPath=True) or []
            if not parents:
                break
            current = parents[0]
            leaf = _short_scene_name(current).split(":")[-1]
            if leaf.endswith("_ctrl"):
                parent_control = leaf
                break

        root_hierarchy = [controls["root_pad"]] + (
            cmds.listRelatives(
                controls["root_pad"], allDescendents=True, fullPath=True
            ) or []
        )
        systems.append({
            "system_id": "embedded:secondary_arm:{}".format(side),
            "label": "{} Secondary Arm".format(side_label),
            "kind": "Built In",
            "state": "built",
            "root": controls["root_ctrl"],
            "root_label": _short_scene_name(controls["root_ctrl"]).split(":")[-1],
            "parent": parent_control,
            "node_count": len(root_hierarchy),
            "constraints": [],
            "connections": [],
            "managed": False,
            "read_only": True,
            "inventory_only": True,
        })
    return systems


def _short_plug(plug):
    node, attribute = str(plug).split(".", 1)
    return _short_scene_name(node) + "." + attribute


def _system_hierarchy_nodes(root):
    node = _resolve_unique_node(root)
    if not node:
        return set()
    return {
        _short_scene_name(item)
        for item in [node] + (
            cmds.listRelatives(node, allDescendents=True, fullPath=True) or []
        )
    }


def _boundary_constraint_records(system_nodes):
    records = []
    constraint_types = (
        "parentConstraint", "pointConstraint", "orientConstraint",
        "scaleConstraint", "aimConstraint",
    )
    for constraint_type in constraint_types:
        for node in cmds.ls(type=constraint_type, long=True) or []:
            record = _constraint_record(node)
            if not record:
                continue
            endpoints = set(record["targets"] + [record["driven"]])
            if endpoints & system_nodes and endpoints - system_nodes:
                records.append(record)
    return records


def _all_boundary_connections(
        system_nodes, constraint_nodes=(), include_internal=False):
    """Capture non-message DG links touching a system hierarchy."""
    records = set()
    constraint_nodes = set(constraint_nodes)
    for node in system_nodes:
        if not cmds.objExists(node):
            continue
        pairs = cmds.listConnections(
            node, source=True, destination=True, connections=True, plugs=True,
        ) or []
        for first, second in zip(pairs[0::2], pairs[1::2]):
            if (
                _node_from_plug(first) in constraint_nodes
                or _node_from_plug(second) in constraint_nodes
            ):
                continue
            first_is_destination = bool(cmds.connectionInfo(first, isDestination=True))
            second_is_destination = bool(cmds.connectionInfo(second, isDestination=True))
            if first_is_destination and not second_is_destination:
                source, destination = second, first
            elif second_is_destination and not first_is_destination:
                source, destination = first, second
            else:
                continue
            source_inside = _node_from_plug(source) in system_nodes
            destination_inside = _node_from_plug(destination) in system_nodes
            if source_inside == destination_inside and not (
                include_internal and source_inside
            ):
                continue
            if source.endswith(".message") or destination.endswith(".message"):
                continue
            records.add((_short_plug(source), _short_plug(destination)))
    return [
        {"source": source, "destination": destination}
        for source, destination in sorted(records)
    ]


def inspect_external_rig_system(root, manifest=None):
    """Return every saved/live connection that crosses one system boundary."""
    short = _short_scene_name(root)
    manifest = manifest or _get_store_json(POST_BUILD_EXTENSION_ATTR, {}) or {}
    root_row = next(
        (item for item in manifest.get("roots", [])
         if _short_scene_name(item.get("node")) == short),
        {},
    )
    nodes = _system_hierarchy_nodes(short)
    if nodes and not root_row.get("detached"):
        constraints = _boundary_constraint_records(nodes)
        constraint_nodes = {item["name"] for item in constraints}
        connections = _all_boundary_connections(
            nodes, constraint_nodes, include_internal=True
        )
    else:
        constraints = [
            item for item in manifest.get("constraints", [])
            if item.get("system") == short
        ]
        connections = [
            item for item in manifest.get("connections", [])
            if item.get("system") == short
        ]
    return {
        "constraints": [
            "{}: {} -> {}".format(
                item.get("type", "constraint"),
                ", ".join(item.get("targets", [])),
                item.get("driven", ""),
            )
            for item in constraints
        ],
        "connections": [
            "{} -> {}".format(item.get("source", ""), item.get("destination", ""))
            for item in connections
        ],
    }


def inspect_dynamic_rig_module(record):
    """Return live boundary details for one recipe-backed added module."""
    nodes = set()
    for reference in (record or {}).get("generated_nodes", []):
        node = _resolve_node_reference(reference)
        if node:
            nodes.add(_short_scene_name(node))
    constraints = _boundary_constraint_records(nodes) if nodes else []
    constraint_nodes = {item["name"] for item in constraints}
    connections = _all_boundary_connections(
        nodes, constraint_nodes, include_internal=True
    ) if nodes else []
    return {
        "node_count": len(nodes),
        "constraints": [
            "{}: {} -> {}".format(
                item.get("type", "constraint"),
                ", ".join(item.get("targets", [])),
                item.get("driven", ""),
            )
            for item in constraints
        ],
        "connections": [
            "{} -> {}".format(item.get("source", ""), item.get("destination", ""))
            for item in connections
        ],
    }


def set_external_rig_system_active(root, active):
    """Reversibly attach or detach one user-authored system."""
    short = _short_scene_name(root)
    manifest = _get_store_json(POST_BUILD_EXTENSION_ATTR, {}) or {
        "schema": 1, "preserved": False, "roots": [],
        "constraints": [], "connections": [],
    }
    row = next(
        (item for item in manifest.get("roots", [])
         if _short_scene_name(item.get("node")) == short),
        None,
    )
    if row is None:
        node = _resolve_unique_node(short)
        if not node:
            raise RuntimeError("External rig system is missing: {}".format(short))
        parent = cmds.listRelatives(node, parent=True, fullPath=True) or []
        row = {
            "node": short,
            "parent": _short_scene_name(parent[0]) if parent else "",
            "world_matrix": [float(value) for value in cmds.xform(
                node, query=True, worldSpace=True, matrix=True
            )],
            "detached": False,
        }
        manifest.setdefault("roots", []).append(row)

    if not active and row.get("detached"):
        return row

    if active:
        node = _resolve_unique_node(short)
        parent = _resolve_unique_node(row.get("parent"))
        if not node or not parent:
            raise RuntimeError(
                "Cannot attach {} because its node or parent is missing.".format(short)
            )
        reparented = cmds.parent(node, parent, absolute=True) or []
        node = reparented[0] if reparented else _resolve_unique_node(short)
        if not node:
            raise RuntimeError("Maya did not return the reattached system root: {}".format(short))
        cmds.xform(node, worldSpace=True, matrix=row.get("world_matrix"))
        for record in manifest.get("constraints", []):
            if record.get("system") == short:
                _restore_constraint(record)
        for record in manifest.get("connections", []):
            if record.get("system") != short:
                continue
            source = _short_plug(record["source"])
            destination = _short_plug(record["destination"])
            if cmds.objExists(source) and cmds.objExists(destination):
                if not cmds.isConnected(source, destination):
                    cmds.connectAttr(source, destination, force=True)
        row["detached"] = False
    else:
        node = _resolve_unique_node(short)
        if not node:
            raise RuntimeError("External rig system is missing: {}".format(short))
        nodes = _system_hierarchy_nodes(short)
        constraints = _boundary_constraint_records(nodes)
        constraint_names = {item["name"] for item in constraints}
        connections = _all_boundary_connections(nodes, constraint_names)
        for item in constraints:
            item["system"] = short
        for item in connections:
            item["system"] = short
        manifest["constraints"] = [
            item for item in manifest.get("constraints", [])
            if item.get("system") != short
        ] + constraints
        manifest["connections"] = [
            item for item in manifest.get("connections", [])
            if item.get("system") != short
        ] + connections
        parent = cmds.listRelatives(node, parent=True, fullPath=True) or []
        row["parent"] = _short_scene_name(parent[0]) if parent else row.get("parent", "")
        row["world_matrix"] = [float(value) for value in cmds.xform(
            node, query=True, worldSpace=True, matrix=True
        )]
        for item in connections:
            if cmds.isConnected(item["source"], item["destination"]):
                cmds.disconnectAttr(item["source"], item["destination"])
        for item in constraints:
            if cmds.objExists(item["name"]):
                cmds.delete(item["name"])
        if not cmds.objExists(POST_BUILD_EXTENSION_GROUP):
            cmds.group(empty=True, world=True, name=POST_BUILD_EXTENSION_GROUP)
        cmds.parent(node, POST_BUILD_EXTENSION_GROUP, absolute=True)
        cmds.setAttr(POST_BUILD_EXTENSION_GROUP + ".visibility", 0)
        row["detached"] = True

    manifest["preserved"] = any(
        item.get("detached") for item in manifest.get("roots", [])
    )
    if not manifest["preserved"] and cmds.objExists(POST_BUILD_EXTENSION_GROUP):
        children = cmds.listRelatives(
            POST_BUILD_EXTENSION_GROUP, children=True, fullPath=True
        ) or []
        if not children:
            cmds.delete(POST_BUILD_EXTENSION_GROUP)
    _set_store_json(POST_BUILD_EXTENSION_ATTR, manifest)
    return row


def _restore_constraint(record):
    driven = _resolve_unique_node(record.get("driven"))
    targets = [_resolve_unique_node(name) for name in record.get("targets", [])]
    if not driven or not targets or any(target is None for target in targets):
        return None
    name = record.get("name") or ""
    if name and cmds.objExists(name):
        cmds.delete(name)
    command = getattr(cmds, record.get("type", ""), None)
    if command is None:
        return None
    create_kwargs = {"maintainOffset": True}
    if name:
        create_kwargs["name"] = name
    created = command(targets, driven, **create_kwargs)[0]
    aliases = command(created, query=True, weightAliasList=True) or []
    for alias, value in zip(aliases, record.get("weights", [])):
        cmds.setAttr(created + "." + alias, float(value))
    for attribute, value in (record.get("settings") or {}).items():
        plug = created + "." + attribute
        if cmds.objExists(plug) and not cmds.getAttr(plug, lock=True):
            try:
                cmds.setAttr(plug, value)
            except Exception:
                pass
    return created


def restore_post_build_extensions():
    """Reattach preserved extension systems to the newly generated rig."""
    manifest = _get_store_json(POST_BUILD_EXTENSION_ATTR, {}) or {}
    if not manifest.get("preserved"):
        return {"restored": False, "roots": [], "constraints": [], "connections": []}

    # A legacy manifest may contain fixed-module controls that older ownership
    # discovery mistook for user extensions.  Full Build has already recorded
    # the freshly generated ownership at this point; remove those stale rows
    # before they can pull face controls back beneath their former bind-joint
    # parents (for example ear/cheek/nose pads under ``origin``).
    owned, _base_joints, known_bases = _current_rig_ownership()
    builder_systems = set()
    retained_roots = []
    for row in manifest.get("roots", []):
        short = _short_scene_name(row.get("node"))
        if short and _is_builder_owned_extension_root(
                short, owned, known_bases):
            builder_systems.add(short)
            continue
        retained_roots.append(row)
    if builder_systems:
        manifest["roots"] = retained_roots
        manifest["constraints"] = [
            row for row in manifest.get("constraints", [])
            if _short_scene_name(row.get("system")) not in builder_systems
        ]
        manifest["connections"] = [
            row for row in manifest.get("connections", [])
            if _short_scene_name(row.get("system")) not in builder_systems
        ]

    restored_roots = []
    missing_parents = []
    for row in manifest.get("roots", []):
        node = _resolve_unique_node(row.get("node"))
        parent = _resolve_unique_node(row.get("parent"))
        if not node or not parent:
            missing_parents.append(row)
            continue
        current_parent = cmds.listRelatives(node, parent=True, fullPath=True) or []
        if current_parent and current_parent[0] == parent:
            restored_node = node
        else:
            reparented = cmds.parent(node, parent, absolute=True) or []
            restored_node = (
                reparented[0]
                if reparented
                else _resolve_unique_node(row.get("node"))
            )
        if restored_node:
            cmds.xform(
                restored_node,
                worldSpace=True,
                matrix=row.get("world_matrix"),
            )
        restored_roots.append(row["node"])
        row["detached"] = False

    restored_constraints = []
    for record in manifest.get("constraints", []):
        created = _restore_constraint(record)
        if created:
            restored_constraints.append(_short_scene_name(created))

    restored_connections = []
    for row in manifest.get("connections", []):
        source = _short_plug(row["source"])
        destination = _short_plug(row["destination"])
        if not cmds.objExists(source) or not cmds.objExists(destination):
            continue
        if not cmds.isConnected(source, destination):
            cmds.connectAttr(source, destination, force=True)
        restored_connections.append((source, destination))

    if cmds.objExists(POST_BUILD_EXTENSION_GROUP):
        remaining = cmds.listRelatives(
            POST_BUILD_EXTENSION_GROUP, children=True, fullPath=True
        ) or []
        if not remaining:
            cmds.delete(POST_BUILD_EXTENSION_GROUP)
    complete = not missing_parents
    if complete:
        manifest["preserved"] = False
        _set_store_json(POST_BUILD_EXTENSION_ATTR, manifest)
    print("[Rig Extensions] Restored {} root system(s).".format(len(restored_roots)))
    return {
        "restored": complete,
        "roots": restored_roots,
        "constraints": restored_constraints,
        "connections": restored_connections,
        "missing_parents": missing_parents,
    }
