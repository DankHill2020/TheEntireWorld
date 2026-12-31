"""Loss-aware batch entry point over existing engine asset translators.

Input is exported JSON, never a claim to decode arbitrary native packages.
Every request is archived before translation so unsupported source survives.
"""
from __future__ import annotations
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import sqlite3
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


_CHECKPOINT = "tech_connector.engine_asset_checkpoint.v1"
_INSPECTION_ERRORS = (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, RuntimeError, sqlite3.Error)


def _proof(version):
    identity, digest = version
    return {"identity": list(identity), "sha256": digest}


def _registry_id(database):
    from tech_connector.services.state_inspection import _file_identity

    path = database.database_path
    identity = _file_identity(path)
    if path.resolve() != path or not identity or not identity[1]:
        raise OSError("The conversion registry cannot be identified.")
    return [str(path), *identity[:2]]


def _checkpoint_root(root):
    from tech_connector.services.state_inspection import _project_target

    return _project_target(root, str(root / ".tech_connector" / "engine_conversions"))


def _checkpoint_folder(root, run_id):
    from tech_connector.services.state_inspection import _project_target

    if not re.fullmatch(r"import_[0-9a-f]{32}", run_id):
        raise ValueError("Expected a conversion run directory name.")
    return _project_target(root, str(_checkpoint_root(root) / run_id))


