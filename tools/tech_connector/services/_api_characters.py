"""Character materials, facial animation and DCC transfer.

Keep service imports inside each function so headless discovery does not
load game engine or host dependencies.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Sequence


def qualify_character_production(
    source_root: str | Path, output_directory: str | Path,
) -> dict[str, Any]:
    """Qualify FACS, facial performance, groom, and scalable character LODs."""
    from tech_connector.game_engine.integration.character_production_qualification_service import (
        qualify_character_production as _qualify,
    )

    return _qualify(source_root, output_directory)


def qualify_default_character() -> dict[str, Any]:
    """Verify the bundled character, source binding, and DCC-free native cache."""
    from tech_connector.game_engine.assets.default_character_service import (
        qualify_default_character as _qualify,
    )

    return _qualify()


def build_default_character_native_cache(
    output_path: str | Path | None = None,
) -> dict[str, Any]:
    """Rebuild the deterministic native character cache used by release packages."""
    from tech_connector.game_engine.assets.default_character_service import (
        build_default_character_native_cache as _build,
    )

    return _build(output_path)


def character_surface_material_profile(*, quality: str = "cinematic") -> dict[str, Any]:
    """Return the editable production skin, eye, mouth, and hair material set."""
    from tech_connector.game_engine.assets.character_surface_material_service import (
        default_character_surface_material_set,
    )

    return default_character_surface_material_set(quality=quality)


def evaluate_character_surface_material_profile(
    profile: Mapping[str, Any], controls: Mapping[str, float], **options: Any,
) -> dict[str, Any]:
    """Resolve facial controls into wrinkle, skin, eye, and mouth shading values."""
    from tech_connector.game_engine.assets.character_surface_material_service import (
        evaluate_character_surface_materials,
    )

    return evaluate_character_surface_materials(profile, controls, **options)


def resolve_character_surface_material_lod(
    profile: Mapping[str, Any], *, distance_m: float = 0.0,
    requested_quality: str | None = None, platform: str = "desktop",
) -> dict[str, Any]:
    """Resolve character material quality, fallbacks, and texture budget at runtime."""
    from tech_connector.game_engine.assets.character_surface_material_service import (
        resolve_character_surface_runtime_profile,
    )

    return resolve_character_surface_runtime_profile(
        profile, distance_m=distance_m, requested_quality=requested_quality,
        platform=platform,
    )


def plan_character_surface_bindings(
    mesh_slots: Sequence[str | Mapping[str, Any]], *,
    material_set: Mapping[str, Any] | None = None,
    overrides: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Infer imported skin, eye, mouth, and hair slots without guessing ambiguous rows."""
    from tech_connector.game_engine.assets.character_surface_material_service import (
        infer_character_surface_bindings,
    )

    return infer_character_surface_bindings(
        mesh_slots, material_set=material_set, overrides=overrides,
    )


def validate_character_surface_bindings(plan: Mapping[str, Any]) -> list[dict[str, str]]:
    """Return blocking ambiguity/errors and non-blocking missing-surface warnings."""
    from tech_connector.game_engine.assets.character_surface_material_service import (
        validate_character_surface_bindings as _validate,
    )

    return _validate(plan)


def facial_corrective_joint_rig() -> dict[str, Any]:
    """Return the default layered facial corrective skeleton and driver network."""
    from tech_connector.game_engine.authoring.facial_corrective_joint_service import (
        build_facial_corrective_joint_rig,
    )

    return build_facial_corrective_joint_rig()


def evaluate_facial_corrective_joint_rig(
    rig: Mapping[str, Any], controls: Mapping[str, float], *,
    corrective_weights: Mapping[str, float] | None = None,
    lod_level: int = 0,
) -> dict[str, Any]:
    """Evaluate additive corrective-joint transforms from semantic controls."""
    from tech_connector.game_engine.authoring.facial_corrective_joint_service import (
        evaluate_facial_corrective_joints,
    )

    return evaluate_facial_corrective_joints(
        rig, controls, corrective_weights=corrective_weights, lod_level=lod_level,
    )


def calibrate_facial_corrective_joint_rig(
    rig: Mapping[str, Any], landmarks: Mapping[str, Sequence[float]], **options: Any,
) -> dict[str, Any]:
    """Fit the corrective skeleton and driver scale to head-local anatomical landmarks."""
    from tech_connector.game_engine.authoring.facial_corrective_joint_service import (
        calibrate_facial_corrective_joint_rig as _calibrate,
    )

    return _calibrate(rig, landmarks, **options)


