"""Maya translation endpoint for Tech Connector's DCC-neutral rigging UI."""

from __future__ import annotations

import copy
import importlib
import json
import sys
from typing import Any

from maya import cmds

from maya_tools.Rigging import create_rig
from maya_tools.Rigging import joint_placer
from maya_tools.Rigging.undo_utils import undo_chunk
from maya_tools.Rigging.mocap import setup_hik
from tech_connector.services.dcc.rigging_workspace_service import (
    CharacterDefinition,
    RiggingOperationResult,
    auto_map_character,
    create_rig_mapping_marker,
    mirror_character_slots,
    twist_driver_contract,
    validate_character_definition,
)


HOST = "maya"


def reload_dependencies() -> str:
    """Refresh the complete Maya rig stack for bridge-driven operations."""
    global create_rig, joint_placer, setup_hik, twist_driver_contract, create_rig_mapping_marker

    contract = importlib.reload(importlib.import_module(
        "tech_connector.services.dcc.rigging_workspace_service"
    ))
    twist_driver_contract = contract.twist_driver_contract
    create_rig_mapping_marker = contract.create_rig_mapping_marker

    from maya_tools.Rigging import create_rig_core
    from maya_tools.Rigging import create_rig_modules
    from maya_tools.Rigging import enum_attrs
    from maya_tools.Rigging import joint_placement_regression, joint_placement_topology, joint_placement_reference_builder
    from maya_tools.Rigging import rig_template
    from maya_tools.Rigging import skinning_utils
    from maya_tools.Rigging import unreal_skeletal_export
    from maya_tools.Rigging import vehicle_rig
    from maya_tools.Utilities import dag, joints

    importlib.invalidate_caches()
    for module in (
            enum_attrs,
            skinning_utils,
            joints,
            dag,
            rig_template,
            vehicle_rig,
            joint_placement_topology,
            joint_placement_reference_builder,
            setup_hik,
            *getattr(create_rig_core, "_RIG_MODULES", ()),
            create_rig_core,
            *getattr(create_rig, "_RIG_BUILD_MODULES", ()),
            *getattr(joint_placer, "_PLACEMENT_MODULES", ()),
            joint_placer,
            joint_placement_regression,
            unreal_skeletal_export,
    ):
        importlib.reload(module)

    modules_name = "maya_tools.Rigging.create_rig_modules"
    if (
            sys.modules.get(modules_name) is not create_rig_modules
            or getattr(create_rig_modules, "__name__", None) != modules_name
    ):
        sys.modules.pop(modules_name, None)
        importlib.import_module(modules_name)
    else:
        importlib.reload(create_rig_modules)

    create_rig = importlib.reload(create_rig)
    setup_hik = sys.modules["maya_tools.Rigging.mocap.setup_hik"]
    return str(getattr(create_rig_core, "RIG_BUILD_REVISION", "unknown"))


def _result(ok: bool, capability: str, message: str = "", **kwargs: Any) -> dict[str, Any]:
    return RiggingOperationResult(ok, capability, HOST, message, **kwargs).to_dict()


def scene_joints() -> dict[str, Any]:
    joints = []
    for joint in cmds.ls(type="joint", long=True) or []:
        parent = cmds.listRelatives(joint, parent=True, type="joint", fullPath=True) or []
        depth = max(0, joint.count("|") - 1)
        joints.append({
            "id": joint,
            "native_id": joint,
            "name": joint.split("|")[-1],
            "parent_id": parent[0] if parent else "",
            "depth": depth,
            "local_matrix": [float(value) for value in cmds.xform(joint, query=True, objectSpace=True, matrix=True)],
            "world_matrix": [float(value) for value in cmds.xform(joint, query=True, worldSpace=True, matrix=True)],
        })
    return _result(True, "host.query", data={"joints": joints})


def selection() -> dict[str, Any]:
    return _result(True, "host.query", data={"selection": cmds.ls(selection=True, long=True) or []})


def execute(capability: str, payload: dict[str, Any]) -> dict[str, Any]:
    handler = globals().get("_op_" + str(capability).replace(".", "_"))
    if handler is None:
        return _result(False, capability, f"Maya translation is not implemented: {capability}")
    try:
        if str(capability).startswith(("rig.", "skin.", "retarget.")):
            with undo_chunk("Tech Connector: {}".format(capability)):
                return handler(dict(payload))
        return handler(dict(payload))
    except Exception as exc:
        return _result(False, capability, str(exc))


