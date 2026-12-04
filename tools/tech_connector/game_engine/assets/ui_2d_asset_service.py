"""Reusable UI, localization, sprite, tile, font, and accessibility assets."""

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


UI_2D_SCHEMA = "tech_connector.ui_2d_asset.v1"
UI_2D_RUNTIME_SCHEMA = "tech_connector.ui_2d_asset.runtime.v1"
UI_2D_ASSET_TYPES = frozenset({
    "tc.ui_component", "tc.ui_style", "tc.ui_theme", "tc.ui_animation", "tc.font_family",
    "tc.font_atlas", "tc.localization_table", "tc.localization_target", "tc.sprite",
    "tc.sprite_atlas", "tc.tile_set", "tc.tile_map", "tc.sprite_animation", "tc.vector_image",
    "tc.cursor", "tc.accessibility_profile", "tc.input_glyph_set",
})


@dataclass(frozen=True)
class UI2DAssetIssue:
    severity: str
    code: str
    message: str
    subject: str = ""
    fix: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class UI2DAssetService:
    """Dependency-local authoring with deterministic preview and cook products."""

    def __init__(self, project_root: str | Path, database: AssetDatabase) -> None:
        self.project_root = Path(project_root).expanduser().resolve()
        self.database = database
        self.operations = AssetOperationsService(self.project_root, database)

    def create(self, type_id: str, name: str, *, folder: str | Path = "Assets/UI",
               properties: Mapping[str, Any] | None = None):
        resolved = str(type_id).casefold()
        if resolved not in UI_2D_ASSET_TYPES:
            raise ValueError(f"{type_id} is not a UI/2D asset type.")
        values = default_asset_properties(resolved); values.update(deepcopy(dict(properties or {})))
        receipt = self.operations.create_asset(resolved, name, folder=folder, properties=values)
        self.rebuild_dependencies(receipt.asset_id)
        return receipt

    def properties(self, asset_id: str) -> dict[str, Any]:
        record = self._require(asset_id)
        payload = json.loads(record.source_path.read_text(encoding="utf-8"))
        values = default_asset_properties(record.asset_type); values.update(deepcopy(dict(payload.get("properties") or {})))
        return values

    def update(self, asset_id: str, values: Mapping[str, Any]) -> dict[str, Any]:
        record = self._require(asset_id); properties = self.properties(asset_id)
        properties.update(deepcopy(dict(values or {})))
        payload = {"schema": UI_2D_SCHEMA, "type_id": record.asset_type,
                   "name": record.source_path.name.split(".", 1)[0], "properties": properties}
        temporary = record.source_path.with_name(f".{record.source_path.name}.{os.getpid()}.tmp")
        temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(temporary, record.source_path)
        self._register_dependencies(record, properties)
        return properties

    def validate(self, asset_id: str) -> list[UI2DAssetIssue]:
        record = self._require(asset_id); values = self.properties(asset_id); issues: list[UI2DAssetIssue] = []
        for dependency, kind in self._dependency_edges(values):
            if self.database.asset(dependency) is None:
                issues.append(UI2DAssetIssue("error", "missing_dependency", f"Missing {kind}: {dependency}", dependency, "Choose a registered project asset."))
        required = {
            "tc.ui_component": ("root",), "tc.ui_style": ("selector", "properties"), "tc.ui_theme": ("tokens",),
            "tc.ui_animation": ("duration", "tracks"), "tc.font_family": ("faces",), "tc.font_atlas": ("font_family_asset_id", "glyph_ranges"),
            "tc.localization_table": ("source_locale", "locales", "entries"), "tc.localization_target": ("native_locale", "cultures", "table_asset_ids"),
            "tc.sprite": ("texture_asset_id", "region"), "tc.sprite_atlas": ("sprite_asset_ids", "max_size"),
            "tc.tile_set": ("sprite_atlas_asset_id", "tile_size", "tiles"), "tc.tile_map": ("tile_set_asset_id", "map_size", "layers"),
            "tc.sprite_animation": ("frames", "frames_per_second"), "tc.vector_image": ("source", "view_box"),
            "tc.cursor": ("sprite_asset_id", "hotspot"), "tc.accessibility_profile": ("minimum_touch_target", "contrast_ratio"),
            "tc.input_glyph_set": ("device", "glyphs"),
        }[record.asset_type]
        for key in required:
            if values.get(key) in (None, "", [], {}):
                issues.append(UI2DAssetIssue("error", "required_value", f"{key} is required.", key))
        if record.asset_type in {"tc.sprite", "tc.cursor"}:
            pair = values.get("pivot" if record.asset_type == "tc.sprite" else "hotspot")
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                issues.append(UI2DAssetIssue("error", "coordinate_pair", "Pivot/hotspot must contain two numbers."))
        if record.asset_type == "tc.ui_animation" and float(values.get("duration", 0.0)) <= 0:
            issues.append(UI2DAssetIssue("error", "duration", "UI animation duration must be positive."))
        if record.asset_type == "tc.sprite_animation" and float(values.get("frames_per_second", 0.0)) <= 0:
            issues.append(UI2DAssetIssue("error", "frame_rate", "Sprite animation FPS must be positive."))
        if record.asset_type == "tc.accessibility_profile":
            if float(values.get("contrast_ratio", 0.0)) < 3.0:
                issues.append(UI2DAssetIssue("warning", "contrast", "Contrast below 3:1 will fail common accessibility targets.", "contrast_ratio", "Use 4.5:1 for normal text."))
            if float(values.get("text_scale", 0.0)) <= 0:
                issues.append(UI2DAssetIssue("error", "text_scale", "Text scale must be positive."))
        if record.asset_type in {"tc.localization_table", "tc.localization_target"}:
            locales = list(values.get("locales") or values.get("cultures") or ())
            if len(locales) != len(set(map(str, locales))):
                issues.append(UI2DAssetIssue("error", "duplicate_locale", "Locales/cultures must be unique."))
        return issues

    def preview(self, asset_id: str, *, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        record = self._require(asset_id); values = self.properties(asset_id); context = dict(context or {})
        result: dict[str, Any] = {"asset_id": asset_id, "type_id": record.asset_type, "enabled": bool(values.get("enabled", True))}
        if record.asset_type == "tc.ui_component":
            root = deepcopy(dict(values.get("root") or {})); stack = [root] if root else []; widget_count = 0
            while stack:
                widget = stack.pop(); widget_count += 1
                stack.extend(dict(child) for child in widget.get("children") or () if isinstance(child, Mapping))
            result.update({"root": root, "widget_count": widget_count,
                           "parameter_count": len(values.get("parameters") or ())})
        elif record.asset_type == "tc.ui_style":
            result.update({"selector": str(values.get("selector") or "default"),
                           "resolved_properties": deepcopy(dict(values.get("properties") or {}))})
        elif record.asset_type == "tc.ui_theme":
            result.update({"tokens": deepcopy(dict(values.get("tokens") or {})),
                           "style_count": len(values.get("style_asset_ids") or ())})
        elif record.asset_type == "tc.ui_animation":
            duration = max(1.0e-9, float(values.get("duration", 1.0))); time_seconds = max(0.0, float(context.get("time", 0.0)))
            local_time = time_seconds % duration if values.get("loop") else min(time_seconds, duration)
            evaluated: dict[str, Any] = {}
            for track in values.get("tracks") or ():
                if not isinstance(track, Mapping): continue
                key = str(track.get("property") or track.get("name") or "")
                keys = sorted((dict(row) for row in track.get("keys") or () if isinstance(row, Mapping)),
                              key=lambda row: float(row.get("time", 0.0)))
                if not key or not keys: continue
                before = max((row for row in keys if float(row.get("time", 0.0)) <= local_time),
                             key=lambda row: float(row.get("time", 0.0)), default=keys[0])
                after = min((row for row in keys if float(row.get("time", 0.0)) >= local_time),
                            key=lambda row: float(row.get("time", 0.0)), default=keys[-1])
                first, second = before.get("value"), after.get("value"); start = float(before.get("time", 0.0)); end = float(after.get("time", start))
                if isinstance(first, (int, float)) and isinstance(second, (int, float)) and end > start:
                    alpha = (local_time - start) / (end - start); evaluated[key] = float(first) + (float(second) - float(first)) * alpha
                else: evaluated[key] = deepcopy(first)
            result.update({"time": local_time, "values": evaluated})
        elif record.asset_type == "tc.font_family":
            faces = [deepcopy(dict(row)) for row in values.get("faces") or () if isinstance(row, Mapping)]
            requested_weight = int(context.get("weight", 400)); requested_style = str(context.get("style") or "normal")
            candidates = [row for row in faces if str(row.get("style") or "normal") == requested_style] or faces
            selected = min(candidates, key=lambda row: abs(int(row.get("weight", 400)) - requested_weight)) if candidates else None
            result.update({"face_count": len(faces), "selected_face": selected})
        elif record.asset_type == "tc.font_atlas":
            result.update({"atlas_size": deepcopy(values.get("atlas_size")), "glyph_ranges": deepcopy(values.get("glyph_ranges")),
                           "distance_field": bool(values.get("distance_field", True))})
        elif record.asset_type == "tc.localization_table":
            key = str(context.get("key") or ""); locale = str(context.get("locale") or values.get("source_locale") or "en")
            row = dict((values.get("entries") or {}).get(key) or {})
            result.update({"key": key, "locale": locale, "text": row.get(locale, row.get(str(values.get("source_locale") or "en"), key))})
        elif record.asset_type == "tc.localization_target":
            result.update({"native_locale": str(values.get("native_locale") or "en"),
                           "cultures": list(values.get("cultures") or ()),
                           "table_count": len(values.get("table_asset_ids") or ())})
        elif record.asset_type == "tc.sprite":
            result.update({"texture_asset_id": str(values.get("texture_asset_id") or ""),
                           "region": deepcopy(values.get("region")), "pivot": deepcopy(values.get("pivot")),
                           "pixels_per_unit": float(values.get("pixels_per_unit", 100.0))})
        elif record.asset_type == "tc.sprite_atlas":
            result.update({"sprite_count": len(values.get("sprite_asset_ids") or ()),
                           "max_size": deepcopy(values.get("max_size")), "padding": int(values.get("padding", 0))})
        elif record.asset_type == "tc.tile_set":
            result.update({"tile_count": len(values.get("tiles") or ()), "tile_size": deepcopy(values.get("tile_size")),
                           "sprite_atlas_asset_id": str(values.get("sprite_atlas_asset_id") or "")})
        elif record.asset_type == "tc.tile_map":
            layers = [dict(row) for row in values.get("layers") or () if isinstance(row, Mapping)]
            result.update({"map_size": deepcopy(values.get("map_size")), "layer_count": len(layers),
                           "collision_layer_count": sum(1 for row in layers if str(row.get("kind") or row.get("type") or "") == "collision")})
        elif record.asset_type == "tc.sprite_animation":
            frames = list(values.get("frames") or ()); time_seconds = max(0.0, float(context.get("time", 0.0)))
            durations = [float(row.get("duration", 1.0 / float(values.get("frames_per_second", 12.0)))) for row in frames if isinstance(row, Mapping)]
            total = sum(durations); cursor = time_seconds % total if total and values.get("loop", True) else min(time_seconds, total)
            index = 0
            for index, duration in enumerate(durations):
                if cursor < duration: break
                cursor -= duration
            result.update({"frame_index": index if frames else -1, "frame": deepcopy(frames[index]) if frames else None})
        elif record.asset_type == "tc.vector_image":
            result.update({"view_box": deepcopy(values.get("view_box")), "source": str(values.get("source") or ""),
                           "tessellation_tolerance": float(values.get("tessellation_tolerance", 0.25))})
        elif record.asset_type == "tc.cursor":
            result.update({"sprite_asset_id": str(values.get("sprite_asset_id") or ""),
                           "hotspot": deepcopy(values.get("hotspot")), "scale": float(values.get("scale", 1.0))})
        elif record.asset_type == "tc.accessibility_profile":
            result["audit"] = {"minimum_touch_target": values.get("minimum_touch_target"), "contrast_ratio": values.get("contrast_ratio"), "screen_reader": values.get("screen_reader")}
        elif record.asset_type == "tc.input_glyph_set":
            action = str(context.get("action") or ""); glyphs = dict(values.get("glyphs") or {})
            result.update({"device": str(values.get("device") or ""), "action": action,
                           "glyph_asset_id": str(glyphs.get(action) or ""), "glyph_count": len(glyphs)})
        else:
            result["properties"] = deepcopy(values)
        return result

    def execute(self, asset_id: str, *, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Resolve the portable UI/2D runtime product without invoking a renderer."""
        record = self._require(asset_id)
        errors = [item.message for item in self.validate(asset_id) if item.severity == "error"]
        if errors:
            raise ValueError("UI/2D asset is not executable: " + " ".join(errors))
        return {"schema": "tech_connector.ui_2d_execution.v1", "status": "succeeded",
                **self.preview(asset_id, context=context), "renderer_started": False,
                "runtime_state": deepcopy(dict(context or {})), "type_id": record.asset_type}

    def cook(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        record = self._require(asset_id); issues = self.validate(asset_id)
        errors = [item.message for item in issues if item.severity == "error"]
        if errors: raise ValueError("UI/2D asset is not cookable: " + " ".join(errors))
        payload = {"schema": UI_2D_RUNTIME_SCHEMA, "asset_id": asset_id, "type_id": record.asset_type,
                   "platform": str(platform), "quality": str(quality), "properties": self.properties(asset_id),
                   "dependency_closure": list(self.database.dependency_closure((asset_id,))),
                   "warnings": [item.to_dict() for item in issues if item.severity == "warning"]}
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return self.database.store_derived(asset_id, f"ui_2d:{platform}:{quality}", encoded,
                                           metadata={"type_id": record.asset_type, "platform": platform, "quality": quality}, extension=".tcui2d")

    def rebuild_dependencies(self, asset_id: str) -> tuple[tuple[str, str], ...]:
        record = self._require(asset_id); return self._register_dependencies(record, self.properties(asset_id))

    def _register_dependencies(self, record: Any, values: Mapping[str, Any]) -> tuple[tuple[str, str], ...]:
        edges = [edge for edge in self._dependency_edges(values) if self.database.asset(edge[0]) is not None]
        self.database.register_asset(record.source_path, record.asset_type, asset_id=record.asset_id, metadata=record.metadata, dependencies=edges)
        return tuple(edges)

    @staticmethod
    def _dependency_edges(values: Mapping[str, Any]) -> list[tuple[str, str]]:
        result: list[tuple[str, str]] = []; seen: set[str] = set()
        for key, value in values.items():
            candidates = [value] if key.endswith("_asset_id") else list(value or ()) if key.endswith("_asset_ids") else []
            for candidate in candidates:
                dependency = str(candidate or "")
                if dependency and dependency not in seen:
                    seen.add(dependency); result.append((dependency, key.removesuffix("_asset_id").removesuffix("_asset_ids")))
        return result

    def _require(self, asset_id: str):
        record = self.database.asset(str(asset_id))
        if record is None: raise KeyError(asset_id)
        if record.asset_type not in UI_2D_ASSET_TYPES: raise ValueError(f"{record.asset_type} is not a UI/2D asset type.")
        return record


__all__ = ["UI_2D_SCHEMA", "UI_2D_RUNTIME_SCHEMA", "UI_2D_ASSET_TYPES", "UI2DAssetIssue", "UI2DAssetService"]
