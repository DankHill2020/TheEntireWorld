"""Register, rebuild and remove additional rig modules from saved scene records."""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import math
import uuid

import maya.api.OpenMaya as om
import maya.cmds as cmds

from maya_tools.Rigging.create_rig_core import (
    create_ik_fk_limb,
    create_joint_controls,
    setup_surface_rig_with_drivers,
)
from maya_tools.Rigging.limb_cleanup import _safe_delete_nodes
from maya_tools.Rigging.rig_node_records import (
    _find_saved_node as _resolve_node_reference,
    _node_reference,
    _read_rig_record as _get_store_json,
    _save_rig_record as _set_store_json,
)
from maya_tools.Rigging.rig_module_metadata import (
    _module_attr_name, clear_module_metadata, load_module_metadata, save_module_metadata,
)


DYNAMIC_MODULES_ATTR = "dynamicRigModules"
RIG_MODULE_IDS = (
    "Root / Origin", "Pelvis & Hips", "Spine", "Left Clavicle",
    "Right Clavicle", "Neck", "Head", "Left Arm", "Right Arm",
    "Left Leg", "Right Leg", "Brows (Left)", "Brows (Right)",
    "Eyes Aim", "Eyelids (Left)", "Eyelids (Right)",
    "Mouth & Lips", "Tongue", "Teeth", "Other Face Joints",
)


def get_dynamic_rig_modules():
    """Return ordered tool-authored module build records stored in the scene."""
    records = _get_store_json(DYNAMIC_MODULES_ATTR, []) or []
    return sorted(
        [record for record in records if isinstance(record, dict)],
        key=lambda record: int(record.get("order", 0)),
    )


def _save_dynamic_rig_modules(records):
    _set_store_json(DYNAMIC_MODULES_ATTR, list(records or []))


def _capture_new_nodes(before_uuids):
    """Capture all nodes created since a UUID snapshot."""
    captured = []
    for node in cmds.ls(long=True) or []:
        uuids = cmds.ls(node, uuid=True) or []
        if uuids and uuids[0] not in before_uuids:
            captured.append(_node_reference(node))
    return captured


def _scene_node_uuids():
    """Return all scene UUIDs without relying on Maya's argument-less ls mode."""
    uuids = set()
    for node in cmds.ls(long=True) or []:
        values = cmds.ls(node, uuid=True) or []
        if values:
            uuids.add(values[0])
    return uuids


def _dynamic_build_inputs(spec):
    joints = [_resolve_node_reference(item) for item in spec.get("joints", [])]
    missing = [item for item, joint in zip(spec.get("joints", []), joints) if not joint]
    if missing:
        raise RuntimeError("Dynamic module input joints are missing: {}".format(missing))
    parent = _resolve_node_reference(spec.get("parent")) if spec.get("parent") else None
    if spec.get("parent") and not parent:
        raise RuntimeError("Dynamic module parent is missing: {}".format(spec.get("parent")))
    return joints, parent


