"""Reusable audio graph, routing, dialogue, music, DSP, and capture assets."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass
import json
import math
import os
from pathlib import Path
from typing import Any, Mapping

from .asset_database_service import AssetDatabase, DerivedArtifact
from .asset_operations_service import AssetOperationsService
from .asset_schema_service import default_asset_properties
from tech_connector.game_engine.runtime.audio_production_runtime_service import execute_audio_production


AUDIO_PRODUCTION_SCHEMA = "tech_connector.audio_production.v1"
AUDIO_PRODUCTION_RUNTIME_SCHEMA = "tech_connector.audio_production.runtime.v1"
AUDIO_PRODUCTION_TYPES = frozenset({
    "tc.audio_graph", "tc.audio_submix", "tc.dsp_effect_chain", "tc.audio_modulation_patch",
    "tc.audio_parameter_collection", "tc.audio_concurrency_profile", "tc.dialogue_wave",
    "tc.voice_profile", "tc.music_sequence", "tc.impulse_response", "tc.audio_bus",
    "tc.audio_capture_profile",
})


@dataclass(frozen=True)
class AudioProductionIssue:
    severity: str
    code: str
    message: str
    subject: str = ""
    fix: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class AudioProductionAssetService:
    """Keeps authoring responsive and resolves the graph closure only for cook."""

    def __init__(self, project_root: str | Path, database: AssetDatabase) -> None:
        self.project_root = Path(project_root).expanduser().resolve(); self.database = database
        self.operations = AssetOperationsService(self.project_root, database)

    def create(self, type_id: str, name: str, *, folder: str | Path = "Assets/Audio",
               properties: Mapping[str, Any] | None = None):
        resolved = str(type_id).casefold()
        if resolved not in AUDIO_PRODUCTION_TYPES: raise ValueError(f"{type_id} is not an audio production asset type.")
        values = default_asset_properties(resolved); values.update(deepcopy(dict(properties or {})))
        receipt = self.operations.create_asset(resolved, name, folder=folder, properties=values)
        self.rebuild_dependencies(receipt.asset_id); return receipt

    def properties(self, asset_id: str) -> dict[str, Any]:
        record = self._require(asset_id); payload = json.loads(record.source_path.read_text(encoding="utf-8"))
        values = default_asset_properties(record.asset_type); values.update(deepcopy(dict(payload.get("properties") or {})))
        return values

    def update(self, asset_id: str, values: Mapping[str, Any]) -> dict[str, Any]:
        record = self._require(asset_id); properties = self.properties(asset_id); properties.update(deepcopy(dict(values or {})))
        payload = {"schema": AUDIO_PRODUCTION_SCHEMA, "type_id": record.asset_type,
                   "name": record.source_path.name.split(".", 1)[0], "properties": properties}
        temporary = record.source_path.with_name(f".{record.source_path.name}.{os.getpid()}.tmp")
        temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"); os.replace(temporary, record.source_path)
        self._register_dependencies(record, properties); return properties

    def validate(self, asset_id: str) -> list[AudioProductionIssue]:
        record = self._require(asset_id); values = self.properties(asset_id); issues: list[AudioProductionIssue] = []
        for dependency, kind in self._dependency_edges(values):
            if self.database.asset(dependency) is None:
                issues.append(AudioProductionIssue("error", "missing_dependency", f"Missing {kind}: {dependency}", dependency, "Choose a registered project asset."))
        sample_rate = int(values.get("sample_rate", 0))
        if sample_rate not in {22050, 24000, 32000, 44100, 48000, 88200, 96000, 192000}:
            issues.append(AudioProductionIssue("error", "sample_rate", "Choose a supported audio sample rate.", "sample_rate"))
        required = {
            "tc.audio_graph": ("output_node_id", "nodes"), "tc.audio_submix": ("sends",),
            "tc.dsp_effect_chain": ("effects",), "tc.audio_modulation_patch": ("inputs", "outputs"),
            "tc.audio_parameter_collection": ("parameters",), "tc.audio_concurrency_profile": ("max_voices", "resolution_rule"),
            "tc.dialogue_wave": ("speaker_asset_id", "text_key", "takes"), "tc.voice_profile": ("speaker_id", "language"),
            "tc.music_sequence": ("tempo", "time_signature", "sections"), "tc.impulse_response": ("audio_asset_id", "channels", "length_seconds"),
            "tc.audio_bus": ("channels", "format"), "tc.audio_capture_profile": ("device", "channels", "buffer_frames"),
        }[record.asset_type]
        for key in required:
            if values.get(key) in (None, "", [], {}): issues.append(AudioProductionIssue("error", "required_value", f"{key} is required.", key))
        if record.asset_type == "tc.audio_graph":
            nodes = [row for row in values.get("nodes") or () if isinstance(row, Mapping)]; ids = [str(row.get("id") or "") for row in nodes]
            if any(not item for item in ids) or len(ids) != len(set(ids)): issues.append(AudioProductionIssue("error", "node_ids", "Audio node IDs must be unique and non-empty."))
            if str(values.get("output_node_id") or "") not in ids: issues.append(AudioProductionIssue("error", "output_node", "Output node must reference a graph node."))
        if record.asset_type == "tc.audio_parameter_collection":
            names = [str(row.get("name") or "") for row in values.get("parameters") or () if isinstance(row, Mapping)]
            if any(not item for item in names) or len(names) != len(set(names)): issues.append(AudioProductionIssue("error", "parameter_names", "Audio parameter names must be unique and non-empty."))
        if record.asset_type == "tc.audio_concurrency_profile" and int(values.get("max_voices", 0)) < 1:
            issues.append(AudioProductionIssue("error", "max_voices", "Max voices must be at least one."))
        if record.asset_type == "tc.music_sequence" and float(values.get("tempo", 0.0)) <= 0:
            issues.append(AudioProductionIssue("error", "tempo", "Music tempo must be positive."))
        if record.asset_type in {"tc.audio_bus", "tc.audio_capture_profile", "tc.impulse_response"} and int(values.get("channels", 0)) < 1:
            issues.append(AudioProductionIssue("error", "channels", "Channel count must be positive."))
        if record.asset_type == "tc.audio_capture_profile":
            frames = int(values.get("buffer_frames", 0))
            if frames < 64 or frames & (frames - 1): issues.append(AudioProductionIssue("error", "buffer_frames", "Capture buffer must be a power of two of at least 64 frames."))
        return issues

    def preview(self, asset_id: str, *, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        record = self._require(asset_id); values = self.properties(asset_id); context = dict(context or {})
        result: dict[str, Any] = {"asset_id": asset_id, "type_id": record.asset_type, "sample_rate": values.get("sample_rate"), "enabled": bool(values.get("enabled", True))}
        if record.asset_type == "tc.audio_concurrency_profile":
            requested = max(0, int(context.get("requested_voices", 0))); maximum = int(values.get("max_voices", 1))
            result.update({"requested_voices": requested, "active_voices": min(requested, maximum), "voices_resolved": max(0, requested - maximum), "resolution_rule": values.get("resolution_rule")})
        elif record.asset_type == "tc.music_sequence":
            tempo = float(values.get("tempo", 120.0)); seconds = max(0.0, float(context.get("time", 0.0)))
            result.update({"beat": seconds * tempo / 60.0, "bar": math.floor(seconds * tempo / 60.0 / max(1, int((values.get("time_signature") or [4])[0])))})
        elif record.asset_type == "tc.dialogue_wave":
            locale = str(context.get("locale") or "en"); takes = list(values.get("takes") or ())
            selected = next((row for row in takes if isinstance(row, Mapping) and str(row.get("locale")) == locale), takes[0] if takes else None)
            result.update({"locale": locale, "take": deepcopy(selected), "text_key": values.get("text_key")})
        elif record.asset_type in {"tc.audio_graph", "tc.dsp_effect_chain", "tc.audio_modulation_patch"}:
            result["execution_plan"] = deepcopy(values.get("nodes") or values.get("effects") or values.get("operators") or [])
        else: result["properties"] = deepcopy(values)
        return result

    def cook(self, asset_id: str, *, platform: str = "desktop", quality: str = "high") -> DerivedArtifact:
        record = self._require(asset_id); issues = self.validate(asset_id); errors = [item.message for item in issues if item.severity == "error"]
        if errors: raise ValueError("Audio production asset is not cookable: " + " ".join(errors))
        payload = {"schema": AUDIO_PRODUCTION_RUNTIME_SCHEMA, "asset_id": asset_id, "type_id": record.asset_type,
                   "platform": str(platform), "quality": str(quality), "properties": self.properties(asset_id),
                   "dependency_closure": list(self.database.dependency_closure((asset_id,))),
                   "warnings": [item.to_dict() for item in issues if item.severity == "warning"],
                   "native_backend_qualified": False}
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return self.database.store_derived(asset_id, f"audio_production:{platform}:{quality}", encoded,
                                           metadata={"type_id": record.asset_type, "platform": platform, "quality": quality, "native_backend_qualified": False}, extension=".tcaudio")

    def execute(self, asset_id: str, *, context: Mapping[str, Any] | None = None) -> dict[str, Any]:
        record = self._require(asset_id); errors = [item.message for item in self.validate(asset_id) if item.severity == "error"]
        if errors: raise ValueError("Audio production asset is not executable: " + " ".join(errors))
        return execute_audio_production(record.asset_type, self.properties(asset_id), context)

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
        if record.asset_type not in AUDIO_PRODUCTION_TYPES: raise ValueError(f"{record.asset_type} is not an audio production asset type.")
        return record


__all__ = ["AUDIO_PRODUCTION_SCHEMA", "AUDIO_PRODUCTION_RUNTIME_SCHEMA", "AUDIO_PRODUCTION_TYPES", "AudioProductionIssue", "AudioProductionAssetService"]