def _definition(value: Any) -> CharacterDefinition:
    if isinstance(value, CharacterDefinition):
        return value
    if isinstance(value, dict):
        if "schema" in value or "slots" in value:
            return CharacterDefinition.from_dict(value)
        return CharacterDefinition("Character", {str(key): str(node) for key, node in value.items() if node})
    raise ValueError("A portable character definition is required.")


def _maya_maps(definition: CharacterDefinition) -> tuple[dict[str, Any], dict[str, Any]]:
    body = copy.deepcopy(setup_hik.DEFAULT_JOINT_MAP)
    face = copy.deepcopy(setup_hik.DEFAULT_FACE_JOINT_MAP)
    for slot, joint in definition.slots.items():
        target = body if slot in body else face if slot in face else None
        if target is None:
            continue
        if "joints" in target[slot] and isinstance(joint, (list, tuple)):
            target[slot]["joints"] = list(joint)
        else:
            target[slot]["joint"] = str(joint)
    return body, face


def _op_definition_auto_map(payload: dict[str, Any]) -> dict[str, Any]:
    root = str(payload.get("root_joint") or "")
    rows = scene_joints()["data"]["joints"]
    if root:
        descendants = set(cmds.listRelatives(root, allDescendents=True, type="joint", fullPath=True) or []) | {root}
        rows = [row for row in rows if row["id"] in descendants]
    definition = auto_map_character(rows, name=str(payload.get("name") or "Character"), source_provider="maya", source_root=root)
    validation = validate_character_definition(definition, rows)
    return _result(True, "definition.auto_map", f"Mapped {len(definition.slots)} Maya joints.",
                   data={"definition": definition.to_dict(), "validation": validation.to_dict()}, warnings=validation.warnings)


def _op_definition_assign_slot(payload: dict[str, Any]) -> dict[str, Any]:
    definition = _definition(payload.get("definition"))
    joint = str(payload["joint"])
    if not cmds.objExists(joint) or cmds.nodeType(joint) != "joint":
        raise ValueError(f"Maya joint does not exist: {joint}")
    definition.slots[str(payload["slot"])] = joint
    return _result(True, "definition.assign_slot", "Assigned Maya character slot.", data={"definition": definition.to_dict()})


def _op_definition_clear_slot(payload: dict[str, Any]) -> dict[str, Any]:
    definition = _definition(payload.get("definition"))
    definition.slots.pop(str(payload["slot"]), None)
    return _result(True, "definition.clear_slot", "Cleared Maya character slot.", data={"definition": definition.to_dict()})


def _op_definition_mirror_slots(payload: dict[str, Any]) -> dict[str, Any]:
    definition = mirror_character_slots(_definition(payload.get("definition")), str(payload.get("source_side") or "left"))
    return _result(True, "definition.mirror_slots", "Mirrored Maya slot assignments.", data={"definition": definition.to_dict()})


def _op_definition_validate(payload: dict[str, Any]) -> dict[str, Any]:
    definition = _definition(payload["mapping"])
    validation = validate_character_definition(definition, scene_joints()["data"]["joints"])
    return _result(validation.ok, "definition.validate", "Definition is valid." if validation.ok else "Definition needs attention.",
                   data={"validation": validation.to_dict()}, warnings=validation.warnings)


def _op_definition_set_reference_pose(payload: dict[str, Any]) -> dict[str, Any]:
    definition = _definition(payload.get("definition"))
    definition.reference_pose = {
        joint: [float(value) for value in cmds.xform(joint, query=True, worldSpace=True, matrix=True)]
        for joint in set(definition.slots.values()) if cmds.objExists(joint)
    }
    return _result(True, "definition.set_reference_pose", "Captured Maya reference pose.",
                   changed_ids=list(definition.reference_pose), data={"definition": definition.to_dict()})


def _op_definition_import(payload: dict[str, Any]) -> dict[str, Any]:
    definition = _definition(payload["definition"])
    return _result(True, "definition.import", f"Loaded {definition.name} into the shared workspace.", data={"definition": definition.to_dict()})


