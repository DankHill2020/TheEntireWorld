"""Layered facial corrective joints driven by semantic FACS controls.

The joint layer complements blend shapes: broad volume, jaw, cheeks, brows,
eyelids, lips, and nasolabial tissue can move through a portable skeleton while
high-frequency folds remain shape and wrinkle-map outputs.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import math
from typing import Any, Mapping, Sequence


FACIAL_CORRECTIVE_JOINT_SCHEMA = "tech_connector.facial_corrective_joint_rig.v1"
Vector3 = tuple[float, float, float]


DEFAULT_FACIAL_DEFORMATION_LIMITS: dict[str, dict[str, float]] = {
    "face": {"translation_m": 0.030, "rotation_degrees": 25.0},
    "jaw": {"translation_m": 0.045, "rotation_degrees": 35.0},
    "chin": {"translation_m": 0.030, "rotation_degrees": 25.0},
    "mouth": {"translation_m": 0.026, "rotation_degrees": 30.0},
    "nose": {"translation_m": 0.018, "rotation_degrees": 20.0},
    "eye": {"translation_m": 0.014, "rotation_degrees": 22.0},
    "cheek": {"translation_m": 0.026, "rotation_degrees": 24.0},
    "brow": {"translation_m": 0.018, "rotation_degrees": 22.0},
    "forehead": {"translation_m": 0.018, "rotation_degrees": 18.0},
    "tongue": {"translation_m": 0.050, "rotation_degrees": 35.0},
    "temple": {"translation_m": 0.014, "rotation_degrees": 15.0},
}


@dataclass(frozen=True)
class FacialCorrectiveJoint:
    joint_id: str
    parent_id: str
    region: str
    side: str = "center"
    bind_translation: Vector3 = (0.0, 0.0, 0.0)

    def validated(self) -> "FacialCorrectiveJoint":
        if not self.joint_id or not self.region:
            raise ValueError("Facial corrective joints require an id and region.")
        if self.side not in {"left", "right", "center"}:
            raise ValueError("Facial corrective joint side must be left, right, or center.")
        values = tuple(float(value) for value in self.bind_translation)
        if len(values) != 3 or not all(math.isfinite(value) for value in values):
            raise ValueError("Facial corrective joint bind translations require three finite values.")
        return FacialCorrectiveJoint(
            str(self.joint_id), str(self.parent_id), str(self.region), str(self.side), values,
        )


@dataclass(frozen=True)
class FacialJointDriver:
    driver_id: str
    control_id: str
    joint_id: str
    translation: Vector3 = (0.0, 0.0, 0.0)
    rotation: Vector3 = (0.0, 0.0, 0.0)
    scale: Vector3 = (0.0, 0.0, 0.0)
    weight: float = 1.0
    curve: str = "smoothstep"

    def validated(self) -> "FacialJointDriver":
        if not self.driver_id or not self.control_id or not self.joint_id:
            raise ValueError("Facial joint drivers require driver, control, and joint ids.")
        if self.curve not in {"linear", "smoothstep", "ease_in", "ease_out"}:
            raise ValueError("Facial joint driver curve is not supported.")
        vectors = []
        for values in (self.translation, self.rotation, self.scale):
            vector = tuple(float(value) for value in values)
            if len(vector) != 3 or not all(math.isfinite(value) for value in vector):
                raise ValueError("Facial joint driver transforms require three finite values.")
            vectors.append(vector)
        if not math.isfinite(self.weight):
            raise ValueError("Facial joint driver weight must be finite.")
        return FacialJointDriver(
            str(self.driver_id), str(self.control_id), str(self.joint_id),
            vectors[0], vectors[1], vectors[2], float(self.weight), str(self.curve),
        )


def _joint(
    identifier: str, parent: str, region: str, side: str = "center",
    bind_translation: Vector3 = (0.0, 0.0, 0.0),
) -> FacialCorrectiveJoint:
    return FacialCorrectiveJoint(identifier, parent, region, side, bind_translation)


def default_facial_corrective_joints() -> tuple[FacialCorrectiveJoint, ...]:
    """Return a layered, symmetric facial deformation skeleton."""

    joints = [
        _joint("face_root", "head", "face", bind_translation=(0.0, 0.045, 0.035)),
        _joint("jaw_corrective", "face_root", "jaw", bind_translation=(0.0, -0.090, 0.035)),
        _joint("chin_corrective", "jaw_corrective", "chin", bind_translation=(0.0, -0.040, 0.045)),
        _joint("upper_lip_center_corrective", "face_root", "mouth", bind_translation=(0.0, -0.025, 0.105)),
        _joint("lower_lip_center_corrective", "jaw_corrective", "mouth", bind_translation=(0.0, 0.035, 0.080)),
        _joint("nose_bridge_corrective", "face_root", "nose", bind_translation=(0.0, 0.060, 0.085)),
        _joint("nose_tip_corrective", "nose_bridge_corrective", "nose", bind_translation=(0.0, -0.045, 0.050)),
        _joint("forehead_center_corrective", "face_root", "forehead", bind_translation=(0.0, 0.115, 0.040)),
        _joint("tongue_base_corrective", "jaw_corrective", "tongue", bind_translation=(0.0, 0.020, 0.065)),
        _joint("tongue_tip_corrective", "tongue_base_corrective", "tongue", bind_translation=(0.0, 0.0, 0.080)),
    ]
    bilateral = (
        ("brow_inner", "face_root", "brow"),
        ("brow_mid", "face_root", "brow"),
        ("brow_outer", "face_root", "brow"),
        ("upper_lid", "face_root", "eye"),
        ("lower_lid", "face_root", "eye"),
        ("upper_lid_inner", "face_root", "eye"),
        ("upper_lid_outer", "face_root", "eye"),
        ("lower_lid_inner", "face_root", "eye"),
        ("lower_lid_outer", "face_root", "eye"),
        ("eye_ball", "face_root", "eye"),
        ("under_eye", "face_root", "eye"),
        ("cheek_upper", "face_root", "cheek"),
        ("cheek_lower", "face_root", "cheek"),
        ("nasolabial", "face_root", "cheek"),
        ("nose_wing", "nose_bridge_corrective", "nose"),
        ("upper_lip", "face_root", "mouth"),
        ("lower_lip", "jaw_corrective", "mouth"),
        ("lip_corner", "face_root", "mouth"),
        ("lip_corner_volume", "face_root", "mouth"),
        ("mouth_bag", "face_root", "mouth"),
        ("jawline", "jaw_corrective", "jaw"),
        ("temple", "face_root", "temple"),
        ("forehead", "face_root", "forehead"),
    )
    bilateral_positions = {
        "brow_inner": (0.034, 0.090, 0.082), "brow_mid": (0.066, 0.092, 0.078),
        "brow_outer": (0.100, 0.086, 0.066), "upper_lid": (0.065, 0.055, 0.094),
        "lower_lid": (0.065, 0.030, 0.094), "upper_lid_inner": (0.038, 0.054, 0.092),
        "upper_lid_outer": (0.094, 0.051, 0.083), "lower_lid_inner": (0.040, 0.032, 0.092),
        "lower_lid_outer": (0.092, 0.028, 0.082), "eye_ball": (0.065, 0.043, 0.084),
        "under_eye": (0.067, 0.005, 0.088), "cheek_upper": (0.085, -0.005, 0.078),
        "cheek_lower": (0.092, -0.042, 0.064), "nasolabial": (0.050, -0.018, 0.098),
        "nose_wing": (0.040, -0.050, 0.020), "upper_lip": (0.044, -0.027, 0.105),
        "lower_lip": (0.045, 0.035, 0.080), "lip_corner": (0.074, -0.045, 0.095),
        "lip_corner_volume": (0.078, -0.041, 0.078), "mouth_bag": (0.054, -0.055, 0.055),
        "jawline": (0.085, -0.010, 0.028), "temple": (0.118, 0.055, 0.020),
        "forehead": (0.075, 0.120, 0.035),
    }
    for stem, parent, region in bilateral:
        for side, suffix, mirror in (("left", "l", 1.0), ("right", "r", -1.0)):
            x, y, z = bilateral_positions[stem]
            joints.append(_joint(
                f"{stem}_{suffix}_corrective", parent, region, side,
                bind_translation=(x * mirror, y, z),
            ))
    return tuple(joint.validated() for joint in joints)


def _driver(
    control: str, joint: str, *, translation: Vector3 = (0.0, 0.0, 0.0),
    rotation: Vector3 = (0.0, 0.0, 0.0), scale: Vector3 = (0.0, 0.0, 0.0),
    weight: float = 1.0, curve: str = "smoothstep",
) -> FacialJointDriver:
    return FacialJointDriver(
        f"{control}__{joint}", control, joint, translation, rotation, scale, weight, curve,
    ).validated()


def _joint_lod_tier(joint_id: str) -> int:
    """Return the finest LOD tier required by a corrective joint."""

    identifier = str(joint_id)
    if identifier in {
        "face_root", "jaw_corrective", "chin_corrective", "upper_lip_center_corrective",
        "lower_lip_center_corrective", "nose_bridge_corrective", "nose_tip_corrective",
        "tongue_base_corrective", "tongue_tip_corrective",
    }:
        return 2
    if any(token in identifier for token in (
        "eye_ball_", "upper_lid_", "lower_lid_", "brow_inner_", "brow_mid_",
        "brow_outer_", "cheek_upper_", "lip_corner_", "upper_lip_", "lower_lip_",
        "nose_wing_", "jawline_",
    )) and not any(token in identifier for token in ("_inner_", "_outer_", "_volume_")):
        return 2
    if any(token in identifier for token in (
        "upper_lid_inner_", "upper_lid_outer_", "lower_lid_inner_", "lower_lid_outer_",
        "lip_corner_volume_", "mouth_bag_", "under_eye_", "nasolabial_", "cheek_lower_",
    )):
        return 1
    return 0


def default_facial_joint_drivers() -> tuple[FacialJointDriver, ...]:
    """Return volume-preserving joint drivers for the standard facial controls."""

    drivers = [
        _driver("jaw_open", "jaw_corrective", translation=(0.0, -0.018, 0.012), rotation=(22.0, 0.0, 0.0)),
        _driver("jaw_open", "chin_corrective", translation=(0.0, -0.012, 0.006), rotation=(8.0, 0.0, 0.0)),
        _driver("jaw_forward", "jaw_corrective", translation=(0.0, 0.0, 0.018)),
        _driver("jaw_left", "jaw_corrective", translation=(0.014, 0.0, 0.0), rotation=(0.0, 0.0, 3.0)),
        _driver("jaw_right", "jaw_corrective", translation=(-0.014, 0.0, 0.0), rotation=(0.0, 0.0, -3.0)),
        _driver("chin_raise", "chin_corrective", translation=(0.0, 0.008, 0.008), scale=(0.0, 0.03, 0.02)),
        _driver("mouth_funnel", "upper_lip_center_corrective", translation=(0.0, 0.0, 0.012), scale=(-0.05, 0.06, 0.04)),
        _driver("mouth_funnel", "lower_lip_center_corrective", translation=(0.0, 0.0, 0.012), scale=(-0.05, 0.06, 0.04)),
        _driver("mouth_pucker", "upper_lip_center_corrective", translation=(0.0, 0.0, 0.016), scale=(-0.09, 0.04, 0.06)),
        _driver("mouth_pucker", "lower_lip_center_corrective", translation=(0.0, 0.0, 0.016), scale=(-0.09, 0.04, 0.06)),
        _driver("lips_part", "lower_lip_center_corrective", translation=(0.0, -0.007, 0.002), rotation=(4.0, 0.0, 0.0)),
        _driver("lip_press", "upper_lip_center_corrective", translation=(0.0, -0.003, -0.006), scale=(0.02, -0.04, -0.03)),
        _driver("lip_press", "lower_lip_center_corrective", translation=(0.0, 0.003, -0.006), scale=(0.02, -0.04, -0.03)),
        _driver("mouth_roll_upper", "upper_lip_center_corrective", translation=(0.0, -0.006, -0.005), rotation=(-7.0, 0.0, 0.0)),
        _driver("mouth_roll_lower", "lower_lip_center_corrective", translation=(0.0, 0.006, -0.005), rotation=(7.0, 0.0, 0.0)),
        _driver("brow_inner_up", "forehead_center_corrective", translation=(0.0, 0.008, 0.002), scale=(0.0, 0.025, 0.0)),
        _driver("cheek_puff", "mouth_bag_l_corrective", translation=(0.006, 0.0, 0.014), scale=(0.08, 0.06, 0.10)),
        _driver("cheek_puff", "mouth_bag_r_corrective", translation=(-0.006, 0.0, 0.014), scale=(0.08, 0.06, 0.10)),
        _driver("mouth_left", "upper_lip_center_corrective", translation=(0.012, 0.0, 0.0)),
        _driver("mouth_left", "lower_lip_center_corrective", translation=(0.012, 0.0, 0.0)),
        _driver("mouth_right", "upper_lip_center_corrective", translation=(-0.012, 0.0, 0.0)),
        _driver("mouth_right", "lower_lip_center_corrective", translation=(-0.012, 0.0, 0.0)),
        _driver("mouth_shrug_upper", "upper_lip_center_corrective", translation=(0.0, 0.007, 0.003)),
        _driver("mouth_shrug_lower", "lower_lip_center_corrective", translation=(0.0, 0.006, 0.003)),
        _driver("tongue_out", "tongue_base_corrective", translation=(0.0, 0.0, 0.018), rotation=(-7.0, 0.0, 0.0)),
        _driver("tongue_out", "tongue_tip_corrective", translation=(0.0, 0.0, 0.032), rotation=(5.0, 0.0, 0.0)),
    ]
    for side, suffix, mirror in (("L", "l", 1.0), ("R", "r", -1.0)):
        drivers.extend((
            _driver(f"inner_brow_raise_{side}", f"brow_inner_{suffix}_corrective", translation=(0.0, 0.012, 0.002), rotation=(0.0, 0.0, -3.0 * mirror)),
            _driver(f"outer_brow_raise_{side}", f"brow_outer_{suffix}_corrective", translation=(0.0, 0.011, 0.001), rotation=(0.0, 0.0, 5.0 * mirror)),
            _driver(f"brow_lower_{side}", f"brow_mid_{suffix}_corrective", translation=(0.0, -0.009, 0.002), rotation=(0.0, 0.0, -4.0 * mirror)),
            _driver(f"blink_{side}", f"upper_lid_{suffix}_corrective", translation=(0.0, -0.007, 0.002), rotation=(-8.0, 0.0, 0.0)),
            _driver(f"blink_{side}", f"lower_lid_{suffix}_corrective", translation=(0.0, 0.003, 0.001), rotation=(3.0, 0.0, 0.0)),
            _driver(f"blink_{side}", f"upper_lid_inner_{suffix}_corrective", translation=(0.0, -0.006, 0.001), rotation=(-6.0, 0.0, 0.0)),
            _driver(f"blink_{side}", f"upper_lid_outer_{suffix}_corrective", translation=(0.0, -0.008, 0.002), rotation=(-9.0, 0.0, 0.0)),
            _driver(f"blink_{side}", f"lower_lid_inner_{suffix}_corrective", translation=(0.0, 0.002, 0.001), rotation=(2.0, 0.0, 0.0)),
            _driver(f"blink_{side}", f"lower_lid_outer_{suffix}_corrective", translation=(0.0, 0.004, 0.001), rotation=(4.0, 0.0, 0.0)),
            _driver(f"lid_tighten_{side}", f"upper_lid_{suffix}_corrective", translation=(0.0, -0.003, 0.002), scale=(0.01, -0.03, 0.02)),
            _driver(f"lid_tighten_{side}", f"lower_lid_{suffix}_corrective", translation=(0.0, 0.003, 0.002), scale=(0.01, -0.03, 0.02)),
            _driver(f"upper_lid_raise_{side}", f"upper_lid_{suffix}_corrective", translation=(0.0, 0.006, -0.001), rotation=(6.0, 0.0, 0.0)),
            _driver(f"cheek_raise_{side}", f"cheek_upper_{suffix}_corrective", translation=(0.004 * mirror, 0.008, 0.006), scale=(0.03, 0.04, 0.03)),
            _driver(f"cheek_raise_{side}", f"under_eye_{suffix}_corrective", translation=(0.0, 0.004, 0.003)),
            _driver(f"nose_wrinkle_{side}", f"nose_wing_{suffix}_corrective", translation=(0.003 * mirror, 0.005, 0.003), rotation=(0.0, 0.0, -4.0 * mirror)),
            _driver(f"upper_lip_raise_{side}", f"upper_lip_{suffix}_corrective", translation=(0.0, 0.008, 0.004), rotation=(-5.0, 0.0, 0.0)),
            _driver(f"smile_{side}", f"lip_corner_{suffix}_corrective", translation=(0.012 * mirror, 0.008, 0.003), rotation=(0.0, 0.0, 6.0 * mirror)),
            _driver(f"smile_{side}", f"nasolabial_{suffix}_corrective", translation=(0.004 * mirror, 0.005, 0.004), scale=(0.02, 0.04, 0.03)),
            _driver(f"smile_{side}", f"lip_corner_volume_{suffix}_corrective", translation=(0.006 * mirror, 0.005, 0.004), scale=(0.04, 0.05, 0.05)),
            _driver(f"dimple_{side}", f"lip_corner_volume_{suffix}_corrective", translation=(0.006 * mirror, 0.001, -0.004), scale=(0.04, -0.02, -0.05)),
            _driver(f"lip_stretch_{side}", f"lip_corner_{suffix}_corrective", translation=(0.010 * mirror, 0.0, -0.002), scale=(0.04, -0.03, -0.02)),
            _driver(f"frown_{side}", f"lip_corner_{suffix}_corrective", translation=(0.005 * mirror, -0.010, 0.001), rotation=(0.0, 0.0, -7.0 * mirror)),
            _driver(f"mouth_lower_down_{side}", f"lower_lip_{suffix}_corrective", translation=(0.0, -0.008, 0.003), rotation=(5.0, 0.0, 0.0)),
            _driver(f"mouth_press_{side}", f"mouth_bag_{suffix}_corrective", translation=(0.0, 0.0, -0.006), scale=(0.02, -0.04, -0.03)),
            _driver(f"eye_look_up_{side}", f"eye_ball_{suffix}_corrective", rotation=(-14.0, 0.0, 0.0)),
            _driver(f"eye_look_down_{side}", f"eye_ball_{suffix}_corrective", rotation=(12.0, 0.0, 0.0)),
            _driver(f"eye_look_in_{side}", f"eye_ball_{suffix}_corrective", rotation=(0.0, 12.0 * mirror, 0.0)),
            _driver(f"eye_look_out_{side}", f"eye_ball_{suffix}_corrective", rotation=(0.0, -14.0 * mirror, 0.0)),
        ))
    return tuple(driver.validated() for driver in drivers)


def _joint_from_dict(value: Mapping[str, Any]) -> FacialCorrectiveJoint:
    row = dict(value)
    return FacialCorrectiveJoint(
        str(row.get("joint_id") or row.get("id") or ""), str(row.get("parent_id") or row.get("parent") or ""),
        str(row.get("region") or "face"), str(row.get("side") or "center"),
        tuple(row.get("bind_translation") or (0.0, 0.0, 0.0)),
    ).validated()


def _driver_from_dict(value: Mapping[str, Any]) -> FacialJointDriver:
    row = dict(value)
    return FacialJointDriver(
        str(row.get("driver_id") or row.get("id") or ""), str(row.get("control_id") or row.get("control") or ""),
        str(row.get("joint_id") or row.get("joint") or ""), tuple(row.get("translation") or (0.0, 0.0, 0.0)),
        tuple(row.get("rotation") or (0.0, 0.0, 0.0)), tuple(row.get("scale") or (0.0, 0.0, 0.0)),
        float(row.get("weight", 1.0)), str(row.get("curve") or "smoothstep"),
    ).validated()


def build_facial_corrective_joint_rig(
    *, joints: Sequence[FacialCorrectiveJoint | Mapping[str, Any]] | None = None,
    drivers: Sequence[FacialJointDriver | Mapping[str, Any]] | None = None,
    rig_id: str = "face_corrective_joints",
) -> dict[str, Any]:
    resolved_joints = [value.validated() if isinstance(value, FacialCorrectiveJoint) else _joint_from_dict(value) for value in (joints or default_facial_corrective_joints())]
    resolved_drivers = [value.validated() if isinstance(value, FacialJointDriver) else _driver_from_dict(value) for value in (drivers or default_facial_joint_drivers())]
    joint_ids = {joint.joint_id for joint in resolved_joints}
    if len(joint_ids) != len(resolved_joints):
        raise ValueError("Facial corrective joint ids must be unique.")
    if len({driver.driver_id for driver in resolved_drivers}) != len(resolved_drivers):
        raise ValueError("Facial corrective driver ids must be unique.")
    missing = sorted({driver.joint_id for driver in resolved_drivers} - joint_ids)
    if missing:
        raise ValueError("Facial corrective drivers reference missing joints: " + ", ".join(missing))
    unresolved = sorted({joint.parent_id for joint in resolved_joints if joint.parent_id and joint.parent_id not in joint_ids and joint.parent_id != "head"})
    if unresolved:
        raise ValueError("Facial corrective joints reference missing parents: " + ", ".join(unresolved))
    return {
        "schema": FACIAL_CORRECTIVE_JOINT_SCHEMA, "rig_id": str(rig_id),
        "joints": [asdict(value) for value in resolved_joints],
        "drivers": [asdict(value) for value in resolved_drivers],
        "evaluation_order": [joint.joint_id for joint in resolved_joints],
        "joint_lod_tiers": {joint.joint_id: _joint_lod_tier(joint.joint_id) for joint in resolved_joints},
        "blend_mode": "additive_local_from_bind_pose",
        "volume_preservation": {"enabled": True, "method": "unit_determinant_compensation"},
        "deformation_limits": {
            region: dict(values) for region, values in DEFAULT_FACIAL_DEFORMATION_LIMITS.items()
        },
        "interaction_policy": {
            "method": "additive_then_anatomical_clamp", "reject_non_finite_controls": True,
            "report_saturation": True,
        },
        "lod_policy": {"lod0": "all", "lod1": "primary_and_secondary", "lod2": "primary", "lod3": "baked_shapes"},
    }


def calibrate_facial_corrective_joint_rig(
    rig: Mapping[str, Any], landmarks: Mapping[str, Sequence[float]], *,
    head_origin: Sequence[float] = (0.0, 0.0, 0.0), uniform_scale: float | None = None,
) -> dict[str, Any]:
    """Fit the portable corrective skeleton to head-local anatomical landmarks."""

    payload = build_facial_corrective_joint_rig(
        joints=list(rig.get("joints") or ()), drivers=list(rig.get("drivers") or ()),
        rig_id=str(rig.get("rig_id") or "face_corrective_joints"),
    )
    if isinstance(rig.get("deformation_limits"), Mapping):
        payload["deformation_limits"] = {
            str(region): dict(values)
            for region, values in dict(rig["deformation_limits"]).items()
        }
    if isinstance(rig.get("interaction_policy"), Mapping):
        payload["interaction_policy"] = dict(rig["interaction_policy"])

    def vector(value: Sequence[float], label: str) -> list[float]:
        result = [float(component) for component in value]
        if len(result) != 3 or not all(math.isfinite(component) for component in result):
            raise ValueError(f"Facial landmark {label} requires three finite values.")
        return result

    origin = vector(head_origin, "head_origin")
    aliases = {
        "face_center": "face_root", "jaw": "jaw_corrective", "chin": "chin_corrective",
        "nose_bridge": "nose_bridge_corrective", "nose_tip": "nose_tip_corrective",
        "forehead": "forehead_center_corrective", "mouth_upper": "upper_lip_center_corrective",
        "mouth_lower": "lower_lip_center_corrective", "eye_left": "eye_ball_l_corrective",
        "eye_right": "eye_ball_r_corrective", "mouth_corner_left": "lip_corner_l_corrective",
        "mouth_corner_right": "lip_corner_r_corrective", "cheek_left": "cheek_upper_l_corrective",
        "cheek_right": "cheek_upper_r_corrective", "brow_left": "brow_mid_l_corrective",
        "brow_right": "brow_mid_r_corrective",
    }
    target_landmarks: dict[str, list[float]] = {}
    joint_ids = {str(row["joint_id"]) for row in payload["joints"]}
    for raw_name, raw_value in landmarks.items():
        name = aliases.get(str(raw_name), str(raw_name))
        if name in joint_ids:
            target_landmarks[name] = vector(raw_value, str(raw_name))

    rows = {str(row["joint_id"]): dict(row) for row in payload["joints"]}

    def world_positions(bind_rows: Mapping[str, Mapping[str, Any]], root: Sequence[float]) -> dict[str, list[float]]:
        result: dict[str, list[float]] = {}
        remaining = set(bind_rows)
        for _pass in range(len(bind_rows) + 1):
            progressed = False
            for joint_id in list(remaining):
                row = bind_rows[joint_id]; parent = str(row.get("parent_id") or "")
                if parent not in {"", "head"} and parent not in result:
                    continue
                parent_position = list(root) if parent in {"", "head"} else result[parent]
                local = vector(row.get("bind_translation") or (0.0, 0.0, 0.0), joint_id)
                result[joint_id] = [parent_position[index] + local[index] for index in range(3)]
                remaining.remove(joint_id); progressed = True
            if not remaining or not progressed:
                break
        if remaining:
            raise ValueError("Facial corrective skeleton contains a parent cycle: " + ", ".join(sorted(remaining)))
        return result

    source_world = world_positions(rows, (0.0, 0.0, 0.0))
    if uniform_scale is None:
        left = target_landmarks.get("eye_ball_l_corrective")
        right = target_landmarks.get("eye_ball_r_corrective")
        if left is not None and right is not None:
            observed = math.dist(left, right)
            reference = math.dist(source_world["eye_ball_l_corrective"], source_world["eye_ball_r_corrective"])
            uniform_scale = observed / max(reference, 1.0e-8)
        else:
            uniform_scale = 1.0
    scale = float(uniform_scale)
    if not math.isfinite(scale) or not 0.1 <= scale <= 10.0:
        raise ValueError("Facial calibration scale must be finite and between 0.1 and 10.0.")

    target_world = {
        joint_id: [origin[axis] + position[axis] * scale for axis in range(3)]
        for joint_id, position in source_world.items()
    }
    target_world.update(target_landmarks)
    calibrated_rows: list[dict[str, Any]] = []
    for raw in payload["joints"]:
        row = dict(raw); joint_id = str(row["joint_id"]); parent = str(row.get("parent_id") or "")
        parent_position = origin if parent in {"", "head"} else target_world[parent]
        row["bind_translation"] = [target_world[joint_id][axis] - parent_position[axis] for axis in range(3)]
        calibrated_rows.append(row)
    calibrated_drivers = []
    for raw in payload["drivers"]:
        row = dict(raw); row["translation"] = [float(value) * scale for value in row.get("translation") or (0.0, 0.0, 0.0)]
        calibrated_drivers.append(row)
    calibrated = build_facial_corrective_joint_rig(
        joints=calibrated_rows, drivers=calibrated_drivers, rig_id=str(payload["rig_id"]),
    )
    calibrated["calibration"] = {
        "method": "head_local_landmarks", "uniform_scale": scale, "head_origin": origin,
        "matched_landmarks": sorted(target_landmarks), "matched_count": len(target_landmarks),
    }
    calibrated["deformation_limits"] = {
        region: {
            **dict(values),
            "translation_m": float(dict(values).get("translation_m", 0.02)) * scale,
        }
        for region, values in dict(payload.get("deformation_limits") or DEFAULT_FACIAL_DEFORMATION_LIMITS).items()
    }
    return calibrated


def _curve(value: float, curve: str) -> float:
    value = max(0.0, min(1.0, float(value)))
    if curve == "smoothstep":
        return value * value * (3.0 - 2.0 * value)
    if curve == "ease_in":
        return value * value
    if curve == "ease_out":
        return 1.0 - (1.0 - value) * (1.0 - value)
    return value


def resolve_facial_control_interactions(
    controls: Mapping[str, float],
    *, _validated_normalized: bool = False,
) -> dict[str, Any]:
    """Reconcile anatomically contradictory facial controls before deformation.

    Directional pairs cancel their shared component. Contact/opening controls
    are attenuated continuously rather than switched, which keeps animation
    curves stable while preventing double transforms and lip/eyelid fighting.
    """

    if _validated_normalized and isinstance(controls, dict):
        # The FACS evaluator owns this freshly allocated normalized map, so it
        # can be reconciled in place without another full facial-control copy.
        resolved = controls
    else:
        resolved = {}
        for key, raw in controls.items():
            value = float(raw)
            if not math.isfinite(value):
                raise ValueError(f"Facial control {key} must be finite.")
            resolved[str(key)] = max(0.0, min(1.0, value))
    reconciled: list[dict[str, Any]] = []

    directional_pairs = [
        ("jaw_left", "jaw_right"), ("mouth_left", "mouth_right"),
    ]
    for suffix in ("_L", "_R"):
        directional_pairs.extend((
            ("eye_look_up" + suffix, "eye_look_down" + suffix),
            ("eye_look_in" + suffix, "eye_look_out" + suffix),
        ))
    for first, second in directional_pairs:
        overlap = min(resolved.get(first, 0.0), resolved.get(second, 0.0))
        if overlap > 1.0e-8:
            resolved[first] -= overlap; resolved[second] -= overlap
            reconciled.append({"type": "opposed_direction", "controls": [first, second], "amount": overlap})

    for suffix in ("_L", "_R"):
        blink_key = "blink" + suffix; wide_key = "upper_lid_raise" + suffix
        blink = resolved.get(blink_key, 0.0); wide = resolved.get(wide_key, 0.0)
        if blink > 0.0 and wide > 0.0:
            adjusted = wide * (1.0 - blink * 0.9)
            resolved[wide_key] = adjusted
            reconciled.append({
                "type": "lid_contact", "controls": [blink_key, wide_key],
                "amount": wide - adjusted,
            })

    opening = max(resolved.get("jaw_open", 0.0), resolved.get("lips_part", 0.0))
    press = resolved.get("lip_press", 0.0)
    if opening > 0.0 and press > 0.0:
        adjusted = press * (1.0 - opening * 0.92)
        resolved["lip_press"] = adjusted
        reconciled.append({
            "type": "lip_contact", "controls": ["lip_press", "jaw_open", "lips_part"],
            "amount": press - adjusted,
        })

    return {
        "schema": FACIAL_CORRECTIVE_JOINT_SCHEMA + ".control_interactions",
        "controls": resolved,
        "reconciled": reconciled,
        "reconciled_count": len(reconciled),
        "anatomically_consistent": True,
    }


def compile_facial_corrective_evaluation_plan(rig: Mapping[str, Any]) -> dict[str, Any]:
    """Validate static corrective data once for allocation-bounded repeated evaluation."""

    joints = tuple(_joint_from_dict(row) for row in rig.get("joints") or ())
    drivers = tuple(_driver_from_dict(row) for row in rig.get("drivers") or ())
    joint_ids = {joint.joint_id for joint in joints}
    missing = sorted({driver.joint_id for driver in drivers} - joint_ids)
    if missing:
        raise ValueError("Facial corrective drivers reference missing joints: " + ", ".join(missing))
    tiers = {str(key): int(value) for key, value in dict(rig.get("joint_lod_tiers") or {}).items()}
    driver_lod_tiers = {
        driver.driver_id: tiers.get(driver.joint_id, _joint_lod_tier(driver.joint_id))
        for driver in drivers
    }
    joint_lod_tiers = {
        joint.joint_id: tiers.get(joint.joint_id, _joint_lod_tier(joint.joint_id))
        for joint in joints
    }
    return {
        "schema": FACIAL_CORRECTIVE_JOINT_SCHEMA + ".evaluation_plan",
        "rig_id": str(rig.get("rig_id") or "face_corrective_joints"),
        "joints": joints, "joints_by_id": {joint.joint_id: joint for joint in joints},
        "drivers": drivers, "tiers": tiers,
        # LOD membership is static rig data. Compile it once instead of doing
        # string-based joint classification for every driver on every preview
        # frame (which is especially expensive under allocation tracing).
        "drivers_by_lod": tuple(
            tuple(driver for driver in drivers if lod < 3 and driver_lod_tiers[driver.driver_id] >= lod)
            for lod in range(4)
        ),
        "joints_by_lod": tuple(
            tuple(joint for joint in joints if lod < 3 and joint_lod_tiers[joint.joint_id] >= lod)
            for lod in range(4)
        ),
        "limits": {
            str(region): dict(row) for region, row in
            dict(rig.get("deformation_limits") or DEFAULT_FACIAL_DEFORMATION_LIMITS).items()
        },
        "volume_preservation": bool(dict(rig.get("volume_preservation") or {}).get("enabled", True)),
    }


def evaluate_facial_corrective_joints(
    rig: Mapping[str, Any], controls: Mapping[str, float], *,
    corrective_weights: Mapping[str, float] | None = None,
    lod_level: int = 0,
    resolve_interactions: bool = True,
    evaluation_plan: Mapping[str, Any] | None = None,
    sparse_output: bool = False,
) -> dict[str, Any]:
    """Evaluate additive joint transforms with bounded translation, rotation, and scale."""

    plan = evaluation_plan if evaluation_plan is not None else compile_facial_corrective_evaluation_plan(rig)
    if plan.get("schema") != FACIAL_CORRECTIVE_JOINT_SCHEMA + ".evaluation_plan":
        raise ValueError("Facial corrective evaluation plan schema is invalid.")
    all_joints = plan.get("joints") or ()
    all_drivers = plan.get("drivers") or ()
    values = {str(key): float(value) for key, value in controls.items()}
    values.update({str(key): float(value) for key, value in (corrective_weights or {}).items()})
    invalid_controls = sorted(key for key, value in values.items() if not math.isfinite(value))
    if invalid_controls:
        raise ValueError("Facial corrective controls must be finite: " + ", ".join(invalid_controls))
    interaction_result = (
        resolve_facial_control_interactions(values)
        if resolve_interactions else {
            "controls": values, "reconciled": [], "reconciled_count": 0,
            "anatomically_consistent": True,
        }
    )
    values = interaction_result["controls"]
    resolved_lod = max(0, min(3, int(lod_level)))
    joints_by_lod = plan.get("joints_by_lod") or ()
    joints = joints_by_lod[resolved_lod] if len(joints_by_lod) == 4 else all_joints
    def bind_transform(joint: FacialCorrectiveJoint) -> dict[str, Any]:
        return {
            "translation": list(joint.bind_translation), "rotation": [0.0, 0.0, 0.0],
            "scale": [1.0, 1.0, 1.0], "parent_id": joint.parent_id,
            "region": joint.region, "side": joint.side,
        }
    transforms = {} if sparse_output else {
        joint.joint_id: bind_transform(joint) for joint in joints
    }
    joint_by_id = plan.get("joints_by_id") or {joint.joint_id: joint for joint in all_joints}
    active: list[str] = []
    drivers_by_lod = plan.get("drivers_by_lod") or ()
    if len(drivers_by_lod) == 4:
        drivers = drivers_by_lod[resolved_lod]
    else:
        tiers = plan.get("tiers") or {}
        drivers = tuple(
            driver for driver in all_drivers
            if resolved_lod < 3 and tiers.get(driver.joint_id, _joint_lod_tier(driver.joint_id)) >= resolved_lod
        )
    for driver in drivers:
        amount = _curve(values.get(driver.control_id, 0.0), driver.curve) * driver.weight
        if abs(amount) <= 1.0e-8:
            continue
        active.append(driver.driver_id)
        transform = transforms.get(driver.joint_id)
        if transform is None:
            transform = bind_transform(joint_by_id[driver.joint_id])
            transforms[driver.joint_id] = transform
        for axis in range(3):
            transform["translation"][axis] += driver.translation[axis] * amount
            transform["rotation"][axis] += driver.rotation[axis] * amount
            transform["scale"][axis] += driver.scale[axis] * amount
            transform["rotation"][axis] = max(-90.0, min(90.0, transform["rotation"][axis]))
            transform["scale"][axis] = max(0.5, min(1.5, transform["scale"][axis]))
    limits = plan.get("limits") or {}
    saturated_joints: list[str] = []
    evaluated_joints = (
        tuple(joint_by_id[joint_id] for joint_id in transforms)
        if sparse_output else joints
    )
    for joint in evaluated_joints:
        transform = transforms[joint.joint_id]
        row = limits.get(joint.region, {"translation_m": 0.025, "rotation_degrees": 25.0})
        translation_limit = max(0.0, float(row.get("translation_m", 0.025)))
        rotation_limit = max(0.0, min(90.0, float(row.get("rotation_degrees", 25.0))))
        delta = [
            float(transform["translation"][axis]) - float(joint.bind_translation[axis])
            for axis in range(3)
        ]
        magnitude = math.sqrt(sum(value * value for value in delta))
        saturated = False
        if translation_limit > 0.0 and magnitude > translation_limit:
            factor = translation_limit / max(magnitude, 1.0e-12)
            transform["translation"] = [
                float(joint.bind_translation[axis]) + delta[axis] * factor for axis in range(3)
            ]
            saturated = True
        for axis in range(3):
            bounded = max(-rotation_limit, min(rotation_limit, float(transform["rotation"][axis])))
            saturated = saturated or abs(bounded - float(transform["rotation"][axis])) > 1.0e-9
            transform["rotation"][axis] = bounded
        if saturated:
            saturated_joints.append(joint.joint_id)
    if bool(plan.get("volume_preservation", True)):
        for transform in transforms.values():
            scale = transform["scale"]
            determinant = max(1.0e-8, float(scale[0]) * float(scale[1]) * float(scale[2]))
            compensation = determinant ** (-1.0 / 3.0)
            transform["scale"] = [max(0.5, min(1.5, float(axis) * compensation)) for axis in scale]
    bind_positions = {joint.joint_id: joint.bind_translation for joint in evaluated_joints}
    maximum_translation = max((
        math.dist(transform["translation"], bind_positions[joint_id])
        for joint_id, transform in transforms.items()
    ), default=0.0)
    maximum_volume_error = max((
        abs(float(transform["scale"][0]) * float(transform["scale"][1]) *
            float(transform["scale"][2]) - 1.0)
        for transform in transforms.values()
    ), default=0.0)
    return {
        "schema": FACIAL_CORRECTIVE_JOINT_SCHEMA + ".evaluation",
        "rig_id": str(plan.get("rig_id") or rig.get("rig_id") or "face_corrective_joints"),
        "joint_transforms": transforms, "active_drivers": active, "lod_level": resolved_lod,
        "control_interactions": interaction_result,
        "stability": {
            "saturated_joints": sorted(saturated_joints),
            "saturated_joint_count": len(saturated_joints),
            "maximum_translation_m": maximum_translation,
            "maximum_volume_error": maximum_volume_error,
            "finite": True,
        },
    }


__all__ = [
    "DEFAULT_FACIAL_DEFORMATION_LIMITS", "FACIAL_CORRECTIVE_JOINT_SCHEMA", "FacialCorrectiveJoint", "FacialJointDriver",
    "build_facial_corrective_joint_rig", "calibrate_facial_corrective_joint_rig", "compile_facial_corrective_evaluation_plan", "default_facial_corrective_joints",
    "default_facial_joint_drivers", "evaluate_facial_corrective_joints",
    "resolve_facial_control_interactions",
]
