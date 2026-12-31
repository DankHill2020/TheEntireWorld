"""Deterministic runtime evaluation for first-class rig authoring assets."""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Mapping

from tech_connector.game_engine.authoring.facs_facial_rig_service import evaluate_facs_controls
from tech_connector.game_engine.authoring.pose_space_deformer_service import evaluate_pose_space_correctives
from tech_connector.game_engine.deformation.blend_shape import BlendShapeTelemetry, evaluate_blend_shape


def execute_rig_asset(
    type_id: str, properties: Mapping[str, Any], context: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    values = deepcopy(dict(properties or {})); runtime = deepcopy(dict(context or {})); kind = str(type_id).casefold()
    if kind == "tc.rig_definition": return _rig_definition(values, runtime)
    if kind == "tc.rig_mapping": return _rig_mapping(values, runtime)
    if kind == "tc.rig_module": return _rig_module(values, runtime)
    if kind == "tc.control_shape_library": return _control_shapes(values, runtime)
    if kind == "tc.constraint_graph": return _constraints(values, runtime)
    if kind == "tc.deformer_graph": return _deformers(values, runtime)
    if kind == "tc.corrective_shape_set": return _correctives(values, runtime)
    if kind == "tc.blend_shape_rig": return _blend_shapes(values, runtime)
    if kind == "tc.pose_space_deformer": return _pose_space(values, runtime)
    if kind == "tc.facial_rig": return _facial(values, runtime)
    if kind == "tc.body_rig": return _body(values, runtime)
    if kind == "tc.pose_library": return _pose_library(values, runtime)
    if kind == "tc.rig_test_pose_set": return _rig_tests(values, runtime)
    if kind == "tc.rig_calibration_profile": return _calibration(values, runtime)
    if kind == "tc.muscle_rig": return _muscles(values, runtime)
    if kind == "tc.retarget_profile": return _retarget(values, runtime)
    raise ValueError(f"No first-class rig runtime is registered for {type_id}.")


def _receipt(type_id: str, status: str, runtime: Mapping[str, Any], **extra: Any) -> dict[str, Any]:
    return {"schema": "tech_connector.rig_asset_execution.v1", "type_id": type_id, "status": status,
            "runtime_state": deepcopy(dict(runtime)), **extra}


def _rig_definition(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    joints = [dict(row) for row in values.get("joints") or () if isinstance(row, Mapping)]
    controls = [dict(row) for row in values.get("controls") or () if isinstance(row, Mapping)]
    requested = dict(runtime.get("control_values") or {})
    solved: dict[str, float] = {}
    for row in controls:
        name = str(row.get("name") or "")
        if not name:
            continue
        value = float(requested.get(name, row.get("default", 0.0)))
        solved[name] = min(
            float(row.get("maximum", row.get("max", 1.0))),
            max(float(row.get("minimum", row.get("min", -1.0))), value),
        )
    joint_names = {str(row.get("name") or "") for row in joints}
    roots = [str(row.get("name") or "") for row in joints if not str(row.get("parent") or "")]
    unresolved = [
        str(row.get("name") or "") for row in joints
        if str(row.get("parent") or "") and str(row.get("parent")) not in joint_names
    ]
    runtime["control_values"] = solved
    return _receipt(
        "tc.rig_definition", "succeeded" if not unresolved else "failed", runtime,
        joints=joints, joint_count=len(joints), roots=roots, unresolved_joints=unresolved,
        control_values=solved,
    )


def _rig_mapping(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    available = {
        str(value) for value in runtime.get("scene_nodes") or ()
    }
    roles = {str(key): str(value) for key, value in dict(values.get("roles") or {}).items()}
    mapped = {role: node for role, node in roles.items() if not available or node in available}
    missing = sorted(role for role in roles if role not in mapped)
    runtime["role_mapping"] = mapped
    return _receipt(
        "tc.rig_mapping", "succeeded" if not missing else "needs_mapping", runtime,
        mapping=mapped, missing_roles=missing,
        confidence=float(values.get("confidence", 0.0)),
    )


def _rig_module(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    inputs = dict(runtime.get("inputs") or {})
    settings = dict(values.get("settings") or {})
    operation = str(settings.get("operation") or "passthrough").casefold()
    source_values = [float(value) for value in inputs.values()]
    if operation == "sum":
        solved_value = sum(source_values)
    elif operation == "multiply":
        solved_value = 1.0
        for value in source_values:
            solved_value *= value
    else:
        solved_value = source_values[0] if source_values else float(settings.get("default", 0.0))
    outputs: dict[str, float] = {}
    for row in values.get("outputs") or ():
        if isinstance(row, Mapping) and row.get("name"):
            outputs[str(row["name"])] = solved_value * float(row.get("scale", 1.0))
        elif str(row):
            outputs[str(row)] = solved_value
    runtime["outputs"] = outputs
    return _receipt(
        "tc.rig_module", "succeeded", runtime,
        module_type=str(values.get("module_type") or "custom"), outputs=outputs,
        evaluated_node_count=len(values.get("nodes") or ()),
    )


def _control_shapes(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    shapes = [deepcopy(dict(row)) for row in values.get("shapes") or () if isinstance(row, Mapping)]
    requested = str(runtime.get("shape_name") or "")
    selected = next((row for row in shapes if str(row.get("name") or "") == requested), shapes[0] if shapes else None)
    return _receipt("tc.control_shape_library", "succeeded" if selected else "failed", runtime,
                    shape_count=len(shapes), selected_shape=selected)


def _vec3(value: Any) -> list[float]:
    row = list(value or (0.0, 0.0, 0.0)); row.extend([0.0] * (3 - len(row)))
    return [float(row[0]), float(row[1]), float(row[2])]


def _lerp(first: list[float], second: list[float], weight: float) -> list[float]:
    amount = min(1.0, max(0.0, float(weight)))
    return [a + (b - a) * amount for a, b in zip(first, second)]


def _constraints(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    transforms = {str(key): deepcopy(dict(value)) for key, value in dict(runtime.get("transforms") or {}).items()}
    applied = []
    for raw in values.get("constraints") or ():
        if not isinstance(raw, Mapping) or not bool(raw.get("enabled", True)): continue
        row = dict(raw); kind = str(row.get("type") or "parent").casefold()
        if bool(row.get("source_owned")) or kind not in {"parent", "point", "orient", "rotate", "scale"}: continue
        source_id = str(row.get("source") or row.get("driver") or ""); target_id = str(row.get("target") or row.get("driven") or "")
        if source_id not in transforms or target_id not in transforms: continue
        source, target = transforms[source_id], transforms[target_id]; weight = float(row.get("weight", 1.0))
        if kind in {"parent", "point"}: target["translation"] = _lerp(_vec3(target.get("translation")), _vec3(source.get("translation")), weight)
        if kind in {"parent", "orient", "rotate"}: target["rotation"] = _lerp(_vec3(target.get("rotation")), _vec3(source.get("rotation")), weight)
        if kind in {"parent", "scale"}: target["scale"] = _lerp(_vec3(target.get("scale") or (1, 1, 1)), _vec3(source.get("scale") or (1, 1, 1)), weight)
        applied.append(str(row.get("name") or f"{source_id}->{target_id}"))
    runtime["transforms"] = transforms
    return _receipt("tc.constraint_graph", "succeeded", runtime, applied_constraints=applied, transforms=deepcopy(transforms))


def _blend_shapes(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    positions = list(runtime.get("positions") or ()); telemetry = BlendShapeTelemetry()
    result = evaluate_blend_shape(
        positions, list(values.get("channels") or ()), weights=dict(runtime.get("weights") or {}),
        driver_values=dict(runtime.get("driver_values") or {}), frame=runtime.get("frame"), telemetry=telemetry,
    )
    runtime["positions"] = result
    return _receipt("tc.blend_shape_rig", "succeeded", runtime, positions=result,
                    resolved_weights=dict(telemetry.resolved_weights), active_targets=telemetry.active_targets)


def _ordered_deformers(values: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """Preserve authored stack order. Never guess which stage an ID refers to."""
    rows = list(values.get("deformers") or ())
    if any(not isinstance(row, Mapping) or type(row.get("enabled", True)) is not bool for row in rows):
        raise ValueError("Each deformer must be an object with a Boolean enabled flag.")
    order = values.get("evaluation_order")
    if not order:
        return rows
    if not isinstance(order, (tuple, list)):
        raise ValueError("Deformer evaluation_order must be a list of stage names or IDs.")
    aliases = {}
    for index, row in enumerate(rows):
        for field in ("native_id", "id", "name"):
            key = str(row.get(field) or "")
            if key and aliases.setdefault(key, index) != index:
                raise ValueError(f"Ambiguous deformer identity {key!r}.")
    indices = [aliases.get(str(key)) for key in order]
    if None in indices or len(indices) != len(set(indices)):
        raise ValueError("Deformer evaluation_order contains an unknown or repeated stage.")
    active = {i for i, row in enumerate(rows) if row.get("enabled", True)}
    if active.difference(indices):
        raise ValueError("Deformer evaluation_order omits an enabled stage.")
    return [rows[i] for i in indices]


def _deformers(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    """Only a complete stack can succeed. Keep the valid prefix for recovery."""
    positions = list(runtime.get("positions") or ())
    executed, skipped = [], []
    missing_positions = False
    for row in _ordered_deformers(values):
        if not row.get("enabled", True):
            continue
        kind = str(row.get("type") or "unknown").casefold()
        name = str(row.get("name") or row.get("native_id") or row.get("id") or kind)
        settings = row.get("settings") or row
        if skipped:
            reason = f"Blocked by {skipped[0]['name']!r} upstream."
        elif values.get("connections"):
            reason = "Resolve graph connections in the source application or supply a baked stack."
        elif row.get("source_owned"):
            reason = "Evaluate in the source application and supply the baked geometry."
        elif kind != "blend_shape":
            reason = f"The portable stack cannot evaluate {kind!r}. Bake this stage before continuing."
        elif not isinstance(settings, Mapping) or not settings.get("targets"):
            reason = "Provide blend shape targets or bake this stage."
        elif not positions:
            missing_positions = True
            reason = "Supply upstream vertex positions before evaluating the stack."
        else:
            positions = evaluate_blend_shape(
                positions, settings["targets"],
                weights=dict(settings.get("weights") or runtime.get("weights") or {}),
                driver_values=dict(settings.get("driver_values") or runtime.get("driver_values") or {}),
                frame=settings.get("frame", runtime.get("frame")),
            )
            executed.append(name)
            continue
        skipped.append({"name": name, "type": kind, "bake_policy": str(row.get("bake_policy") or ""),
                        "reason": reason})
    runtime["positions"] = positions
    status = "succeeded"
    details = {}
    if skipped:
        first = skipped[0]
        status = "partial" if executed else "requires_bake"
        if missing_positions:
            status = "missing_slots"
        details = {"success": False, "error": f"{first['name']}: {first['reason']}",
                   "resume_from": first["name"]}
    return _receipt("tc.deformer_graph", status, runtime, positions=positions,
                    executed_deformers=executed, skipped_deformers=skipped, **details)


def _correctives(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    drivers = list(values.get("drivers") or ()); weights = evaluate_pose_space_correctives(drivers, dict(runtime.get("pose_values") or {}))
    runtime["corrective_weights"] = weights
    return _receipt("tc.corrective_shape_set", "succeeded", runtime, weights=weights)


def _pose_space(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    correctives = []
    for row in values.get("deformers") or ():
        if isinstance(row, Mapping): correctives.extend(list(row.get("correctives") or ()))
    weights = evaluate_pose_space_correctives(correctives, dict(runtime.get("pose_values") or {}))
    runtime["corrective_weights"] = weights
    return _receipt("tc.pose_space_deformer", "succeeded", runtime, weights=weights)


def _facial(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    result = evaluate_facs_controls(values, dict(runtime.get("control_values") or {}))
    runtime["facial_output"] = deepcopy(result)
    return _receipt("tc.facial_rig", "succeeded", runtime, output=result)


def _body(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    requested = dict(runtime.get("control_values") or {}); solved = {}
    for row in values.get("controls") or ():
        if not isinstance(row, Mapping) or not row.get("name"): continue
        name = str(row["name"]); value = float(requested.get(name, row.get("default", 0.0)))
        solved[name] = min(float(row.get("maximum", row.get("max", 1.0))), max(float(row.get("minimum", row.get("min", -1.0))), value))
    runtime["body_controls"] = solved
    return _receipt("tc.body_rig", "succeeded", runtime, controls=solved, module_count=len(values.get("modules") or ()))


def _pose_library(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    poses = [dict(row) for row in values.get("poses") or () if isinstance(row, Mapping)]
    requested = str(runtime.get("pose_name") or ""); pose = next((row for row in poses if str(row.get("name") or "") == requested), None)
    weight = min(1.0, max(0.0, float(runtime.get("weight", 1.0)))); controls = {
        str(key): float(value) * weight for key, value in dict((pose or {}).get("controls") or (pose or {}).get("values") or {}).items()
    }
    runtime["pose_controls"] = controls
    return _receipt("tc.pose_library", "succeeded" if pose else "failed", runtime, pose=deepcopy(pose), controls=controls)


def _rig_tests(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    actual = {str(key): float(value) for key, value in dict(runtime.get("pose_values") or {}).items()}
    results: list[dict[str, Any]] = []
    for index, raw in enumerate(values.get("tests") or ()):
        if not isinstance(raw, Mapping):
            continue
        row = dict(raw)
        expected = {str(key): float(value) for key, value in dict(row.get("expected") or {}).items()}
        tolerance = max(0.0, float(row.get("tolerance", 1.0e-4)))
        deltas = {key: abs(actual.get(key, 0.0) - value) for key, value in expected.items()}
        results.append({
            "name": str(row.get("name") or f"test_{index}"),
            "passed": all(delta <= tolerance for delta in deltas.values()),
            "tolerance": tolerance,
            "deltas": deltas,
        })
    passed = all(row["passed"] for row in results)
    runtime["test_results"] = results
    return _receipt(
        "tc.rig_test_pose_set", "succeeded" if passed else "failed", runtime,
        passed=passed, passed_count=sum(1 for row in results if row["passed"]),
        test_count=len(results), results=results,
    )


def _calibration(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    measurements = {str(key): float(value) for key, value in dict(values.get("measurements") or {}).items()}
    scale = float(runtime.get("scale", 1.0)); scaled = {key: value * scale for key, value in measurements.items()}
    runtime["measurements"] = scaled
    return _receipt("tc.rig_calibration_profile", "succeeded", runtime, measurements=scaled,
                    neutral_pose=deepcopy(dict(values.get("neutral_pose") or {})),
                    axis_conventions=deepcopy(dict(values.get("axis_conventions") or {})))


def _muscles(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    drivers = {str(key): float(value) for key, value in dict(runtime.get("driver_values") or {}).items()}
    solved: dict[str, dict[str, float]] = {}
    for raw in values.get("muscles") or ():
        if not isinstance(raw, Mapping) or not raw.get("name"):
            continue
        row = dict(raw)
        name = str(row["name"])
        driver = str(row.get("activation_driver") or name)
        activation = min(1.0, max(0.0, drivers.get(driver, float(row.get("activation", 0.0)))))
        solved[name] = {
            "activation": activation,
            "bulge": activation * float(row.get("bulge", 1.0)),
            "slide": activation * float(row.get("slide", 0.0)),
            "jiggle": activation * float(row.get("jiggle", 0.0)),
        }
    runtime["muscles"] = deepcopy(solved)
    return _receipt(
        "tc.muscle_rig", "succeeded", runtime, muscles=solved,
        tissue_layers=deepcopy(list(values.get("tissue_layers") or ())),
        fallback_policy=str(values.get("fallback_policy") or "pose_correctives"),
    )


def _retarget(values: Mapping[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    source_pose = {
        str(key): deepcopy(dict(value))
        for key, value in dict(runtime.get("source_pose") or {}).items()
        if isinstance(value, Mapping)
    }
    target_pose = {
        str(key): deepcopy(dict(value))
        for key, value in dict(values.get("target_pose") or {}).items()
        if isinstance(value, Mapping)
    }
    root_settings = dict(values.get("root_settings") or {})
    global_scale = float(root_settings.get("scale", 1.0))
    mapped: list[dict[str, Any]] = []
    for raw in values.get("chain_mapping") or ():
        if not isinstance(raw, Mapping):
            continue
        row = dict(raw)
        source_name = str(row.get("source") or "")
        target_name = str(row.get("target") or "")
        if not source_name or not target_name or source_name not in source_pose:
            continue
        source_transform = source_pose[source_name]
        target_transform = target_pose.setdefault(target_name, {})
        weight = min(1.0, max(0.0, float(row.get("weight", 1.0))))
        source_translation = _vec3(source_transform.get("translation"))
        if str(row.get("translation_mode") or "scaled").casefold() == "scaled":
            source_translation = [value * global_scale for value in source_translation]
        target_transform["translation"] = _lerp(
            _vec3(target_transform.get("translation")), source_translation, weight,
        )
        target_transform["rotation"] = _lerp(
            _vec3(target_transform.get("rotation")), _vec3(source_transform.get("rotation")), weight,
        )
        mapped.append({"source": source_name, "target": target_name, "weight": weight})
    runtime["target_pose"] = target_pose
    return _receipt(
        "tc.retarget_profile", "succeeded" if mapped else "failed", runtime,
        target_pose=target_pose, mapped_chains=mapped, root_settings=deepcopy(root_settings),
    )


__all__ = ["execute_rig_asset"]