def _op_definition_export(payload: dict[str, Any]) -> dict[str, Any]:
    definition = _definition(payload["definition"])
    return _result(True, "definition.export", f"Prepared {definition.name} for export.", data={"definition": definition.to_dict()})


_op_retarget_create_definition = _op_definition_import
_op_retarget_validate_definition = _op_definition_validate


def _op_rig_place_joints(payload: dict[str, Any]) -> dict[str, Any]:
    # Connector calls can arrive in a long-running Maya process whose module
    # objects predate the current tools checkout.  Match the native HIK UI's
    # Fit/Preview behavior and refresh the complete rig stack before placing.
    reload_dependencies()
    mesh = str(payload.get("mesh") or "")
    if not mesh:
        selected = cmds.ls(selection=True, long=True) or []
        mesh = selected[0] if selected else ""
    if not mesh:
        raise ValueError("Maya joint placement requires a mesh or mesh selection.")
    landmark_points = payload.get("landmark_points")
    landmark_report: dict[str, Any] = {}
    landmark_views = payload.get("landmark_views")
    calibrated = not landmark_points and landmark_views is not None
    solver = str(payload.get("solver") or "production")
    if calibrated:
        from tech_connector.services.multiview_landmark_service import (
            detect_and_triangulate_landmarks,
            triangulate_multiview_landmarks,
        )

        if solver.strip().lower() not in {"production", "hybrid", "volume", "ml_hybrid"}:
            raise ValueError("Calibrated landmarks require the production Maya placement solver.")
        if not isinstance(landmark_views, (list, tuple)) or len(landmark_views) < 2 or not all(
            isinstance(view, dict) for view in landmark_views
        ):
            raise ValueError("Supply at least two calibrated landmark views.")
        landmark_options = {
            "minimum_confidence": payload.get("minimum_landmark_confidence", 0.35),
            "maximum_ray_error": payload.get("maximum_landmark_ray_error"),
        }
        if any(view.get("image_path") for view in landmark_views):
            landmark_points, landmark_report = detect_and_triangulate_landmarks(
                landmark_views,
                model=str(payload.get("landmark_model") or ""),
                **landmark_options,
            )
        else:
            landmark_points, landmark_report = triangulate_multiview_landmarks(
                landmark_views,
                **landmark_options,
            )
        # Triangulation is generic. A model may return perfectly consistent
        # detections for names the body solver would silently ignore.
        for role in list(landmark_points):
            if role not in joint_placer.BUILD_ORDER or role == "origin":
                del landmark_points[role]
                landmark_report["accepted"].pop(role, None)
                landmark_report["rejected"][role] = "Unsupported Maya biped landmark."
        if not landmark_points:
            raise ValueError(
                "Multi-view detection did not produce any consistent Maya biped landmarks."
            )
    template = payload.get("template_path")
    options = {
        "solver": solver,
        "template_path": joint_placer.DEFAULT_PLACEMENT_TEMPLATE if template is None else str(template),
        "create_guides": bool(payload.get("create_guides", False)),
        "joint_map": payload.get("joint_map"),
        # A vision service can triangulate calibrated front/three-quarter/side
        # detections and submit the resulting scene-space landmarks here.
        "landmark_points": landmark_points,
        # Topology is an explicit project profile, never the default anatomy
        # source. This prevents same-count meshes from being treated as equal.
        "use_topology_reference": bool(payload.get("use_topology_reference", False)),
    }
    if bool(payload.get("preview", False)):
        preview = joint_placer.preview_biped_joint_placement(mesh, **options)
        return _result(
            True, "rig.place_joints", "Previewed Maya joint placement.",
            created_ids=list(preview.guides),
            data={"preview": vars(preview), "landmark_detection": landmark_report},
        )
    result = joint_placer.build_basic_biped_skeleton(
        mesh,
        # Consistent image rays can still invert a limb. Check the actual
        # post-mapping preview and enforce this before skeleton writes.
        require_review_free=calibrated,
        solver=options["solver"],
        template_path=options["template_path"],
        create_guides=options["create_guides"],
        joint_map=options["joint_map"],
        landmark_points=options["landmark_points"],
        use_topology_reference=options["use_topology_reference"],
        replace_existing=bool(payload.get("replace_existing", True)),
        require_interior=bool(payload.get("require_interior", False)),
        import_skin_weights=bool(payload.get("import_skin_weights", False)),
    )
    changed = [result.root_joint] + (
        cmds.listRelatives(result.root_joint, allDescendents=True, type="joint", fullPath=True) or []
    )
    return _result(
        True, "rig.place_joints", "Placed Maya character joints.",
        changed_ids=changed,
        data={"placement": vars(result), "landmark_detection": landmark_report},
        warnings=list(result.anatomical_issues),
    )


