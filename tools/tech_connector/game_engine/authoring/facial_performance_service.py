"""Production-facing facial performance evaluation built on semantic FACS controls."""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence


VISEME_PHONEMES = {
    "sil": (), "aa": ("AA", "AH", "AO"), "ee": ("IY", "EY"),
    "ih": ("IH", "IX"), "oh": ("OW", "OY"), "ou": ("UW", "UH"),
    "fv": ("F", "V"), "l": ("L",), "mbp": ("M", "B", "P"),
    "th": ("TH", "DH"), "ch": ("CH", "JH", "SH", "ZH"),
    "rr": ("R", "ER"), "kk": ("K", "G", "NG"), "ss": ("S", "Z", "T", "D", "N"),
}

DEFAULT_WRINKLE_DRIVERS = (
    {"id": "forehead", "controls": {
        "brow_inner_up": 0.7, "inner_brow_raise_L": 0.45, "inner_brow_raise_R": 0.45,
        "outer_brow_raise_L": 0.5, "outer_brow_raise_R": 0.5,
        "brow_outer_up_l": 0.5, "brow_outer_up_r": 0.5,
    }},
    {"id": "glabella", "controls": {
        "brow_lower_L": 0.7, "brow_lower_R": 0.7, "brow_down_l": 0.7, "brow_down_r": 0.7,
    }},
    {"id": "nose", "controls": {
        "nose_wrinkle_L": 1.0, "nose_wrinkle_R": 1.0,
        "cheek_raise_L": 0.25, "cheek_raise_R": 0.25,
        "nose_wrinkle": 1.0, "cheek_squint_l": 0.25, "cheek_squint_r": 0.25,
    }},
    {"id": "crow_feet_l", "controls": {
        "lid_tighten_L": 0.8, "cheek_raise_L": 0.45, "eye_squint_l": 0.8, "cheek_squint_l": 0.45,
    }},
    {"id": "crow_feet_r", "controls": {
        "lid_tighten_R": 0.8, "cheek_raise_R": 0.45, "eye_squint_r": 0.8, "cheek_squint_r": 0.45,
    }},
    {"id": "nasolabial_l", "controls": {
        "smile_L": 0.8, "cheek_raise_L": 0.35, "smile_l": 0.8, "cheek_squint_l": 0.35,
    }},
    {"id": "nasolabial_r", "controls": {
        "smile_R": 0.8, "cheek_raise_R": 0.35, "smile_r": 0.8, "cheek_squint_r": 0.35,
    }},
)

DEFAULT_ORAL_CAVITY_PROFILE = {
    "cavity_width_m": 0.065,
    "cavity_height_m": 0.028,
    "cavity_depth_m": 0.085,
    "minimum_clearance_m": 0.0015,
}


def resolve_oral_cavity_profile(value: Mapping[str, float] | None = None) -> dict[str, float]:
    """Return a validated identity-specific oral cavity profile."""

    result = dict(DEFAULT_ORAL_CAVITY_PROFILE)
    result.update({str(key): float(raw) for key, raw in dict(value or {}).items()})
    dimensions = [result[key] for key in ("cavity_width_m", "cavity_height_m", "cavity_depth_m")]
    clearance = result["minimum_clearance_m"]
    if (not all(math.isfinite(item) and item > 0.0 for item in dimensions)
            or not math.isfinite(clearance) or clearance < 0.0
            or clearance * 2.0 >= min(dimensions)):
        raise ValueError("Oral cavity dimensions and clearance must be finite and physically usable.")
    return result


def evaluate_wrinkle_drivers(
    controls: Mapping[str, float], drivers: Sequence[Mapping[str, Any]] = DEFAULT_WRINKLE_DRIVERS,
) -> dict[str, dict[str, float]]:
    """Resolve wrinkle masks into normal/roughness/displacement strengths."""
    result: dict[str, dict[str, float]] = {}
    for raw in drivers:
        row = dict(raw); weights = dict(row.get("controls") or {})
        activation = max((max(0.0, min(1.0, float(controls.get(key, 0.0)))) * float(gain)
                          for key, gain in weights.items()), default=0.0)
        activation = max(0.0, min(1.0, activation))
        result[str(row.get("id") or "wrinkle")] = {
            "activation": activation,
            "normal_strength": activation * float(row.get("normal_strength", 1.0)),
            "roughness_delta": activation * float(row.get("roughness_delta", -0.08)),
            "displacement_strength": activation * float(row.get("displacement_strength", 0.15)),
        }
    return result