def _build_dynamic_module_record(record):
    """Build one registered module and refresh its generated-node ownership."""
    spec = dict(record.get("build_spec") or {})
    module_type = record.get("module_type")
    joints, parent = _dynamic_build_inputs(spec)
    before = _scene_node_uuids()
    result = None
    if module_type == "controls":
        result = create_joint_controls(
            joint_list=joints,
            control_shape=spec.get("control_shape", "cube"),
            root_parent=parent,
            sub_ctrls=bool(spec.get("sub_ctrls", False)),
            keep_constraint=bool(spec.get("keep_constraint", True)),
        )
    elif module_type == "surface_rig":
        result = setup_surface_rig_with_drivers(
            joint_list=joints,
            loft_name=spec.get("loft_name", "surface"),
            offset=float(spec.get("offset", 0.5)),
            driver_follicle_indices=spec.get("driver_follicle_indices"),
            side=spec.get("side", "c"),
            region=spec.get("region", "other"),
            root_parent=parent,
        )
    elif module_type in ("arm", "leg"):
        required = 3 if module_type == "arm" else 4
        if len(joints) < required:
            raise RuntimeError(
                "{} module requires at least {} ordered joints.".format(module_type.title(), required)
            )
        options = {}
        if spec.get("isolated"):
            joints, parent = _validate_limb_inputs(record["module_id"], module_type, joints, parent)
            options["module_prefix"] = _limb_prefix(record["module_id"])
        before_limb = _matrices(joints) if options else None
        result = create_ik_fk_limb(joints, parent, **options)
        # Maya's RP iteration can shift a perfectly good neutral skeleton.
        # Preserve the exact chain through FK when the default IK solve drifts.
        if before_limb and not _agree(before_limb, _matrices(joints)):
            cmds.setAttr(result["switch_ctrl"] + ".ikFkBlend", 0.)
            if not _agree(before_limb, _matrices(joints)):
                raise RuntimeError("Neither mode preserves the selected limb's original pose.")
        record["limb_controls"] = {
            "fk": _node_reference(result["fk_controls"][1]["ctrl"]),
            "ik": _node_reference(result["ik_ctrl"]),
            "pole": _node_reference(result["pv_ctrl"]),
            "switch": _node_reference(result["switch_ctrl"]),
        }
    else:
        raise RuntimeError("Unsupported dynamic rig module type: {}".format(module_type))

    generated = _capture_new_nodes(before)
    record["generated_nodes"] = generated
    record["built"] = True
    record["last_error"] = ""
    # Keep dynamic modules visible to the same metadata/detail infrastructure
    # as the fixed studio modules without relying on naming heuristics.
    generated_names = [item.get("name", "") for item in generated]
    generated_controls = []
    for item in generated:
        node = _resolve_node_reference(item)
        if not node or cmds.nodeType(node) != "transform":
            continue
        shapes = cmds.listRelatives(node, shapes=True, type="nurbsCurve") or []
        if shapes:
            generated_controls.append(item.get("name", ""))
    save_module_metadata(record["module_id"], {
        "module_type": module_type,
        "build_spec": spec,
        "joints": [item.get("name", "") for item in spec.get("joints", [])],
        "parent": (spec.get("parent") or {}).get("name", ""),
        "controls": generated_controls,
        "cleanup_nodes": generated_names,
        "built": True,
        "dynamic": True,
    })
    return result


def register_dynamic_rig_module(module_id, module_type, build_spec, build_now=True):
    """Register a tool-authored module and optionally build it immediately."""
    module_id = str(module_id or "").strip()
    if not module_id:
        raise ValueError("A unique module name is required.")
    if module_id in RIG_MODULE_IDS:
        raise ValueError(
            "'{}' is reserved for a standard rig module.".format(module_id)
        )
    records = get_dynamic_rig_modules()
    existing = next((item for item in records if item.get("module_id") == module_id), None)
    if existing and existing.get("built"):
        raise RuntimeError("Dynamic rig module already exists: {}".format(module_id))
    record = existing or {
        "module_id": module_id,
        "order": max([int(item.get("order", 0)) for item in records] + [0]) + 1,
    }
    record.update({
        "module_type": module_type,
        "build_spec": dict(build_spec or {}),
        "generated_nodes": [],
        "built": False,
        "enabled": True,
    })
    if not existing:
        records.append(record)
    if build_now:
        _build_dynamic_module_record(record)
    _save_dynamic_rig_modules(records)
    # Do not refresh the whole-tree ownership snapshot here: user-authored
    # extensions are attached during interactive module creation and must not
    # be accidentally claimed. _current_rig_ownership unions this module's
    # exact UUID inventory from metadata until the next full-build snapshot.
    return record


def remove_dynamic_rig_modules_for_rebuild():
    """Remove generated nodes while retaining every registered build recipe."""
    records = get_dynamic_rig_modules()
    removed = 0
    for record in reversed(records):
        nodes = []
        for reference in record.get("generated_nodes", []):
            node = _resolve_node_reference(reference)
            if node:
                nodes.append(node)
        # Delete deepest DAG paths first; Maya will naturally remove descendants.
        nodes.sort(key=lambda node: node.count("|"), reverse=True)
        removed += _safe_delete_nodes(nodes)
        record["generated_nodes"] = []
        record["built"] = False
        clear_module_metadata(record.get("module_id", ""))
    _save_dynamic_rig_modules(records)
    return removed