def _op_rig_set_t_pose(payload: dict[str, Any]) -> dict[str, Any]:
    definition = _definition(payload["definition"])
    body, _face = _maya_maps(definition)
    report = setup_hik.set_t_pose(joint_map=body)
    changed = [joint for joint in definition.slots.values() if cmds.objExists(joint)]
    return _result(
        True, "rig.set_t_pose", "Set Maya character T-pose.",
        changed_ids=changed, data={"report": report},
    )


def _mark_mapping_system_rig(definition: CharacterDefinition) -> dict[str, Any]:
    """Persist a DCC-visible identity that survives scene save and FBX user properties."""
    marker = create_rig_mapping_marker(definition, builder_host=HOST, behavior_revision=1)
    payload = json.dumps(marker, sort_keys=True, separators=(",", ":"))
    candidates = [
        str(definition.slots.get("Reference") or ""),
        str(definition.slots.get("Hips") or ""),
        "origin_ctrl",
        "root_ctrl",
    ]
    owner = next((node for node in candidates if node and cmds.objExists(node)), "")
    if owner:
        for name, value in (
            ("tcRigMappingMarker", payload),
            ("tcRigMappingFingerprint", marker["mapping_fingerprint"]),
            ("tcRigBuilder", marker["builder"]),
        ):
            plug = f"{owner}.{name}"
            if not cmds.attributeQuery(name, node=owner, exists=True):
                cmds.addAttr(owner, longName=name, dataType="string")
            cmds.setAttr(plug, str(value), type="string")
    return marker

def _op_rig_build_full(payload: dict[str, Any]) -> dict[str, Any]:
    from maya_tools.Rigging import skeleton_detection
    detection = skeleton_detection.detect_scene_skeleton()
    build_mode = str(
        payload.get("rig_type") or payload.get("skeleton_type") or "biped"
    ).strip().casefold()
    use_quadruped = build_mode == "quadruped" or (
        build_mode == "auto" and detection.get("skeleton_type") == "quadruped"
    )
    if use_quadruped and not payload.get("force_biped"):
        from maya_tools.Rigging import quadruped_rig
        before = set(cmds.ls(long=True) or [])
        result = quadruped_rig.build_quadruped_rig()
        created = sorted(set(cmds.ls(long=True) or []) - before)
        return _result(
            bool(result.get("ok")),
            "rig.build_full",
            "Built Maya quadruped rig from automatically generated modules.",
            created_ids=created,
            warnings=[row.get("reason", "") for row in result.get("skipped_modules") or []],
            data=result,
        )
    definition = _definition(payload["definition"])
    requested_modules = list(payload.get("modules") or [])
    if requested_modules:
        created = []
        warnings = []
        for module in requested_modules:
            try:
                result = _op_rig_build_module({"module": module, "definition": definition.to_dict(), "options": payload.get("options") or {}})
                created.extend(result.get("created_ids") or [])
            except Exception as exc:
                warnings.append(f"{module}: {exc}")
        marker = _mark_mapping_system_rig(definition) if not warnings else {}
        return _result(not warnings, "rig.build_full", f"Built {len(requested_modules) - len(warnings)} Maya rig modules.",
                       created_ids=created, warnings=warnings, data={"modules": requested_modules, "rig_mapping_identity": marker})
    body, face = _maya_maps(definition)
    before = set(cmds.ls(long=True) or [])
    result = create_rig.create_rig_from_mapping(body, face)
    created = sorted(set(cmds.ls(long=True) or []) - before)
    marker = _mark_mapping_system_rig(definition)
    return _result(True, "rig.build_full", "Built Maya control rig from the portable definition.",
                   created_ids=created, data={"maya_result": result, "rig_mapping_identity": marker})