def build_viseme_curves(
    phonemes: Sequence[Mapping[str, Any]], *, anticipation: float = 0.045, release: float = 0.07,
) -> dict[str, Any]:
    """Convert timed phonemes to coarticulated, normalized facial target curves."""
    lookup = {phoneme: viseme for viseme, values in VISEME_PHONEMES.items() for phoneme in values}
    curves: dict[str, list[tuple[float, float]]] = {}
    for raw in phonemes:
        phoneme = str(raw.get("phoneme") or raw.get("symbol") or "").upper()
        viseme = lookup.get(phoneme, "sil")
        if viseme == "sil":
            continue
        start = float(raw.get("start", 0.0)); end = float(raw.get("end", start))
        confidence = max(0.0, min(1.0, float(raw.get("confidence", 1.0))))
        if not math.isfinite(start + end) or end < start:
            raise ValueError("Phoneme timing must be finite and ordered.")
        center = (start + end) * 0.5
        curve = curves.setdefault(f"viseme_{viseme}", [])
        curve.extend(((max(0.0, start - anticipation), 0.0), (start, confidence * 0.72),
                      (center, confidence), (end, confidence * 0.68), (end + release, 0.0)))
    return {"schema": "tech_connector.viseme_curves.v1", "curves": {
        target: _merge_curve_keys(keys) for target, keys in curves.items()
    }, "coarticulation": {"anticipation": anticipation, "release": release}}


def evaluate_viseme_curves(curves: Mapping[str, Any], time_seconds: float) -> dict[str, float]:
    time_value = float(time_seconds)
    values = {target: _sample_curve(keys, time_value)
              for target, keys in dict(curves.get("curves") or {}).items()}
    total = sum(values.values())
    if total > 1.0:
        values = {key: value / total for key, value in values.items()}
    values["jaw_open"] = min(1.0, sum(values.values()) * 0.72)
    return values


def solve_eye_gaze(
    left_eye: Sequence[float], right_eye: Sequence[float], target: Sequence[float], *,
    maximum_yaw: float = 38.0, maximum_pitch: float = 28.0,
) -> dict[str, Any]:
    maximum_yaw = float(maximum_yaw); maximum_pitch = float(maximum_pitch)
    if (not math.isfinite(maximum_yaw + maximum_pitch)
            or maximum_yaw <= 0.0 or maximum_pitch <= 0.0):
        raise ValueError("Eye gaze limits must be finite and greater than zero.")
    vectors: list[tuple[float, float, float]] = []
    for label, value in (("left eye", left_eye), ("right eye", right_eye), ("target", target)):
        if len(value) != 3:
            raise ValueError(f"The {label} position must contain exactly three values.")
        vector = tuple(float(component) for component in value)
        if not all(math.isfinite(component) for component in vector):
            raise ValueError(f"The {label} position must be finite.")
        vectors.append(vector)
    left_eye, right_eye, target = vectors
    if math.dist(left_eye, right_eye) <= 1.0e-6:
        raise ValueError("Left and right eye positions must be distinct.")
    solved = {}
    focus_distances: list[float] = []
    for name, origin in (("left", left_eye), ("right", right_eye)):
        dx, dy, dz = (float(target[index]) - float(origin[index]) for index in range(3))
        horizontal = max(1.0e-9, math.hypot(dx, dz))
        focus_distances.append(math.sqrt(dx * dx + dy * dy + dz * dz))
        yaw = max(-maximum_yaw, min(maximum_yaw, math.degrees(math.atan2(dx, dz))))
        pitch = max(-maximum_pitch, min(maximum_pitch, math.degrees(math.atan2(dy, horizontal))))
        solved[name] = {
            "yaw": yaw, "pitch": pitch,
            "upper_lid_follow": max(-0.45, min(0.65, -pitch / max(1.0, maximum_pitch) * 0.65)),
            "lower_lid_follow": max(-0.30, min(0.38, pitch / max(1.0, maximum_pitch) * 0.38)),
            "blink_bias": max(0.0, min(0.35, -pitch / max(1.0, maximum_pitch) * 0.22)),
        }
    solved["vergence"] = solved["left"]["yaw"] - solved["right"]["yaw"]
    return {
        "schema": "tech_connector.eye_gaze_solution.v1", **solved,
        "focus_distance": sum(focus_distances) / len(focus_distances),
        "near_focus": (sum(focus_distances) / len(focus_distances)) < 0.75,
        "limits": {"maximum_yaw": maximum_yaw, "maximum_pitch": maximum_pitch},
    }


