"""FACS control authoring and runtime-to-DCC facial shape resolution."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import math
from typing import Any, Mapping, Sequence

from tech_connector.game_engine.deformation.blend_shape import set_blend_shape_weights
from tech_connector.game_engine.authoring.pose_space_deformer_service import (
    evaluate_pose_space_correctives,
    pose_space_corrective_from_dict,
)
from tech_connector.game_engine.authoring.facial_corrective_joint_service import (
    build_facial_corrective_joint_rig,
    compile_facial_corrective_evaluation_plan,
    evaluate_facial_corrective_joints,
    resolve_facial_control_interactions,
)


FACS_RIG_SCHEMA = "tech_connector.facs_facial_rig.v1"


@dataclass(frozen=True)
class FACSOutput:
    target: str
    scale: float = 1.0
    combine: str = "add"


@dataclass(frozen=True)
class FACSControl:
    control_id: str
    label: str
    action_unit: str
    region: str
    side: str = "center"
    minimum: float = 0.0
    maximum: float = 1.0
    outputs: tuple[FACSOutput, ...] = ()

    def validated(self) -> "FACSControl":
        if not self.control_id or not self.label or not self.action_unit or not self.outputs:
            raise ValueError("FACS controls require an id, label, action unit, and output.")
        if self.side not in {"left", "right", "center"} or self.minimum >= self.maximum:
            raise ValueError("FACS controls require a valid side and increasing limits.")
        if any(output.combine not in {"add", "max", "replace"} for output in self.outputs):
            raise ValueError("FACS output combine mode must be add, max, or replace.")
        return self


def _control(identifier: str, label: str, au: str, region: str, target: str, *, side: str = "center") -> FACSControl:
    return FACSControl(identifier, label, au, region, side, outputs=(FACSOutput(target),))


def default_facs_controls() -> tuple[FACSControl, ...]:
    """Return a production-friendly FACS/ARKit-compatible control set."""

    bilateral = (
        ("inner_brow_raise", "Inner Brow Raiser", "AU1", "brow", "browInnerUp"),
        ("outer_brow_raise", "Outer Brow Raiser", "AU2", "brow", "browOuterUp"),
        ("brow_lower", "Brow Lowerer", "AU4", "brow", "browDown"),
        ("upper_lid_raise", "Upper Lid Raiser", "AU5", "eye", "eyeWide"),
        ("cheek_raise", "Cheek Raiser", "AU6", "cheek", "cheekSquint"),
        ("lid_tighten", "Lid Tightener", "AU7", "eye", "eyeSquint"),
        ("nose_wrinkle", "Nose Wrinkler", "AU9", "nose", "noseSneer"),
        ("upper_lip_raise", "Upper Lip Raiser", "AU10", "mouth", "mouthUpperUp"),
        ("smile", "Lip Corner Puller", "AU12", "mouth", "mouthSmile"),
        ("dimple", "Dimpler", "AU14", "mouth", "mouthDimple"),
        ("frown", "Lip Corner Depressor", "AU15", "mouth", "mouthFrown"),
        ("lip_stretch", "Lip Stretcher", "AU20", "mouth", "mouthStretch"),
        ("blink", "Eyes Closed", "AU43", "eye", "eyeBlink"),
    )
    controls: list[FACSControl] = []
    for identifier, label, au, region, target in bilateral:
        for side, suffix in (("left", "_L"), ("right", "_R")):
            controls.append(_control(
                identifier + suffix, f"{label} {side.title()}", au, region,
                target + ("Left" if side == "left" else "Right"), side=side,
            ))
    controls.extend((
        _control("jaw_open", "Jaw Drop", "AU26", "jaw", "jawOpen"),
        _control("jaw_forward", "Jaw Thrust", "AU29", "jaw", "jawForward"),
        _control("jaw_left", "Jaw Left", "AD30", "jaw", "jawLeft"),
        _control("jaw_right", "Jaw Right", "AD30", "jaw", "jawRight"),
        _control("lips_part", "Lips Part", "AU25", "mouth", "mouthClose"),
        _control("mouth_funnel", "Lip Funneler", "AU22", "mouth", "mouthFunnel"),
        _control("mouth_pucker", "Lip Pucker", "AU18", "mouth", "mouthPucker"),
        _control("lip_press", "Lip Pressor", "AU24", "mouth", "mouthPress"),
        _control("chin_raise", "Chin Raiser", "AU17", "chin", "mouthShrugLower"),
        _control("cheek_puff", "Cheek Puff", "AD34", "cheek", "cheekPuff"),
        _control("tongue_out", "Tongue Show", "AD19", "tongue", "tongueOut"),
        _control("mouth_left", "Mouth Left", "AD32", "mouth", "mouthLeft"),
        _control("mouth_right", "Mouth Right", "AD32", "mouth", "mouthRight"),
        _control("mouth_roll_lower", "Lower Lip Roll", "AU28", "mouth", "mouthRollLower"),
        _control("mouth_roll_upper", "Upper Lip Roll", "AU28", "mouth", "mouthRollUpper"),
        _control("mouth_shrug_lower", "Lower Lip Shrug", "AD37", "mouth", "mouthShrugLower"),
        _control("mouth_shrug_upper", "Upper Lip Shrug", "AD37", "mouth", "mouthShrugUpper"),
        _control("brow_inner_up", "Inner Brow Raiser Center", "AU1", "brow", "browInnerUp"),
    ))
    for side, suffix, title in (("left", "_L", "Left"), ("right", "_R", "Right")):
        target_suffix = "Left" if side == "left" else "Right"
        controls.extend((
            _control("eye_look_down" + suffix, "Eye Look Down " + title, "AD61", "eye", "eyeLookDown" + target_suffix, side=side),
            _control("eye_look_in" + suffix, "Eye Look In " + title, "AD62", "eye", "eyeLookIn" + target_suffix, side=side),
            _control("eye_look_out" + suffix, "Eye Look Out " + title, "AD63", "eye", "eyeLookOut" + target_suffix, side=side),
            _control("eye_look_up" + suffix, "Eye Look Up " + title, "AD64", "eye", "eyeLookUp" + target_suffix, side=side),
            _control("mouth_lower_down" + suffix, "Lower Lip Depressor " + title, "AU16", "mouth", "mouthLowerDown" + target_suffix, side=side),
            _control("mouth_press" + suffix, "Lip Pressor " + title, "AU24", "mouth", "mouthPress" + target_suffix, side=side),
        ))
    return tuple(control.validated() for control in controls)


def facs_control_from_dict(value: Mapping[str, Any]) -> FACSControl:
    row = dict(value)
    outputs = tuple(
        FACSOutput(str(output.get("target") or ""), float(output.get("scale", 1.0)),
                   str(output.get("combine") or "add"))
        for output in row.get("outputs") or () if isinstance(output, Mapping)
    )
    return FACSControl(
        str(row.get("control_id") or row.get("id") or ""), str(row.get("label") or row.get("name") or ""),
        str(row.get("action_unit") or row.get("au") or "custom"), str(row.get("region") or "face"),
        str(row.get("side") or "center"), float(row.get("minimum", 0.0)), float(row.get("maximum", 1.0)), outputs,
    ).validated()


def build_facs_facial_rig(
    *, controls: Sequence[FACSControl | Mapping[str, Any]] | None = None,
    blend_shape_deformer_id: str = "", correctives: Sequence[Mapping[str, Any]] = (),
    corrective_joint_rig: Mapping[str, Any] | None = None,
    oral_cavity_profile: Mapping[str, float] | None = None,
    rig_id: str = "face_facs",
) -> dict[str, Any]:
    from tech_connector.game_engine.authoring.facial_performance_service import resolve_oral_cavity_profile

    resolved = [
        value.validated() if isinstance(value, FACSControl) else facs_control_from_dict(value)
        for value in (controls or default_facs_controls())
    ]
    if len({control.control_id for control in resolved}) != len(resolved):
        raise ValueError("FACS control ids must be unique.")
    return {
        "schema": FACS_RIG_SCHEMA, "facial_rig_version": 2, "rig_id": str(rig_id),
        "controls": [
            {**asdict(control), "id": control.control_id, "name": control.label,
             "type": control.action_unit, "outputs": [asdict(output) for output in control.outputs]}
            for control in resolved
        ],
        "blend_shape_deformer_id": str(blend_shape_deformer_id),
        "correctives": [dict(value) for value in correctives],
        "corrective_joint_rig": dict(corrective_joint_rig or build_facial_corrective_joint_rig()),
        "oral_cavity_profile": resolve_oral_cavity_profile(oral_cavity_profile),
        "solver": {"type": "facs", "output_standard": "arkit_52_compatible", "clamp_outputs": True},
        "fallback_policy": "blend_shapes_then_joint_animation_then_cache",
    }


def compile_facs_evaluation_plan(rig: Mapping[str, Any]) -> dict[str, Any]:
    """Validate immutable facial rig data once for repeated evaluation."""

    controls = tuple(facs_control_from_dict(value) for value in rig.get("controls") or ())
    corrective_rig = dict(rig.get("corrective_joint_rig") or build_facial_corrective_joint_rig())
    return {
        "schema": FACS_RIG_SCHEMA + ".evaluation_plan",
        "controls": controls,
        "correctives": tuple(
            value.validated() if hasattr(value, "validated") else pose_space_corrective_from_dict(value)
            for value in rig.get("correctives") or ()
        ),
        "corrective_joint_rig": corrective_rig,
        "oral_cavity_profile": dict(rig.get("oral_cavity_profile") or {}),
        "corrective_joint_plan": compile_facial_corrective_evaluation_plan(corrective_rig),
    }


def evaluate_facs_controls(
    rig: Mapping[str, Any], values: Mapping[str, float], *,
    evaluation_plan: Mapping[str, Any] | None = None,
    lod_level: int = 0,
) -> dict[str, Any]:
    plan = evaluation_plan if evaluation_plan is not None else compile_facs_evaluation_plan(rig)
    if plan.get("schema") != FACS_RIG_SCHEMA + ".evaluation_plan":
        raise ValueError("FACS evaluation plan schema is invalid.")
    controls = plan.get("controls") or ()
    authored = {str(key): float(value) for key, value in values.items()}
    normalized_controls: dict[str, float] = {}
    for control in controls:
        raw = authored.get(control.control_id, 0.0)
        if not math.isfinite(raw):
            raise ValueError(f"FACS control {control.control_id} must be finite.")
        value = min(control.maximum, max(control.minimum, raw))
        normalized = (value - control.minimum) / (control.maximum - control.minimum)
        normalized_controls[control.control_id] = normalized
    interactions = resolve_facial_control_interactions(
        normalized_controls, _validated_normalized=True,
    )
    normalized_controls = interactions["controls"]
    outputs: dict[str, float] = {}
    for control in controls:
        normalized = normalized_controls[control.control_id]
        for output in control.outputs:
            driven = max(0.0, min(1.0, normalized * output.scale))
            if output.combine == "replace":
                outputs[output.target] = driven
            elif output.combine == "max":
                outputs[output.target] = max(outputs.get(output.target, 0.0), driven)
            else:
                outputs[output.target] = min(1.0, outputs.get(output.target, 0.0) + driven)
    corrective_weights = evaluate_pose_space_correctives(
        plan.get("correctives") or (), normalized_controls,
    )
    outputs.update({key: max(outputs.get(key, 0.0), value) for key, value in corrective_weights.items()})
    joint_solution = evaluate_facial_corrective_joints(
        plan["corrective_joint_rig"],
        normalized_controls, corrective_weights=corrective_weights, resolve_interactions=False,
        evaluation_plan=plan["corrective_joint_plan"],
        lod_level=lod_level, sparse_output=True,
    )
    return {
        "controls": normalized_controls, "shape_weights": outputs,
        "corrective_weights": corrective_weights,
        "joint_transforms": joint_solution["joint_transforms"],
        "active_joint_drivers": joint_solution["active_drivers"],
        "control_interactions": interactions,
    }


def attach_facs_facial_rig(rig_graph: Any, rig: Mapping[str, Any], *, rig_id: str = "") -> str:
    payload = build_facs_facial_rig(
        controls=list(rig.get("controls") or ()) or None,
        blend_shape_deformer_id=str(rig.get("blend_shape_deformer_id") or ""),
        correctives=list(rig.get("correctives") or ()), rig_id=rig_id or str(rig.get("rig_id") or "face_facs"),
        corrective_joint_rig=dict(rig.get("corrective_joint_rig") or build_facial_corrective_joint_rig()),
        oral_cavity_profile=dict(rig.get("oral_cavity_profile") or {}),
    )
    identifier = str(payload["rig_id"])
    rigs = rig_graph.metadata.setdefault("facial_rigs", {})
    if identifier in rigs:
        raise ValueError(f"Facial rig already exists: {identifier}")
    rigs[identifier] = payload
    return identifier


def apply_facs_controls(rig_graph: Any, rig_id: str, values: Mapping[str, float]) -> dict[str, Any]:
    rig = dict((rig_graph.metadata.get("facial_rigs") or {}).get(str(rig_id)) or {})
    if not rig:
        raise KeyError(f"Facial rig does not exist: {rig_id}")
    result = evaluate_facs_controls(rig, values)
    blend_shape_id = str(rig.get("blend_shape_deformer_id") or "")
    if blend_shape_id:
        set_blend_shape_weights(
            rig_graph, blend_shape_id, dict(result["shape_weights"]),
            driver_values=dict(result["controls"]),
        )
    rig_graph.metadata.setdefault("facial_joint_poses", {})[str(rig_id)] = {
        "joint_transforms": dict(result["joint_transforms"]),
        "active_drivers": list(result["active_joint_drivers"]),
    }
    return {"rig_id": str(rig_id), **result}


def facs_dcc_contract(rig: Mapping[str, Any], destination: str) -> dict[str, Any]:
    target = str(destination or "portable").casefold()
    mappings = {
        "maya": "attributes plus blendShape driven keys or poseInterpolator correctives",
        "blender": "custom properties plus shape-key drivers",
        "houdini": "channel controls plus blendshapes SOP/CHOP drivers",
        "unreal": "animation curves plus morph targets or Control Rig/RigLogic adapters",
        "unity": "animation properties plus SkinnedMeshRenderer blend-shape weights",
        "portable": "TC FACS controls, semantic outputs, and multi-driver RBF correctives",
    }
    return {
        "schema": "tech_connector.facs_dcc_contract.v1", "destination": target,
        "native_mapping": mappings.get(target, mappings["portable"]),
        "control_count": len(list(rig.get("controls") or ())),
        "corrective_count": len(list(rig.get("correctives") or ())),
        "corrective_joint_count": len(list(dict(rig.get("corrective_joint_rig") or {}).get("joints") or ())),
        "corrective_joint_driver_count": len(list(dict(rig.get("corrective_joint_rig") or {}).get("drivers") or ())),
        "preserve_action_units": True, "fallback": "bake_shape_curves",
    }


_DCC_TRANSFER_CAPABILITIES: dict[str, dict[str, str]] = {
    "portable": {
        "semantic_controls": "native", "blend_shapes": "native", "pose_space_correctives": "native",
        "corrective_joints": "native", "calibration": "native", "wrinkle_drivers": "native",
        "surface_materials": "native", "expressions": "native", "oral_cavity": "native",
    },
    "maya": {
        "semantic_controls": "native", "blend_shapes": "native", "pose_space_correctives": "native",
        "corrective_joints": "native", "calibration": "native", "wrinkle_drivers": "native",
        "surface_materials": "adapter_required", "expressions": "native", "oral_cavity": "adapter_required",
    },
    "blender": {
        "semantic_controls": "native", "blend_shapes": "native", "pose_space_correctives": "adapter_required",
        "corrective_joints": "native", "calibration": "native", "wrinkle_drivers": "native",
        "surface_materials": "adapter_required", "expressions": "native", "oral_cavity": "adapter_required",
    },
    "houdini": {
        "semantic_controls": "native", "blend_shapes": "native", "pose_space_correctives": "adapter_required",
        "corrective_joints": "native", "calibration": "native", "wrinkle_drivers": "native",
        "surface_materials": "adapter_required", "expressions": "native", "oral_cavity": "adapter_required",
    },
    "unreal": {
        "semantic_controls": "native", "blend_shapes": "native", "pose_space_correctives": "adapter_required",
        "corrective_joints": "native", "calibration": "adapter_required", "wrinkle_drivers": "native",
        "surface_materials": "adapter_required", "expressions": "native", "oral_cavity": "adapter_required",
    },
    "unity": {
        "semantic_controls": "native", "blend_shapes": "native", "pose_space_correctives": "adapter_required",
        "corrective_joints": "native", "calibration": "adapter_required", "wrinkle_drivers": "adapter_required",
        "surface_materials": "adapter_required", "expressions": "native", "oral_cavity": "adapter_required",
    },
    "usd": {
        "semantic_controls": "bake_required", "blend_shapes": "native", "pose_space_correctives": "bake_required",
        "corrective_joints": "native", "calibration": "native", "wrinkle_drivers": "bake_required",
        "surface_materials": "adapter_required", "expressions": "bake_required", "oral_cavity": "native",
    },
    "fbx": {
        "semantic_controls": "bake_required", "blend_shapes": "native", "pose_space_correctives": "bake_required",
        "corrective_joints": "native", "calibration": "bake_required", "wrinkle_drivers": "bake_required",
        "surface_materials": "bake_required", "expressions": "bake_required", "oral_cavity": "bake_required",
    },
    "gltf": {
        "semantic_controls": "bake_required", "blend_shapes": "native", "pose_space_correctives": "bake_required",
        "corrective_joints": "native", "calibration": "bake_required", "wrinkle_drivers": "bake_required",
        "surface_materials": "bake_required", "expressions": "bake_required", "oral_cavity": "bake_required",
    },
}


def _transfer_digest(payload: Mapping[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def build_facial_dcc_transfer_package(rig: Mapping[str, Any], destination: str) -> dict[str, Any]:
    """Build a deterministic, loss-aware package for facial interchange.

    The package carries authored data as well as an explicit native/adapter/bake
    plan. Exporters must not treat an adapter or bake requirement as native
    support, which prevents a successful file export from silently dropping a
    facial layer.
    """

    from tech_connector.game_engine.assets.character_surface_material_service import (
        default_character_surface_material_set, validate_character_surface_material_set,
    )
    from tech_connector.game_engine.authoring.facial_performance_service import DEFAULT_WRINKLE_DRIVERS
    from tech_connector.game_engine.authoring.pose_space_deformer_service import build_pose_space_deformer

    aliases = {"ue": "unreal", "ue5": "unreal", "usdskel": "usd", "glb": "gltf"}
    target = aliases.get(str(destination or "portable").strip().casefold(), str(destination or "portable").strip().casefold())
    if target not in _DCC_TRANSFER_CAPABILITIES:
        raise ValueError("Unsupported facial transfer destination: " + target)

    facial = build_facs_facial_rig(
        controls=list(rig.get("controls") or ()) or None,
        blend_shape_deformer_id=str(rig.get("blend_shape_deformer_id") or ""),
        correctives=list(rig.get("correctives") or ()),
        corrective_joint_rig=dict(rig.get("corrective_joint_rig") or build_facial_corrective_joint_rig()),
        oral_cavity_profile=dict(rig.get("oral_cavity_profile") or {}),
        rig_id=str(rig.get("rig_id") or "face_facs"),
    )
    correctives = build_pose_space_deformer(
        list(facial.get("correctives") or ()),
        deformer_id=str(rig.get("pose_space_deformer_id") or "face_pose_space"),
        blend_shape_deformer_id=str(facial.get("blend_shape_deformer_id") or ""),
    )
    surfaces = dict(rig.get("surface_material_profile") or default_character_surface_material_set())
    surface_issues = validate_character_surface_material_set(surfaces)
    if any(issue["severity"] == "error" for issue in surface_issues):
        raise ValueError("Cannot transfer an invalid character surface material profile.")

    controls = {str(row["control_id"]): dict(row) for row in facial["controls"]}
    feature_plan = {
        feature: {
            "status": status,
            "must_bake": status == "bake_required",
            "must_install_adapter": status == "adapter_required",
        }
        for feature, status in _DCC_TRANSFER_CAPABILITIES[target].items()
    }
    core = {
        "schema": "tech_connector.facial_dcc_transfer_package.v1",
        "destination": target,
        "rig_id": facial["rig_id"],
        "feature_plan": feature_plan,
        "requires_bake": sorted(key for key, value in feature_plan.items() if value["must_bake"]),
        "requires_adapter": sorted(key for key, value in feature_plan.items() if value["must_install_adapter"]),
        "facial_assets": {
            "controls": [controls[key] for key in sorted(controls)],
            "expressions": [dict(row) for row in rig.get("expressions") or rig.get("poses") or () if isinstance(row, Mapping)],
            "pose_space_deformer": correctives,
            "corrective_joint_rig": dict(facial["corrective_joint_rig"]),
            "wrinkle_drivers": [dict(row) for row in rig.get("wrinkle_drivers") or DEFAULT_WRINKLE_DRIVERS],
            "surface_material_profile": surfaces,
            "oral_cavity_profile": dict(facial["oral_cavity_profile"]),
        },
        "fallback_policy": str(rig.get("fallback_policy") or facial["fallback_policy"]),
        "validation_policy": "fail_if_required_layer_has_no_native_adapter_or_bake_route",
    }
    return {**core, "content_hash": _transfer_digest(core)}


def validate_facial_dcc_transfer_package(package: Mapping[str, Any]) -> list[dict[str, str]]:
    """Validate completeness and integrity of a facial transfer package."""

    payload = dict(package); issues: list[dict[str, str]] = []
    if payload.get("schema") != "tech_connector.facial_dcc_transfer_package.v1":
        issues.append({"severity": "error", "code": "schema", "subject": "schema"})
    target = str(payload.get("destination") or "")
    if target not in _DCC_TRANSFER_CAPABILITIES:
        issues.append({"severity": "error", "code": "destination", "subject": "destination"})
    assets = dict(payload.get("facial_assets") or {})
    for name in ("controls", "expressions", "pose_space_deformer", "corrective_joint_rig", "wrinkle_drivers", "surface_material_profile", "oral_cavity_profile"):
        if name not in assets:
            issues.append({"severity": "error", "code": "missing_layer", "subject": name})
    plan = dict(payload.get("feature_plan") or {})
    if target in _DCC_TRANSFER_CAPABILITIES:
        for name in _DCC_TRANSFER_CAPABILITIES[target]:
            status = str(dict(plan.get(name) or {}).get("status") or "")
            if status not in {"native", "adapter_required", "bake_required"}:
                issues.append({"severity": "error", "code": "missing_route", "subject": name})
    supplied_hash = str(payload.pop("content_hash", ""))
    if not supplied_hash or supplied_hash != _transfer_digest(payload):
        issues.append({"severity": "error", "code": "content_hash", "subject": "content_hash"})
    return issues


_DCC_FEATURE_OPERATIONS: dict[str, dict[str, str]] = {
    "maya": {
        "semantic_controls": "create_control_attributes", "blend_shapes": "create_blend_shape_targets",
        "pose_space_correctives": "create_pose_interpolators", "corrective_joints": "create_corrective_joints",
        "calibration": "apply_bind_calibration", "wrinkle_drivers": "create_driven_material_attributes",
        "surface_materials": "translate_character_shading_networks", "expressions": "create_pose_library",
        "oral_cavity": "create_oral_contact_profile",
    },
    "blender": {
        "semantic_controls": "create_custom_properties", "blend_shapes": "create_shape_keys",
        "pose_space_correctives": "install_rbf_driver_graph", "corrective_joints": "create_armature_bones",
        "calibration": "apply_rest_pose_calibration", "wrinkle_drivers": "create_material_drivers",
        "surface_materials": "translate_character_node_materials", "expressions": "create_pose_assets",
        "oral_cavity": "create_oral_contact_profile",
    },
    "houdini": {
        "semantic_controls": "create_parameter_channels", "blend_shapes": "create_blendshape_sop",
        "pose_space_correctives": "install_chop_rbf_network", "corrective_joints": "create_kinefx_joints",
        "calibration": "apply_rest_transform_calibration", "wrinkle_drivers": "create_material_channels",
        "surface_materials": "translate_materialx_character_surfaces", "expressions": "create_pose_channels",
        "oral_cavity": "create_oral_contact_profile",
    },
    "unreal": {
        "semantic_controls": "create_animation_curves", "blend_shapes": "import_morph_targets",
        "pose_space_correctives": "install_control_rig_pose_driver", "corrective_joints": "create_control_rig_joints",
        "calibration": "install_control_rig_calibration", "wrinkle_drivers": "bind_material_parameters",
        "surface_materials": "create_character_material_instances", "expressions": "create_pose_assets",
        "oral_cavity": "install_oral_contact_profile",
    },
    "unity": {
        "semantic_controls": "create_animation_properties", "blend_shapes": "import_skinned_mesh_blend_shapes",
        "pose_space_correctives": "install_pose_driver_component", "corrective_joints": "create_skinned_transform_joints",
        "calibration": "install_avatar_calibration", "wrinkle_drivers": "install_material_property_driver",
        "surface_materials": "create_character_shader_materials", "expressions": "create_animation_clips",
        "oral_cavity": "install_oral_contact_profile",
    },
}


def _expected_feature_readback(status: str) -> str:
    return {"native": "created", "adapter_required": "adapter_applied", "bake_required": "baked"}[status]


def build_facial_dcc_application_plan(package: Mapping[str, Any]) -> dict[str, Any]:
    """Turn a validated transfer package into transactional host/export steps and readback gates."""

    issues = validate_facial_dcc_transfer_package(package)
    if issues:
        raise ValueError("Invalid facial transfer package: " + ", ".join(issue["code"] for issue in issues))
    payload = dict(package); target = str(payload["destination"])
    assets = dict(payload["facial_assets"]); feature_plan = dict(payload["feature_plan"])
    operations = _DCC_FEATURE_OPERATIONS.get(target, {})
    steps: list[dict[str, Any]] = []
    for index, feature in enumerate(_DCC_TRANSFER_CAPABILITIES[target], start=1):
        route = str(dict(feature_plan[feature])["status"])
        if target in {"usd", "fbx", "gltf"}:
            operation = ("write_" if route == "native" else "bake_and_write_") + feature
        elif target == "portable":
            operation = "preserve_" + feature
        else:
            operation = operations[feature]
        steps.append({
            "step": index, "feature": feature, "route": route,
            "operation": f"{target}.{operation}",
            "expected_readback_status": _expected_feature_readback(route),
            "failure_policy": "rollback_transaction",
        })
    expected_counts = {
        "controls": len(list(assets.get("controls") or ())),
        "expressions": len(list(assets.get("expressions") or ())),
        "correctives": len(list(dict(assets.get("pose_space_deformer") or {}).get("correctives") or ())),
        "corrective_joints": len(list(dict(assets.get("corrective_joint_rig") or {}).get("joints") or ())),
        "corrective_joint_drivers": len(list(dict(assets.get("corrective_joint_rig") or {}).get("drivers") or ())),
        "wrinkle_regions": len(list(assets.get("wrinkle_drivers") or ())),
        "surface_profiles": sum(
            1 for value in dict(assets.get("surface_material_profile") or {}).values()
            if isinstance(value, Mapping) and value.get("shading_model")
        ),
        "oral_cavity_profiles": 1 if assets.get("oral_cavity_profile") else 0,
    }
    return {
        "schema": "tech_connector.facial_dcc_application_plan.v1",
        "destination": target, "package_content_hash": str(payload["content_hash"]),
        "transaction": {
            "required": True, "checkpoint_before_apply": True,
            "rollback": "undo_transaction_or_delete_created_artifacts",
            "stale_context_guard": "verify_destination_scene_and_target_character_before_each_step",
        },
        "requires_live_host": target in _DCC_FEATURE_OPERATIONS,
        "steps": steps,
        "readback_spec": {
            "package_content_hash": str(payload["content_hash"]),
            "feature_statuses": {step["feature"]: step["expected_readback_status"] for step in steps},
            "counts": expected_counts,
            "require_artifact_ids": True,
            "live_host_session_required_for_live_claim": True,
        },
    }


def verify_facial_dcc_readback(
    package: Mapping[str, Any], readback: Mapping[str, Any],
) -> dict[str, Any]:
    """Fail closed unless a host/export readback proves every transferred facial layer."""

    plan = build_facial_dcc_application_plan(package)
    observed = dict(readback); expected = dict(plan["readback_spec"])
    checks: dict[str, bool] = {
        "destination_matches": str(observed.get("destination") or "") == str(plan["destination"]),
        "content_hash_matches": str(observed.get("package_content_hash") or "") == str(expected["package_content_hash"]),
    }
    observed_features = dict(observed.get("feature_statuses") or {})
    for feature, status in dict(expected["feature_statuses"]).items():
        checks[f"feature_{feature}"] = str(observed_features.get(feature) or "") == str(status)
    observed_counts = dict(observed.get("counts") or {})
    for name, count in dict(expected["counts"]).items():
        try: actual = int(observed_counts.get(name, -1))
        except (TypeError, ValueError): actual = -1
        checks[f"count_{name}"] = actual == int(count)
    artifact_ids = [str(value) for value in observed.get("artifact_ids") or () if str(value)]
    checks["artifact_ids_present"] = bool(artifact_ids)
    live_session = str(observed.get("live_host_session_id") or "")
    passed = all(checks.values())
    return {
        "schema": "tech_connector.facial_dcc_readback_receipt.v1",
        "status": "passed" if passed else "failed", "destination": plan["destination"],
        "package_content_hash": expected["package_content_hash"], "checks": checks,
        "failed_checks": [name for name, value in checks.items() if not value],
        "artifact_ids": artifact_ids, "live_host_verified": passed and bool(live_session),
        "live_host_session_id": live_session,
        "proof_level": "live_host" if passed and live_session else ("contract_readback" if passed else "failed"),
    }


__all__ = [
    "FACSControl", "FACSOutput", "FACS_RIG_SCHEMA", "apply_facs_controls",
    "attach_facs_facial_rig", "build_facs_facial_rig", "default_facs_controls",
    "build_facial_dcc_application_plan", "build_facial_dcc_transfer_package", "compile_facs_evaluation_plan",
    "evaluate_facs_controls", "facs_control_from_dict", "facs_dcc_contract",
    "validate_facial_dcc_transfer_package", "verify_facial_dcc_readback",
]