def _op_rig_build_module(payload: dict[str, Any]) -> dict[str, Any]:
    definition = _definition(payload["definition"])
    body, face = _maya_maps(definition)
    module = str(payload["module"]).lower()
    routes = {
        "left_arm": (create_rig.rig_arm_module, ("l", body)),
        "right_arm": (create_rig.rig_arm_module, ("r", body)),
        "left_leg": (create_rig.rig_leg_module, ("l", body)),
        "right_leg": (create_rig.rig_leg_module, ("r", body)),
        "left_clavicle": (create_rig.rig_clavicle_module, ("l", body)),
        "right_clavicle": (create_rig.rig_clavicle_module, ("r", body)),
        "root": (create_rig.rig_root_module, (body,)),
        "pelvis": (create_rig.rig_pelvis_module, (body,)),
        "spine": (create_rig.rig_spine_module, (body,)),
        "neck": (create_rig.rig_neck_module, (body,)),
        "head": (create_rig.rig_head_module, (body, face)),
        "brows": (create_rig.rig_brows_module, ("l", face)),
        "eyes": (create_rig.rig_eyes_module, (face,)),
        "mouth": (create_rig.rig_mouth_module, (face,)),
        "tongue": (create_rig.rig_tongue_module, (face,)),
        "teeth": (create_rig.rig_teeth_module, (face,)),
    }
    if module not in routes:
        raise ValueError(f"Maya Create Rig has no module route for {module}")
    before = set(cmds.ls(long=True) or [])
    function, arguments = routes[module]
    function(*arguments)
    created = sorted(set(cmds.ls(long=True) or []) - before)
    return _result(True, "rig.build_module", f"Built Maya module {module}.", created_ids=created, data={"module": module})


def _op_rig_remove_module(payload: dict[str, Any]) -> dict[str, Any]:
    module = str(payload["module"]).lower()
    definition = _definition(payload.get("definition") or {"slots": {}})
    body, face = _maya_maps(definition)
    routes = {
        "left_arm": (create_rig.remove_arm_module, ("l", body)), "right_arm": (create_rig.remove_arm_module, ("r", body)),
        "left_leg": (create_rig.remove_leg_module, ("l", body)), "right_leg": (create_rig.remove_leg_module, ("r", body)),
        "root": (create_rig.remove_root_module, (body,)), "pelvis": (create_rig.remove_pelvis_module, (body,)),
        "spine": (create_rig.remove_spine_module, (body,)), "neck": (create_rig.remove_neck_module, (body,)),
        "head": (create_rig.remove_head_module, (body,)), "brows": (create_rig.remove_brows_module, ("l", face)),
        "eyes": (create_rig.remove_eyes_module, (face,)), "mouth": (create_rig.remove_mouth_module, (face,)),
        "tongue": (create_rig.remove_tongue_module, (face,)), "teeth": (create_rig.remove_teeth_module, (face,)),
    }
    if module not in routes:
        raise ValueError(f"Maya Create Rig has no removal route for {module}")
    function, arguments = routes[module]
    result = function(*arguments)
    return _result(True, "rig.remove_module", f"Removed Maya module {module}.", data={"maya_result": result})


def _op_rig_rebuild_module(payload: dict[str, Any]) -> dict[str, Any]:
    _op_rig_remove_module(payload)
    result = _op_rig_build_module(payload)
    result["capability"] = "rig.rebuild_module"
    return result


def _op_rig_create_control(payload: dict[str, Any]) -> dict[str, Any]:
    target = str(payload["target"])
    result = create_rig.create_joint_controls(
        [target], control_shape=str(payload.get("shape") or "circle"),
        root_parent=str(payload.get("parent") or "") or None,
        keep_constraint=bool(payload.get("constrain", True)),
    )
    controls = [str(row.get("ctrl")) for row in result or [] if row.get("ctrl")]
    return _result(True, "rig.create_control", "Created Maya control.", created_ids=controls, data={"controls": result})