def eye_gaze_facs_controls(
    gaze_solution: Mapping[str, Any], *,
    existing_controls: Mapping[str, float] | None = None,
    minimum_lid_aperture: float = 0.04,
) -> dict[str, Any]:
    """Convert a binocular gaze solve into collision-safe FACS eye controls.

    Existing controls are treated as animator-authored overrides.  The solve
    only fills controls that were not authored, then computes a bounded lid
    aperture from the final blink, squint, wide-eye, and gaze-follow values.
    """

    minimum_aperture = float(minimum_lid_aperture)
    if not math.isfinite(minimum_aperture) or not 0.0 <= minimum_aperture <= 0.5:
        raise ValueError("Minimum lid aperture must be finite and between zero and 0.5.")
    authored: dict[str, float] = {}
    for key, raw in dict(existing_controls or {}).items():
        value = float(raw)
        if not math.isfinite(value):
            raise ValueError(f"Eye control {key} must be finite.")
        authored[str(key)] = max(0.0, min(1.0, value))

    generated: dict[str, float] = {}
    eye_state: dict[str, Any] = {}
    collision_limited = False
    limits = dict(gaze_solution.get("limits") or {})
    maximum_yaw = max(1.0e-6, float(limits.get("maximum_yaw", 38.0)))
    maximum_pitch = max(1.0e-6, float(limits.get("maximum_pitch", 28.0)))
    for side, suffix in (("left", "_L"), ("right", "_R")):
        row = dict(gaze_solution.get(side) or {})
        yaw = float(row.get("yaw", 0.0)); pitch = float(row.get("pitch", 0.0))
        if not math.isfinite(yaw + pitch):
            raise ValueError("Eye gaze rotations must be finite.")
        yaw_amount = min(1.0, abs(yaw) / maximum_yaw)
        pitch_amount = min(1.0, abs(pitch) / maximum_pitch)
        horizontal = (
            ("eye_look_in" if yaw >= 0.0 else "eye_look_out")
            if side == "left" else
            ("eye_look_out" if yaw >= 0.0 else "eye_look_in")
        )
        vertical = "eye_look_up" if pitch >= 0.0 else "eye_look_down"
        generated[horizontal + suffix] = yaw_amount
        generated[vertical + suffix] = pitch_amount
        generated["upper_lid_raise" + suffix] = max(0.0, pitch / maximum_pitch) * 0.45
        generated["blink" + suffix] = max(0.0, min(0.35, float(row.get("blink_bias", 0.0))))

        final = dict(generated)
        final.update(authored)
        blink = final.get("blink" + suffix, 0.0)
        squint = max(final.get("lid_tighten" + suffix, 0.0), final.get("cheek_raise" + suffix, 0.0))
        wide = final.get("upper_lid_raise" + suffix, 0.0)
        upper_follow = max(-0.45, min(0.65, float(row.get("upper_lid_follow", 0.0))))
        lower_follow = max(-0.30, min(0.38, float(row.get("lower_lid_follow", 0.0))))
        requested_aperture = 1.0 - blink - squint * 0.32 + wide * 0.22 - max(0.0, upper_follow + lower_follow) * 0.18
        aperture = max(minimum_aperture, min(1.25, requested_aperture))
        limited = aperture != requested_aperture
        collision_limited = collision_limited or limited
        eye_state[side] = {
            "yaw": yaw, "pitch": pitch,
            "upper_lid_follow": upper_follow, "lower_lid_follow": lower_follow,
            "requested_lid_aperture": requested_aperture, "lid_aperture": aperture,
            "minimum_lid_aperture": minimum_aperture, "collision_limited": limited,
        }
    for key in authored:
        generated.pop(key, None)
    return {
        "schema": "tech_connector.eye_region_evaluation.v1",
        "generated_controls": generated,
        "eyes": eye_state,
        "collision_safe": all(row["lid_aperture"] >= minimum_aperture for row in eye_state.values()),
        "collision_limited": collision_limited,
        "vergence": float(gaze_solution.get("vergence", 0.0)),
        "focus_distance": float(gaze_solution.get("focus_distance", 0.0)),
        "near_focus": bool(gaze_solution.get("near_focus", False)),
    }


