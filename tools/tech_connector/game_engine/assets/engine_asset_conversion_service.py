"""Loss-aware batch entry point over existing engine asset translators.

Input is exported JSON, never a claim to decode arbitrary native packages.
Every request is archived before translation so unsupported source survives.
"""
from __future__ import annotations
from copy import deepcopy
import json
from pathlib import Path
from typing import Any, Mapping
from uuid import uuid4

from .character_conversion_service import CharacterConversionService
from .animation_asset_service import AnimationAssetService
from .audio_asset_service import AudioAssetService
from .effect_asset_service import EffectAssetService
from .gameplay_foundation_service import GameplayFoundationService
from .asset_database_service import AssetDatabase
from .asset_type_registry import AssetTypeRegistry, builtin_asset_type_registry

from .sequence_asset_service import SequenceAssetService, unreal_level_sequence_to_native, unity_timeline_to_native


class _SequenceTranslator:
    def __init__(self, project_root: Path, database: AssetDatabase) -> None:
        self.service = SequenceAssetService(project_root, database)

    def convert_unreal(self, payload: Mapping[str, Any], *, folder: Path) -> dict[str, Any]:
        return self._convert(payload, folder, "level_sequences", unreal_level_sequence_to_native)

    def convert_unity(self, payload: Mapping[str, Any], *, folder: Path) -> dict[str, Any]:
        return self._convert(payload, folder, "timelines", unity_timeline_to_native)

    def _convert(self, payload: Mapping[str, Any], folder: Path, key: str, translator: Any) -> dict[str, Any]:
        created, mapping = [], {}
        for index, row in enumerate(payload.get(key) or []):
            values = translator(row)
            source_id = str(row.get("object_path") or row.get("guid") or row.get("name") or index)
            receipt = self.service.create(str(row.get("name") or "Sequence")+"_"+str(index), folder=folder)
            self.service.update(receipt.asset_id, values)
            created.append(receipt.asset_id)
            mapping[source_id] = receipt.asset_id
        return {"asset_ids":created,"source_to_asset":mapping,
                "diagnostics":[{"severity":"warning","code":"sequence_bindings_require_review","message":"Source scene bindings and custom tracks require validation."}] if created else []}


SCHEMA = "tech_connector.engine_asset_batch.v1"
_SERVICES = {"animation":AnimationAssetService,"audio":AudioAssetService,
             "effects":EffectAssetService,"data":GameplayFoundationService,"cinematics":_SequenceTranslator,"characters":CharacterConversionService}
# These are translator output types, not every authorable type in each family.
_OUTPUTS = {
    "animation":{"tc.animation_clip","tc.blend_space","tc.animation_mask","tc.animation_controller"},
    "audio":{"tc.sound_cue","tc.audio_mixer","tc.audio_attenuation"},
    "effects":{"tc.effect_system"},
    "data":{"tc.data_schema","tc.data"},
    "cinematics":{"tc.level_sequence"},
    "characters":{"tc.skeleton","tc.skin_binding","tc.skeletal_mesh"},
}


class EngineAssetConversionService:
    def __init__(self, project_root: str | Path, database: AssetDatabase,
                 registry: AssetTypeRegistry | None = None) -> None:
        self.project_root = Path(project_root).resolve()
        self.database = database
        self.registry = registry or builtin_asset_type_registry()

    def coverage(self, provider: str) -> dict[str, Any]:
        provider = str(provider).strip().casefold()
        supported = provider in {"unity","unreal"}
        rows = []
        for descriptor in self.registry.all():
            domains = [name for name, types in _OUTPUTS.items() if descriptor.type_id in types] if supported else []
            rows.append({"type_id":descriptor.type_id,"family":descriptor.family,
                         "status":"partial_exported_json_translator" if domains else "adapter_required",
                         "domains":domains,"runtime_verified":False})
        return {"provider":provider,"asset_types":rows,"total_types":len(rows),
                "adapter_required":[r["type_id"] for r in rows if not r["domains"]],
                "all_types_convertible":False,
                "coverage_scope":"This batch dispatcher only; separate scene, geometry and DCC import paths are not counted.",
                "input_contract":SCHEMA,
                "limitations":["Exported JSON only; native binary packages require their source editor.",
                                "Translator presence does not prove complete source semantics or runtime compatibility."]}

    def convert(self, payload: Mapping[str, Any], *, folder: str | Path = "Assets/Converted") -> dict[str, Any]:
        document = deepcopy(dict(payload))
        if document.get("schema") != SCHEMA:
            raise ValueError("Expected a versioned engine asset batch")
        provider = str(document.get("provider") or "").strip().casefold()
        if not provider:
            raise ValueError("Conversion provider is required")
        sections = document.get("sections")
        if not isinstance(sections,list) or any(not isinstance(s,dict) or not isinstance(s.get("payload"),dict) for s in sections):
            raise ValueError("Sections must be objects containing payload objects")
        ids = [str(s.get("id") or i) for i,s in enumerate(sections)]
        if len(ids) != len(set(ids)):
            raise ValueError("Conversion section IDs must be unique")
        target = (self.project_root / folder).resolve()
        try: target.relative_to(self.project_root)
        except ValueError: raise ValueError("Conversion folder must stay inside the project") from None
        # Serialize before writes: non-JSON data and NaN must not create partial assets.
        source_json = json.dumps(document,ensure_ascii=False,indent=2,allow_nan=False)
        run_folder = target / ("import_"+uuid4().hex)
        run_folder.mkdir(parents=True)
        archive = run_folder / "source.json"
        archive.write_text(source_json,encoding="utf-8")
        results = []
        for index, section in enumerate(sections):
            domain = str(section.get("domain") or "")
            result = {"id":ids[index],"domain":domain,"asset_ids":[],"source_to_asset":{},"diagnostics":[]}
            service_type = _SERVICES.get(domain) if provider in {"unity","unreal"} else None
            if service_type is None:
                result.update(status="adapter_required",diagnostics=[{"severity":"error","code":"missing_adapter","message":"No translator for this provider/domain; source retained in source.json."}])
            else:
                # Keep receipts even if a converter fails after creating an asset.
                before = {asset.asset_id for asset in self.database.list_assets()}
                try:
                    service = service_type(self.project_root,self.database)
                    receipt = getattr(service,"convert_"+provider)(section["payload"],folder=run_folder / str(index))
                    data = receipt if isinstance(receipt,dict) else receipt.to_dict()
                    result.update(data)
                    result["status"] = "converted_needs_validation" if data.get("asset_ids") else "no_output"
                    if data.get("diagnostics") or data.get("succeeded") is False:
                        result["status"] = "needs_review"
                except Exception as exc:
                    import traceback
                    traceback.print_exc()
                    result.update(status="failed",diagnostics=[{"severity":"error","code":"conversion_failed","message":str(exc)}])
                result["asset_ids"] = sorted(set(result.get("asset_ids") or []) | {asset.asset_id for asset in self.database.list_assets() if asset.asset_id not in before})
            results.append(result)
        report = {"schema":"tech_connector.engine_asset_conversion_report.v1","provider":provider,
                  "source_archive":str(archive),"sections":results,"standalone_runtime_ready":False,
                  "requires_runtime_validation":True,"coverage":self.coverage(provider)}
        (run_folder/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
        return report