def evaluate_facial_performance(
    rig: Mapping[str, Any], controls: Mapping[str, float] | None = None, **options: Any,
) -> dict[str, Any]:
    """Evaluate FACS, expressions, corrective joints, wrinkles, skin, eyes, and mouth together."""
    from tech_connector.game_engine.authoring.facial_performance_service import (
        evaluate_facial_performance as _evaluate,
    )

    return _evaluate(rig, controls, **options)


def compile_facial_evaluation_plan(rig: Mapping[str, Any]) -> dict[str, Any]:
    """Compile immutable facial data for fast repeated in-process evaluation."""
    from tech_connector.game_engine.authoring.facs_facial_rig_service import (
        compile_facs_evaluation_plan,
    )

    return compile_facs_evaluation_plan(rig)


def resolve_facial_control_interactions(controls: Mapping[str, float]) -> dict[str, Any]:
    """Reconcile contradictory directional, eyelid, jaw, and lip controls."""
    from tech_connector.game_engine.authoring.facial_corrective_joint_service import (
        resolve_facial_control_interactions as _resolve,
    )

    return _resolve(controls)


def solve_eye_gaze(
    left_eye: Sequence[float], right_eye: Sequence[float], target: Sequence[float], **options: Any,
) -> dict[str, Any]:
    """Solve bounded binocular rotation, vergence, and eyelid-follow values."""
    from tech_connector.game_engine.authoring.facial_performance_service import solve_eye_gaze as _solve

    return _solve(left_eye, right_eye, target, **options)


def evaluate_eye_gaze_controls(
    gaze_solution: Mapping[str, Any], **options: Any,
) -> dict[str, Any]:
    """Convert a gaze solution into collision-safe semantic FACS controls."""
    from tech_connector.game_engine.authoring.facial_performance_service import eye_gaze_facs_controls

    return eye_gaze_facs_controls(gaze_solution, **options)


def solve_tongue_oral_contact(
    tongue_solution: Mapping[str, Any], **options: Any,
) -> dict[str, Any]:
    """Constrain a tongue solution against the oral cavity without changing volume."""
    from tech_connector.game_engine.authoring.facial_performance_service import (
        solve_tongue_oral_contact as _solve,
    )

    return _solve(tongue_solution, **options)


def evaluate_eye_pupil_adaptation(
    iris_profile: Mapping[str, Any], *, scene_luminance_lux: float, **options: Any,
) -> dict[str, Any]:
    """Evaluate temporal light and near-focus pupil adaptation."""
    from tech_connector.game_engine.assets.character_surface_material_service import (
        evaluate_eye_pupil_adaptation as _evaluate,
    )

    return _evaluate(iris_profile, scene_luminance_lux=scene_luminance_lux, **options)


def facial_expression_controls(
    rig: Mapping[str, Any], expression: str | Mapping[str, Any], *, weight: float = 1.0,
) -> dict[str, float]:
    """Resolve a named or inline facial expression into bounded semantic controls."""
    from tech_connector.game_engine.authoring.facial_performance_service import (
        facial_expression_controls as _resolve,
    )

    return _resolve(rig, expression, weight=weight)


def build_facial_dcc_transfer_package(
    rig: Mapping[str, Any], destination: str,
) -> dict[str, Any]:
    """Package FACS, correctives, calibration, wrinkles, and surfaces without silent loss."""
    from tech_connector.game_engine.authoring.facs_facial_rig_service import (
        build_facial_dcc_transfer_package as _build,
    )

    return _build(rig, destination)


def validate_facial_dcc_transfer_package(
    package: Mapping[str, Any],
) -> list[dict[str, str]]:
    """Verify facial transfer completeness, feature routes, and content integrity."""
    from tech_connector.game_engine.authoring.facs_facial_rig_service import (
        validate_facial_dcc_transfer_package as _validate,
    )

    return _validate(package)


def build_facial_dcc_application_plan(package: Mapping[str, Any]) -> dict[str, Any]:
    """Return transactional host/export steps and their required readback proof."""
    from tech_connector.game_engine.authoring.facs_facial_rig_service import (
        build_facial_dcc_application_plan as _build,
    )

    return _build(package)


def verify_facial_dcc_readback(
    package: Mapping[str, Any], readback: Mapping[str, Any],
) -> dict[str, Any]:
    """Fail closed unless the destination readback proves every facial layer."""
    from tech_connector.game_engine.authoring.facs_facial_rig_service import (
        verify_facial_dcc_readback as _verify,
    )

    return _verify(package, readback)