def solve_tongue_chain(
    joint_count: int, *, curl: float = 0.0, side: float = 0.0, extension: float = 0.0,
    segment_length_m: float = 0.012,
) -> dict[str, Any]:
    count = int(joint_count)
    if count < 2 or count > 32:
        raise ValueError("Tongue chains require between 2 and 32 joints.")
    curl = max(-1.0, min(1.0, float(curl))); side = max(-1.0, min(1.0, float(side)))
    extension = max(-1.0, min(1.0, float(extension)))
    segment_length = float(segment_length_m)
    if not math.isfinite(segment_length) or not 0.002 <= segment_length <= 0.05:
        raise ValueError("Tongue segment length must be finite and between 0.002 and 0.05 metres.")
    joints = []
    for index in range(count):
        amount = index / (count - 1)
        axial_scale = max(0.72, min(1.28, 1.0 + extension * 0.18 * amount))
        radial_scale = axial_scale ** -0.5
        joints.append({
            "index": index, "pitch": curl * 42.0 * amount * amount,
            "yaw": side * 28.0 * amount, "translate": extension * 0.018 * amount,
            "scale": [radial_scale, radial_scale, axial_scale],
            "volume_determinant": radial_scale * radial_scale * axial_scale,
            "local_position": [
                side * 0.015 * amount * amount,
                math.sin(curl * amount * math.pi * 0.5) * 0.018 * amount,
                segment_length * (count - 1) * amount + extension * 0.020 * amount,
            ],
        })
    return {
        "schema": "tech_connector.tongue_solution.v1", "joints": joints,
        "volume_preserving": True, "extension": extension,
        "segment_length_m": segment_length,
    }


def solve_tongue_oral_contact(
    tongue_solution: Mapping[str, Any], *, jaw_open: float = 0.0,
    cavity_width_m: float = 0.065, cavity_height_m: float = 0.028,
    cavity_depth_m: float = 0.085, minimum_clearance_m: float = 0.0015,
) -> dict[str, Any]:
    """Constrain a tongue chain against teeth, palate, floor, and mouth corners."""

    jaw = float(jaw_open)
    profile = resolve_oral_cavity_profile({
        "cavity_width_m": cavity_width_m, "cavity_height_m": cavity_height_m,
        "cavity_depth_m": cavity_depth_m, "minimum_clearance_m": minimum_clearance_m,
    })
    dimensions = [profile[key] for key in ("cavity_width_m", "cavity_height_m", "cavity_depth_m")]
    clearance = profile["minimum_clearance_m"]
    if not math.isfinite(jaw):
        raise ValueError("Jaw opening must be finite.")
    jaw = max(0.0, min(1.0, jaw))
    half_width = dimensions[0] * 0.5 - clearance
    palate_y = dimensions[1] * 0.5 - clearance
    mouth_floor_y = -dimensions[1] * (0.5 + jaw * 0.84) + clearance
    front_teeth = dimensions[2] - clearance
    allowed_protrusion = max(0.0, jaw - 0.12) * 0.045
    maximum_forward = front_teeth + allowed_protrusion
    minimum_forward = -clearance
    joints: list[dict[str, Any]] = []
    corrections: list[dict[str, Any]] = []
    for index, raw in enumerate(tongue_solution.get("joints") or ()):
        row = dict(raw); position = [float(value) for value in row.get("local_position") or ()]
        if len(position) != 3 or not all(math.isfinite(value) for value in position):
            raise ValueError(f"Tongue joint {index} requires a finite local position.")
        bounded = [
            max(-half_width, min(half_width, position[0])),
            max(mouth_floor_y, min(palate_y, position[1])),
            max(minimum_forward, min(maximum_forward, position[2])),
        ]
        if any(abs(first - second) > 1.0e-9 for first, second in zip(position, bounded)):
            corrections.append({
                "joint_index": index, "requested": position, "resolved": bounded,
                "surfaces": [
                    label for label, first, second in zip(
                        ("mouth_corner", "palate_or_floor", "front_teeth"), position, bounded,
                    ) if abs(first - second) > 1.0e-9
                ],
            })
        row["local_position"] = bounded; joints.append(row)
    return {
        "schema": "tech_connector.tongue_oral_contact.v1",
        "joints": joints, "jaw_open": jaw,
        "cavity": {
            "width_m": dimensions[0], "height_m": dimensions[1], "depth_m": dimensions[2],
            "minimum_clearance_m": clearance, "maximum_forward_m": maximum_forward,
            "mouth_floor_y_m": mouth_floor_y, "palate_y_m": palate_y,
        },
        "corrections": corrections, "correction_count": len(corrections),
        "collision_safe": True,
        "volume_preserving": bool(tongue_solution.get("volume_preserving", False)),
    }


