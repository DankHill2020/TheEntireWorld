"""Media source, playlist, proxy, caption, capture, camera and color assets."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass
import json
import math
import os
from pathlib import Path
import random
from typing import Any, Mapping

from .asset_database_service import AssetDatabase, DerivedArtifact
from .asset_operations_service import AssetOperationsService
from .asset_schema_service import default_asset_properties
from tech_connector.game_engine.runtime.media_production_runtime_service import execute_media_production


MEDIA_PRODUCTION_SCHEMA = "tech_connector.media_production.v1"
MEDIA_PRODUCTION_RUNTIME_SCHEMA = "tech_connector.media_production.runtime.v1"
MEDIA_PRODUCTION_TYPES = frozenset({
    "tc.media_source", "tc.media_playlist", "tc.media_proxy_set", "tc.subtitle_track",
    "tc.image_sequence", "tc.capture_profile", "tc.compositing_graph", "tc.camera_profile",
    "tc.lens_distortion_profile", "tc.color_transform",
})


@dataclass(frozen=True)
class MediaProductionIssue:
    severity: str
    code: str
    message: str
    subject: str = ""
    fix: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class MediaProductionAssetService:
    """Uses quick local edits and deterministic preview/cook products."""

    def __init__(self, project_root: str | Path, database: AssetDatabase) -> None:
        self.project_root = Path(project_root).expanduser().resolve(); self.database = database
        self.operations = AssetOperationsService(self.project_root, database)

    def create(self, type_id: str, name: str, *, folder: str | Path = "Assets/Media",
               properties: Mapping[str, Any] | None = None):
        resolved = str(type_id).casefold()
        if resolved not in MEDIA_PRODUCTION_TYPES: raise ValueError(f"{type_id} is not a media production type.")
        values = default_asset_properties(resolved); values.update(deepcopy(dict(properties or {})))
        receipt = self.operations.create_asset(resolved, name, folder=folder, properties=values)
        self.rebuild_dependencies(receipt.asset_id); return receipt

    def properties(self, asset_id: str) -> dict[str, Any]:
        record = self._require(asset_id); payload = json.loads(record.source_path.read_text(encoding="utf-8"))
        values = default_asset_properties(record.asset_type); values.update(deepcopy(dict(payload.get("properties") or {}))); return values

    def update(self, asset_id: str, values: Mapping[str, Any]) -> dict[str, Any]:
        record = self._require(asset_id); properties = self.properties(asset_id); properties.update(deepcopy(dict(values or {})))
        payload = {"schema": MEDIA_PRODUCTION_SCHEMA, "type_id": record.asset_type, "name": record.source_path.name.split(".", 1)[0], "properties": properties}
        temporary = record.source_path.with_name(f".{record.source_path.name}.{os.getpid()}.tmp")
        temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"); os.replace(temporary, record.source_path)
        self._register_dependencies(record, properties); return properties

    def validate(self, asset_id: str) -> list[MediaProductionIssue]:
        record = self._require(asset_id); values = self.properties(asset_id); issues: list[MediaProductionIssue] = []
        for dependency, kind in self._dependency_edges(values):
            if self.database.asset(dependency) is None: issues.append(MediaProductionIssue("error", "missing_dependency", f"Missing {kind}: {dependency}", dependency, "Choose a registered project asset."))
        required = {
            "tc.media_source": ("uri", "source_kind", "frame_rate"), "tc.media_playlist": ("items",),
            "tc.media_proxy_set": ("source_asset_id", "proxies", "default_tier"), "tc.subtitle_track": ("locale", "cues", "kind"),
            "tc.image_sequence": ("pattern", "frame_rate"), "tc.capture_profile": ("source", "resolution", "frame_rate", "codec", "container"),
            "tc.compositing_graph": ("output_node_id", "nodes", "resolution"), "tc.camera_profile": ("sensor_size", "focal_length", "aperture"),
            "tc.lens_distortion_profile": ("model", "coefficients", "principal_point"), "tc.color_transform": ("input_space", "output_space", "matrix", "offset"),
        }[record.asset_type]
        for key in required:
            if values.get(key) in (None, "", [], {}): issues.append(MediaProductionIssue("error", "required_value", f"{key} is required.", key))
        for key in ("frame_rate",):
            if key in values:
                rate = values[key]
                if not isinstance(rate, (list, tuple)) or len(rate) != 2 or float(rate[0]) <= 0 or float(rate[1]) <= 0:
                    issues.append(MediaProductionIssue("error", "frame_rate", "Frame rate must be a positive numerator/denominator pair.", key))
        if record.asset_type == "tc.compositing_graph":
            ids = [str(row.get("id") or "") for row in values.get("nodes") or () if isinstance(row, Mapping)]
            if any(not item for item in ids) or len(ids) != len(set(ids)): issues.append(MediaProductionIssue("error", "node_ids", "Compositing node IDs must be unique and non-empty."))
            if str(values.get("output_node_id") or "") not in ids: issues.append(MediaProductionIssue("error", "output_node", "Output node must reference a graph node."))
        if record.asset_type == "tc.subtitle_track":
            previous = -math.inf
            for cue in values.get("cues") or ():
                if not isinstance(cue, Mapping): continue
                start, end = float(cue.get("start", -1)), float(cue.get("end", -1))
                if start < previous or end <= start: issues.append(MediaProductionIssue("error", "cue_timing", "Caption cues must be ordered and have positive duration.")); break
                previous = start
        if record.asset_type == "tc.image_sequence" and int(values.get("last_frame", 0)) < int(values.get("first_frame", 0)):
            issues.append(MediaProductionIssue("error", "frame_range", "Last frame must be greater than or equal to first frame."))
        if record.asset_type == "tc.camera_profile" and (float(values.get("focal_length", 0)) <= 0 or float(values.get("aperture", 0)) <= 0):
            issues.append(MediaProductionIssue("error", "camera_lens", "Focal length and aperture must be positive."))
        return issues

    def preview(self, asset_id: str, *, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        record = self._require(asset_id); values = self.properties(asset_id); context = dict(context or {})
        result: dict[str, Any] = {"asset_id": asset_id, "type_id": record.asset_type, "enabled": bool(values.get("enabled", True))}
        if record.asset_type == "tc.media_playlist":
            items = list(values.get("items") or ()); seed = int(context.get("seed", 0))
            if values.get("shuffle"): random.Random(seed).shuffle(items)
            index = int(context.get("index", 0)); result["item"] = deepcopy(items[index % len(items)]) if items else None
        elif record.asset_type == "tc.subtitle_track":
            time_seconds = float(context.get("time", 0.0)); result["cues"] = [deepcopy(row) for row in values.get("cues") or () if float(row.get("start", 0)) <= time_seconds < float(row.get("end", 0))]
        elif record.asset_type == "tc.image_sequence":
            rate = values.get("frame_rate") or [24, 1]; fps = float(rate[0]) / float(rate[1]); first = int(values.get("first_frame", 0)); last = int(values.get("last_frame", first))
            result["frame"] = min(last, first + max(0, int(float(context.get("time", 0.0)) * fps)))
        elif record.asset_type == "tc.lens_distortion_profile":
            x, y = (context.get("point") or [0.5, 0.5]); cx, cy = values.get("principal_point") or [0.5, 0.5]; c = values.get("coefficients") or {}
            dx, dy = float(x) - float(cx), float(y) - float(cy); r2 = dx * dx + dy * dy; radial = 1 + float(c.get("k1", 0)) * r2 + float(c.get("k2", 0)) * r2 * r2
            result["point"] = [float(cx) + dx * radial, float(cy) + dy * radial]
        elif record.asset_type == "tc.color_transform":
            rgb = [float(v) for v in context.get("rgb", [0, 0, 0])]; matrix = values.get("matrix"); offset = values.get("offset")
            result["rgb"] = [sum(float(matrix[row][column]) * rgb[column] for column in range(3)) + float(offset[row]) for row in range(3)]
        else: result["properties"] = deepcopy(values)
        return result

    def execute(self, asset_id: str, *, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Execute the asset's portable timing, optical, color or compositing contract."""
        record = self._require(asset_id)
        issues = [item.message for item in self.validate(asset_id) if item.severity == "error"]
        if issues:
            raise ValueError("Media production asset is not executable: " + " ".join(issues))
        return execute_media_production(record.asset_type, self.properties(asset_id), context)

    def cook(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        record = self._require(asset_id); issues = self.validate(asset_id); errors = [item.message for item in issues if item.severity == "error"]
        if errors: raise ValueError("Media production asset is not cookable: " + " ".join(errors))
        payload = {"schema": MEDIA_PRODUCTION_RUNTIME_SCHEMA, "asset_id": asset_id, "type_id": record.asset_type,
                   "platform": str(platform), "quality": str(quality), "properties": self.properties(asset_id),
                   "dependency_closure": list(self.database.dependency_closure((asset_id,))),
                   "warnings": [item.to_dict() for item in issues if item.severity == "warning"], "native_backend_qualified": False}
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return self.database.store_derived(asset_id, f"media_production:{platform}:{quality}", encoded,
                                           metadata={"type_id": record.asset_type, "platform": platform, "quality": quality, "native_backend_qualified": False}, extension=".tcmedia")

    def rebuild_dependencies(self, asset_id: str) -> tuple[tuple[str, str], ...]:
        record = self._require(asset_id); return self._register_dependencies(record, self.properties(asset_id))

    def _register_dependencies(self, record: Any, values: Mapping[str, Any]) -> tuple[tuple[str, str], ...]:
        edges = [edge for edge in self._dependency_edges(values) if self.database.asset(edge[0]) is not None]
        self.database.register_asset(record.source_path, record.asset_type, asset_id=record.asset_id, metadata=record.metadata, dependencies=edges); return tuple(edges)

    @staticmethod
    def _dependency_edges(values: Mapping[str, Any]) -> list[tuple[str, str]]:
        result: list[tuple[str, str]] = []; seen: set[str] = set()
        for key, value in values.items():
            candidates = [value] if key.endswith("_asset_id") else list(value or ()) if key.endswith("_asset_ids") else []
            for candidate in candidates:
                dependency = str(candidate or "")
                if dependency and dependency not in seen: seen.add(dependency); result.append((dependency, key.removesuffix("_asset_id").removesuffix("_asset_ids")))
        return result

    def _require(self, asset_id: str):
        record = self.database.asset(str(asset_id))
        if record is None: raise KeyError(asset_id)
        if record.asset_type not in MEDIA_PRODUCTION_TYPES: raise ValueError(f"{record.asset_type} is not a media production type.")
        return record


__all__ = ["MEDIA_PRODUCTION_SCHEMA", "MEDIA_PRODUCTION_RUNTIME_SCHEMA", "MEDIA_PRODUCTION_TYPES", "MediaProductionIssue", "MediaProductionAssetService"]
