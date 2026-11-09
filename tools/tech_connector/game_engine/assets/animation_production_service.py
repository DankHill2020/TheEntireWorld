"""Portable animation and cinematic production assets.

Documents stay small and cheap to edit. Dependency closure and runtime indexing are
intentionally deferred to validation/cook so timeline interaction remains responsive.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
from typing import Any, Mapping

from .asset_database_service import AssetDatabase, DerivedArtifact
from .asset_operations_service import AssetOperationsService
from .asset_schema_service import default_asset_properties


ANIMATION_PRODUCTION_SCHEMA = "tech_connector.animation_production.v1"
ANIMATION_PRODUCTION_RUNTIME_SCHEMA = "tech_connector.animation_production.runtime.v1"
ANIMATION_PRODUCTION_ASSET_TYPES = frozenset({
    "tc.animation_take", "tc.animation_layer_stack", "tc.pose_asset",
    "tc.animation_montage", "tc.additive_animation", "tc.motion_matching_database",
    "tc.motion_trajectory", "tc.sync_marker_set", "tc.animation_event_track",
    "tc.root_motion_profile", "tc.curve_set", "tc.camera_animation",
    "tc.shot_sequence", "tc.cinematic_camera", "tc.lens_calibration",
    "tc.render_queue_preset",
})


@dataclass(frozen=True)
class AnimationProductionIssue:
    severity: str
    code: str
    message: str
    subject: str = ""
    fix: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class AnimationProductionService:
    def __init__(self, project_root: str | Path, database: AssetDatabase) -> None:
        self.project_root = Path(project_root).expanduser().resolve()
        self.database = database
        self.operations = AssetOperationsService(self.project_root, database)

    def create(self, type_id: str, name: str, *, folder: str | Path = "Assets/Animation",
               properties: Mapping[str, Any] | None = None):
        resolved = str(type_id).casefold()
        if resolved not in ANIMATION_PRODUCTION_ASSET_TYPES:
            raise ValueError(f"{type_id} is not an animation-production asset type.")
        values = default_asset_properties(resolved)
        values.update(deepcopy(dict(properties or {})))
        receipt = self.operations.create_asset(resolved, name, folder=folder, properties=values)
        self.rebuild_dependencies(receipt.asset_id)
        return receipt

    def properties(self, asset_id: str) -> dict[str, Any]:
        record = self._require(asset_id)
        payload = json.loads(record.source_path.read_text(encoding="utf-8"))
        values = default_asset_properties(record.asset_type)
        values.update(deepcopy(dict(payload.get("properties") or {})))
        return values

    def update(self, asset_id: str, values: Mapping[str, Any]) -> dict[str, Any]:
        record = self._require(asset_id)
        properties = self.properties(asset_id)
        properties.update(deepcopy(dict(values or {})))
        payload = {"schema": ANIMATION_PRODUCTION_SCHEMA, "type_id": record.asset_type,
                   "name": record.source_path.name.split(".", 1)[0], "properties": properties}
        temporary = record.source_path.with_name(f".{record.source_path.name}.{os.getpid()}.tmp")
        temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(temporary, record.source_path)
        self._register_dependencies(record, properties)
        return properties

    def validate(self, asset_id: str) -> list[AnimationProductionIssue]:
        record = self._require(asset_id); values = self.properties(asset_id)
        issues: list[AnimationProductionIssue] = []
        for dependency, kind in self._dependency_edges(values):
            if self.database.asset(dependency) is None:
                issues.append(AnimationProductionIssue("error", "missing_dependency", f"Missing {kind}: {dependency}", dependency, "Choose a registered project asset."))
        required = {
            "tc.animation_take": ("skeleton_asset_id", "frame_range"),
            "tc.animation_layer_stack": ("layers",), "tc.pose_asset": ("skeleton_asset_id", "poses"),
            "tc.animation_montage": ("segments",), "tc.additive_animation": ("source_asset_id", "base_asset_id"),
            "tc.motion_matching_database": ("clip_asset_ids",), "tc.motion_trajectory": ("samples",),
            "tc.sync_marker_set": ("markers",), "tc.animation_event_track": ("events",),
            "tc.root_motion_profile": ("mode",), "tc.curve_set": ("curves",),
            "tc.camera_animation": ("channels",), "tc.shot_sequence": ("shots",),
            "tc.lens_calibration": ("samples",), "tc.render_queue_preset": ("resolution", "format"),
        }.get(record.asset_type, ())
        for key in required:
            if not values.get(key):
                issues.append(AnimationProductionIssue("error", "required_value", f"{key} is required.", key, "Provide a value before cooking."))
        frame_range = list(values.get("frame_range") or ())
        if frame_range and (len(frame_range) != 2 or float(frame_range[1]) <= float(frame_range[0])):
            issues.append(AnimationProductionIssue("error", "invalid_frame_range", "Frame range must contain an end after its start.", "frame_range"))
        if values.get("sample_rate") is not None and float(values.get("sample_rate") or 0) <= 0:
            issues.append(AnimationProductionIssue("error", "invalid_sample_rate", "Sample rate must be positive.", "sample_rate"))
        for key in ("markers", "curves"):
            names = [str(row.get("name") or "") for row in values.get(key) or () if isinstance(row, Mapping)]
            if names and (any(not name for name in names) or len(names) != len(set(names))):
                issues.append(AnimationProductionIssue("error", "duplicate_names", f"{key} names must be unique and non-empty.", key))
        if record.asset_type == "tc.shot_sequence":
            ordered = sorted((dict(row) for row in values.get("shots") or () if isinstance(row, Mapping)), key=lambda row: int(row.get("start_frame") or 0))
            for first, second in zip(ordered, ordered[1:]):
                if int(first.get("end_frame") or 0) > int(second.get("start_frame") or 0):
                    issues.append(AnimationProductionIssue("warning", "overlapping_shots", "Shot ranges overlap; use rows for intentional overlaps.", "shots"))
        resolution = list(values.get("resolution") or ())
        if record.asset_type == "tc.render_queue_preset" and (len(resolution) != 2 or any(int(v) <= 0 for v in resolution)):
            issues.append(AnimationProductionIssue("error", "invalid_resolution", "Render resolution requires two positive dimensions.", "resolution"))
        return issues

    def cook(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        record = self._require(asset_id); issues = self.validate(asset_id)
        errors = [issue.message for issue in issues if issue.severity == "error"]
        if errors: raise ValueError("Animation asset is not cookable: " + " ".join(errors))
        payload = {"schema": ANIMATION_PRODUCTION_RUNTIME_SCHEMA, "asset_id": asset_id,
                   "type_id": record.asset_type, "platform": platform, "quality": quality,
                   "properties": self.properties(asset_id),
                   "dependency_closure": list(self.database.dependency_closure((asset_id,))),
                   "warnings": [issue.to_dict() for issue in issues if issue.severity == "warning"]}
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return self.database.store_derived(asset_id, f"animation_production:{platform}:{quality}", encoded,
                                           metadata={"type_id": record.asset_type, "platform": platform, "quality": quality},
                                           extension=".tcanimation")

    def rebuild_dependencies(self, asset_id: str) -> tuple[tuple[str, str], ...]:
        record = self._require(asset_id)
        return self._register_dependencies(record, self.properties(asset_id))

    def _register_dependencies(self, record: Any, values: Mapping[str, Any]) -> tuple[tuple[str, str], ...]:
        edges = [edge for edge in self._dependency_edges(values) if self.database.asset(edge[0]) is not None]
        self.database.register_asset(record.source_path, record.asset_type, asset_id=record.asset_id,
                                     metadata=record.metadata, dependencies=edges)
        return tuple(edges)

    @staticmethod
    def _dependency_edges(values: Mapping[str, Any]) -> list[tuple[str, str]]:
        candidates: list[tuple[str, str]] = []
        singular = ("skeleton_asset_id", "source_asset_id", "base_asset_id", "reference_pose_asset_id",
                    "level_sequence_asset_id", "camera_asset_id", "lens_calibration_asset_id",
                    "render_queue_preset_asset_id")
        plural = ("clip_asset_ids", "asset_ids")
        for key in singular:
            if values.get(key): candidates.append((str(values[key]), key.removesuffix("_asset_id")))
        for key in plural:
            candidates.extend((str(value), key.removesuffix("_asset_ids")) for value in values.get(key) or () if value)
        for key in ("layers", "segments", "shots", "poses"):
            for row in values.get(key) or ():
                if isinstance(row, Mapping):
                    for field in ("asset_id", "clip_asset_id", "sequence_asset_id", "camera_asset_id", "level_asset_id"):
                        if row.get(field): candidates.append((str(row[field]), key.rstrip("s")))
        result: list[tuple[str, str]] = []; seen: set[str] = set()
        for dependency, kind in candidates:
            if dependency and dependency not in seen:
                seen.add(dependency); result.append((dependency, kind))
        return result

    def _require(self, asset_id: str):
        record = self.database.asset(str(asset_id))
        if record is None: raise KeyError(asset_id)
        if record.asset_type not in ANIMATION_PRODUCTION_ASSET_TYPES:
            raise ValueError(f"{record.asset_type} is not an animation-production asset type.")
        return record