def rebuild_dynamic_rig_modules():
    """Rebuild all enabled dynamic modules in their original creation order."""
    records = get_dynamic_rig_modules()
    rebuilt = []
    failed = []
    for record in records:
        if not record.get("enabled", True):
            continue
        try:
            _build_dynamic_module_record(record)
            rebuilt.append(record.get("module_id"))
        except Exception as exc:
            record["built"] = False
            record["last_error"] = str(exc)
            failed.append({"module_id": record.get("module_id"), "error": str(exc)})
            print("[Dynamic Rig Module] Failed {}: {}".format(record.get("module_id"), exc))
    _save_dynamic_rig_modules(records)
    return {"rebuilt": rebuilt, "failed": failed}


def set_dynamic_rig_module_active(module_id, active):
    """Remove or rebuild one registered module while retaining its recipe."""
    records = get_dynamic_rig_modules()
    record = next(
        (item for item in records if item.get("module_id") == module_id), None
    )
    if record is None:
        raise ValueError("Unknown dynamic rig module: {}".format(module_id))
    if active:
        if not record.get("built"):
            record["enabled"] = True
            _build_dynamic_module_record(record)
    else:
        nodes = []
        for reference in record.get("generated_nodes", []):
            node = _resolve_node_reference(reference)
            if node:
                nodes.append(node)
        nodes.sort(key=lambda node: node.count("|"), reverse=True)
        _safe_delete_nodes(nodes)
        record["generated_nodes"] = []
        record["built"] = False
        record["enabled"] = False
        clear_module_metadata(module_id)
    _save_dynamic_rig_modules(records)
    return record


def dynamic_module_spec(joints, parent=None, **settings):
    """Create the persistent input specification used by rigging UI widgets."""
    spec = {
        "joints": [_node_reference(joint) for joint in joints],
        "parent": _node_reference(parent) if parent else None,
    }
    spec.update(settings)
    return spec


def _one_transform(name, joint=False):
    if not isinstance(name, str) or not name or any(c in name for c in ".*?[]"):
        raise ValueError("Supply exact Maya DAG names.")
    matches = cmds.ls(name, long=True) or []
    if (len(matches) != 1 or not cmds.objectType(matches[0], isAType="transform")
            or (joint and cmds.nodeType(matches[0]) != "joint")):
        raise ValueError("Select one unique {}: {}".format("joint" if joint else "transform", name))
    node = matches[0]
    selection = om.MSelectionList()
    selection.add(node)
    if selection.getDagPath(0).isInstanced():
        raise ValueError("Instanced inputs are ambiguous: " + node)
    return node


def _limb_prefix(module_id):
    return "limb_" + _module_attr_name(module_id) + "__"


def _validate_limb_inputs(module_id, module_type, joints, parent):
    if not isinstance(module_id, str) or not module_id.strip():
        raise ValueError("Enter a unique module name.")
    if (module_type not in ("arm", "leg") or not isinstance(joints, (list, tuple))
            or len(joints) not in ((3,) if module_type == "arm" else (4, 5))):
        raise ValueError("Choose three joints for an arm or four to five joints for a leg.")
    chain = [_one_transform(name, joint=True) for name in joints]
    root = _one_transform(parent)
    if root == chain[0] or root.startswith(chain[0] + "|"):
        raise ValueError("Choose a parent control outside the driven branch.")
    if cmds.ls(_limb_prefix(module_id) + "*"):
        raise ValueError("The scene already contains nodes for this limb name.")
    if not cmds.ikSystem(query=True, solve=True):
        raise ValueError("Enable Maya IK solving before attaching a limb.")
    for index, joint in enumerate(chain):
        if index and joint.rpartition("|")[0] != chain[index - 1]:
            raise ValueError("Choose joints in direct parent-to-child order.")
        if cmds.referenceQuery(joint, isNodeReferenced=True):
            raise ValueError("Build the limb in the skeleton's source file.")
        for channel in ("translate", "rotate", "scale"):
            for axis in "XYZ":
                plug = joint + "." + channel + axis
                if cmds.getAttr(plug, lock=True) or cmds.connectionInfo(plug, isDestination=True):
                    raise ValueError("Cannot replace a locked or driven channel: " + plug)
    positions = [_world_position(node) for node in chain]
    if any((a-b).length() < 1.e-6 for a, b in zip(positions, positions[1:])) or (
            positions[0] - positions[2]).length() < 1.e-6:
        raise ValueError("Separate the limb joints and the IK endpoint before building.")
    return chain, root


