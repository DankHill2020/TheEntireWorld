"""Portable multi-driver pose-space correctives for character deformation."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import math
from typing import Any, Mapping, Sequence

from tech_connector.game_engine.deformation.blend_shape import set_blend_shape_weights


POSE_SPACE_SCHEMA = "tech_connector.pose_space_deformer.v1"


@dataclass(frozen=True)
class PoseSpaceCorrective:
    corrective_id: str
    target_id: str
    center: Mapping[str, float]
    radius: float = 0.25
    gain: float = 1.0
    kernel: str = "gaussian"
    enabled: bool = True

    def validated(self) -> "PoseSpaceCorrective":
        center = {str(key): float(value) for key, value in self.center.items() if str(key)}
        if not self.corrective_id or not self.target_id or not center:
            raise ValueError("Pose-space correctives require ids, a target, and at least one driver channel.")
        if not math.isfinite(self.radius) or self.radius <= 0.0:
            raise ValueError("Pose-space corrective radius must be finite and positive.")
        if not math.isfinite(self.gain) or self.gain < 0.0:
            raise ValueError("Pose-space corrective gain must be finite and nonnegative.")
        if self.kernel not in {"gaussian", "linear", "wendland"}:
            raise ValueError("Pose-space kernel must be gaussian, linear, or wendland.")
        if not all(math.isfinite(value) for value in center.values()):
            raise ValueError("Pose-space corrective centers must be finite.")
        return PoseSpaceCorrective(
            str(self.corrective_id), str(self.target_id), center, float(self.radius),
            float(self.gain), str(self.kernel), bool(self.enabled),
        )


def pose_space_corrective_from_dict(value: Mapping[str, Any]) -> PoseSpaceCorrective:
    row = dict(value)
    return PoseSpaceCorrective(
        str(row.get("corrective_id") or row.get("id") or row.get("name") or ""),
        str(row.get("target_id") or row.get("target") or ""),
        dict(row.get("center") or row.get("pose") or {}),
        float(row.get("radius", 0.25)), float(row.get("gain", 1.0)),
        str(row.get("kernel") or "gaussian").casefold(), bool(row.get("enabled", True)),
    ).validated()


def evaluate_pose_space_correctives(
    correctives: Sequence[PoseSpaceCorrective | Mapping[str, Any]],
    pose_values: Mapping[str, float],
) -> dict[str, float]:
    """Evaluate multi-dimensional RBF correctives without normalizing overlaps away."""

    current = {str(key): float(value) for key, value in pose_values.items()}
    result: dict[str, float] = {}
    for raw in correctives:
        corrective = raw.validated() if isinstance(raw, PoseSpaceCorrective) else pose_space_corrective_from_dict(raw)
        if not corrective.enabled:
            continue
        distance = math.sqrt(sum(
            (current.get(channel, 0.0) - target) ** 2
            for channel, target in corrective.center.items()
        )) / corrective.radius
        if corrective.kernel == "gaussian":
            response = math.exp(-0.5 * distance * distance)
        elif corrective.kernel == "linear":
            response = max(0.0, 1.0 - distance)
        else:
            amount = max(0.0, 1.0 - distance)
            response = amount ** 4 * (4.0 * distance + 1.0)
        result[corrective.target_id] = min(
            1.0, result.get(corrective.target_id, 0.0) + response * corrective.gain,
        )
    return result


def build_pose_space_deformer(
    correctives: Sequence[PoseSpaceCorrective | Mapping[str, Any]], *,
    deformer_id: str = "face_pose_space", blend_shape_deformer_id: str = "",
) -> dict[str, Any]:
    validated = [
        value.validated() if isinstance(value, PoseSpaceCorrective) else pose_space_corrective_from_dict(value)
        for value in correctives
    ]
    if len({value.corrective_id for value in validated}) != len(validated):
        raise ValueError("Pose-space corrective ids must be unique.")
    return {
        "schema": POSE_SPACE_SCHEMA, "deformer_id": str(deformer_id),
        "id": str(deformer_id), "name": str(deformer_id),
        "blend_shape_deformer_id": str(blend_shape_deformer_id),
        "correctives": [asdict(value) for value in validated],
        "evaluation": "multi_driver_rbf", "fallback_policy": "bake_to_blend_shapes",
    }


def attach_pose_space_deformer(
    rig_graph: Any, deformer: Mapping[str, Any], *, deformer_id: str = "",
) -> str:
    payload = build_pose_space_deformer(
        list(deformer.get("correctives") or ()),
        deformer_id=deformer_id or str(deformer.get("deformer_id") or "face_pose_space"),
        blend_shape_deformer_id=str(deformer.get("blend_shape_deformer_id") or ""),
    )
    identifier = str(payload["deformer_id"])
    facial = rig_graph.metadata.setdefault("pose_space_deformers", {})
    if identifier in facial:
        raise ValueError(f"Pose-space deformer already exists: {identifier}")
    facial[identifier] = payload
    return identifier


def apply_pose_space_values(rig_graph: Any, deformer_id: str, pose_values: Mapping[str, float]) -> dict[str, Any]:
    payload = dict((rig_graph.metadata.get("pose_space_deformers") or {}).get(str(deformer_id)) or {})
    if not payload:
        raise KeyError(f"Pose-space deformer does not exist: {deformer_id}")
    weights = evaluate_pose_space_correctives(list(payload.get("correctives") or ()), pose_values)
    blend_shape_id = str(payload.get("blend_shape_deformer_id") or "")
    if blend_shape_id:
        deformer = (rig_graph.deformers or {}).get(blend_shape_id)
        existing = dict(dict(deformer or {}).get("settings", {}).get("weights") or {})
        existing.update(weights)
        set_blend_shape_weights(rig_graph, blend_shape_id, existing, driver_values=pose_values)
    return {"deformer_id": str(deformer_id), "pose_values": dict(pose_values), "weights": weights}


__all__ = [
    "POSE_SPACE_SCHEMA", "PoseSpaceCorrective", "apply_pose_space_values",
    "attach_pose_space_deformer", "build_pose_space_deformer",
    "evaluate_pose_space_correctives", "pose_space_corrective_from_dict",
]