def facial_expression_controls(
    rig: Mapping[str, Any], expression: str | Mapping[str, Any], *, weight: float = 1.0,
) -> dict[str, float]:
    """Resolve an authored expression/viseme into bounded semantic controls."""

    amount = float(weight)
    if not math.isfinite(amount) or not 0.0 <= amount <= 1.0:
        raise ValueError("Facial expression weight must be finite and between zero and one.")
    if isinstance(expression, Mapping):
        row = dict(expression)
    else:
        name = str(expression).strip()
        row = next(
            (dict(value) for value in rig.get("poses") or rig.get("expressions") or ()
             if isinstance(value, Mapping) and str(value.get("name") or value.get("id") or "") == name),
            {},
        )
        if not row:
            raise KeyError(f"Facial expression does not exist: {name}")
    values = dict(row.get("controls") or row.get("values") or {})
    result: dict[str, float] = {}
    for key, raw in values.items():
        value = float(raw)
        if not math.isfinite(value):
            raise ValueError(f"Facial expression control {key} must be finite.")
        result[str(key)] = max(0.0, min(1.0, value * amount))
    return result


def evaluate_facial_performance(
    rig: Mapping[str, Any], controls: Mapping[str, float] | None = None, *,
    expression: str | Mapping[str, Any] | None = None, expression_weight: float = 1.0,
    surface_material_profile: Mapping[str, Any] | None = None, lod_level: int = 0,
    pupil_response: float = 0.5, skin_flush: float = 0.0, eye_wetness: float = 1.0,
    skin_moisture: float = 0.0, scene_luminance_lux: float | None = None,
    previous_pupil_radius: float | None = None, delta_seconds: float = 1.0 / 60.0,
    left_eye_position: Sequence[float] | None = None,
    right_eye_position: Sequence[float] | None = None,
    gaze_target: Sequence[float] | None = None,
    minimum_lid_aperture: float = 0.04,
    evaluation_plan: Mapping[str, Any] | None = None,
    tongue_joint_count: int = 0, tongue_curl: float = 0.0,
    tongue_side: float = 0.0, tongue_extension: float | None = None,
    oral_cavity_profile: Mapping[str, float] | None = None,
) -> dict[str, Any]:
    """Evaluate the complete face once for runtime, preview, DCC, or API callers."""

    from tech_connector.game_engine.assets.character_surface_material_service import (
        default_character_surface_material_set, evaluate_character_surface_materials,
    )
    from tech_connector.game_engine.authoring.facs_facial_rig_service import (
        build_facs_facial_rig, compile_facs_evaluation_plan, evaluate_facs_controls,
    )

    authored = {str(key): float(value) for key, value in dict(controls or {}).items()}
    eye_region: dict[str, Any] | None = None
    gaze_arguments = (left_eye_position, right_eye_position, gaze_target)
    if any(value is not None for value in gaze_arguments):
        if not all(value is not None for value in gaze_arguments):
            raise ValueError("Left eye, right eye, and gaze target positions must be supplied together.")
        gaze_solution = solve_eye_gaze(left_eye_position, right_eye_position, gaze_target)
        eye_region = eye_gaze_facs_controls(
            gaze_solution, existing_controls=authored,
            minimum_lid_aperture=minimum_lid_aperture,
        )
        for key, value in eye_region["generated_controls"].items():
            authored.setdefault(key, value)
    if expression is not None:
        for key, value in facial_expression_controls(rig, expression, weight=expression_weight).items():
            authored[key] = max(authored.get(key, 0.0), value)
    payload = dict(rig) if rig.get("schema") == "tech_connector.facs_facial_rig.v1" else build_facs_facial_rig(
        controls=list(rig.get("controls") or ()) or None,
        blend_shape_deformer_id=str(rig.get("blend_shape_deformer_id") or ""),
        correctives=list(rig.get("correctives") or ()),
        corrective_joint_rig=dict(rig.get("corrective_joint_rig") or {}),
        rig_id=str(rig.get("rig_id") or "face_facs"),
    )
    plan = dict(evaluation_plan or compile_facs_evaluation_plan(payload))
    facial = evaluate_facs_controls(payload, authored, evaluation_plan=plan, lod_level=lod_level)
    wrinkle_drivers = rig.get("wrinkle_drivers") or DEFAULT_WRINKLE_DRIVERS
    wrinkles = evaluate_wrinkle_drivers(dict(facial["controls"]), wrinkle_drivers)
    surfaces = dict(
        surface_material_profile or rig.get("surface_material_profile")
        or default_character_surface_material_set()
    )
    materials = evaluate_character_surface_materials(
        surfaces, dict(facial["controls"]), pupil_response=pupil_response,
        skin_flush=skin_flush, eye_wetness=eye_wetness, skin_moisture=skin_moisture,
        scene_luminance_lux=scene_luminance_lux,
        focus_distance_m=(float(gaze_solution["focus_distance"]) if eye_region is not None else None),
        previous_pupil_radius=previous_pupil_radius, delta_seconds=delta_seconds,
    )
    result = {
        "schema": "tech_connector.facial_performance_evaluation.v1",
        "lod_level": max(0, min(3, int(lod_level))),
        "controls": facial["controls"], "shape_weights": facial["shape_weights"],
        "corrective_weights": facial["corrective_weights"],
        "control_interactions": facial["control_interactions"],
        "joint_transforms": facial["joint_transforms"],
        "active_joint_drivers": facial["active_joint_drivers"],
        "wrinkle_regions": wrinkles, "surface_materials": materials,
    }
    if int(tongue_joint_count) > 0:
        extension = (
            float(tongue_extension) if tongue_extension is not None
            else float(facial["controls"].get("tongue_out", 0.0))
        )
        tongue_solution = solve_tongue_chain(
            int(tongue_joint_count), curl=tongue_curl, side=tongue_side, extension=extension,
        )
        result["tongue_oral_contact"] = solve_tongue_oral_contact(
            tongue_solution, jaw_open=float(facial["controls"].get("jaw_open", 0.0)),
            **resolve_oral_cavity_profile(oral_cavity_profile or rig.get("oral_cavity_profile")),
        )
    if eye_region is not None:
        # Re-evaluate lid clearance against the final post-expression controls.
        eye_region = eye_gaze_facs_controls(
            gaze_solution, existing_controls=dict(facial["controls"]),
            minimum_lid_aperture=minimum_lid_aperture,
        )
        result["eye_region"] = eye_region
    return result