def _world_position(node):
    return om.MVector(*cmds.xform(node, query=True, worldSpace=True, translation=True))


def _matrices(nodes):
    return [cmds.xform(node, query=True, worldSpace=True, matrix=True) for node in nodes]


def preview_limb_module(module_id: str, module_type: str, joints: list, parent: str) -> dict:
    """Inspect the exact ordered branch and control before an approved native build."""
    chain, root = _validate_limb_inputs(module_id, module_type, joints, parent)
    module_id = module_id.strip()
    attr = _module_attr_name(module_id)
    known = list(RIG_MODULE_IDS) + [r["module_id"] for r in get_dynamic_rig_modules()]
    if any(_module_attr_name(name) == attr for name in known) or load_module_metadata(module_id):
        raise ValueError("That module name belongs to an existing or reserved system.")
    context = dict(module_id=module_id, module_type=module_type, joints=chain, parent=root,
                   inputs=dynamic_module_spec(chain, parent=root), world_matrices=_matrices(chain + [root]),
                   time=cmds.currentTime(query=True), scene=cmds.file(query=True, sceneName=True))
    encoded = json.dumps(context, sort_keys=True, allow_nan=False).encode("utf-8")
    return dict(context, context_fingerprint=hashlib.sha256(encoded).hexdigest())


def _resolve_controls(record):
    controls = {}
    for role, ref in record.get("limb_controls", {}).items():
        found = cmds.ls(ref["uuid"], long=True) or []
        if len(found) != 1:
            raise ValueError("Missing or ambiguous stored limb control: " + role)
        controls[role] = found[0]
    return controls


def inspect_limb_modules() -> dict:
    """Read studio module recipes, managed controls and independent external systems."""
    from maya_tools.Rigging.rig_extension_systems import get_external_rig_systems

    modules = []
    for record in get_dynamic_rig_modules():
        row = {field: record.get(field) for field in ("module_id", "module_type", "enabled", "built")}
        try:
            joints, parent = _dynamic_build_inputs(record["build_spec"])
            controls = _resolve_controls(record) if record.get("built") else {}
            row.update(joints=joints, parent=parent, controls=controls, can_test=bool(controls))
        except (RuntimeError, ValueError) as exc:
            row.update(can_test=False, issue=str(exc))
        modules.append(row)
    return dict(modules=modules, external_systems=get_external_rig_systems())


@contextmanager
def _pose_values(values):
    """Temporarily test controls via native plugs, preserving keys and Maya's undo stack."""
    changes = om.MDGModifier()
    for name, value in values.items():
        selection = om.MSelectionList()
        selection.add(name)
        plug = selection.getPlug(0)
        if plug.isLocked or plug.isDestination or not math.isfinite(value):
            raise ValueError("Cannot safely test locked, keyed or driven control: " + name)
        if name.endswith(".ikFkBlend"):
            changes.newPlugValueFloat(plug, value)
        elif ".rotate" in name:
            changes.newPlugValueMAngle(plug, om.MAngle(value, om.MAngle.uiUnit()))
        else:
            changes.newPlugValueMDistance(plug, om.MDistance(value, om.MDistance.uiUnit()))
    try:
        changes.doIt()
        yield
    finally:
        changes.undoIt()