def _op_rig_create_constraint(payload: dict[str, Any]) -> dict[str, Any]:
    kind = str(payload["type"]).lower()
    command = {
        "parent": cmds.parentConstraint, "point": cmds.pointConstraint, "orient": cmds.orientConstraint,
        "rotate": cmds.orientConstraint, "scale": cmds.scaleConstraint, "aim": cmds.aimConstraint,
        "pole_vector": cmds.poleVectorConstraint,
    }.get(kind)
    if command is None:
        raise ValueError(f"Unsupported Maya constraint: {kind}")
    axes = set(payload.get("axes") or ("x", "y", "z"))
    kwargs = {"maintainOffset": bool(payload.get("offset", True))}
    if kind in {"point", "orient", "scale", "parent"}:
        kwargs["skip"] = [axis for axis in ("x", "y", "z") if axis not in axes]
    nodes = command(*(list(payload["drivers"]) + [str(payload["driven"])]), **kwargs) or []
    return _result(True, "rig.create_constraint", f"Created Maya {kind} constraint.", created_ids=nodes)


def _op_rig_create_ik_fk_limb(payload: dict[str, Any]) -> dict[str, Any]:
    result = create_rig.create_ik_fk_limb([payload["start"], payload["mid"], payload["end"]], payload.get("parent"))
    return _result(True, "rig.create_ik_fk_limb", "Created Maya IK/FK limb.", data={"maya_result": result})


def _op_rig_create_space_switch(payload: dict[str, Any]) -> dict[str, Any]:
    result = create_rig.create_space_switch(
        driven=str(payload["driven"]), targets=list(payload["targets"]),
        attr_name=str(payload.get("name") or "space"), constraint_type=str(payload.get("mode") or "parent"),
        default_index=int(payload.get("active", 0) or 0),
    )
    return _result(True, "rig.create_space_switch", "Created Maya space switch.", data={"maya_result": result})


def _op_rig_create_ribbon(payload: dict[str, Any]) -> dict[str, Any]:
    result = create_rig.setup_surface_rig_with_drivers(
        list(payload["joint_chain"]),
        loft_name=str(payload.get("name") or payload.get("module") or "surface"),
        offset=max(0.001, abs(float(payload.get("width", 0.5) or 0.5))),
        driver_follicle_indices=payload.get("driver_follicle_indices"),
        side=str(payload.get("side") or "c"),
        region=str(payload.get("region") or payload.get("module") or "other"),
        root_parent=str(payload.get("parent") or "") or None,
    )
    return _result(True, "rig.create_ribbon", "Created Maya ribbon/surface rig.", data={"maya_result": result})


def _op_skin_surface_spatial_smooth_brush(payload: dict[str, Any]) -> dict[str, Any]:
    from maya_tools.Rigging import skinning_utils

    result = skinning_utils.activate_surface_spatial_smooth_brush(
        radius=float(payload.get("radius", 1.0)),
        strength=float(payload.get("strength", 0.5)),
        iterations=int(payload.get("iterations", 1)),
        max_influences=int(payload.get("max_influences", 8)),
        normal_angle=float(payload.get("normal_angle", 120.0)),
        max_neighbors=int(payload.get("max_neighbors", 96)),
    )
    return _result(True, "skin.surface_spatial_smooth_brush",
                   "Activated Maya surface-spatial skin smoothing brush.", data=result)


def _op_rig_create_twist(payload: dict[str, Any]) -> dict[str, Any]:
    settings = twist_driver_contract(
        str(payload["start"]),
        parent=str(payload.get("parent") or payload["start"]),
        module=str(payload.get("module") or ""),
        overrides=payload,
    )
    result = create_rig.create_twist_driver(
        payload["start"], payload["end"],
        str(payload.get("parent") or ""), str(payload.get("surface") or ""),
        constraint_settings=payload,
    )
    return _result(
        True,
        "rig.create_twist",
        "Created Maya twist distribution.",
        data={"maya_result": result, "constraint_settings": settings},
    )


def _op_rig_create_motion_path(payload: dict[str, Any]) -> dict[str, Any]:
    node = cmds.pathAnimation(payload["target"], curve=payload["curve"], follow=bool(payload.get("follow", True)))
    return _result(True, "rig.create_motion_path", "Created Maya motion path.", created_ids=[node])


def _op_rig_create_curve_joints(payload: dict[str, Any]) -> dict[str, Any]:
    result = create_rig.create_joints_along_curve(
        payload["curve"],
        joint_count=int(payload.get("joint_count", 5) or 5),
        keep_attached=bool(payload.get("keep_attached", True)),
        name_prefix=payload.get("name_prefix"),
    )
    return _result(
        True,
        "rig.create_curve_joints",
        f"Created {len(result['joints'])} Maya joints along the curve.",
        created_ids=list(result["joints"]),
        data=result,
    )