class _ConversionLog:
    """Append observations before releasing each section to its caller.

    Partial adapter results are intentional. These files can establish what
    was registered, never permission to rerun a translator or remove a file.
    """

    def __init__(self, root, database, run, source_hash):
        from .asset_operations_service import _directory_id

        self.root, self.run = root, run
        self.database = database
        self.registry = _registry_id(database)
        self.folder = _checkpoint_folder(root, run.name)
        self.folder.mkdir(parents=True, exist_ok=False)
        self.directory = _directory_id(self.folder)
        self.previous = None
        self.index = 0
        self.append("intent", path=str(run), directory=_directory_id(run), log_directory=self.directory,
                    registry=self.registry, source_hash=source_hash)

    def check(self):
        from .asset_operations_service import _directory_id, _import_file

        if _directory_id(self.folder) != self.directory or _registry_id(self.database) != self.registry:
            raise OSError("The conversion registry or checkpoint directory was replaced.")
        if self.previous is not None:
            saved = _import_file(self.last_path)
            if not saved or _proof(saved) != self.previous:
                raise OSError("The previous conversion checkpoint changed.")

    def append(self, event, **values):
        from tech_connector.services.project_edit.publication import write_reviewed_file
        from .asset_operations_service import _directory_id, _import_file

        self.check()
        entry = {"schema": _CHECKPOINT, "run": self.run.name, "previous": self.previous,
                 "event": event, **values}
        data = json.dumps(entry, allow_nan=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        digest = hashlib.sha256(data).hexdigest()
        path = self.folder / f"{self.index:08}-{digest}.json"
        write_reviewed_file(path, None, data)
        saved = _import_file(path)
        if _directory_id(self.folder) != self.directory or not saved or saved[1] != digest:
            raise OSError("A conversion checkpoint changed during publication.")
        self.previous, self.last_path = _proof(saved), path
        self.index += 1

    def section(self, changes, before, _data, failure):
        self.append("section", outcome="error" if failure is not None else "returned",
                    registrations=dict(changes), existing=sorted(before), versions=changes.versions,
                    sources=changes.created_sources)

    def confirm(self):
        self.check()
        entries, tail = _read_checkpoints(self.root, self.run.name)
        if len(entries) != self.index or tail != self.previous:
            raise OSError("The conversion checkpoint history changed before confirmation.")


def _read_checkpoints(root, run_id):
    from tech_connector.services.state_inspection import _read_document
    from .asset_operations_service import _directory_id, _import_file

    folder = _checkpoint_folder(root, run_id)
    identity = _directory_id(folder)
    previous = None
    entries = []
    for index, path in enumerate(sorted(folder.iterdir())):
        entry, state = _read_document(root, str(path))
        digest = state["state"]["sha256"]
        saved = _import_file(path)
        if (not saved or saved[1] != digest or path.name != f"{index:08}-{digest}.json"
                or entry["schema"] != _CHECKPOINT or entry["run"] != run_id or entry["previous"] != previous):
            raise ValueError("A conversion checkpoint was changed or is missing.")
        previous = _proof(saved)
        entries.append(entry)
    if (not entries or entries[0]["event"] != "intent" or entries[0]["log_directory"] != identity
            or _directory_id(folder) != identity):
        raise ValueError("The conversion checkpoint directory is incomplete or was replaced.")
    return entries, previous


def _run_inventory(run):
    from .asset_operations_service import _directory_id

    pending, files = [run], set()
    while pending:
        directory = pending.pop()
        _directory_id(directory)
        for path in directory.iterdir():
            if path.is_dir():
                pending.append(path)
            else:
                files.add(path)
    return files


def _inspect_run(root, database, run_id):
    """Compare saved registrations and file identities in a read-only registry transaction."""
    from tech_connector.services.state_inspection import _file_identity, _project_target, _read_document
    from ..integration.native_editor_operation_service import _confirmed_assets
    from ..integration.native_editor_undo_service import NativeEditorUndoJournal
    from .asset_operations_service import _directory_id

    entries, tail = _read_checkpoints(root, run_id)
    header, steps = entries[0], entries[2:]
    if (len(entries) < 2 or entries[1]["event"] != "archive"
            or entries[1]["source"]["sha256"] != header["source_hash"]):
        raise ValueError("Publication of the source archive was not confirmed.")
    run = _project_target(root, header["path"])
    if (run.name != run_id or _directory_id(run) != header["directory"]
            or _registry_id(database) != header["registry"]):
        raise ValueError("The original conversion folder or registry was replaced.")
    archive, report = run / "source.json", run / "report.json"
    document, _ = _read_document(root, str(archive))
    sections = document["sections"]
    ids = [str(row.get("id") or index) for index, row in enumerate(sections)]
    sealed = bool(steps and steps[-1]["event"] == "report")
    loose = {str(archive): entries[1]["source"]}
    if sealed:
        loose[str(report)] = steps.pop()["report"]
    if (document["schema"] != SCHEMA or len(steps) > len(sections)
            or (sealed and len(steps) != len(sections))):
        raise ValueError("The recorded sections disagree with the source archive.")
    recorded, files, keys = [], set(), set()
    with AssetDatabase.read_only_snapshot(database.database_path) as snapshot:
        journal = NativeEditorUndoJournal(root, snapshot)
        for index, step in enumerate(steps):
            event = step["event"]
            item = {"id": ids[index], "domain": str(sections[index].get("domain") or ""),
                    "outcome": "adapter_required", "asset_ids": [], "sources": []}
            recorded.append(item)
            if event == "adapter_required":
                continue
            if event != "section" or step["outcome"] not in {"returned", "error"}:
                raise ValueError("Unexpected conversion event.")
            registrations = step["registrations"]
            states, created = _confirmed_assets(journal, registrations, set(step["existing"]))
            if keys.intersection(states) or states.keys() != step["versions"].keys():
                raise ValueError("Ambiguous conversion registration history.")
            keys.update(states)
            destination = run / str(index)
            for key, state in states.items():
                path = Path(state["source_path"])
                pair = (path, path.with_name(path.name + ".tcmeta"))
                if (not path.is_relative_to(destination) or snapshot.asset_for_path(path) != snapshot.asset(key)
                        or state != {"asset_id": key, **{k: v for k, v in registrations[key].items() if k != "created"}}
                        or [list(_file_identity(p) or ()) for p in pair] != step["versions"][key]):
                    raise ValueError(f"Conversion asset or sidecar changed: {key}")
                files.update(pair)
            for name, evidence in step["sources"].items():
                if not Path(name).is_relative_to(destination) or name in loose:
                    raise ValueError("A section source is outside its recorded destination.")
                loose[name] = evidence
            item.update(outcome=step["outcome"], asset_ids=sorted(created), sources=sorted(step["sources"]))
        journal.check_sources(loose)
        observed = {row.asset_id for row in snapshot.list_assets() if row.source_path.is_relative_to(run)}
        if observed != keys or _run_inventory(run) != files.union(map(Path, loose)):
            raise ValueError("Uncheckpointed registrations or files require inspection.")
    return {"status": "report_observed" if sealed else "incomplete", "source_archive": str(archive),
            "recorded_sections": recorded, "unconfirmed_sections": ids[len(steps):]}, tail


class EngineAssetConversionService:
    def __init__(self, project_root: str | Path, database: AssetDatabase,
                 registry: AssetTypeRegistry | None = None) -> None:
        self.project_root = Path(project_root).resolve()
        self.database = database
        self.registry = registry or builtin_asset_type_registry()

    def inspect_conversion(self, run_id: str) -> dict[str, Any]:
        """Observe an import_<id> run twice. An incomplete run may still be active."""
        result = {"run_id": run_id, "writes_dispatched": False, "replay_authorized": False}
        try:
            first = _inspect_run(self.project_root, self.database, run_id)
            if first != _inspect_run(self.project_root, self.database, run_id):
                raise ValueError("Conversion progress changed during inspection.")
            result.update(first[0])
        except _INSPECTION_ERRORS as exc:
            result.update(status="inspection_required", reason=str(exc))
        return result

    def inspect_pending_conversions(self) -> list[dict[str, Any]]:
        """Find unsealed runs across custom conversion folders, without opening any writer."""
        folder = _checkpoint_root(self.project_root)
        if not folder.exists():
            return []
        pending = []
        for path in sorted(folder.iterdir()):
            try:
                entries, _ = _read_checkpoints(self.project_root, path.name)
                if entries[-1]["event"] == "report":
                    continue
            except _INSPECTION_ERRORS:
                # The single-run reader returns the failure without exposing unconfirmed IDs.
                pass
            state = self.inspect_conversion(path.name)
            if state["status"] != "report_observed":
                pending.append(state)
        return pending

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

    def _convert_section(self, translator, provider, payload, folder, *, checkpoint=None):
        """Attribute outputs to this invocation, including writes made before a failure."""
        before = set(self.database.asset_ids())
        outer = getattr(self.database._capture, "assets", None)
        data = failure = None
        with self.database.track_registrations() as changes:
            try:
                service = translator(self.project_root, self.database)
                receipt = getattr(service, "convert_" + provider)(payload, folder=folder)
                data = receipt if isinstance(receipt, dict) else receipt.to_dict()
            except Exception as exc:
                failure = str(exc)
            finally:
                # A nested converter must not hide its writes from native undo.
                if outer is not None:
                    outer.include(changes)

        result = changes, before.intersection(changes), data, failure
        if checkpoint is not None:
            checkpoint(*result)
        return result

    def _review_outputs(self, section, changes, before, data, failure):
        """Check saved state after all converters have finished, including later sections."""
        from ..integration.native_editor_operation_service import _confirmed_assets
        from ..integration.native_editor_undo_service import NativeEditorUndoJournal

        journal = NativeEditorUndoJournal(self.project_root, self.database)
        try:
            _, created = _confirmed_assets(journal, changes, before)
        except (OSError, RuntimeError, ValueError, KeyError) as exc:
            section.update(status="needs_review", diagnostics=[{
                "severity": "error", "code": "conversion_state_changed", "message": str(exc),
            }])
            return

        section["asset_ids"] = sorted(created)
        if failure is not None:
            section.update(status="failed", diagnostics=[{
                "severity": "error", "code": "conversion_failed", "message": str(failure),
            }])
            return

        reported = data.get("asset_ids", []) if isinstance(data, dict) else None
        mapping = data.get("source_to_asset", {}) if isinstance(data, dict) else None
        if (not isinstance(reported, (list, tuple)) or not all(isinstance(k, str) for k in reported)
                or len(reported) != len(created) or set(reported) != created
                or not isinstance(mapping, Mapping)
                or any(not isinstance(k, str) or k not in created for k in mapping.values())):
            section.update(status="needs_review", diagnostics=[{
                "severity": "error", "code": "unconfirmed_conversion_outputs",
                "message": "The translator reported outputs that differ from its saved registrations.",
            }])
            return
        section.update({k: v for k, v in data.items() if k not in {"asset_ids", "id", "domain", "status"}})
        section["status"] = "converted_needs_validation" if created else "no_output"
        if data.get("diagnostics") or data.get("succeeded") is False:
            section["status"] = "needs_review"

    def convert(self, payload: Mapping[str, Any], *, folder: str | Path = "Assets/Converted") -> dict[str, Any]:
        from .asset_batch_readback import active_review

        review = active_review("convert_engine_asset_batch", self.project_root)
        if review is not None:
            from .engine_batch_publication import publish_batch

            return publish_batch(self, payload, folder, review)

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
        if any(target.is_relative_to(self.project_root / private) for private in (".tech_connector", ".git")):
            raise ValueError("Conversion outputs require a project content folder.")
        # Serialize before writes: non-JSON data and NaN must not create partial assets.
        source_json = json.dumps(document,ensure_ascii=False,indent=2,allow_nan=False)
        source_bytes = source_json.encode("utf-8")
        source_hash = hashlib.sha256(source_bytes).hexdigest()
        run_folder = target / ("import_"+uuid4().hex)
        run_folder.mkdir(parents=True)
        archive = run_folder / "source.json"
        from tech_connector.services.project_edit.publication import write_reviewed_file
        from .asset_operations_service import _directory_id, _import_file

        directory_id = _directory_id(run_folder)
        log = _ConversionLog(self.project_root, self.database, run_folder, source_hash)
        write_reviewed_file(archive, None, source_bytes)
        original = _import_file(archive)
        if not original or original[1] != source_hash:
            raise OSError("Conversion archive changed during publication.")
        log.append("archive", source=_proof(original))
        results = []
        pending = []
        for index, section in enumerate(sections):
            domain = str(section.get("domain") or "")
            result = {"id":ids[index],"domain":domain,"asset_ids":[],"source_to_asset":{},"diagnostics":[]}
            service_type = _SERVICES.get(domain) if provider in {"unity","unreal"} else None
            if service_type is None:
                result.update(status="adapter_required",diagnostics=[{"severity":"error","code":"missing_adapter","message":"No translator for this provider/domain; source retained in source.json."}])
                log.append("adapter_required")
            else:
                log.check()
                if _directory_id(run_folder) != directory_id or _import_file(archive) != original:
                    raise OSError("Conversion directory or source archive changed between sections.")
                changes = self._convert_section(service_type, provider, section["payload"], run_folder / str(index),
                                                checkpoint=log.section)
                pending.append((result, changes))
            results.append(result)
        for section, changes in pending:
            self._review_outputs(section, *changes)
        log.confirm()
        if _directory_id(run_folder) != directory_id or _import_file(archive) != original:
            raise OSError("The conversion source archive changed before the report could be published.")
        report = {"schema":"tech_connector.engine_asset_conversion_report.v1","provider":provider,
                  "source_archive":str(archive),"sections":results,"standalone_runtime_ready":False,
                  "requires_runtime_validation":True,"coverage":self.coverage(provider)}
        report_path = run_folder / "report.json"
        serialized = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
        write_reviewed_file(report_path, None, serialized)
        saved_report = _import_file(report_path)
        if (_directory_id(run_folder) != directory_id or _import_file(archive) != original
                or not saved_report or saved_report[1] != hashlib.sha256(serialized).hexdigest()):
            raise OSError("The conversion archive or report changed during publication.")
        log.append("report", report=_proof(saved_report))
        log.confirm()
        if (_directory_id(run_folder) != directory_id or _import_file(archive) != original
                or _import_file(report_path) != saved_report):
            raise OSError("The conversion archive or report changed while recording the final checkpoint.")
        return report