def _pose_limb(joints, controls):
    """Probe the middle FK joint and a shortened IK reach on the actual driven skeleton."""
    start, _, tip = joints[:3]
    watched = joints + list(controls.values())
    prior = _matrices(watched)
    blend = controls["switch"] + ".ikFkBlend"
    original = cmds.getAttr(blend)
    try:
        with _pose_values({blend: 0.0}):
            before = _world_position(tip)
            reach = (before - _world_position(joints[1])).length()
            best = 0.
            for axis in "XYZ":
                plug = controls["fk"] + ".rotate" + axis
                angle = om.MAngle(8., om.MAngle.kDegrees).asUnits(om.MAngle.uiUnit())
                with _pose_values({plug: cmds.getAttr(plug) + angle}):
                    best = max(best, (_world_position(tip) - before).length())
                if best > .03 * reach:
                    break
            fk = dict(motion=best, ok=best > .03 * reach)
        with _pose_values({blend: 1.0}):
            ik = controls["ik"]
            target = _world_position(ik)
            shift = (_world_position(start) - target) * .05
            parent_mat = om.MMatrix(cmds.getAttr(ik + ".parentMatrix[0]"))
            local = shift * parent_mat.inverse()
            plugs = [ik + ".translate" + a for a in "XYZ"]
            before = _world_position(tip)
            with _pose_values({p: cmds.getAttr(p) + local[i] for i, p in enumerate(plugs)}):
                delta = _world_position(tip) - before
                error = (delta - shift).length()
                ik_result = dict(motion=delta.length(), target_error=error,
                                 ok=shift.length() > 1.e-7 and error < .05 * shift.length())
    finally:
        restored = _matrices(watched)
        if cmds.getAttr(blend) != original or not _agree(prior, restored):
            raise RuntimeError("The limb did not return to the original pose.")
    return dict(ok=fk["ok"] and ik_result["ok"], fk=fk, ik=ik_result, restored=True,
                blend=original)


def _agree(first, second):
    return all(math.isclose(x, y, abs_tol=1.e-5, rel_tol=1.e-6)
               for a, b in zip(first, second) for x, y in zip(a, b))


def test_limb_module(module_id: str) -> dict:
    """Retest saved module controls by UUID and verify original joint matrices after posing."""
    record = next((r for r in get_dynamic_rig_modules() if r["module_id"] == module_id), None)
    if not record or not record.get("built") or not record.get("limb_controls"):
        raise ValueError("Select a built limb with recorded controls.")
    joints, _ = _dynamic_build_inputs(record["build_spec"])
    controls = _resolve_controls(record)
    return dict(_pose_limb(joints, controls), module_id=module_id, joints=joints, controls=controls)


def attach_limb_module(module_id: str, module_type: str, joints: list, parent: str,
                       expected_context_fingerprint: str) -> dict:
    """Build a reviewed dynamic IK/FK branch as one undo step and test both modes."""
    preview = preview_limb_module(module_id, module_type, joints, parent)
    if preview["context_fingerprint"] != expected_context_fingerprint:
        raise ValueError("The rig, parent, scene or pose changed. Preview the limb again.")
    if not cmds.undoInfo(query=True, state=True):
        raise ValueError("Enable undo to attach a limb safely.")
    name = preview["module_id"]
    chunk = "Build extra limb " + uuid.uuid4().hex
    selection = cmds.ls(selection=True, long=True) or []
    spec = dict(preview["inputs"], isolated=True)
    cmds.undoInfo(openChunk=True, chunkName=chunk)
    try:
        try:
            register_dynamic_rig_module(name, module_type, spec)
            check = test_limb_module(name)
            if not check["ok"] or not _agree(preview["world_matrices"], _matrices(check["joints"] + [preview["parent"]])):
                raise RuntimeError("The new limb failed FK, IK or original-pose verification.")
            if selection:
                cmds.select(selection, replace=True, noExpand=True)
            else:
                cmds.select(clear=True)
        finally:
            cmds.undoInfo(closeChunk=True)
    except Exception:
        if cmds.undoInfo(query=True, undoName=True) == chunk:
            cmds.undo()
        raise
    return dict(check, module_type=module_type, parent=preview["parent"])