def _merge_curve_keys(keys: Sequence[tuple[float, float]]) -> list[list[float]]:
    merged: dict[float, float] = {}
    for time_value, value in keys:
        merged[float(time_value)] = max(merged.get(float(time_value), 0.0), float(value))
    return [[time_value, merged[time_value]] for time_value in sorted(merged)]


def _sample_curve(keys: Sequence[Sequence[float]], time_value: float) -> float:
    points = [(float(row[0]), float(row[1])) for row in keys]
    if not points or time_value < points[0][0] or time_value > points[-1][0]: return 0.0
    for first, second in zip(points, points[1:]):
        if first[0] <= time_value <= second[0]:
            alpha = (time_value - first[0]) / max(1.0e-9, second[0] - first[0])
            return first[1] + (second[1] - first[1]) * alpha
    return points[-1][1]


__all__ = ["DEFAULT_ORAL_CAVITY_PROFILE", "DEFAULT_WRINKLE_DRIVERS", "VISEME_PHONEMES", "build_viseme_curves", "eye_gaze_facs_controls",
           "evaluate_facial_performance", "evaluate_viseme_curves", "evaluate_wrinkle_drivers",
           "facial_expression_controls", "resolve_oral_cavity_profile", "solve_eye_gaze", "solve_tongue_chain", "solve_tongue_oral_contact"]