def _op_rig_create_reverse_foot(payload: dict[str, Any]) -> dict[str, Any]:
    joints = create_rig.create_rfl_joints_template(str(payload.get("side") or "l"), payload["ankle"], payload["ball"], payload["toe"])
    return _result(True, "rig.create_reverse_foot", "Created Maya reverse-foot template.", created_ids=list(joints or []))


def _op_rig_store_connections(payload: dict[str, Any]) -> dict[str, Any]:
    controls = list(payload.get("controls") or cmds.ls("*_ctrl", type="transform") or [])
    data = create_rig.store_rig_connections(controls, str(payload["module"]))
    return _result(True, "rig.store_connections", "Stored Maya rig connections.", data={"connections": data})


def _op_rig_restore_connections(payload: dict[str, Any]) -> dict[str, Any]:
    data = create_rig.restore_rig_connections(str(payload["module"]))
    return _result(True, "rig.restore_connections", "Restored Maya rig connections.", data={"connections": data})


def _op_rig_create_face_module(payload: dict[str, Any]) -> dict[str, Any]:
    return _op_rig_build_module(payload)


def _op_retarget_solve_pose(payload: dict[str, Any]) -> dict[str, Any]:
    definition = _definition(payload["target"])
    pose = dict(payload["source"])
    changed = []
    for slot, joint in definition.slots.items():
        matrix = pose.get(slot)
        if cmds.objExists(joint) and isinstance(matrix, (list, tuple)) and len(matrix) == 16:
            cmds.xform(joint, worldSpace=True, matrix=list(matrix))
            changed.append(joint)
    return _result(True, "retarget.solve_pose", f"Solved {len(changed)} Maya joints.", changed_ids=changed)


_op_retarget_preview = _op_retarget_solve_pose


def _op_retarget_bake(payload: dict[str, Any]) -> dict[str, Any]:
    targets = list(_definition(payload["target"]).slots.values())
    start, end = payload["range"]
    cmds.bakeResults(targets, time=(float(start), float(end)), simulation=True,
                     sampleBy=float(payload.get("sample_rate", 1) or 1))
    return _result(True, "retarget.bake", "Baked retargeted Maya animation.", changed_ids=targets)


def _op_retarget_transfer_take(payload: dict[str, Any]) -> dict[str, Any]:
    return _result(True, "retarget.transfer_take", "Take metadata accepted for Maya bake/export.", data={"take": payload["take"]})


def _op_rig_set_ik_fk_blend(payload: dict[str, Any]) -> dict[str, Any]:
    plug = str(payload["limb"])
    if "." not in plug:
        plug += ".ikFk"
    cmds.setAttr(plug, float(payload["blend"]))
    return _result(True, "rig.set_ik_fk_blend", "Updated Maya IK/FK blend.", changed_ids=[plug])


def _op_rig_set_space(payload: dict[str, Any]) -> dict[str, Any]:
    plug = str(payload["space_switch"])
    if "." not in plug:
        plug += ".space"
    cmds.setAttr(plug, int(payload["space"]))
    return _result(True, "rig.set_space", "Updated Maya active space.", changed_ids=[plug])


def _op_rig_create_mesh_attachment(payload: dict[str, Any]) -> dict[str, Any]:
    nodes = cmds.geometryConstraint(payload["mesh"], payload["driven"]) or []
    return _result(True, "rig.create_mesh_attachment", "Created Maya geometry attachment.", created_ids=nodes)


def _op_rig_create_pose_reader(payload: dict[str, Any]) -> dict[str, Any]:
    node = cmds.createNode("angleBetween", name=str(payload.get("name") or "tc_poseReader"))
    return _result(True, "rig.create_pose_reader", "Created Maya pose reader node.", created_ids=[node])


def _op_rig_edit_control_shape(payload: dict[str, Any]) -> dict[str, Any]:
    control = str(payload["control"])
    positions = payload.get("cv_positions")
    if positions:
        for index, position in enumerate(positions):
            cmds.xform(f"{control}.cv[{index}]", objectSpace=True, translation=position)
    return _result(True, "rig.edit_control_shape", "Updated Maya control shape.", changed_ids=[control])
